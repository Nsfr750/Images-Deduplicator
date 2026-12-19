"""
Tests for script/ml_detector.py and the extended image format support.

Heavy runtime dependencies (wand/ImageMagick, PyQt6, imagehash, PIL) are
stubbed through tests/test_workers_wand.py's import machinery; the ML
dependencies (torch/torchvision) are optional by design, so the detector
is exercised both with stubbed tensors and without them.
"""
import sys
import types
import shutil
import tempfile
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta

# Reuse the stubbed workers module (wand/PyQt6/imagehash are faked there)
from tests.test_workers_wand import workers  # noqa: E402


def _import_ml_detector():
    """Import script/ml_detector.py with a wand stub when wand is missing."""
    absent = object()
    wand = types.ModuleType('wand')
    wand_image = types.ModuleType('wand.image')
    wand_image.Image = MagicMock(name='WandImage')
    wand.image = wand_image
    stubs = {'wand': wand, 'wand.image': wand_image}
    originals = {name: sys.modules.get(name, absent) for name in stubs}
    for name, module in stubs.items():
        try:
            __import__(name)
        except ImportError:
            sys.modules[name] = module
    sys.modules.pop('ml_detector', None)
    try:
        sys.path.insert(0, str(Path(__file__).parent.parent / 'script'))
        import ml_detector as ml_module
    finally:
        for name, original in originals.items():
            if original is absent:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original
    return ml_module


ml_detector = _import_ml_detector()


@pytest.fixture(autouse=True)
def isolated_hash_cache(tmp_path, monkeypatch):
    """Redirect the default hash cache to a temp file (same approach as
    test_workers_wand — avoids touching tracked repo data)."""
    real_hash_cache = workers.HashCache

    def redirected(cache_file=None):
        return real_hash_cache(cache_file or (tmp_path / 'image_hashes.json'))

    monkeypatch.setattr(workers, 'HashCache', redirected)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class FakeTensor:
    """Minimal tensor supporting the operations used by similar_pairs."""

    def __init__(self, data):
        self.data = [list(row) for row in data]

    @property
    def T(self):
        return FakeTensor(zip(*self.data))

    def __matmul__(self, other):
        rows, inner, cols = (
            len(self.data), len(other.data), len(other.data[0]))
        return FakeTensor(
            [[sum(self.data[i][k] * other.data[k][j]
                  for k in range(inner)) for j in range(cols)]
             for i in range(rows)])

    def __ge__(self, limit):
        return FakeMask([[v >= limit for v in row] for row in self.data])


class FakeMask:
    """Boolean matrix supporting triu/nonzero as used by similar_pairs."""

    def __init__(self, mask):
        self.mask = mask

    def triu(self, diagonal=0):
        return FakeMask([
            [self.mask[i][j] and (j - i) >= diagonal
             for j in range(len(self.mask[i]))]
            for i in range(len(self.mask))])

    def nonzero(self):
        return FakeIndexList([
            [i, j]
            for i in range(len(self.mask))
            for j in range(len(self.mask[i]))
            if self.mask[i][j]])


class FakeIndexList(list):
    def tolist(self):
        return list(self)


class FakeTorch:
    """Stand-in for the pieces of torch used by similar_pairs."""

    def tensor(self, data, device=None):
        return FakeTensor(data)


@pytest.fixture
def temp_dir():
    """Create and return a temporary directory for testing."""
    directory = Path(tempfile.mkdtemp())
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


@pytest.fixture
def detector(tmp_path):
    """A detector constructed without loading torch (pure-Python paths)."""
    return ml_detector.MLDuplicateDetector(
        cache_file=tmp_path / 'embeddings.json', autoload=False)


@pytest.fixture
def ml_worker(tmp_path):
    """A comparison worker with ML enabled."""
    return workers.ImageComparisonWorker(
        folder=str(tmp_path),
        keep_better_quality=False,
        preserve_metadata=False,
        use_ml=True,
        progress_file=tmp_path / 'progress.bin',
    )


# ---------------------------------------------------------------------------
# is_ml_available
# ---------------------------------------------------------------------------

