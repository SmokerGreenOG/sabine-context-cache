"""
Lightweight static security scanner.

Detects potential security issues in source code without false certainty.
Uses conservative pattern matching and always flags as "potential" or "needs review".
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .utils import redact_secret


class RiskScanError(RuntimeError):
    """Raised when a file cannot be scanned reliably."""


# Each literal is a necessary condition, never a sufficient match. A rule
# without a registered condition always takes the full regular-expression path.
_REQUIRED: dict[str, tuple[str, ...]] = {}


def _rule(*alternatives: str, rule: tuple[str, str, str]) -> tuple[str, str, str]:
    _REQUIRED[rule[0]] = alternatives
    return rule


def _candidates(rules, folded):
    for rule in rules:
        required = _REQUIRED.get(rule[0])
        if not required or any(word in folded for word in required):
            yield rule


# Secret patterns — conservative detection
SECRET_PATTERNS: list[tuple[str, str, str]] = [
    # (pattern, name, severity)
    _rule("api", rule=(r"(?i)(?:api[_-]?key|apikey)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "API Key", "high")),
    _rule("secret", rule=(r"(?i)(?:secret[_-]?key|secretkey)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "Secret Key", "high")),
    _rule("access", rule=(r"(?i)(?:access[_-]?token|accesstoken)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "Access Token", "high")),
    _rule("private", rule=(r"(?i)(?:private[_-]?key|privatekey)\s*[:=]\s*['\"]([^'\"]{20,})['\"]", "Private Key", "critical")),
    _rule("password", rule=(r"(?i)password\s*[:=]\s*['\"]([^'\"]+)['\"]", "Password", "high")),
    _rule("url", rule=(r"(?i)(?:database[_-]?url|db[_-]?url)\s*[:=]\s*['\"]([^'\"]+)['\"]", "Database URL", "medium")),
    _rule("jwt", rule=(r"(?i)(?:jwt[_-]?secret|jwtsecret)\s*[:=]\s*['\"]([^'\"]+)['\"]", "JWT Secret", "high")),
    _rule("aws", rule=(r"(?i)(?:aws[_-]?secret|aws[_-]?key)\s*[:=]\s*['\"]([^'\"]+)['\"]", "AWS Credential", "critical")),
    _rule("token", rule=(r"(?i)(?:github[_-]?token|gh[_-]?token)\s*[:=]\s*['\"]([^'\"]+)['\"]", "GitHub Token", "high")),
    _rule("stripe", rule=(r"(?i)stripe[_-]?(?:secret|key)\s*[:=]\s*['\"]([^'\"]+)['\"]", "Stripe Key", "high")),
    _rule("paypal", rule=(r"(?i)paypal[_-]?(?:client[_-]?secret|secret)\s*[:=]\s*['\"]([^'\"]+)['\"]", "PayPal Secret", "high")),
    _rule("bearer", "auth", rule=(r"(?i)(?:bearer|auth[_-]?token)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "Bearer Token", "medium")),
    _rule("connection", rule=(r"(?i)connection[_-]?string\s*[:=]\s*['\"]([^'\"]+)['\"]", "Connection String", "medium")),
    _rule("begin", rule=(r"-----BEGIN\s*(?:RSA|EC|DSA|OPENSSH)\s*PRIVATE\s*KEY-----", "SSH Private Key", "critical")),
]

# Risky code patterns
RISK_PATTERNS: list[tuple[str, str, str]] = [
    _rule("eval", rule=(r"\beval\s*\(", "eval() usage", "high")),
    _rule("exec", rule=(r"\bexec\s*\(", "exec() usage", "high")),
    _rule("os.system", rule=(r"\bos\.system\s*\(", "os.system() — shell command", "medium")),
    _rule("subprocess.", rule=(r"\bsubprocess\.(?:call|Popen|run)\s*\(.*shell\s*=\s*True", "subprocess with shell=True", "medium")),
    _rule("shutil.rmtree", rule=(r"\bshutil\.rmtree\s*\(", "Recursive directory deletion", "medium")),
    _rule("os.remove", rule=(r"\bos\.remove\s*\(", "File deletion", "low")),
    _rule("os.system", rule=(r"\binput\s*\(.*\)\s*in\s*os\.system", "User input in shell command", "high")),
    _rule("select", rule=(r"(?i)SELECT\s+.*\s+WHERE\s+.*%\s*s", "SQL string formatting (injection risk)", "medium")),
    _rule("cors", "allow_all_origins", rule=(r"(?i)cors\s*\(\s*\)|CORS_ORIGIN_ALLOW_ALL|allow_all_origins", "Permissive CORS", "medium")),
    _rule("debug", rule=(r"(?i)debug\s*=\s*True", "Debug mode enabled", "low")),
    _rule("exec", rule=(r"\bexec\s*\(\s*.*\+", "Dynamic exec with concatenation", "high")),
    _rule("__import__", rule=(r"\b__import__\s*\(\s*.*\+", "Dynamic import", "medium")),
    _rule("pickle.", rule=(r"(?i)pickle\.(?:loads|load)\s*\(", "Pickle deserialization (unsafe)", "high")),
    _rule("yaml.load", rule=(r"(?i)yaml\.load\s*\((?![^)]*SafeLoader)", "Unsafe YAML loading", "medium")),
    _rule("request.", rule=(r"\brequest\.(?:get|post|put|delete)\s*\(.*verify\s*=\s*False", "SSL verification disabled", "low")),
    _rule("admin", rule=(r"(?i)admin.*route|@.*admin", "Potential admin route", "low")),
    _rule("request.", rule=(r"(?i)file\.(?:save|write).*request\.(?:files|form)", "File upload handling", "medium")),
    _rule("os.chmod", rule=(r"\bos\.chmod\s*\(.*0o777", "World-writable permissions", "medium")),
    _rule("hashlib.md5", rule=(r"(?i)hashlib\.md5\s*\(", "Weak hashing (MD5)", "low")),
    _rule("hashlib.sha1", rule=(r"(?i)hashlib\.sha1\s*\(", "Weak hashing (SHA1)", "low")),
]

# Suspicious obfuscation
OBFUSCATION_PATTERNS: list[tuple[str, str, str]] = [
    _rule("exec", rule=(r"exec\s*\(\s*(?:base64|b64decode|bz2|zlib|gzip)", "Obfuscated exec", "high")),
    _rule("eval", rule=(r"eval\s*\(\s*(?:compile|__import__)", "Obfuscated eval", "high")),
    _rule("getattr", rule=(r"getattr\s*\([^)]*,\s*['\"]__[^'\"]+__['\"]", "Dunder attribute access", "low")),
]


def scan_file(
    file_path: str | Path,
    detect_secrets: bool = True,
) -> list[dict[str, Any]]:
    """Scan a file for potential security issues.

    Returns a list of findings. Each finding has:
    - type: 'secret', 'risk', 'obfuscation'
    - name: human-readable name
    - severity: 'critical', 'high', 'medium', 'low'
    - line: line number (if found)
    - detail: description with redacted values
    - recommendation: manual review note
    """
    path = Path(file_path)
    findings: list[dict[str, Any]] = []

    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise RiskScanError(f"Could not read {path}: {exc}") from exc

    content = "".join(lines)
    # Match Unicode IGNORECASE equivalents of ASCII i, s and k without
    # changing the text used to extract the actual match and line number.
    folded = content.replace("İ", "i").replace("ı", "i").replace("ſ", "s").replace("K", "k").lower()

    # Secret detection
    if detect_secrets:
        for pattern, name, severity in _candidates(SECRET_PATTERNS, folded):
            for match in re.finditer(pattern, content):
                # Try to find line number
                line_no = _find_line(lines, match.start(), content)
                value = match.group(1) if match.lastindex else match.group(0)
                redacted = redact_secret(value) if match.lastindex else "[REDACTED]"
                findings.append({
                    "type": "secret",
                    "name": f"Possible hardcoded {name}",
                    "severity": severity,
                    "line": line_no,
                    "detail": f"Value: {redacted}",
                    "recommendation": f"Move {name} to environment variable or secrets manager. Needs manual review.",
                })

    # Risk pattern detection
    for pattern, name, severity in _candidates(RISK_PATTERNS, folded):
        for match in re.finditer(pattern, content):
            # Skip if inside a comment (heuristic)
            line_no = _find_line(lines, match.start(), content)
            line_text = lines[line_no - 1] if 1 <= line_no <= len(lines) else ""
            stripped = line_text.strip()
            if stripped.startswith("#") or stripped.startswith("//") or stripped.startswith("/*"):
                continue
            findings.append({
                "type": "risk",
                "name": f"Potential issue: {name}",
                "severity": severity,
                "line": line_no,
                "detail": f"Found: {match.group(0)[:60]}",
                "recommendation": "Needs manual review to determine if this is safe in context.",
            })

    # Obfuscation detection
    for pattern, name, severity in _candidates(OBFUSCATION_PATTERNS, folded):
        for match in re.finditer(pattern, content):
            line_no = _find_line(lines, match.start(), content)
            findings.append({
                "type": "obfuscation",
                "name": f"Suspicious: {name}",
                "severity": severity,
                "line": line_no,
                "detail": "Potentially obfuscated code execution",
                "recommendation": "Manual review required. Obfuscated code execution can hide malicious behavior.",
            })

    return findings


def _find_line(lines: list[str], char_pos: int, content: str) -> int:
    """Find the 1-indexed line number for a character position."""
    return content.count("\n", 0, char_pos) + 1


def scan_file_quick(file_path: str | Path) -> bool:
    """Quick check: does this file have ANY potential issues? Returns True if suspicious."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError:
        return False

    # Quick scan for high-priority patterns only
    quick_patterns = [
        r"-----BEGIN\s*(?:RSA|EC|DSA|OPENSSH)\s*PRIVATE\s*KEY-----",
        r"(?i)(?:api[_-]?key|secret[_-]?key|password)\s*[:=]\s*['\"][^'\"]{8,}['\"]",
        r"\beval\s*\(\s*.*\+",
        r"\bexec\s*\(\s*.*\+",
    ]
    for pattern in quick_patterns:
        if re.search(pattern, content):
            return True
    return False


def format_findings(findings: list[dict[str, Any]]) -> str:
    """Format findings as a readable string for reports."""
    if not findings:
        return "No potential issues detected (caveat: automated scan only — manual review recommended)."

    parts = []
    by_severity = {"critical": [], "high": [], "medium": [], "low": []}
    for f in findings:
        by_severity.setdefault(f["severity"], []).append(f)

    for sev in ("critical", "high", "medium", "low"):
        items = by_severity.get(sev, [])
        if items:
            parts.append(f"\n### {sev.upper()} ({len(items)})")
            for item in items:
                line_info = f" (line {item['line']})" if item.get("line") else ""
                parts.append(f"- [{item['type']}] {item['name']}{line_info}")
                parts.append(f"  {item['detail']}")

    return "\n".join(parts)


def risks_to_json(findings: list[dict[str, Any]]) -> str:
    """Convert findings to JSON string for database storage."""
    return json.dumps(findings, indent=2)
