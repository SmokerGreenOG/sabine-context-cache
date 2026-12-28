"""Lossless optional Markdown transport. Original reports remain the source of truth."""
from collections import Counter
import difflib
import json
from hashlib import sha256
import re
import string
from .token_estimator import TokenEstimator


SEP = "\n@@\n"
HEADER = "P1 read / overview / graph / changes / pack. @@ separates reports. ~ plus one letter expands literally."
SYMBOLS = string.ascii_letters
MAX = 4_000_000


def digest(s):
    return sha256(s.encode("utf8")).hexdigest()


def sub(pattern, repl, text):
    return re.sub(pattern, repl, text, flags=re.MULTILINE)


def structure(text):
    """Use readable record layouts, preserving all counts, paths and labels."""
    text = sub(r"^### \x60([^\x60|\n]+)\x60\n([^|\n]+)\|(\w+)\|(\d+) lines$",
               r"File \1|\2|\3|\4 lines", text)
    text = sub(r"^Contains: (\d+) functions?\nFunctions: (.+)$", r"Functions(\1): \2", text)
    text = sub(r"^\nPotential Issues:\n- \[(\w+)\] (.+)$", r"Risk [\1] \2", text)
    text = sub(r"^- \x60([^\x60|\n]+)\x60 \(([\d,]+) bytes, ([^,\n]+), importance ([\d.]+)/10 — (\w+)\)$",
               r"Key \1|\2 bytes|\3|\4/10 \5", text)
    text = sub(r"^- \x60([^\x60|\n]+)\x60 — importance ([\d.]+)/10 \((\w+)\)$",
               r"Important \1|\2/10 \3", text)
    text = sub(r"^- \x60file:([^\x60|\n]+)\x60: degree (\d+)$", r"Degree \2 \1", text)
    text = sub(r"^- \x60([^\x60|\n]+)\x60 — referenced (\d+) time\(s\)$", r"Refs \2 \1", text)
    # Quote literal lines that would otherwise resemble a shortened change record.
    text = sub(r"^(\\*(?:new|changed|deleted) .+)$", r"\\\1", text)
    text = sub(r"^- (new|changed|deleted)( \[risk\])? \x60([^\x60\n]+)\x60$", r"\1\2 \3", text)
    def change(m):
        p, kind, lang, cat, name, size = m.groups()
        if p.rsplit("/", 1)[-1] != name:
            return m[0]
        return f"Change {p}|{kind}|{lang}|{cat}|{size} lines"
    return sub(r"^### \x60([^|\x60\n]+)\x60\n\*(\w+) \| ([^|\n]+) \| (\w+)\*\n\*\*Summary:\*\* File: ([^\n]+)\nLanguage: \3\nSize: (\d+) lines$", change, text)


def unstructure(text):
    text = sub(r"^File ([^|\n]+)\|([^|\n]+)\|(\w+)\|(\d+) lines$",
               "### \x60\\1\x60\n\\2|\\3|\\4 lines", text)
    def functions(m):
        return "Contains: " + m[1] + (" function" if m[1] == "1" else " functions") + "\nFunctions: " + m[2]
    text = sub(r"^Functions\((\d+)\): (.+)$", functions, text)
    text = sub(r"^Risk \[(\w+)\] (.+)$", r"\nPotential Issues:\n- [\1] \2", text)
    text = sub(r"^Key ([^|\n]+)\|([\d,]+) bytes\|([^|\n]+)\|([\d.]+)/10 (\w+)$",
               "- \x60\\1\x60 (\\2 bytes, \\3, importance \\4/10 — \\5)", text)
    text = sub(r"^Important ([^|\n]+)\|([\d.]+)/10 (\w+)$",
               "- \x60\\1\x60 — importance \\2/10 (\\3)", text)
    text = sub(r"^Degree (\d+) (.+)$", "- \x60file:\\2\x60: degree \\1", text)
    text = sub(r"^Refs (\d+) (.+)$", "- \x60\\2\x60 — referenced \\1 time(s)", text)
    text = sub(r"^(new|changed|deleted)( \[risk\])? (.+)$", "\\1\\2 \x60\\3\x60", text)
    text = sub(r"^((?:new|changed|deleted)(?: \[risk\])? \x60.+\x60)$", r"- \1", text)
    text = sub(r"^\\(\\*(?:new|changed|deleted) .+)$", r"\1", text)
    def change(m):
        p, kind, lang, cat, size = m.groups()
        return (f"### \x60{p}\x60\n*{kind} | {lang} | {cat}*\n**Summary:** File: {p.rsplit('/',1)[-1]}"
                f"\nLanguage: {lang}\nSize: {size} lines")
    return sub(r"^Change ([^|\n]+)\|(\w+)\|([^|\n]+)\|(\w+)\|(\d+) lines$", change, text)


