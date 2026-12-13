# OC-___ <short name>

Save as `cards/OC-___.md`. pr-check opens this file: it must exist, have Status active, be inside its kill date,
and have at most one extension. Card edits are human-reviewed but never blocked by a full queue.

| Field | Value |
| --- | --- |
| Status | active |
| Hypothesis | We believe that **[change]** for **[users]** will cause **[effect]**. |
| Metric | <one number, and where it is measured> |
| Baseline | <value today, with date> |
| Target | <value that counts as success> |
| Guardrails | <up to 2 numbers that must not get worse: support contacts, later drop-off, satisfaction, accessibility> |
| Sample per week | <users or events per week that reach the metric> |
| Smallest effect we can read | <minimum detectable effect at the readable date, or "qualitative: N user contacts"> |
| Readable date | <YYYY-MM-DD: the first date the data can answer the question> |
| Appetite | <max people-weeks> + <max AI/compute spend in EUR> |
| AI spend cap (EUR) | <number; `plumbline spend` alerts at 80%> |
| Kill criterion | <result at the readable date that stops the work> |
| Kill date | <YYYY-MM-DD> |
| Extensions | 0 |
| Design record | <link to the decision record, required before the first Double-checked change on this card> |
| Risk class | Auto-checked / Reviewed / Double-checked (highest expected) |
| Outcome owner | <name> |
| Kill criterion checked by | <a peer outcome owner, or the flow lead when the team has only one outcome owner, before work starts> |

## Evidence log (newest first)
| Date | Evidence | Source | Effect on the card |
| --- | --- | --- | --- |
| YYYY-MM-DD | <user contact, test result, metric reading> | <interview, analytics, A/B test> | keep / pivot / kill / none |

## Decisions
| Date | Decision | Why |
| --- | --- | --- |
| | | |

Rules:
- Every change references this card's ID. Agent-made changes always do, even docs and tests.
- A metric-based kill waits for the readable date. A pivot backed by evidence can happen any week.
- One extension of the kill date at most (raise Extensions to 1), with the reason under Decisions.
- If the sample is too small to read the smallest effect you care about, say so here and use qualitative evidence.
