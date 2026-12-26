"""Compare each optimized risk check with its original full-text regular expression."""

import json
import re

from context_cache import risk_scanner as risk
from context_cache.cache_db import CacheDB
from context_cache.config import Config
from context_cache.graph_importer import GraphImporter
from context_cache.pack_builder import PackBuilder


def examples():
    # Synthetic local strings only. None of the input is executed.
    for field in ("api_key", "secretkey", "access-token", "private_key", "password",
                  "database_url", "jwt_secret", "aws_key", "gh_token", "stripe_key",
                  "paypal_secret", "bearer", "auth_token", "connection_string",
                  "APİ_KEY", "paſſword", "prıvate_Key"):
        yield field + " = '" + "x" * 24 + "'"
    yield "-----BEGIN " + "RSA PRIVATE KEY-----"
    yield from [
        "eval(compile(x) + y)", "exec(base64(x) + y)", "os.system(x)",
        "subprocess.run(x, shell=True)", "shutil.rmtree(p)", "os.remove(p)",
        "input() in os.system", "SELECT id WHERE id = %s", "cors()",
        "allow_all_origins", "CORS_ORIGIN_ALLOW_ALL", "debug = True",
        "__import__(x+y)", "pickle.load(x)", "yaml.load(x)",
        "request.get(url, verify=False)", "@admin", "admin route",
        "file.write(request.form)", "os.chmod(p, 0o777)", "hashlib.md5(x)",
        "hashlib.sha1(x)", "getattr(obj, '__name__')",
    ]


def test_required_terms_cover_every_pattern(tmp_path, monkeypatch):
    matched = set()
    rules = risk.SECRET_PATTERNS + risk.RISK_PATTERNS + risk.OBFUSCATION_PATTERNS
    path = tmp_path / "fixture.txt"
    for text in examples():
        matched.update(p for p, _, _ in rules if re.search(p, text))
        path.write_text("first\n# ignored\n" + text + "\n" + text, encoding="utf-8")
        actual = risk.scan_file(path)
        with monkeypatch.context() as m:
            m.setattr(risk, "_REQUIRED", {})
            expected = risk.scan_file(path)
        assert expected and actual == expected
    assert matched == {p for p, _, _ in rules}


def test_unspecified_rule_is_never_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(risk, "RISK_PATTERNS", [("example", "example", "low")])
    file = tmp_path / "example.txt"
    file.write_text("example")
    assert risk.scan_file(file)[0]["line"] == 1


def test_only_active_sources_need_individual_lookups(tmp_path):
    config = Config(tmp_path)
    db = CacheDB(config.db_path)
    db.initialize()
    conn = db.connect()
    try:
        conn.execute("INSERT INTO files(rel_path,relationships) VALUES ('source.py','[]')")
        conn.commit()
        edges = [{"source": f"external:{n}", "target": "other"} for n in range(200)]
        edges.append({"source": "source.py", "target": "other.py", "type": "imports"})
        (tmp_path / "graph.json").write_text(json.dumps({"edges": edges}))
        statements = []
        conn.set_trace_callback(statements.append)
        GraphImporter(config, db).try_import()
        conn.set_trace_callback(None)
        assert len([s for s in statements if s.startswith("SELECT")]) <= 2
        assert json.loads(db.get_file("source.py")["relationships"]) == [
            {"target": "other.py", "type": "imports"}
        ]
    finally:
        db.close()


def test_pack_keeps_complete_descriptions_and_repeated_risks(tmp_path):
    db = CacheDB(tmp_path / "cache.db")
    db.initialize()
    try:
        builder = PackBuilder(Config(tmp_path), db)
        prefix = "A" * 120
        detail = f"**Description:** {prefix} ending"
        record = {
            "rel_path": "test.py", "language": "Python", "category": "source",
            "short_summary": f"Size: 64 lines\nDescription: {prefix}\nContains: 1 function(s)",
            "detailed_summary": detail,
            "symbols": json.dumps({"functions": ["first"]}),
            "risk_notes": json.dumps([{"name": "sample", "severity": "high"}] * 2),
        }

        def render():
            return builder._build_markdown([record], "general", "", 12000)

        text = render()
        assert text.count(prefix) == 1 and prefix + " ending" in text
        assert text.count("[HIGH] sample") == 2
        for field in ("64 lines", "test.py", "Python", "source", "Functions: first", "1 function(s)"):
            assert field in text
        record["detailed_summary"] = "other detail"
        assert prefix in render()
        record["detailed_summary"] = "line\n" * 11 + detail
        assert prefix in render()
    finally:
        db.close()
