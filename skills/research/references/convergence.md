# Evaluate a partition and evidence convergence

Use this check after each round of a bounded evidence search with a defined decision target. The host retrieves sources, checks scope, codes evidence and chooses candidate splits. The CLI validates and scores those judgments locally. Keep the plan, frozen notes and receipts together outside the plugin, for example under the research library's evaluations directory. Receipts contain source identities and verbatim passages.

## Run

```bash
python3 research.py convergence --file round-1.json --out receipt-1.json
```

Without `--out`, stdout contains JSON. Existing receipts cannot be overwritten. A valid evaluation exits zero even when the evidence is incomplete. Read `decision` and `unresolved` before proceeding. Record the engine and plan hashes for comparisons.

Use a cumulative plan. Append each new round and any newly inspected notes, update assignments for those notes and write a new receipt. Retain the previous plan when changing claim definitions, scope, budget or target.

## Minimal plan

This example needs a real file digest and matching note before execution.

```json
{
  "version": 1,
  "objective": "Decide when to recheck a stored claim",
  "target": "Next check required",
  "window": 2,
  "min_families": 2,
  "round_budget": 5,
  "claims": {"C1": "The project changed its default."},
  "sources": {
    "S1": {
      "path": "inputs/change.md",
      "sha256": "replace with lowercase SHA-256 of the entire note",
      "identity": "https://example.org/change",
      "locator": "Changes",
      "target": "check currency",
      "family": "project-release",
      "basis": "Original release record",
      "links": {"C1": {"stance": "support", "quote": "The default changed."}}
    }
  },
  "rounds": [{"query": "project defaults", "inspected": ["S1"], "concepts": ["currency"], "access_gap": false}],
  "partitions": {"flat": ["S1"]},
  "baseline": "flat"
}
```

Use one frozen Markdown collection note per source. The frontmatter must have `workflow: collection` and a single `sources` entry with matching URL and locator. Copy the quote exactly from `## Raw`. Compute file hashes with `shasum -a 256`. Canonical URLs and file digests must be unique. Quote matching checks presence only. A reviewer must verify meaning, dates, conditions, source quality and applicability.

## Evidence rules

- Use stable IDs for claims, sources, concepts and upstream evidence families. Group derivatives under the same family. Use null for unknown independence. The basis explains the assignment. If independence differs across claims, evaluate those claims separately.
- Assign support, oppose or mention to each relevant claim. If no links apply, give an exclusion reason. Repeated mentions and unknown families cannot meet the corroboration threshold. Dissent takes precedence over counts. The tally does not change the plugin's source tiers or verify real-world performance.
- Include every required decision claim even where no evidence exists. Inspect the cited passages before extending a claim. For limited support, search outside the existing family. For opposition, investigate the disagreement. For no support, seek original observations. Preserve unresolved gaps when the budget expires.
- A quiet round requires a newly inspected relevant note, no new supporting or opposing family, no new concept, no access gap and all tracked claims corroborated. A fresh unknown-lineage supporting or opposing observation resets the window. Repeated-only, failed or empty retrieval cannot qualify.
- Continue while the decision is `continue`. Stop at `saturated_in_scope` only if the remaining section requirements are also met. Distinguish `budget_exhausted` and `access_incomplete` from saturation. An access gap anywhere in a plan prevents a saturation claim. Document its resolution before revising the plan.

## Partition checks

Each partition assigns all inspected source IDs to exactly one leaf. Compare like populations. A leaf is a nonempty array. An internal node has one dimension and two or more named children, for example `{"dimension":"risk","groups":{"currency":["S1"],"accuracy":["S2","S3"]}}`. Use the same target labels across candidates. Treat shared evidence as claim links. If an item has multiple roles, state how its primary role was chosen.

Each note has equal weight. Entropies use log base two and empirical proportions. H(G) measures group diversity. Balance divides by log2 of occupied group count. Effective groups equal 2 raised to H(G). Same-group probability sums squared shares for two independent draws with replacement. Singleton share counts items in one-item groups. A flat partition has undefined balance and gain ratio.

H(T|G) measures remaining uncertainty in target T. Gain equals H(T) minus H(T|G). Gain ratio divides gain by H(G). Variation of information adds the two conditional entropies. The distance from baseline compares partitions independent of their names. It measures change, not quality. Review local split advice against materiality, especially where high gain comes from singleton leaves.

The family holdout keeps the grouping fixed. For each note, omit its entire family and predict its target from the unique most frequent label among remaining known-family notes in its leaf. Abstain on ties or empty leaves. Unknown-family cases are unscored. This measures agreement under the supplied grouping. If labels or groupings were chosen after viewing the evidence, report that dependence. Test new decisions on unseen cases before claiming predictive improvement.
