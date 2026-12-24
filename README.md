# Patchbay

A coding agent takes labelled issues and opens pull requests. Patchbay is what a team needs around it: a sandbox for the
code it writes, checks a reviewer can trust, review comments the agent has to answer, and a merge queue.

**[Live demo](https://sibrahimpa1.github.io/ticket-to-pr-agent/)**. An open-source MVP on sample data: a made-up `shipcalc` library, made-up issues and
sample agent sessions written by hand. The diffs, test runs, checks and merges are real.

![The overview: from ticket to main, what waits for a person, and what the week cost](docs/screenshots/overview.png)

## What it does

- **Shows what a caller gets now.** The calls the PR's tests make, and small variations of them, run on main and on the PR. The page lists each result that
  changed, before and after, and whether a test covers it. One click asks the agent for the missing test.
- **Shows what the tests miss.** Every changed line is altered in small ways and the tests run again. If they stay green, that case is untested,
  and the page says so on the line. One click asks the agent for the test.
- **Sends comments back as a round.** Code decides what became of each comment: the line changed, or the untested case is now caught. A comment
  nothing touched blocks approval. Rounds are limited; after the last one a person takes over.
- **Scores risk and picks reviewers.** Fixed points for sensitive files, untested cases, new signatures, and code that depends on the change. An owner from
  `CODEOWNERS` always approves; high risk needs a second person.
- **Merges in batches.** The queue tests PRs together. When a batch is red it searches for the PR that breaks it, says which other PR it clashes
  with, and merges the rest.
- **Decides before spending.** Triage in code sends work on protected files, or issues with no expected result, to a person before the model runs.
- **Tests its own rules.** A policy change is replayed on the sample sessions before it goes live. Some limits can't be loosened by any version.

![A pull request in review: the results that changed, before and after, with the ones no test covers](docs/screenshots/review.png)

![The queue: a few test runs find that SC-111 fails only together with SC-107](docs/screenshots/queue.png)

## Run it

```bash
pip install -r requirements.txt pytest
python -m ticketpilot demo        # the seven base tickets, with real test runs, and the page in site/index.html
python -m pytest -q
```

The service, with the same page on live data:

```bash
export PATCHBAY_DB=var/service.db
python -m ticketpilot seed        # demo data and an API key
PATCHBAY_SERVICE=1 uvicorn ticketpilot.api:app --port 8000 &
python -m ticketpilot worker      # then open http://localhost:8000 and paste the key
```

Or in containers, starting empty: copy `.env.example` to `.env`, set `PATCHBAY_BOOTSTRAP_KEY` and `GITHUB_WEBHOOK_SECRET`, and run
`docker compose up --build`. The endpoints are listed at the top of [`ticketpilot/api.py`](ticketpilot/api.py).

## How it works

```
GitHub issue → triage → agent run in a sandbox → PR → hidden test, evidence, risk
             → review, up to two more rounds → approvals → merge queue → main
```

Each arrow is a job in SQLite, run by a worker, with a lease, retries and a key that makes it safe to run twice.

| | |
|---|---|
| `policy.py`, `agent.py`, `workspace.py` | what the agent may read, write and run; when it must stop |
| `sandbox.py`, `sandbox_boot.py` | how its code is run |
| `behaviour.py` | the same calls on main and on the PR |
| `evidence.py`, `review.py`, `mergequeue.py` | altered lines, risk, rounds, approvals, batches |
| `triage.py`, `lab.py` | decisions before a run; policy previews |
| `service.py`, `api.py`, `platform/` | jobs, store, roles, keys, audit log, webhooks |
| `web/`, `site.py`, `oracle.py` | the page, and the real test results behind the static demo |
| `team-setup/` | the same rules for people who use Claude Code by hand: settings, a guard hook, a skill, two subagents |

## Security

- **Agent code is untrusted.** Its tests run with an empty environment, no network, no new processes, no files outside the repo copy, and limits on
  CPU, memory and output. A Python audit hook does this everywhere; `sandbox-exec`, `bwrap` or a network namespace adds a layer from the system.
  Set `PATCHBAY_SANDBOX=os` in production: it refuses to run without that second layer.
- **Denied files are never copied** into the workspace, and links are dropped.
- **Green means pytest reported it.** Exiting early or skipping a test does not pass.
- **Webhooks** are signed both ways. Outgoing ones go to public addresses only, checked after the name is resolved.
- **Changes are guarded.** Roles on every action, `If-Match` against stale screens, a hash-chained audit log, API keys stored hashed.

`tests/test_sandbox.py` and `tests/test_security.py` attack each of these.

## Design choices

- **Code decides, the model proposes.** Permissions, stop rules, risk and merging are plain functions with tests.
- **A hidden test per ticket.** The agent never sees it. In the demo it catches a green PR that fixes the wrong thing.
- **Red twice before blame.** A batch that fails once and then passes is reported as flaky, and nobody is ejected.
- **The demo does not guess.** The queue in the page runs the service's algorithm on results of real test runs, made when the page is built. Tests compare the two.

## Limits

- The GitHub client and live agent runs inside the service are not written: both are simulated. Slack and outgoing webhooks have live clients.
- `python -m ticketpilot live SC-101` runs one ticket through the Claude Agent SDK with your key. Its mapping is tested; a full live session is not part of CI.
- The agent's replies in review rounds are sample sessions, so the demo answers one more round on two of the PRs.
- Before and after covers public functions the PR's tests call with plain values (numbers, text, lists), at most 80 calls. An empty list is not a proof that
  nothing changed.
- Altering lines, comparing calls and tracing what depends on a change work for Python only.
- Prices in `policy.json` are examples.

MIT, see [LICENSE](LICENSE).
