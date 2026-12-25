"""
Report generation for Context Cache Manager.

Generates cache reports, token savings reports, and security notes reports.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .cache_db import CacheDB
from .config import Config
from .token_estimator import TokenEstimator
from .utils import format_size, format_timestamp


class ReportBuilder:
    """Generates professional reports from cache data."""

    def __init__(self, config: Config, db: CacheDB):
        self.config = config
        self.db = db
        self.estimator = TokenEstimator(config.get("tokenPerChar", 0.25))

    def build_cache_report(self) -> str:
        """Generate a full cache report in Markdown."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        project_name = self.config.get("projectName", "Unnamed Project")
        total = self.db.count_files()
        by_category = self.db.count_by_category()
        by_lang = self._count_by_language()
        large_files = self.db.get_large_files(10)
        recent = self.db.get_recently_changed(10)
        scan_history = self.db.get_scan_history(3)

        lines = [
            f"# Cache Report — {project_name}",
            f"**Generated:** {now}",
            "",
            "## Overview",
            "",
            "| Metric | Value |",
            "|--------|-------|",
            f"| Total files cached | {total} |",
            f"| Cache location | `{self.config.cache_root}` |",
            "",
        ]

        # Category breakdown
        if by_category:
            lines.append("## Files by Category")
            lines.append("")
            lines.append("| Category | Count |")
            lines.append("|----------|-------|")
            for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
                lines.append(f"| {cat} | {count} |")
            lines.append("")

        # Language breakdown
        if by_lang:
            lines.append("## Files by Language")
            lines.append("")
            lines.append("| Language | Count |")
            lines.append("|----------|-------|")
            for lang, count in sorted(by_lang.items(), key=lambda x: -x[1])[:15]:
                lines.append(f"| {lang} | {count} |")
            lines.append("")

        # Largest files
        if large_files:
            lines.append("## Largest Files")
            lines.append("")
            lines.append("| File | Size | Language |")
            lines.append("|------|------|----------|")
            for f in large_files:
                lines.append(
                    f"| `{f.get('rel_path', '')}` | {format_size(f.get('file_size', 0))} | {f.get('language', '')} |"
                )
            lines.append("")

        # Most connected files (by import count)
        connected = self._most_connected(10)
        if connected:
            lines.append("## Most Connected Files")
            lines.append("")
            lines.append("| File | Dependencies |")
            lines.append("|------|--------------|")
            for f in connected:
                imports_str = f.get("imports", "[]")
                try:
                    imports = json.loads(imports_str)
                    count = len(imports) if isinstance(imports, list) else 0
                except (json.JSONDecodeError, TypeError):
                    count = 0
                f_path = f.get("rel_path", "")
                lines.append(f"| `{f_path}` | {count} |")
            lines.append("")

        # Recently changed
        if recent:
            lines.append("## Recently Changed")
            lines.append("")
            for f in recent[:5]:
                mod = f.get("last_modified")
                ts = format_timestamp(mod) if mod else "unknown"
                lines.append(f"- `{f.get('rel_path', '')}` — {ts}")
            lines.append("")

        # Scan history
        if scan_history:
            lines.append("## Scan History")
            lines.append("")
            lines.append("| Date | Files | Changed | New | Deleted | Reuse % |")
            lines.append("|------|-------|---------|-----|---------|---------|")
            for s in scan_history[:5]:
                st = s.get("scan_time")
                ts = format_timestamp(st) if st else "unknown"
                lines.append(
                    f"| {ts} | {s.get('total_files', 0)} | {s.get('changed', 0)} | "
                    f"{s.get('new_files', 0)} | {s.get('deleted_files', 0)} | "
                    f"{(s.get('cache_reuse_pct') or 0):.1f}% |"
                )
            lines.append("")

        # Risk summary
        risk_count = self._count_risky_files()
        if risk_count:
            lines.append(f"## Files with Potential Issues: {risk_count}")
            lines.append("")
            lines.append("Run `context-cache report --type security` for details.")
            lines.append("")
        else:
            lines.append("## Security: No potential issues detected in cache")
            lines.append("")

        # Recommendations
        lines.append("## Recommended Manual Review")
        lines.append("")
        risky_files = self._get_risky_files(5)
        if risky_files:
            for f in risky_files:
                lines.append(f"- `{f.get('rel_path', '')}` — potential security flags")
        if not risky_files:
            lines.append("- No specific files flagged for review.")

        return "\n".join(lines)

    def build_token_report(self) -> str:
        """Generate an HONEST token savings report.

        Compares actual full source code tokens vs context pack summaries.
        """
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        project_name = self.config.get("projectName", "Unnamed Project")
        total_files = self.db.count_files()

        # HONEST: estimate actual source file sizes from disk
        all_files = self._get_all_active()
        full_source_tokens = 0
        cached_pack_tokens = 0
        files_checked = 0

        for f in all_files:
            candidate = (self.config.project_root / str(f.get("rel_path", ""))).resolve()
            try:
                candidate.relative_to(self.config.project_root)
            except ValueError:
                candidate = Path()
            if candidate.is_file():
                full_source_tokens += self.estimator.estimate_file_content(str(candidate))
                files_checked += 1

            # Context pack estimate (what the pack builder would produce)
            text_parts = [
                f.get("short_summary") or "",
                f.get("detailed_summary") or "",
                str(f.get("symbols", "")),
                str(f.get("imports", "")),
            ]
            combined = "\n".join(text_parts)
            cached_pack_tokens += self.estimator.count(combined)

        missing_sources = total_files - files_checked

        # Cache hit rate: percentage of files with summaries (reused)
        cache_hit_pct = self._calc_cache_hit_pct()
        using_tiktoken = self.estimator.using_tiktoken

        # Get pack savings
        packs = self.db.get_packs(10)

        lines = [
            f"# Token Savings Report — {project_name}",
            f"**Generated:** {now}",
            "",
            "## Honest Project Estimates",
            "",
            "| Metric | Value |",
            "|--------|-------|",
            f"| Total files | {total_files} |",
            f"| Files measured from disk | {files_checked} |",
            f"| Files unavailable or excluded from measurement | {missing_sources} |",
            f"| Full source code (measured files only) | {full_source_tokens:,} tokens |",
            f"| Cached summaries (all summarized files) | {cached_pack_tokens:,} tokens |",
        ]

        if full_source_tokens > 0:
            saving_pct = round((1 - cached_pack_tokens / full_source_tokens) * 100, 1)
            saved = full_source_tokens - cached_pack_tokens
            lines.append(f"| Estimated saving (cached summaries vs full source) | {max(0.0, saving_pct)}% |")
            lines.append(f"| Estimated tokens saved | {max(0, saved):,} tokens |")

        lines.append(f"| Cache hit rate | {cache_hit_pct:.1f}% |")
        if using_tiktoken:
            lines.append("| Token counting | exact (tiktoken cl100k_base) |")
        else:
            lines.append(f"| Token counting | estimated (char-based, {self.estimator.token_per_char} tok/char) |")
        lines.append("")

        lines.append("*Full-source counts are measured only for files currently readable under the project root. Missing files are disclosed above; no size-based values are presented as measured source.*")
        lines.append("")

        # Savings by mode
        if packs:
            lines.append("## Savings by Context Pack")
            lines.append("")
            lines.append("| Mode | Files | Tokens | Budget |")
            lines.append("|------|-------|--------|--------|")
            for p in packs[:5]:
                lines.append(
                    f"| {p.get('mode', '')} | {p.get('file_count', 0)} | "
                    f"{p.get('token_estimate', 0):,} | {p.get('token_budget', 0):,} |"
                )
            lines.append("")

        # Caveats
        lines.append("## Caveats")
        lines.append("")
        lines.append("- Source totals are measured from readable project files; unavailable files are excluded and counted explicitly.")
        lines.append("- Savings are task-dependent; focused queries save more tokens.")
        lines.append("- Real savings compound with repeated use as cache reuse increases.")
        lines.append("- Summary-only packs are much smaller than full source; use for orientation, not deep analysis.")
        lines.append("- Not a replacement for reading actual source files for critical work.")

        return "\n".join(lines)

    def build_security_report(self) -> str:
        """Generate a security notes report."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        project_name = self.config.get("projectName", "Unnamed Project")

        risky_files = self._get_risky_files(50)

        lines = [
            f"# Static Risk Scanner Notes — {project_name}",
            f"**Generated:** {now}",
            "",
            "> ⚠️ **Disclaimer:** This is an automated **static risk scanner**, NOT a security audit.",
            "> It uses pattern matching to flag *potential* issues only.",
            "> **False positives AND false negatives are both possible.**",
            "> It cannot detect: authorization logic flaws, business logic bugs,",
            "> race conditions, SSRF, subtle injection vectors, or auth bypass.",
            "> **All findings require manual review by a human.**",
            "",
        ]

        if not risky_files:
            lines.append("## No potential issues detected")
            lines.append("")
            lines.append("No files in the cache have flagged risk notes.")
            lines.append("This does NOT guarantee the project is secure — only that automated patterns found no matches.")
            return "\n".join(lines)

        lines.append(f"## Files with Potential Issues: {len(risky_files)}")
        lines.append("")

        # Summarize by severity
        sev_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        all_findings = []

        for f in risky_files:
            risk_str = f.get("risk_notes", "[]")
            try:
                findings = json.loads(risk_str)
            except (json.JSONDecodeError, TypeError):
                findings = []
            for finding in findings:
                sev = finding.get("severity", "low")
                sev_counts[sev] = sev_counts.get(sev, 0) + 1
                all_findings.append({
                    "file": f.get("rel_path", ""),
                    **finding,
                })

        lines.append("| Severity | Count |")
        lines.append("|----------|-------|")
        for sev in ("critical", "high", "medium", "low"):
            count = sev_counts.get(sev, 0)
            if count:
                lines.append(f"| {sev.upper()} | {count} |")
        lines.append("")

        # Detailed findings
        lines.append("## Detailed Findings")
        lines.append("")

        for item in all_findings[:30]:
            fpath = item.get("file", "")
            sev = item.get("severity", "low").upper()
            name = item.get("name", "")
            detail = item.get("detail", "")
            rec = item.get("recommendation", "")
            line_no = item.get("line", "")

            lines.append(f"### `{fpath}`" + (f" (line {line_no})" if line_no else ""))
            lines.append(f"**Severity:** {sev}")
            lines.append(f"**Issue:** {name}")
            if detail:
                lines.append(f"**Detail:** {detail}")
            if rec:
                lines.append(f"**Recommendation:** {rec}")
            lines.append("")

        if len(all_findings) > 30:
            lines.append(f"*... and {len(all_findings) - 30} more findings.*")
            lines.append("")

        # Files not scanned
        lines.append("## Files Not Scanned")
        lines.append("")
        lines.append("Binary files, build artifacts, vendor code, and files in excluded directories")
        lines.append("are NOT scanned. Review these manually if they contain sensitive configuration.")
        lines.append("")

        lines.append("## Manual Review Recommendations")
        lines.append("")
        lines.append("1. Verify all flagged secrets — they may be test credentials or false positives.")
        lines.append("2. Review any use of `eval()` or `exec()` with dynamic input.")
        lines.append("3. Check that debug mode is not enabled in production configs.")
        lines.append("4. Audit file upload handlers for path traversal risks.")
        lines.append("5. Verify CORS settings are appropriately restrictive.")

        return "\n".join(lines)

    def save_report(self, name: str, content: str) -> Path:
        """Save a report to the reports directory."""
        reports_dir = self.config.reports_dir
        reports_dir.mkdir(parents=True, exist_ok=True)

        path = reports_dir / f"{name}.md"
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

        return path

    # --- Helpers ---

    def _count_by_language(self) -> dict[str, int]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT language, COUNT(*) as cnt FROM files WHERE is_deleted = 0 GROUP BY language ORDER BY cnt DESC"
        ).fetchall()
        return {r["language"]: r["cnt"] for r in rows}

    def _most_connected(self, limit: int) -> list[dict]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE is_deleted = 0 AND imports IS NOT NULL AND imports != '[]'"
        ).fetchall()
        files = [dict(r) for r in rows]

        def import_count(f):
            try:
                imports = json.loads(f.get("imports", "[]"))
                return len(imports) if isinstance(imports, list) else 0
            except (json.JSONDecodeError, TypeError):
                return 0

        files.sort(key=import_count, reverse=True)
        return files[:limit]

    def _count_risky_files(self) -> int:
        conn = self.db.connect()
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM files WHERE is_deleted = 0 AND risk_notes IS NOT NULL AND risk_notes != '[]'"
        ).fetchone()
        return row["cnt"] if row else 0

    def _get_risky_files(self, limit: int) -> list[dict]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE is_deleted = 0 AND risk_notes IS NOT NULL AND risk_notes != '[]' LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def _get_all_active(self) -> list[dict]:
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE is_deleted = 0"
        ).fetchall()
        return [dict(r) for r in rows]

    def _calc_cache_hit_pct(self) -> float:
        """Calculate cache hit rate: percentage of cached files with summaries."""
        total = self.db.count_files()
        if total == 0:
            return 0.0
        conn = self.db.connect()
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM files WHERE is_deleted = 0 AND short_summary IS NOT NULL AND short_summary != ''"
        ).fetchone()
        summarized = row["cnt"] if row else 0
        return (summarized / total * 100)
