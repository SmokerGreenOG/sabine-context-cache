"""
File summarization layer.

Generates multiple levels of file summaries:
- Short summary (3-5 lines)
- Detailed summary (practical explanation)
- Symbol summary (delegated to symbol_extractor)
- Risk notes (delegated to risk_scanner)

Works in local-only mode without requiring external LLM APIs.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional


from .config import Config
from .risk_scanner import scan_file, risks_to_json
from .symbol_extractor import extract_symbols
from .utils import get_language, is_binary


def generate_summaries(
    file_path: str | Path,
    config: Config,
    content: Optional[str] = None,
) -> dict[str, Any]:
    """Generate all summary types for a file.

    Returns a dict with: short_summary, detailed_summary, symbols,
    imports, risk_notes, relevance_tags.
    """
    path = Path(file_path)
    language = get_language(path)
    ext = path.suffix.lower()

    if content is None:
        if is_binary(path):
            return _binary_summary(path, ext)
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except (OSError, UnicodeDecodeError):
            return _error_summary(path)

    max_lines = config.get("maxSummaryLines", 5)
    short = _build_short_summary(path, content, language, ext, max_lines)
    detailed = _build_detailed_summary(path, content, language, ext)

    # Symbol extraction
    symbols = {}
    if config.get("detectRoutes", True) or config.get("detectTests", True):
        symbols = extract_symbols(path, language)

    # Imports from symbols
    imports_list = symbols.get("imports", [])

    # RISK SCANNING — now actually called!
    risk_notes = "[]"
    if config.get("riskScan", True) or config.get("detectSecrets", True):
        try:
            findings = scan_file(path, detect_secrets=config.get("detectSecrets", True))
            risk_notes = risks_to_json(findings)
        except Exception as exc:
            logging.getLogger(__name__).warning("RISK_SCAN_FAILED: %s", exc)
            risk_notes = risks_to_json([{
                "type": "scanner_error",
                "name": "Risk scan failed",
                "severity": "high",
                "line": None,
                "detail": str(exc),
                "recommendation": "Treat this file as unscanned and investigate the scanner failure.",
            }])

    # Relevance tags
    tags = _build_relevance_tags(path, content, language, ext, symbols)

    return {
        "short_summary": short,
        "detailed_summary": detailed,
        "symbols": json.dumps(symbols),
        "imports": json.dumps(imports_list),
        "risk_notes": risk_notes,
        "relevance_tags": json.dumps(tags),
    }


def _build_short_summary(
    path: Path, content: str, language: str, ext: str, max_lines: int
) -> str:
    """Build a 3-5 line summary of what the file does."""
    lines = content.split("\n")
    line_count = len(lines)

    # Extract the first docstring or comment block
    doc = _extract_docstring(content, ext)

    # Build summary
    parts = [f"File: {path.name}"]
    parts.append(f"Language: {language}")
    parts.append(f"Size: {line_count} lines")

    if doc:
        parts.append(f"Description: {doc[:120]}")

    # Add symbol counts
    symbols = extract_symbols(path, language)
    funcs = len(symbols.get("functions", []))
    classes = len(symbols.get("classes", []))
    routes = len(symbols.get("routes", []))
    imports = len(symbols.get("imports", []))

    detail = []
    if funcs:
        detail.append(f"{funcs} function(s)")
    if classes:
        detail.append(f"{classes} class(es)")
    if routes:
        detail.append(f"{routes} route(s)")
    if imports:
        detail.append(f"{imports} import(s)")

    if detail:
        parts.append("Contains: " + ", ".join(detail))

    return "\n".join(parts[:max_lines])


def _build_detailed_summary(
    path: Path, content: str, language: str, ext: str
) -> str:
    """Build a detailed practical explanation."""
    lines = content.split("\n")
    line_count = len(lines)
    doc = _extract_docstring(content, ext)
    symbols = extract_symbols(path, language)

    parts = [
        f"# {path.name} — Detailed Summary",
        "",
        f"**Language:** {language}",
        f"**Lines:** {line_count}",
        f"**Path:** {path.name}",
        "",
    ]

    if doc:
        parts.append(f"**Description:** {doc}")
        parts.append("")

    # Structure overview
    parts.append("## Structure")
    parts.append("")

    funcs = symbols.get("functions", [])
    classes = symbols.get("classes", [])
    methods = symbols.get("methods", [])
    routes = symbols.get("routes", [])
    constants = symbols.get("constants", [])
    cli_cmds = symbols.get("cli_commands", [])

    if classes:
        parts.append(f"**Classes:** {', '.join(classes[:10])}")
    if funcs:
        parts.append(f"**Functions:** {', '.join(funcs[:15])}")
    if methods:
        parts.append(f"**Methods:** {', '.join(methods[:10])}")
    if routes:
        parts.append(f"**Routes:** {', '.join(routes[:10])}")
    if constants:
        parts.append(f"**Constants:** {', '.join(constants[:10])}")
    if cli_cmds:
        parts.append(f"**CLI Commands:** {', '.join(cli_cmds[:10])}")

    parts.append("")

    # Dependencies
    imports = symbols.get("imports", [])
    if imports:
        parts.append("## Dependencies")
        for imp in imports[:15]:
            parts.append(f"- {imp}")
        parts.append("")

    return "\n".join(parts)


def _extract_docstring(content: str, ext: str) -> Optional[str]:
    """Extract the first docstring or comment block from file content."""
    if ext == ".py":
        # Python docstring
        match = re.search(r'"""(.*?)"""', content, re.DOTALL)
        if match:
            return match.group(1).strip().split("\n")[0].strip()
        # Fallback: first comment block
        comments = []
        for line in content.split("\n"):
            stripped = line.strip()
            if stripped.startswith("#"):
                comments.append(stripped.lstrip("# ").strip())
            elif comments:
                break
        if comments:
            return " ".join(comments[:3])
    elif ext in (".js", ".ts", ".jsx", ".tsx"):
        match = re.search(r"/\*\*(.*?)\*/", content, re.DOTALL)
        if match:
            return match.group(1).strip().split("\n")[0].strip().lstrip("* ")
        # First comment block
        comments = []
        for line in content.split("\n"):
            stripped = line.strip()
            if stripped.startswith("//"):
                comments.append(stripped.lstrip("/ ").strip())
            elif comments:
                break
        if comments:
            return " ".join(comments[:3])
    elif ext in (".rs", ".go", ".php"):
        match = re.search(r"/\*\*(.*?)\*/", content, re.DOTALL)
        if match:
            return match.group(1).strip().split("\n")[0].strip().lstrip("* ")
    elif ext == ".md":
        # First non-empty non-heading line
        for line in content.split("\n"):
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                return stripped[:120]
    return None


def _build_relevance_tags(
    path: Path, content: str, language: str, ext: str, symbols: dict
) -> list[str]:
    """Build relevance tags for the file."""
    tags = []
    name = path.name.lower()
    dir_name = path.parent.name.lower() if path.parent.name else ""

    # Category-based tags
    if "test" in dir_name or name.startswith("test_") or name.endswith("_test"):
        tags.append("testing")
    if "auth" in name or "login" in name or "session" in name:
        tags.append("authentication")
    if "api" in name or "route" in name or "endpoint" in name:
        tags.append("api")
    if "config" in name or "setting" in name or ".env" in name:
        tags.append("configuration")
    if "db" in name or "database" in name or "model" in name:
        tags.append("database")
    if "util" in name or "helper" in name or "common" in name:
        tags.append("utilities")
    if "cli" in name or "command" in name or "main" in name:
        tags.append("cli")
    if "readme" in name:
        tags.append("documentation")
    if "docker" in name:
        tags.append("containerization")
    if "ci" in name or "jenkins" in name or "github" in name:
        tags.append("ci-cd")
    if "security" in name or "auth" in name or "crypto" in name:
        tags.append("security")
    if "log" in name:
        tags.append("logging")
    if "error" in name or "exception" in name:
        tags.append("error-handling")
    if "upload" in name or "download" in name:
        tags.append("file-transfer")
    if "middleware" in name:
        tags.append("middleware")

    # Symbol-based tags
    if symbols.get("routes"):
        tags.append("has-routes")
    if symbols.get("cli_commands"):
        tags.append("has-cli")
    if len(symbols.get("imports", [])) > 10:
        tags.append("high-dependency")

    return list(set(tags))


def _binary_summary(path: Path, ext: str) -> dict[str, Any]:
    return {
        "short_summary": f"Binary file: {path.name} ({ext})",
        "detailed_summary": "Binary file — not summarized.",
        "symbols": "{}",
        "imports": "[]",
        "risk_notes": "[]",
        "relevance_tags": json.dumps(["binary"]),
    }


def _error_summary(path: Path) -> dict[str, Any]:
    return {
        "short_summary": f"Unreadable file: {path.name}",
        "detailed_summary": "Could not read file.",
        "symbols": "{}",
        "imports": "[]",
        "risk_notes": "[]",
        "relevance_tags": "[]",
    }
