# Adaptive Hierarchical Decomposition

Use the broadest grouping that preserves differences that change an explanation, prediction or decision. Purpose selects the dimension. MECE checks whether a partition covers its scope without overlap. A valid partition can still be irrelevant.

This is the user's synthesis of established ideas. Its name and rubric have no separate validation here. Examples are illustrative.

## Decide at each parent

Use this during Q3–Q4 planning and again when evidence changes the answer. Keep a simple lookup flat. Preserve any requested structure.

1. **Objective.** What must the reader understand or do? Name the unit being grouped, such as questions, findings, accounts or transactions.
2. **Common parent.** What is the most specific useful description shared by those units? Treat shared attributes as context.
3. **Candidate dimensions.** Compare plausible ways the units differ. Consider a flat answer alongside the strongest alternatives.
4. **Material difference.** Choose the dimension that best changes the answer, action or evidence needed. Explain what the next best option hides. Prefer the simpler option on a tie.
5. **Integrity.** Use one dimension per sibling set. Check coverage against the parent, exclusive ownership where a partition is required, cohesion within groups and differentiation between them. Keep required but unanswered questions visible as gaps. Use tags or cross-references for overlapping perspectives. Never sum overlapping groups.
6. **Split, merge or stop.** Split only where a child changes the conclusion, action, forecast, or evidence test. Repeat these questions inside that child. Merge groups with equivalent implications and evidence needs. Stop when finer detail adds no decision value. Different branches may end at different depths.

For a consequential split, record one line in planning notes.

| Parent and objective | Unit and common ground | Candidate dimensions | Chosen dimension and reason | Coverage, overlap, cohesion and separation | Split, merge or stop |
|---|---|---|---|---|---|

Use the existing section contract. Put a path such as `Reuse / Conflicting evidence` in Section. Give each leaf its exact question and completion rule. Parents summarize their children. Avoid a second search or count for the parent. When regrouping, map previous paths to new paths, preserve claim IDs, source locators, dissent and unresolved gaps, and recheck affected completion rules.

## Same population, different decisions

For AI infrastructure customers the objective determines what to compare.

| Decision | Candidate primary dimension | Why it might change the action |
|---|---|---|
| Set go-to-market strategy | Buyer type | Different buyers may need different channels |
| Prioritize product investments | Workload requirements | Different workloads may need different capabilities |
| Design service offerings | Customer operating model | Responsibility for operations changes service scope |
| Set packaging and pricing | Customer need, then willingness to pay within a need | Value and price sensitivity may differ within a use case |
| Allocate sales capacity | Revenue potential, then buying complexity where material | Expected opportunity and effort affect staffing |

If every account has the same buyer type, keep it as context. If workloads differ but the same feature wins under every workload, stop before creating workload sections.

## Worked research decision

When should an agent reopen evidence before reusing a memory?

Author and publication date help trace sources. Neither identifies which check to perform. Group by the decision being made. For a decision about accuracy, distinguish stale facts from conflicting accounts only if they trigger different checks. For permission, distinguish disclosing a fact from acting on it. Stop at the audience check if splitting by role changes no permissions.

| Section | Exact question | Evidence required | Expected output | Completion rule |
|---|---|---|---|---|
| Accuracy / Currency | Has the fact changed since capture? | Dated source and later state | Retain or revise | Cite the change or record missing current evidence |
| Accuracy / Conflict | Do applicable accounts disagree? | Passages with matching scope | Resolve or flag | Explain the reconciliation or retain both positions |
| Permission / Disclosure | May the intended audience see the evidence? | Source scope and audience permissions | Share or withhold | Document permission or withhold pending review |
| Permission / Action | Does approval cover this specific action? | Approval record and proposed action | Proceed or ask | Match the action and scope or request a new decision |

A single note may trigger both accuracy checks. The partition here is of decision questions, not notes. Cite the same source ID wherever relevant. Count each upstream evidence family once per claim. For a separate question about how understanding evolved, lead with chronology and retain these checks as cross-references.

## Choose evaluation evidence to fit the task

For a taxonomy, inspect coverage and classification consistency. For strategy, ask which action or economic outcome changes. For prediction, compare held-out performance and use information gain only with a defined target. For clustering, check separation, cohesion and stability with suitable data. For comprehension or navigation, test recall, findability or task completion with users. Do not claim measured gains without observations.

Stopping subdivision and stopping research are separate decisions. A simple answer may need more evidence. A detailed taxonomy can still rest on a single source. Apply the [snowball stopping rule](seeded-snowball.md) separately.

Use [the convergence evaluator](convergence.md) to compare proposed partitions against a fixed categorical target, inspect local split advice and check evidence sufficiency separately.
