# Sabine Context Cache

Build a local reading pack and refresh it after source edits.

**First run** · Python 3.11+, pathspec installed by pip. From the source checkout in an activated environment run `python -m pip install .`. Then use the commands below in the [sample shop](https://github.com/SmokerGreenOG/SmokerGreenOG/blob/main/docs/WALKTHROUGH.md) or a fresh copy of a project you trust. PowerShell and POSIX shells use the same commands.

```sh
context-cache init
context-cache scan
context-cache summarize
context-cache pack --query total --max-tokens 1500
context-cache verify
```

The shop pack lists `Functions: total` under prices.py. After renaming the definition, run context-cache update, summarize and pack again. Read the newly generated pack because earlier versions can remain on disk.

Keep local reports and caches private. To report a problem, include your OS, tool version and a sanitized reproducer. Run the linked example after changing the integration. See [LICENSE](LICENSE) for terms.

[Choose a tool](https://github.com/SmokerGreenOG/SmokerGreenOG/blob/main/docs/ECOSYSTEM.md) · [Run the four-file example](https://github.com/SmokerGreenOG/SmokerGreenOG/blob/main/docs/WALKTHROUGH.md)

Create local SQLite snapshots, summaries and focused context packs for a project. Requires Python 3.11 or later and pathspec. Works independently or with [Sabine Project Indexer](https://github.com/SmokerGreenOG/sabine-project-indexer).

## Quick start

Download the wheel from [Releases](https://github.com/SmokerGreenOG/sabine-context-cache/releases) and install it in a virtual environment. From a source checkout, use `python -m pip install .` instead.

```sh
python -m pip install project_context_cache_manager-1.3.2-py3-none-any.whl
context-cache init
context-cache scan
context-cache summarize
context-cache pack --query "scan cache" --max-tokens 3000
context-cache verify
```

Run these commands from the project root. After edits, run `update` followed by `summarize`, `pack` and `verify`. Refresh the optional structure index first. Start reading at `.context-cache/skill-output/READ_FIRST.md`. Token counts are estimates unless a tokenizer is installed. They do not measure billed usage.

Review ignore rules and project configuration before scanning. Keep `.context-cache/` private. Summaries and snippets may contain sensitive text. Verification checks cached paths and stored hashes. Run an update to discover new files.

## Automatic Markdown selection in 1.3.1

Use `context-cache refresh --compact --compression auto --auto-select --query "invoice server"`.
For general and debug work, a short query can match a full path, basename,
stem, indexed cache symbol or multiple path components in any order.
An unresolved identifier also checks PIT symbols against cached file hashes.
Strong matches come first, followed by corresponding tests and direct graph
neighbors (up to 16 related files). Unresolved or broad queries with more
than eight top matches retain standard ranking. Use `--focus` for exact PIT
locations. Security reviews, other specialized modes and stable selection
keep their existing coverage.

With a strong match, the budget follows measured Markdown size plus 32 tokens
rounded up to a 128-token boundary, within the configured default ceiling.
An explicit `--max-tokens` overrides automatic sizing. If direct matches cannot
fit, the command fails instead of silently omitting them. The budget applies
to the pack only. Inspect the original reports for wider coverage.
The bundled launcher enables selection by default via `auto_compress=True`.
Use `--no-auto-select` to revert to ordinary ranking and sizing.

## Optional lossless transfers in 1.3.0

Run `context-cache refresh --compact --compression auto` to produce a separate
`.context-cache/skill-output/TRANSFER.txt`. Use this file in place of the reports
only after a successful command. Ordinary runs leave prior transfers untouched.
The existing `--compact` controls Markdown formatting. Transfer compression works
on the resulting reports and leaves all normal files and selection rules intact.

* `auto` selects safe for debug, security and focused symbol or path work.
  Otherwise it sends compact until an acknowledged base allows a smaller delta.
  Use `--base-sha256` only after receiving the previous snapshot in this context.
  The CLI keeps transfers opt-in. Integrations can call `main(argv, auto_compress=True)`
  for automatic Markdown transfers. Explicit mode flags take precedence.
* `safe` shortens repeated layouts while keeping paths literal.
* `compact` can additionally use an inline glossary. Expand each tilde plus
  one letter once. A leading > row inherits the stated language and category.
* `incremental` starts with a full compact snapshot. On later calls pass
  `--compression incremental --base-sha256 DIGEST` only if the receiver retains
  the exact previous snapshot identified by the printed SHA256. A missing,
  different or uneconomical base triggers a full transfer. After a context reset,
  omit the digest. A local file alone does not establish receiver state.

The default scope for `refresh` is read-first, PIT overview, graph, changed
context and pack, in that order. For `pack` it is the pack alone. Override with
`--compression-scope pack` or `--compression-scope context`. Refresh PIT first
when using existing reports. The pack budget does not cap all five reports.
A small or ambiguous input can grow due to framing. Counts refer to transfer
text only. They do not predict model caching, accuracy, quota or billing.

For exact access, preserve the returned snapshot per project and scope.
Read the message as UTF-8 with universal newlines. Use the digest from the
current successful command. After any error request a fresh full transfer.

```python
from context_cache.compression import restore

reports, snapshot = restore(message, previous=previous_snapshot,
                            expected_sha256=current_digest)
```

Version 1.3.2 also reads and writes P2 packs. They shorten known
Markdown layouts and label function, class and import counts with f, c and i.
D3 identifies unchanged snapshots or replaces one 1-based line. Unchanged
messages verify the prior SHA-256. A replacement verifies the SHA-256 of the
concatenated hexadecimal digests of the prior and reconstructed snapshots.
Upgrade the receiver before sending new formats. The current reader also
accepts P1 and D2. Use original Markdown with older receivers.

The first previous snapshot is None. A D2 message copies inclusive 1-based
line ranges from the prior snapshot and inserts literal lines. Keep local
SNAPSHOT.txt private. Never send it alongside a delta. Digests refer to LF
text, not Windows file bytes. For exact source edits verify against source.

## Changes in 1.2.0

With Project Intelligence Toolkit 1.3.0 installed in the same environment, run these from the project root.

~~~sh
context-cache refresh --compact --query client --max-tokens 12000
context-cache refresh --extended --focus src/main.py --compact
context-cache pack --focus handle_request --include-snippets --max-tokens 4000
~~~

* The optional refresh command runs indexing, initialization if needed, scanning, summary generation, independent hash verification and packing in one process. It passes matching digests in memory for this invocation only. File discovery and ignore rules remain separate. Existing standalone commands still work.
* The extended flag expands the PIT language set. It also initializes additional cache extensions for new configurations. Existing includeExtensions settings are respected. Review these settings before expecting extra languages in a pre-existing cache.
* Cached links distinguish local dependencies from reverse references. A refresh reconciles links from PIT and keeps links from other sources. Changes to file hashes invalidate stale matches.
* Focus accepts an exact project path or symbol label. Markdown prioritizes matching files and neighbors. Snippets are opt-in, limited to 15 lines and redacted on a best-effort basis. Check the original file. Static neighbors are hints about file dependencies, not proof of function calls.
* Compact Markdown groups consecutive identical warnings with a count. The local summary section can be reused when the complete displayed inputs match. Invalid cached sections are rebuilt. Live safety notices, change lists and totals are generated again. A failed verification stops refresh. Inspect errors before retrying and keep backups of the database.
* For comparisons use --stable-selection to exclude PIT links from ranking. It cannot be combined with --focus. Reported command timings exclude process startup. For end-to-end comparisons measure the entire command externally.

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
