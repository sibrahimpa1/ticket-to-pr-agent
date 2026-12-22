"""A throwaway copy of the target repo where the agent's edits land and tests really run."""
from __future__ import annotations

import difflib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc")
# The command that runs the tests. Tests can point it elsewhere to drill a broken runner.
RUNNER = [sys.executable, "-m", "pytest"]


class RunnerUnavailable(RuntimeError):
    """The test runner itself could not run (not installed, crashed, timed out). Not the change's fault:
    the run is retried as a job instead of counting as a failed attempt by the agent."""


def runner_problem(returncode: int, stdout: str, stderr: str) -> str | None:
    """Why a test run says nothing about the code, or None if its result counts.
    pytest exit codes: 0 passed, 1 tests failed, 2 interrupted (e.g. a collection error in the
    change), 3 internal error, 4 usage error, 5 no tests collected."""
    text = stdout + stderr
    if "No module named pytest" in text:
        return "pytest is not installed in the runner"
    if returncode == 3:
        return "pytest crashed with an internal error"
    if returncode == 4:
        return "pytest could not start (usage error)"
    return None


class Workspace:
    def __init__(self, source: str | Path):
        self.source = Path(source)
        self.root = Path(tempfile.mkdtemp(prefix="ticketpilot-"))
        shutil.copytree(self.source, self.root, dirs_exist_ok=True, ignore=IGNORE)
        self.original: dict[str, str] = {}

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def __enter__(self) -> "Workspace":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _path(self, rel: str) -> Path:
        return self.root / rel

    def exists(self, rel: str) -> bool:
        return self._path(rel).is_file()

    def read(self, rel: str) -> str:
        return self._path(rel).read_text()

    def preview_edit(self, rel: str, old: str, new: str) -> str:
        """Content after replacing exactly one occurrence of old. Raises ValueError otherwise."""
        text = self.read(rel)
        count = text.count(old)
        if count != 1:
            raise ValueError(f"expected exactly one match in {rel}, found {count}")
        return text.replace(old, new, 1)

    def write(self, rel: str, content: str) -> None:
        path = self._path(rel)
        if rel not in self.original:
            self.original[rel] = path.read_text() if path.exists() else ""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def changed_files(self) -> list[str]:
        return sorted(rel for rel, before in self.original.items() if self.read(rel) != before)

    def diff(self, extra: dict | None = None) -> str:
        """Unified diff of all changes; extra = {path: content} previews a pending write."""
        state = {rel: self.read(rel) for rel in self.original}
        before = dict(self.original)
        for rel, content in (extra or {}).items():
            before.setdefault(rel, self.read(rel) if self.exists(rel) else "")
            state[rel] = content
        out = []
        for rel in sorted(state):
            if state[rel] == before[rel]:
                continue
            a = "/dev/null" if before[rel] == "" else f"a/{rel}"
            out.extend(difflib.unified_diff(
                before[rel].splitlines(keepends=True), state[rel].splitlines(keepends=True),
                fromfile=a, tofile=f"b/{rel}"))
        return "".join(line if line.endswith("\n") else line + "\n" for line in out)

    @staticmethod
    def diff_stats(diff: str) -> tuple[int, int]:
        files = sum(1 for line in diff.splitlines() if line.startswith("+++ "))
        lines = sum(1 for line in diff.splitlines()
                    if line[:1] in "+-" and not line.startswith(("+++", "---")))
        return files, lines

    def run_tests(self, target: str = "tests", timeout: int = 120) -> dict:
        """Run the tests for real. A runner that can't run raises RunnerUnavailable."""
        try:
            proc = subprocess.run(
                [*RUNNER, "-q", "-p", "no:cacheprovider", target],
                cwd=self.root, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError as exc:
            raise RunnerUnavailable(f"test runner not found: {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise RunnerUnavailable(f"test run timed out after {timeout}s") from exc
        problem = runner_problem(proc.returncode, proc.stdout, proc.stderr)
        if problem:
            raise RunnerUnavailable(problem)
        # Timings and the temp path change on every run; drop them so results compare and the page rebuilds the same.
        out = re.sub(r" in \d+\.\d+s", "", proc.stdout.replace(str(self.root) + "/", ""))
        lines = [line for line in out.strip().splitlines() if line.strip()]
        return {"passed": proc.returncode == 0, "summary": lines[-1] if lines else "", "output": out[-3000:]}
