"""
Tests for snippet safety — redaction, short files, no raw secrets in packs.
"""

import tempfile
from pathlib import Path

import pytest

from context_cache.cache_db import CacheDB
from context_cache.config import Config
from context_cache.pack_builder import PackBuilder


@pytest.fixture
def db_with_secret_file():
    """Database with a file containing secrets."""
    tmp = tempfile.mkdtemp()
    project_root = Path(tmp) / "project"
    project_root.mkdir()
    (project_root / "src").mkdir(parents=True)

    # Create a file with secrets on disk
    secret_file = project_root / "src" / "config.py"
    secret_file.write_text("""# Config file
API_KEY='sk-1234567890abcdef1234567890'
password='supersecret'
DATABASE_URL='postgres://user:pass@localhost/db'
SECRET_KEY='my-secret-token-here'
def login(user):
    eval(user)
    return True
""")

    db_path = project_root / ".context-cache" / "cache.db"
    db = CacheDB(db_path)
    db.initialize()

    db.upsert_file({
        "rel_path": "src/config.py",
        "abs_path": str(secret_file),
        "file_hash": "hash_secret",
        "file_size": secret_file.stat().st_size,
        "language": "Python", "category": "source", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Config with secrets",
        "detailed_summary": "Contains API keys and database URLs",
        "symbols": '{"functions":["login"]}',
        "imports": "[]",
        "risk_notes": '[{"type":"secret","name":"Possible hardcoded API Key","severity":"high","line":2,"detail":"Value: sk-1***90"},{"type":"risk","name":"Potential issue: eval() usage","severity":"high","line":6}]',
        "relevance_tags": '["configuration","security"]',
        "relationships": "[]",
    })

    config = Config(project_root)
    yield db, config, secret_file
    db.close()

    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def test_snippet_redacts_api_key(db_with_secret_file):
    """API_KEY in snippet must be redacted to [REDACTED]."""
    db, config, _ = db_with_secret_file
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="security", max_tokens=50000, output_format="markdown",
        include_snippets=True,
    )

    content = result["content"]

    # Raw secret must NOT appear
    assert "sk-1234567890abcdef1234567890" not in content, (
        f"RAW API KEY LEAKED in pack!\nFirst 1000 chars: {content[:1000]}"
    )
    # Redacted marker MUST appear
    assert "[REDACTED]" in content, (
        f"No [REDACTED] found — snippet redaction not working.\n"
        f"First 1000 chars: {content[:1000]}"
    )


def test_snippet_redacts_password(db_with_secret_file):
    """password= in snippet must be redacted."""
    db, config, _ = db_with_secret_file
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="security", max_tokens=50000, output_format="markdown",
        include_snippets=True,
    )

    content = result["content"]
    assert "supersecret" not in content, (
        f"RAW PASSWORD LEAKED in pack!"
    )


def test_snippet_redacts_database_url(db_with_secret_file):
    """DATABASE_URL in snippet must be redacted."""
    db, config, _ = db_with_secret_file
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="security", max_tokens=50000, output_format="markdown",
        include_snippets=True,
    )

    content = result["content"]
    assert "postgres://" not in content, f"RAW DATABASE_URL LEAKED!"


def test_short_file_snippet_does_not_fail(db_with_secret_file):
    """A file with fewer than 15 lines should still produce a snippet."""
    db, config, secret_file = db_with_secret_file

    # Make the file shorter
    secret_file.write_text("x = 1\ny = 2\n")

    # Update DB
    db.upsert_file({
        "rel_path": "src/config.py",
        "abs_path": str(secret_file),
        "file_hash": "hash_short",
        "file_size": secret_file.stat().st_size,
        "language": "Python", "category": "source", "extension": ".py",
        "last_indexed": 1, "last_modified": 1, "summary_version": 1,
        "short_summary": "Short file",
        "detailed_summary": "Only 2 lines",
        "symbols": "{}", "imports": "[]",
        "risk_notes": '[{"type":"risk","name":"test","severity":"low"}]',
        "relevance_tags": "[]", "relationships": "[]",
    })

    builder = PackBuilder(config, db)
    # Should not raise StopIteration
    result = builder.build(
        mode="security", max_tokens=50000, output_format="markdown",
        include_snippets=True,
    )
    assert result["file_count"] >= 1


def test_no_snippets_without_flag(db_with_secret_file):
    """Without --include-snippets, no code blocks should appear."""
    db, config, _ = db_with_secret_file
    builder = PackBuilder(config, db)

    result = builder.build(
        mode="security", max_tokens=50000, output_format="markdown",
        include_snippets=False,
    )

    content = result["content"]
    # Code blocks should NOT appear in summary-only mode
    assert "```python" not in content
    assert "```" not in content or content.count("```") <= 4  # Only shell examples


def test_redact_snippet_static():
    """Unit test for _redact_snippet directly — expanded patterns."""
    import tempfile
    tmp = tempfile.mkdtemp()
    try:
        builder = PackBuilder(Config(Path(tmp)), CacheDB(Path(tmp) / "test.db"))
        builder.db.initialize()

        raw = (
            "API_KEY='sk-abc123'\n"
            "token='abc123456789'\n"
            "SECRET='mysecret'\n"
            "client_secret='xyz789'\n"
            "Authorization = 'Bearer abcdefghijklmnopqrstuvwxyz'\n"
            "'Authorization': 'Bearer abcdefghijklmnopqrstuvwxyz'\n"
            "DATABASE_URL='postgres://x'\n"
        )
        redacted = builder._redact_snippet(raw)

        assert "sk-abc123" not in redacted, f"API key not redacted: {redacted}"
        assert "abc123456789" not in redacted, f"token not redacted: {redacted}"
        assert "mysecret" not in redacted, f"SECRET not redacted: {redacted}"
        assert "xyz789" not in redacted, f"client_secret not redacted: {redacted}"
        assert "abcdefghijklmnopqrstuvwxyz" not in redacted, f"bearer not redacted: {redacted}"
        assert "postgres://" not in redacted, f"DATABASE_URL not redacted: {redacted}"
        assert "[REDACTED]" in redacted
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def test_redact_standalone_keys():
    """Standalone sk-..., xoxb-..., ghp_... keys must be redacted."""
    import tempfile
    tmp = tempfile.mkdtemp()
    try:
        builder = PackBuilder(Config(Path(tmp)), CacheDB(Path(tmp) / "test.db"))
        builder.db.initialize()

        raw = "key = 'sk-abcdefghijklmnopqrstuvwxyz123456'\nxoxb-1234-5678-abcdef\ntoken ghp_abcdefghijklmnopqrstuvwxyz1234567890"
        redacted = builder._redact_snippet(raw)

        assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in redacted
        assert "xoxb-" not in redacted
        assert "ghp_" not in redacted
        assert "[REDACTED]" in redacted
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
