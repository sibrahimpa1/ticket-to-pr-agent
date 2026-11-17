# Team setup for Claude Code

Copy `CLAUDE.md` and `.claude/` into the root of a team repository. Developers who use Claude
Code by hand get the same guardrails as the ticket agent:

- `.claude/settings.json`: tool permissions (allow tests, deny pushes, network and secrets) and the hook below.
- `.claude/hooks/guard.py`: a PreToolUse hook that blocks writes to protected or denied paths and
  any edit that adds a credential. It reads `.claude/policy.json`, the same policy file the agent uses.
- `.claude/skills/ticket-to-pr/SKILL.md`: the step-by-step way to take an issue to a draft PR.
- `.claude/agents/`: two subagents, a test writer and a strict reviewer.
