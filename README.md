# Sabine Context Cache

Create local SQLite snapshots, summaries and focused context packs for a project. Requires Python 3.11 or later and pathspec. Works independently or with [Sabine Project Indexer](https://github.com/SmokerGreenOG/sabine-project-indexer).

## Quick start

Download the wheel from [Releases](https://github.com/SmokerGreenOG/sabine-context-cache/releases) and install it in a virtual environment. From a source checkout, use `python -m pip install .` instead.

```sh
python -m pip install project_context_cache_manager-1.1.3-py3-none-any.whl
context-cache init
context-cache scan
context-cache summarize
context-cache pack --query "scan cache" --max-tokens 3000
context-cache verify
```

Run these commands from the project root. After edits, run `update` followed by `summarize`, `pack` and `verify`. Refresh the optional structure index first. Start reading at `.context-cache/skill-output/READ_FIRST.md`. Token counts are estimates unless a tokenizer is installed. They do not measure billed usage.

Review ignore rules and project configuration before scanning. Keep `.context-cache/` private. Summaries and snippets may contain sensitive text. Verification checks cached paths and stored hashes. Run an update to discover new files.

## Changes in 1.1.3

* Check each graph source against active paths before querying SQLite for its relationships.
* Test for required terms before applying risk patterns to the original text. Unregistered patterns always run.
* Compact generated Markdown labels, line counts and repeated guidance. When both forms are displayed, keep the full description in place of its 120-character prefix. The stored summaries and JSON fields remain available.

## Changes in 1.1.2

* Count the rendered Markdown, text or JSON payload. The CLI and READ_FIRST.md compare that payload with readable selected sources. With optional tiktoken installed, counts use cl100k_base on decoded text. Otherwise they use the configured character estimate.
* Reuse extracted symbols, batch summary writes and remove repeated fields from Markdown. The cache hit rate refers to the last scan.
* CHANGED_CONTEXT.md now previews large changes within 2,000 tokens using the active counter. It prioritizes deletions, matching paths and flagged files. For exhaustive comparisons, use CHANGED_CONTEXT_FULL.md. Both files describe the latest scan and are replaced individually.
* New ignore files exclude the standard generated PIT reports from source summaries. Graph import still runs. Existing ignore files stay unchanged. To opt in on an existing project, add these lines to `.contextcacheignore`.

```gitignore
/psi-out/.pit-cache/
/psi-out/graph.json
/psi-out/graph.html
/psi-out/GRAPH_REPORT.md
/psi-out/INCREMENTAL_REPORT.md
/psi-out/LLM_CONTEXT.md
```

* Existing SQLite caches remain compatible. Older stored pack estimates are historical and are not recalculated.

## Changes in 1.1.1

* Keep existing summaries on scans when file hashes match.
* Commit file records and change history together. Reject incomplete scans and roll back interrupted transactions.
* Handle metadata-only rows and ambiguous rename candidates correctly.
* Return a nonzero verification status for inconsistencies and remove the dependency on a separate local diagnostics module.

## Development

Install pytest and run `python -m pytest`. The project is MIT licensed.
