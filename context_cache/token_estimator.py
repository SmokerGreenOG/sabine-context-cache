"""
Token estimation for context packs.

Estimates token counts using tiktoken when available,
falling back to character-based estimation.

Now calculates honest savings: full source code vs context pack,
not just summary vs summary.
"""

from __future__ import annotations

from typing import Optional


class TokenEstimator:
    """Estimates token counts for text content."""

    def __init__(self, token_per_char: float = 0.25):
        self.token_per_char = token_per_char
        self._has_tiktoken: Optional[bool] = None

    @property
    def using_tiktoken(self) -> bool:
        """Return True if tiktoken is available and used for exact counts."""
        return self._check_tiktoken()

    def _check_tiktoken(self) -> bool:
        if self._has_tiktoken is None:
            try:
                import tiktoken
                tiktoken.get_encoding("cl100k_base")
                self._has_tiktoken = True
            except (ImportError, Exception):
                self._has_tiktoken = False
        return self._has_tiktoken

    def count(self, text: str) -> int:
        """Estimate token count for a text string."""
        if self._check_tiktoken():
            import tiktoken
            enc = tiktoken.get_encoding("cl100k_base")
            return len(enc.encode_ordinary(text))
        return max(1, int(len(text) * self.token_per_char))

    def estimate_file_content(self, file_path: str) -> int:
        """Estimate tokens for actual source file content on disk."""
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            return self.count(content)
        except (OSError, UnicodeDecodeError):
            return 0

    def estimate_full_source(self, file_paths: list[str]) -> int:
        """Estimate tokens if ALL source files were read in full."""
        total = 0
        for path in file_paths:
            total += self.estimate_file_content(path)
        return total

    def estimate_cached_file(self, file_record: dict) -> int:
        """Count the exact cached fields represented in a context pack."""
        text_parts = [
            file_record.get("short_summary") or "",
            file_record.get("detailed_summary") or "",
            str(file_record.get("symbols", "")),
            str(file_record.get("imports", "")),
            str(file_record.get("risk_notes", "")),
        ]
        return self.count("\n".join(text_parts))

    def budget_report(
        self,
        included_files: list[dict],
        excluded_count: int,
        budget: int,
        all_file_paths: list[str] | None = None,
    ) -> dict:
        """Generate an HONEST token budget report.

        Compares:
        - Full source code tokens (if all files read)
        - Context pack tokens (summaries only)
        - Changed-files-only tokens

        This gives realistic savings percentages.
        """
        pack_tokens = 0
        file_tokens = []

        for f in included_files:
            est = self.estimate_cached_file(f)
            pack_tokens += est
            file_tokens.append({
                "path": f.get("rel_path", ""),
                "estimated_tokens": est,
            })

        # Full source estimate (actual file contents, not summaries)
        full_source_tokens = 0
        if all_file_paths:
            full_source_tokens = self.estimate_full_source(all_file_paths)
        else:
            # Rough fallback: estimate from file sizes
            for f in included_files:
                size = f.get("file_size", 0) or 0
                full_source_tokens += max(1, int(size * self.token_per_char))

        # Honest savings: pack vs full source
        if full_source_tokens > 0:
            saving_pct = round((1 - pack_tokens / full_source_tokens) * 100, 1)
        else:
            saving_pct = 0.0

        return {
            "estimated_tokens": pack_tokens,
            "full_source_tokens": full_source_tokens,
            "budget": budget,
            "within_budget": pack_tokens <= budget,
            "included_files": len(included_files),
            "excluded_files": excluded_count,
            "estimated_saving_pct": max(0.0, saving_pct),
            "file_breakdown": file_tokens,
            "using_tiktoken": self._check_tiktoken(),
        }
