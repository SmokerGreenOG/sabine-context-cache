"""
Tests for the scanner module.
"""

import os
import tempfile
from pathlib import Path

import pytest

from context_cache.config import Config
from context_cache.scanner import Scanner


@pytest.fixture
def temp_project():
    """Create a temporary project directory with various files."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        # Create some source files
        (root / "src").mkdir()
        (root / "src" / "main.py").write_text("print('hello')\n")
        (root / "src" / "utils.py").write_text("def add(a, b):\n    return a + b\n")

        # Config files
        (root / "package.json").write_text('{"name": "test"}\n')
        (root / ".env.example").write_text("API_KEY=\n")

        # Docs
        (root / "README.md").write_text("# Test Project\n")

        # Test files
        (root / "tests").mkdir()
        (root / "tests" / "test_main.py").write_text("def test_hello():\n    pass\n")

        # Directories that should be skipped
        (root / "node_modules").mkdir()
        (root / "node_modules" / "dep.js").write_text("// dep\n")
        (root / ".git").mkdir()
        (root / "__pycache__").mkdir()

        yield root


def test_scanner_basic(temp_project):
    """Scanner should find all non-ignored files."""
    config = Config(temp_project)
    scanner = Scanner(config)
    result = scanner.scan(hash_files=False)

    paths = {f.rel_path for f in result.files}
    assert "src/main.py" in paths
    assert "src/utils.py" in paths
    assert "package.json" in paths
    assert "README.md" in paths
    assert "tests/test_main.py" in paths

    # Should skip node_modules and .git
    assert "node_modules/dep.js" not in paths


def test_scanner_categories(temp_project):
    """Scanner should categorize files correctly."""
    config = Config(temp_project)
    scanner = Scanner(config)
    result = scanner.scan(hash_files=False)

    categories = {f.rel_path: f.category for f in result.files}
    assert categories.get("src/main.py") == "source"
    assert categories.get("tests/test_main.py") == "test"
    assert categories.get("README.md") == "docs"
    assert categories.get("package.json") == "config"


def test_scanner_languages(temp_project):
    """Scanner should detect languages."""
    config = Config(temp_project)
    scanner = Scanner(config)
    result = scanner.scan(hash_files=False)

    langs = {f.rel_path: f.language for f in result.files}
    assert langs.get("src/main.py") == "Python"
    assert langs.get("package.json") == "JSON"
    assert langs.get("README.md") == "Markdown"


def test_scanner_hashing(temp_project):
    """Scanner should hash files when requested."""
    config = Config(temp_project)
    scanner = Scanner(config)
    result = scanner.scan(hash_files=True)

    for f in result.files:
        if not f.is_binary:
            assert f.sha256 is not None
            assert len(f.sha256) == 64  # SHA-256 hex


def test_scanner_respects_config_extensions(temp_project):
    """Scanner should respect includeExtensions config."""
    config = Config(temp_project)
    config["includeExtensions"] = [".py"]  # Only Python
    scanner = Scanner(config)
    result = scanner.scan(hash_files=False)

    paths = {f.rel_path for f in result.files}
    assert "src/main.py" in paths
    assert "src/utils.py" in paths
    assert "tests/test_main.py" in paths
    # Non-Python files should be skipped
    assert "package.json" not in paths
    assert "README.md" not in paths
