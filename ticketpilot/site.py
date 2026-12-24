"""The page: one self-contained HTML file, inline CSS and JS, no CDNs.

With data built in it is the static demo: the service's state on its demo Monday (service.demo_review), the
offline scorecard, and real test results for everything a visitor can do (oracle.py). Without data the service
serves the same file at `/` and it works on the live API."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = Path(__file__).resolve().parent / "web"
SETUP_FILES = ["CLAUDE.md", ".claude/settings.json", ".claude/hooks/guard.py",
               ".claude/skills/ticket-to-pr/SKILL.md", ".claude/agents/reviewer.md", ".claude/agents/test-writer.md"]


def page(data=None) -> str:
    """The page as one file. Without data it asks the service it was loaded from, with an API key."""
    text = json.dumps(data).replace("<", "\\u003c")  # no text in the data can end or open a script
    script = "\nconst DATA = " + text + ";\n" + "\n".join((WEB / f).read_text() for f in ("gate.js", "review.js", "app.js"))
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    return (TEMPLATE.replace("/*__CSS__*/", (WEB / "style.css").read_text())
            .replace("__CSP__", CSP % digest).replace("/*__SCRIPT__*/", script))


def setup_files(root: Path = ROOT) -> dict:
    return {f: (root / "team-setup" / f).read_text() for f in SETUP_FILES if (root / "team-setup" / f).is_file()}


def build(card: dict, out: Path, root: Path = ROOT) -> Path:
    from . import oracle, state
    from .evals import triage_eval
    from .platform import logs
    from .service import demo_review
    logs.RECENT.clear()
    svc = demo_review()
    try:
        data = {"card": dict(card, triage_eval=triage_eval(root)), "setup": setup_files(root), "svc": state.view(svc), "oracle": oracle.build(svc)}
    finally:
        svc.close()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(data))
    return out


CSP = "default-src 'none'; script-src 'sha256-%s'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'"
TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Review, test together and merge pull requests written by a coding agent. Demo on sample data.">
<title>Patchbay</title>
<style>
/*__CSS__*/
</style>
</head>
<body>
<header class="face">
  <a class="mark" href="#review">Patchbay</a>
  <nav id="nav" aria-label="Sections"></nav>
  <p class="src"><span id="src"></span><a href="https://github.com/sibrahimpa1/ticket-to-pr-agent">GitHub</a></p>
</header>
<main id="app" tabindex="-1"></main>
<div id="toast" role="status" aria-live="polite"></div>
<script>/*__SCRIPT__*/</script>
</body>
</html>
"""
