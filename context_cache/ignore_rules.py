"""
Ignore rule handling for the project scanner.

Respects .gitignore, .dockerignore, .cacheignore, .contextcacheignore,
and built-in patterns for common vendor/build directories.
"""

from __future__ import annotations

from pathlib import Path

# Directories that are ALWAYS skipped (not configurable)
ALWAYS_SKIP_DIRS: set[str] = {
    ".git",
    ".context-cache",
    ".hermes",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".tox",
    ".eggs",
    "*.egg-info",
}

# Directories skipped by default but can be overridden
DEFAULT_SKIP_DIRS: set[str] = {
    "vendor",
    "dist",
    "build",
    ".sabine-build",
    ".next",
    ".nuxt",
    ".venv",
    "venv",
    ".env",
    ".idea",
    ".vscode",
    "target",
    "out",
    ".turbo",
    ".cache",
    ".sass-cache",
    "coverage",
    "htmlcov",
    ".nyc_output",
    "bower_components",
}

# Ignore files to look for (in priority order)
IGNORE_FILES = [
    ".contextcacheignore",
    ".gitignore",
    ".dockerignore",
    ".cacheignore",
]


class IgnoreRules:
    """Manages ignore patterns from multiple sources."""

    def __init__(self, project_root: str | Path, extra_excludes: list[str] | None = None):
        self.project_root = Path(project_root).resolve()
        self._skip_dirs: set[str] = set(DEFAULT_SKIP_DIRS)
        self._skip_patterns: list[str] = []
        self._always_skip = ALWAYS_SKIP_DIRS
        self._paths_compiled = False
        self._pathspec = None

        if extra_excludes:
            for d in extra_excludes:
                self._skip_dirs.add(d)

        self._load_ignore_files()

    def _load_ignore_files(self) -> None:
        """Load patterns from ignore files in the project root."""
        patterns: list[str] = []

        for filename in IGNORE_FILES:
            ignore_path = self.project_root / filename
            if ignore_path.is_file():
                try:
                    with open(ignore_path, "r", encoding="utf-8") as f:
                        for line in f:
                            stripped = line.strip()
                            if stripped and not stripped.startswith("#"):
                                patterns.append(stripped)
                except OSError:
                    pass

        self._skip_patterns = patterns
        self._paths_compiled = False

    def _compile_pathspec(self) -> None:
        """Compile pathspec patterns lazily."""
        if self._paths_compiled:
            return
        try:
            import pathspec
            self._pathspec = pathspec.PathSpec.from_lines(
                "gitignore" if hasattr(pathspec.patterns, "gitignore") else "gitwildmatch",
                self._skip_patterns,
            )
        except ImportError:
            self._pathspec = None
        self._paths_compiled = True

    def should_skip(self, rel_path: str, is_dir: bool = False) -> bool:
        """Check if a path should be skipped.

        Args:
            rel_path: Path relative to project root.
            is_dir: Whether this path is a directory.
        """
        parts = rel_path.replace("\\", "/").split("/")

        # Check always-skip directories
        for part in parts:
            if part in self._always_skip:
                return True

        # Check default-skip directories
        for part in parts:
            if part in self._skip_dirs:
                # .vscode can be explicitly allowed
                if part != ".vscode":
                    return True

        # Check gitignore-style patterns
        self._compile_pathspec()
        if self._pathspec and self._skip_patterns:
            # pathspec matches against relative paths
            check_path = rel_path + "/" if is_dir else rel_path
            if self._pathspec.match_file(check_path):
                return True

        return False

    def should_skip_dirname(self, dirname: str) -> bool:
        """Quick check: should a directory name be skipped outright?"""
        if dirname in self._always_skip:
            return True
        if dirname in self._skip_dirs:
            return True
        return False
