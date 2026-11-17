# Working in this repository

## Rules
- Change only what the issue asks. One issue, one draft pull request.
- Every behaviour change gets a test in `tests/` that fails without the change.
- Run `pytest -q` before you say you are done. Never open a PR on red tests.
- Do not edit `.github/`, `pyproject.toml` or `requirements*.txt`. Say what should change and let a person do it.
- Never read `.env` files or write keys, tokens or passwords into code. Read credentials from environment variables.
- No `git push`, no network calls. A person reviews and merges every PR.

## Layout
- `src/shipcalc/`: the library. `rates.py` prices parcels, `zones.py` maps countries to zones, `invoice.py` rounds money.
- `tests/`: pytest suite. `conftest.py` puts `src/` on the path.

## When you are stuck
After three failed test runs, stop. Write down what you tried and what you think the real problem is.
