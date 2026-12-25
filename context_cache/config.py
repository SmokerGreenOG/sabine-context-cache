"""Configuration management for Context Cache Manager."""

from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath
from typing import Any

from .security import SecurityError, ensure_inside_root

DEFAULT_CONFIG: dict[str, Any] = {
    "projectName": "Unnamed Project", "cacheDir": ".context-cache",
    "maxFileSizeKb": 512, "defaultTokenBudget": 12000,
    "includeExtensions": [".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".md", ".yml", ".yaml", ".toml", ".rs", ".go", ".php", ".html", ".css", ".scss", ".sql", ".sh", ".bash", ".cfg", ".ini", ".env.example", ".gitignore"],
    "excludeDirs": ["node_modules", ".git", "dist", "build", ".sabine-build", ".venv", "vendor", ".next", ".nuxt", "__pycache__", ".pytest_cache", ".mypy_cache", ".idea"],
    "summaryMode": "local", "llmProvider": None, "riskScan": True,
    "detectSecrets": True, "detectRoutes": True, "detectTests": True,
    "maxSummaryLines": 5, "tokenPerChar": 0.25, "autoCleanDays": 30,
    "symlinkPolicy": "ignore",
}
CONFIG_FILENAME = "context-cache.config.json"


class Config:
    """Holds validated defaults and project-local configuration."""

    def __init__(self, project_root: str | Path, data: dict[str, Any] | None = None):
        self.project_root = Path(project_root).resolve()
        self._data = dict(DEFAULT_CONFIG)
        if data is not None:
            if not isinstance(data, dict):
                raise ValueError("context-cache configuration must be an object")
            self._data.update(data)
        self._validated_cache_root()

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        if key == "cacheDir":
            previous = self._data.get(key)
            self._data[key] = value
            try:
                self._validated_cache_root()
            except Exception:
                self._data[key] = previous
                raise
            return
        self._data[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def _validated_cache_root(self) -> Path:
        managed = _core_managed_cache_root()
        if managed is not None:
            return managed
        raw = self._data.get("cacheDir", DEFAULT_CONFIG["cacheDir"])
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("cacheDir must be a non-empty relative path")
        relative = Path(raw)
        windows = PureWindowsPath(raw)
        if relative.is_absolute() or windows.is_absolute() or windows.drive or ".." in relative.parts or ".." in windows.parts:
            raise SecurityError("cacheDir must stay below the project root")
        current = self.project_root
        for part in relative.parts:
            current = current / part
            if current.exists() and current.is_symlink():
                raise SecurityError("cacheDir may not traverse a symlink")
        return ensure_inside_root(self.project_root / relative, self.project_root, "cacheDir")

    @property
    def cache_root(self) -> Path:
        return self._validated_cache_root()

    @property
    def db_path(self) -> Path: return self.cache_root / "cache.db"
    @property
    def summaries_dir(self) -> Path: return self.cache_root / "summaries"
    @property
    def packs_dir(self) -> Path: return self.cache_root / "context-packs"
    @property
    def reports_dir(self) -> Path: return self.cache_root / "reports"
    @property
    def logs_dir(self) -> Path: return self.cache_root / "logs"
    def to_dict(self) -> dict[str, Any]: return dict(self._data)


def _core_managed_cache_root() -> Path | None:
    """Resolve a Core-owned cache root only when both trusted bounds are set."""
    raw_cache = os.environ.get("SABINE_CONTEXT_CACHE_ROOT", "").strip()
    raw_data = os.environ.get("SABINE_CORE_DATA_ROOT", "").strip()
    if not raw_cache and not raw_data:
        return None
    if not raw_cache or not raw_data:
        raise SecurityError(
            "Core-managed cache requires both SABINE_CONTEXT_CACHE_ROOT "
            "and SABINE_CORE_DATA_ROOT"
        )
    cache_root = Path(raw_cache).expanduser().resolve()
    data_root = Path(raw_data).expanduser().resolve()
    if cache_root == data_root:
        raise SecurityError("Core-managed cache may not equal the Core data root")
    try:
        relative = cache_root.relative_to(data_root)
    except ValueError as exc:
        raise SecurityError("Core-managed cache must stay below Core data") from exc
    current = data_root
    for part in relative.parts:
        current = current / part
        if current.exists() and current.is_symlink():
            raise SecurityError("Core-managed cache may not traverse a symlink")
    return cache_root


def load_config(project_root: str | Path) -> Config:
    root = Path(project_root).resolve()
    config_path = root / CONFIG_FILENAME
    if not config_path.is_file():
        return Config(root)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            return Config(root, json.load(handle))
    except (json.JSONDecodeError, OSError, ValueError, SecurityError) as exc:
        raise ValueError(f"Invalid {CONFIG_FILENAME}: {exc}") from exc


def save_config(config: Config) -> None:
    config_path = config.project_root / CONFIG_FILENAME
    temp_path = config_path.with_suffix(config_path.suffix + ".tmp")
    payload = json.dumps(config.to_dict(), indent=2, ensure_ascii=False) + "\n"
    try:
        temp_path.write_text(payload, encoding="utf-8")
        os.replace(temp_path, config_path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
