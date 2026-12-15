## Summary
- Describe the change and motivation.

## Engineering & Governance Checklist
- [ ] `ruff check src tests scripts tools/build_plugins.py` passes
- [ ] `mypy src/seh` passes
- [ ] `pytest -q` passes
- [ ] No reference fixture (`model/Generic System/`) modified unintentionally
- [ ] No local machine paths, credentials, or third-party binary fixtures introduced
- [ ] Human review / native Capella validation status accurately stated (never fabricated)
