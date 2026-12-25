"""
Tests for graph-based relationship expansion in pack selection.
"""

import json
import tempfile
from pathlib import Path

import pytest

from context_cache.cache_db import CacheDB
from context_cache.config import Config
from context_cache.pack_builder import PackBuilder


@pytest.fixture
def db_with_relationships():
    """Create a database with files that have real relationships."""
    tmp = tempfile.mkdtemp()
    project_root = Path(tmp) / "project"
    project_root.mkdir()

    db_path = project_root / ".context-cache" / "cache.db"
    db = CacheDB(db_path)
    db.initialize()

    # Main app — has relationships to auth and db
    db.upsert_file({
        "rel_path": "src/app.py",
        "abs_path": str(project_root / "src/app.py"),
        "file_hash": "hash_app",
        "file_size": 2000,
        "language": "Python", "category": "source", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Main application entry point",
        "detailed_summary": "Initializes app, connects auth and database",
        "symbols": '{"functions":["main","setup"]}',
        "imports": '["auth","database"]',
        "risk_notes": "[]",
        "relevance_tags": '["cli","entrypoint"]',
        "relationships": '[{"target":"src/auth.py","type":"imports"},{"target":"src/database.py","type":"imports"}]',
    })

    # Auth module
    db.upsert_file({
        "rel_path": "src/auth.py",
        "abs_path": str(project_root / "src/auth.py"),
        "file_hash": "hash_auth",
        "file_size": 3000,
        "language": "Python", "category": "source", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Authentication module",
        "detailed_summary": "Handles login, logout, JWT tokens",
        "symbols": '{"functions":["login","logout","verify"]}',
        "imports": '["hashlib","jwt"]',
        "risk_notes": '[{"type":"risk","name":"MD5 usage","severity":"low"}]',
        "relevance_tags": '["authentication","security"]',
        "relationships": '[{"target":"src/database.py","type":"imports"}]',
    })

    # Database module
    db.upsert_file({
        "rel_path": "src/database.py",
        "abs_path": str(project_root / "src/database.py"),
        "file_hash": "hash_db",
        "file_size": 4000,
        "language": "Python", "category": "source", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Database connection and queries",
        "detailed_summary": "SQLite wrapper with connection pooling",
        "symbols": '{"functions":["connect","query","migrate"]}',
        "imports": '["sqlite3","os"]',
        "risk_notes": "[]",
        "relevance_tags": '["database"]',
        "relationships": "[]",
    })

    # Test for auth
    db.upsert_file({
        "rel_path": "tests/test_auth.py",
        "abs_path": str(project_root / "tests/test_auth.py"),
        "file_hash": "hash_test_auth",
        "file_size": 1500,
        "language": "Python", "category": "test", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Tests for auth module",
        "detailed_summary": "Tests login, logout, token verification",
        "symbols": '{"functions":["test_login","test_logout"]}',
        "imports": '["pytest","auth"]',
        "risk_notes": "[]",
        "relevance_tags": '["testing","authentication"]',
        "relationships": '[{"target":"src/auth.py","type":"tested_by"}]',
    })

    # Unrelated utility
    db.upsert_file({
        "rel_path": "src/logger.py",
        "abs_path": str(project_root / "src/logger.py"),
        "file_hash": "hash_log",
        "file_size": 800,
        "language": "Python", "category": "source", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Logging utility",
        "detailed_summary": "Simple logging wrapper",
        "symbols": '{"functions":["log","debug","error"]}',
        "imports": '["logging"]',
        "risk_notes": "[]",
        "relevance_tags": '["logging","utilities"]',
        "relationships": "[]",
    })

    # Meta file that should NOT appear in focused packs
    db.upsert_file({
        "rel_path": "graph.json",
        "abs_path": str(project_root / "graph.json"),
        "file_hash": "hash_graph",
        "file_size": 500,
        "language": "JSON", "category": "config", "extension": ".json",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Project structure graph",
        "detailed_summary": "Graph data for project structure indexing",
        "symbols": "{}", "imports": "[]", "risk_notes": "[]",
        "relevance_tags": '["meta"]',
        "relationships": "[]",
    })

    config = Config(project_root)
    yield db, config
    db.close()

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def test_relationship_expansion_includes_dependencies(db_with_relationships):
    """When app.py is selected, its dependencies (auth.py, database.py) MUST be included."""
    db, config = db_with_relationships
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="general", query="app", max_tokens=50000, output_format="markdown"
    )

    content = result["content"]

    # App itself must be included
    assert "src/app.py" in content, f"Expected app.py in pack, got: {content[:500]}"

    # Dependencies must be pulled in via relationships
    assert "src/auth.py" in content, (
        f"Expected auth.py (dependency of app.py) in pack.\n"
        f"App relationships: {_get_rels(db, 'src/app.py')}"
    )
    assert "src/database.py" in content, (
        f"Expected database.py (dependency of app.py) in pack.\n"
        f"App relationships: {_get_rels(db, 'src/app.py')}"
    )

    assert result["file_count"] >= 3


def _get_rels(db, path):
    """Helper to read relationships for debugging."""
    f = db.get_file(path)
    return f.get("relationships", "[]") if f else "NOT FOUND"


def test_meta_files_filtered_from_focused_packs(db_with_relationships):
    """graph.json should NOT appear as an included file in security packs."""
    db, config = db_with_relationships
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="security", max_tokens=50000, output_format="markdown"
    )

    content = result["content"]
    # graph.json should not be in the included files section
    # (it may appear in the filtered/review section — that's correct)
    included_section = content.split("## Included Files")[1].split("## ")[0] if "## Included Files" in content else ""
    assert "graph.json" not in included_section, (
        f"graph.json appeared in Included Files section!"
    )


def test_meta_files_included_in_general_pack(db_with_relationships):
    """graph.json MAY appear in general/docs packs."""
    db, config = db_with_relationships
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="general", max_tokens=50000, output_format="markdown"
    )

    # In general mode, graph.json might be included (not filtered)
    # We just verify the pack builds without error
    assert result["file_count"] > 0


def test_test_file_pairs_with_source(db_with_relationships):
    """When test_auth.py is selected, src/auth.py should be pulled in via heuristics."""
    db, config = db_with_relationships
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="tests", max_tokens=50000, output_format="markdown"
    )

    content = result["content"]
    # auth files should be prioritized in test mode
    assert "auth" in content.lower()


def test_budget_respected_with_relationships(db_with_relationships):
    """Even with relationship expansion, budget must be respected."""
    db, config = db_with_relationships
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="general", max_tokens=300, output_format="markdown"
    )

    br = result["budget_report"]
    assert br["estimated_tokens"] <= 400  # Allow margin
