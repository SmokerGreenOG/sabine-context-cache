import pytest

from context_cache.cli import _store_snapshot, main
from context_cache.cache_db import CacheDB
from context_cache.hasher import FileHasher
from context_cache.scanner import FileEntry, ScanResult


@pytest.fixture
def db(tmp_path):
    cache = CacheDB(tmp_path / "cache.db")
    cache.initialize()
    yield cache
    cache.close()


def snapshot(digest):
    entry = FileEntry("test.py", "test.py", ".py", 10, 1, digest)
    return ScanResult(".", 1, files=[entry])


def test_reuse_and_invalidation(db):
    _store_snapshot(db, snapshot("abc"))
    db.connect().execute("UPDATE files SET short_summary='kept'")
    db.connect().commit()
    assert _store_snapshot(db, snapshot("abc"))["unchanged"] == 1
    assert db.get_file("test.py")["short_summary"] == "kept"
    assert _store_snapshot(db, snapshot("def"))["changed"] == 1
    assert db.get_file("test.py")["short_summary"] is None
    assert _store_snapshot(db, snapshot(None))["deleted"] == 0
    assert db.get_file("test.py") is not None
    assert _store_snapshot(db, ScanResult(".", 2))["deleted"] == 1


def test_incomplete_scan_preserves_previous(db):
    _store_snapshot(db, snapshot("abc"))
    with pytest.raises(RuntimeError):
        _store_snapshot(db, ScanResult(".", 2, errors=["read failed"]))
    assert db.get_snapshot() == {"test.py": "abc"}
    assert len(db.get_scan_history()) == 1


@pytest.mark.parametrize("error", [OSError, KeyboardInterrupt])
def test_failure_rolls_back(db, monkeypatch, error):
    _store_snapshot(db, snapshot("abc"))

    def fail(summary):
        raise error()

    monkeypatch.setattr(db, "record_scan", fail)
    with pytest.raises(error):
        _store_snapshot(db, snapshot("def"))
    assert not db.connect().in_transaction
    assert db.get_snapshot() == {"test.py": "abc"}
    assert len(db.get_scan_history()) == 1


def test_ambiguous_moves():
    compare = FileHasher().compare_snapshots
    assert compare({"a": "x", "b": "x"}, {"c": "x"})["rename_candidates"] == []
    assert compare({"a": None}, {"c": None})["rename_candidates"] == []


def test_verify_failure_exit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "sample.py"
    path.write_text("x=1")
    assert main(["init"]) == main(["scan"]) == main(["verify"]) == 0
    path.write_text("x=2")
    assert main(["verify"]) == 1
    assert main(["update"]) == main(["verify"]) == 0
