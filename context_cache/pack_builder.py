"""
Context pack builder.

Builds task-specific context packs for LLMs with token budget awareness.
Supports debug, security, refactor, docs, tests, and query modes.
"""

from __future__ import annotations

import hashlib
import re
import json
import os
from itertools import groupby
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .cache_db import CacheDB
from .config import Config
from .token_estimator import TokenEstimator


class PackBuilder:
    """Builds context packs for LLM consumption."""

    def __init__(self, config: Config, db: CacheDB):
        self.compact = self.body_reused = self.stable_selection = False
        self.auto_select = False
        self.auto_targets = set()
        self.focus = ""
        self.focus_lines = {}
        self.focus_paths = set()
        self.config = config
        self.db = db
        self.estimator = TokenEstimator(config.get("tokenPerChar", 0.25))

    def _source_path(self, file_row: dict[str, Any]) -> str:
        candidate = (
            self.config.project_root / str(file_row.get("rel_path", ""))
        ).resolve()
        try:
            candidate.relative_to(self.config.project_root)
        except ValueError:
            return ""
        return str(candidate) if candidate.is_file() else ""

    def build(
        self,
        mode: str = "general",
        query: str = "",
        max_tokens: int = 0,
        output_format: str = "markdown",
        include_snippets: bool = False,
        *,
        compact=False,
        stable_selection=False,
        focus="",
        graph_ready=False,
        auto_select=False,
    ) -> dict[str, Any]:
        """Build a context pack.

        Args:
            mode: One of 'debug', 'security', 'refactor', 'docs', 'tests', 'general'.
            query: Optional search query.
            max_tokens: Token budget (0 = use config default).
            output_format: 'markdown', 'json', or 'text'.
            include_snippets: If True, include small code excerpts for risk/query files.

        Returns:
            Dict with pack content, metadata, and file path.
        """
        t_start = time.monotonic()
        budget = max_tokens or self.config.get("defaultTokenBudget", 12000)
        if budget < 1:
            raise ValueError("Token budget must be positive")
        pack_name = f"{mode}-{query}" if query else mode
        pack_name = re.sub(r'[\\/:*?"<>|\x00-\x20]', "-", pack_name)
        if len(pack_name) > 120:
            pack_name = pack_name[:96] + "-" + hashlib.sha256(pack_name.encode()).hexdigest()[:16]

        # Auto-import graph data to ensure relationships are current
        from .graph_importer import GraphImporter

        self.compact, self.stable_selection, self.focus = compact, stable_selection, focus
        self.auto_targets = set()
        self.auto_select = (auto_select and output_format == "markdown" and not stable_selection
                            and mode in ("general", "debug") and not focus)
        self.body_reused = False
        self.focus_lines, self.focus_paths = {}, set()
        if focus and stable_selection:
            raise ValueError("Choose either --focus or --stable-selection")
        if not graph_ready:
            GraphImporter(self.config, self.db).try_import()

        # Select files based on mode
        selected_files = self._select_files(mode, query, budget)

        # A pack without summaries is not usable context and must never claim savings.
        missing_summaries = [
            item.get("rel_path") or "unknown"
            for item in selected_files
            if not (item.get("short_summary") or item.get("detailed_summary"))
        ]
        if missing_summaries:
            preview = ", ".join(missing_summaries[:5])
            raise ValueError(
                "Context pack is incomplete: summaries are required before packing. "
                "Run context-cache summarize and retry. Missing: " + preview
            )

        # Selection estimates include internal fields. Measure only the rendered output.
        total = self.db.count_files()
        reuse = self._calc_reuse_pct()
        # Tighten once after measuring complete Markdown, never above the configured ceiling.
        size_automatically = bool(self.auto_targets and not max_tokens)
        while True:
            excluded = total - len(selected_files)
            paths = [path for item in selected_files if (path := self._source_path(item))]
            budget_report = self.estimator.budget_report(selected_files, excluded, budget, paths)
            budget_report["cache_reuse_pct"] = reuse
            content = self._build_content(
                selected_files, mode, query, budget, output_format,
                include_snippets, budget_report, excluded,
            )
            if output_format == "markdown" and not self.focus and self.estimator.count(content) > budget:
                # Small budgets may fit the file summaries without the navigation sections.
                content = self._compact_markdown(selected_files, mode, include_snippets, content)
            content = self._measure_output(content, budget_report, output_format)
            if budget_report["within_budget"]:
                if size_automatically:
                    size_automatically = False
                    needed = ((budget_report["estimated_tokens"] + 32 + 127) // 128) * 128
                    if needed < budget:
                        budget = needed
                        continue
                break
            if not selected_files:
                raise ValueError("Token budget too small for the output format")
            keep = int(len(selected_files) * budget / budget_report["estimated_tokens"])
            selected_files = selected_files[:max(0, min(len(selected_files) - 1, keep))]

        if self.auto_targets and not self.auto_targets.issubset(f["rel_path"] for f in selected_files):
            raise ValueError("Budget too small for all direct matches. Refine the query or raise the limit.")
        if focus and not any(f["rel_path"] in self.focus_paths for f in selected_files):
            raise ValueError("Budget too small for the requested focus")
        # Save to file
        output_path = self._save_pack(pack_name, content, output_format)

        # Generate skill output
        skill_outputs = self.generate_skill_output(
            {
                "content": content,
                "query": query,
                "budget_report": budget_report,
            }
        )

        # Record in DB
        self.db.save_pack(
            {
                "name": pack_name,
                "mode": mode,
                "query": query,
                "token_estimate": budget_report["estimated_tokens"],
                "token_budget": budget,
                "file_count": len(selected_files),
                "output_path": str(output_path),
            }
        )

        elapsed = round(time.monotonic() - t_start, 2)

        return {
            "name": pack_name,
            "mode": mode,
            "query": query,
            "content": content,
            "output_path": str(output_path),
            "skill_outputs": {k: str(v) for k, v in skill_outputs.items()},
            "file_count": len(selected_files),
            "budget_report": budget_report,
            "elapsed_sec": elapsed,
        }

    def _measure_output(self, content: str, report: dict, fmt: str) -> str:
        """Account for JSON's embedded metrics as well as the rendered summaries."""
        payload = json.loads(content) if fmt == "json" else None
        for _ in range(8):
            size = self.estimator.count(content)
            source = report["full_source_tokens"]
            report["estimated_tokens"] = size
            report["within_budget"] = size <= report["budget"]
            report["estimated_saving_pct"] = max(0, round(100 * (1 - size / source), 1)) if source else 0
            if payload is None or payload["budget"] == report:
                return content
            payload["budget"] = report.copy()
            content = json.dumps(payload, indent=2)
        raise ValueError("Could not stabilize embedded token metrics")

    @staticmethod
    def _compact_markdown(files, mode, snippets, content):
        if not files:
            return "# Context Pack\nNo file summary fits this budget."
        if snippets or mode == "security":
            return content
        lines = [f"# Context Pack: {mode}", "Compact summaries. Check the source and risk report."]
        for file in files:
            lines.append(f"### `{file['rel_path']}`")
            lines.append(file.get("short_summary") or file["detailed_summary"])
            if file.get("risk_notes") not in (None, "", "[]"):
                lines.append("Risk flags present. Review before use.")
        return "\n".join(lines)

    def _select_files(self, mode: str, query: str, budget: int) -> list[dict[str, Any]]:
        """Select files relevant to the given mode and query.

        Now uses database relationships to include related files
        (dependencies, tests, reverse dependencies) intelligently.
        """
        all_files = self._get_all_cached_files()

        if not all_files:
            return []

        # Filter out meta-files that should not be in packs
        # (graph.json, config files are metadata, not project content)
        if mode not in ("docs", "general"):
            all_files = self._filter_meta_files(all_files)

        if self.stable_selection:
            for item in all_files:
                rels = json.loads(item.get("relationships") or "[]")
                item["relationships"] = json.dumps([r for r in rels if r.get("origin") != "pit"])

        # Build path index for fast lookup
        path_index = {f["rel_path"]: f for f in all_files}

        # If query provided, search first
        if query:
            query_matches = self.db.search_files(query, limit=100)
            query_paths = {f["rel_path"] for f in query_matches}
            # Prioritize query matches
            prioritized = [f for f in all_files if f["rel_path"] in query_paths]
            remaining = [f for f in all_files if f["rel_path"] not in query_paths]
            all_files = prioritized + remaining

        # Mode-specific filtering and sorting
        if mode == "debug":
            all_files = self._prioritize_debug(all_files)
            if query:
                all_files = self._prioritize_tests_for_query(all_files, query)
        elif mode == "security":
            all_files = self._prioritize_security(all_files)
        elif mode == "refactor":
            all_files = self._prioritize_refactor(all_files)
        elif mode == "docs":
            all_files = self._prioritize_docs(all_files)
        elif mode == "tests":
            all_files = self._prioritize_tests(all_files)

        # Apply composite relevance scoring as final sort layer
        all_files = sorted(
            all_files,
            key=lambda f: self._compute_relevance_score(f, query, mode),
            reverse=True,
        )

        if self.focus:
            # Keep exact file/symbol matches and their callers ahead of unrelated high scores.
            seeds = {self.focus} & path_index.keys()
            if not seeds:
                self.focus_lines = self._symbol_locations(self.focus, path_index)
                seeds.update(self.focus_lines)
            if not seeds:
                raise ValueError("No matching indexed path or symbol")
            self.focus_paths = seeds
            neighbors = {r["target"] for p in seeds for r in json.loads(path_index[p]["relationships"] or "[]")}
            all_files.sort(key=lambda f: 0 if f["rel_path"] in seeds else 1 if f["rel_path"] in neighbors else 2)

        if self.auto_select and query.strip():
            candidates = self._query_context(all_files, query)
            if candidates:
                return candidates

        # Apply token budget to get initial selection
        selected = self._apply_budget(all_files, budget)

        # EXPAND: include related files from relationships
        selected = self._expand_with_relationships(
            selected, path_index, all_files, budget
        )

        return selected

    def _symbol_locations(self, label, path_index):
        """Accept only PIT locations backed by the same file hash as the cache."""
        locations = {}
        graph = self.config.project_root / "psi-out" / "graph.json"
        if graph.is_file() and not graph.is_symlink() and graph.resolve().is_relative_to(self.config.project_root):
            nodes = json.loads(graph.read_text("utf8"))["nodes"]
            hashes = {n["source_file"]: n.get("sha256") for n in nodes if n.get("kind") == "file"}
            for node in nodes:
                path = node.get("source_file")
                line = node.get("line")
                if (path in path_index and node.get("label") == label
                        and isinstance(line, int) and 0 < line < 2**31
                        and hashes.get(path) == path_index[path]["file_hash"]):
                    locations.setdefault(path, []).append(line)
        return locations

    def _query_context(self, files, query):
        """Use strong, unambiguous evidence before the generic risk/recency ranking."""
        q = query.strip().replace("\\", "/").casefold()
        terms = set(re.findall(r"[^\W_]+", q))
        if not terms:
            return []
        best, matches = 0, []
        for f in files:
            path = f["rel_path"].casefold()
            name = path.rsplit("/", 1)[-1]
            stem = name.rsplit(".", 1)[0]
            score = 0
            if path == q or path.endswith("/" + q):
                score = 5 if path == q else 4
            elif stem == q:
                score = 3
            elif len(terms) > 1 and terms.intersection(re.findall(r"[^\W_]+", stem)):
                if terms.issubset(re.findall(r"[^\W_]+", path)):
                    score = 2
            if not score and best < 3 and "/" not in q:
                symbols = json.loads(f.get("symbols") or "{}")
                if isinstance(symbols, dict) and any(
                    isinstance(s, str) and s.casefold() == q
                    for key in ("functions", "classes", "methods")
                    for s in (symbols.get(key) or [])
                ):
                    score = 2
            if score > best:
                best, matches = score, []
            if score and score == best:
                matches.append(f)
        # Some language parsers expose qualified symbols only in the PIT graph.
        if not matches and re.fullmatch(r"[\w:.$~]+", query.strip()):
            locations = self._symbol_locations(query.strip(), {f["rel_path"]: f for f in files})
            matches = [f for f in files if f["rel_path"] in locations]
        # A broad term should keep normal project coverage instead of guessing one file.
        if not matches or len(matches) > 8:
            return []
        self.auto_targets = {f["rel_path"] for f in matches}
        neighbors = {r["target"] for f in matches for r in json.loads(f.get("relationships") or "[]")}
        stems = {Path(p).stem.casefold() for p in self.auto_targets}
        tests, related = [], []
        for f in files:
            path = f["rel_path"]
            if path in self.auto_targets:
                continue
            stem = Path(path).stem.casefold()
            test_stem = stem.removeprefix("test_").removesuffix("_test").removesuffix(".test")
            if test_stem != stem and test_stem in stems:
                tests.append(f)
            elif path in neighbors:
                related.append(f)
        # Keep the existing ranking within each tier. Avoid unbounded hub expansion.
        return matches + (tests + related)[:16]

    def _filter_meta_files(self, files: list[dict]) -> list[dict]:
        """Remove meta/config files that shouldn't be in focused packs."""
        meta_patterns = [
            "graph.json",
            "GRAPH_REPORT.md",
            "graph.html",
            ".context-cache/",
            "context-cache.config",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "Cargo.lock",
            "Gemfile.lock",
        ]
        result = []
        for f in files:
            path = f.get("rel_path", "")
            skip = False
            for pat in meta_patterns:
                if pat in path:
                    skip = True
                    break
            if not skip:
                result.append(f)
        return result

    def _expand_with_relationships(
        self,
        selected: list[dict],
        path_index: dict[str, dict],
        all_files: list[dict],
        budget: int,
    ) -> list[dict]:
        """Expand selection with related files from database relationships.

        For each selected file, includes:
        - Direct dependencies (files it imports)
        - Reverse dependencies (files that import it)
        - Related test files (test_*.py / *_test.py patterns)
        - Files with matching relevance tags

        Respects token budget: related files get added until budget is full.
        """
        selected_paths = {f["rel_path"] for f in selected}
        token_count = self._estimate_selected_tokens(selected)
        if token_count >= budget * 0.95:
            return selected
        related_candidates: dict[str, int] = {}  # path -> priority score
        # Decode and classify each candidate once rather than once per selected file.
        stems = {p: Path(p).stem for p in path_index if p not in selected_paths}
        tags = {}
        for p in stems:
            try:
                tags[p] = set(json.loads(path_index[p].get("relevance_tags") or "[]"))
            except (ValueError, TypeError):
                tags[p] = set()

        for f in selected:
            rel_path = f.get("rel_path", "")

            # 1. Parse stored relationships from DB
            rels_str = f.get("relationships", "[]")
            try:
                rels = json.loads(rels_str)
            except (json.JSONDecodeError, TypeError):
                rels = []

            for rel in rels:
                target = rel.get("target", "")
                rel_type = rel.get("type", "related")
                if target and target not in selected_paths and target in path_index:
                    priority = 90  # High priority for explicit relationships
                    if rel_type in ("imports", "depends_on"):
                        priority = 95
                    elif rel_type in ("tested_by", "tests"):
                        priority = 85
                    current = related_candidates.get(target, 0)
                    related_candidates[target] = max(current, priority)

            # 2. Heuristic: test file pairing
            # If we have src/foo.py, look for tests/test_foo.py or foo_test.py
            file_name = Path(rel_path).stem
            for candidate_path, cand_stem in stems.items():
                # Test file for this source
                if file_name == cand_stem.replace("test_", "").replace("_test", ""):
                    if "test" in candidate_path.lower():
                        if candidate_path not in related_candidates:
                            related_candidates[candidate_path] = 80
                # Source file for this test
                if cand_stem == file_name.replace("test_", "").replace("_test", ""):
                    if (
                        "test" in rel_path.lower()
                        and "test" not in candidate_path.lower()
                    ):
                        if candidate_path not in related_candidates:
                            related_candidates[candidate_path] = 80

            # 3. Heuristic: matching relevance tags
            my_tags_str = f.get("relevance_tags", "[]")
            try:
                my_tags = set(json.loads(my_tags_str))
            except (json.JSONDecodeError, TypeError):
                my_tags = set()

            if my_tags:
                for candidate_path, cand_tags in tags.items():
                    if candidate_path in related_candidates:
                        continue
                    overlap = my_tags & cand_tags
                    if overlap and "cli" not in overlap:  # Skip generic tags
                        score = 70 + min(len(overlap) * 5, 15)
                        related_candidates[candidate_path] = max(
                            related_candidates.get(candidate_path, 0), score
                        )

        if not related_candidates:
            return selected

        # Sort candidates by priority
        sorted_candidates = sorted(related_candidates.items(), key=lambda x: -x[1])

        # Add related files under budget
        added = []

        for cand_path, _ in sorted_candidates:
            if token_count >= budget * 0.95:
                break
            cand = path_index.get(cand_path)
            if cand and cand_path not in selected_paths:
                est = self._estimate_file_tokens(cand)
                if token_count + est <= budget:
                    added.append(cand)
                    selected_paths.add(cand_path)
                    token_count += est

        return selected + added

    def _estimate_selected_tokens(self, files: list[dict]) -> int:
        """Estimate total tokens for a list of file records."""
        return sum(self._estimate_file_tokens(f) for f in files)

    def _read_snippet(self, abs_path: str, max_lines: int = 15, *, start=1) -> str:
        """Read a small code snippet from a file at a given line, redacted."""
        try:
            from itertools import islice

            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                lines = [line.rstrip() for line in islice(f, start - 1, start - 1 + max_lines)]
            raw = "\n".join(lines)
            return self._redact_snippet(raw)
        except Exception:
            return ""

    def _redact_snippet(self, text: str) -> str:
        """Redact secrets from a source snippet before inclusion in packs."""
        import re

        patterns = [
            # API keys (various prefixes)
            (
                r"(?i)((?:api|openai|anthropic|claude)[_-]?key|apikey)\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # Passwords
            (r"(?i)password\s*[:=]\s*['\"]([^'\"]+)['\"]", r"password='[REDACTED]'"),
            # Generic token
            (r"(?i)\b(token)\s*[:=]\s*['\"]([^'\"]{4,})['\"]", r"\1='[REDACTED]'"),
            # Generic secret
            (r"(?i)\b(secret)\s*[:=]\s*['\"]([^'\"]{4,})['\"]", r"\1='[REDACTED]'"),
            # client_secret
            (
                r"(?i)(client[_-]?secret)\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # Specific secrets/tokens
            (
                r"(?i)(secret[_-]?key|secretkey|access[_-]?token|accesstoken)\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # Private keys
            (
                r"(?i)(private[_-]?key|privatekey)\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # Database URLs and connection strings
            (
                r"(?i)(database[_-]?url|db[_-]?url|connection[_-]?string)\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # JWT secrets
            (
                r"(?i)(jwt[_-]?secret|jwtsecret)\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # AWS/GitHub/Stripe/PayPal/Google credentials
            (
                r"(?i)(aws[_-]?(?:secret|key)|github[_-]?token|gh[_-]?token|stripe[_-]?(?:secret|key)|paypal[_-]?(?:client[_-]?secret|secret)|AIza\w{30,})\s*[:=]\s*['\"]([^'\"]+)['\"]",
                r"\1='[REDACTED]'",
            ),
            # Bearer tokens and Authorization headers
            (
                r"(?i)(?:bearer|auth(?:orization)?[_-]?token)\s*[:=]\s*['\"]([^'\"]{8,})['\"]",
                r"bearer='[REDACTED]'",
            ),
            (
                r"(?i)Authorization\s*=\s*['\"]\s*Bearer\s+\S+",
                "Authorization = 'Bearer [REDACTED]'",
            ),
            (
                r"(?i)['\"]\s*Authorization\s*['\"]\s*:\s*['\"]\s*Bearer\s+\S+",
                "'Authorization': 'Bearer [REDACTED]'",
            ),
            # Standalone known key formats
            (r"\b(sk-[A-Za-z0-9]{20,})", "[REDACTED]"),
            (r"\b(xox[bpsa]-\d+-\d+-[A-Za-z0-9]+)", "[REDACTED]"),
            (r"\b(ghp_[A-Za-z0-9]{30,})", "[REDACTED]"),
            # Standalone connection strings
            (r"(?i)postgres(?:ql)?://[^\s]+", "[REDACTED DATABASE URL]"),
            (r"(?i)mysql://[^\s]+", "[REDACTED DATABASE URL]"),
            (r"(?i)mongodb(?:\+srv)?://[^\s]+", "[REDACTED DATABASE URL]"),
            # SSH private key blocks
            (
                r"-----BEGIN\s*(?:RSA|EC|DSA|OPENSSH)\s*PRIVATE\s*KEY-----.*?-----END\s*(?:RSA|EC|DSA|OPENSSH)\s*PRIVATE\s*KEY-----",
                "[REDACTED PRIVATE KEY]",
                re.DOTALL,
            ),
        ]
        result = text
        for pattern, replacement, *flags in patterns:
            flag = flags[0] if flags else 0
            result = re.sub(pattern, replacement, result, flags=flag)
        return result

    def _estimate_file_tokens(self, f: dict) -> int:
        """Estimate tokens for a single file record."""
        return self.estimator.estimate_cached_file(f)

    def _compute_relevance_score(
        self, f: dict, query: str = "", mode: str = "general"
    ) -> float:
        """Compute a composite relevance score for a file (0-100).

        Factors:
        - Query match in path/summary (0-40)
        - Risk severity (0-20, doubled in security mode)
        - Centrality: number of relationships (0-15)
        - Recency: recently modified (0-15)
        - Category priority: source > test > config > docs (0-10)
        """
        score = 0.0
        path = f.get("rel_path", "").lower()

        # Query relevance
        if query:
            q = query.lower()
            if q in path:
                score += 40
            elif q in (f.get("short_summary", "") or "").lower():
                score += 30
            elif q in (f.get("detailed_summary", "") or "").lower():
                score += 20
            elif q in (f.get("symbols", "{}") or "").lower():
                score += 15

        # Risk score (doubled in security mode)
        risk_mult = 2 if mode == "security" else 1
        risk_str = f.get("risk_notes", "[]")
        try:
            risks = json.loads(risk_str)
            if risks:
                sev_weights = {"critical": 20, "high": 15, "medium": 8, "low": 3}
                for r in risks:
                    score += sev_weights.get(r.get("severity", ""), 0) * risk_mult
                score = min(score, 100)
        except (json.JSONDecodeError, TypeError):
            pass

        # Centrality (relationship count)
        rels_str = f.get("relationships", "[]")
        try:
            rels = json.loads(rels_str)
            num_rels = len(rels) if isinstance(rels, list) else 0
            score += min(num_rels * 3, 15)
        except (json.JSONDecodeError, TypeError):
            pass

        # Recency
        modified = f.get("last_modified") or 0
        if modified:
            import time

            age_hours = (time.time() - modified) / 3600
            if age_hours < 1:
                score += 15
            elif age_hours < 24:
                score += 10
            elif age_hours < 168:  # 1 week
                score += 5

        # Category priority
        cat_weights = {"source": 10, "test": 8, "config": 5, "docs": 3}
        score += cat_weights.get(f.get("category", ""), 0)

        return min(score, 100)

    def _get_all_cached_files(self) -> list[dict[str, Any]]:
        """Get all non-deleted cached files."""
        conn = self.db.connect()
        rows = conn.execute(
            "SELECT * FROM files WHERE is_deleted = 0 ORDER BY category, rel_path"
        ).fetchall()
        return [dict(r) for r in rows]

    def _prioritize_debug(self, files: list[dict]) -> list[dict]:
        """Prioritize files for debugging: recently changed, source, tests."""

        # Sort: recently changed first, then source > test > config > other
        def sort_key(f):
            cat_order = {"source": 0, "test": 1, "config": 2, "docs": 3}
            cat_rank = cat_order.get(f.get("category", ""), 4)
            # Recently changed = higher priority (negate for ascending sort)
            modified = -(f.get("last_modified", 0) or 0)
            return (cat_rank, modified)

        return sorted(files, key=sort_key)

    def _prioritize_tests_for_query(self, files: list[dict], query: str) -> list[dict]:
        """Boost test files related to query terms."""
        query_lower = query.lower()

        def score(f):
            s = 0
            path_lower = f.get("rel_path", "").lower()
            # Test files matching query get highest priority
            if "test" in path_lower and any(
                term in path_lower for term in query_lower.split()
            ):
                s -= 100
            if "test" in path_lower:
                s -= 50
            if any(term in path_lower for term in query_lower.split()):
                s -= 25
            return s

        return sorted(files, key=score)

    def _prioritize_security(self, files: list[dict]) -> list[dict]:
        """Prioritize security-relevant files."""
        security_patterns = [
            "auth",
            "login",
            "session",
            "token",
            "password",
            "secret",
            "security",
            "crypto",
            "ssl",
            "tls",
            "oauth",
            "jwt",
            "permission",
            "role",
            "admin",
            "middleware",
            "config",
            ".env",
            "setting",
            "upload",
            "download",
            "file",
            "api",
            "route",
            "endpoint",
            "database",
            "db",
            "model",
        ]

        def sort_key(f):
            path = f.get("rel_path", "").lower()
            name = Path(path).name.lower()

            score = 0
            for pat in security_patterns:
                if pat in name or pat in path:
                    score -= 10

            # Config files are high priority for security
            if f.get("category") == "config":
                score -= 5

            # Source files with auth-related content
            tags_str = f.get("relevance_tags", "[]")
            try:
                tags = json.loads(tags_str)
            except (json.JSONDecodeError, TypeError):
                tags = []
            if "security" in tags or "authentication" in tags:
                score -= 8

            # Risk notes present = higher priority
            risk = f.get("risk_notes", "[]")
            if risk and risk != "[]":
                score -= 15

            return score

        return sorted(files, key=sort_key)

    def _prioritize_refactor(self, files: list[dict]) -> list[dict]:
        """Prioritize files for refactoring: large, high-dependency, old."""

        def sort_key(f):
            score = 0
            # Large files first
            size = f.get("file_size", 0) or 0
            if size > 50000:
                score -= 15
            elif size > 20000:
                score -= 10
            elif size > 10000:
                score -= 5

            # High-dependency files
            imports_str = f.get("imports", "[]")
            try:
                imports = json.loads(imports_str)
                num_imports = len(imports) if isinstance(imports, list) else 0
            except (json.JSONDecodeError, TypeError):
                num_imports = 0
            if num_imports > 20:
                score -= 8
            elif num_imports > 10:
                score -= 4

            # Recently changed = more relevant for refactor
            modified = -(f.get("last_modified", 0) or 0)
            score += modified * 0.00000001  # Tiny weight

            return score

        return sorted(files, key=sort_key)

    def _prioritize_docs(self, files: list[dict]) -> list[dict]:
        """Prioritize documentation files."""

        def sort_key(f):
            path = f.get("rel_path", "").lower()
            score = 0
            # README first
            if "readme" in path:
                score -= 100
            # MD files
            if path.endswith(".md"):
                score -= 50
            # Docs category
            if f.get("category") == "docs":
                score -= 30
            # CLI entrypoints
            tags_str = f.get("relevance_tags", "[]")
            try:
                tags = json.loads(tags_str)
            except (json.JSONDecodeError, TypeError):
                tags = []
            if "cli" in tags:
                score -= 20
            # Config examples
            if "example" in path or "config" in path:
                score -= 15
            return score

        return sorted(files, key=sort_key)

    def _prioritize_tests(self, files: list[dict]) -> list[dict]:
        """Prioritize test files and related implementation files."""

        def sort_key(f):
            path = f.get("rel_path", "").lower()
            cat = f.get("category", "")
            score = 0
            if cat == "test" or "test" in path:
                score -= 50
            if cat == "source":
                score -= 10
            return score

        return sorted(files, key=sort_key)

    def _apply_budget(self, files: list[dict], budget: int) -> list[dict]:
        """Select files that fit within the token budget."""
        selected = []
        token_count = 0

        for f in files:
            # Conservative first pass. The final rendered text is checked separately.
            est = self._estimate_file_tokens(f)

            if token_count + est <= budget:
                selected.append(f)
                token_count += est
            else:
                # If budget is tight, at least include the path
                compact = {
                    "rel_path": f.get("rel_path"),
                    "language": f.get("language"),
                    "category": f.get("category"),
                    "short_summary": f.get("short_summary", ""),
                    "detailed_summary": "",
                    "symbols": "{}",
                    "imports": "[]",
                    "risk_notes": "[]",
                    "relevance_tags": f.get("relevance_tags", "[]"),
                }
                compact_est = self._estimate_file_tokens(compact)
                if token_count + compact_est <= budget:
                    selected.append(compact)
                    token_count += compact_est
                if token_count >= budget * 0.9:
                    break

        return selected

    def _build_content(
        self,
        files: list[dict],
        mode: str,
        query: str,
        budget: int,
        output_format: str,
        include_snippets: bool = False,
        budget_report: dict | None = None,
        excluded_count: int = 0,
    ) -> str:
        """Build the actual content of the context pack."""
        if output_format == "json":
            return self._build_json(
                files, mode, query, budget, include_snippets, budget_report
            )
        elif output_format == "text":
            return self._build_text(
                files, mode, query, budget, include_snippets, budget_report
            )
        else:
            return self._build_markdown(
                files,
                mode,
                query,
                budget,
                include_snippets,
                budget_report,
                excluded_count,
            )

    @staticmethod
    def _plain_label(line: str) -> str:
        """Drop generated emphasis markers without touching label values."""
        if line.startswith("**"):
            label, marker, value = line[2:].partition(":** ")
            if marker and label in {"Functions", "Classes", "Methods", "Routes", "Constants",
                                    "CLI Commands", "Key imports", "Description"}:
                return f"{label}: {value}"
        return line

    def _body(self, files, query, include_snippets):
        """Cache only the summary section. Recompute navigation, totals and safety notices."""
        if self.focus or include_snippets or not self.compact:
            return self._render_body(files, query, include_snippets)
        from . import __version__
        keys = ("rel_path", "file_hash", "language", "category", "short_summary",
                "detailed_summary", "symbols", "imports", "risk_notes")
        values = [[f.get(k) for k in keys] for f in files]
        key = hashlib.sha256(json.dumps([__version__, values]).encode()).hexdigest()
        path = self.config.cache_root / ".pack-body.json"
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 8_000_000:
            try:
                entry = json.loads(path.read_text("utf8"))
                lines = entry["lines"]
                if (entry["key"] == key and isinstance(lines, list)
                        and all(isinstance(line, str) for line in lines)
                        and entry["digest"] == hashlib.sha256(json.dumps(lines).encode()).hexdigest()):
                    self.body_reused = True
                    return lines
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                pass
        lines = self._render_body(files, query, False)
        entry = dict(key=key, lines=lines, digest=hashlib.sha256(json.dumps(lines).encode()).hexdigest())
        if not path.is_symlink():
            self._write_skill_file(path, json.dumps(entry))
        return lines

    def _render_body(self, files, query, include_snippets):
        lines = []
        for f in files:
            path = f.get("rel_path", "unknown")
            lang = f.get("language", "")
            cat = f.get("category", "")
            short = f.get("short_summary", "")
            detailed = f.get("detailed_summary", "")

            lines.append(f"### `{path}`")
            lines.append(f"{lang}|{cat}" if self.compact else f"{lang} | {cat}")

            # Keep custom summaries intact. Remove only repeated generated fields.
            repeated = {f"File: {Path(path).name}", f"Language: {lang}"}
            summary = []
            if short:
                summary = [line for line in short.splitlines() if line not in repeated]
                if (summary and summary[0].startswith("Size: ") and summary[0].endswith(" lines")
                        and summary[0][6:-6].isdigit()):
                    lines[-1] += ("|" if self.compact else " | ") + summary.pop(0)[6:]
            if path in self.focus_paths:
                if path in self.focus_lines:
                    numbers = ", ".join(map(str, self.focus_lines[path]))
                    lines.append(f"Focus: {self.focus} (lines {numbers})")
                else:
                    lines.append("Focus file")
            elif self.focus:
                for link in json.loads(f.get("relationships") or "[]"):
                    if link.get("target") in self.focus_paths:
                        lines.append(f"{link['type']}: {link['target']}")

            details = []
            if detailed:
                repeated = {f"**Path:** {Path(path).name}", f"**Language:** {lang}"}
                for line in (short or "").splitlines():
                    if line.startswith("Size: ") and line.endswith(" lines"):
                        repeated.add(f"**Lines:** {line[6:-6]}")
                    if line.startswith("Description: "):
                        repeated.add(f"**Description:** {line[13:]}")
                relevant = [line for line in detailed.splitlines() if not line.startswith("# ")][:10]
                details = [line for line in relevant if line and line not in repeated and line != "## Structure"]
            # A generated short description can be a prefix of the longer
            # one. Keep the complete value only when it is actually displayed.
            descriptions = [line[17:] for line in details if line.startswith("**Description:** ")]
            for line in summary:
                if line.startswith("Description: ") and any(
                    len(value) > 120 and value[:120] == line[13:] for value in descriptions
                ):
                    continue
                if self.compact and line.startswith("Contains: "):
                    line = re.sub(r"(\d+) (function|method|import|route|constant|class)\((?:e?s)\)",
                                  lambda m: m[1] + " " + m[2] + ("" if m[1] == "1" else
                                      "es" if m[2] == "class" else "s"), line)
                lines.append(line)
            lines.extend(self._plain_label(line) for line in details)

            # Symbols
            symbols_str = f.get("symbols", "{}")
            try:
                symbols = json.loads(symbols_str)
            except (json.JSONDecodeError, TypeError):
                symbols = {}

            # Parsers and imported graph data can legitimately contain JSON
            # nulls. Rendering must remain total instead of passing None to
            # str.join() and breaking the entire focused-pack workflow.
            funcs = [str(value) for value in symbols.get("functions", []) if value]
            classes = [str(value) for value in symbols.get("classes", []) if value]
            routes = [str(value) for value in symbols.get("routes", []) if value]
            imports = [str(value) for value in symbols.get("imports", []) if value]

            for label, values in (("Functions", funcs[:8]), ("Classes", classes[:5]),
                                  ("Routes", routes[:5]), ("Key imports", imports[:5])):
                entry = f"**{label}:** {', '.join(values)}"
                if values and not any(line == entry or line.startswith(entry + ", ") for line in details):
                    lines.append(self._plain_label(entry))

            # Risk notes
            risk_str = f.get("risk_notes", "[]")
            if risk_str and risk_str != "[]":
                try:
                    risks = json.loads(risk_str)
                    if risks:
                        lines.append("")
                        lines.append("Potential Issues:")
                        findings = []
                        for r in risks[:3]:
                            sev = r.get("severity", "low").upper()
                            name = r.get("name", "Unknown")
                            findings.append(f"- [{sev}] {name}")
                        for finding, group in groupby(findings):
                            copies = len(list(group))
                            if self.compact and copies > 1:
                                lines.append(f"{finding} (×{copies})")
                            else:
                                lines.extend([finding] * copies)
                except (json.JSONDecodeError, TypeError):
                    pass

            # Include code snippets if requested (for risk/query files)
            if include_snippets:
                abs_path = self._source_path(f)
                has_risk = risk_str and risk_str != "[]"
                query_match = query and (
                    query.lower() in path.lower()
                    or query.lower() in (f.get("short_summary", "") or "").lower()
                )
                if abs_path and (has_risk or query_match or path in self.focus_paths):
                    try:
                        start = self.focus_lines.get(path, [1])[0]
                        snippet = self._read_snippet(abs_path, 15, start=start)
                        if snippet:
                            lines.append("")
                            lines.append("```")
                            lines.append(snippet)
                            lines.append("```")
                    except Exception:
                        pass

            lines.append("")

        return lines

    def _build_markdown(
        self,
        files: list[dict],
        mode: str,
        query: str,
        budget: int,
        include_snippets: bool = False,
        budget_report: dict | None = None,
        excluded_count: int = 0,
    ) -> str:
        """Build a Markdown context pack."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        project_name = self.config.get("projectName", "Unnamed Project")

        lines = [
            f"# Context Pack: {mode}" + (f" — {query}" if query else ""),
            "",
            f"**Project:** {project_name}",
            f"**Generated:** {now}",
            f"**Mode:** {mode}",
            f"**Token Budget:** {budget:,}",
            f"**Files Included:** {len(files)}",
            "**Content Validity:** VALID — every included file has a summary.",
            f"**Cache Reuse:** {(budget_report or {}).get('cache_reuse_pct', 0):.1f}%",
            "",
            "---",
            "",
        ]

        # Mode description
        mode_descriptions = {
            "debug": "Debug context — includes recently changed files, related tests, and dependencies.",
            "security": "Security review context — includes auth, config, routes, and risk-flagged files.",
            "refactor": "Refactoring context — includes large files, high-dependency modules, and recently changed code.",
            "docs": "Documentation context — includes README, docs, CLI entrypoints, and config examples.",
            "tests": "Testing context — includes test files and their related implementation files.",
            "general": "General project context.",
        }
        desc = mode_descriptions.get(mode, mode_descriptions["general"])
        lines.append(f"*{desc}*")
        lines.append("")

        if mode == "security":
            if include_snippets:
                lines.append(
                    "> ⚠️ **Safety Note:** Detected secrets are redacted in risk findings. Source excerpts are redacted. Manual review still required."
                )
            else:
                lines.append(
                    "> ⚠️ **Safety Note:** Detected secrets are redacted in risk findings. Source file contents are not included — only summaries. Manual review still required."
                )
            lines.append("")

        # File summaries
        lines.append("## Included Files")
        lines.append("")

        lines.extend(self._body(files, query, include_snippets))

        # Excluded files summary
        if excluded_count > 0:
            # Count actual meta files excluded
            meta_patterns = [
                "graph.json",
                "context-cache.config",
                ".context-cache/",
                "package-lock.json",
                "yarn.lock",
                "pnpm-lock.yaml",
                "Cargo.lock",
                "Gemfile.lock",
            ]
            all_cached = self._get_all_cached_files()
            included_paths = {f["rel_path"] for f in files}
            meta_count = sum(
                1
                for f in all_cached
                if f["rel_path"] not in included_paths
                and any(pat in f["rel_path"] for pat in meta_patterns)
            )
            project_excluded = excluded_count - meta_count
            lines.append("## Excluded Files")
            lines.append("")
            lines.append("| Type | Count |")
            lines.append("|------|-------|")
            if project_excluded > 0:
                reason = "selection or budget" if self.auto_targets else "budget"
                lines.append(f"| Project files ({reason}) | {project_excluded} |")
            if meta_count > 0:
                lines.append(f"| Meta/config (filtered) | {meta_count} |")
            lines.append("")
            lines.append(
                "Use `--no-auto-select` for broader coverage."
                if self.auto_targets else
                "Run `context-cache pack` with a larger `--max-tokens` value to include more project files."
            )
            lines.append("")

        lines.append("Review original sources and risk flags. Token counts are in READ_FIRST.md.")
        lines.append("")

        # Recommended manual inspection
        lines.append("## Recommended Manual Review")
        lines.append("")
        # Files with risk findings
        risky_files = [
            f for f in files if f.get("risk_notes") and f["risk_notes"] != "[]"
        ]
        if risky_files:
            lines.append("**Files with risk flags (included in pack):**")
            for f in risky_files[:5]:
                lines.append(f"- `{f['rel_path']}`")
            lines.append("")
        # Recently changed project files excluded by budget (NOT meta)
        meta_patterns = [
            "graph.json",
            "context-cache.config",
            ".context-cache/",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
        ]
        recent = self.db.get_recently_changed(limit=10)
        included_paths = {f["rel_path"] for f in files}
        excluded_project = []
        excluded_meta = []
        for r in recent:
            if r["rel_path"] not in included_paths:
                is_meta = any(pat in r["rel_path"] for pat in meta_patterns)
                if is_meta:
                    excluded_meta.append(r["rel_path"])
                else:
                    excluded_project.append(r["rel_path"])
        if excluded_project:
            lines.append("**Other project files:**" if self.auto_targets else "**Project files excluded by budget:**")
            for p in excluded_project[:5]:
                lines.append(f"- `{p}`")
            lines.append("")
        if excluded_meta:
            lines.append("**Metadata/config filtered (not project code):**")
            for p in excluded_meta[:3]:
                lines.append(f"- `{p}`")
            lines.append("")
        if not risky_files and not excluded_project:
            lines.append("- No specific recommendations beyond included files.")

        return "\n".join(lines)

    def _build_json(
        self,
        files: list[dict],
        mode: str,
        query: str,
        budget: int,
        include_snippets: bool = False,
        budget_report: dict | None = None,
    ) -> str:
        """Build a JSON context pack."""
        if budget_report is None:
            budget_report = self.estimator.budget_report(
                files, self.db.count_files() - len(files), budget
            )
        return json.dumps(
            {
                "mode": mode,
                "query": query,
                "project": self.config.get("projectName"),
                "generated": datetime.now(timezone.utc).isoformat(),
                "budget": budget_report,
                "files": [
                    {
                        "path": f.get("rel_path"),
                        "language": f.get("language"),
                        "category": f.get("category"),
                        "short_summary": f.get("short_summary"),
                        "detailed_summary": f.get("detailed_summary"),
                        "symbols": json.loads(f.get("symbols", "{}")),
                        "risk_notes": json.loads(f.get("risk_notes", "[]")),
                    }
                    for f in files
                ],
            },
            indent=2,
        )

    def _build_text(
        self,
        files: list[dict],
        mode: str,
        query: str,
        budget: int,
        include_snippets: bool = False,
        budget_report: dict | None = None,
    ) -> str:
        """Build a plain text context pack."""
        if budget_report is None:
            budget_report = self.estimator.budget_report(
                files, self.db.count_files() - len(files), budget
            )
        lines = [
            f"Context Pack: {mode}" + (f" - {query}" if query else ""),
            f"Project: {self.config.get('projectName')}",
            f"Files: {len(files)} included, {self.db.count_files() - len(files)} excluded",
            "Token counts are in READ_FIRST.md.",
            "=" * 60,
        ]
        for f in files:
            lines.append(f"\n--- {f.get('rel_path')} ---")
            # SQLite NULL is a valid first-run state. Never pass it to join().
            lines.append(f.get("short_summary") or "")
        return "\n".join(lines)

    def _calc_reuse_pct(self) -> float:
        """Use the last scan rather than counting files that now have summaries."""
        row = self.db.connect().execute(
            "SELECT cache_reuse_pct FROM scan_history ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return float(row[0] or 0) if row else 0.0

    def _save_pack(self, name: str, content: str, fmt: str) -> Path:
        """Save context pack to disk."""
        packs_dir = self.config.packs_dir
        packs_dir.mkdir(parents=True, exist_ok=True)

        ext = {"markdown": ".md", "json": ".json", "text": ".txt"}.get(fmt, ".md")
        path = packs_dir / f"{name}{ext}"

        if packs_dir.resolve() != packs_dir or path.parent != packs_dir:
            raise ValueError("Unsafe pack path")
        try:
            with open(path, "x", encoding="utf-8") as stream:
                stream.write(content)
        except FileExistsError:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=packs_dir,
                                             prefix=name + "-", suffix=ext, delete=False) as stream:
                path = Path(stream.name)
                stream.write(content)

        return path

    def _change_preview(self, full: str, changes: list[dict], query: str) -> str:
        """Keep small reports intact and link to every entry in large change sets."""
        limit = 2000
        if len(full) <= 16000 and self.estimator.count(full) <= limit:
            return full
        query = query.casefold()

        def priority(item):
            path = item["rel_path"]
            matches = bool(query and query in path.casefold())
            risky = item.get("risk_notes") not in (None, "", "[]")
            return (item["change_type"] != "deleted", not matches, not risky, path)

        rows = []
        for item in sorted(changes, key=priority):
            risk = " [risk]" if item.get("risk_notes") not in (None, "", "[]") else ""
            rows.append(f"- {item['change_type']}{risk} `{item['rel_path']}`")

        def preview(n):
            return "\n".join([
                "# Changed Files Context",
                f"Total changes: {len(rows)} (showing {n}, omitted {len(rows)-n})",
                "See [complete changes](CHANGED_CONTEXT_FULL.md) for all paths, summaries and risk flags.",
                "Priority goes to deletions, matching paths and flagged files.",
                "", *rows[:n],
            ])

        low, high = 0, min(len(rows), limit)
        while low < high:
            mid = (low + high + 1) // 2
            if self.estimator.count(preview(mid)) <= limit:
                low = mid
            else:
                high = mid - 1
        return preview(low)

    @staticmethod
    def _write_skill_file(path: Path, text: str) -> None:
        """Replace a complete report without writing through an existing link."""
        if path.is_symlink():
            raise ValueError("Unsafe skill output path")
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(text)
            os.replace(tmp, path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def generate_skill_output(self, result: dict) -> dict[str, Path]:
        """Generate skill-ready output files for Hermes/Codex/Sabine.

        Creates:
        - LLM_CONTEXT.md: Full context pack (same as pack output)
        - CHANGED_CONTEXT.md: Only changed/recent files
        - READ_FIRST.md: Quick start guide for the LLM
        """
        skill_dir = self.config.cache_root / "skill-output"
        if skill_dir.is_symlink() or skill_dir.resolve() != skill_dir:
            raise ValueError("Unsafe skill output directory")
        skill_dir.mkdir(parents=True, exist_ok=True)

        outputs = {}

        # LLM_CONTEXT.md — the full pack
        llm_path = skill_dir / "LLM_CONTEXT.md"
        self._write_skill_file(llm_path, result.get("content", ""))
        outputs["LLM_CONTEXT.md"] = llm_path

        # CHANGED_CONTEXT.md — only recently changed files
        recent = self.db.get_last_scan_changes()
        changed_lines = [
            "# Changed Files Context",
            f"Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
            "",
            "## Latest Scan Change Set",
            "",
            f"Total changes: {len(recent)} (not truncated)",
            "",
        ]
        sections = []
        header = changed_lines
        for f in recent:
            changed_lines = []
            changed_lines.append(f"### `{f.get('rel_path', '')}`")
            changed_lines.append(
                f"*{f.get('change_type', '')} | {f.get('language') or 'unknown'} | {f.get('category') or 'unknown'}*"
            )
            short = f.get("short_summary", "")
            if short:
                changed_lines.append(f"**Summary:** {short}")
            risk = f.get("risk_notes", "[]")
            if risk and risk != "[]":
                try:
                    import json

                    findings = json.loads(risk)
                    if findings:
                        changed_lines.append("**⚠️ Risks:**")
                        for r in findings[:3]:
                            changed_lines.append(
                                f"- [{r.get('severity', '?').upper()}] {r.get('name', '')}"
                            )
                except (json.JSONDecodeError, TypeError):
                    pass
            changed_lines.append("")
            sections.append("\n".join(changed_lines))

        full = "\n".join(header + sections)
        full_path = skill_dir / "CHANGED_CONTEXT_FULL.md"
        self._write_skill_file(full_path, full)
        outputs[full_path.name] = full_path
        preview = self._change_preview(full, recent, result.get("query", ""))
        changed_path = skill_dir / "CHANGED_CONTEXT.md"
        self._write_skill_file(changed_path, preview)
        outputs["CHANGED_CONTEXT.md"] = changed_path

        # READ_FIRST.md — quick start
        read_first = [
            "# READ FIRST — Context Cache",
            "",
            "This project uses Project Context Cache Manager to reduce LLM token usage.",
            "",
            "## How to use this context",
            "",
            "1. **LLM_CONTEXT.md** — Full context pack with summaries of relevant files",
            "2. **CHANGED_CONTEXT.md** — Latest changes. Open CHANGED_CONTEXT_FULL.md for omitted entries.",
            "3. **context-packs/** — Task-specific packs (security, debug, refactor, etc.)",
            "4. **reports/** — Cache reports, token savings, security notes",
            "",
            "## Quick commands",
            "",
            "```bash",
            "context-cache scan          # Update cache",
            "context-cache pack --task security   # Security review",
            'context-cache pack --task debug --query "login bug"  # Debug',
            "context-cache pack --task refactor --max-tokens 8000  # Refactor",
            "context-cache report --type all      # All reports",
            "```",
            "",
            "## Token savings",
            "Counts use cl100k_base." if self.estimator.using_tiktoken else "Counts are character-based estimates.",
            f"Pack: {result.get('budget_report', {}).get('estimated_tokens', 0):,} tokens",
            f"Selected source: {result.get('budget_report', {}).get('full_source_tokens', 0):,} tokens",
            f"Saving: {result.get('budget_report', {}).get('estimated_saving_pct', 0)}%",
            "",
            "## Notes",
            "- Summaries are structural/local, not LLM-quality",
            "- Security scanner flags potential issues only — manual review required",
            "- Always review actual source files for critical work",
        ]
        read_path = skill_dir / "READ_FIRST.md"
        self._write_skill_file(read_path, "\n".join(read_first))
        outputs["READ_FIRST.md"] = read_path

        return outputs
