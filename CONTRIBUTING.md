# Contributing

Thanks for helping. Plumbline gets better when teams tell us what didn't fit.

## The most useful contributions
1. **Results from your team**, good or bad, with your baseline: <https://duchateau.eu/plumbline/share-results/>.
2. **Ways around a check.** If you find a way to merge a change the kit should have stopped, see
   [SECURITY.md](SECURITY.md) when it is a real bypass, or open an issue when it is a known limit that bites.
3. **Bug reports** with the command you ran, what you expected and what happened.
4. **Questions** in [Discussions](../../discussions). If something in the Guide or the kit was unclear, that is
   worth a post too.

## Pull requests
- Open an issue or discussion first for anything larger than a small fix, so we can agree on the direction.
- Keep changes small and focused, one topic per pull request.
- The kit uses the Python standard library only. Please don't add dependencies.
- Run the tests before you open the pull request:
  `cd kit && python -m unittest discover -s tests`
- Add or update tests for any change to `kit/tools/plumbline.py`. Don't change `kit/tests/fixtures/` or
  `kit/examples/` unless the change is about them.
- Write in plain English. Use the plain names (Reviewed, Double-checked, Draft, ...) in text; the short codes
  (`R1`, `R2`, `L1`, ...) belong in config only.
- Update `CHANGELOG.md` under "Unreleased".

By contributing you agree that your contribution is licensed under the Apache License 2.0, like the rest of the kit.

## Response times
This is maintained by one person alongside other work. Expect a reply within a week. Thanks for your patience.
