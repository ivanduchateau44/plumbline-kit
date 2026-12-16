# Changelog

Plumbline starter kit. Dates are when a version was finished. Version numbers follow `tools/plumbline.py --version`.

## Changes in v0.3.3 (16 Dec 2026, from the known-limits test run of 14 Dec)
- **New test files that switch tests off are caught in more cases.** The pattern list now also catches `skip(...)`
  imported straight from pytest, `os._exit` imported under another name, `from pytest|unittest|os|sys import` of a
  skip or exit, JUnit `assumeTrue`/`assumeFalse`/`assumeThat`, and RSpec `pending` and `skip`.
- **The note on a new discovery card** now says a human checks the learning goal and kill date, not the hypothesis.
- **Known limits:** an early `return` before the asserts is still not caught, and is listed. The live-test note says
  what was tested on 14 Dec and how.
- **Upgrade from v0.3.2:** replace `tools/plumbline.py` and the `weakening_patterns` list in `plumbline.toml`. No
  other config changes. 116 tests.

## Unreleased (repository layout for public release)
- The kit now lives in `kit/`. The repository root holds the project files (README, licence, contributing, security,
  code of conduct) and a test workflow, so the kit's own pull-request checks don't run on this repository.
- Kit README: change history moved here; the tamper-resistance section reworded without absolute claims.
- No change to the checker, the config or the tests.

## Changes in v0.3.2 (13 Dec 2026, from a review round)
- **New test files that can switch tests off are caught more often.** The pattern list now also catches `skipTest`,
  `expectedFailure`, `pytest.exit`, `os._exit`, `sys.exit`, `@patch`, `mocker.patch`, `jest.mock`, `vi.mock`,
  `test.only`, `fit`, `xit` and similar, and monkeypatching by attribute assignment. See "Test-weakening patterns"
  for what is caught and what is still missed.
- **Bots listed in `[autonomy].bots` no longer count as people.** Their approvals and reviews don't count, and
  `export-reviews` ignores them. Before, only GitHub bot accounts were left out.
- **The kit's own tests no longer read your `plumbline.toml`.** They use a fixed copy in `tests/fixtures/`, so they
  still pass after you map your own paths.
- **Baseline record:** new `templates/baseline.md` with four defined numbers, and a `baseline` command that gives
  the weekly median wait to first review from `reviews.csv`.
- **Discovery cards pass the new-card check.** A new card with a `Learning goal` row needs a learning goal and a
  kill date instead of a hypothesis and kill criterion.
- **Smaller fixes:** `--help` no longer crashes; `--version` shows the kit version; the sample card OC-014 moved to
  `examples/cards/`, so it is no longer a live card; the README explains how to set the first review cap and what
  approvals the weekly cap edit needs, names all GitHub-only parts, and has the correct licence.

## Changes in v0.3.1 (13 Dec 2026, from an adversarial review)
Renames applied: plain names above, "review budget" (was verification budget), "flow lead" (was steward), no practice
numbers, "hypothesis" (never "bet"). The config keeps the codes.
- **Critical, tests weakened (fixed):** any change to an existing test file is Reviewed; renames take the class of the
  old path; test settings (conftest, pytest.ini, pyproject, tox, jest/vitest/playwright configs, fixtures) are Reviewed;
  a `conftest.py` above a Double-checked test folder is Double-checked; test code or settings naming a Double-checked
  domain, or settings that change which tests run, are Double-checked; more weakening patterns, including mocks.
- **Critical, PR-template placeholders (fixed in v0.3, extended):** HTML comments are stripped and `<...>` values
  never count for `Size override`, `Fix-of-shipped`, `Incident` or `Agent`.
- **Workflow could be edited by the PR (fixed):** `pull_request_target`, default-branch checkout, API data only.
- **Hotfix lane (fixed):** incident links must match your tracker; on-call approval; hotfixes count in the queue;
  `OC-HOTFIX` fails after 8 working hours.
- **Hiding from the queue (fixed):** the `weight0` label exemption is gone; other changes are weighed by their paths;
  the queue order is the time a change became ready.
- **Steering and executed files (fixed):** GEMINI.md, nested AGENTS.md, `.claude/`, `.github/agents/`, prompts and
  other agent files are Reviewed; only plain text under `docs/` is Auto-checked; code under `docs/` is Reviewed.
- **Risk-class dodges (fixed):** case-insensitive matching, payment and billing name variants, vendored code
  Double-checked, no size excludes inside Double-checked paths, CODEOWNERS generated from the rules.
- **Autonomy gaming (fixed):** `autonomy.toml` Double-checked; pr-check rejects removed breaches, a moved or
  backdated `since`, jumps of more than one level, promotion while breached or before 6 weeks, new classes above
  Draft. Each breach costs a level. Levels are enforced by the approvals check. Sampling uses a secret key.
- **File-list truncation (fixed):** `collect` paginates and compares with GitHub's count.
- **Medium findings fixed on the way:** the card ID counts only in the title or a `Card:` line; strict card fields;
  `Agent:` line on every change, cross-checked with AI commit trailers; the owner must be a person who can merge here;
  freshness notes must be real.
- **Skills (decided 13 Dec 2026):** `autonomy` shows each class's hands-on share and flags SKILL CHECK under 10%;
  agent-made Double-checked changes need an owner's explanation of at least 40 words.

## Earlier versions
v0.2.1 added `export-reviews`. v0.2.2 was live-tested on a private sandbox (one class label, Node 24 actions).
v0.3.1 was live-tested on 13 Dec 2026 on a private sandbox (pull requests, all as expected).
v0.3-draft applied a stress test from nine team roles (developer, tech lead, QA, designer, outcome owner, flow
lead, engineering manager, portfolio lead, AI coach).
