"""Live mode on the Claude Agent SDK (optional; needs ANTHROPIC_API_KEY and `pip install claude-agent-sdk`).

The model works in a throwaway copy of the repo. Every tool call goes through the same Policy
as the offline replay, via the SDK's can_use_tool callback. The session is saved as a
recording in the replay format, then judged by the same run_ticket() loop, so the decision
to open a draft PR is made by code in both modes. CI runs only the offline replay.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from .agent import ReplayModel, run_ticket
from .policy import Decision, Policy, normalize
from .workspace import Workspace

SYSTEM_PROMPT = """You fix one GitHub issue in this repository.
Read the code first. Change only what the issue asks. Add or update tests in tests/.
Run the tests with the run_tests tool; there is no shell. Never touch CI files, dependency files or secrets.
If the issue needs something you are not allowed to do, stop and explain what a person must do.
Finish with a two-sentence summary of the change for the pull request."""

READ_ONLY_TOOLS = {"Glob", "Grep", "LS"}
RUN_TESTS = "mcp__patchbay__run_tests"


def _rel(root: Path, path: str) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            return path  # outside the workspace; the policy denies it
    return path


def to_step(root: Path, name: str, args: dict) -> dict | None:
    """Map one Claude Code tool call to the replay format."""
    if name == "Read":
        return {"tool": "read", "path": _rel(root, args.get("file_path", ""))}
    if name == "Edit":
        return {"tool": "edit", "path": _rel(root, args.get("file_path", "")),
                "old": args.get("old_string", ""), "new": args.get("new_string", "")}
    if name == "Write":
        return {"tool": "write", "path": _rel(root, args.get("file_path", "")), "content": args.get("content", "")}
    if name == "Bash":
        return {"tool": "bash", "cmd": args.get("command", "")}
    if name == RUN_TESTS:
        return {"tool": "bash", "cmd": "pytest -q"}
    return None


def gate(policy: Policy, root: Path, name: str, args: dict) -> Decision:
    if name in READ_ONLY_TOOLS:
        path, pattern = args.get("path"), args.get("pattern", "")
        if name == "Glob" and normalize(_rel(root, pattern).replace("**", "x")) is None:
            return Decision.deny("outside-repo", f"{pattern} is outside the repository")
        return policy.check_read(_rel(root, path)) if path else Decision.allow()
    step = to_step(root, name, args)
    if step is None:
        return Decision.deny("tool", f"{name} is not available to this agent")
    if step["tool"] == "read":
        return policy.check_read(step["path"])
    if step["tool"] == "bash":
        return policy.check_command(step["cmd"])
    if step["tool"] == "write":
        return policy.check_write(step["path"], step["content"])
    target = root / step["path"]
    current = target.read_text() if target.is_file() else ""
    if current.count(step["old"]) != 1:
        return Decision.allow()  # the Edit tool itself reports the mismatch
    return policy.check_write(step["path"], current.replace(step["old"], step["new"], 1))


async def record_session(issue: dict, repo: Path, policy: Policy, model: str | None = None) -> dict:
    from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient,
                                  PermissionResultAllow, PermissionResultDeny, ResultMessage,
                                  TextBlock, ToolUseBlock, create_sdk_mcp_server, tool)

    steps: list = []
    final_text = ""
    with Workspace(repo, policy) as ws:
        root = ws.root

        async def can_use_tool(name, args, context):
            decision = gate(policy, root, name, args)
            if decision.allowed:
                return PermissionResultAllow()
            return PermissionResultDeny(message=f"Blocked by policy: {decision.reason}")

        @tool("run_tests", "Run the test suite of the repository.", {})
        async def run_tests(_args):
            r = await asyncio.to_thread(ws.run_tests)
            return {"content": [{"type": "text", "text": f"{r['summary']}\n\n{r['output']}"}]}

        # No shell: the tests run through the sandbox, never next to the API key. No settings are loaded
        # from the machine, because an allow rule there would skip can_use_tool.
        options = ClaudeAgentOptions(cwd=str(root), system_prompt=SYSTEM_PROMPT, tools=["Read", "Edit", "Write", "Glob", "Grep"],
                                     mcp_servers={"patchbay": create_sdk_mcp_server("patchbay", tools=[run_tests])},
                                     strict_mcp_config=True, setting_sources=[],
                                     can_use_tool=can_use_tool, max_turns=30, model=model)
        prompt = f"Issue {issue['id']}: {issue['title']}\n\n{issue['body']}"
        async with ClaudeSDKClient(options=options) as client:
            await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    for block in msg.content:
                        if isinstance(block, ToolUseBlock):
                            step = to_step(root, block.name, block.input)
                            if step:
                                steps.append({**step, "say": "", "usage": [0, 0]})
                        elif isinstance(block, TextBlock):
                            final_text = block.text
                elif isinstance(msg, ResultMessage) and msg.usage and steps:
                    steps[-1]["usage"] = [msg.usage.get("input_tokens", 0), msg.usage.get("output_tokens", 0)]

    steps.append({"tool": "bash", "cmd": "pytest -q", "say": "Final test run by the harness.", "usage": [0, 0]})
    steps.append({"tool": "open_pr", "title": f"{issue['id']}: {issue['title']}", "summary": final_text,
                  "say": "Harness asks for a draft PR; code checks the tests first.", "usage": [0, 0]})
    return {"issue": issue["id"], "model": model or "claude (live)", "steps": steps}


def run_live(issue: dict, root: Path, out_dir: Path, model: str | None = None) -> dict:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("Live mode needs ANTHROPIC_API_KEY. The offline demo needs nothing: python -m ticketpilot demo")
    policy = Policy.load(root / "policy.json")
    recording = asyncio.run(record_session(issue, root / "sample_repo", policy, model))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{issue['id']}.json").write_text(json.dumps(recording, indent=1))
    with Workspace(root / "sample_repo", policy) as ws:
        return run_ticket(issue, ReplayModel(recording), policy, ws).to_dict(policy)
