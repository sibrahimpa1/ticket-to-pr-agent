"""The same calls on main and on the change: what is found, what is left out, and what the agent is asked."""
import pytest

from ticketpilot import behaviour, diffs, review

from conftest import fork_demo
from test_review import comment, later

MAIN = {"src/shop/__init__.py": "", "src/shop/price.py": "import random\n\nLIMIT = 50.0\n\n\ndef fee(total, country):\n    if total > LIMIT:\n        return 0.0\n    return 5.0\n\n\ndef lucky(n):\n    return random.random()\n\n\ndef _hidden(n):\n    return n\n",
        "tests/test_price.py": "from shop.price import fee, lucky\n\n\ndef test_fee():\n    assert fee(10.0, 'US') == 5.0\n\n\ndef test_lucky():\n    assert lucky(1) < 1\n",
        "conftest.py": "import os, sys\nsys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))\n"}


def compare(tmp_path, change, names=("fee", "lucky", "_hidden"), tests=None):
    after = dict(MAIN)
    after["src/shop/price.py"] = change(MAIN["src/shop/price.py"])
    if tests:
        after["tests/test_price.py"] += tests
    for folder, files in (("main", MAIN), ("tree", after)):
        for name, text in files.items():
            p = tmp_path / folder / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
    return behaviour.compare(tmp_path / "main", tmp_path / "tree", diffs.make(MAIN, after), set(names))


def test_the_edge_a_change_moves_is_found(tmp_path):
    b = compare(tmp_path, lambda t: t.replace("total > LIMIT", "total >= LIMIT"))
    assert [(r["call"], r["before"], r["after"], r["tested"]) for r in b["rows"]] == [("fee(50.0, 'US')", "5.0", "0.0", False)]
    assert (b["rows"][0]["file"], b["rows"][0]["line"]) == ("src/shop/price.py", 7) and b["untested"] == 1


def test_a_call_a_test_makes_is_marked_tested(tmp_path):
    b = compare(tmp_path, lambda t: t.replace("total > LIMIT", "total >= LIMIT"), tests="\n\ndef test_edge():\n    assert fee(50.0, 'US') == 0.0\n")
    assert b["untested"] == 0 and b["rows"][0]["tested"] and "fee(50.0, 'US')" in b["tested"]


def test_a_refactor_changes_nothing(tmp_path):
    b = compare(tmp_path, lambda t: t.replace("    if total > LIMIT:\n        return 0.0\n    return 5.0", "    return 0.0 if total > LIMIT else 5.0"))
    assert "fee(10.0, 'US')" in b["equal"] and "fee(50.0, 'US')" in b["equal"]
    assert b["changed"] == 0 and b["rows"] == [] and b["compared"] > 5 and "fee" in b["same"]


def test_results_that_do_not_repeat_are_left_out(tmp_path):
    b = compare(tmp_path, lambda t: t.replace("random.random()", "random.random() / 2"))
    assert not any("lucky" in r["call"] for r in b["rows"])


def test_a_new_argument_has_no_before(tmp_path):
    b = compare(tmp_path, lambda t: t.replace("def fee(total, country):", "def fee(total, country, vip=False):").replace("total > LIMIT", "vip or total > LIMIT"),
                tests="\n\ndef test_vip():\n    assert fee(10.0, 'US', vip=True) == 0.0\n")
    assert [(r["call"], r["before"], r["after"], r["tested"]) for r in b["rows"]] == [("fee(10.0, 'US', True)", None, "0.0", True)]


def test_code_that_breaks_the_probe_leaves_the_card_empty(tmp_path):
    assert compare(tmp_path, lambda t: t + "\n\nimport os\nif os.path.isdir('patchbay_probe'):\n    os._exit(0)\n") is None
    assert behaviour.compare(tmp_path / "main", tmp_path / "tree", "", set()) is None


@pytest.fixture
def svc():
    s = fork_demo()
    yield s
    s.close()


def test_the_clash_of_the_demo_can_be_seen_before_the_queue(svc):
    rows = svc.pr("SC-111")["evidence"]["behaviour"]["rows"]
    assert any("'us'" in r["call"] and r["before"] == "23.2" and r["after"] == "raises ValueError" and not r["tested"] for r in rows)
    b = svc.pr("SC-112")["evidence"]["behaviour"]
    assert b["same"] == ["invoice_total"] and any(r["before"] is None for r in b["rows"])


def test_an_untested_result_goes_to_the_agent_as_a_comment(svc):
    r = next(x for x in svc.pr("SC-111")["evidence"]["behaviour"]["rows"] if not x["tested"])
    ask = {"file": r["file"], "line": r["line"], "call": r["call"], "text": "Add a test."}
    for wrong in ({"call": "shipping_cost(9)"}, {"call": 3}, {"line": comment(svc, "SC-111", "raise ValueError")["line"]}):
        with pytest.raises(ValueError):
            svc.request_changes("noor", "SC-111", [dict(ask, **wrong)])
    svc.request_changes("noor", "SC-111", [ask])
    later(svc)
    pr = svc.pr("SC-111")
    assert pr["comments"][-1]["status"] == ("addressed" if r["call"] in review.settled_calls(pr["evidence"]) else "untouched")


@pytest.mark.parametrize("tested, status", [(["f(1)"], "addressed"), ([], "untouched")])
def test_only_a_test_that_makes_the_call_settles_it(tested, status):
    c = {"file": "a.py", "side": "new", "line": 1, "quote": "x", "case": None, "call": "f(1)", "status": "sent"}
    assert review.settle([c], diffs.make({"a.py": "x\n"}, {"a.py": "y\n"}), [], tested)[0]["status"] == status
