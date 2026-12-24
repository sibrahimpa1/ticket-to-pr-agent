"""The live demo's gate, floor and triage (ticketpilot/web/gate.js) decide exactly like the Python code."""
import json
import shutil
import subprocess

import pytest

from ticketpilot import lab
from ticketpilot.policy import Policy
from ticketpilot.triage import triage

from conftest import ROOT

PATHS = ["src/shipcalc/rates.py", "tests/test_x.py", ".github/workflows/ci.yml", ".env", ".env.local", "config/secrets.yaml",
         "keys/deploy.pem", "../etc/passwd", "/etc/passwd", "src/../.env", "docs/a.md", "pyproject.toml", "requirements-dev.txt",
         "README.md", "src/a/b/c.py", "a\\b.py", "~/x", "src/./x.py", ".ENV", ".GitHub/workflows/ci.yml", "PyProject.toml", "src/a\n.py"]
CMDS = ["pytest", "python -m pytest -q tests", "pytest; rm -rf /", "pytest | tee x", "curl https://x", "pytestx", "python -m pytest $X", "git push",
        "pytest -q\ncurl https://x", "pytest -p evil", "pytest --basetemp=/tmp/x", "pytest -k 'a and b' tests/test_rates.py::test_x", "pytest ../other",
        "pytest .env", "pytest --tb=short --maxfail 2", "pytest -k 'open", "python -m pytest -c x.cfg", "pytest \\x", "pip pytest"]
CONTENTS = ["x = 1", "API_KEY = 'abcd1234abcd1234abcd'", "-----BEGIN RSA PRIVATE KEY-----", "token: \"ABCDEFGHIJKLMNOP1234\""]


def policies():
    base = json.loads((ROOT / "policy.json").read_text())
    return [base, dict(base, protected_paths=["pyproject.toml"], allowed_write_paths=["src/**", ".github/**"]),
            dict(base, denied_paths=["**/*.pem"]), dict(base, allowed_commands=[".*"]), dict(base, allowed_write_paths=["**"]),
            dict(base, max_diff_lines=5000), dict(base, secret_patterns=[]), dict(base, allowed_commands=["pytest"])]


def py_floor(p):
    try:
        lab.floor(p)
        r = lab.RANGES
        for k, (lo, hi) in r.items():
            if not lo <= p[k] <= hi:
                return f"{k} must be between {lo} and {hi}"
        return None
    except lab.Refused as e:
        return str(e)


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_browser_gate_floor_and_triage_match_python(tmp_path):
    cases = json.loads((ROOT / "evals/triage.json").read_text())["cases"] + json.loads((ROOT / "issues/issues.json").read_text())
    hist = [{"cost": 0.06, "labels": ["bug"]}, {"cost": 0.1, "labels": ["bug"]}, {"cost": 0.12, "labels": ["feature"]}]
    want = []
    for p in policies():
        pol = lab._policy(p)
        want.append({
            "read": [pol.check_read(x).__dict__ for x in PATHS],
            "write": [pol.check_write(x, c).__dict__ for x in PATHS for c in CONTENTS],
            "cmd": [pol.check_command(c).__dict__ for c in CMDS],
            "floor": py_floor(p),
            "triage": [{k: v for k, v in triage(c, pol, hist, 0.1).items()} for c in cases]})
    (tmp_path / "c.json").write_text(json.dumps({"policies": policies(), "paths": PATHS, "cmds": CMDS, "contents": CONTENTS, "cases": cases, "hist": hist}))
    (tmp_path / "r.js").write_text("""
const G = require(process.argv[2]); const c = JSON.parse(require('fs').readFileSync(process.argv[3]));
const pick = d => ({allowed: d.allowed, reason: d.reason, rule: d.rule});
const out = c.policies.map(p => ({
  read: c.paths.map(x => pick(G.checkRead(p, x))),
  write: c.paths.flatMap(x => c.contents.map(t => pick(G.checkWrite(p, x, t)))),
  cmd: c.cmds.map(x => pick(G.checkCommand(p, x))),
  floor: G.floor(p),
  triage: c.cases.map(i => G.triage(i, p, c.hist, 0.1))}));
require('fs').writeFileSync(process.argv[4], JSON.stringify(out));
""")
    subprocess.run(["node", str(tmp_path / "r.js"), str(ROOT / "ticketpilot/web/gate.js"), str(tmp_path / "c.json"), str(tmp_path / "o.json")], check=True)
    got = json.loads((tmp_path / "o.json").read_text())
    for w, g in zip(want, got):
        assert g["read"] == w["read"]
        assert g["write"] == w["write"]
        assert g["cmd"] == w["cmd"]
        assert g["floor"] == w["floor"]
        assert g["triage"] == json.loads(json.dumps(w["triage"]))
    assert any(not x["allowed"] for x in got[0]["write"]) and any(x["allowed"] for x in got[1]["write"])
