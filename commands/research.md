---
description: Run the full research flow on a topic — frame, source, execute, synthesize, deliver, persist to ~/dev/research/
argument-hint: <topic-or-question>
allowed-tools: Bash, WebSearch, WebFetch, Read, Write
---

Research `$ARGUMENTS` using this plugin's `skills/research/SKILL.md`.
If no topic was supplied, ask for the question first.

For a bounded inline decision without persistence, follow the skill directly. Otherwise obtain the initial route:

```bash
python3 "${RESEARCH_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT}}}/research.py" route --query "$ARGUMENTS" --json
```

Load and follow `skills/research/SKILL.md`, reusing this receipt. It owns routing,
conditional references, and the research phases. If the host does not auto-load
skills, read that file directly from the resolved plugin root and execute it.

If the skill file is unavailable, use the receipt's depth and independent source,
computation, execution and persistence controls for a bounded cited answer.
Use local coding tools first for repository evidence; on Codex use the on-device Browser, with the structured `web__run` search/open connector as backup. Retry
one minimal valid connector request after an invocation error; never build an ad-hoc connector wrapper.
State evidence gaps and validate any computed numbers. Save reusable findings
only when persistence is enabled, through `research.py save --file <draft>`.
