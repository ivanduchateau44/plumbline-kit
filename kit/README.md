# Plumbline starter kit (v0.3.3)

Sets up Plumbline's practices, agent autonomy levels and a hotfix lane in a repository in about an hour.
Machines check what they can, and people run the rest with templates. The rules themselves are in the **Plumbline Guide**.

Plain names are used everywhere except in config files, where the short codes stay:

| Plain name | Code in config | Meaning |
| --- | --- | --- |
| Auto-checked | `R0` | automated gates only: plain docs text and brand-new tests |
| Reviewed | `R1` | one human approves |
| Double-checked | `R2` | two humans, or one named domain expert |
| Suggest | `L0` | the agent proposes, a human writes |
| Draft | `L1` | the agent drafts, a human reviews before merge |
| Self-merge with spot checks | `L2` | humans review a random sample |
| Autonomous | `L3` | portfolio-approved, quarterly audit (the kit does not run this level) |

| Practice | How the kit implements it |
| --- | --- |
| Review budget | `budget`: mean throughput, floor 2 with 2+ reviewers, moves at most 1 a week, waits in working hours |
| Risk classes | Path rules in `plumbline.toml` (case-insensitive), from the default branch; renames take the old path's class; any edit to an existing test is Reviewed; labels raise only |
| Budget-full work | `pr-check` fails non-draft changes over the cap, in order of when each became ready; `AGENTS.md` sends agents to queue-shrinking work |
| Approvals | `approvals`: Reviewed 1 human, Double-checked 2 (or 1 domain expert), agent work at Suggest or Draft 1, sampled spot checks 1, hotfix 1 from on-call; only on the latest commit; bot accounts, logins in `[autonomy].bots` and the author never count |
| AI pre-review | Finding format in `AGENTS.md`; resolution checklist in the PR template |
| Rubber-stamp detection | `rubber-stamp`: team totals by default; `--re-review` lists flagged Double-checked changes for the review pool |
| Outcome card | `cards/OC-*.md`; `pr-check` opens the card: must exist, have a known status, be inside its kill date, max one extension |
| Enabling and discovery cards | `templates/outcome-card-enabling.md` (with exit criteria) and `templates/outcome-card-discovery.md` |
| Discovery minimum | Evidence log in the cards; contact minimum scales with appetite in the evidence review |
| Context pack | `context/` (four files plus `context.toml` with owners); steering files for every common agent tool are Reviewed |
| Context freshness | `freshness`: a confirmation counts only with a real note of what was checked, never a future date |
| Small batches | `pr-check` size limits per class; nothing is excluded inside Double-checked paths |
| Evidence review | `templates/evidence-review.md`, with a weekly team-process slot and a retrospective rhythm |
| Agent autonomy | `autonomy.toml` per class of work (Double-checked); each recorded breach costs a level at once; secret-keyed spot-check sampling; `autonomy` report per class |
| Skills | hands-on share per class in `autonomy`; owner's explanation on agent-made Double-checked changes |
| Hotfix lane | label `plumbline:hotfix` plus an `Incident:` link to your tracker: skips the budget, never review or card |
| AI spend | `spend` reads a usage CSV tagged by card and alerts at 80% of the card's cap |
| Forecast | `forecast`: 50% and 85% ranges of card flow time, never a commitment |
| Baseline | `templates/baseline.md`, one row per week; `baseline` gives the weekly median wait to first review |

## Before you start: a baseline
Record where you are now, so you can tell later whether anything changed: `templates/baseline.md` has the four
numbers and their definitions. Do it for 4 to 6 weeks before you change how you work. A partial baseline is fine:
start with the review numbers (`export-reviews` pulls six weeks of history, `baseline` turns it into weekly medians)
and write down what you could not measure.

## Install (GitHub)
1. Copy everything in this folder into the root of your repository, on the **default branch**. The checks run from
   there (see "How the checks stay out of reach" below).
2. Edit `plumbline.toml`: map your own paths to Auto-checked and Double-checked, set `[hotfix].incident_url_patterns`
   to your incident tracker and `[hotfix].on_call`, and check the size limits.
3. Set the owners in `[owners]` and run `python tools/plumbline.py codeowners` to write `.github/CODEOWNERS`.
4. Fill in `context/` (replace the `<...>` placeholders) and point your agent tools at `AGENTS.md`.
5. Create the labels and the sampling secret once:
   `for l in R0 R1 R2 hotfix; do gh label create "plumbline:$l"; done` and
   `gh secret set PLUMBLINE_SAMPLING_KEY --body "$(openssl rand -hex 32)"`.
6. Turn on branch protection or a ruleset: require the checks `check` and `approvals` and code-owner review.
7. **Public repository?** Since 2 Dec 2026 GitHub blocks `pull_request_target` on public repositories by default.
   Allow the `plumbline` workflow explicitly in an Actions event policy. Private repositories are not affected.
