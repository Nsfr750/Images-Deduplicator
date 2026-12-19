"""
Performance benchmarks for the image comparison pipeline.

These tests measure the throughput of the hot paths (SQLite cache I/O,
size grouping, hash clustering and progress persistence) and print a
timing summary. They only assert functional correctness — they never
fail on timing alone, so they stay stable on slow machines/CI.

Run only the benchmarks:

    pytest -m benchmark -v -s

Skip them in a fast run:

    pytest -m "not benchmark"
"""
import sys
import types
import time
import pytest
from pathlib import Path
from unittest.mock import MagicMock


# ---------------------------------------------------------------------------
# Dependency stubs (same pattern as test_workers_wand.py)
# ---------------------------------------------------------------------------

class FakeSignal:
    """Minimal stand-in for a bound pyqtSignal used in tests."""

    def __init__(self, *args, **kwargs):
        self.emissions = []

    def emit(self, *args):
        self.emissions.append(args)

    def connect(self, slot):
        pass


class SignalDescriptor:
    """Descriptor emulating pyqtSignal: one FakeSignal per instance."""

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        return obj.__dict__.setdefault(f'_sig_{self.name}', FakeSignal())


def _stub_modules():
    """Build stub modules for wand, imagehash, PIL and PyQt6."""
    pyqt6 = types.ModuleType('PyQt6')
    qtcore = types.ModuleType('PyQt6.QtCore')
    qtcore.QRunnable = type('QRunnable', (), {'__init__': lambda self, *a, **k: None})
    qtcore.QObject = type('QObject', (), {'__init__': lambda self, *a, **k: None})
    qtcore.pyqtSignal = lambda *a, **k: SignalDescriptor()
    qtcore.pyqtSlot = lambda *a, **k: (lambda f: f)
    pyqt6.QtCore = qtcore

    wand = types.ModuleType('wand')
    wand_image = types.ModuleType('wand.image')
    wand_image.Image = MagicMock(name='WandImage')
    wand.image = wand_image

    imagehash = types.ModuleType('imagehash')
    imagehash.phash = lambda img: 'phash_stub'
    imagehash.average_hash = lambda img: 'ahash_stub'

    pil = types.ModuleType('PIL')
    pil_image = types.ModuleType('PIL.Image')
    pil_image.open = lambda buf: buf.read()
    pil.Image = pil_image

    return {
        'PyQt6': pyqt6, 'PyQt6.QtCore': qtcore,
        'wand': wand, 'wand.image': wand_image,
        'imagehash': imagehash,
        'PIL': pil, 'PIL.Image': pil_image,
    }


def _import_workers():
    """Import script/workers.py under dependency stubs."""
    absent = object()
    stubs = _stub_modules()
    originals = {name: sys.modules.get(name, absent) for name in stubs}
    sys.modules.update(stubs)
    sys.modules.pop('workers', None)
    try:
        sys.path.insert(0, str(Path(__file__).parent.parent / 'script'))
        import workers as workers_module
    finally:
        for name, original in originals.items():
            if original is absent:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    return workers_module


workers = _import_workers()

pytestmark = pytest.mark.benchmark


@pytest.fixture(autouse=True)
def _workers_in_sys_modules(monkeypatch):
    """Keep this module's ``workers`` import in sys.modules during tests.

    ``ProgressManager`` pickles ``ProgressData`` by qualified name, so the
    class must resolve to ``sys.modules['workers'].ProgressData`` — other
    test modules perform their own stub-import and overwrite that entry
    during collection.
    """
    monkeypatch.setitem(sys.modules, 'workers', workers)


def _timed(fn, *args, **kwargs):
    """Run ``fn`` and return ``(result, elapsed_seconds)``."""
    start = time.perf_counter()
    result = fn(*args, **kwargs)
    return result, time.perf_counter() - start


