# Contributing to SEH

Thank you for your interest in contributing to the **Systems Engineering Harness (SEH)**!

## Engineering Principles

1. **Deterministic & Bounded Model Edits:** Semantic Capella mutations must go through supported `py-capellambse` APIs on isolated workcopies — never patch native model XML directly as a normal write path.
2. **Preserve Identity & Manual Edits:** Stable UUIDs, relative references, and manual Capella edits must be preserved and tested for idempotency and rollback.
3. **Honest Engineering Evidence:** Distinguish stakeholder needs, draft requirements, assumptions, decisions, and verified facts. Never fabricate human approvals, test outcomes, or native Capella validation results.
4. **Keep the Default Project Minimal:** The default shipped project under `model/Generic System/` stays small, domain-agnostic (3 elements per view), and 0-error validated in Capella 7.1.0. Optional domain examples belong under `examples/` (with large third-party models fetched via script rather than tracked on `main`).

## Development setup

Follow the [quickstart](README.md#quickstart) on Windows, Linux or macOS. To run the same checks as CI, activate the environment using the command for your shell.

```powershell
.\.venv\Scripts\Activate.ps1
```

```bash
source .venv/bin/activate
```

## Local checks before opening a pull request

```sh
python -m ruff check src tests scripts tools/build_plugins.py
python -m mypy src/seh
python -m pytest -q
python -m seh.ci check --output reports/ci
python scripts/demo.py
```

Start with `python -m pytest -q tests/unit/test_generic_starter_project.py` for a focused test. Run `pytest -rs` to see why optional tests were skipped. The [IFE sample](examples/ife/README.md) and [reporting tools](docs/reporting.md) enable additional integration tests.

New modules under `src/seh/` should include full type annotations and be added to the strict `[[tool.mypy.overrides]]` list in `pyproject.toml`.

## Submitting Changes

1. Branch from `main` with a focused change scope.
2. Add unit/integration tests covering happy paths, invalid references, identity preservation, and edge cases.
3. Keep `model/Generic System/` unmodified unless intentionally updating the starter fixture via `scripts/build_generic_project.py` (with manifest and native validation re-verified).
4. Open a pull request using the PR template and ensure all CI checks pass.
