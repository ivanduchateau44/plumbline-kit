# Plumbline starter kit

Plumbline is a free, open way of working for software teams that use AI agents in delivery. It keeps human review
in step with how fast agents produce changes: a review budget, risk classes for changes, levels of agent autonomy
that are earned and lost, and outcome cards with a kill date. This repository holds the **starter kit**: the
config, templates and pull-request checks that set Plumbline up in a GitHub repository in about an hour.

**Status: Plumbline is new. No team has reported results yet.** The kit is unit-tested (116 tests) and was
live-tested on one private sandbox repository. Whether it helps your team is what your own
baseline will tell you, so measure before you change anything.

## Start here
1. Read the **Plumbline Guide**: <https://duchateau.eu/plumbline/guide/>. It has the rules and the reasons.
2. Follow the Start page: <https://duchateau.eu/plumbline/start/>.
3. Record a baseline for 4 to 6 weeks: [`kit/templates/baseline.md`](kit/templates/baseline.md).
4. Install the kit: copy the contents of [`kit/`](kit/) into the root of your repository and follow
   [`kit/README.md`](kit/README.md).

Needs Python 3.11 or newer. Standard library only, no installs.

## What is in this repository
| Path | What it is |
| --- | --- |
| `kit/` | The starter kit. Copy its contents into your own repository. |
| `kit/README.md` | Install steps, the weekly routine, and the known limits. |
| `CHANGELOG.md` | What changed in each version. |
| `.github/workflows/tests.yml` | Runs the kit's unit tests on this repository. The kit's own checks live in `kit/.github/` and don't run here. |

## Questions, problems and results
- **Questions and ideas:** [GitHub Discussions](../../discussions).
- **A bug in the kit:** open an issue with the bug template.
- **A security problem:** see [SECURITY.md](SECURITY.md). Please don't open a public issue.
- **Results from your team:** <https://duchateau.eu/plumbline/share-results/>. Results that didn't work out are
  just as useful. Only combined figures are ever published.

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).

## Licence
The kit is licensed under the [Apache License 2.0](LICENSE). The Plumbline Guide is licensed under
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). See [NOTICE](NOTICE).