8. Put your active cards in `cards/` (template: `templates/outcome-card.md`) and fill in `templates/duties.md`.
   `examples/cards/OC-014.md` is a filled-in sample; it is not in `cards/`, so no change can cite it.
9. Set your first review cap yourself: write it as `current_cap` under `[budget]` in `plumbline.toml` (the kit ships
   6; change it). `pr-check` reads only `current_cap`. The `fallback_*` settings don't change the cap: they are the
   team estimate `budget` uses to suggest a cap until 10 working days of history exist. From week 3 (or at once, if
   `export-reviews` already gives you history), run `budget` weekly and copy its suggestion into `current_cap`.
   That weekly edit changes `plumbline.toml`, so it is Double-checked: it uses no review budget, but it needs the
   approvals its class requires (two people, or one domain expert) before it merges.

Needs Python 3.11 or newer. Standard library only, no installs.

## How the checks resist tampering
- The workflow runs on `pull_request_target`. GitHub then takes the workflow file, and the commit it checks out, from
  the **default branch**, so a pull request can't change the check that runs on it. The workflow never checks out or runs code from
  the pull request; `collect` reads the pull request through the GitHub API as data.
- `collect` reads the full file list page by page and fails the check if it doesn't match GitHub's changed-file
  count, or if the diff can't be read. It fails closed.
- The checker, config, workflows, CODEOWNERS and `autonomy.toml` are Double-checked.
- `plumbline-review.yml` re-runs the checks when a review is submitted or dismissed. It can only ask for a re-run.

## Weekly routine (evidence review)
```
python tools/plumbline.py export-reviews --repo <owner>/<name> --out reviews.csv   # GitHub only, needs gh
python tools/plumbline.py budget --history reviews.csv
python tools/plumbline.py rubber-stamp --history reviews.csv
python tools/plumbline.py freshness
python tools/plumbline.py autonomy --history reviews.csv
python tools/plumbline.py baseline --history reviews.csv   # weekly median wait to first review, for the baseline
```
`reviews.csv` columns: `pr,risk_class,ready_at,first_review_at,approved_at,lines_changed,review_comments,made_by,card,autonomy_class`
(`made_by` is `agent` or `human`, never a name; timestamps in ISO 8601). On GitHub, `export-reviews` writes it for you
from merged pull requests (default: the last 42 days). Reviews from bot accounts (GitHub bots and the logins in
`[autonomy].bots`) and from the author never count as a review or approval; the kit can't tell when an AI acts
through a person's own account. A Double-checked change counts as approved at its second human approval.
`examples/reviews.csv` has illustrative data from October 2026: add `--today 2026-10-30` to `budget` to try it.

## Not on GitHub?
The checks read plain JSON and CSV. For GitLab, Azure DevOps or Bitbucket, export the same fields and call
`pr-check` and `approvals` from your pipeline, from a protected branch. GitHub-specific parts: the workflows,
`collect`, `export-reviews` (reads GitHub's API through `gh`) and `codeowners` (writes GitHub's CODEOWNERS file).
Elsewhere you write `reviews.csv` and the code-owner rules yourself.

## Tests
`python -m unittest discover -s tests` (116 tests). The tests read the frozen config in `tests/fixtures/` and the
sample data in `examples/`, never your live `plumbline.toml`, `autonomy.toml` or `cards/`, so they keep passing after
you map your own paths. Keep `tests/fixtures/` and `examples/` as they are.

## Test-weakening patterns
A brand-new test file is Auto-checked unless an added line matches `[tests].weakening_patterns` in `plumbline.toml`;
then it is Reviewed. Any edit to an existing test is Reviewed anyway. The list is a fixed set of regular expressions
(case-insensitive, one line at a time), not a guarantee. Add your own patterns there.

Caught (v0.3.3):
- Skipping or disabling: `pytest.mark.skip`, `pytest.skip`, `importorskip`, `xfail`, `unittest.skip` (and `skipIf`,
  `skipUnless`), a `@skip...` decorator, `self.skipTest`, `expectedFailure`, `.skip(` (`it.skip`, `test.skip`,
  `describe.skip`), `.skipIf(`, `skip =`, `@Disabled`, `@Ignore`.
- Focusing (only these tests run): `it.only`, `test.only`, `describe.only` (also `context`/`suite` and chains such
  as `test.concurrent.only`), `fit(`, `fdescribe(`, `xit(`, `xdescribe(`, `xtest(`, `xcontext(`.
- Ending the run early: `pytest.exit(`, `os._exit(`, `sys.exit(`, `raise SystemExit`, `process.exit(`.
- Assertions that can't fail or tests that never run: `assert True`, `assert 1`, `or True`, `if False`, an empty
  `parametrize` list.
