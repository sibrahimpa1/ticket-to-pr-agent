# Patchbay: a ticket-to-PR coding agent with guardrails and review

A coding agent for a dev team: it picks up a labelled issue, reads the repo, writes the change
with tests and asks for a **draft** pull request. The model only proposes tool calls. Code
decides what it may read or write, which commands it may run, when it must stop and whether a
PR may open at all. A scorecard then checks every ticket with a hidden acceptance test and
shows which tickets the agent solved, what it cost and where a person had to step in. The same
rules ship as a Claude Code team setup (CLAUDE.md, permissions, a guard hook, a skill and two
subagents), so developers who use Claude Code by hand work under the same guardrails.

**Live demo: https://sibrahimpa1.github.io/ticket-to-pr-agent/**

Open-source MVP on synthetic data: a made-up `shipcalc` library and seven seeded issues. No client code.

![Board](docs/screenshots/board.png)

## Run it

```bash
pip install pytest
python -m ticketpilot demo        # replays all seven tickets, runs the real tests, prints the scorecard
python -m ticketpilot run SC-105  # one ticket, step by step
python -m pytest -q               # the test suite
```

The demo needs no API key. It writes `out/scorecard.json` and rebuilds `site/index.html`.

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

The scorecard is one evaluation; a team's queue runs every day. The service runs the agent on that queue (`ticketpilot/service.py`, FastAPI in `ticketpilot/api.py`, SQLite through `ticketpilot/platform`):

- **Issues from a webhook.** GitHub calls the service when an issue gets the `agent-ok` label. The delivery id is the idempotency key, so a redelivered webhook never starts a second run.
- **A daily model budget.** Before each run, the day's spend plus the run's estimate is checked against the budget. A run that doesn't fit waits for the next morning instead of failing; the engineering manager sets the budget.
- **Draft PRs as jobs.** A green run opens a draft PR through its own job. The branch name is the key, so a GitHub timeout retries without a second PR.
- **An acceptance gate before review.** The hidden acceptance test runs against every PR. One that fails it is labelled, commented and handed to a person, and it can't be approved.
- **Merge on the current main only.** A developer approves; only the tech lead merges, and only a PR that was checked against the current main. The agent can never approve or merge.
- **Re-checks after every merge.** Each open PR that touches the same files is checked on the new main: the diff must apply cleanly, and the tests and the acceptance test must still pass. A PR that no longer applies is redone by the agent on the new main and checked again.
- **Hand-offs with the reason.** A run that ends without a PR goes to the tech lead with why (a protected file, the test limit, a secret), and someone takes it with a note.
- **Roles and audit.** Tech lead, developer, engineering manager and admin. Every action and every refusal is written to a hash-chained audit log. Jobs, errors (retry or drop), settings and structured JSON logs are in the admin view and the API.
- **Adapters.** GitHub, Claude and Slack are interfaces with a mock (for the demo, tests and failure drills) and a live client that reads its credentials from the environment.

The demo days (`demo_run`): on Mon 7 Dec at 09:00 the tech lead labels seven issues; GitHub redelivers one webhook, which starts nothing. Runs go one by one against a $0.40 daily budget, and the last two wait for Tuesday 07:00. GitHub times out once opening the express PR and the job retries on the same branch. A developer approves the free-shipping fix and is refused the merge; the tech lead merges it at 14:00. The two open PRs on the same file no longer apply, so the agent redoes them on the new main (on Tuesday, after the budget resets). On Tuesday the lowercase-country PR is green but fails its hidden acceptance test and goes to a person. The tech lead merges the pounds PR, is refused merging express until it is re-checked on the newer main, and merges it once the agent has redone it. The hand-offs are taken, and the engineering manager raises the budget.

```bash
docker compose up --build                     # the API on http://localhost:8012, data in ./var
curl -H "X-User: dana" localhost:8012/api/board
```

| Endpoint | Who |
|---|---|
| `GET /api/board`, `/api/runs`, `/api/prs`, `/api/handoffs`, `/api/rechecks`, `/api/budget` | everyone |
| `POST /api/webhooks/github` | GitHub (signed with `GITHUB_WEBHOOK_SECRET`) |
| `POST /api/issues/{id}/run`, `/api/prs/{id}/approve`, `/api/handoffs/{id}/take` | tech lead, developer |
| `POST /api/prs/{id}/merge` | tech lead |
| `PUT /api/settings/daily_budget` | engineering manager, admin |
| `POST /api/errors/{job}/retry`, `/drop`, `PUT /api/settings/{key}` | admin |
| `GET /api/jobs`, `/api/errors`, `/api/audit`, `/api/logs`, `/api/health` | everyone (health needs no user) |

## Team setup for Claude Code

`team-setup/` is meant to be copied into a team's repo:

- `CLAUDE.md`: house rules and the repo layout.
- `.claude/settings.json`: allow pytest and read-only git, deny pushes, network calls and `.env`.
- `.claude/hooks/guard.py`: a PreToolUse hook that blocks writes to protected paths and edits
  that add a credential. It reads `.claude/policy.json`, the same file the agent uses, and the
  tests check that hook and agent agree.
- `.claude/skills/ticket-to-pr/SKILL.md`: the workflow from issue to draft PR, including when to stop.
- `.claude/agents/reviewer.md` and `test-writer.md`: two subagents with narrow tool lists.

![Scorecard](docs/screenshots/scorecard.png)

## Design choices

- **Code decides, the model proposes.** Permissions, stop rules and the PR decision are plain
  Python with tests. Prompts can be ignored by a model; a gate cannot.
- **Read-only beats denied for CI.** The agent may read workflow files to understand the repo
  but not change them. The hand-off message carries the exact change for a maintainer.
- **Green tests are not enough.** SC-107 shows an agent passing its own tests and still missing
  the issue. Hidden acceptance tests per ticket turn "it says it is done" into a measured result.
- **A hand-off can be the right answer.** The scorecard counts a correct hand-off as a right
  call, so the agent is not pushed to force a PR on work it should not do.
- **Replay first.** Recorded sessions make the demo and CI free and deterministic; live mode
  uses the same format, so a real session can be added to the eval set as it is.
- **Costs are configurable.** Token prices in `policy.json` are example rates; set your own.

## Rolling it out in a team

1. Copy `team-setup/` into the repo and adjust `policy.json` to the repo's layout.
2. Run the agent on a handful of closed issues with known fixes and add acceptance tests for them.
3. Turn it on for issues labelled `agent-ok`, opening draft PRs only, and review its scorecard weekly.

## Layout

```
ticketpilot/      agent loop, policy, workspace, PR text, scorecard, live mode, service and API, site builder, CLI
policy.json       the guardrails
sample_repo/      synthetic shipcalc library with its own tests
issues/           seven seeded issues with the expected outcome
recordings/       replayed sessions, one per issue
evals/acceptance/ hidden acceptance tests
team-setup/       Claude Code setup for the team
site/             the static live demo
tests/            tests for all of the above
```

## License

MIT, see [LICENSE](LICENSE).
