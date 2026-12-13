# Security

The kit's checks run with access to your repository, so we take reports about them seriously.

## Reporting a problem
Please **don't** open a public issue. Use GitHub's private reporting instead:
**Security** tab of this repository > **Report a vulnerability**.

Worth reporting privately:
- a way for a pull request to change, skip or fool the checks that run on it;
- a way for the workflows to run code from a pull request, or leak a secret or token;
- a way to make a change count as approved without the approvals its class needs.

Known limits listed in [`kit/README.md`](kit/README.md) (for example, test-weakening patterns the list misses) are
not vulnerabilities. Open a normal issue for those.

## What happens next
You get a reply within a week. Once a fix is ready, it is released with a note in `CHANGELOG.md`, and you are
credited unless you prefer not to be.

## Supported versions
Only the latest version of the kit gets fixes.
