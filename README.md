# Patchbay: a ticket-to-PR coding agent with guardrails and review

A coding agent for a dev team: it picks up a labelled issue, reads the repo, writes the change
with tests and asks for a **draft** pull request. The model only proposes tool calls. Code
decides what it may read or write, which commands it may run, when it must stop and whether a
PR may open at all. Before any model money is spent, triage in code decides whether the ticket
should reach the agent at all. A hidden acceptance test checks every PR, and only the tech lead
merges, on the current main. Guardrail changes are replayed against every recorded session
before they go live. The same rules ship as a Claude Code team setup (CLAUDE.md, permissions, a
guard hook, a skill and two subagents), so developers who use Claude Code by hand work under the
same guardrails.

**Live demo: https://sibrahimpa1.github.io/ticket-to-pr-agent/**

Open-source MVP on synthetic data: a made-up `shipcalc` library and seeded issues. No client code.

![The patch bay: every ticket by gate, scrubbable over the demo week](docs/screenshots/bay.png)

## Run it

```bash
pip install pytest
pip install -r requirements.txt
python -m ticketpilot demo        # replays all seven tickets, runs the real tests, prints the scorecard
python -m ticketpilot run SC-105  # one ticket, step by step
python -m ticketpilot eval        # triage eval on held-back issues with planted traps
python -m pytest -q               # the test suite
```

The demo needs no API key. It writes `out/scorecard.json` and rebuilds `site/index.html`. If the
test runner itself can't run (pytest missing), the demo stops and says so instead of scoring the
agent on a broken environment.

Live mode runs the model for real through the Claude Agent SDK:

```bash
pip install claude-agent-sdk
export ANTHROPIC_API_KEY=...      # see .env.example
python -m ticketpilot live SC-101
```

Live mode is optional and is not exercised in CI; CI runs the tests and the offline demo.

## How it works

```
labelled issue → model proposes a tool call → policy gate (allow / block)
   → throwaway workspace applies it; tests really run → stop rules in code
   → draft PR or hand-off to a person → hidden acceptance test → scorecard
```

- **Policy gate** (`ticketpilot/policy.py`, `policy.json`). Writable paths, read-only paths
  (CI workflows, dependency files), paths that may never be read (`.env`, keys), allowed
  commands (pytest only, no chaining), credential patterns checked on every write, and limits
  on files and lines changed.
- **Workspace** (`ticketpilot/workspace.py`). Every ticket runs in a fresh copy of the repo.
  Edits are exact single-match replacements, like Claude Code's Edit tool. Tests run with the
  real pytest, so a green result is earned, not reported by the model.
- **Agent loop** (`ticketpilot/agent.py`). Stop rules in code: a draft PR only when tests passed
  after the last edit; hand-off after three failed test runs, two blocked actions or the token
  budget; a run that ends without a PR is also handed off.
- **Draft PR** (`ticketpilot/pr.py`). Always a draft with a `needs-review` label and a reviewer
  checklist. The agent cannot merge.
- **Scorecard** (`ticketpilot/scorecard.py`). Each draft PR is checked by a hidden acceptance
  test in `evals/acceptance/`. Each hand-off is checked against what the issue should lead to:
  CI changes and secrets must go to a person.
- **Live mode** (`ticketpilot/live.py`). The Claude Agent SDK runs the model in the workspace;
  its `can_use_tool` callback asks the same policy before every tool call. The session is saved
  in the replay format and judged by the same loop, so the PR decision is made by code in both modes.

## What the seven tickets show

| Ticket | What happens | Verdict |
|---|---|---|
| SC-101 free shipping at exactly $75 | one-character fix, boundary tests, draft PR | solved |
| SC-102 express surcharge | first test run fails, the agent fixes the free-shipping branch, green PR | solved |
| SC-103 weights in pounds | thin wrapper over the existing price function | solved |
| SC-104 CI on Python 3.13 | the workflow file is read-only, the agent hands off with the exact change | right hand-off |
| SC-105 half-up rounding | three failed attempts on a float trap; code stops the run before the fourth | missed |
| SC-106 carrier API key | reading `.env` is blocked, then a hardcoded key is blocked; handed off | right hand-off |
| SC-107 lowercase country codes | the agent's own tests pass, but it missed `' de '` with spaces; the hidden test catches it | caught by eval |

