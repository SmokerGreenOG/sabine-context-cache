"""
Project scanner that walks through a project directory and collects file metadata.

Respects ignore rules, detects file types, and produces a structured scan result.
"""

from __future__ import annotations

import os
import hashlib
import stat as stat_module
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .config import Config
from .ignore_rules import IgnoreRules
from .utils import BINARY_EXTENSIONS, get_file_category, get_language


@dataclass
class FileEntry:
    """Metadata for a single scanned file."""
    rel_path: str
    abs_path: str
    extension: str
    size_bytes: int
    modified_ts: float
    sha256: Optional[str] = None
    language: str = "unknown"
    category: str = "other"
    is_binary: bool = False


@dataclass
class ScanResult:
    """Result of a project scan."""
    project_root: str
    scan_time: float
    total_files: int = 0
    files: list[FileEntry] = field(default_factory=list)
    skipped_dirs: list[str] = field(default_factory=list)
    skipped_files: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def by_category(self) -> dict[str, list[FileEntry]]:
        result: dict[str, list[FileEntry]] = {}
        for item in self.files:
            result.setdefault(item.category, []).append(item)
        return result

    @property
    def by_language(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for item in self.files:
            result[item.language] = result.get(item.language, 0) + 1
        return result


def _read_stable_file(path: str, project_root: Path) -> tuple[os.stat_result, bool, str]:
    """Read and hash one regular file through one identity-checked descriptor."""
    before = os.lstat(path)
    if stat_module.S_ISLNK(before.st_mode) or not stat_module.S_ISREG(before.st_mode) or before.st_nlink > 1:
        raise OSError("symlink, reparse/hardlink, or non-regular file rejected")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise OSError("file identity changed before open")
        resolved = Path(path).resolve(strict=True)
        resolved.relative_to(project_root)
        digest = hashlib.sha256()
        sample = b""
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            if len(sample) < 1024:
                sample += chunk[:1024 - len(sample)]
            digest.update(chunk)
        after = os.fstat(fd)
        final_path = os.lstat(path)
        stable_identity = (opened.st_dev, opened.st_ino) == (after.st_dev, after.st_ino) == (final_path.st_dev, final_path.st_ino)
        stable_content = (opened.st_size, opened.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        if not stable_identity or not stable_content or stat_module.S_ISLNK(final_path.st_mode):
            raise OSError("file changed during read")
        binary = Path(path).suffix.lower() in BINARY_EXTENSIONS or b"\x00" in sample
        return after, binary, digest.hexdigest()
    finally:
        os.close(fd)

def _matches_snapshot(path, root, previous):
    # Only for a single in-process refresh. Verification independently rehashes every file.
    current = os.lstat(path)
    return (stat_module.S_ISREG(current.st_mode) and current.st_nlink == 1
            and os.path.samestat(previous, current)
            and previous.st_mtime_ns == current.st_mtime_ns
            and previous.st_ctime_ns == current.st_ctime_ns
            and previous.st_size == current.st_size
            and Path(path).resolve(strict=True).is_relative_to(root))


class Scanner:
    """Walks a project directory and collects file metadata."""

    def __init__(self, config: Config):
        self.config = config
        self.project_root = config.project_root
        self.ignore_rules = IgnoreRules(
            self.project_root,
            extra_excludes=config.get("excludeDirs", []),
        )
        self._max_size = config.get("maxFileSizeKb", 512) * 1024
        self._include_exts = set(
            e.lower() for e in config.get("includeExtensions", [])
        )

    def scan(self, hash_files: bool = True, *, snapshot=None) -> ScanResult:
        """Perform a full project scan."""
        self.shared_hashes = 0
        result = ScanResult(
            project_root=str(self.project_root),
            scan_time=time.time(),
        )

        root = Path(self.project_root).resolve()
        for dirpath, dirnames, filenames in os.walk(
            self.project_root, onerror=lambda exc: result.errors.append(str(exc))
        ):
            # Filter directories
            rel_dir = os.path.relpath(dirpath, self.project_root)
            if rel_dir == ".":
                rel_dir = ""

            # Remove skipped directories from dirnames (in-place to prevent walking into them)
            kept_dirnames = []
            for d in dirnames:
                dir_rel = os.path.join(rel_dir, d) if rel_dir else d
                dir_rel = dir_rel.replace("\\", "/")
                child = Path(dirpath) / d
                if child.is_symlink() or _is_junction(child):
                    result.skipped_dirs.append(dir_rel)
                elif self.ignore_rules.should_skip_dirname(d):
                    result.skipped_dirs.append(dir_rel)
                elif self.ignore_rules.should_skip(dir_rel, is_dir=True):
                    result.skipped_dirs.append(dir_rel)
                else:
                    kept_dirnames.append(d)
            dirnames[:] = kept_dirnames

            # Process files
            for filename in filenames:
                abs_path = os.path.join(dirpath, filename)
                rel_path = os.path.join(rel_dir, filename) if rel_dir else filename
                rel_path = rel_path.replace("\\", "/")

                if self.ignore_rules.should_skip(rel_path, is_dir=False):
                    result.skipped_files += 1
                    continue

                try:
                    # _read_stable_file checks lstat before opening and after reading.
                    shared = snapshot.get(rel_path) if snapshot else None
                    if shared and _matches_snapshot(abs_path, root, shared[0]):
                        stat, sample_binary, digest = shared
                        binary = sample_binary or Path(filename).suffix.lower() in BINARY_EXTENSIONS
                        self.shared_hashes += 1
                    else:
                        stat, binary, digest = _read_stable_file(abs_path, root)
                except (OSError, RuntimeError, ValueError) as exc:
                    result.errors.append(f"Rejected unstable path {rel_path}: {exc}")
                    result.skipped_files += 1
                    continue

                ext = Path(filename).suffix.lower()
                size = stat.st_size

                # Extension filter (if includeExtensions is configured)
                if self._include_exts and ext not in self._include_exts:
                    result.skipped_files += 1
                    continue

                # Size filter
                if size > self._max_size:
                    result.skipped_files += 1
                    continue

                if binary and ext not in self._include_exts:
                    result.skipped_files += 1
                    continue

                entry = FileEntry(
                    rel_path=rel_path,
                    abs_path=abs_path,
                    extension=ext,
                    size_bytes=size,
                    modified_ts=stat.st_mtime,
                    language=get_language(abs_path),
                    category=get_file_category(abs_path),
                    is_binary=binary,
                )

                if hash_files and not binary:
                    entry.sha256 = digest

                result.files.append(entry)
                result.total_files += 1

        return result

def _is_junction(path: Path) -> bool:
    """Also skip directory reparse points on Windows before Python 3.12."""
    if os.name != "nt":
        return False
    import stat
    try:
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True
