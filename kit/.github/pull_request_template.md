## Outcome card
Card: OC-

## What changes and why
<!-- Two or three sentences. Link the card for the full hypothesis. -->

## Who made it and who owns it (checked by pr-check)
Agent: <tool name, or none>
Owner: @<github login of the accountable human>

<!-- Hotfix only (label plumbline:hotfix): skips the review budget, never the review or the card.
Incident: <link to the incident in your incident tracker>
-->

## Risk class (set by pr-check from the paths; you can raise it, never lower it)
- Auto-checked (R0): plain docs text and brand-new tests only (automated gates)
- Reviewed (R1): normal change, steering files, cards, test settings, any edit to an existing test, user-facing snapshots (one human)
- Double-checked (R2): payments, auth, personal data, infrastructure, irreversible, tests and test settings for those, and the Plumbline rules themselves (two humans or a domain expert)

## Owner's explanation (agent-made Double-checked changes)
<!-- In your own words, at least 40 words: how does this change work, and what could go wrong?
     Write it yourself. It keeps the owner able to do this work without the agent. -->

## Experience check (user-facing changes)
- [ ] Not user-facing
- [ ] Seen by a designer or a named reviewer; accessibility checks pass

## AI pre-review findings
<!-- Paste the agent's pre-review. Resolve or dismiss EACH finding in writing. Pre-review is not approval. -->
- [ ] Every finding resolved or dismissed with a reason

## Decisions
<!-- At most 3 lines, only choices a reviewer would question:
Decision: <choice> — because <reason> — alternatives: <rejected options> -->

<!-- Only if over the size limit (Reviewed 400 lines, Double-checked 200 lines):
Size override: <reason this cannot be split>
-->
<!-- Only when using a killed or closed card for a fix to what it shipped:
Fix-of-shipped: <what is being fixed>
-->
