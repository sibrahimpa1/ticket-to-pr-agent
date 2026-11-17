---
name: ticket-to-pr
description: Take one GitHub issue to a draft pull request with tests. Use when asked to fix, implement or pick up an issue or ticket.
---

# Ticket to draft PR

1. Read the issue twice. Write down every concrete case it names (values, inputs, edge cases).
2. Find the code with Grep and Read. Do not edit before you know where the behaviour lives.
3. Write the tests first, one per case from step 1. Run `pytest -q` and watch them fail.
4. Make the smallest change that turns them green. Run `pytest -q` again.
5. Hand the diff to the `reviewer` subagent. Fix what it finds.
6. Write the PR summary in two sentences: what changed and why. Open it as a draft.

Stop and hand the ticket to a person when:
- the change touches a protected path (CI, dependencies) or needs a secret;
- tests fail three times in a row;
- the issue is ambiguous and the two readings need different code.
