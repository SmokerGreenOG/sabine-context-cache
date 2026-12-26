"""
SQLite-based cache database for storing file metadata, summaries, and change history.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1

CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rel_path TEXT UNIQUE NOT NULL,
    abs_path TEXT,
    file_hash TEXT,
    file_size INTEGER,
    language TEXT DEFAULT 'unknown',
    category TEXT DEFAULT 'other',
    extension TEXT,
    last_indexed REAL,
    last_modified REAL,
    summary_version INTEGER DEFAULT 1,
    short_summary TEXT,
    detailed_summary TEXT,
    symbols TEXT,          -- JSON array of symbols
    imports TEXT,          -- JSON array of imports/dependencies
    risk_notes TEXT,       -- JSON array of risk findings
    relevance_tags TEXT,   -- JSON array of tags
    relationships TEXT,    -- JSON array of {target, type}
    is_deleted INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS scan_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_time REAL,
    total_files INTEGER,
    unchanged INTEGER,
    changed INTEGER,
    new_files INTEGER,
    deleted_files INTEGER,
    cache_reuse_pct REAL,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS scan_changes (
    scan_id INTEGER NOT NULL REFERENCES scan_history(id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    change_type TEXT NOT NULL,
    PRIMARY KEY (scan_id, rel_path, change_type)
);
CREATE INDEX IF NOT EXISTS idx_scan_changes_scan ON scan_changes(scan_id);

CREATE TABLE IF NOT EXISTS context_packs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    mode TEXT,
    query TEXT,
    created REAL,
    token_estimate INTEGER,
    token_budget INTEGER,
    file_count INTEGER,
    output_path TEXT
);

CREATE INDEX IF NOT EXISTS idx_files_hash ON files(file_hash);
CREATE INDEX IF NOT EXISTS idx_files_category ON files(category);
CREATE INDEX IF NOT EXISTS idx_files_language ON files(language);
CREATE INDEX IF NOT EXISTS idx_files_path ON files(rel_path);
CREATE INDEX IF NOT EXISTS idx_files_deleted ON files(is_deleted);

CREATE TABLE IF NOT EXISTS generation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT UNIQUE,
    total_files INTEGER,
    source_hash TEXT,
    timestamp REAL
);
"""


