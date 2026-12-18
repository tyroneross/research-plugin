# Share one capture across authorized tasks

Use this when two or more independent tasks need overlapping material. A
single short answer usually needs neither a work plan nor multiple agents.

1. The coordinator lists the tasks, required passages and minimum capture
   times once. Search the library first. Offer only observations authorized
   for the intended audience, version, language and representation. Keep
   independent reviews and blinded benchmark arms isolated.
2. Put a JSON array in a private run folder. Keep original deep links in the
   locators. Use distinct scopes for different permissions, fragment-routed
   views, versions or formats. A scope is a grouping label, not an access check.

```json
[
  {"task":"navigation","url":"https://example.org/guide","scope":"public en v1","locator":"Keyboard","since":"2026-01-01T00:00:00Z"},
  {"task":"accessibility","url":"https://example.org/guide","scope":"public en v1","locator":"Focus","since":"2026-01-01T00:00:00Z"}
]
```

3. Run `python3 research.py source-plan --file requests.json`. To offer an
   existing capture, add both `"observation":"<ledger observation ID>"` and
   `"capture":"captures/keyboard.txt"` to the corresponding request. The
   relative file must resolve inside the plan directory and match the
   observation's absolute raw_ref. The planner reads the ledger without
   writing. It checks URL, locator, status, capture window and SHA-256.
   A missing or changed file goes back to collection. Invalid paths fail.
   Check that the retained text actually answers the question. A valid hash
   cannot establish currentness beyond the requested window or truth.
4. Route each collect group to its owner once with all requested locators.
   Independent owners can work in parallel when authorized. Bundle questions
   for the same page into a single read. Record each relevant excerpt once
   through source-record. Send consumers its observation ID, exact passage,
   scope and limitations. Use reuse records only for the named tasks. Retain
   explicit cross-run approvals in run-merge. Shared captures count once.
5. Use scripts for deduplication, arithmetic, checks and merging. Reserve
   model work for interpretation, contradictory evidence and unresolved
   decisions. Reopen only a missing, stale or disputed passage. The plan is
   not a worker launcher, persistent lock or completed research receipt.