def candidates(raw):
    parts = Counter()
    for path in re.findall(r"\x60(?:file:)?([^\x60\n]{4,280})\x60", raw):
        if "/" in path or "." in path:
            parts[path] += 1
            for m in re.finditer("/", path):
                parts[path[:m.end()]] += 1
    for line in raw.split("\n"):
        if line.startswith(("Description: ", "Key imports: ", "Functions: ", "Classes: ")):
            parts[line] += 1
        if line.startswith("- ["):
            parts[line.split("] ", 1)[-1]] += 1
    return parts


def abbreviate(raw, body, count):
    # No recursive aliases. The full values travel inside the message.
    if re.search(r"~[a-zA-Z]", raw):
        return "", body
    ranking = []
    for value, n in candidates(raw).most_common(512):
        if n < 2 or not 6 <= len(value) <= 500:
            continue
        size = count(value)
        gain = (size - 2) * (n - 1) - 6
        if gain > 0:
            ranking.append((gain, size, value))
    glossary = []
    # Collapse the dominant language/category pair in runs of file headings.
    records = Counter(re.findall(r"^File [^|\n]+\|([^|\n]+\|\w+)\|\d+ lines$", body, flags=re.M))
    if records and records.most_common(1)[0][1] > 4:
        common, _ = records.most_common(1)[0]
        if len(common) <= 80 and not re.search(r"^>[^>].*\|\d+$", body, re.M):
            body = sub(r"^File ([^|\n]+)\|"+re.escape(common)+r"\|(\d+) lines$", r">\1|\2", body)
            glossary.append(">path|lines = File " + common + "\n")
    for _, size, value in sorted(ranking, reverse=True):
        if len(glossary) == len(SYMBOLS):
            break
        n = body.count(value)
        if (n-1)*(size-2) <= 6:
            continue
        key = "~" + SYMBOLS[len(glossary)]
        glossary.append(key + "=" + value + "\n")
        body = body.replace(value, key)
    return "".join(glossary), body


def encode(raw, *, literal=False, estimator=None):
    count = (estimator or TokenEstimator()).count
    if len(raw) > MAX:
        raise ValueError("Bundle too large")
    body = structure(raw)
    if unstructure(body) != raw:
        return "Raw\n" + raw
    glossary, shortened = ('', body) if literal else abbreviate(raw, body, count)
    prefix = HEADER if SEP in raw else "P1 pack. ~ plus one letter expands literally."
    options = ["Raw\n" + raw, prefix + "\n\n" + body]
    if glossary:
        options.append(prefix + "\n" + glossary + "\n" + shortened)
    result = min(options, key=count)
    try:
        if decode(result) != raw:
            return options[0]
    except (ValueError, KeyError):
        return options[0]
    return result


