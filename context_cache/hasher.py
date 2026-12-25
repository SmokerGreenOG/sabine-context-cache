"""
Hash-based change detection for project files.

Uses SHA-256 to detect changes, renames, additions, and deletions.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional


def hash_file(file_path: str | Path, chunk_size: int = 65536) -> Optional[str]:
    """Compute SHA-256 hash of a file. Returns None for unreadable files."""
    try:
        sha256 = hashlib.sha256()
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                sha256.update(chunk)
        return sha256.hexdigest()
    except (OSError, PermissionError):
        return None


def hash_text(text: str) -> str:
    """Compute SHA-256 hash of a text string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compare_hashes(old_hash: Optional[str], new_hash: Optional[str]) -> str:
    """Compare two hashes and return status: 'unchanged', 'changed', 'new', 'deleted', 'error'."""
    if old_hash is None and new_hash is None:
        return "error"
    if old_hash is None and new_hash is not None:
        return "new"
    if old_hash is not None and new_hash is None:
        return "deleted"
    if old_hash == new_hash:
        return "unchanged"
    return "changed"


class FileHasher:
    """Manages file hashing and change detection across a project."""

    def __init__(self):
        self._hashes: dict[str, str] = {}  # rel_path -> sha256

    def hash_project_file(self, abs_path: str | Path, rel_path: str) -> Optional[str]:
        """Hash a single project file and store the result."""
        file_hash = hash_file(abs_path)
        if file_hash:
            self._hashes[rel_path] = file_hash
        return file_hash

    def get_hash(self, rel_path: str) -> Optional[str]:
        """Get stored hash for a file."""
        return self._hashes.get(rel_path)

    def find_duplicates(self) -> dict[str, list[str]]:
        """Find files with identical hashes (potential duplicates/renames)."""
        hash_to_files: dict[str, list[str]] = {}
        for path, h in self._hashes.items():
            hash_to_files.setdefault(h, []).append(path)
        return {h: files for h, files in hash_to_files.items() if len(files) > 1}

    def compare_snapshots(
        self,
        old_hashes: dict[str, Optional[str]],
        new_hashes: dict[str, Optional[str]],
    ) -> dict:
        """Compare two hash snapshots and return a change summary."""
        old_keys = set(old_hashes.keys())
        new_keys = set(new_hashes.keys())

        unchanged = []
        changed = []
        added = []
        deleted = []
        possible_renames = []

        # Check for unchanged + changed
        for key in old_keys & new_keys:
            if old_hashes[key] and old_hashes[key] == new_hashes[key]:
                unchanged.append(key)
            else:
                changed.append(key)

        # Added files
        for key in new_keys - old_keys:
            added.append(key)

        # Deleted files
        for key in old_keys - new_keys:
            deleted.append(key)

        # Report only unambiguous moves between removed and added paths.
        def unique_paths(paths, hashes):
            by_hash = {}
            for path in paths:
                digest = hashes[path]
                if digest:
                    by_hash[digest] = path if digest not in by_hash else None
            return by_hash

        removed = unique_paths(deleted, old_hashes)
        for digest, path in unique_paths(added, new_hashes).items():
            if path and removed.get(digest):
                possible_renames.append((removed[digest], path))
        for paths in (changed, unchanged, added, deleted, possible_renames):
            paths.sort()

        total = len(new_hashes)
        reused = len(unchanged)
        reuse_pct = (reused / total * 100) if total > 0 else 0

        return {
            "total": total,
            "unchanged": len(unchanged),
            "changed": len(changed),
            "new": len(added),
            "deleted": len(deleted),
            "possible_renames": len(possible_renames),
            "cache_reuse_pct": round(reuse_pct, 1),
            "unchanged_files": unchanged,
            "changed_files": changed,
            "new_files": added,
            "deleted_files": deleted,
            "rename_candidates": possible_renames,
        }