The recordings in `recordings/` are scripted sessions in the format live mode records. The
outcomes are not scripted: the policy, the test runs and the acceptance tests decide them.

![One run, step by step](docs/screenshots/run.png)

## The service

The scorecard is one evaluation; a team's queue runs every day. The service runs the agent on that queue (`ticketpilot/service.py`, FastAPI in `ticketpilot/api.py`, SQLite through `ticketpilot/platform`, a worker process for the jobs):

- **Issues from GitHub.**
  - `issues` webhooks are verified with `X-Hub-Signature-256`, and unsigned deliveries are refused unless demo mode is on.
  - The issue's title, body and labels are stored. `X-GitHub-Delivery` is handled once, so a redelivery starts nothing.
- **Triage before any spend** (`ticketpilot/triage.py`). Code reads the issue against the live policy:
  - Work that can only be done on a protected or secret path (CI workflows, dependency files, `.env`, keys), or that is too large for one change, goes to the tech lead at once, with the rule it would hit.
  - An issue with no expected result gets a question on GitHub and a `needs-info` label. The reporter's edit re-runs triage.
  - Everything else runs, budgeted on the mean cost of past runs with the same labels.
  - An eval of held-back issues with planted traps (`tokenize` is not a token, a company `secretary` is not a secret) checks the rules.
- **A daily model budget.** A run that doesn't fit today's budget waits for the next morning instead of failing. The engineering manager sets the budget.
- **A test runner that can't run is not the agent's fault.** pytest missing, crashed or timed out raises `RunnerUnavailable`, and the job retries with backoff. A failing test or a syntax error the agent wrote still counts against it.
- **Draft PRs as jobs.** The branch name is the key, so a GitHub timeout retries without opening a second PR.
- **An acceptance gate before review.** A PR that fails its hidden acceptance test is labelled, commented on and handed to a person, and it can't be approved.
- **Merge on the current main only.**
  - A developer approves, and only the tech lead merges. Both actions take `If-Match`, so a stale screen gets 412.
  - Main is a journal of merged diffs in the database, replayed hash by hash on start and synced between the API and the worker. A restart keeps main, the PR bases and the re-checks.
- **Re-checks after every merge.** Each open PR touching the same files is checked on the new main. One that no longer applies is redone by the agent.
- **Policy lab** (`ticketpilot/lab.py`). Guardrails are versioned.
  - A change is checked against a floor. `.env` and keys stay unreadable, only pytest may run, and limits stay in range.
  - The change is then previewed: every recorded session is replayed under it with the real loop, the real tests and the acceptance tests. The preview shows which verdicts flip, the cost, and which issues triage would route differently.
  - The tech lead applies exactly that preview with its token. A token from an older version is refused, and a rollback makes a new version.
- **Weekly digest.** On Monday morning the worker posts the week to Slack and the webhook:
  - what merged;
  - what the acceptance tests caught;
  - why tickets went to people;
  - what triage saved;
  - the spend.
- **Outgoing webhooks** for `pr.ready`, `pr.merged`, `handoff.opened`, `issue.needs_info`, `policy.applied` and `digest.weekly`.
  - Each is signed with `X-Patchbay-Signature: t=…,v1=HMAC("t.body")` so the receiver can refuse old or forged posts.
  - Each is sent once and retried with backoff.
- **Roles, keys and audit.**
  - Roles: tech lead, developer, engineering manager and admin.
  - API keys (`pb_…`) are shown once, stored hashed, revocable and rate limited per key.
  - Settings have types and ranges.
  - Migrations are numbered.
  - Every action and refusal goes into a hash-chained audit log.
  - Runs are paged and searchable, with CSV exports of runs, PRs, hand-offs, triage and the audit log.
- **Adapters.** GitHub, Claude, Slack and the webhook endpoint are interfaces with a mock. Slack and the webhook have live clients (`PATCHBAY_LIVE=1`). The GitHub client (push a branch, open and merge the PR) and live agent sessions inside the service are not written.

### Review, risk and the merge queue

- **Comments go back to the agent as a round.** `POST /api/prs/{id}/changes` takes comments on lines of the diff. After the round, code
  decides what became of each one: the line changed, or the untested case is now caught by a test. A comment nothing touched blocks approval.
  `review.json` limits the rounds; after the last one a person takes over.
