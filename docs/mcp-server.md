# SEH Model Context Protocol (MCP) Server

`seh-mcp` exposes SEH's deterministic read-only inspection, bounded context slicing, validation, parametric budget/trade analysis, and draft-only planning functions over standard **MCP JSON-RPC 2.0 stdio** with zero extra external dependencies.

## Governance Boundaries
- **Included (19 Safe Read-Only & Draft/Artifact Tools):** `seh_inspect`, `seh_impact`, `seh_context_slice`, `seh_validate_records`, `seh_model_status`, `seh_show_run`, `seh_audit_workcopy`, `seh_evaluate_budgets`, `seh_evaluate_trades`, `seh_explore`, `seh_plan_layer`, `seh_plan_refactor`, `seh_extract_icd`, `seh_export_reqif`, `seh_import_reqif`, `seh_verify_audit_chain`, `seh_lint_architecture`, `seh_codesign_analyze`, `seh_compare_alternatives`.
- **Excluded by Design:** `apply-change`, `update-model`, `review-run`, and `promote-baseline` are intentionally NOT exposed as autonomous MCP tools so model mutations and human review attestations remain explicit, auditable CLI steps per [AGENTS.md](../AGENTS.md).
- **Resources (4):** `seh://config/model`, `seh://config/publication`, `seh://docs/modelling-guideline`, `seh://model/summary`.
- **Copilot Prompts (5, via `prompts/list` & `prompts/get`):** `seh_elicit_need`, `seh_decompose_layer`, `seh_compare_alternatives`, `seh_impact_review`, `seh_quality_remediation`.

## Run Locally

```powershell
.\.venv\Scripts\seh-mcp.exe --project-root /path/to/seh
# or:
.\.venv\Scripts\python.exe -m seh.mcp_server --project-root /path/to/seh
```

## Example MCP Client Configuration (Antigravity / VS Code / Codex / Claude Code)

```json
{
  "mcpServers": {
    "seh": {
      "command": "/path/to/seh/.venv/bin/python",
      "args": ["-m", "seh.mcp_server", "--project-root", "/path/to/seh"]
    }
  }
}
```

## Context Slicing on Large Models
Use `seh_context_slice` with either `requirement_id` + `records_path` or `model_ids` (plus `depth: 1..3` and `max_nodes`) to extract only the relevant subgraph, native relationships, and linked evidence instead of loading all 5,000+ model objects into an LLM prompt.