def decode(message):
    if len(message) > MAX + 1024:
        raise ValueError("Bundle too large")
    if message.startswith("Raw\n"):
        return message[4:]
    head, sep, body = message.partition("\n\n")
    title, *entries = head.split("\n")
    if not sep or title not in (HEADER, "P1 pack. ~ plus one letter expands literally.") or len(entries) > len(SYMBOLS):
        raise ValueError("Invalid bundle")
    if entries and entries[0].startswith(">path|lines = File "):
        default = entries.pop(0).split(" = File ", 1)[1]
        if len(default) > 80:
            raise ValueError("Invalid default")
        if len(body) + body.count("\n>") * (len(default) + 12) > MAX * 2:
            raise ValueError("Expansion limit")
        body = sub(r"^>([^|\n]+)\|(\d+)$", lambda m: f"File {m[1]}|{default}|{m[2]} lines", body)
    table = {}
    for entry in entries:
        key, sep, value = entry.partition("=")
        if len(value) > 500 or not sep or key in table or not re.fullmatch(r"~[a-zA-Z]", key):
            raise ValueError("Invalid alias")
        table[key] = value
    if table:
        expanded = len(body) + sum(len(value) * body.count(key) for key,value in table.items())
        if expanded > MAX * 2:
            raise ValueError("Expansion limit")
        try:
            body = re.sub(r"~[a-zA-Z]", lambda m: table[m[0]], body)
        except KeyError as exc:
            raise ValueError("Undefined alias") from exc
    return unstructure(body)


def delta(previous, current):
    """Only for a reader that retains the preceding complete text."""
    if max(len(previous), len(current)) > MAX or max(previous.count("\n"), current.count("\n")) > 2500:
        raise ValueError("Use a full bundle for large reports")
    a, b = previous.split("\n"), current.split("\n")
    patch = ["D2 prior SHA256 " + digest(previous), "Result SHA256 " + digest(current),
             "Copy original lines (1-based), or insert the next N lines."]
    for op, i, j, k, end in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            patch.append(f"Copy {i+1}-{j}")
        elif end > k:
            patch.append(f"Insert {end-k}")
            patch.extend(b[k:end])
    return "\n".join(patch)


def apply(previous, patch):
    if max(len(previous), len(patch)) > MAX or patch.count("\n") > 10000:
        raise ValueError("Patch too large")
    first, target, instructions, *ops = patch.split("\n")
    if instructions != "Copy original lines (1-based), or insert the next N lines.":
        raise ValueError("Unknown instructions")
    if first != "D2 prior SHA256 " + digest(previous):
        raise ValueError("Missing or stale base")
    lines, out, cursor, size = previous.split("\n"), [], 0, 0
    while cursor < len(ops):
        op = ops[cursor]
        cursor += 1
        if match := re.fullmatch(r"Copy (\d+)-(\d+)", op):
            start, end = map(int, match.groups())
            if not 1 <= start <= end <= len(lines):
                raise ValueError("Invalid range")
            chunk = lines[start-1:end]
        elif match := re.fullmatch(r"Insert (\d+)", op):
            n = int(match[1])
            if cursor+n > len(ops):
                raise ValueError("Missing lines")
            chunk = ops[cursor:cursor+n]
            cursor += n
        else:
            raise ValueError("Unknown record")
        size += sum(len(s)+1 for s in chunk)
        if size > MAX+1:
            raise ValueError("Expansion limit")
        out.extend(chunk)
    text = "\n".join(out)
    if target != "Result SHA256 " + digest(text):
        raise ValueError("Corrupt result")
    return text


MODES = ("safe", "compact", "incremental")


