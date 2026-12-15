# Inspect and explain the architecture

User task: Explain the relevant architecture for <capability>.

1. Read AGENTS.md and config/model.toml.
2. Run `.venv/Scripts/seh.exe inspect --json` for the reference. Identify relevant functions/components by actual UUID, not a guessed name match accepted as traceability.
3. Run `impact UUID --depth 2` (add `--workcopy NAME` when reviewing saved manual changes).
4. Explain observed model facts with IDs, explicit references and source revision. Label structural neighbors as review candidates. Report unknowns and library limitations.
5. Do not edit models during inspection.
