---
description: Search the research library with safe FTS5/BM25 ranking and snippets
argument-hint: <query> [--tag X] [--topic Y] [--project Z] [--entries-only] [--compact] [--context TEXT] [--timeline] [--repos-root DIR] [--evidence | --semantic | --recall | --any-term | --fts-query] [--workflow collection|synthesis|general] [-n 20]
allowed-tools: Bash
---

Search the research library. BM25-ranked across title, TL;DR, Notes, and Raw for canonical entries, plus linked external project markdown files registered through `/research:link-project`.

```bash
python3 "${RESEARCH_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT}}}/research.py" search $ARGUMENTS
```

For questions that depend on the evidence source, try `--evidence -n 3`.
Pass only in-scope inputs via `--repos-root DIR`, `--history-file PATH`
or `--runtime-file PATH`. Inspect `--json` for the selected routes, missing
sources and results. In this mode compact note rows show only type and slug.
Check routing against the request. A usage question requires measured records.
If a required source is missing, state the gap. A history match is a pointer
to a user request. A local branch comparison uses cached refs.

Default mode treats the query as plain text and safely quotes tokens before sending them to FTS5, so terms like `research-plugin` work without special escaping. Results include highlighted snippets.

Plain search requires every term. Try `--any-term` to broaden discovery while keeping quoted phrases intact. Use `--workflow collection` to search source notes separately from syntheses. This filter excludes linked external files without workflow metadata. Inspect the underlying passages before counting support.

Use `--fts-query` when you want raw FTS5 syntax: phrase `"chain of thought"`, boolean `cot AND reasoning`, prefix `agent*`, column filter `title: prompting`. Use `--entries-only` to exclude linked external files.

For a remembered concept or paraphrase, try `--semantic --compact -n 3`.
Return only match type, slug and title in compact mode. For six or more words, semantic search first checks for the whole phrase
in the filtered library. A match returns lexical excerpts directly. Otherwise
it favors titles covering all query terms and unique full-text matches while
retaining strong semantic neighbors.
Any quoted phrase keeps the whole query lexical. If the local MLX model is
unavailable or no vectors qualify, results come from `--recall`. Use lexical
search for exact identifiers and details deep in a document.

Keep the original wording, constraints and comparison target. For a follow-up
pass the relevant prior subject in `--context` with `--semantic`. The host
provides this text explicitly. Quoted queries stay lexical.

With `--semantic --timeline`, report the note creation date and verify each
event against the underlying evidence. A proposal, trial, deployment and
current operation require different proof. Label missing dates or usage evidence.

For an explicit cross-project request, use `--semantic --repos-root DIR` with
a scoped local project directory or its parent. Name the source app before
the destination when looking for reuse. Read matched files before claiming
a capability. Check target requirements, permissions, dependencies and gaps.
If the question asks for actual frequency or current status, check usage logs
or live state. An indexed note alone cannot answer it.

In the standard view present the top results with kind, slug, title, confidence, reviewed date, and snippet. Offer to `cat` the most promising entry if the user wants the full content.

For a natural-language question use `--recall` instead of plain mode. It removes
common question openings and still requires all remaining terms. Preserve quoted
phrases. If a concept has alternate names, search those separately and merge
by path. Identify additional matches as broader results. Never silently loosen
an exact constraint or infer absence from a lexical miss.

Prefer the matching section and path over repeating the title. Metadata-only
previews are context, not proof. Distinguish collection notes from synthesis.
Open the canonical passage before quoting, verify its source and preserve
qualifications, dates, competing evidence and superseded conclusions.
