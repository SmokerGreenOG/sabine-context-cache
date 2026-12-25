"""
Tests for the cache_db module.
"""

import tempfile
from pathlib import Path

import pytest

from context_cache.cache_db import CacheDB


@pytest.fixture
def db():
    """Create a temporary database."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test.db"
        cache = CacheDB(db_path)
        cache.initialize()
        yield cache
        cache.close()


def test_initialize(db):
    """Database should initialize without errors."""
    conn = db.connect()
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    table_names = {r["name"] for r in tables}
    assert "files" in table_names
    assert "scan_history" in table_names
    assert "context_packs" in table_names


def test_upsert_and_get_file(db):
    """Should insert and retrieve file records."""
    db.upsert_file({
        "rel_path": "src/main.py",
        "abs_path": "/proj/src/main.py",
        "file_hash": "abc123",
        "file_size": 100,
        "language": "Python",
        "category": "source",
        "extension": ".py",
        "last_indexed": 1234567890,
        "last_modified": 1234567890,
        "summary_version": 1,
        "short_summary": "Main entry point",
        "detailed_summary": "The main module",
        "symbols": '{"functions":["main"]}',
        "imports": '["os","sys"]',
        "risk_notes": "[]",
        "relevance_tags": '["cli"]',
        "relationships": "[]",
    })

    f = db.get_file("src/main.py")
    assert f is not None
    assert f["rel_path"] == "src/main.py"
    assert f["file_hash"] == "abc123"
    assert f["language"] == "Python"
    assert f["short_summary"] == "Main entry point"


def test_upsert_update(db):
    """Upsert should update existing records."""
    db.upsert_file({
        "rel_path": "src/main.py",
        "abs_path": "/proj/src/main.py",
        "file_hash": "old",
        "file_size": 100,
        "language": "Python",
        "category": "source",
        "extension": ".py",
        "last_indexed": 1,
        "last_modified": 1,
        "summary_version": 1,
        "short_summary": None,
        "detailed_summary": None,
        "symbols": "{}",
        "imports": "[]",
        "risk_notes": "[]",
        "relevance_tags": "[]",
        "relationships": "[]",
    })

    # Update
    db.upsert_file({
        "rel_path": "src/main.py",
        "abs_path": "/proj/src/main.py",
        "file_hash": "new",
        "file_size": 200,
        "language": "Python",
        "category": "source",
        "extension": ".py",
        "last_indexed": 2,
        "last_modified": 2,
        "summary_version": 2,
        "short_summary": "Updated",
        "detailed_summary": None,
        "symbols": "{}",
        "imports": "[]",
        "risk_notes": "[]",
        "relevance_tags": "[]",
        "relationships": "[]",
    })

    f = db.get_file("src/main.py")
    assert f["file_hash"] == "new"
    assert f["file_size"] == 200
    assert f["short_summary"] == "Updated"


def test_mark_deleted(db):
    """Should mark files as deleted."""
    db.upsert_file({
        "rel_path": "src/old.py",
        "abs_path": "/proj/src/old.py",
        "file_hash": "abc",
        "file_size": 50,
        "language": "Python",
        "category": "source",
        "extension": ".py",
        "last_indexed": 1,
        "last_modified": 1,
        "summary_version": 1,
        "short_summary": None,
        "detailed_summary": None,
        "symbols": "{}",
        "imports": "[]",
        "risk_notes": "[]",
        "relevance_tags": "[]",
        "relationships": "[]",
    })

    db.mark_deleted("src/old.py")
    assert db.get_file("src/old.py") is None
    assert db.count_deleted() == 1


def test_get_all_hashes(db):
    """Should return all non-deleted file hashes."""
    db.upsert_file({
        "rel_path": "a.py", "abs_path": "/a.py", "file_hash": "h1",
        "file_size": 10, "language": "Python", "category": "source",
        "extension": ".py", "last_indexed": 1, "last_modified": 1,
        "summary_version": 1, "short_summary": None, "detailed_summary": None,
        "symbols": "{}", "imports": "[]", "risk_notes": "[]",
        "relevance_tags": "[]", "relationships": "[]",
    })
    db.upsert_file({
        "rel_path": "b.py", "abs_path": "/b.py", "file_hash": "h2",
        "file_size": 20, "language": "Python", "category": "source",
        "extension": ".py", "last_indexed": 1, "last_modified": 1,
        "summary_version": 1, "short_summary": None, "detailed_summary": None,
        "symbols": "{}", "imports": "[]", "risk_notes": "[]",
        "relevance_tags": "[]", "relationships": "[]",
    })

    hashes = db.get_all_hashes()
    assert len(hashes) == 2
    assert hashes["a.py"] == "h1"
    assert hashes["b.py"] == "h2"


def test_count_by_category(db):
    """Should count files by category."""
    _insert_minimal(db, "a.py", category="source")
    _insert_minimal(db, "b.py", category="source")
    _insert_minimal(db, "c.md", category="docs")

    counts = db.count_by_category()
    assert counts.get("source") == 2
    assert counts.get("docs") == 1


def test_search_files(db):
    """Should search files by path and summary."""
    _insert_minimal(db, "src/auth/login.py", short_summary="Login handler")
    _insert_minimal(db, "src/main.py", short_summary="Main entry")
    _insert_minimal(db, "README.md", short_summary="Documentation")

    results = db.search_files("login")
    assert len(results) >= 1
    assert results[0]["rel_path"] == "src/auth/login.py"


def test_clean_deleted(db):
    """Should permanently remove deleted records."""
    _insert_minimal(db, "a.py")
    _insert_minimal(db, "b.py")

    db.mark_deleted("a.py")
    assert db.count_deleted() == 1

    removed = db.clean_deleted()
    assert removed == 1
    assert db.count_deleted() == 0


def _insert_minimal(db, rel_path, **kwargs):
    db.upsert_file({
        "rel_path": rel_path,
        "abs_path": f"/{rel_path}",
        "file_hash": kwargs.get("file_hash", "abc"),
        "file_size": kwargs.get("file_size", 100),
        "language": kwargs.get("language", "Python"),
        "category": kwargs.get("category", "source"),
        "extension": kwargs.get("extension", ".py"),
        "last_indexed": 1,
        "last_modified": 1,
        "summary_version": 1,
        "short_summary": kwargs.get("short_summary"),
        "detailed_summary": kwargs.get("detailed_summary"),
        "symbols": "{}",
        "imports": "[]",
        "risk_notes": "[]",
        "relevance_tags": "[]",
        "relationships": "[]",
    })
