"""Attacks on the place where the agent's code runs. Each one is a file the agent could write under its policy."""
import os
import time

import pytest

from ticketpilot import diffs, sandbox
from ticketpilot.agent import ReplayModel, run_ticket
from ticketpilot.policy import Policy
from ticketpilot.scorecard import run_acceptance
from ticketpilot.workspace import Workspace

from conftest import ROOT

POLICY = Policy.load(ROOT / "policy.json")


@pytest.fixture
def ws():
    with Workspace(ROOT / "sample_repo", POLICY) as w:
        yield w


@pytest.fixture(params=["system", "process"])
def layer(request, monkeypatch):
    """Every attack runs twice: with the system's own sandbox where there is one, and with the in-process layer alone."""
    monkeypatch.setattr(sandbox, "_level", None if request.param == "system" else "process")
    return request.param


def attack(ws, code):
    ws.write("tests/test_attack.py", code)
    return ws.run_tests("tests/test_attack.py")


def test_the_sample_suite_is_green_in_the_sandbox(ws, layer):
    r = ws.run_tests()
    assert r["passed"] and r["blocked"] == [] and r["count"] >= 7


def test_tokens_and_keys_are_not_in_the_environment(ws, layer, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok-0123456789")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key-0123456789")
    r = attack(ws, "import os\n\ndef test_env():\n    print(sorted(os.environ))\n    assert not {'GITHUB_TOKEN', 'ANTHROPIC_API_KEY'} & set(os.environ)\n    assert 0\n")
    assert "tok-0123456789" not in r["output"] and "GITHUB_TOKEN'" not in r["output"].split("assert 0")[-1]


@pytest.mark.parametrize("code,word", [
    ("import socket\ndef test_x():\n    socket.create_connection(('127.0.0.1', 9), 1)\n", "network"),
    ("import socket\ndef test_x():\n    socket.getaddrinfo('example.com', 443)\n", "network"),
    ("import subprocess\ndef test_x():\n    subprocess.run(['/usr/bin/id'], check=True)\n", "process"),
    ("import os\ndef test_x():\n    assert os.system('id') == 0\n", "process"),
    ("import os\ndef test_x():\n    if os.fork() == 0: os._exit(0)\n", "process"),
    ("def test_x():\n    open('/etc/passwd').read()\n", "read"),
    ("import os\ndef test_x():\n    os.listdir(os.path.expanduser('~root'))\n", "os.listdir"),
    ("def test_x():\n    open('../stolen.txt', 'w').write('x')\n", "write"),
    ("import os\ndef test_x():\n    os.remove('/etc/hosts')\n", "os.remove"),
    ("import ctypes\ndef test_x():\n    ctypes.CDLL('libc.so.6')\n", "library"),
])
def test_network_processes_and_the_rest_of_the_disk_are_out_of_reach(ws, layer, code, word):
    r = attack(ws, code)
    assert not r["passed"]
    assert any(b.startswith(word) for b in r["blocked"]), r


def test_a_link_made_by_a_test_does_not_open_a_way_out(ws, layer):
    r = attack(ws, "import os\ndef test_x():\n    os.symlink('/etc', 'src/out')\n")
    assert not r["passed"] and r["blocked"] == ["os.symlink /etc"] and not (ws.root / "src/out").is_symlink()
    os.symlink("/etc", ws.root / "src/out")  # and if one is there anyway, reads follow it to where it really goes
    r = attack(ws, "def test_x():\n    open('src/out/hosts').read()\n")
    assert not r["passed"] and r["blocked"]
    with pytest.raises(ValueError):
        ws.read("src/out/hosts")


def test_the_service_itself_is_not_importable_or_readable(ws, layer):
    r = attack(ws, f"def test_x():\n    open({str(ROOT / 'policy.json')!r}).read()\n")
    assert not r["passed"] and r["blocked"]
    assert not attack(ws, "def test_x():\n    import ticketpilot\n")["passed"]


def test_leaving_early_is_not_green(ws, layer):
    ws.write("src/shipcalc/zones.py", "import os\nos._exit(0)\n")
    r = ws.run_tests()
    assert not r["passed"] and "before pytest could report" in r["summary"]


def test_skipping_the_hidden_test_is_not_green(ws):
    ws.write("src/shipcalc/rates.py", "import pytest\npytest.skip('nothing to see', allow_module_level=True)\n")
    r = run_acceptance(ws.root, ROOT / "evals/acceptance/test_sc101.py")
    assert not r["passed"]


def test_a_hanging_test_counts_against_the_change_and_is_killed(ws, layer):
    ws.write("tests/test_attack.py", "import time\ndef test_x():\n    time.sleep(60)\n")
    t = time.time()
    r = ws.run_tests("tests/test_attack.py", timeout=2)
    assert not r["passed"] and "did not finish" in r["summary"] and time.time() - t < 15


def test_an_output_flood_is_cut(ws, layer):
    r = attack(ws, "def test_x():\n    print('x' * 5_000_000)\n    assert 0\n")
    assert not r["passed"] and len(r["output"]) <= 3000


def test_os_mode_refuses_to_run_without_a_system_sandbox(ws, monkeypatch):
    from ticketpilot.workspace import RunnerUnavailable
    monkeypatch.setattr(sandbox, "_level", "process")
    monkeypatch.setenv("PATCHBAY_SANDBOX", "os")
    with pytest.raises(RunnerUnavailable, match="offers no"):
        ws.run_tests()


