"""
Command-line interface for Context Cache Manager.

Usage:
    context-cache init               Create .context-cache/ folder and config
    context-cache scan               Scan project and cache file metadata
    context-cache update             Update only changed/new/deleted files
    context-cache status             Show cache status
    context-cache summarize          Generate or update file summaries
    context-cache pack               Build LLM-ready context pack
    context-cache report             Generate reports
    context-cache clean              Clean old/deleted cache data
    context-cache verify             Verify cache integrity
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from .cache_db import CacheDB
from .config import Config, load_config, save_config
from .graph_importer import GraphImporter
from .hasher import FileHasher
from .pack_builder import PackBuilder
from .report_builder import ReportBuilder
from .scanner import Scanner, ScanResult, _read_stable_file
from .summarizer import generate_summaries
from .utils import format_size


def main(argv: list[str] | None = None, *, auto_compress: bool = False) -> int:
    """Main CLI entry point. Returns 0 on success, 1 on error, 130 on interrupt."""
    parser = argparse.ArgumentParser(
        prog="context-cache",
        description="Project Context Cache Manager - reduce LLM token usage with intelligent caching",
    )
    parser.add_argument(
        "--version", action="version", version=f"context-cache v{__version__}"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        help="Commands",
        required=True,
    )

    # Shared parent parser for common args
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--project-root", "-p",
        default=".",
        help="Project root directory (default: current directory)",
    )
    parent.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose output",
    )

    # init
    subparsers.add_parser("init", parents=[parent], help="Initialize cache directory")

    # scan
    scan_parser = subparsers.add_parser("scan", parents=[parent], help="Scan project and cache metadata")
    scan_parser.add_argument("--no-hash", action="store_true", help="Skip file hashing")

    # update
    subparsers.add_parser("update", parents=[parent], help="Update changed/new/deleted files")

    # status
    subparsers.add_parser("status", parents=[parent], help="Show cache status")

    # summarize
    summarize_parser = subparsers.add_parser("summarize", parents=[parent], help="Generate file summaries")
    summarize_parser.add_argument("--force", action="store_true", help="Re-summarize all files")

    # pack
    pack_parser = subparsers.add_parser("pack", parents=[parent], help="Build context pack")
    pack_parser.add_argument("--task", "-t", default="general",
                            choices=["debug", "security", "refactor", "docs", "tests", "general"],
                            help="Task mode")
    pack_parser.add_argument("--query", "-q", default="", help="Search query")
    pack_parser.add_argument("--auto-select", action=argparse.BooleanOptionalAction, default=auto_compress,
                             help="Prioritize exact query targets and size Markdown to their local context")
    pack_parser.add_argument("--max-tokens", type=int, default=0, help="Token budget")
    pack_parser.add_argument("--format", "-f", default="markdown",
                            choices=["markdown", "json", "text"],
                            help="Output format")
    pack_parser.add_argument("--include-snippets", action="store_true",
                            help="Include redacted code excerpts for risk/query files (Markdown only)")

    pack_parser.add_argument("--compact", action="store_true", help="Condense repeated Markdown fields")
    pack_parser.add_argument("--stable-selection", action="store_true", help="Ignore new PIT links for ranking")
    pack_parser.add_argument("--focus", default="", help="Prioritize a local file or symbol and its direct neighbors")
    pack_parser.add_argument("--compression", choices=["auto", "safe", "compact", "incremental"],
                             help="Write an additional verified Markdown transfer")
    pack_parser.add_argument("--compression-scope", choices=["pack", "context"],
                             help="Default: pack for pack, five reports for refresh")
    pack_parser.add_argument("--base-sha256", help="Digest of the exact snapshot still available to the receiver")
    refresh = subparsers.add_parser("refresh", parents=[pack_parser], add_help=False,
                                     help="Run PIT and cache in one local process")
    refresh.add_argument("--extended", action="store_true", help="Index additional source languages in PIT")

    # report
    report_parser = subparsers.add_parser("report", parents=[parent], help="Generate reports")
    report_parser.add_argument("--type", "-t", default="cache",
                              choices=["cache", "tokens", "security", "all"],
                              help="Report type")

    # clean
    clean_parser = subparsers.add_parser("clean", parents=[parent], help="Clean old cache data")
    clean_parser.add_argument("--dry-run", action="store_true", help="Preview without deleting")

    # verify
    subparsers.add_parser("verify", parents=[parent], help="Verify cache integrity")

    args = parser.parse_args(argv)

    if args.command in ("pack", "refresh"):
        if auto_compress and args.format == "markdown" and not args.compression:
            args.compression = "auto"
        if args.base_sha256 and args.compression not in ("auto", "incremental"):
            parser.error("--base-sha256 requires --compression incremental or auto")
        if args.compression_scope and not args.compression:
            parser.error("--compression-scope requires --compression")
        if args.compression and args.format != "markdown":
            parser.error("--compression requires Markdown")
    project_root = Path(args.project_root).resolve()

    try:
        if args.command == "refresh":
            return cmd_refresh(project_root, args)
        if args.command == "init":
            cmd_init(project_root, args)
        elif args.command == "scan":
            cmd_scan(project_root, args)
        elif args.command == "update":
            cmd_update(project_root, args)
        elif args.command == "status":
            cmd_status(project_root, args)
        elif args.command == "summarize":
            cmd_summarize(project_root, args)
        elif args.command == "pack":
            cmd_pack(project_root, args)
        elif args.command == "report":
            cmd_report(project_root, args)
        elif args.command == "clean":
            cmd_clean(project_root, args)
        elif args.command == "verify":
            return cmd_verify(project_root, args)
        else:
            parser.print_help()
            return 1
        return 0
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc()
        return 1


def _get_config_and_db(project_root: Path) -> tuple[Config, CacheDB]:
    """Load config and initialize database."""
    config = load_config(project_root)
    db = CacheDB(config.db_path)
    db.initialize()
    return config, db


def cmd_init(project_root: Path, args) -> None:
    """Initialize the cache directory and config file."""
    config = load_config(project_root)

    # Create directory structure
    config.cache_root.mkdir(parents=True, exist_ok=True)
    config.summaries_dir.mkdir(exist_ok=True)
    config.packs_dir.mkdir(exist_ok=True)
    config.reports_dir.mkdir(exist_ok=True)
    config.logs_dir.mkdir(exist_ok=True)

    # Save config if it doesn't exist
    config_path = project_root / "context-cache.config.json"
    if not config_path.exists():
        if getattr(args, "extended", False):
            from pit_toolkit.indexing.scanner import EXTENDED
            config["includeExtensions"] = sorted(set(config["includeExtensions"]) | EXTENDED)
        save_config(config)
        print(f"Created: {config_path}")

    # Initialize database
    db = CacheDB(config.db_path)
    db.initialize()

    # Create .contextcacheignore if it doesn't exist
    ignore_path = project_root / ".contextcacheignore"
    if not ignore_path.exists():
        ignore_path.write_text(
            "# Context Cache Ignore File\n"
            "# Add patterns to exclude from caching.\n"
            "# Each line is a glob pattern relative to project root.\n"
            "*.exe\n*.dll\n*.so\n*.bin\n*.zip\n*.tar.gz\n"
            "*.png\n*.jpg\n*.jpeg\n*.gif\n*.mp4\n*.mp3\n"
            "*.db\n*.sqlite\npackage-lock.json\nyarn.lock\n"
            "site/\ncoverage/\nhtmlcov/\n"
            "# Generated PIT output. GraphImporter reads graph.json separately.\n"
            "/psi-out/.pit-cache/\n/psi-out/graph.json\n/psi-out/graph.html\n"
            "/psi-out/GRAPH_REPORT.md\n/psi-out/INCREMENTAL_REPORT.md\n"
            "/psi-out/LLM_CONTEXT.md\n"
        )
        print(f"Created: {ignore_path}")

    print(f"\nOK Initialized cache in: {config.cache_root}")
    print(f"  Database: {config.db_path}")
    print(f"  Config: {config_path}")
    print("\nNext steps:")
    print("  context-cache scan     - Scan the project")
    print("  context-cache status   - Check cache status")


def _store_snapshot(db: CacheDB, result: ScanResult) -> dict:
    """Commit metadata and its change history together, keeping valid summaries."""
    if result.errors:
        raise RuntimeError(f"Incomplete scan ({len(result.errors)} errors): {result.errors[0]}")
    current = {entry.rel_path: entry.sha256 for entry in result.files}
    now = time.time()
    with db.transaction():
        previous = db.get_snapshot()
        comparison = FileHasher().compare_snapshots(previous, current)
        for entry in result.files:
            if entry.sha256 and previous.get(entry.rel_path) == entry.sha256:
                continue
            db.upsert_file({
                "rel_path": entry.rel_path,
                "abs_path": entry.abs_path,
                "file_hash": entry.sha256,
                "file_size": entry.size_bytes,
                "language": entry.language,
                "category": entry.category,
                "extension": entry.extension,
                "last_indexed": now,
                "last_modified": entry.modified_ts,
                "summary_version": 1,
                "short_summary": None,
                "detailed_summary": None,
                "symbols": "{}",
                "imports": "[]",
                "risk_notes": "[]",
                "relevance_tags": "[]",
                "relationships": "[]",
            })

        for path in comparison["deleted_files"]:
            db.mark_deleted(path)
        db.record_scan(comparison)
    return comparison


def cmd_scan(project_root: Path, args) -> None:
    """Scan the project and cache file metadata."""
    config, db = _get_config_and_db(project_root)

    print(f"Scanning: {project_root}")
    start = time.time()

    scanner = Scanner(config)
    result = scanner.scan(hash_files=not args.no_hash)

    comparison = _store_snapshot(db, result)
    elapsed = time.time() - start

    # Auto-import graph data if available
    importer = GraphImporter(config, db)
    graph_result = importer.try_import()
    if graph_result and args.verbose:
        print(f"\nGraph import: {graph_result.get('nodes', 0)} nodes, "
              f"{graph_result.get('edges', 0)} edges "
              f"({graph_result.get('source', 'unknown')})")

    # Print summary
    print(f"\n{'='*50}")
    print(f"Scan complete ({elapsed:.1f}s)")
    print(f"{'='*50}")
    print(f"Files scanned:     {result.total_files}")
    print(f"Unchanged:         {comparison['unchanged']}")
    print(f"Changed:           {comparison['changed']}")
    print(f"New:               {comparison['new']}")
    print(f"Deleted:           {comparison['deleted']}")
    print(f"Cache reused:      {comparison['cache_reuse_pct']}%")
    print(f"Skipped dirs:      {len(result.skipped_dirs)}")
    print(f"Skipped files:     {result.skipped_files}")

    if comparison.get("possible_renames"):
        print(f"Possible renames:  {comparison['possible_renames']}")



def cmd_update(project_root: Path, args) -> None:
    """Update only changed/new/deleted files."""
    config, db = _get_config_and_db(project_root)

    print(f"Updating: {project_root}")

    scanner = Scanner(config)
    result = scanner.scan(hash_files=True)

    comparison = _store_snapshot(db, result)
    changed_count = comparison["changed"] + comparison["new"]

    # Refresh graph relationships
    GraphImporter(config, db).try_import()

    print(f"Updated: {changed_count} files")
    print(f"Unchanged: {comparison['unchanged']}")
    print(f"Deleted: {comparison['deleted']}")


def cmd_refresh(project_root: Path, args) -> int:
    """One local process, with no persistent trust in timestamps or cached hashes."""
    try:
        from pit_toolkit.cli import index_project
        from pit_toolkit.indexing.scanner import DEFAULT_MAX_FILES, DEFAULT_MAX_TOTAL_BYTES
    except ImportError as exc:
        raise RuntimeError("refresh requires project-intelligence-toolkit >= 1.3.0") from exc

    times = {}
    start = time.monotonic()
    snapshot, graphs = {}, []
    options = argparse.Namespace(path=project_root, out=project_root / "psi-out",
                                 max_files=DEFAULT_MAX_FILES, max_bytes=DEFAULT_MAX_TOTAL_BYTES,
                                 extended=args.extended)
    index_project(options, snapshot=snapshot, on_graph=graphs.append)
    times["index"] = time.monotonic() - start
    tick = time.monotonic()
    if not load_config(project_root).db_path.exists():
        cmd_init(project_root, args)
    config, db = _get_config_and_db(project_root)
    try:
        scanner = Scanner(config)
        scan = scanner.scan(snapshot=snapshot)
        comparison = _store_snapshot(db, scan)
        stats = GraphImporter(config, db).import_pit(graphs.pop())
        print(f"Shared hashes: {scanner.shared_hashes}/{scan.total_files}")
        print(f"Graph links: +{stats['relationships_added']} -{stats['removed']} ={stats['unchanged']}")
        print(f"Unchanged: {comparison['unchanged']}")
    finally:
        db.close()
    times["cache"] = time.monotonic() - tick
    args.force = False
    args.graph_ready = True
    for name, operation in (("summarize", cmd_summarize), ("verify", cmd_verify), ("pack", cmd_pack)):
        tick = time.monotonic()
        if operation(project_root, args):
            return 1
        times[name] = time.monotonic() - tick
    print("Seconds:", " ".join(f"{key}={value:.5f}" for key, value in times.items()))
    return 0


def cmd_status(project_root: Path, args) -> None:
    """Show cache status."""
    config, db = _get_config_and_db(project_root)

    if not config.cache_root.exists():
        print("No cache found. Run 'context-cache init' first.")
        return

    total = db.count_files()
    by_category = db.count_by_category()
    by_lang = _count_languages(db)

    print(f"\n{'='*50}")
    print(f"Cache Status - {config.get('projectName')}")
    print(f"{'='*50}")
    print(f"Location:      {config.cache_root}")
    print(f"Total files:   {total}")
    print(f"DB size:       {format_size(os.path.getsize(config.db_path) if config.db_path.exists() else 0)}")

    print("\nBy category:")
    for cat, count in sorted(by_category.items(), key=lambda x: -x[1]):
        print(f"  {cat:12s} {count:5d}")

    print("\nBy language (top 10):")
    for lang, count in sorted(by_lang.items(), key=lambda x: -x[1])[:10]:
        print(f"  {lang:15s} {count:5d}")

    # Last scan
    history = db.get_scan_history(1)
    if history:
        last = history[0]
        print(f"\nLast scan:     {datetime.fromtimestamp(last['scan_time']).strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Reuse:         {(last.get('cache_reuse_pct') or 0):.1f}%")

    # Graph status
    importer = GraphImporter(config, db)
    graph = importer.try_import()
    if graph:
        print(f"\nGraph:         {graph.get('nodes', 0)} nodes, {graph.get('edges', 0)} edges")
    else:
        print("\nGraph:         No project structure index found")


def cmd_summarize(project_root: Path, args) -> None:
    """Generate or update file summaries."""
    config, db = _get_config_and_db(project_root)

    print("Generating summaries...")

    records = db.connect().execute(
        "SELECT rel_path, file_hash, short_summary, detailed_summary FROM files WHERE is_deleted = 0"
    ).fetchall()
    processed = skipped = 0
    pending = []

    def flush():
        # Keep file reads and summarization outside the SQLite write lock.
        with db.transaction():
            for path, digest, summary in pending:
                current = db.get_file(path)
                if current is None or current["file_hash"] != digest or current["is_deleted"]:
                    raise RuntimeError(f"Cache changed while summarizing {path}")
                db.update_file_summaries(path, summary)
        pending.clear()

    for record in records:
        rel_path = record["rel_path"]
        relative = Path(rel_path)
        if relative.anchor or ".." in relative.parts:
            raise ValueError("Unsafe cached path")
        abs_path = project_root / relative
        if not abs_path.exists():
            db.mark_deleted(rel_path)
            skipped += 1
            continue
        if not args.force and record["short_summary"] and record["detailed_summary"]:
            skipped += 1
            continue
        if abs_path.is_symlink() or not abs_path.resolve().is_relative_to(project_root):
            raise ValueError("Cached path points outside the project or through a symlink")
        pending.append((rel_path, record["file_hash"], generate_summaries(abs_path, config)))
        processed += 1
        if len(pending) >= 64:
            flush()
        if args.verbose:
            print(f"  OK {rel_path}")
    if pending:
        flush()

    print(f"\nSummaries: {processed} generated, {skipped} skipped (unchanged)")


def cmd_pack(project_root: Path, args) -> None:
    """Build a context pack."""
    config, db = _get_config_and_db(project_root)

    if db.count_files() == 0:
        print("No files in cache. Run 'context-cache scan' first.")
        return

    builder = PackBuilder(config, db)
    result = builder.build(
        mode=args.task,
        query=args.query,
        max_tokens=args.max_tokens,
        auto_select=getattr(args, "auto_select", False),
        output_format=args.format,
        include_snippets=args.include_snippets,
        compact=getattr(args, "compact", False),
        stable_selection=getattr(args, "stable_selection", False),
        focus=getattr(args, "focus", ""),
        graph_ready=getattr(args, "graph_ready", False),
    )

    if builder.auto_targets:
        print(f"Automatic selection: {len(builder.auto_targets)} direct matches, "
              f"{result['file_count']} files, budget {result['budget_report']['budget']}")
    if getattr(args, "compression", None):
        from .compression import export
        scope = args.compression_scope or ("context" if args.command == "refresh" else "pack")
        mode, ack = args.compression, args.base_sha256
        if mode == "auto":
            if args.task in ("security", "debug") or args.focus:
                mode, ack = "safe", None
            else:
                mode = "incremental" if ack else "compact"
        item, path = export(builder, result, mode, scope, ack)
        effective = "compact" if mode == "incremental" and not item["delta"] else mode
        print(f"Transfer mode: {effective}")
        print(f"Transfer: {path}")
        print(f"Snapshot SHA256: {item['sha256']}")
        print("Transfer type:", "delta" if item["delta"] else "full")
        print(f"Transfer tokens ({scope}): {item['before']} -> {item['after']}",
              "cl100k_base" if builder.estimator.using_tiktoken else "estimated")
    print(f"Pack body reused: {builder.body_reused}")
    br = result["budget_report"]
    elapsed = result.get("elapsed_sec", 0)
    total_scanned = db.count_files()
    skipped = total_scanned - br["included_files"]

    # Determine token counting method
    using_tiktoken = br.get("using_tiktoken", False)
    token_method = "exact (tiktoken)" if using_tiktoken else "estimated (char-based)"

    cache_hits = br.get("cache_reuse_pct", 0)

    print(f"\n{'='*50}")
    print(f"  Context Pack: {result['name']}")
    print(f"{'='*50}")
    print()
    print(f"  Context Reduction:     {br['estimated_saving_pct']}%")
    print(f"  Files Scanned:         {total_scanned}")
    print(f"  Files Included:        {br['included_files']}")
    print(f"  Files Skipped:         {skipped}")
    print(f"  Cache Hits:            {cache_hits:.0f}%")
    print(f"  Pack Tokens:           {br['estimated_tokens']:,}  ({token_method})")
    print(f"  Selected Source Tokens:    {br.get('full_source_tokens', 0):,}")
    if br['estimated_saving_pct'] > 0:
        saved = br.get('full_source_tokens', 0) - br['estimated_tokens']
        print(f"  Estimated Saved:       {saved:,} tokens")
    print(f"  Token Budget:          {br['budget']:,}  {'(within budget)' if br['within_budget'] else '(EXCEEDED)'}")
    print(f"  Build Time:            {elapsed:.1f}s")
    print(f"\n  Output: {result['output_path']}")

    # Show skill outputs
    skill = result.get("skill_outputs", {})
    if skill:
        print("\n  Skill-ready outputs:")
        for name, path in skill.items():
            print(f"    {name}: {path}")

    # Show included file list in verbose
    if args.verbose:
        print(f"\n{'='*50}")
        print("  Selection estimates by file (before rendering)")
        print(f"{'='*50}")
        for item in br.get("file_breakdown", [])[:30]:
            print(f"  {item['path']} ({item['estimated_tokens']} tokens)")
        if len(br.get("file_breakdown", [])) > 30:
            print(f"  ... and {len(br['file_breakdown']) - 30} more")


def cmd_report(project_root: Path, args) -> None:
    """Generate reports."""
    config, db = _get_config_and_db(project_root)

    if db.count_files() == 0:
        print("No files in cache. Run 'context-cache scan' first.")
        return

    builder = ReportBuilder(config, db)
    report_types = ["cache", "tokens", "security"] if args.type == "all" else [args.type]

    for rtype in report_types:
        if rtype == "cache":
            content = builder.build_cache_report()
            path = builder.save_report("cache-report", content)
        elif rtype == "tokens":
            content = builder.build_token_report()
            path = builder.save_report("token-savings", content)
        elif rtype == "security":
            content = builder.build_security_report()
            path = builder.save_report("security-notes", content)

        print(f"OK {rtype} report: {path}")

    print(f"\nReports saved to: {config.reports_dir}")


def cmd_clean(project_root: Path, args) -> None:
    """Clean old cache data."""
    config, db = _get_config_and_db(project_root)

    deleted_count = db.count_deleted()

    if not args.dry_run:
        removed = db.clean_deleted()
        print(f"Cleaned: {removed} deleted records removed")
    else:
        print(f"Dry run: {deleted_count} deleted records would be removed")

    # Clean old packs
    packs_dir = config.packs_dir
    if packs_dir.exists():
        pack_files = list(packs_dir.glob("*.md")) + list(packs_dir.glob("*.json"))
        old = [p for p in pack_files if time.time() - p.stat().st_mtime > 30 * 86400]
        if not args.dry_run:
            for p in old:
                p.unlink()
            print(f"Cleaned: {len(old)} old context packs removed")
        else:
            print(f"Dry run: {len(old)} old context packs would be removed")


def cmd_verify(project_root: Path, args) -> int:
    """Verify cache integrity."""
    config, db = _get_config_and_db(project_root)

    print("Verifying cache integrity...")

    issues = []

    # Check database
    try:
        conn = db.connect()
        conn.execute("SELECT COUNT(*) FROM files")
    except Exception as e:
        issues.append(f"Database error: {e}")

    # Check files exist
    files = _get_all_cached_files(db)
    missing = 0
    hash_mismatch = 0

    for f in files:
        rel_path = f.get("rel_path", "")
        abs_path = project_root / rel_path

        if Path(rel_path).anchor or ".." in Path(rel_path).parts:
            issues.append("Unsafe cached path")
            continue
        if not abs_path.exists():
            missing += 1
            continue

        # Verify hash if stored
        stored_hash = f.get("file_hash")
        if stored_hash:
            try:
                _, _, current_hash = _read_stable_file(str(abs_path), project_root)
            except (OSError, RuntimeError, ValueError):
                issues.append(f"Cannot safely verify {rel_path}")
                continue
            if current_hash != stored_hash:
                hash_mismatch += 1

    if missing:
        issues.append(f"{missing} cached files no longer exist on disk")
    if hash_mismatch:
        issues.append(f"{hash_mismatch} files have hash mismatches (changed since last scan)")

    if issues:
        print(f"\nWARNING Found {len(issues)} issue(s):")
        for issue in issues:
            print(f"  - {issue}")
        print("\nRun 'context-cache update' to fix.")
    else:
        print("\nOK Cache is consistent.")
        print(f"  {len(files)} files, no issues detected.")

    return int(bool(issues))


def _get_all_cached_files(db: CacheDB) -> list[dict]:
    conn = db.connect()
    rows = conn.execute(
        "SELECT * FROM files WHERE is_deleted = 0"
    ).fetchall()
    return [dict(r) for r in rows]


def _count_languages(db: CacheDB) -> dict[str, int]:
    conn = db.connect()
    rows = conn.execute(
        "SELECT language, COUNT(*) as cnt FROM files WHERE is_deleted = 0 GROUP BY language ORDER BY cnt DESC"
    ).fetchall()
    return {r["language"]: r["cnt"] for r in rows}


if __name__ == "__main__":
    raise SystemExit(main())