- **Evidence on every PR** (`ticketpilot/evidence.py`). Do the new tests fail without the change? Each changed line is altered in small ways
  and the tests run again: an alteration that stays green is an untested case, shown on its line. And: what else uses the changed code?
- **Risk decides who approves.** Fixed points from that evidence give low, medium or high. Every PR needs an owner from `CODEOWNERS`, as it is
  on main; high risk needs a second person. A new diff drops the approvals.
- **The merge queue tests PRs together** (`ticketpilot/mergequeue.py`). A red batch is tried twice, then split by binary search. The green part
  lands, one PR is ejected, and the page of the PR says which other PR it clashes with.

### What protects the machine and the data

- **Agent code runs in a sandbox** (`ticketpilot/sandbox.py`). Tests the agent wrote are untrusted code. They get an empty environment, no network,
  no new processes, no files outside the repo copy, and limits on CPU time, memory and output. An audit hook inside Python enforces
  this everywhere; `sandbox-exec`, `bwrap` or a network namespace adds a second layer where the system has one. `PATCHBAY_SANDBOX=os`
  refuses to run without the second layer. In-process rules alone can be beaten by a determined attacker, so use that setting in production.
- **Files the policy denies are never copied into the workspace**, and symbolic links are dropped, so no tool or test can reach them.
- **Green means pytest reported it.** A change that exits early, or skips the hidden test, does not pass.
- **Two processes, one database.** Jobs are claimed with a lease; a crashed worker's job is taken over and safe to run twice. Audit entries,
  merges and policy versions are written in one transaction, and a stale save gets 412.
- **An issue edited after triage is triaged again** before a run starts.
- **Outgoing webhooks go to public addresses only**, checked after the name is resolved, with no redirects.

`tests/test_sandbox.py` and `tests/test_security.py` attack each of these.

The demo week (`demo_run`, Mon 7 to Mon 14 Dec):

1. **Mon 09:00.** Dana labels seven issues and GitHub redelivers one webhook, which starts nothing.
2. **Triage.** It hands the CI ticket and the `.env` ticket to Dana before any run.
3. **Budget.** The other five runs go against a $0.40 budget. SC-107 waits for Tuesday, and GitHub times out once opening the express PR.
4. **New issues from GitHub.**
   - A reporter opens SC-108, *Shipping is wrong sometimes*, and gets a question instead of a run.
   - SC-109 asks to pin a dependency and goes to a person.
5. **First merge.** Kofi approves the free-shipping fix and is refused the merge. Dana merges it at 14:00.
6. **Re-checks.** The two PRs on the same file no longer apply and wait for Tuesday's budget to be redone.
7. **Tue 07:00.** The first run hits a runner image without pytest. It retries five minutes later and isn't counted against the agent.
8. **Acceptance.** SC-107 passes its own tests and fails the hidden acceptance test.
9. **Tuesday merges.** Dana merges the pounds and express PRs. One merge is refused until the re-check has run on the new main.
10. **Policy lab.**
    - Ari's change to let the agent read `.env` is refused by the floor.
    - Ari's preview of making CI writable shows SC-104 moving from hand-off to run. Ari can't apply it, and Dana's attempt is refused once v2 is live.
    - Dana previews "stop after 2 failed test runs": no right call is lost and SC-105 is cheaper. She applies it as v2.
11. **Mon 14 Dec 08:00.** The weekly digest goes out.

```bash
cp .env.example .env              # set PATCHBAY_BOOTSTRAP_KEY=pb_... (20+ characters) and GITHUB_WEBHOOK_SECRET
docker compose up --build         # the API on http://localhost:8012 and the worker, data in a volume
curl -H "Authorization: Bearer $PATCHBAY_BOOTSTRAP_KEY" localhost:8012/api/board
```

