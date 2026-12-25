"""
Tests for the risk_scanner module.
"""

import tempfile
from pathlib import Path

import pytest

from context_cache.risk_scanner import scan_file, scan_file_quick, format_findings


def test_scan_secrets():
    """Should detect hardcoded secrets."""
    content = 'API_KEY = "sk-1234567890abcdef"\n'
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        findings = scan_file(path, detect_secrets=True)
        secrets = [f for f in findings if f["type"] == "secret"]
        assert len(secrets) >= 1
        # Value should be redacted
        assert "sk-****" in secrets[0]["detail"] or "[REDACTED]" in secrets[0]["detail"] or "***" in secrets[0]["detail"]
        assert secrets[0]["severity"] == "high"
    finally:
        Path(path).unlink()


def test_scan_eval():
    """Should detect eval() usage."""
    content = "x = eval(user_input + '.strip()')\n"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        findings = scan_file(path, detect_secrets=False)
        risks = [f for f in findings if "eval" in f.get("name", "").lower()]
        assert len(risks) >= 1
    finally:
        Path(path).unlink()


def test_scan_shell_true():
    """Should detect subprocess with shell=True."""
    content = 'subprocess.run(cmd, shell=True)\n'
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        findings = scan_file(path, detect_secrets=False)
        subprocess_risks = [f for f in findings if "shell" in f.get("name", "").lower()]
        assert len(subprocess_risks) >= 1
    finally:
        Path(path).unlink()


def test_scan_clean_file():
    """Clean file should have no findings."""
    content = 'def hello():\n    return "world"\n'
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        findings = scan_file(path, detect_secrets=True)
        assert len(findings) == 0
    finally:
        Path(path).unlink()


def test_scan_private_key():
    """Should detect SSH private keys."""
    content = "-----BEGIN RSA PRIVATE KEY-----\nsomekey\n-----END RSA PRIVATE KEY-----\n"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        findings = scan_file(path, detect_secrets=True)
        keys = [f for f in findings if "private" in f.get("name", "").lower()]
        assert len(keys) >= 1
        assert keys[0]["severity"] == "critical"
    finally:
        Path(path).unlink()


def test_scan_file_quick():
    """Quick scan should detect obvious issues."""
    content = 'API_KEY = "sk-secret-key-here"\n'
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        assert scan_file_quick(path) is True
    finally:
        Path(path).unlink()


def test_scan_file_quick_clean():
    """Quick scan should return False for clean files."""
    content = 'print("hello")\n'
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(content)
        path = f.name

    try:
        assert scan_file_quick(path) is False
    finally:
        Path(path).unlink()


def test_format_findings_empty():
    """Formatting empty findings should return a message."""
    result = format_findings([])
    assert "No potential issues" in result


def test_format_findings():
    """Formatting findings should produce readable output."""
    findings = [
        {
            "type": "secret",
            "name": "Possible hardcoded API Key",
            "severity": "high",
            "line": 5,
            "detail": "Value: sk-***",
            "recommendation": "Move to env",
        }
    ]
    result = format_findings(findings)
    assert "HIGH" in result
    assert "API Key" in result
