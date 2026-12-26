"""Measure the actual output under both tokenizer and fallback installations."""

import json
from pathlib import Path

import pytest

from context_cache import summarizer
from context_cache.cache_db import CacheDB
from context_cache.cli import main
from context_cache.config import load_config
from context_cache.pack_builder import PackBuilder


@pytest.fixture
def builder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "app.py").write_text('"""A useful example."""\ndef run(): pass')
    assert main(["init"]) == main(["scan"]) == main(["summarize"]) == 0
    config = load_config(tmp_path)
    db = CacheDB(config.db_path)
    db.initialize()
    yield PackBuilder(config, db)
    db.close()


@pytest.mark.parametrize("fmt", ["markdown", "json", "text"])
def test_counts_rendered_output(builder, fmt):
    result = builder.build(output_format=fmt, max_tokens=5000)
    saved = Path(result["output_path"]).read_text("utf-8")
    assert saved == result["content"]
    assert saved == Path(result["skill_outputs"]["LLM_CONTEXT.md"]).read_text("utf-8")
    measured = builder.estimator.count(saved)
    report = result["budget_report"]
    assert measured == report["estimated_tokens"] == builder.db.get_packs(1)[0]["token_estimate"]
    assert report["within_budget"] and measured <= 5000
    assert report["cache_reuse_pct"] == 0
    if fmt == "json":
        assert json.loads(saved)["budget"] == report
    if fmt == "markdown":
        assert saved.count("A useful example.") == 1
        assert "run" in saved


def test_large_change_preview_retains_full_report(builder):
    changes = [
        {"rel_path": f"module_{n}.py", "change_type": "new", "short_summary": "x " * 120}
        for n in range(600)
    ]
    changes.append({"rel_path": "z.py", "change_type": "deleted"})
    builder.db.get_last_scan_changes = lambda: changes
    paths = builder.build(query="module_576")["skill_outputs"]
    preview = Path(paths["CHANGED_CONTEXT.md"]).read_text("utf-8")
    complete = Path(paths["CHANGED_CONTEXT_FULL.md"]).read_text("utf-8")
    assert builder.estimator.count(preview) <= 2000
    assert "Total changes: 601" in preview and "omitted" in preview
    assert "z.py" in preview and "module_576.py" in preview
    assert "CHANGED_CONTEXT_FULL.md" in preview
    assert complete.count("### `") == 601
    changes.clear()
    builder.build()
    assert "Total changes: 0" in Path(paths["CHANGED_CONTEXT_FULL.md"]).read_text("utf-8")


def test_small_budget_and_literal_tokens(builder):
    assert builder.estimator.count("<|endoftext|>") > 0
    result = builder.build(max_tokens=100)
    assert builder.estimator.count(result["content"]) <= 100
    with pytest.raises(ValueError):
        builder.build(max_tokens=-1)


def test_one_extraction_per_file(builder, monkeypatch):
    original = summarizer.extract_symbols
    calls = []

    def extract(path, language):
        calls.append(path.name)
        return original(path, language)

    monkeypatch.setattr(summarizer, "extract_symbols", extract)
    assert main(["summarize", "--force"]) == 0
    assert calls.count("app.py") == 1


def test_interrupted_report_keeps_previous(tmp_path, monkeypatch):
    import os

    output = tmp_path / "report.md"
    output.write_text("before")

    def fail(*args):
        raise OSError("interrupted")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        PackBuilder._write_skill_file(output, "after")
    assert output.read_text() == "before"
    assert list(tmp_path.iterdir()) == [output]


def test_batch_rollback(builder, monkeypatch):
    def fail(self, path, summary):
        self.connect().execute("UPDATE files SET short_summary = NULL")
        raise OSError("interrupted")

    before = builder.db.get_file("app.py")["short_summary"]
    monkeypatch.setattr(CacheDB, "update_file_summaries", fail)
    assert main(["summarize", "--force"]) == 1
    assert builder.db.get_file("app.py")["short_summary"] == before


def test_new_ignore_excludes_only_pit_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "psi-out"
    output.mkdir()
    (output / ".pit-cache").mkdir()
    (output / ".pit-cache/index.json").write_text("{}")
    (output / "graph.json").write_text('{"nodes":[],"edges":[]}')
    for name in ("graph.html", "GRAPH_REPORT.md", "INCREMENTAL_REPORT.md", "LLM_CONTEXT.md"):
        (output / name).write_text("generated")
    (output / "notes.md").write_text("user notes")
    assert main(["init"]) == main(["scan"]) == 0
    db = CacheDB(load_config(tmp_path).db_path)
    try:
        assert [p for p in db.get_snapshot() if p.startswith("psi-out/")] == ["psi-out/notes.md"]
    finally:
        db.close()
    custom = tmp_path / ".contextcacheignore"
    custom.write_text("custom/\n")
    assert main(["init"]) == 0
    assert custom.read_text() == "custom/\n"
