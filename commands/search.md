---
description: Search the research library with safe FTS5/BM25 ranking and snippets
argument-hint: <query> [--tag X] [--topic Y] [--project Z] [--entries-only] [--compact] [--semantic | --recall | --any-term | --fts-query] [--workflow collection|synthesis|general] [-n 20]
allowed-tools: Bash
---

Search the research library. BM25-ranked across title, TL;DR, Notes, and Raw for canonical entries, plus linked external project markdown files registered through `/research:link-project`.

```bash
python3 "${RESEARCH_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT}}}/research.py" search $ARGUMENTS
```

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