- Mocks and patches that replace real code: `mock.patch` (also `.object`, `.dict`), `@patch`, `patch(`/`patch.object(`
  called directly, `mocker.patch`, `monkeypatch.setattr`, `setattr(`, `jest.mock`, `jest.doMock`, `vi.mock`,
  `vi.doMock`, `sys.modules`, `Object.defineProperty(`.
- Imported or renamed skips and exits (v0.3.3): a line starting with `skip(` or `pending` (pytest after
  `from pytest import skip`, RSpec), any `_exit` (also `from os import _exit as e`), `from pytest|unittest|os|sys
  import` of a skip, `xfail`, `exit` or `SkipTest`, and JUnit `assumeTrue(`/`assumeFalse(`/`assumeThat(`.
- Monkeypatching by attribute assignment, kept narrow: an assignment to a dotted name at the start of a line
  (module level, e.g. `payments.charge = fake`; `module.exports =` is allowed); an assignment of a `lambda`, `Mock`,
  `MagicMock`, `AsyncMock`, `create_autospec`, `mock.`, `jest.fn`, `vi.fn` or `sinon.` value to a dotted name anywhere
  (`self.x = Mock()` and `this.x = ...` are allowed); any assignment to an attribute of `Date`, `Math`, `JSON`,
  `console`, `global`, `globalThis`, `Promise`, `time`, `datetime`, `random`, `sys` or `os`.

Known to be missed:
- An indented assignment of a plain value or a named function to another module's attribute inside a test
  (`settings.DEBUG = True`, `charge.capture = fake_capture`), and assignments through `self.`/`this.` one level deep.
- Changes through subscripts or other APIs: `os.environ[...] = ...`, `sys.argv[...] = ...`, `importlib.reload`,
  `jest.spyOn(...).mockImplementation(...)`, `vi.spyOn`, `sinon.stub(...)` without an assignment.
- Ending the run in other ways: bare `exit()` or `quit()`, `os.kill`, `atexit` hooks.
- Anything in a file outside `[tests].paths` (default `tests/**`, `test_*.py`, `*_test.py`, `*.test.*`, `*.spec.*`,
  `conftest.py`); add `test/**`, `__tests__/**`, `spec/**` or `src/test/**` if your tests live there.
- Obfuscated code: building the names from strings, `getattr`/`__import__` tricks, or splitting a call over lines.
- An early `return` before the asserts, and a call through a renamed name whose import line isn't on the list
  (`from mylib import skip_all as s`).
False positives cost review time only: a new test with a bare `fit(...)` call, or `sys.exit(main())` at the end of
the file, is Reviewed.

## Known limits (v0.3.3)
- **Live tests:** v0.3.1 was live-tested on 13 Dec 2026 on a private sandbox repository. On 14 Dec 2026 the v0.3.2
  checker ran against 10 live pull requests from that sandbox, with the data collected through the GitHub API as the
  workflow does (all results as expected), but outside GitHub Actions. The v0.3.3 changes are covered by unit tests.
- **Approvals by a second person are not yet live-tested.** GitHub doesn't let authors approve their own pull
  requests, and the sandbox has one user. The approval logic is covered by unit tests; check it in your first week.
- The owner's explanation is checked for length only. An agent can write it; it is a habit prompt, not proof.
- Rubber-stamp detection uses wall time, so a reviewer who waits before approving is not flagged.
- Not built yet: CI running the Double-checked test suite when its dependencies change, mutation testing, an automatic
  check that a design record exists, a weekly minimum of spot checks. People check these with the templates.
- Dependencies of Double-checked code must be listed by hand; the kit does not read call graphs.
- A brand-new test file is checked against a fixed pattern list only. It can still switch tests off in ways the list
  misses (see "Test-weakening patterns" above).
- Splitting one large change into several just under the limit is not detected.
- New tests that patch real code in one of the listed ways (`mock.patch`, `@patch`, `mocker.patch`,
  `monkeypatch.setattr`, `jest.mock`, `vi.mock` and the others above) are Reviewed, not Auto-checked. That costs some
  review time on purpose. Creating a mock object alone (`Mock()`, `jest.fn()`) does not make a test Reviewed.
- Reviews from bot accounts and the logins in `[autonomy].bots` never count. The kit can't tell when an AI acts
  through a person's own account.
- `spend` assumes your AI provider's billing can be tagged by card ID.
- Branch protection on private repositories needs a paid GitHub plan. Without it the checks run but don't block.
- CODEOWNERS matching is case-sensitive; the risk class is not, so the approvals check still catches `src/Payments/`.
- A class label, once set, counts as a raise. Nothing lowers a class automatically, except a change that only
  records breaches in `autonomy.toml`: that one is Reviewed.
- Wall-time review speed overstates real reading time, so rubber-stamp detection under-flags rather than over-flags.

## Changes
See `CHANGELOG.md` in the kit repository for what changed in each version.

Licence: Apache 2.0 (kit). The Guide is CC BY-SA 4.0.
