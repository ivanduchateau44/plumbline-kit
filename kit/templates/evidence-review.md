# Evidence review — week of YYYY-MM-DD (30 minutes, 40 with more than 6 active cards)

Facilitator: flow lead. Output: one decision-log line per card.

## 1. Cards (10 min)
| Card | Metric now vs baseline | Guardrails OK? | Readable yet? | AI spend vs cap | Decision (keep / pivot / kill / wait) |
| --- | --- | --- | --- | --- | --- |
| OC- | | | | | |

- Metric kills wait for the card's readable date. A pivot backed by evidence can happen any week.
- Past the readable date with no movement = kill candidate.
- Discovery cards: report findings here, apart from the kill-or-pivot count.
- More than 6 active cards per outcome owner: stop starting, finish or kill first.

## 2. Learning (8 min)
- User contacts this week (minimum scales with appetite: at least 1 per team, 2 for cards over 4 people-weeks): <number>, logged on cards: <ids>
- Contact types (a data review alone does not count): <interview, usability test, field visit, support shadowing>
- Anything for the context pack (CONSTITUTION, GLOSSARY, PITFALLS)?

## 3. System health (7 min)
Run before the meeting:
```
python tools/plumbline.py export-reviews --repo <owner>/<name> --out reviews.csv
python tools/plumbline.py budget --history reviews.csv
python tools/plumbline.py rubber-stamp --history reviews.csv          # team totals only
python tools/plumbline.py freshness
python tools/plumbline.py autonomy --history reviews.csv
python tools/plumbline.py spend --usage ai-usage.csv
```
| Signal | This week | Target | OK? |
| --- | --- | --- | --- |
| Budget cap (recalculated, moves at most 1) | | from `budget` | |
| 85th-percentile wait before review (working hours) | | at most 8 | |
| Rubber-stamp flags (team share) | | under 5% | |
| Double-checked re-review queue (handled by the review pool, not here) | | empty | |
| Stale context files | | at most 20% | |
| Size-limit overrides | | 0 ideally | |
| Hotfix share of merged changes | | at most 10% | |
| Autonomy: classes demoted / ready for promotion | | | |
| Skills: classes flagged SKILL CHECK (hands-on share under 10%) | | none | |
| Sustainability pulse (only if 5+ answers, trend only) | | no drop 2 weeks running | |

## 4. Team process (3 min, every week) and retrospective (45 min, every 2 to 4 weeks)
- One thing to change in how we work this week:
- Retrospective due? It also asks: does each Plumbline practice still earn its place (principle 6)?

## 5. Record (2 min)
- Decisions per card:
- Changes to defaults (with reason), copied to context/DECISIONS.md:
- New `current_cap` in plumbline.toml (a cap-only pull request uses no budget):