def _make_files(directory: Path, n: int) -> list:
    """Create ``n`` empty image files and return their paths."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for i in range(n):
        p = directory / f'f{i:05d}.jpg'
        p.touch()
        paths.append(p)
    return paths


@pytest.fixture
def worker(tmp_path, monkeypatch):
    """Create a worker with its hash cache redirected to a temp file."""
    real_hash_cache = workers.HashCache

    def redirected(cache_file=None):
        return real_hash_cache(cache_file or (tmp_path / 'image_hashes.json'))

    monkeypatch.setattr(workers, 'HashCache', redirected)
    return workers.ImageComparisonWorker(
        folder=str(tmp_path), progress_file=tmp_path / 'progress.bin')


# ---------------------------------------------------------------------------
# Cache benchmarks
# ---------------------------------------------------------------------------

def test_cache_bulk_write_read(tmp_path):
    """Benchmark SQLiteCache bulk inserts and indexed lookups."""
    from script.cache_db import SQLiteCache

    cache = SQLiteCache(tmp_path / 'bench.db')
    n = 1000
    # set()/get() stat the file for mtime validation — use real files
    paths = _make_files(tmp_path / 'imgs', n)
    payload = {'phash': 'a' * 16, 'ahash': 'b' * 16, 'size': 12345}

    _, t_write = _timed(lambda: [cache.set(str(p), payload) for p in paths])
    _, t_flush = _timed(cache.save)
    _, t_read = _timed(lambda: [cache.get(str(p)) for p in paths])

    print(f"\nSQLiteCache: {n} writes in {t_write:.3f}s "
          f"({n / max(t_write, 1e-9):.0f} ops/s), "
          f"flush {t_flush:.3f}s, "
          f"{n} reads in {t_read:.3f}s ({n / max(t_read, 1e-9):.0f} ops/s)")

    assert cache.get(str(paths[-1]))['phash'] == payload['phash']
    assert cache.get('/img/missing.jpg') is None


def test_hash_cache_wrapper(tmp_path):
    """Benchmark the HashCache wrapper used by the worker."""
    cache = workers.HashCache(tmp_path / 'hashes.json')
    n = 1000
    paths = _make_files(tmp_path / 'imgs', n)

    _, t_write = _timed(lambda: [cache.set(str(p), 'p%016x' % i, 'a%016x' % i)
                                 for i, p in enumerate(paths)])
    cache.save()
    _, t_read = _timed(lambda: [cache.get(str(p)) for p in paths])

    print(f"\nHashCache: {n} writes in {t_write:.3f}s "
          f"({n / max(t_write, 1e-9):.0f} ops/s), "
          f"{n} reads in {t_read:.3f}s ({n / max(t_read, 1e-9):.0f} ops/s)")

    entry = cache.get(str(paths[42]))
    assert entry is not None


# ---------------------------------------------------------------------------
# Grouping / clustering benchmarks
# ---------------------------------------------------------------------------

def test_group_files_by_size(worker):
    """Benchmark size-based pre-filtering over many candidate files."""
    n = 5000
    paths = [f'/img/f{i:05d}.jpg' for i in range(n)]
    # Prefill the size cache: groups of 3 share each size
    worker._file_sizes = {p: 1000 + (i % (n // 3)) for i, p in enumerate(paths)}

    groups, elapsed = _timed(worker._group_files_by_size, paths)
    multi = sum(1 for g in groups.values() if len(g) > 1)

    print(f"\nGroup-by-size: {n} files -> {len(groups)} sizes "
          f"({multi} candidate groups) in {elapsed:.3f}s")

    assert sum(len(g) for g in groups.values()) == n


def test_cluster_groups(worker):
    """Benchmark union-find clustering over many hash groups."""
    groups = 1000
    # Combined keys use the "phash:ahash" hex format produced by the
    # hashing stage; golden-ratio multipliers spread the bits so that
    # distinct groups stay well below the similarity threshold
    mask = 0xFFFFFFFFFFFFFFFF
    hashes = {f'{(i * 0x9E3779B97F4A7C15) & mask:016x}:'
              f'{(i * 0xC2B2AE3D27D4EB4F) & mask:016x}':
              [f'/img/a{i}.jpg', f'/img/b{i}.jpg']
              for i in range(groups)}

    result, elapsed = _timed(worker._cluster_groups, hashes)

    print(f"\nClustering: {groups} hash groups "
          f"({2 * groups} files) in {elapsed:.3f}s")

    assert len(result) == groups
    assert all(len(g) == 2 for g in result)


def test_progress_save_load(tmp_path):
    """Benchmark progress persistence round-trip."""
    manager = workers.ProgressManager(tmp_path / 'progress.bin')
    n = 2000
    data = workers.ProgressData(
        state=workers.ProgressState.PROCESSING,
        folder='/img',
        processed_files=[f'/img/f{i:05d}.jpg' for i in range(n)],
        remaining_files=[f'/img/r{i:05d}.jpg' for i in range(n // 2)],
        total_files=2 * n,
        processed_count=n,
    )

    _, t_save = _timed(lambda: manager.save_progress(data))
    loaded, t_load = _timed(manager.load_progress)

    print(f"\nProgressManager: save {n} paths in {t_save:.3f}s, "
          f"load in {t_load:.3f}s")

    assert loaded is not None
    assert len(loaded.processed_files) == n


def test_supported_extensions_lookup(worker):
    """Benchmark the supported-extension check over many filenames."""
    n = 100_000
    names = [f'f{i}.jpg' if i % 2 else f'f{i}.xyz' for i in range(n)]

    def check():
        exts = workers.SUPPORTED_IMAGE_EXTENSIONS
        return sum(
            1 for name in names
            if ('.' + name.rsplit('.', 1)[-1].lower()) in exts
        )

    count, elapsed = _timed(check)
    print(f"\nExtension check: {n} filenames in {elapsed:.3f}s "
          f"({n / max(elapsed, 1e-9):.0f} ops/s, {count} matched)")
    assert count == n // 2