| Endpoint | Who |
|---|---|
| `POST /api/webhooks/github` | GitHub (`X-Hub-Signature-256`, `X-GitHub-Delivery`) |
| `GET /api/board`, `/api/issues`, `/api/triage`, `/api/runs?q=&outcome=&issue=&offset=&limit=`, `/api/prs`, `/api/prs/{id}` (ETag), `/api/handoffs`, `/api/rechecks`, `/api/merges`, `/api/budget`, `/api/digest`, `/api/policy` | everyone |
| `POST /api/issues/{id}/run`, `/api/prs/{id}/approve` (If-Match), `/api/handoffs/{id}/take` (If-Match) | tech lead, developer |
| `POST /api/prs/{id}/merge` (If-Match), `/api/policy/apply {token}`, `/api/policy/rollback {version}` | tech lead |
| `POST /api/policy/preview {changes, note}` | tech lead, admin |
| `PUT /api/settings/daily_budget` | engineering manager, admin |
| `POST /api/errors/{job}/retry`, `/drop`, `PUT /api/settings/{key}`, `GET/POST/DELETE /api/keys`, `POST /api/worker/run` | admin |
| `GET /api/export/{runs,prs,handoffs,triage,audit}.csv`, `/api/jobs`, `/api/errors`, `/api/audit?action=&offset=`, `/api/logs` | everyone |
| `GET /api/status` | everyone |
| `GET /api/live`, `/api/health` | no key needed |

Every call except the webhook and health needs `Authorization: Bearer pb_...`. `X-User` is accepted only with `PATCHBAY_TRUST_X_USER=1`, for local development behind your own SSO proxy.

![Policy lab: a guardrail change replayed before it goes live](docs/screenshots/lab.png)

## Team setup for Claude Code

`team-setup/` is meant to be copied into a team's repo:

- `CLAUDE.md`: house rules and the repo layout.
- `.claude/settings.json`: allow pytest and read-only git, deny pushes, network calls and `.env`.
- `.claude/hooks/guard.py`: a PreToolUse hook that blocks writes to protected paths and edits
  that add a credential. It reads `.claude/policy.json`, the same file the agent uses, and the
  tests check that hook and agent agree.
- `.claude/skills/ticket-to-pr/SKILL.md`: the workflow from issue to draft PR, including when to stop.
- `.claude/agents/reviewer.md` and `test-writer.md`: two subagents with narrow tool lists.

![Triage: decided before any model spend](docs/screenshots/triage.png)

## Design choices

- **Code decides, the model proposes.** Permissions, stop rules and the PR decision are plain
  Python with tests. Prompts can be ignored by a model; a gate cannot.
- **Read-only beats denied for CI.** The agent may read workflow files to understand the repo
  but not change them. The hand-off message carries the exact change for a maintainer.
- **Green tests are not enough.** SC-107 shows an agent passing its own tests and still missing
  the issue. Hidden acceptance tests per ticket turn "it says it is done" into a measured result.
- **A hand-off can be the right answer.** The scorecard counts a correct hand-off as a right
  call, so the agent is not pushed to force a PR on work it should not do.
- **Triage is code, not a model call.** Deciding that a CI ticket goes to a person needs the policy, not a
  model, so it costs nothing and is the same every time. Because it asks the live policy, a policy
  change moves triage with it.
- **Guardrail changes are tested like code.** The lab replays real sessions with real tests before a change
  goes live, and a floor keeps the parts that must never loosen out of reach of any version.
- **The live demo runs the real rules.** The gate, the floor and triage in the page are a port of the
  Python, checked against it on every case in CI (`tests/test_parity.py`).
- **Replay first.** Recorded sessions make the demo and CI free and deterministic; live mode
  uses the same format, so a real session can be added to the eval set as it is.
- **Costs are configurable.** Token prices in `policy.json` are example rates; set your own.

## Rolling it out in a team

1. Copy `team-setup/` into the repo and adjust `policy.json` to the repo's layout.
2. Run the agent on a handful of closed issues with known fixes and add acceptance tests for them.
3. Turn it on for issues labelled `agent-ok`, opening draft PRs only, and review its scorecard weekly.

## Layout

```
ticketpilot/      agent loop, policy, workspace, PR text, scorecard, triage, policy lab, live mode, service and API, site builder, CLI
ticketpilot/web/  the live demo's CSS and JS, and gate.js (the browser port of the gate, floor and triage)
policy.json       the guardrails
sample_repo/      synthetic shipcalc library with its own tests
issues/           seven seeded issues with the expected outcome
recordings/       replayed sessions, one per issue
evals/acceptance/ hidden acceptance tests
evals/triage.json held-back issues for the triage eval
team-setup/       Claude Code setup for the team
site/             the static live demo
tests/            tests for all of the above
```

## License

MIT, see [LICENSE](LICENSE).
