# Sabine Context Cache

Create local SQLite snapshots, summaries and focused context packs for a project. Requires Python 3.11 or later and pathspec. Works independently or with [Sabine Project Indexer](https://github.com/SmokerGreenOG/sabine-project-indexer).

## Quick start

Download the wheel from [Releases](https://github.com/SmokerGreenOG/sabine-context-cache/releases) and install it in a virtual environment. From a source checkout, use `python -m pip install .` instead.

```sh
python -m pip install project_context_cache_manager-1.1.1-py3-none-any.whl
context-cache init
context-cache scan
context-cache summarize
context-cache pack --query "scan cache" --max-tokens 3000
context-cache verify
```

Run these commands from the project root. After edits, run `update` followed by `summarize`, `pack` and `verify`. Refresh the optional structure index first. Start reading at `.context-cache/skill-output/READ_FIRST.md`. Token counts are estimates unless a tokenizer is installed. They do not measure billed usage.

Review ignore rules and project configuration before scanning. Keep `.context-cache/` private. Summaries and snippets may contain sensitive text. Verification checks cached paths and stored hashes. Run an update to discover new files.

## Changes in 1.1.1

* Keep existing summaries on scans when file hashes match.
* Commit file records and change history together. Reject incomplete scans and roll back interrupted transactions.
* Handle metadata-only rows and ambiguous rename candidates correctly.
* Return a nonzero verification status for inconsistencies and remove the dependency on a separate local diagnostics module.

## Development

Install pytest and run `python -m pytest`. The project is MIT licensed.