class CacheDB:
    """Manages the SQLite cache database."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self._conn: Optional[sqlite3.Connection] = None

    def connect(self) -> sqlite3.Connection:
        """Get or create a database connection."""
        if self._conn is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        return self._conn

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def _get_connection(self) -> sqlite3.Connection:
        """Return the active connection (transaction or normal)."""
        if hasattr(self, '_transaction_conn') and self._transaction_conn is not None:
            return self._transaction_conn
        return self.connect()

    def _commit_if_needed(self, conn) -> None:
        """Commit only if no active transaction is in progress."""
        if not hasattr(self, '_transaction_conn') or self._transaction_conn is None:
            conn.commit()

    def transaction(self):
        """SQLite transaction context manager. Commits on success, rolls back on error."""
        from contextlib import contextmanager

        @contextmanager
        def _transaction():
            if hasattr(self, '_transaction_conn') and self._transaction_conn is not None:
                raise RuntimeError("Nested transactions not supported")
            conn = self.connect()
            self._transaction_conn = conn
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                self._transaction_conn = None

        return _transaction()

    def initialize(self) -> None:
        """Create tables if they don't exist."""
        conn = self.connect()
        conn.executescript(CREATE_TABLES_SQL)
        # Set schema version
        existing = conn.execute(
            "SELECT version FROM schema_version"
        ).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO schema_version (version) VALUES (?)",
                (SCHEMA_VERSION,),
            )
        conn.execute("UPDATE files SET abs_path=NULL WHERE abs_path IS NOT NULL")
        conn.commit()

    # --- File operations ---

    def upsert_file(self, data: dict[str, Any]) -> None:
        """Insert or update a file record."""
        conn = self._get_connection()
        conn.execute(
            """
            INSERT INTO files
                (rel_path, abs_path, file_hash, file_size, language, category,
                 extension, last_indexed, last_modified, summary_version,
                 short_summary, detailed_summary, symbols, imports,
                 risk_notes, relevance_tags, relationships, is_deleted)
            VALUES
                (:rel_path, NULL, :file_hash, :file_size, :language, :category,
                 :extension, :last_indexed, :last_modified, :summary_version,
                 :short_summary, :detailed_summary, :symbols, :imports,
                 :risk_notes, :relevance_tags, :relationships, 0)
            ON CONFLICT(rel_path) DO UPDATE SET
                abs_path = NULL,
                file_hash = excluded.file_hash,
                file_size = excluded.file_size,
                language = excluded.language,
                category = excluded.category,
                extension = excluded.extension,
                last_indexed = excluded.last_indexed,
                last_modified = excluded.last_modified,
                summary_version = excluded.summary_version,
                short_summary = excluded.short_summary,
                detailed_summary = excluded.detailed_summary,
                symbols = excluded.symbols,
                imports = excluded.imports,
                risk_notes = excluded.risk_notes,
                relevance_tags = excluded.relevance_tags,
                relationships = excluded.relationships,
                is_deleted = 0
            """,
            data,
        )
        self._commit_if_needed(conn)

    def update_file_summaries(self, rel_path: str, summaries: dict[str, Any]) -> None:
        """Update generated summaries through the transaction-aware database layer."""
        conn = self._get_connection()
        conn.execute(
            """
            UPDATE files SET
                short_summary = ?,
                detailed_summary = ?,
                symbols = ?,
                imports = ?,
                risk_notes = ?,
                relevance_tags = ?,
                summary_version = summary_version + 1
            WHERE rel_path = ?
            """,
            (
                summaries["short_summary"],
                summaries["detailed_summary"],
                summaries["symbols"],
                summaries["imports"],
                summaries["risk_notes"],
                summaries["relevance_tags"],
                rel_path,
            ),
        )
        self._commit_if_needed(conn)

    def update_file_relationships(self, rel_path: str, relationships: str) -> None:
        """Update serialized relationships without bypassing an active transaction."""
        conn = self._get_connection()
        conn.execute(
            "UPDATE files SET relationships = ? WHERE rel_path = ?",
            (relationships, rel_path),
        )
        self._commit_if_needed(conn)

    def get_file(self, rel_path: str) -> Optional[dict[str, Any]]:
        """Get a file record by relative path."""
        conn = self.connect()
        row = conn.execute(
            "SELECT * FROM files WHERE rel_path = ? AND is_deleted = 0",
            (rel_path,),
        ).fetchone()
        return dict(row) if row else None

    def get_file_hash(self, rel_path: str) -> Optional[str]:
        """Get only the stored hash for a file."""
        conn = self.connect()
        row = conn.execute(
            "SELECT file_hash FROM files WHERE rel_path = ? AND is_deleted = 0",
            (rel_path,),
        ).fetchone()
        return row["file_hash"] if row else None

    def active_paths(self) -> set[str]:
        rows = self._get_connection().execute("SELECT rel_path FROM files WHERE is_deleted = 0")
        return {row["rel_path"] for row in rows}

    def get_snapshot(self) -> dict[str, Optional[str]]:
        """Include metadata-only rows so missing hashes never imply deletion."""
        rows = self._get_connection().execute(
            "SELECT rel_path, file_hash FROM files WHERE is_deleted = 0"
        )
        return {row["rel_path"]: row["file_hash"] for row in rows}

    def get_all_hashes(self) -> dict[str, str]:
        """Get all non-deleted file hashes."""
        conn = self.connect()
        rows = conn.execute(
            "SELECT rel_path, file_hash FROM files WHERE is_deleted = 0 AND file_hash IS NOT NULL"
        ).fetchall()
        return {row["rel_path"]: row["file_hash"] for row in rows}

    def mark_deleted(self, rel_path: str) -> None:
        """Mark a file as deleted."""
        conn = self.connect()
        conn.execute(
            "UPDATE files SET is_deleted = 1 WHERE rel_path = ?",
            (rel_path,),
        )
        self._commit_if_needed(conn)

    def get_files_by_category(self, category: str) -> list[dict[str, Any]]:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE category = ? AND is_deleted = 0",
            (category,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_files_by_language(self, language: str) -> list[dict[str, Any]]:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE language = ? AND is_deleted = 0",
            (language,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_recently_changed(self, limit: int = 20) -> list[dict[str, Any]]:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE is_deleted = 0 ORDER BY last_modified DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_large_files(self, limit: int = 10) -> list[dict[str, Any]]:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE is_deleted = 0 ORDER BY file_size DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def count_files(self) -> int:
        conn = self.connect()
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM files WHERE is_deleted = 0"
        ).fetchone()
        return row["cnt"] if row else 0

    def count_by_category(self) -> dict[str, int]:
        conn = self.connect()
        rows = conn.execute(
            "SELECT category, COUNT(*) as cnt FROM files WHERE is_deleted = 0 GROUP BY category"
        ).fetchall()
        return {r["category"]: r["cnt"] for r in rows}

    def search_files(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        """Search files by path, summary, or symbols (LIKE search)."""
        conn = self._get_connection()
        like = f"%{query}%"
        rows = conn.execute(
            """
            SELECT * FROM files
            WHERE is_deleted = 0
              AND (rel_path LIKE ? OR short_summary LIKE ? OR detailed_summary LIKE ? OR symbols LIKE ?)
            LIMIT ?
            """,
            (like, like, like, like, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def find_by_hash(self, file_hash: str) -> list[dict[str, Any]]:
        """Find all files with a given hash."""
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE file_hash = ? AND is_deleted = 0",
            (file_hash,),
        ).fetchall()
        return [dict(r) for r in rows]

    # --- Scan history ---

    def record_scan(self, summary: dict[str, Any]) -> int:
        # A history header without its complete change-set is unusable.  When
        # called from a larger cache update, join that transaction so the full
        # update remains atomic; otherwise start our own transaction.
        def write(connection) -> int:
            cursor = connection.execute(
                """
                INSERT INTO scan_history
                    (scan_time, total_files, unchanged, changed, new_files,
                     deleted_files, cache_reuse_pct, summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(), summary.get("total", 0), summary.get("unchanged", 0),
                    summary.get("changed", 0), summary.get("new", 0), summary.get("deleted", 0),
                    summary.get("cache_reuse_pct", 0), json.dumps(summary),
                ),
            )
            scan_id = int(cursor.lastrowid)
            for change_type, key in (
                ("changed", "changed_files"), ("new", "new_files"), ("deleted", "deleted_files")
            ):
                for rel_path in summary.get(key, []):
                    connection.execute(
                        "INSERT OR IGNORE INTO scan_changes(scan_id,rel_path,change_type) VALUES(?,?,?)",
                        (scan_id, rel_path, change_type),
                    )
            return scan_id

        active = getattr(self, "_transaction_conn", None)
        if active is not None:
            return write(active)
        with self.transaction():
            return write(self._get_connection())

    def get_scan_history(self, limit: int = 5) -> list[dict[str, Any]]:
        conn = self.connect()
        rows = conn.execute(
            "SELECT * FROM scan_history ORDER BY scan_time DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_last_scan_changes(self) -> list[dict[str, Any]]:
        """Return the exact immutable changed/new/deleted set from the last scan."""
        conn = self.connect()
        latest = conn.execute("SELECT id FROM scan_history ORDER BY id DESC LIMIT 1").fetchone()
        if not latest:
            return []
        rows = conn.execute(
            """
            SELECT c.rel_path,c.change_type,f.language,f.category,f.short_summary,f.risk_notes
            FROM scan_changes c LEFT JOIN files f ON f.rel_path=c.rel_path
            WHERE c.scan_id=? ORDER BY c.change_type,c.rel_path
            """,
            (latest["id"],),
        ).fetchall()
        return [dict(row) for row in rows]

    # --- Context packs ---

    def save_pack(self, data: dict[str, Any]) -> int:
        conn = self._get_connection()
        cursor = conn.execute(
            """
            INSERT INTO context_packs
                (name, mode, query, created, token_estimate, token_budget, file_count, output_path)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.get("name", ""),
                data.get("mode", ""),
                data.get("query", ""),
                time.time(),
                data.get("token_estimate", 0),
                data.get("token_budget", 0),
                data.get("file_count", 0),
                data.get("output_path", ""),
            ),
        )
        self._commit_if_needed(conn)
        return cursor.lastrowid

    # --- v6 compatibility methods for pim_cache_service ---

    def record_generation(self, generation_id: str, total_files: int, source_hash: str) -> None:
        """Record a generation snapshot."""
        conn = self._get_connection()
        conn.execute(
            """INSERT OR REPLACE INTO generation_history (generation_id, total_files, source_hash, timestamp)
               VALUES (?, ?, ?, ?)""",
            (generation_id, total_files, source_hash, time.time()),
        )
        self._commit_if_needed(conn)

    def latest_generation(self) -> dict | None:
        """Get the most recent generation record."""
        conn = self._get_connection()
        row = conn.execute(
            "SELECT * FROM generation_history ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def get_packs(self, limit: int = 10) -> list[dict[str, Any]]:
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT * FROM context_packs ORDER BY created DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # --- Maintenance ---

    def clean_deleted(self) -> int:
        """Permanently remove records marked as deleted."""
        conn = self._get_connection()
        cursor = conn.execute("DELETE FROM files WHERE is_deleted = 1")
        self._commit_if_needed(conn)
        return cursor.rowcount

    def count_deleted(self) -> int:
        """Count records marked as deleted."""
        conn = self.connect()
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM files WHERE is_deleted = 1"
        ).fetchone()
        return row["cnt"] if row else 0

    def vacuum(self) -> None:
        conn = self.connect()
        conn.execute("VACUUM")
