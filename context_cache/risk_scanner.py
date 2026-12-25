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


# Secret patterns — conservative detection
SECRET_PATTERNS: list[tuple[str, str, str]] = [
    # (pattern, name, severity)
    (r"(?i)(?:api[_-]?key|apikey)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "API Key", "high"),
    (r"(?i)(?:secret[_-]?key|secretkey)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "Secret Key", "high"),
    (r"(?i)(?:access[_-]?token|accesstoken)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "Access Token", "high"),
    (r"(?i)(?:private[_-]?key|privatekey)\s*[:=]\s*['\"]([^'\"]{20,})['\"]", "Private Key", "critical"),
    (r"(?i)password\s*[:=]\s*['\"]([^'\"]+)['\"]", "Password", "high"),
    (r"(?i)(?:database[_-]?url|db[_-]?url)\s*[:=]\s*['\"]([^'\"]+)['\"]", "Database URL", "medium"),
    (r"(?i)(?:jwt[_-]?secret|jwtsecret)\s*[:=]\s*['\"]([^'\"]+)['\"]", "JWT Secret", "high"),
    (r"(?i)(?:aws[_-]?secret|aws[_-]?key)\s*[:=]\s*['\"]([^'\"]+)['\"]", "AWS Credential", "critical"),
    (r"(?i)(?:github[_-]?token|gh[_-]?token)\s*[:=]\s*['\"]([^'\"]+)['\"]", "GitHub Token", "high"),
    (r"(?i)stripe[_-]?(?:secret|key)\s*[:=]\s*['\"]([^'\"]+)['\"]", "Stripe Key", "high"),
    (r"(?i)paypal[_-]?(?:client[_-]?secret|secret)\s*[:=]\s*['\"]([^'\"]+)['\"]", "PayPal Secret", "high"),
    (r"(?i)(?:bearer|auth[_-]?token)\s*[:=]\s*['\"]([^'\"]{8,})['\"]", "Bearer Token", "medium"),
    (r"(?i)connection[_-]?string\s*[:=]\s*['\"]([^'\"]+)['\"]", "Connection String", "medium"),
    (r"-----BEGIN\s*(?:RSA|EC|DSA|OPENSSH)\s*PRIVATE\s*KEY-----", "SSH Private Key", "critical"),
]

# Risky code patterns
RISK_PATTERNS: list[tuple[str, str, str]] = [
    (r"\beval\s*\(", "eval() usage", "high"),
    (r"\bexec\s*\(", "exec() usage", "high"),
    (r"\bos\.system\s*\(", "os.system() — shell command", "medium"),
    (r"\bsubprocess\.(?:call|Popen|run)\s*\(.*shell\s*=\s*True", "subprocess with shell=True", "medium"),
    (r"\bshutil\.rmtree\s*\(", "Recursive directory deletion", "medium"),
    (r"\bos\.remove\s*\(", "File deletion", "low"),
    (r"\binput\s*\(.*\)\s*in\s*os\.system", "User input in shell command", "high"),
    (r"(?i)SELECT\s+.*\s+WHERE\s+.*%\s*s", "SQL string formatting (injection risk)", "medium"),
    (r"(?i)cors\s*\(\s*\)|CORS_ORIGIN_ALLOW_ALL|allow_all_origins", "Permissive CORS", "medium"),
    (r"(?i)debug\s*=\s*True", "Debug mode enabled", "low"),
    (r"\bexec\s*\(\s*.*\+", "Dynamic exec with concatenation", "high"),
    (r"\b__import__\s*\(\s*.*\+", "Dynamic import", "medium"),
    (r"(?i)pickle\.(?:loads|load)\s*\(", "Pickle deserialization (unsafe)", "high"),
    (r"(?i)yaml\.load\s*\((?![^)]*SafeLoader)", "Unsafe YAML loading", "medium"),
    (r"\brequest\.(?:get|post|put|delete)\s*\(.*verify\s*=\s*False", "SSL verification disabled", "low"),
    (r"(?i)admin.*route|@.*admin", "Potential admin route", "low"),
    (r"(?i)file\.(?:save|write).*request\.(?:files|form)", "File upload handling", "medium"),
    (r"\bos\.chmod\s*\(.*0o777", "World-writable permissions", "medium"),
    (r"(?i)hashlib\.md5\s*\(", "Weak hashing (MD5)", "low"),
    (r"(?i)hashlib\.sha1\s*\(", "Weak hashing (SHA1)", "low"),
]

# Suspicious obfuscation
OBFUSCATION_PATTERNS: list[tuple[str, str, str]] = [
    (r"exec\s*\(\s*(?:base64|b64decode|bz2|zlib|gzip)", "Obfuscated exec", "high"),
    (r"eval\s*\(\s*(?:compile|__import__)", "Obfuscated eval", "high"),
    (r"getattr\s*\([^)]*,\s*['\"]__[^'\"]+__['\"]", "Dunder attribute access", "low"),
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

    # Secret detection
    if detect_secrets:
        for pattern, name, severity in SECRET_PATTERNS:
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
    for pattern, name, severity in RISK_PATTERNS:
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
    for pattern, name, severity in OBFUSCATION_PATTERNS:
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
    return content[:char_pos].count("\n") + 1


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
