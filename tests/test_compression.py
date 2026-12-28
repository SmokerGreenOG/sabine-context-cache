import pytest

from context_cache.cli import main
from context_cache.compression import MODES, digest, restore, transfer


def sample():
    return "\n".join(f"### \x60src/shared/long/path/ü{i}.py\x60\nPython|source|{i} lines"
                     for i in range(100))


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("edge", ["new text\n\\changed path\ndeleted file", "~a literal\n", "a\n@@\nb", "Degree 2 ambiguous", ""])
def test_round_trip(mode, edge):
    docs = [edge, "你好", "", "🚀\n", sample()]
    item = transfer(docs, mode)
    assert restore(item["message"], expected_sha256=item["sha256"]) == (docs, item["snapshot"])
    if mode == "safe":
        assert "src/shared/long/path/ü1.py" in item["message"]


def test_acknowledgement_and_corruption():
    base = transfer([sample()], "incremental")
    prev = base["snapshot"]
    docs = [sample() + "\nnew text"]
    for ack in (None, "bad"):
        assert not transfer(docs, "incremental", previous=prev, base_sha256=ack)["delta"]
    patch = transfer(docs, "incremental", previous=prev, base_sha256=digest(prev))
    assert patch["delta"]
    assert restore(patch["message"], previous=prev)[0] == docs
    for wrong in (None, prev + " "):
        with pytest.raises(ValueError):
            restore(patch["message"], previous=wrong)
    with pytest.raises(ValueError):
        restore(patch["message"] + "!", previous=prev)
    with pytest.raises(ValueError):
        restore(prev, expected_sha256="bad")
    assert not transfer(["tiny"], "incremental", previous=prev, base_sha256=digest(prev))["delta"]


@pytest.mark.parametrize("mode", MODES)
def test_pack_export(tmp_path, mode):
    (tmp_path / "example.py").write_text("def hello():\n    return 17\n")
    for args in (["init"], ["scan"], ["summarize"], ["pack", "--compact", "--compression", mode]):
        assert main(args + ["-p", str(tmp_path)]) == 0
    root = tmp_path / ".context-cache" / "skill-output"
    msg = (root / "TRANSFER.txt").read_text("utf8")
    docs, state = restore(msg)
    assert docs == [(root / "LLM_CONTEXT.md").read_text("utf8")]
    assert state == (root / "SNAPSHOT.txt").read_text("utf8")


def test_automatic_selection(tmp_path, capsys):
    for i in range(24):
        (tmp_path / f"part{i}.py").write_text(f"def hello{i}():\n    return {i}\n")
    for cmd in ("init", "scan", "summarize"):
        assert main([cmd, "-p", str(tmp_path)]) == 0
    args = ["pack", "-p", str(tmp_path), "--compact"]
    root = tmp_path / ".context-cache" / "skill-output"
    assert main(args) == 0
    assert not (root / "TRANSFER.txt").exists()
    capsys.readouterr()

    def check(flags, mode):
        assert main(args + flags, auto_compress=True) == 0
        assert f"Transfer mode: {mode}\n" in capsys.readouterr().out
        return (root / "SNAPSHOT.txt").read_text("utf8")

    first = check(["--compression", "auto"], "compact")
    ack = ["--base-sha256", digest(first)]
    check(ack, "incremental")
    result, _ = restore((root / "TRANSFER.txt").read_text("utf8"), previous=first)
    assert result == [(root / "LLM_CONTEXT.md").read_text("utf8")]
    check(["--base-sha256", "stale"], "compact")
    for flags in (["--task", "debug"], ["--task", "security"], ["--focus", "part1.py"]):
        check(flags + ack, "safe")
    check(["--task", "debug", "--compression", "compact"], "compact")
    assert main(args + ["--format", "json"], auto_compress=True) == 0
    assert "Transfer mode:" not in capsys.readouterr().out


@pytest.mark.parametrize("extra", [[], ["read", "overview", "graph", "changes"]])
@pytest.mark.parametrize("mode", MODES)
def test_pack_fields_preserve_every_symbol(extra, mode):
    pack = "# Context Pack: general\n" + "".join(
        f"### \x60path/file{i}.py\x60\nPython|test|100 lines\n"
        "Contains: 10 functions, 1 class, 3 imports\n"
        "Classes: Sample\nFunctions: setup, test_important\nKey imports: os, sys\n"
        for i in range(10)
    )
    docs = extra + [pack]
    item = transfer(docs, mode)
    assert restore(item["message"])[0] == docs
    if mode == "safe":
        assert item["message"].startswith("P2 ")
        assert "path/file9.py" in item["message"]


@pytest.mark.parametrize("change", [True, False])
def test_short_delta_verifies_both_ends(change):
    prev = transfer([sample()], "compact")["snapshot"]
    new = sample().replace("ü25.py", "extra.py") if change else sample()
    t = transfer([new], "incremental", previous=prev, base_sha256=digest(prev))
    msg = t["message"]
    assert msg.startswith("D3 ")
    assert restore(msg, previous=prev, expected_sha256=t["sha256"])[0] == [new]
    with pytest.raises(ValueError):
        restore(msg, previous=prev + " ")
    with pytest.raises(ValueError):
        restore(msg + "!", previous=prev)


def test_literal_reserved_lines_and_old_frames():
    docs = ["# Context Pack: general\nCounts 2f\nFn user text\n• unmodified\n"]
    assert restore(transfer(docs, "safe")["message"])[0] == docs
    old = "P1 pack. ~ plus one letter expands literally.\n\nCounts 2f\nFn literal"
    assert restore(old)[0] == ["Counts 2f\nFn literal"]
