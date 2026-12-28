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
