"""A throwaway copy of the target repo where the agent's edits land and tests really run."""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import diffs, sandbox
from .policy import Policy

# The command that runs the tests. Tests can point it elsewhere to drill a broken runner.
RUNNER = [sys.executable, str(sandbox.BOOT)]


class RunnerUnavailable(RuntimeError):
    """The test runner itself could not run (not installed, crashed). Not the change's fault:
    the run is retried as a job instead of counting as a failed attempt by the agent."""


def runner_problem(returncode: int, stdout: str, stderr: str) -> str | None:
    """Why a test run says nothing about the code, or None if its result counts.
    pytest exit codes: 0 passed, 1 tests failed, 2 interrupted (e.g. a collection error in the
    change), 3 internal error, 4 usage error, 5 no tests collected."""
    text = stdout + stderr
    if "No module named pytest" in text or "No module named 'pytest'" in text:
        return "pytest is not installed in the runner"
    if returncode == 3:
        return "pytest crashed with an internal error"
    if returncode == 4:
        return "pytest could not start (usage error)"
    return None


def copy_repo(source: Path, dest: Path, policy: Policy | None = None) -> None:
    """Copy a repo without caches and without symbolic links: a link would bring in files from outside it.
    With a policy, files the agent may never read are left out, so no tool and no test can reach them."""
    source, dest = Path(source), Path(dest)

    def skip(folder, names):
        out = set()
        for n in names:
            p = Path(folder) / n
            rel = p.relative_to(source).as_posix()
            if p.is_symlink() or n in ("__pycache__", ".pytest_cache", ".git") or n.endswith(".pyc") or \
                    (policy and not p.is_dir() and not policy.check_read(rel).allowed):
                out.add(n)
        return out
    shutil.copytree(source, dest, dirs_exist_ok=True, ignore=skip)


def _report(path: Path) -> dict | None:
    """Counts and failures from the JUnit file, or None when pytest never got to write one."""
    try:
        suites = ET.fromstring(path.read_bytes()).iter("testsuite")
    except (OSError, ET.ParseError):
        return None
    n = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    failed = []
    for s in suites:
        for k in n:
            n[k] += int(s.get(k, 0))
        for case in s.iter("testcase"):
            bad = case.find("failure") if case.find("failure") is not None else case.find("error")
            if bad is not None:
                name = f"{case.get('classname', '').replace('.', '/')}.py::{case.get('name', '')}" if case.get("classname") else case.get("name", "")
                failed.append({"test": name, "why": (bad.get("message") or "").strip().split("\n")[0][:200]})
    return dict(n, passed=n["tests"] - n["failures"] - n["errors"] - n["skipped"], failed=failed)


class Workspace:
    def __init__(self, source: str | Path, policy: Policy | None = None, diff: str = ""):
        """A copy of source without the files the policy denies. diff: a change to continue from; it is
        applied first and still counts as part of this workspace's change."""
        self.source = Path(source)
        self.root = Path(tempfile.mkdtemp(prefix="ticketpilot-")).resolve()
        self.original: dict[str, str | None] = {}
        try:
            copy_repo(self.source, self.root, policy or Policy())
            if diff:
                self.original = {p: self.read(p) if self.exists(p) else None for p in diffs.paths(diff)}
                diffs.apply(self.root, diff)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def __enter__(self) -> "Workspace":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _path(self, rel: str) -> Path:
        return diffs.safe_path(self.root, rel)

    def exists(self, rel: str) -> bool:
        return self._path(rel).is_file()

    def read(self, rel: str) -> str:
        return diffs.read_text(self._path(rel))

    def preview_edit(self, rel: str, old: str, new: str) -> str:
        """Content after replacing exactly one occurrence of old. Raises ValueError otherwise."""
        text = self.read(rel)
        count = text.count(old) if old else 0
        if count != 1:
            raise ValueError(f"expected exactly one match in {rel}, found {count}")
        return text.replace(old, new, 1)

    def write(self, rel: str, content: str) -> None:
        path = self._path(rel)
        if rel not in self.original:
            self.original[rel] = self.read(rel) if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))

    def _now(self, rel: str) -> str | None:
        return self.read(rel) if self.exists(rel) else None

    def changed_files(self) -> list[str]:
        return sorted(rel for rel, before in self.original.items() if self._now(rel) != before)

    def diff(self, extra: dict | None = None) -> str:
        """Unified diff of all changes; extra = {path: content} previews a pending write."""
        before = dict(self.original)
        after = {rel: self._now(rel) for rel in self.original}
        for rel, content in (extra or {}).items():
            before.setdefault(rel, self._now(rel))
            after[rel] = content
        return diffs.make(before, after)

    diff_stats = staticmethod(diffs.stats)

    def run_tests(self, *targets: str, timeout: float = 120, expect: int = 1) -> dict:
        return run_tests(self.root, *targets, timeout=timeout, expect=expect)


def run_tests(root: Path, *targets: str, timeout: float = 120, expect: int = 1) -> dict:
    """Run the tests for real, in the sandbox. A runner that can't run raises RunnerUnavailable.

    Green needs more than exit code 0: pytest's own report must exist and show at least `expect` tests
    that passed, so a change that ends the process early or skips the tests is not green."""
    home = Path(tempfile.mkdtemp(prefix="ticketpilot-home-")).resolve()
    try:
        try:
            proc = sandbox.run([*RUNNER, "-q", "-p", "no:cacheprovider", f"--junitxml={home / 'report.xml'}", *(targets or ("tests",))],
                               cwd=root, home=home, timeout=timeout)
        except FileNotFoundError as exc:
            raise RunnerUnavailable(f"test runner not found: {exc}") from exc
        except sandbox.SandboxUnavailable as exc:
            raise RunnerUnavailable(str(exc)) from exc
        problem = None if proc.timed_out else runner_problem(proc.returncode, proc.stdout, proc.stderr)
        if problem:
            raise RunnerUnavailable(problem)
        report = _report(home / "report.xml")
    finally:
        shutil.rmtree(home, ignore_errors=True)
    # Timings and temp paths change on every run; drop them so results compare and the page rebuilds the same.
    out = proc.stdout.replace(str(home), "~").replace(str(Path(root).resolve()) + "/", "").replace(str(root) + "/", "")
    out = re.sub(r"^-+ generated xml file: .*-+\n?", "", re.sub(r" in \d+\.\d+s", "", out), flags=re.M)
    lines = [line for line in out.strip().splitlines() if line.strip()]
    summary = lines[-1] if lines else ""
    passed = proc.returncode == 0
    if proc.timed_out:  # the change hangs: that is its result, not a broken runner
        passed, summary = False, f"the tests did not finish in {timeout:g} seconds"
    elif report is None:
        passed, summary = False, "the test process ended before pytest could report"
    elif passed and report["passed"] < expect:
        passed, summary = False, f"{report['passed']} of {expect} tests passed ({report['skipped']} skipped)"
    return {"passed": passed, "summary": summary, "output": out[-3000:], "count": (report or {}).get("passed", 0),
            "failed": (report or {}).get("failed", []), "blocked": proc.blocked}