class TestMLAvailability:
    """Tests for the optional torch/torchvision dependency check."""

    def test_unavailable_when_torch_missing(self, monkeypatch):
        monkeypatch.setattr(ml_detector, '_ml_available', None)
        monkeypatch.setitem(sys.modules, 'torch', None)
        monkeypatch.setitem(sys.modules, 'torchvision', None)
        assert ml_detector.is_ml_available() is False

    def test_available_with_stubbed_torch(self, monkeypatch):
        monkeypatch.setattr(ml_detector, '_ml_available', None)
        monkeypatch.setitem(sys.modules, 'torch', types.ModuleType('torch'))
        monkeypatch.setitem(
            sys.modules, 'torchvision', types.ModuleType('torchvision'))
        assert ml_detector.is_ml_available() is True

    def test_result_is_cached(self, monkeypatch):
        monkeypatch.setattr(ml_detector, '_ml_available', None)
        monkeypatch.setitem(sys.modules, 'torch', None)
        assert ml_detector.is_ml_available() is False
        # Once checked, adding the module does not change the cached result
        monkeypatch.setitem(sys.modules, 'torch', types.ModuleType('torch'))
        assert ml_detector.is_ml_available() is False


# ---------------------------------------------------------------------------
# EmbeddingCache
# ---------------------------------------------------------------------------