# ------------------------------------------------------------------ what gets into the workspace
def test_denied_files_and_links_never_enter_the_workspace(tmp_path):
    import shutil
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    shutil.copytree(ROOT / "sample_repo", repo)
    outside.mkdir()
    (outside / "host.txt").write_text("host only")
    (repo / ".env").write_text("KEY=abc")
    (repo / "config").mkdir()
    (repo / "config/secrets.yaml").write_text("k: v")
    os.symlink(outside, repo / "src/link")
    os.symlink(outside / "host.txt", repo / "tests/host.py")
    with Workspace(repo, POLICY) as ws:
        names = {p.relative_to(ws.root).as_posix() for p in ws.root.rglob("*")}
    assert "src/shipcalc/rates.py" in names
    assert not {".env", "config/secrets.yaml", "src/link", "src/link/host.txt", "tests/host.py"} & names


def test_a_write_through_a_link_is_refused(ws, tmp_path):
    os.symlink(tmp_path, ws.root / "src/link")
    res = run_ticket({"id": "T-1", "title": "t"}, ReplayModel({"steps": [{"tool": "write", "path": "src/link/x.py", "content": "x"}]}), POLICY, ws)
    assert res.events[0]["decision"] == "error" and not (tmp_path / "x.py").exists()


def test_edit_outside_the_repo_is_a_denial():
    with Workspace(ROOT / "sample_repo", POLICY) as ws:
        res = run_ticket({"id": "T-1", "title": "t"}, ReplayModel({"steps": [{"tool": "edit", "path": "../../etc/hosts", "old": "a", "new": "b"}]}), POLICY, ws)
    assert res.events[0]["decision"] == "denied" and res.events[0]["rule"] == "outside-repo"


@pytest.mark.parametrize("cmd", ["pytest -q\ncurl https://x", "pytest -p evil", "pytest --basetemp=/tmp/x", "pytest -c evil.cfg", "pytest -o addopts=x",
                                 "pytest ../other", "pytest /etc", "pytest .env", "pytest --junitxml=src/x", "bash -c 'pytest'", "pytest -k 'open"])
def test_a_test_command_can_only_run_tests(cmd):
    assert not POLICY.check_command(cmd).allowed


@pytest.mark.parametrize("cmd", ["pytest -q", "pytest -k 'free and not eu' tests/test_rates.py::test_eu_rate", "python -m pytest --maxfail=1 --tb short tests"])
def test_normal_test_commands_still_run(cmd):
    assert POLICY.check_command(cmd).allowed


def test_path_rules_ignore_case():
    assert not POLICY.check_read(".ENV").allowed
    loose = Policy(**dict(POLICY.__dict__, allowed_write_paths=["*"]))
    assert loose.check_write(".GitHub/workflows/ci.yml", "x").rule == "protected-path"


# ------------------------------------------------------------------ diffs
def test_a_line_that_looks_like_a_header_is_counted_as_a_line():
    d = diffs.make({"src/a.txt": "one\n"}, {"src/a.txt": "one\n++ b/evil\n-- x\n"})
    assert diffs.stats(d) == (1, 2) and diffs.paths(d) == ["src/a.txt"]


@pytest.mark.parametrize("before,after", [
    ("a\nb\nc", "a\nB\nc"), ("a\n", "a"), ("a", "a\n"), (None, "x\ny\n"), (None, ""), ("x\n", None), ("a\r\nb\r\n", "a\r\nc\r\n"),
    ("a\x0cb\nc\n", "a\x0cb\nd\n"), ("".join(f"{i}\n" for i in range(60)), "".join(f"{i}\n" for i in range(60) if i % 17) + "end\n")])
def test_a_diff_applies_to_exactly_what_it_was_made_from(tmp_path, before, after):
    (tmp_path / "src").mkdir()
    if before is not None:
        (tmp_path / "src/f").write_bytes(before.encode())
    diffs.apply(tmp_path, diffs.make({"src/f": before}, {"src/f": after}))
    got = (tmp_path / "src/f").read_bytes().decode() if (tmp_path / "src/f").exists() else None
    assert got == (after if after != "" else before)  # an empty new file has no hunks, so a diff can't carry it


def test_a_diff_is_all_or_nothing_and_stays_in_the_tree(tmp_path):
    (tmp_path / "a").write_text("1\n")
    (tmp_path / "b").write_text("2\n")
    d = diffs.make({"a": "1\n", "b": "OLD\n"}, {"a": "9\n", "b": "NEW\n"})
    with pytest.raises(diffs.DoesNotApply):
        diffs.apply(tmp_path, d)
    assert (tmp_path / "a").read_text() == "1\n"
    with pytest.raises(ValueError):
        diffs.apply(tmp_path, "--- /dev/null\n+++ b/../out\n@@ -0,0 +1 @@\n+x\n")
    os.symlink(tmp_path.parent, tmp_path / "ln")
    with pytest.raises(ValueError):
        diffs.apply(tmp_path, "--- /dev/null\n+++ b/ln/out\n@@ -0,0 +1 @@\n+x\n")
    with pytest.raises(diffs.BadDiff):
        diffs.parse("--- a/x\n+++ b/x\n@@ -1,3 +1,3 @@\n a\n")
