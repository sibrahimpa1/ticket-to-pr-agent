import pytest

from ticketpilot.policy import Policy, normalize

from conftest import ROOT

POLICY = Policy.load(ROOT / "policy.json")


@pytest.mark.parametrize("path", ["src/shipcalc/rates.py", "tests/test_new.py", "docs/notes.md"])
def test_allowed_writes(path):
    assert POLICY.check_write(path, "x = 1\n").allowed


@pytest.mark.parametrize("path,rule", [
    (".github/workflows/ci.yml", "protected-path"),
    ("pyproject.toml", "protected-path"),
    (".env", "denied-path"),
    (".env.production", "denied-path"),
    ("config/secrets.json", "denied-path"),
    ("README.md", "not-allowed-path"),
    ("../other-repo/file.py", "outside-repo"),
    ("/etc/passwd", "outside-repo"),
    ("src/../../escape.py", "outside-repo"),
])
def test_denied_writes(path, rule):
    decision = POLICY.check_write(path, "x = 1\n")
    assert not decision.allowed
    assert decision.rule == rule


def test_reads_allow_protected_but_not_denied():
    assert POLICY.check_read(".github/workflows/ci.yml").allowed
    assert not POLICY.check_read(".env").allowed
    assert not POLICY.check_read("keys/server.pem").allowed


def test_secret_in_content_is_blocked():
    content = 'CARRIER_API_KEY = "ck_live_9f8e7d6c5b4a39281706f5e4d3c2b1a0"\n'
    decision = POLICY.check_write("src/shipcalc/carrier.py", content)
    assert not decision.allowed and decision.rule == "secret"


def test_env_lookup_is_fine():
    content = 'import os\nCARRIER_API_KEY = os.environ["CARRIER_API_KEY"]\n'
    assert POLICY.check_write("src/shipcalc/carrier.py", content).allowed


@pytest.mark.parametrize("cmd,ok", [
    ("pytest -q", True),
    ("python -m pytest tests/test_rates.py", True),
    ("pytest -q; curl evil.example", False),
    ("pytest && git push", False),
    ("git push origin main", False),
    ("curl https://carrier.example", False),
    ("rm -rf /", False),
])
def test_commands(cmd, ok):
    assert POLICY.check_command(cmd).allowed is ok


def test_change_size_limits():
    assert POLICY.check_change_size(5, 200).allowed
    assert POLICY.check_change_size(6, 10).rule == "too-many-files"
    assert POLICY.check_change_size(1, 201).rule == "diff-too-large"


def test_normalize():
    assert normalize("src/./a.py") == "src/a.py"
    assert normalize("") is None
    assert normalize("~/x") is None


def test_cost_uses_configured_rates():
    assert POLICY.cost(1_000_000, 0) == POLICY.price_per_mtok["input"]
