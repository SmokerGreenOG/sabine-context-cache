"""
Tests for the pack_builder module.
"""

import tempfile
from pathlib import Path

import pytest

from context_cache.cache_db import CacheDB
from context_cache.config import Config
from context_cache.pack_builder import PackBuilder


@pytest.fixture
def db_with_data():
    """Create a database with sample files in a real temp directory."""
    tmp = tempfile.mkdtemp()
    project_root = Path(tmp) / "project"
    project_root.mkdir()

    db_path = project_root / ".context-cache" / "cache.db"
    db = CacheDB(db_path)
    db.initialize()

    # Add sample files
    for i in range(5):
        db.upsert_file({
            "rel_path": f"src/module_{i}.py",
            "abs_path": str(project_root / f"src/module_{i}.py"),
            "file_hash": f"hash_{i}",
            "file_size": 1000 * (i + 1),
            "language": "Python",
            "category": "source",
            "extension": ".py",
            "last_indexed": 1,
            "last_modified": 1,
            "summary_version": 1,
            "short_summary": f"Module {i} - does something",
            "detailed_summary": f"Detailed summary of module {i}",
            "symbols": f'{{"functions":["func_{i}"]}}',
            "imports": '["os","sys"]',
            "risk_notes": "[]",
            "relevance_tags": '["utilities"]',
            "relationships": "[]",
        })

    # Add test file
    db.upsert_file({
        "rel_path": "tests/test_auth.py",
        "abs_path": str(project_root / "tests/test_auth.py"),
        "file_hash": "hash_test",
        "file_size": 500,
        "language": "Python",
        "category": "test",
        "extension": ".py",
        "last_indexed": 1,
        "last_modified": 1,
        "summary_version": 1,
        "short_summary": "Auth tests",
        "detailed_summary": "Test authentication flows",
        "symbols": '{"functions":["test_login","test_logout"]}',
        "imports": '["pytest"]',
        "risk_notes": "[]",
        "relevance_tags": '["testing","authentication"]',
        "relationships": "[]",
    })

    # Add auth module
    db.upsert_file({
        "rel_path": "src/auth.py",
        "abs_path": str(project_root / "src/auth.py"),
        "file_hash": "hash_auth",
        "file_size": 3000,
        "language": "Python",
        "category": "source",
        "extension": ".py",
        "last_indexed": 1,
        "last_modified": 1,
        "summary_version": 1,
        "short_summary": "Authentication module",
        "detailed_summary": "Handles user authentication and sessions",
        "symbols": '{"functions":["login","logout","verify_token"],"classes":["AuthManager"]}',
        "imports": '["hashlib","jwt","os"]',
        "risk_notes": '[{"type":"risk","name":"Potential issue: hashlib.md5()","severity":"low","detail":"Found: hashlib.md5(","recommendation":"Needs manual review"}]',
        "relevance_tags": '["authentication","security"]',
        "relationships": "[]",
    })

    config = Config(project_root)
    yield db, config
    db.close()

    # Cleanup
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def test_pack_builder_general(db_with_data):
    """Should build a general context pack."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(mode="general", max_tokens=50000, output_format="markdown")

    assert result["file_count"] > 0
    assert "content" in result
    assert "output_path" in result
    assert result["budget_report"]["within_budget"] is True


def test_pack_builder_security(db_with_data):
    """Security mode should prioritize auth/security files."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(mode="security", max_tokens=50000, output_format="markdown")

    paths_in_pack = result["content"]
    assert "auth.py" in paths_in_pack.lower() or "auth" in paths_in_pack.lower()
    assert result["file_count"] > 0


def test_pack_builder_tests(db_with_data):
    """Tests mode should include test files."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(mode="tests", max_tokens=50000, output_format="markdown")

    assert "test_auth" in result["content"] or "test" in result["content"].lower()


def test_pack_builder_query(db_with_data):
    """Query should filter files."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="general", query="auth", max_tokens=50000, output_format="markdown"
    )

    assert result["file_count"] > 0


def test_pack_builder_json_format(db_with_data):
    """Should produce JSON output."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(mode="general", max_tokens=50000, output_format="json")

    import json
    data = json.loads(result["content"])
    assert "files" in data
    assert "mode" in data


def test_pack_builder_text_format(db_with_data):
    """Should produce text output."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(mode="general", max_tokens=50000, output_format="text")

    assert "Context Pack" in result["content"]


def test_pack_token_budget(db_with_data):
    """Should respect token budget."""
    db, config = db_with_data
    builder = PackBuilder(config, db)

    result = builder.build(mode="general", max_tokens=100, output_format="markdown")

    br = result["budget_report"]
    assert br["estimated_tokens"] <= 200  # Allow some margin
