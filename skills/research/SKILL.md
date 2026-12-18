---
name: research
description: Use when the user asks to research, investigate, evaluate, compare options, expand an idea or expert tip into related guidance, optimize a research question, extract findings, synthesize, analyze CSV/databases, or save to the research library. Frames the request as meta-questions and MECE section contracts before sourcing. Sourced, verified, persisted to ~/dev/research/. Not for rendering an existing audit's findings as a visual HTML dashboard; use `audit-dashboard` instead. Not for a repo-grounded pre-build decision packet tied to an active build-loop run; use the build-loop plugin's own research skill for that.
---

# Research

## Workflow Detection

Honor explicit controls. Reuse a matching validated receipt. Otherwise replace
the example query and choose light for a reversible check, standard for a
comparison, deep for consequential releases. Choose lookup, compare, survey,
explain or collect. Use persist false only for inline work.

```bash
python3 "${RESEARCH_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT}}}/research.py" route --request '{"query":"Which prototype should we try first?","task_shape":"compare","methods":[],"approaches":[],"depth":"light","overrides":{"persist":false}}' --json
```

For specialized methods or validation errors see [routing](references/method-routing.md).
Resolve blockers first. Use [the full workflow](workflow.md) for standard/deep,
saved, multi-part, quantitative or specialized work, including approach selection,
snowballing, collection, ingestion and synthesis. Route financial work to
`financial-research`. Apply the evidence check below at every depth, then
follow the full workflow for delivery and persistence where applicable.
For a simple light inline answer load no more guides.

### Phase 1 — Frame

Decision card (internal) — what action, cost of error and observation could
change it? Never force distinct questions into one. Give each meta-question
a MECE section contract and a section heading if needed. Check scope, answer,
drivers, boundaries and confidence inside each theme. For complex framing see
[optimization](references/query-optimization.md), [grouping](references/adaptive-hierarchical-decomposition.md)
and [orchestration](references/deep-orchestration.md).

### Phase 2 — Check the decisive claim

Use the coding agent's local file, shell, and repository tools for local facts.
Keep private data local. For public HTML prefer Codex's on-device in-app Browser,
then its structured web search/open connector (`web__run`) or the host equivalent.
Never construct or evaluate a hand-written wrapper around connectors. On schema
error retry the smallest valid request once, then use a known official page.

Start with the closest original source. For a light check use one or two
sources and stop when a plausible objection cannot change the next action.
Run the following once on the pivotal claim before recommending action.
Supply independently extracted labels for the claim and what the passage
actually covers, using identical terms only for equivalent concepts.
Use null for missing evidence and set stance to supports, contradicts or unclear.

```bash
python3 "${RESEARCH_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-${CODEX_PLUGIN_ROOT}}}/research.py" relevance --request '{"claim":{"context":"mobile","intervention":"draw vs type","outcome":"completion"},"source":{"context":"mobile","intervention":"vendor A vs B","outcome":"completion"},"reference":"survey table 1","finding":"Completion differs by provider","stance":"supports"}'
```

A direct match checks scope only. Verify credibility and causality separately.
For indirect or unknown evidence seek the exact comparison within budget or
narrow the claim. Surface contradictions. Never infer success from a proxy.
Cite the original URL beside the finding and flag inaccessible evidence.

### Deliver

Lead with the decision. Name a small implementation check with expected behavior
for success, failure and ambiguous input. State what would reverse the decision.
Keep within the requested length including links. Avoid repeating the plan.
