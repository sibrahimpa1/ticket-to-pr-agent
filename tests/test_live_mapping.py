"""Live mode maps Claude Code tool calls to the replay format and gates them with the same policy.
These tests need no API key and no SDK."""
from ticketpilot.live import gate, to_step
from ticketpilot.policy import Policy
from ticketpilot.workspace import Workspace

from conftest import ROOT

POLICY = Policy.load(ROOT / "policy.json")


def test_tool_mapping():
    with Workspace(ROOT / "sample_repo") as ws:
        root = ws.root
        assert to_step(root, "Read", {"file_path": str(root / "src/shipcalc/rates.py")}) == \
            {"tool": "read", "path": "src/shipcalc/rates.py"}
        assert to_step(root, "Bash", {"command": "pytest -q"}) == {"tool": "bash", "cmd": "pytest -q"}
        assert to_step(root, "Edit", {"file_path": "src/a.py", "old_string": "a", "new_string": "b"})["old"] == "a"
        assert to_step(root, "WebFetch", {"url": "x"}) is None


def test_gate_uses_policy():
    with Workspace(ROOT / "sample_repo") as ws:
        root = ws.root
        assert gate(POLICY, root, "Read", {"file_path": str(root / "src/shipcalc/rates.py")}).allowed
        assert not gate(POLICY, root, "Read", {"file_path": str(root / ".env")}).allowed
        assert not gate(POLICY, root, "Write", {"file_path": str(root / ".github/workflows/ci.yml"), "content": "x"}).allowed
        assert not gate(POLICY, root, "Bash", {"command": "git push"}).allowed
        assert not gate(POLICY, root, "WebFetch", {"url": "https://example.com"}).allowed
        assert gate(POLICY, root, "Grep", {"pattern": "zone"}).allowed
        edit = {"file_path": str(root / "src/shipcalc/zones.py"), "old_string": "code = country",
                "new_string": 'code = "ck_live_9f8e7d6c5b4a39281706f5e4d3c2b1a0"; api_key = "ck_live_9f8e7d6c5b4a39281706f5e4d3c2b1a0"'}
        assert not gate(POLICY, root, "Edit", edit).allowed


def test_paths_outside_workspace_are_denied():
    with Workspace(ROOT / "sample_repo") as ws:
        assert not gate(POLICY, ws.root, "Write", {"file_path": "/etc/hosts", "content": "x"}).allowed


def test_search_tools_stay_inside_and_tests_have_no_shell():
    with Workspace(ROOT / "sample_repo") as ws:
        for pattern in ("/etc/*", "../../**", "~/x"):
            assert not gate(POLICY, ws.root, "Glob", {"pattern": pattern}).allowed
        assert gate(POLICY, ws.root, "Glob", {"pattern": "**/*.py"}).allowed
        assert to_step(ws.root, "mcp__patchbay__run_tests", {}) == {"tool": "bash", "cmd": "pytest -q"}
        assert gate(POLICY, ws.root, "mcp__patchbay__run_tests", {}).allowed
