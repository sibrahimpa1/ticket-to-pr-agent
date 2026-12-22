# Round 2 audit: what Patchbay still lacks

Audit of the service, the API, the live demo and the one-command run, checked against the bar for a
production system: an API with a database, background jobs, roles, an audit log, adapters, evals and an admin view.
The checks:

- the tests, run with a fresh virtualenv and with a bare system Python;
- `python -m ticketpilot demo`;
- `docker compose up`;
- a read of every module and of the live page.

## The gaps, biggest first

1. **Main lives in a temp folder.**
   - The service keeps "main" as a temp copy of the sample repo and the merge list in memory.
   - After a restart, main is back to the original, so every open PR is checked against the wrong base.
   - The merge history is gone, and a merged fix silently disappears from the next check.
2. **An environment failure is blamed on the agent.**
   - With a Python that has no pytest, every run "fails its tests". Three tickets that should be solved show up as *missed*, and SC-101 to SC-103 look like the agent's fault.
   - Nothing tells a broken runner from a broken change, and nothing retries.
3. **Intake only knows the seven seeded issues.**
   - The webhook takes a made-up `{issue, label, delivery}` body, not GitHub's `issues.labeled` event, and is unsigned when no secret is set.
   - An issue that is not in `issues.json` returns 404, so a real repo's issues can't come in at all.
4. **Every labelled issue spends model budget, even when the result is obvious.**
   - SC-104 (a CI change) and SC-106 (a secret in `.env`) are bound to be handed off by policy, yet both still pay for a run to find that out.
   - Vague issues with no expected behaviour get the same treatment.
   - There is no check before the run and no per-issue cost estimate: the budget check uses one fixed `run_estimate`.
5. **Policy changes are blind.**
   - `policy.json` is edited by hand.
   - There is no version history, no preview of which tickets a change would flip, and no rollback.
   - A wider write path or a lower test limit goes live untested.
6. **Auth is a header anyone can set.**
   - `X-User: dana` makes anyone the tech lead.
   - There are no API keys and no rate limits.
   - `POST /api/worker/run` is open to every role.
7. **Settings take any value.** `PUT /api/settings/daily_budget {"value": "lots"}` is stored, and the next run crashes. There are no ranges and no types.
8. **No optimistic locking.**
   - Two reviewers can approve and merge on stale state.
   - The record store has versions, but approve, merge and take never check them.
9. **Lists without paging, search or exports.**
   - Runs, PRs, hand-offs and the audit log return everything.
   - Nothing filters by outcome or issue.
   - There is no CSV for the scorecard, runs or audit.
10. **Notifications go only to Slack.**
    - There are no outgoing webhooks for `pr.ready`, `handoff.opened` or `pr.merged`.
    - Nothing is signed for a receiver to check.
11. **One schema list instead of migrations.** `schema_version` is written once and never moves, so a new table can't ship safely.
12. **No worker.**
    - `docker compose up` starts only the API.
    - Jobs run only when someone calls `POST /api/worker/run`.
    - Deferred runs never wake up on their own.
13. **No weekly report.** The scorecard exists only as an offline run. Nobody gets a weekly view of right calls, cost per solved ticket and why tickets were handed off.
14. **The live demo is a shared shell.**
    - It has the same dark banner, top tab bar, five KPI tiles and cream panels as other demos, and it is read-only.
    - There is no first-run path.
    - Triage, the policy history and the weekly report don't exist, so they aren't shown either.

## What tonight builds

- **Persistent main.** Merges are stored as a journal and replayed on start, so main, PR bases and re-checks survive a restart.
- **Runner health.** A test runner that can't start (pytest missing, import or collection error before any test) is an infrastructure failure. It doesn't count against the agent and retries as a job.
- **Real GitHub intake.**
  - `issues.labeled` payloads are signed with `X-Hub-Signature-256`, and unsigned deliveries are refused outside demo mode.
  - Issues are stored with their title and body, and the delivery id is handled once.
- **Pre-flight triage (smart feature).**
  - Code reads each issue before any model spend and decides: run, hand to a person now, or ask the reporter for an expected result.
  - It names the policy rule the issue would hit and estimates the run's cost from past runs.
  - It has an eval on held-back issues with planted traps.
- **Policy lab (smart feature).**
  - A proposed policy change is replayed against every recorded session with the real loop and real tests.
  - It shows which tickets would flip, plus the change in right calls and cost.
  - A preview token is required to apply, every applied version is kept with a rollback, and it is audited.
  - The browser has a port of the gate, with a parity test.
- **Weekly scorecard digest** to Slack and a signed `digest.weekly` webhook.
- **Platform:**
  - numbered migrations;
  - hashed API keys (`pb_`) with a rate limit per key;
  - settings ranges;
  - If-Match on approve, merge and take;
  - paging and filters;
  - CSV exports;
  - signed outgoing webhooks with retries;
  - `python -m ticketpilot worker`, and a worker service in Docker Compose.
- **Live demo:**
  - its own layout for a dev team's review desk;
  - Triage and Policy lab views;
  - a weekly report;
  - a guided first run;
  - every new part reachable by hash.