def transfer(documents, mode, *, previous=None, base_sha256=None, estimator=None):
    """Build a message and the receiver state for a subsequent explicitly acknowledged turn."""
    if mode not in MODES or len(documents) not in (1, 5):
        raise ValueError("Expected one pack or five context reports and a supported compression mode")
    if base_sha256 and mode != "incremental":
        raise ValueError("A base digest requires incremental mode")
    estimator = estimator or TokenEstimator()
    raw = SEP.join(documents)
    if any(SEP in doc for doc in documents) or raw.split(SEP) != list(documents):
        # A report can itself contain a Markdown separator. Keep boundaries explicit.
        message = "J1 " + json.dumps(documents, ensure_ascii=False)
        if len(message) > MAX:
            raise ValueError("Bundle too large")
        return dict(message=message, snapshot=message, sha256=digest(message), delta=False,
                    before=sum(estimator.count(d) for d in documents), after=estimator.count(message))
    full = encode(raw, literal=mode == "safe", estimator=estimator)
    message = full
    if (mode == "incremental" and previous and base_sha256
            and not previous.startswith("J1 ") and digest(previous) == base_sha256 and previous.count(SEP) == full.count(SEP)):
        try:
            patch = delta(previous, full)
            if estimator.count(patch) < estimator.count(full) and apply(previous, patch) == full:
                message = patch
        except ValueError:
            pass  # Too large for a bounded diff. The complete snapshot remains valid.
    if decode(full) != raw:
        raise ValueError("Cannot verify compressed report")
    return dict(message=message, snapshot=full, sha256=digest(full),
                delta=message != full, before=sum(estimator.count(d) for d in documents),
                after=estimator.count(message))


def restore(message, *, previous=None, expected_sha256=None):
    """Return original LF-normalized reports and the exact snapshot for the next turn."""
    snapshot = message
    if message.startswith("D2 "):
        if not previous:
            raise ValueError("Missing previous snapshot. Request a full transfer.")
        snapshot = apply(previous, message)
    if expected_sha256 and digest(snapshot) != expected_sha256:
        raise ValueError("Snapshot digest mismatch")
    if snapshot.startswith("J1 "):
        if len(snapshot) > MAX:
            raise ValueError("Bundle too large")
        reports = json.loads(snapshot[3:])
        if not isinstance(reports, list) or not all(isinstance(s, str) for s in reports):
            raise ValueError("Invalid reports")
    else:
        reports = decode(snapshot).split(SEP)
    if len(reports) not in (1, 5):
        raise ValueError("Invalid report count")
    return reports, snapshot


def _local_text(path):
    if path.is_symlink() or path.resolve(strict=True) != path or path.stat().st_nlink != 1:
        raise ValueError(f"Unsafe context input: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(MAX + 1)
    if len(data) > MAX:
        raise ValueError("Report too large for transfer")
    return data.decode("utf8").replace("\r\n", "\n")


def export(builder, result, mode, scope, base_sha256=None):
    """Keep normal artifacts intact. Write only verified secondary output."""
    folder = builder.config.cache_root / "skill-output"
    if folder.is_symlink() or folder.resolve(strict=True) != folder:
        raise ValueError("Unsafe transfer directory")
    reports = [result["content"]]
    if scope == "context":
        pit = builder.config.project_root / "psi-out"
        sources = (folder / "READ_FIRST.md", pit / "LLM_CONTEXT.md",
                   pit / "GRAPH_REPORT.md", folder / "CHANGED_CONTEXT.md")
        reports = [_local_text(p) for p in sources] + reports
    elif scope != "pack":
        raise ValueError("Unknown compression scope")

    state = folder / "SNAPSHOT.txt"
    output = folder / "TRANSFER.txt"
    previous = None
    if mode == "incremental" and base_sha256:
        try:
            previous = _local_text(state)
        except (OSError, ValueError, RuntimeError):
            previous = None
    item = transfer(reports, mode, previous=previous, base_sha256=base_sha256,
                    estimator=builder.estimator)
    restored, _ = restore(item["message"], previous=previous, expected_sha256=item["sha256"])
    if restored != reports:
        raise ValueError("Incomplete context transfer")
    if output.is_symlink() or state.is_symlink():
        raise ValueError("Unsafe compression output")
    builder._write_skill_file(state, item["snapshot"])
    builder._write_skill_file(output, item["message"])
    return item, output
