# Baseline record (kit v0.3.3): one row per week, before you change how you work

Record these numbers every week for 4 to 6 weeks before you start, then keep recording them. They are what you
compare against later. Save a copy as `baseline.md` (or a spreadsheet with the same columns). Team numbers only,
never per person.

**A partial baseline is fine.** If you can't record all four numbers, start with the review numbers:
`export-reviews` pulls six weeks of history from GitHub today. Record the rest from now on, and say which numbers
you had when you share results at https://duchateau.eu/plumbline/share-results/ (or plumbline@duchateau.eu).

## Definitions (the Guide uses the same text)
- **Lead time:** days from the moment work on an item starts to its first production release; record the median
  per week.
- **Change failure rate:** share of changes released that week that needed a fix, rollback or hotfix within 14 days.
- **Work waiting for review:** open, non-draft pull requests without a first review, counted at the same time each
  week; plus the median wait to first review from `export-reviews`.
- **Cost per result (optional):** team cost for the period divided by the number of cards whose number moved as
  predicted.

## How to get the review numbers (GitHub)
```
python tools/plumbline.py export-reviews --repo <owner>/<name> --out reviews.csv   # last 42 days, merged changes
python tools/plumbline.py baseline --history reviews.csv                         # median wait per week
gh pr list --state open --search "draft:false review:none" --json number --jq length   # waiting now
```
Run the last line at the same time each week (for example Monday 10:00). `baseline` measures merged changes only,
in working hours from "ready for review" to the first human review.

## Weekly record
| Week of | Lead time, median (days) | Changes released | Needed a fix, rollback or hotfix within 14 days | Change failure rate | Waiting for review (count, day and time) | Median wait to first review | Cost per result (optional) | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| YYYY-MM-DD | | | | | | | | |
| YYYY-MM-DD | | | | | | | | |
| YYYY-MM-DD | | | | | | | | |
| YYYY-MM-DD | | | | | | | | |
| YYYY-MM-DD | | | | | | | | |
| YYYY-MM-DD | | | | | | | | |

Fill in the change failure rate for a week 14 days after it ends, when every fix that counts has had time to happen.

## What we could not measure
| Number | Why not | What we use instead, or from when we record it |
| --- | --- | --- |
| | | |

## Where each number comes from
| Number | Source (tool, query or report) | Who records it |
| --- | --- | --- |
| Lead time | <e.g. ticket "in progress" date to the release that shipped it> | |
| Change failure rate | <e.g. incident tracker, hotfix label, reverted pull requests> | |
| Work waiting for review | `gh pr list` (above) and `baseline` | |
| Cost per result | <team cost from finance; cards from the evidence review> | |
