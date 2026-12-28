import json
import os

import pytest

from context_cache.cache_db import CacheDB
from context_cache.cli import main
from context_cache.config import Config
from context_cache.graph_importer import GraphImporter
from context_cache.pack_builder import PackBuilder
from context_cache.scanner import Scanner


def test_graph_reconciliation(tmp_path):
    cfg = Config(tmp_path)
    db = CacheDB(cfg.db_path)
    db.initialize()
    con = db.connect()
    for path in ["a.py", "b.py"]:
        con.execute("INSERT INTO files(rel_path, file_hash, relationships) VALUES (?,?,?)",
                    (path, "valid", '[{"target":"docs.md","type":"related"}]'))
    con.commit()
    importer = GraphImporter(cfg, db)
    graph = dict(nodes=[dict(id="file:"+p, kind="file", source_file=p, sha256="valid")
                        for p in ("a.py", "b.py")],
                 edges=[dict(source="file:a.py", target="file:b.py", relation="depends_on")] * 2)
    assert importer.import_pit(graph)["relationships_added"] == 2
    assert importer.import_pit(graph)["relationships_added"] == 0
    assert json.loads(db.get_file("b.py")["relationships"])[1]["type"] == "used_by"
    graph["nodes"][1]["sha256"] = "stale"
    assert importer.import_pit(graph)["removed"] == 2
    assert json.loads(db.get_file("b.py")["relationships"]) == [{"target":"docs.md","type":"related"}]
    db.close()


def test_shared_snapshot_changed_size_falls_back(tmp_path):
    p = tmp_path / "test.py"
    p.write_text("hello")
    snapshot = {"test.py": (os.stat(p), False, "old")}
    p.write_text("other content")
    scanner = Scanner(Config(tmp_path))
    result = scanner.scan(snapshot=snapshot)
    assert scanner.shared_hashes == 0 and result.files[0].sha256 != "old"


def test_compact_cache_recovery_and_focus(tmp_path):
    p = tmp_path / "example.py"
    p.write_text("\n" * 25 + "def sample():\n    return 17\n")
    for args in (["init"], ["scan"], ["summarize"]):
        assert main(args + ["-p", str(tmp_path)]) == 0
    cfg = Config(tmp_path)
    db = CacheDB(cfg.db_path)
    b = PackBuilder(cfg, db)
    f = db.get_file("example.py")
    graph = tmp_path / "psi-out"
    graph.mkdir()
    (graph / "graph.json").write_text(json.dumps({
        "schema": "project-intelligence-toolkit/v1",
        "nodes": [dict(id="file:example.py", kind="file", source_file="example.py", sha256=f["file_hash"]),
                  dict(label="sample", source_file="example.py", line=26)],
        "edges": []}))
    b.build(compact=True)
    b.build(compact=True)
    assert b.body_reused
    (cfg.cache_root / ".pack-body.json").write_text("corrupt")
    b.build(compact=True)
    assert not b.body_reused
    result = b.build(focus="sample", include_snippets=True, compact=True)
    assert "Focus: sample (lines 26)" in result["content"].splitlines()
    assert "return 17" in result["content"]
    with pytest.raises(ValueError):
        b.build(focus="absent")
    db.close()


def test_pack_names_safe_for_cpp_and_repeat_output(tmp_path):
    cfg = Config(tmp_path)
    db = CacheDB(cfg.db_path)
    db.initialize()
    builder = PackBuilder(cfg, db)
    for n in range(3):
        path = builder._save_pack("test", str(n), "markdown")
        assert path.parent == cfg.packs_dir
    assert {p.read_text("utf8") for p in cfg.packs_dir.glob("*.md")} == {"0", "1", "2"}
    with pytest.raises(ValueError):
        builder._save_pack("../escape", "must not write", "markdown")
    db.close()


def test_stale_snapshot_cannot_pass_independent_verification(tmp_path):
    from context_cache.cli import _store_snapshot
    p = tmp_path / "source.py"
    p.write_text("before")
    cfg = Config(tmp_path)
    db = CacheDB(cfg.db_path)
    db.initialize()
    scan = Scanner(cfg).scan()
    _store_snapshot(db, scan)
    db.close()
    stamp = p.stat().st_mtime_ns
    p.write_text("after!")
    os.utime(p, ns=(stamp, stamp))
    assert main(["verify", "-p", str(tmp_path)]) == 1
    assert main(["update", "-p", str(tmp_path)]) == 0
    assert main(["verify", "-p", str(tmp_path)]) == 0
