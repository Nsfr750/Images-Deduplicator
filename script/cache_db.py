"""
SQLite-backed cache store for large image collections.

Replaces the monolithic JSON cache files with an indexed SQLite database:
lookups are O(log n) instead of a full-file parse, writes are buffered and
committed in a single transaction, and expired entries are removed with a
single ``DELETE`` statement.
"""
import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Union

from script.logger import logger

# ISO timestamps are lexicographically ordered; this GLOB drops malformed rows
ISO_GLOB = '????-??-??T??:??:??*'


class SQLiteCache:
    """Key/value cache of per-file entries stored in a SQLite database.

    Each entry is a JSON-serialized dict containing a caller-defined
    payload plus ``mtime`` and ``timestamp`` fields managed by this class.

    Args:
        cache_file: Logical cache path — the SQLite file is derived by
            replacing the suffix with ``.db``; a sibling legacy ``.json``
            file is imported automatically on first use.
        expiry_days: Number of days entries are kept (default: 7).
        legacy_key: Top-level key holding the entries in the legacy JSON
            file (e.g. ``'hashes'``); when None no migration is attempted.
    """

    def __init__(self, cache_file: Union[str, Path], expiry_days: int = 7,
                 legacy_key: Optional[str] = None):
        self.cache_file = Path(cache_file)
        self.db_file = self.cache_file.with_suffix('.db')
        self.expiry_days = expiry_days
        self._legacy_key = legacy_key
        self.db_file.parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(str(self.db_file))

        # Write buffer — flushed to the DB by save(); exposed for tests
        self.pending: Dict[str, Dict] = {}

        self._init_schema()
        self._migrate_legacy_json()
        self.cleanup()

    def _init_schema(self) -> None:
        """Create the cache tables and indexes if they do not exist."""
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    path TEXT PRIMARY KEY,
                    data TEXT NOT NULL,
                    timestamp TEXT
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_entries_timestamp
                    ON entries(timestamp);
                """
            )

    def _migrate_legacy_json(self) -> None:
        """Import entries from the sibling legacy JSON cache once."""
        if not self._legacy_key or not self.cache_file.exists():
            return
        done = self._conn.execute(
            "SELECT value FROM meta WHERE key='json_migrated'"
        ).fetchone()
        if done:
            return
        try:
            with open(self.cache_file, 'r', encoding='utf-8') as f:
                entries = json.load(f).get(self._legacy_key, {})
        except (json.JSONDecodeError, IOError) as e:
            logger.warning(f"Failed to read legacy cache {self.cache_file}: {e}")
            entries = {}

        if entries:
            rows = [
                (path, json.dumps(entry), entry.get('timestamp'))
                for path, entry in entries.items() if isinstance(entry, dict)
            ]
            with self._conn:
                self._conn.executemany(
                    "INSERT OR IGNORE INTO entries(path, data, timestamp) "
                    "VALUES (?, ?, ?)", rows)
            logger.info(
                f"Migrated {len(rows)} entries from {self.cache_file.name} "
                f"to {self.db_file.name}")

        with self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES "
                "('json_migrated', '1')")

    def get(self, file_path: str) -> Optional[Dict]:
        """Get the cache entry for a file path, validating mtime and expiry.

        Args:
            file_path: Path of the cached file

        Returns:
            The entry dict, or None on miss/expiry/unreadable file
        """
        try:
            entry = self.pending.get(file_path)
            if entry is None:
                row = self._conn.execute(
                    "SELECT data FROM entries WHERE path = ?",
                    (file_path,)).fetchone()
                if not row:
                    return None
                entry = json.loads(row[0])

            # Check if the file has been modified since caching
            if entry.get('mtime') != os.path.getmtime(file_path):
                return None

            # Check if the entry is expired
            cache_time = datetime.fromisoformat(entry['timestamp'])
            if datetime.now() - cache_time > timedelta(days=self.expiry_days):
                return None

            return entry

        except (OSError, KeyError, ValueError, sqlite3.Error) as e:
            logger.debug(f"Cache miss for {file_path}: {e}")
            return None

    def set(self, file_path: str, payload: Dict) -> None:
        """Buffer a cache entry for a file path (flushed by save()).

        ``mtime`` and ``timestamp`` are filled in automatically.

        Args:
            file_path: Path of the cached file
            payload: Caller-defined data to store (must be JSON-safe)
        """
        try:
            self.pending[file_path] = {
                **payload,
                'mtime': os.path.getmtime(file_path),
                'timestamp': datetime.now().isoformat(),
            }
        except OSError as e:
            logger.warning(f"Failed to cache entry for {file_path}: {e}")

    def set_entry(self, file_path: str, entry: Dict) -> None:
        """Buffer a complete entry as-is (used by migrations and tests)."""
        self.pending[file_path] = dict(entry)

    def save(self) -> None:
        """Flush buffered entries to the database in one transaction."""
        if not self.pending:
            return
        rows = [
            (path, json.dumps(entry), entry.get('timestamp'))
            for path, entry in self.pending.items()
        ]
        try:
            with self._conn:
                self._conn.executemany(
                    "INSERT OR REPLACE INTO entries(path, data, timestamp) "
                    "VALUES (?, ?, ?)", rows)
            self.pending.clear()
        except sqlite3.Error as e:
            logger.warning(f"Failed to save cache {self.db_file}: {e}")

    def cleanup(self) -> None:
        """Remove expired (or malformed) entries from buffer and database."""
        cutoff = (datetime.now() - timedelta(days=self.expiry_days)).isoformat()
        try:
            with self._conn:
                cur = self._conn.execute(
                    "DELETE FROM entries WHERE timestamp < ? "
                    "OR timestamp IS NULL OR timestamp NOT GLOB ?",
                    (cutoff, ISO_GLOB))
            if cur.rowcount:
                logger.debug(
                    f"Cleaned up {cur.rowcount} expired cache entries in "
                    f"{self.db_file.name}")
        except sqlite3.Error as e:
            logger.warning(f"Failed to clean cache {self.db_file}: {e}")

        # Purge expired buffered entries as well
        expired = []
        for path, entry in self.pending.items():
            try:
                if entry.get('timestamp', '') < cutoff:
                    expired.append(path)
            except (KeyError, TypeError):
                expired.append(path)
        for path in expired:
            self.pending.pop(path, None)

    def keys(self) -> List[str]:
        """Return all cached paths (buffered and stored)."""
        rows = self._conn.execute("SELECT path FROM entries").fetchall()
        return sorted(set(self.pending) | {row[0] for row in rows})

    def close(self) -> None:
        """Flush pending entries and close the database connection."""
        try:
            self.save()
            self._conn.close()
        except sqlite3.Error:
            pass
