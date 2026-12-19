"""
Tests for script/cache_db.py — the SQLite-backed cache store used by
HashCache and EmbeddingCache, including legacy JSON migration.
"""
import json
import sqlite3
import shutil
import sys
import tempfile
import pytest
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).parent.parent))
from script.cache_db import SQLiteCache  # noqa: E402


@pytest.fixture
def temp_dir():
    """Create and return a temporary directory for testing."""
    directory = Path(tempfile.mkdtemp())
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


def _make_store(temp_dir, **kwargs):
    kwargs.setdefault('legacy_key', 'hashes')
    return SQLiteCache(temp_dir / 'cache.json', **kwargs)


class TestSQLiteCache:
    """Tests for the SQLite cache backend."""

    def test_db_file_derived_from_json_name(self, temp_dir):
        store = _make_store(temp_dir)
        assert store.db_file == temp_dir / 'cache.db'
        assert store.db_file.exists()
        store.close()

    def test_set_get_pending(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        store = _make_store(temp_dir)
        store.set(str(target), {'phash': 'p', 'ahash': 'a'})
        entry = store.get(str(target))
        assert entry['phash'] == 'p'
        assert entry['ahash'] == 'a'
        assert 'mtime' in entry and 'timestamp' in entry
        store.close()

    def test_persistence_across_instances(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        store = _make_store(temp_dir)
        store.set(str(target), {'phash': 'p'})
        store.save()
        store.close()

        store2 = _make_store(temp_dir)
        assert store2.get(str(target))['phash'] == 'p'
        store2.close()

    def test_get_missing_file_entry(self, temp_dir):
        store = _make_store(temp_dir)
        assert store.get(str(temp_dir / 'nope.jpg')) is None
        store.close()

    def test_miss_on_changed_mtime(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        store = _make_store(temp_dir)
        store.set(str(target), {'phash': 'p'})
        store.pending[str(target)]['mtime'] = 0
        assert store.get(str(target)) is None
        store.close()

    def test_expired_entry_is_ignored(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x' * 10)
        store = _make_store(temp_dir)
        store.set(str(target), {'phash': 'p'})
        old = (datetime.now() - timedelta(days=8)).isoformat()
        store.pending[str(target)]['timestamp'] = old
        assert store.get(str(target)) is None
        store.close()

    def test_cleanup_removes_expired_from_db_and_buffer(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x')
        store = _make_store(temp_dir)
        old = (datetime.now() - timedelta(days=8)).isoformat()
        store.set_entry('old.jpg', {
            'phash': 'p', 'mtime': 0, 'timestamp': old})
        store.set_entry('malformed.jpg', {'phash': 'p', 'timestamp': 'bogus'})
        store.set(str(target), {'phash': 'p'})
        store.save()

        store.cleanup()

        assert 'old.jpg' not in store.keys()
        assert 'malformed.jpg' not in store.keys()
        assert str(target) in store.keys()
        store.close()

    def test_cleanup_purges_expired_pending(self, temp_dir):
        store = _make_store(temp_dir)
        old = (datetime.now() - timedelta(days=8)).isoformat()
        store.set_entry('old.jpg', {'phash': 'p', 'timestamp': old})
        store.cleanup()
        assert 'old.jpg' not in store.pending
        store.close()

    def test_save_is_incremental(self, temp_dir):
        """Two saves must not wipe earlier rows (unlike JSON rewrites)."""
        a = temp_dir / 'a.jpg'
        b = temp_dir / 'b.jpg'
        a.write_bytes(b'x')
        b.write_bytes(b'x')
        store = _make_store(temp_dir)
        store.set(str(a), {'phash': 'a'})
        store.save()
        store.set(str(b), {'phash': 'b'})
        store.save()
        assert store.get(str(a))['phash'] == 'a'
        assert store.get(str(b))['phash'] == 'b'
        store.close()

    def test_legacy_json_migration(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x')
        mtime = target.stat().st_mtime
        legacy = temp_dir / 'legacy.json'
        legacy.write_text(json.dumps({'hashes': {
            str(target): {
                'phash': 'PH', 'ahash': 'AH',
                'mtime': mtime,
                'timestamp': datetime.now().isoformat(),
            }}}))
        store = SQLiteCache(legacy, legacy_key='hashes')
        entry = store.get(str(target))
        assert entry['phash'] == 'PH'
        assert entry['ahash'] == 'AH'
        store.close()

    def test_legacy_json_migrated_once(self, temp_dir):
        legacy = temp_dir / 'legacy.json'
        legacy.write_text(json.dumps({'hashes': {
            'x.jpg': {'phash': 'p', 'ahash': 'a',
                      'mtime': 0, 'timestamp': 'bogus'}}}))
        store = SQLiteCache(legacy, legacy_key='hashes')
        store.close()

        # Second open: meta flag prevents re-import; drop the json to be sure
        legacy.unlink()
        store2 = SQLiteCache(legacy, legacy_key='hashes')
        rows = store2._conn.execute("SELECT COUNT(*) FROM entries").fetchone()
        store2.close()
        assert rows[0] == 0  # 'bogus' timestamp was cleaned up, not reimported

    def test_corrupt_legacy_json_is_ignored(self, temp_dir):
        legacy = temp_dir / 'corrupt.json'
        legacy.write_text('not json')
        store = SQLiteCache(legacy, legacy_key='hashes')  # must not raise
        assert store.keys() == []
        store.close()

    def test_keys_union_of_pending_and_db(self, temp_dir):
        target = temp_dir / 'img.jpg'
        target.write_bytes(b'x')
        store = _make_store(temp_dir)
        store.set(str(target), {'phash': 'p'})
        store.save()
        store.set_entry('pending.jpg', {'phash': 'q', 'mtime': 0,
                                        'timestamp': datetime.now().isoformat()})
        assert store.keys() == sorted(['pending.jpg', str(target)])
        store.close()
