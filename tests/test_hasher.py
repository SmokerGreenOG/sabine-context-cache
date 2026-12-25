"""
Tests for the hasher module.
"""

import tempfile
from pathlib import Path

import pytest

from context_cache.hasher import FileHasher, compare_hashes, hash_file, hash_text


def test_hash_text():
    """Text hashing should be deterministic."""
    h1 = hash_text("hello world")
    h2 = hash_text("hello world")
    assert h1 == h2
    assert len(h1) == 64


def test_hash_text_different():
    """Different texts should produce different hashes."""
    h1 = hash_text("hello")
    h2 = hash_text("world")
    assert h1 != h2


def test_hash_file():
    """File hashing should work."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write("test content\n")
        path = f.name

    try:
        h = hash_file(path)
        assert h is not None
        assert len(h) == 64
    finally:
        Path(path).unlink()


def test_hash_file_nonexistent():
    """Hashing nonexistent file should return None."""
    assert hash_file("/nonexistent/file.txt") is None


def test_compare_hashes():
    """Hash comparison should return correct status."""
    assert compare_hashes(None, "abc123") == "new"
    assert compare_hashes("abc123", None) == "deleted"
    assert compare_hashes("abc123", "abc123") == "unchanged"
    assert compare_hashes("abc123", "def456") == "changed"
    assert compare_hashes(None, None) == "error"


def test_file_hasher():
    """FileHasher should store and retrieve hashes."""
    fh = FileHasher()
    fh._hashes["a.py"] = "hash1"
    fh._hashes["b.py"] = "hash1"  # duplicate
    fh._hashes["c.py"] = "hash2"

    assert fh.get_hash("a.py") == "hash1"
    assert fh.get_hash("nonexistent") is None

    dupes = fh.find_duplicates()
    assert len(dupes) == 1
    assert "hash1" in dupes
    assert len(dupes["hash1"]) == 2


def test_compare_snapshots():
    """Snapshot comparison should detect all change types."""
    old = {"a.py": "h1", "b.py": "h2", "c.py": "h3"}
    new = {"a.py": "h1", "b.py": "h2_new", "d.py": "h4"}

    fh = FileHasher()
    result = fh.compare_snapshots(old, new)

    assert result["total"] == 3
    assert result["unchanged"] == 1  # a.py
    assert result["changed"] == 1   # b.py
    assert result["new"] == 1       # d.py
    assert result["deleted"] == 1   # c.py


def test_compare_snapshots_rename_detection():
    """Should detect possible renames (same hash, different path)."""
    old = {"old_name.py": "abc", "other.py": "def"}
    new = {"new_name.py": "abc", "other.py": "def"}

    fh = FileHasher()
    result = fh.compare_snapshots(old, new)

    assert result["possible_renames"] == 1
    assert result["rename_candidates"][0] == ("old_name.py", "new_name.py")