class TestEmbeddingCache:
    """Tests for the on-disk embedding cache."""

    def test_set_and_get(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        cache = ml_detector.EmbeddingCache(temp_dir / 'cache.json')
        cache.set(str(target), [0.1, 0.2, 0.3])
        assert cache.get(str(target)) == [0.1, 0.2, 0.3]

    def test_miss_on_changed_mtime(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        cache = ml_detector.EmbeddingCache(temp_dir / 'cache.json')
        cache.set(str(target), [1.0])
        cache.cache[str(target)]['mtime'] = 0
        assert cache.get(str(target)) is None

    def test_expired_entry_is_ignored(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        cache = ml_detector.EmbeddingCache(temp_dir / 'cache.json')
        cache.set(str(target), [1.0])
        old = (datetime.now()
               - timedelta(days=ml_detector.CACHE_EXPIRY_DAYS + 1)).isoformat()
        cache.cache[str(target)]['timestamp'] = old
        assert cache.get(str(target)) is None

    def test_persistence_round_trip(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        cache = ml_detector.EmbeddingCache(temp_dir / 'cache.json')
        cache.set(str(target), [0.5, 0.5])
        cache.save()
        cache2 = ml_detector.EmbeddingCache(temp_dir / 'cache.json')
        assert cache2.get(str(target)) == [0.5, 0.5]

    def test_cleanup_removes_expired(self, temp_dir):
        cache = ml_detector.EmbeddingCache(temp_dir / 'cache.json')
        old = (datetime.now()
               - timedelta(days=ml_detector.CACHE_EXPIRY_DAYS + 1)).isoformat()
        cache.cache['old.jpg'] = {
            'embedding': [1.0], 'mtime': 0, 'timestamp': old}
        cache.cache['new.jpg'] = {
            'embedding': [1.0], 'mtime': 0,
            'timestamp': datetime.now().isoformat()}
        cache.cleanup()
        assert 'old.jpg' not in cache.cache
        assert 'new.jpg' in cache.cache


# ---------------------------------------------------------------------------
# Similarity math and clustering
# ---------------------------------------------------------------------------

class TestSimilarityMath:
    """Tests for cosine similarity, pair detection and clustering."""

    def test_cosine_identical(self):
        assert ml_detector.MLDuplicateDetector.cosine_similarity(
            [1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)

    def test_cosine_orthogonal(self):
        assert ml_detector.MLDuplicateDetector.cosine_similarity(
            [1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)

    def test_cosine_zero_vector(self):
        assert ml_detector.MLDuplicateDetector.cosine_similarity(
            [0.0, 0.0], [1.0, 0.0]) == 0.0

    def test_similar_pairs_pure_python(self, detector):
        embeddings = {
            'a.jpg': [1.0, 0.0],
            'b.jpg': [0.96, 0.28],  # unit vector, cosine 0.96 with a
            'c.jpg': [0.0, 1.0],
        }
        pairs = detector.similar_pairs(embeddings, threshold_pct=95.0)
        assert pairs == [('a.jpg', 'b.jpg')]

    def test_similar_pairs_torch_path(self, detector):
        detector._torch = FakeTorch()
        detector._device = 'cpu'
        embeddings = {
            'a.jpg': [1.0, 0.0],
            'b.jpg': [0.96, 0.28],  # unit vector, cosine 0.96 with a
            'c.jpg': [0.0, 1.0],
        }
        pairs = detector.similar_pairs(embeddings, threshold_pct=95.0)
        assert pairs == [('a.jpg', 'b.jpg')]

    def test_similar_pairs_needs_two_files(self, detector):
        assert detector.similar_pairs({'a.jpg': [1.0]}, 95.0) == []

    def test_cluster_files(self, detector):
        embeddings = {
            'a.jpg': [1.0, 0.0],
            'b.jpg': [1.0, 0.0],
            'c.jpg': [0.0, 1.0],
            'd.jpg': [0.0, 1.0],
        }
        groups = detector.cluster_files(embeddings, threshold_pct=99.0)
        assert sorted(sorted(g) for g in groups) == [
            ['a.jpg', 'b.jpg'], ['c.jpg', 'd.jpg']]


# ---------------------------------------------------------------------------
# Embedding extraction
# ---------------------------------------------------------------------------

class TestEmbeddingExtraction:
    """Tests for single-file embedding computation."""

    def test_unavailable_detector_returns_none(self, detector):
        assert detector.available is False
        assert detector.embedding_for('x.jpg') is None

    def test_decode_error_returns_none(self, detector):
        detector.available = True
        detector._torch = FakeTorch()
        with patch.object(
                ml_detector, 'WandImage', side_effect=RuntimeError('boom')):
            assert detector.embedding_for('broken.jpg') is None

    def _stub_inference(self, detector):
        """Patch a detector so compute_embeddings runs without a model."""
        detector.cache.get = lambda p: None
        detector.cache.set = MagicMock()
        detector._prepare_tensor = lambda p: object()
        detector._embed_tensors = MagicMock(
            side_effect=lambda tensors: [[1.0]] * len(tensors))
        return detector._embed_tensors

    def test_compute_embeddings_progress_and_stop(self, detector):
        paths = [f'f{i}.jpg' for i in range(5)]
        self._stub_inference(detector)
        calls = []
        result = detector.compute_embeddings(
            paths, progress=lambda d, t: calls.append((d, t)))
        assert set(result) == set(paths)
        assert calls[-1] == (5, 5)

        # Stops early when the stop flag is set
        calls.clear()
        result = detector.compute_embeddings(paths, is_stopped=lambda: True)
        assert result == {}

    def test_compute_embeddings_batches_inference(self, detector):
        detector._embed_batch_size = 2
        paths = [f'f{i}.jpg' for i in range(5)]
        embed_mock = self._stub_inference(detector)
        detector.compute_embeddings(paths)
        # 5 tensors with batch size 2 -> flushes of 2, 2 and 1
        assert [len(c.args[0]) for c in embed_mock.call_args_list] == [2, 2, 1]

    def test_compute_embeddings_uses_cache(self, detector, tmp_path):
        cached_file = tmp_path / 'cached.jpg'
        cached_file.write_bytes(b'x')
        cached_entry = [0.5, 0.5]
        detector.cache.get = (
            lambda p: cached_entry if p == str(cached_file) else None)
        detector.cache.set = MagicMock()
        detector._prepare_tensor = lambda p: object()
        detector._embed_tensors = MagicMock(
            side_effect=lambda tensors: [[1.0]] * len(tensors))

        result = detector.compute_embeddings([str(cached_file), 'new.jpg'])
        assert result[str(cached_file)] == cached_entry
        assert result['new.jpg'] == [1.0]
        # Only the cache miss went through the model
        assert detector._embed_tensors.call_count == 1


# ---------------------------------------------------------------------------
# Worker integration
# ---------------------------------------------------------------------------

class TestWorkerMLIntegration:
    """Tests for the ML stage inside ImageComparisonWorker."""

    def test_ml_stage_populates_embeddings(self, ml_worker, tmp_path):
        files = []
        for name in ('a.jpg', 'b.jpg'):
            path = tmp_path / name
            path.write_bytes(b'x' * 10)
            files.append(str(path))

        fake = MagicMock()
        fake.available = True
        fake.compute_embeddings.return_value = {
            f: [1.0, 0.0] for f in files}

        with patch.object(workers, 'MLDuplicateDetector', return_value=fake):
            ml_worker._run_ml_embedding_stage({'h': files})

        assert ml_worker._ml_embeddings == fake.compute_embeddings.return_value
        assert ml_worker.metrics.ml_embeddings == 2

    def test_ml_stage_noop_when_unavailable(self, ml_worker):
        fake = MagicMock()
        fake.available = False
        fake.init_error = RuntimeError('no torch')

        with patch.object(workers, 'MLDuplicateDetector', return_value=fake):
            ml_worker._run_ml_embedding_stage({'h': ['a.jpg', 'b.jpg']})

        assert ml_worker._ml_embeddings == {}
        assert ml_worker.metrics.ml_embeddings == 0

    def test_ml_stage_noop_on_init_failure(self, ml_worker):
        with patch.object(workers, 'MLDuplicateDetector',
                          side_effect=RuntimeError('import boom')):
            ml_worker._run_ml_embedding_stage({'h': ['a.jpg', 'b.jpg']})
        assert ml_worker._ml_embeddings == {}

    def test_cluster_groups_uses_ml_embeddings(self, ml_worker, tmp_path):
        files = {}
        for name in ('a.jpg', 'b.jpg', 'c.jpg'):
            path = tmp_path / name
            path.write_bytes(b'x' * 10)
            files[name] = str(path)

        ml_worker._ml_embeddings = {
            files['a.jpg']: [1.0, 0.0],
            files['b.jpg']: [1.0, 0.0],
            files['c.jpg']: [0.0, 1.0],
        }
        ml_worker._ml_detector = ml_detector.MLDuplicateDetector(
            cache_file=tmp_path / 'emb.json', autoload=False)
        ml_worker.ml_threshold = 99.0

        groups = ml_worker._cluster_groups(
            {'h1': [files['a.jpg']], 'h2': [files['b.jpg']],
             'h3': [files['c.jpg']]})
        assert groups == [[files['a.jpg'], files['b.jpg']]]

    def test_cluster_groups_hash_fallback(self, ml_worker, tmp_path):
        """Files without an embedding still cluster by hash."""
        files = {}
        for name in ('a.jpg', 'b.jpg', 'c.jpg', 'd.jpg'):
            path = tmp_path / name
            path.write_bytes(b'x' * 10)
            files[name] = str(path)

        # a has an embedding but matches nothing; c/d share a hash key
        ml_worker._ml_embeddings = {files['a.jpg']: [1.0, 0.0]}
        ml_worker._ml_detector = ml_detector.MLDuplicateDetector(
            cache_file=tmp_path / 'emb.json', autoload=False)

        groups = ml_worker._cluster_groups(
            {'h1': [files['a.jpg']], 'h2': [files['c.jpg'], files['d.jpg']]})
        assert groups == [[files['c.jpg'], files['d.jpg']]]

    def test_process_duplicates_ml_groups(self, ml_worker, tmp_path):
        """End-to-end: ML clusters feed the duplicate pipeline."""
        files = {}
        for name in ('a.jpg', 'b.jpg'):
            path = tmp_path / name
            path.write_bytes(b'x' * 10)
            files[name] = str(path)

        ml_worker._ml_embeddings = {
            files['a.jpg']: [1.0, 0.0],
            files['b.jpg']: [1.0, 0.0],
        }
        ml_worker._ml_detector = ml_detector.MLDuplicateDetector(
            cache_file=tmp_path / 'emb.json', autoload=False)
        ml_worker.ml_threshold = 99.0

        dups = ml_worker._process_duplicates(
            {'h1': [files['a.jpg']], 'h2': [files['b.jpg']]})
        assert len(dups) == 1


# ---------------------------------------------------------------------------
# Extended image format support
# ---------------------------------------------------------------------------

class TestSupportedFormats:
    """Tests for the extended SUPPORTED_IMAGE_EXTENSIONS set."""

    def test_original_formats_kept(self):
        for ext in ('.jpg', '.jpeg', '.png', '.tiff', '.tif', '.webp',
                    '.psd', '.gif', '.bmp'):
            assert ext in workers.SUPPORTED_IMAGE_EXTENSIONS

    @pytest.mark.parametrize('ext', [
        '.heic', '.heif', '.avif', '.jxl', '.jp2', '.j2k', '.jxr',
        '.exr', '.hdr',
        '.cr2', '.cr3', '.nef', '.arw', '.dng', '.orf', '.rw2',
        '.pef', '.raf', '.srw',
        '.ico', '.tga', '.dds', '.pcx',
        '.svg', '.eps', '.wmf', '.emf',
    ])
    def test_new_formats_supported(self, ext):
        assert ext in workers.SUPPORTED_IMAGE_EXTENSIONS

    def test_get_image_files_picks_new_formats(self, ml_worker, tmp_path):
        for name in ('photo.heic', 'scan.jp2', 'raw.dng', 'vector.svg',
                     'doc.txt'):
            (tmp_path / name).write_bytes(b'x')

        found = set(ml_worker._get_image_files(str(tmp_path)))
        assert str(tmp_path / 'photo.heic') in found
        assert str(tmp_path / 'scan.jp2') in found
        assert str(tmp_path / 'raw.dng') in found
        assert str(tmp_path / 'vector.svg') in found
        assert str(tmp_path / 'doc.txt') not in found

    def test_get_image_files_non_recursive(self, tmp_path):
        sub = tmp_path / 'sub'
        sub.mkdir()
        (tmp_path / 'a.avif').write_bytes(b'x')
        (sub / 'b.avif').write_bytes(b'x')

        worker = workers.ImageComparisonWorker(
            folder=str(tmp_path), recursive=False,
            progress_file=tmp_path / 'p.bin')
        found = worker._get_image_files(str(tmp_path))
        assert found == [str(tmp_path / 'a.avif')]
