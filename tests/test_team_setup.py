import json
import shutil
import subprocess
import sys

import pytest

from ticketpilot.policy import Policy

from conftest import ROOT

SETUP = ROOT / "team-setup"
POLICY = Policy.load(ROOT / "policy.json")
SECRET = 'API_KEY = "ck_live_9f8e7d6c5b4a39281706f5e4d3c2b1a0"\n'


@pytest.fixture()
def repo(tmp_path):
    shutil.copytree(ROOT / "sample_repo", tmp_path, dirs_exist_ok=True)
    shutil.copytree(SETUP / ".claude", tmp_path / ".claude")
    return tmp_path


def hook(repo, tool, args):
    event = {"tool_name": tool, "tool_input": args, "cwd": str(repo)}
    proc = subprocess.run([sys.executable, str(repo / ".claude/hooks/guard.py")], input=json.dumps(event),
                          capture_output=True, text=True, env={"CLAUDE_PROJECT_DIR": str(repo)})
    return proc.returncode, proc.stderr


def test_policy_copy_matches_agent_policy():
    assert json.loads((SETUP / ".claude/policy.json").read_text()) == json.loads((ROOT / "policy.json").read_text())


def test_settings_wire_the_hook():
    settings = json.loads((SETUP / ".claude/settings.json").read_text())
    pre = settings["hooks"]["PreToolUse"][0]
    assert "Write" in pre["matcher"] and "guard.py" in pre["hooks"][0]["command"]
    assert "Bash(git push:*)" in settings["permissions"]["deny"]


@pytest.mark.parametrize("rel,content", [
    ("src/shipcalc/rates.py", "x = 1\n"),
    ("tests/test_x.py", "def test_x():\n    pass\n"),
    (".github/workflows/ci.yml", "x"),
    (".env", "x"),
    ("README.md", "x"),
    ("src/shipcalc/carrier.py", SECRET),
])
def test_hook_agrees_with_agent_policy(repo, rel, content):
    code, err = hook(repo, "Write", {"file_path": str(repo / rel), "content": content})
    expected = POLICY.check_write(rel, content).allowed
    assert (code == 0) is expected
    if not expected:
        assert "Blocked by team policy" in err


def test_hook_checks_the_edited_result(repo):
    path = str(repo / "src/shipcalc/zones.py")
    ok, _ = hook(repo, "Edit", {"file_path": path, "old_string": "code = country", "new_string": "code = country.strip().upper()"})
    bad, _ = hook(repo, "Edit", {"file_path": path, "old_string": "code = country", "new_string": SECRET.strip()})
    assert ok == 0 and bad == 2


def test_hook_ignores_other_tools(repo):
    assert hook(repo, "Read", {"file_path": str(repo / ".env")})[0] == 0  # reads are handled by settings.json deny rules


def test_hook_blocks_paths_outside_repo(repo):
    assert hook(repo, "Write", {"file_path": "/tmp/elsewhere.py", "content": "x"})[0] == 2


def test_skill_and_agents_have_frontmatter():
    for f in [SETUP / ".claude/skills/ticket-to-pr/SKILL.md", SETUP / ".claude/agents/reviewer.md",
              SETUP / ".claude/agents/test-writer.md"]:
        text = f.read_text()
        assert text.startswith("---\nname: ") and "\ndescription: " in text


def test_hook_follows_links_and_ignores_case(repo, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    (repo / "src/link").symlink_to(out)
    assert hook(repo, "Write", {"file_path": "src/link/x.py", "content": "x"})[0] == 2
    (repo / "src/ci").symlink_to(repo / ".github")
    assert hook(repo, "Write", {"file_path": str(repo / "src/ci/workflows/ci.yml"), "content": "x"})[0] == 2
    assert hook(repo, "Write", {"file_path": str(repo / ".ENV"), "content": "x"})[0] == 2
