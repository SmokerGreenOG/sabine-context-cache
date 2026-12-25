"""
Utility helpers for Context Cache Manager.
"""

from __future__ import annotations

from pathlib import Path

# Known file categories based on extension and path patterns
EXTENSION_CATEGORIES: dict[str, str] = {
    # Source code
    ".py": "source",
    ".js": "source",
    ".ts": "source",
    ".tsx": "source",
    ".jsx": "source",
    ".rs": "source",
    ".go": "source",
    ".php": "source",
    ".java": "source",
    ".c": "source",
    ".cpp": "source",
    ".h": "source",
    ".hpp": "source",
    ".cs": "source",
    ".rb": "source",
    ".swift": "source",
    ".kt": "source",
    ".scala": "source",
    ".ex": "source",
    ".exs": "source",
    ".elm": "source",
    ".vue": "source",
    ".svelte": "source",
    # Configuration
    ".json": "config",
    ".yaml": "config",
    ".yml": "config",
    ".toml": "config",
    ".ini": "config",
    ".cfg": "config",
    ".env": "config",
    ".env.example": "config",
    # Documentation
    ".md": "docs",
    ".mdx": "docs",
    ".rst": "docs",
    ".txt": "docs",
    ".adoc": "docs",
    # Tests
    ".test.js": "test",
    ".spec.js": "test",
    ".test.ts": "test",
    ".spec.ts": "test",
    # Assets
    ".svg": "asset",
    ".png": "asset",
    ".jpg": "asset",
    ".jpeg": "asset",
    ".gif": "asset",
    ".ico": "asset",
    ".webp": "asset",
    ".css": "asset",
    ".scss": "asset",
    ".less": "asset",
    # Lock files
    ".lock": "lock",
    # Build output
    ".pyc": "build",
    ".class": "build",
    ".o": "build",
    ".obj": "build",
}

# Directories that identify test locations
TEST_DIR_NAMES = {"tests", "test", "__tests__", "spec", "specs"}

# Binary extensions that should never be summarized
BINARY_EXTENSIONS = {
    ".exe", ".dll", ".so", ".dylib", ".bin", ".dat",
    ".mp4", ".mp3", ".wav", ".ogg", ".flac", ".mov", ".avi",
    ".zip", ".tar", ".gz", ".rar", ".7z", ".iso",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".db", ".sqlite", ".sqlite3",
    ".pyc", ".pyo", ".class",
}


def get_language(file_path: str | Path) -> str:
    """Detect language from file extension."""
    ext = Path(file_path).suffix.lower()
    language_map = {
        ".py": "Python",
        ".js": "JavaScript",
        ".ts": "TypeScript",
        ".tsx": "TypeScript React",
        ".jsx": "JavaScript React",
        ".rs": "Rust",
        ".go": "Go",
        ".php": "PHP",
        ".java": "Java",
        ".c": "C",
        ".cpp": "C++",
        ".h": "C/C++ Header",
        ".hpp": "C++ Header",
        ".cs": "C#",
        ".rb": "Ruby",
        ".swift": "Swift",
        ".kt": "Kotlin",
        ".scala": "Scala",
        ".json": "JSON",
        ".yaml": "YAML",
        ".yml": "YAML",
        ".toml": "TOML",
        ".ini": "INI",
        ".cfg": "Config",
        ".md": "Markdown",
        ".mdx": "MDX",
        ".rst": "reStructuredText",
        ".html": "HTML",
        ".css": "CSS",
        ".scss": "SCSS",
        ".less": "Less",
        ".sql": "SQL",
        ".sh": "Shell",
        ".bash": "Bash",
        ".ps1": "PowerShell",
        ".bat": "Batch",
        ".dockerfile": "Dockerfile",
        ".vue": "Vue",
        ".svelte": "Svelte",
    }
    return language_map.get(ext, ext.lstrip(".") if ext else "unknown")


def get_file_category(file_path: str | Path) -> str:
    """Categorize a file based on extension and path."""
    path = Path(file_path)
    ext = path.suffix.lower()
    name = path.name

    # Check binary first
    if ext in BINARY_EXTENSIONS:
        return "binary"

    # Check extension map
    if ext in EXTENSION_CATEGORIES:
        cat = EXTENSION_CATEGORIES[ext]
        if cat == "source":
            # Check if it's in a test directory
            parts = path.parts
            if any(d in TEST_DIR_NAMES for d in parts):
                return "test"
        return cat

    # Special filenames
    if name in ("Dockerfile", "docker-compose.yml", "docker-compose.yaml"):
        return "config"
    if name.endswith(".test.py") or name.endswith("_test.py") or name.endswith("test.py"):
        return "test"
    if name.startswith("test_") and ext == ".py":
        return "test"

    # Check if inside test directory
    if any(d in TEST_DIR_NAMES for d in path.parts):
        return "test"

    # Check if it's a lockfile
    if "lock" in name.lower():
        return "lock"

    # Config patterns
    if any(pattern in name.lower() for pattern in ("config", ".env.", "settings", ".rc", "makefile")):
        return "config"

    # Docs patterns
    if name.lower() in ("readme.md", "changelog.md", "contributing.md", "license", "licence"):
        return "docs"

    return "other"


def is_binary(file_path: str | Path) -> bool:
    """Check if a file is binary by extension or content sampling."""
    ext = Path(file_path).suffix.lower()
    if ext in BINARY_EXTENSIONS:
        return True
    # Try content-based detection
    try:
        with open(file_path, "rb") as f:
            chunk = f.read(1024)
        return b"\x00" in chunk
    except OSError:
        return True


def estimate_tokens(text: str, token_per_char: float = 0.25) -> int:
    """Estimate token count from text length.

    Default ratio: ~4 chars per token (GPT-style tokenizers).
    Falls back to rough character-based estimation when tiktoken is unavailable.
    """
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except ImportError:
        return max(1, int(len(text) * token_per_char))


def format_size(size_bytes: int) -> str:
    """Format bytes to human-readable string."""
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


def format_timestamp(ts: float) -> str:
    """Format a Unix timestamp to ISO string."""
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def redact_secret(value: str) -> str:
    """Redact a detected secret value for safe output."""
    if not value or len(value) < 4:
        return "[REDACTED]"
    if len(value) <= 8:
        return value[:2] + "***"
    return value[:4] + "****************" + value[-4:]


def clamp(value: int, minimum: int, maximum: int) -> int:
    """Clamp a value between min and max."""
    return max(minimum, min(value, maximum))
