"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 stdio server for SEH.

Exposes read-only inspection, bounded context slicing, validation, parametric
budget/trade evaluation, and draft-only planning tools with explicit MCP tool
annotations. Model-mutating and human-attestation commands (``apply-change``,
``review-run``, ``update-model``) are intentionally excluded from autonomous
MCP execution per ``AGENTS.md``.
"""
from __future__ import annotations

import argparse
from collections import deque
from importlib.metadata import version
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any, Callable, TextIO

from . import alternatives, architecture, budgets, cli, codesign, evidence, explorer, guided, icd, inspection, linter, live, maintenance, provenance, refactor, reqif, trades, variants, workflow

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "seh-mcp"


def _server_version() -> str:
    try:
        return version("seh")
    except Exception:
        return "0.1.0"


def context_slice(
    root: Path,
    *,
    workcopy: str | None = None,
    records_path: str | None = None,
    requirement_id: str | None = None,
    model_ids: list[str] | None = None,
    depth: int = 2,
    max_nodes: int = 120,
) -> dict[str, Any]:
    """Return a bounded subgraph around a requirement or seed UUIDs to keep LLM context small."""
    if not 1 <= depth <= 3:
        raise inspection.InspectionError("depth must be between 1 and 3")
    if not 1 <= max_nodes <= 1000:
        raise inspection.InspectionError("max_nodes must be between 1 and 1000")

    context = evidence.model_context(root, workcopy)
    nodes = context["nodes"]
    records = (
        json.loads(inspection.inside(root, records_path).read_text(encoding="utf-8-sig"))
        if records_path
        else None
    )

    seeds: list[str] = list(model_ids or [])
    linked_records: dict[str, Any] = {}
    if requirement_id:
        if records is None:
            raise inspection.InspectionError("records_path is required when slicing by requirement_id")
        reqs = [r for r in records.get("requirements", []) if r["id"] == requirement_id]
        if not reqs:
            raise inspection.InspectionError(f"Unknown requirement_id: {requirement_id}")
        req = reqs[0]
        links = [
            link
            for link in records.get("links", [])
            if link["record_id"] == requirement_id and link["status"] != "rejected"
        ]
        for link in links:
            if link["model_id"] in nodes:
                seeds.append(link["model_id"])
        linked_records = {
            "requirement": req,
            "needs": [n for n in records.get("needs", []) if n["id"] in req.get("need_ids", [])],
            "sources": [s for s in records.get("sources", []) if s["id"] in req.get("source_ids", [])],
            "assumptions": [a for a in records.get("assumptions", []) if a["id"] in req.get("assumption_ids", [])],
            "links": links,
        }

    seeds = list(dict.fromkeys(seeds))
    if not seeds:
        raise inspection.InspectionError("Supply at least one valid model_id or linked requirement_id")
    for uid in seeds:
        if uid not in nodes:
            raise inspection.InspectionError(f"Unknown semantic UUID: {uid}")

    adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for edge in context["edges"]:
        adjacency.setdefault(edge["source"], []).append((edge["target"], edge))
        adjacency.setdefault(edge["target"], []).append((edge["source"], edge))

    distances: dict[str, int] = {uid: 0 for uid in seeds}
    queue: deque[str] = deque(seeds)
    truncated = False
    while queue:
        current = queue.popleft()
        if distances[current] >= depth:
            continue
        for neighbor, _ in adjacency.get(current, []):
            if neighbor not in distances:
                if len(distances) >= max_nodes:
                    truncated = True
                    break
                distances[neighbor] = distances[current] + 1
                queue.append(neighbor)
        if truncated:
            break

    elements, relations, issues = architecture.project(context)
    selected = set(distances)
    sliced_nodes = [
        {
            **nodes[uid],
            "distance": distances[uid],
            "layer": elements.get(uid, {}).get("layer"),
            "category": elements.get(uid, {}).get("category"),
        }
        for uid in sorted(selected, key=lambda u: (distances[u], u))
    ]
    sliced_relations = [
        rel for rel in relations if rel["source"] in selected or rel["target"] in selected
    ]
    return {
        "workcopy": workcopy,
        "base_digest": context["base_digest"],
        "seeds": seeds,
        "depth": depth,
        "truncated": truncated,
        "node_count": len(sliced_nodes),
        "total_model_nodes": len(nodes),
        "nodes": sliced_nodes,
        "relations": sliced_relations,
        "linked_evidence": linked_records or None,
        "projection_issues": issues,
        "scope": "Bounded structural slice for review; not proven behavioral impact or native Capella validation.",
    }


def _read_json(root: Path, relative: str) -> Any:
    return json.loads(inspection.inside(root, relative).read_text(encoding="utf-8-sig"))


def _tool_definitions() -> list[dict[str, Any]]:
    ro = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
    plan_ann = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
    return [
        {
            "name": "seh_inspect",
            "description": "Verify SHA-256 hashes and inventory the configured reference model or a saved workcopy (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workcopy": {"type": "string", "description": "Optional workcopy name under work/"},
                    "include_elements": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include full element array (false keeps output compact).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_impact",
            "description": "Compute undirected semantic graph neighbors (depth 1-3) for a Capella element UUID (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["model_id"],
                "properties": {
                    "model_id": {"type": "string", "minLength": 1},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                    "workcopy": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_context_slice",
            "description": "Extract a bounded subgraph around a requirement ID or list of model UUIDs to keep LLM context compact (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "properties": {
                    "requirement_id": {"type": "string"},
                    "records_path": {"type": "string", "description": "Project-relative evidence JSON path"},
                    "model_ids": {"type": "array", "items": {"type": "string"}},
                    "workcopy": {"type": "string"},
                    "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                    "max_nodes": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 120},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_validate_records",
            "description": "Validate an evidence JSON file and optional proposal JSON against schemas and live model UUIDs (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["records_path"],
                "properties": {
                    "records_path": {"type": "string", "minLength": 1},
                    "proposal_path": {"type": "string"},
                    "workcopy": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_model_status",
            "description": "Check whether the connected local Capella workspace matches its last captured SEH snapshot (read-only).",
            "annotations": ro,
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "seh_show_run",
            "description": "Verify and read a frozen engineering run under runs/ together with its append-only review events (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["run_id"],
                "properties": {"run_id": {"type": "string", "minLength": 1}},
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_audit_workcopy",
            "description": "Audit saved edits, renames, removed UUIDs, and dangling diagram references on a workcopy (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["workcopy", "records_path"],
                "properties": {
                    "workcopy": {"type": "string", "minLength": 1},
                    "records_path": {"type": "string", "minLength": 1},
                    "proposal_path": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_evaluate_budgets",
            "description": "Evaluate a v1 or v2 parametric engineering budget study against a compiled variant family (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["variants_path", "budgets_path"],
                "properties": {
                    "variants_path": {"type": "string", "minLength": 1},
                    "budgets_path": {"type": "string", "minLength": 1},
                    "records_path": {"type": "string"},
                    "workcopy": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_evaluate_trades",
            "description": "Evaluate a v1 or v2 parametric trade-off study against a variant family and budget study (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["variants_path", "budgets_path", "trade_offs_path"],
                "properties": {
                    "variants_path": {"type": "string", "minLength": 1},
                    "budgets_path": {"type": "string", "minLength": 1},
                    "trade_offs_path": {"type": "string", "minLength": 1},
                    "records_path": {"type": "string"},
                    "workcopy": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_explore",
            "description": "Publish an offline Architecture Explorer bundle (index.html, architecture.json, codex-brief.md) into a new reports/ directory.",
            "annotations": plan_ann,
            "inputSchema": {
                "type": "object",
                "required": ["output"],
                "properties": {
                    "output": {"type": "string", "minLength": 1},
                    "records_path": {"type": "string"},
                    "workcopy": {"type": "string"},
                    "strict": {"type": "boolean", "default": False},
                    "variants_path": {"type": "string"},
                    "budgets_path": {"type": "string"},
                    "trade_offs_path": {"type": "string"},
                    "native_report": {"type": "string"},
                    "compare_workcopy": {"type": "string"},
                    "compare_reference": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_plan_layer",
            "description": "Freeze a single-layer OA/SA/LA/PA draft proposal under runs/ for engineer review without mutating any model.",
            "annotations": plan_ann,
            "inputSchema": {
                "type": "object",
                "required": ["run_id", "layer", "request", "requirement", "parent", "name", "description"],
                "properties": {
                    "run_id": {"type": "string", "minLength": 1},
                    "layer": {"enum": ["OA", "SA", "LA", "PA"]},
                    "request": {"type": "string", "minLength": 1},
                    "requirement": {"type": "string", "minLength": 1},
                    "parent": {"type": "string", "minLength": 1},
                    "name": {"type": "string", "minLength": 1},
                    "description": {"type": "string", "minLength": 1},
                    "records_path": {"type": "string"},
                    "workcopy": {"type": "string"},
                    "owner": {"type": "string"},
                    "create_owner": {"type": "string"},
                    "owner_parent": {"type": "string"},
                    "actor": {"type": "boolean", "default": False},
                    "realizes": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_plan_refactor",
            "description": "Freeze a bounded rename_function or split_leaf draft proposal under runs/ for engineer review without mutating any model.",
            "annotations": plan_ann,
            "inputSchema": {
                "type": "object",
                "required": ["run_id", "action", "target", "requirement", "request", "name", "rationale"],
                "properties": {
                    "run_id": {"type": "string", "minLength": 1},
                    "action": {"enum": ["rename_function", "split_leaf"]},
                    "target": {"type": "string", "minLength": 1},
                    "requirement": {"type": "string", "minLength": 1},
                    "request": {"type": "string", "minLength": 1},
                    "name": {"type": "string", "minLength": 1},
                    "rationale": {"type": "string", "minLength": 1},
                    "records_path": {"type": "string"},
                    "workcopy": {"type": "string"},
                    "second_name": {"type": "string"},
                    "first_ports": {"type": "array", "items": {"type": "string"}, "default": []},
                    "second_ports": {"type": "array", "items": {"type": "string"}, "default": []},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_extract_icd",
            "description": "Extract a read-only Interface Control Document (ICD) inventory — ExchangeItems, OA/SA/LA/PA exchanges, PhysicalLinks, and explicit untyped interface gaps.",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workcopy": {"type": "string"},
                    "records_path": {"type": "string"},
                    "include_details": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include full exchange/link arrays (false returns compact summary + gaps).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_export_reqif",
            "description": "Export a validated SEH records JSON file to OMG ReqIF 1.2 XML at a new repository path.",
            "annotations": plan_ann,
            "inputSchema": {
                "type": "object",
                "required": ["records_path", "output"],
                "properties": {
                    "records_path": {"type": "string", "minLength": 1},
                    "output": {"type": "string", "minLength": 1},
                    "title": {"type": "string", "default": "SEH Engineering Evidence"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_import_reqif",
            "description": "Import an OMG ReqIF 1.2 XML file into a new draft-only SEH records JSON file (optionally merging with an existing records file without overwriting accepted entries).",
            "annotations": plan_ann,
            "inputSchema": {
                "type": "object",
                "required": ["input_path", "output"],
                "properties": {
                    "input_path": {"type": "string", "minLength": 1},
                    "output": {"type": "string", "minLength": 1},
                    "merge_into": {"type": "string"},
                    "locator_prefix": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_verify_audit_chain",
            "description": "Verify the tamper-evident SHA-256 hash chain in runs/audit-chain.jsonl and optionally verify OpenSSH review signatures (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "properties": {
                    "allowed_signers": {"type": "string"},
                    "require_signatures": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_lint_architecture",
            "description": "Run 16 deterministic Arcadia architecture quality rules (Allocation, Traceability, Interfaces, Deployment, Hygiene) and return a 0-100 Health Scorecard with remediation hints (read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workcopy": {"type": "string"},
                    "records_path": {"type": "string"},
                    "disabled_rules": {"type": "array", "items": {"type": "string"}},
                    "hotspot_threshold": {"type": "integer", "minimum": 2, "default": 8},
                    "fail_on": {"type": "string", "enum": ["none", "error", "warning"], "default": "error"},
                    "min_score": {"type": "integer", "minimum": 0, "maximum": 100},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_codesign_analyze",
            "description": "Evaluate a Capella-UUID-bound HW/SW co-design resource study against the saved PA deployment and PhysicalLink graph (node resource rollups, link bandwidth routing, end-to-end latency chains, and draft redeployment suggestions; read-only).",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["study_path"],
                "properties": {
                    "study_path": {"type": "string", "minLength": 1},
                    "workcopy": {"type": "string"},
                    "fail_on": {"type": "string", "enum": ["none", "error", "warning"], "default": "error"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "seh_compare_alternatives",
            "description": "Simulate and compare 2 or more competing proposal JSON files in ephemeral temporary workspaces (zero repository mutation), returning side-by-side semantic diffs, Arcadia quality lint score deltas, traceability deltas, optional HW/SW co-design margin deltas, and an advisory ranking.",
            "annotations": ro,
            "inputSchema": {
                "type": "object",
                "required": ["records_path", "proposals"],
                "properties": {
                    "records_path": {"type": "string", "minLength": 1},
                    "proposals": {
                        "type": "array",
                        "minItems": 2,
                        "items": {
                            "type": "object",
                            "required": ["label", "path"],
                            "properties": {
                                "label": {"type": "string", "minLength": 1},
                                "path": {"type": "string", "minLength": 1},
                            },
                            "additionalProperties": False,
                        },
                    },
                    "workcopy": {"type": "string"},
                    "resources_path": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    ]


def _prompt_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "seh_elicit_need",
            "description": "Guide structured stakeholder need elicitation into explicit source, need, assumption, and verifiable requirement drafts without mutating the Capella model.",
            "arguments": [
                {"name": "need_statement", "description": "Verbatim stakeholder need or operational problem statement.", "required": True},
                {"name": "source_locator", "description": "Optional source reference (e.g., interview:2026-12-14 or doc:sec-2).", "required": False},
                {"name": "workcopy", "description": "Optional workcopy name to inspect instead of the reference model.", "required": False},
            ],
        },
        {
            "name": "seh_decompose_layer",
            "description": "Guide top-down Arcadia decomposition (OA -> SA -> LA -> PA) for one requirement, grounding every parent/owner/realization in verified UUIDs.",
            "arguments": [
                {"name": "requirement_id", "description": "Requirement ID to decompose (e.g., REQ-001).", "required": True},
                {"name": "target_layer", "description": "Target Arcadia layer: OA, SA, LA, or PA.", "required": True},
                {"name": "records_path", "description": "Path to SEH records JSON (default: needs/generic-system.json).", "required": False},
                {"name": "workcopy", "description": "Optional workcopy name.", "required": False},
            ],
        },
        {
            "name": "seh_compare_alternatives",
            "description": "Guide drafting 2-3 competing architectural proposals for a requirement and running ephemeral side-by-side quality, diff, and co-design comparison.",
            "arguments": [
                {"name": "requirement_id", "description": "Requirement ID driving the architectural alternatives.", "required": True},
                {"name": "records_path", "description": "Path to SEH records JSON.", "required": True},
                {"name": "resources_path", "description": "Optional HW/SW co-design resource study JSON.", "required": False},
                {"name": "workcopy", "description": "Optional workcopy name.", "required": False},
            ],
        },
        {
            "name": "seh_impact_review",
            "description": "Perform a blast-radius and interface impact review around an existing Capella element UUID before drafting any change.",
            "arguments": [
                {"name": "model_id", "description": "Exact Capella semantic UUID to inspect.", "required": True},
                {"name": "depth", "description": "Traversal depth 1-3 (default: 2).", "required": False},
                {"name": "records_path", "description": "Optional records JSON for requirement coverage context.", "required": False},
                {"name": "workcopy", "description": "Optional workcopy name.", "required": False},
            ],
        },
        {
            "name": "seh_quality_remediation",
            "description": "Audit the model with seh_lint_architecture (and optional co-design analysis) and propose minimal UUID-preserving fixes for errors and warnings.",
            "arguments": [
                {"name": "records_path", "description": "Optional records JSON to include traceability checks.", "required": False},
                {"name": "resources_path", "description": "Optional HW/SW co-design resource study JSON.", "required": False},
                {"name": "workcopy", "description": "Optional workcopy name.", "required": False},
            ],
        },
    ]


def _resource_definitions() -> list[dict[str, Any]]:
    return [
        {
            "uri": "seh://config/model",
            "name": "Model configuration",
            "description": "Repository model entrypoint and workspace settings (config/model.toml).",
            "mimeType": "text/plain",
        },
        {
            "uri": "seh://config/publication",
            "name": "Publication and provenance status",
            "description": "Repository publication, licensing, and native validation state (config/publication.json).",
            "mimeType": "application/json",
        },
        {
            "uri": "seh://docs/modelling-guideline",
            "name": "SEH Modelling Guideline",
            "description": "Agent-driven Arcadia modelling guideline and User/Agent/SW responsibility matrix.",
            "mimeType": "text/markdown",
        },
        {
            "uri": "seh://model/summary",
            "name": "Reference model summary",
            "description": "Compact read-only inventory summary (layers, counts, hashes, warnings) of the configured model.",
            "mimeType": "application/json",
        },
    ]


class SehMcpServer:
    """Stateless JSON-RPC 2.0 MCP handler bound to a repository root."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._tools: dict[str, Callable[[dict[str, Any]], Any]] = {
            "seh_inspect": self._tool_inspect,
            "seh_impact": self._tool_impact,
            "seh_context_slice": self._tool_context_slice,
            "seh_validate_records": self._tool_validate_records,
            "seh_model_status": self._tool_model_status,
            "seh_show_run": self._tool_show_run,
            "seh_audit_workcopy": self._tool_audit_workcopy,
            "seh_evaluate_budgets": self._tool_evaluate_budgets,
            "seh_evaluate_trades": self._tool_evaluate_trades,
            "seh_explore": self._tool_explore,
            "seh_plan_layer": self._tool_plan_layer,
            "seh_plan_refactor": self._tool_plan_refactor,
            "seh_extract_icd": self._tool_extract_icd,
            "seh_export_reqif": self._tool_export_reqif,
            "seh_import_reqif": self._tool_import_reqif,
            "seh_verify_audit_chain": self._tool_verify_audit_chain,
            "seh_lint_architecture": self._tool_lint_architecture,
            "seh_codesign_analyze": self._tool_codesign_analyze,
            "seh_compare_alternatives": self._tool_compare_alternatives,
        }

    def _tool_inspect(self, args: dict[str, Any]) -> dict[str, Any]:
        report = inspection.inspect_project(self.root, args.get("workcopy"))
        if not args.get("include_elements", False):
            report = {k: v for k, v in report.items() if k != "elements"}
        return report

    def _tool_impact(self, args: dict[str, Any]) -> dict[str, Any]:
        context = evidence.model_context(self.root, args.get("workcopy"))
        return evidence.impact(context, args["model_id"], int(args.get("depth", 2)))

    def _tool_context_slice(self, args: dict[str, Any]) -> dict[str, Any]:
        return context_slice(
            self.root,
            workcopy=args.get("workcopy"),
            records_path=args.get("records_path"),
            requirement_id=args.get("requirement_id"),
            model_ids=args.get("model_ids"),
            depth=int(args.get("depth", 2)),
            max_nodes=int(args.get("max_nodes", 120)),
        )

    def _tool_validate_records(self, args: dict[str, Any]) -> dict[str, Any]:
        context = evidence.model_context(self.root, args.get("workcopy"))
        records = _read_json(self.root, args["records_path"])
        if args.get("proposal_path"):
            proposal = _read_json(self.root, args["proposal_path"])
            return evidence.validate_proposal(proposal, records, context)
        return evidence.validate_records(records, context)

    def _tool_model_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        return live.status(self.root)

    def _tool_show_run(self, args: dict[str, Any]) -> dict[str, Any]:
        return workflow.show(self.root, args["run_id"])

    def _tool_audit_workcopy(self, args: dict[str, Any]) -> dict[str, Any]:
        records = _read_json(self.root, args["records_path"])
        proposal = _read_json(self.root, args["proposal_path"]) if args.get("proposal_path") else None
        return maintenance.audit(self.root, args["workcopy"], records, proposal)

    def _compile_family(self, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        wc = args.get("workcopy")
        rec_path = Path(args["records_path"]) if args.get("records_path") else None
        context = evidence.model_context(self.root, wc)
        records = guided.read_records(self.root, rec_path, wc)
        data = architecture.build(context, records)
        data["verification"] = {"criteria": []}
        family = variants.compile_family(_read_json(self.root, args["variants_path"]), data)
        return family, data

    def _tool_evaluate_budgets(self, args: dict[str, Any]) -> dict[str, Any]:
        family, _ = self._compile_family(args)
        return budgets.evaluate(_read_json(self.root, args["budgets_path"]), family)

    def _tool_evaluate_trades(self, args: dict[str, Any]) -> dict[str, Any]:
        family, _ = self._compile_family(args)
        budget_report = budgets.evaluate(_read_json(self.root, args["budgets_path"]), family)
        return trades.evaluate(_read_json(self.root, args["trade_offs_path"]), family, budget_report)

    def _tool_explore(self, args: dict[str, Any]) -> dict[str, Any]:
        ns = SimpleNamespace(
            output=Path(args["output"]),
            records=Path(args["records_path"]) if args.get("records_path") else None,
            workcopy=args.get("workcopy"),
            strict=bool(args.get("strict", False)),
            results=[],
            require_verified=False,
            variants=Path(args["variants_path"]) if args.get("variants_path") else None,
            budgets=Path(args["budgets_path"]) if args.get("budgets_path") else None,
            trade_offs=Path(args["trade_offs_path"]) if args.get("trade_offs_path") else None,
            deployment=False,
            require_within_budget=False,
            native_report=Path(args["native_report"]) if args.get("native_report") else None,
            compare_workcopy=args.get("compare_workcopy"),
            compare_reference=bool(args.get("compare_reference", False)),
        )
        return explorer.generate(self.root, ns)

    def _tool_plan_layer(self, args: dict[str, Any]) -> dict[str, Any]:
        ns = SimpleNamespace(
            run_id=args["run_id"],
            layer=args["layer"],
            request=args["request"],
            requirement=args["requirement"],
            parent=args["parent"],
            name=args["name"],
            description=args["description"],
            records=Path(args["records_path"]) if args.get("records_path") else None,
            workcopy=args.get("workcopy"),
            owner=args.get("owner"),
            create_owner=args.get("create_owner"),
            owner_parent=args.get("owner_parent"),
            actor=bool(args.get("actor", False)),
            realizes=args.get("realizes"),
        )
        return guided.plan(self.root, ns)

    def _tool_plan_refactor(self, args: dict[str, Any]) -> dict[str, Any]:
        ns = SimpleNamespace(
            run_id=args["run_id"],
            action=args["action"],
            target=args["target"],
            requirement=args["requirement"],
            request=args["request"],
            name=args["name"],
            rationale=args["rationale"],
            records=Path(args["records_path"]) if args.get("records_path") else None,
            workcopy=args.get("workcopy"),
            second_name=args.get("second_name"),
            first_port=list(args.get("first_ports", [])),
            second_port=list(args.get("second_ports", [])),
        )
        return refactor.plan(self.root, ns)

    def _tool_extract_icd(self, args: dict[str, Any]) -> dict[str, Any]:
        wc = args.get("workcopy")
        records = _read_json(self.root, args["records_path"]) if args.get("records_path") else None
        data = icd.extract_icd(self.root, workcopy=wc, records=records)
        if not args.get("include_details", False):
            return {
                k: v
                for k, v in data.items()
                if k not in ("functional_exchanges", "component_exchanges", "physical_links")
            }
        return data

    def _tool_export_reqif(self, args: dict[str, Any]) -> dict[str, Any]:
        records = _read_json(self.root, args["records_path"])
        out_path = inspection.inside(self.root, args["output"])
        return reqif.export_reqif(records, out_path, title=str(args.get("title", "SEH Engineering Evidence")))

    def _tool_import_reqif(self, args: dict[str, Any]) -> dict[str, Any]:
        in_path = inspection.inside(self.root, args["input_path"])
        out_path = inspection.inside(self.root, args["output"])
        merge_path = inspection.inside(self.root, args["merge_into"]) if args.get("merge_into") else None
        return reqif.import_reqif(
            in_path,
            out_path,
            merge_into=merge_path,
            locator_prefix=args.get("locator_prefix"),
        )

    def _tool_verify_audit_chain(self, args: dict[str, Any]) -> dict[str, Any]:
        allowed = inspection.inside(self.root, args["allowed_signers"]) if args.get("allowed_signers") else None
        return provenance.verify_chain(
            self.root,
            allowed_signers=allowed,
            require_signatures_for_reviews=bool(args.get("require_signatures", False)),
        )

    def _tool_lint_architecture(self, args: dict[str, Any]) -> dict[str, Any]:
        records_path = Path(args["records_path"]) if args.get("records_path") else None
        disabled = set(args.get("disabled_rules") or [])
        return linter.lint_project(
            self.root,
            workcopy=args.get("workcopy"),
            records_path=records_path,
            disabled_rules=disabled,
            hotspot_threshold=int(args.get("hotspot_threshold", 8)),
            fail_on=str(args.get("fail_on", "error")),
            min_score=args.get("min_score"),
        )

    def _tool_codesign_analyze(self, args: dict[str, Any]) -> dict[str, Any]:
        return codesign.evaluate_project(
            self.root,
            Path(args["study_path"]),
            workcopy=args.get("workcopy"),
            fail_on=str(args.get("fail_on", "error")),
        )

    def _tool_compare_alternatives(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_props = args.get("proposals")
        if not isinstance(raw_props, list) or len(raw_props) < 2:
            raise inspection.InspectionError("proposals must be a list of at least 2 {label, path} objects")
        pairs = [(str(item["label"]), Path(str(item["path"]))) for item in raw_props]
        res_path = Path(args["resources_path"]) if args.get("resources_path") else None
        return alternatives.compare_alternatives(
            self.root,
            records_path=Path(args["records_path"]),
            proposals=pairs,
            workcopy=args.get("workcopy"),
            resources_path=res_path,
            allow_draft=True,
        )

    def _get_prompt(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        defs = {p["name"]: p for p in _prompt_definitions()}
        if name not in defs:
            raise inspection.InspectionError(f"Unknown prompt: {name}")
        pdef = defs[name]
        for arg in pdef.get("arguments", []):
            if arg.get("required") and not str(args.get(arg["name"], "")).strip():
                raise inspection.InspectionError(f"Missing required prompt argument: {arg['name']}")

        wc = args.get("workcopy")
        wc_note = f" on workcopy `{wc}`" if wc else " on the reference model"
        rec = args.get("records_path") or "needs/generic-system.json"
        res = args.get("resources_path")

        if name == "seh_elicit_need":
            locator = args.get("source_locator") or "user-session"
            text = (
                f"You are operating as an Arcadia/Capella Systems Engineering copilot using SEH{wc_note}.\n"
                f"Follow `docs/modelling-guideline.md` and `workflows/needs-to-architecture.md`. Do NOT mutate the model.\n\n"
                f"Stakeholder statement (source `{locator}`):\n> {args['need_statement']}\n\n"
                "Steps:\n"
                "1. Call `seh_inspect` (with `include_elements=true` or `seh_context_slice` as needed) to understand existing OA/SA/LA/PA context.\n"
                "2. Separate: (a) verbatim Source, (b) Stakeholder Need(s), (c) explicit Assumptions/open questions, and (d) candidate verifiable Requirements with concrete acceptance criteria.\n"
                "3. Identify candidate existing Capella UUIDs for traceability links (`candidate_target`) — never invent or infer IDs.\n"
                "4. Stop and ask the engineer to review open questions before proposing model edits."
            )
        elif name == "seh_decompose_layer":
            layer = str(args["target_layer"]).upper()
            if layer not in ("OA", "SA", "LA", "PA"):
                raise inspection.InspectionError("target_layer must be one of OA, SA, LA, PA")
            text = (
                f"Decompose requirement `{args['requirement_id']}` into Arcadia layer **{layer}**{wc_note} using records `{rec}`.\n"
                "Follow `docs/modelling-guideline.md`. Never mutate the model directly; produce a reviewed draft proposal.\n\n"
                "Steps:\n"
                f"1. Call `seh_context_slice` for `requirement_id={args['requirement_id']}` (`records_path={rec}`) to inspect exact parent, owner, and preceding-layer realization UUIDs.\n"
                f"2. Call `seh_lint_architecture` (`records_path={rec}`) to confirm baseline quality health.\n"
                f"3. Propose explicit {layer} function(s), component allocation(s), exchange(s), and upstream `FunctionRealization` link(s) using `seh_plan_layer`.\n"
                "4. Present the candidate proposal, expected impact, and open engineering decisions for human review."
            )
        elif name == "seh_compare_alternatives":
            cd_step = f" passing `resources_path={res}` for HW/SW co-design margin deltas" if res else ""
            text = (
                f"Explore 2–3 distinct architectural alternatives for requirement `{args['requirement_id']}`{wc_note} (records `{rec}`).\n"
                "Follow `docs/modelling-guideline.md`. Keep all evaluations ephemeral and non-mutating.\n\n"
                "Steps:\n"
                f"1. Call `seh_context_slice` for `{args['requirement_id']}` and `seh_lint_architecture` to establish baseline context.\n"
                "2. Design 2–3 genuinely distinct candidate proposals (e.g., reuse existing component vs. dedicated new component vs. redistributed allocation/deployment), each referencing exact verified Capella UUIDs.\n"
                f"3. Save the draft proposals under `proposals/` and call `seh_compare_alternatives`{cd_step} to obtain exact semantic diffs, Arcadia quality score deltas, and traceability/margin trade-offs.\n"
                "4. Present the side-by-side comparison table and ask the engineer which alternative (if any) to apply via `seh run-workflow`."
            )
        elif name == "seh_impact_review":
            depth = args.get("depth") or 2
            text = (
                f"Perform a blast-radius and interface impact review for Capella UUID `{args['model_id']}` (depth {depth}){wc_note}.\n\n"
                "Steps:\n"
                f"1. Call `seh_impact` (`model_id={args['model_id']}`, `depth={depth}`) and `seh_context_slice`.\n"
                "2. Call `seh_extract_icd` to identify affected `ExchangeItem` contracts, functional exchanges, and `PhysicalLink`s.\n"
                f"3. Call `seh_lint_architecture` (`records_path={rec}`) to check existing findings around this neighborhood.\n"
                "4. Summarize affected requirements, upstream/downstream layers, interface contracts, and risks before drafting any proposal."
            )
        else:  # seh_quality_remediation
            cd_line = f"2. Call `seh_codesign_analyze` (`study_path={res}`) to identify overloaded nodes, links, or missed latency deadlines.\n" if res else ""
            text = (
                f"Audit architecture quality{wc_note} and prepare a prioritized remediation plan.\n\n"
                "Steps:\n"
                f"1. Call `seh_lint_architecture` (`records_path={rec}`) to retrieve the 0–100 Health Scorecard and all `ARC-xxx` findings.\n"
                f"{cd_line}"
                "3. Group findings by severity (`error` first, then `warning`), inspect affected UUIDs via `seh_context_slice`, and propose minimal UUID-preserving fixes.\n"
                "4. Remember: `seh lint` complements native Capella Sirius validation and never replaces human review."
            )
        return {
            "description": pdef["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    def _read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "seh://config/model":
            text = (self.root / "config/model.toml").read_text(encoding="utf-8")
            return {"uri": uri, "mimeType": "text/plain", "text": text}
        if uri == "seh://config/publication":
            text = (self.root / "config/publication.json").read_text(encoding="utf-8")
            return {"uri": uri, "mimeType": "application/json", "text": text}
        if uri == "seh://docs/modelling-guideline":
            text = (self.root / "docs/modelling-guideline.md").read_text(encoding="utf-8")
            return {"uri": uri, "mimeType": "text/markdown", "text": text}
        if uri == "seh://model/summary":
            summary = self._tool_inspect({"include_elements": False})
            return {"uri": uri, "mimeType": "application/json", "text": json.dumps(summary, indent=2, sort_keys=True)}
        raise inspection.InspectionError(f"Unknown resource URI: {uri}")

    def handle_request(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request/notification and return a response dict or None."""
        method = message.get("method")
        req_id = message.get("id")
        params = message.get("params") or {}

        # Notifications have no 'id' and must not produce a response.
        if req_id is None:
            return None

        def ok(result: Any) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        def err(code: int, text: str) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": text}}

        if method == "initialize":
            return ok(
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": _server_version()},
                }
            )
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": _tool_definitions()})
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            handler = self._tools.get(name) if isinstance(name, str) else None
            if handler is None:
                return err(-32602, f"Unknown tool: {name}")
            try:
                payload = handler(arguments)
                return ok(
                    {
                        "content": [{"type": "text", "text": json.dumps(payload, indent=2, sort_keys=True)}],
                        "structuredContent": payload,
                        "isError": False,
                    }
                )
            except Exception as exc:
                return ok(
                    {
                        "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                        "isError": True,
                    }
                )
        if method == "resources/list":
            return ok({"resources": _resource_definitions()})
        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str):
                return err(-32602, "Resource URI must be a string")
            try:
                return ok({"contents": [self._read_resource(uri)]})
            except Exception as exc:
                return err(-32002, f"{type(exc).__name__}: {exc}")
        if method == "prompts/list":
            return ok({"prompts": _prompt_definitions()})
        if method == "prompts/get":
            pname = params.get("name")
            pargs = params.get("arguments") or {}
            if not isinstance(pname, str):
                return err(-32602, "Prompt name must be a string")
            try:
                return ok(self._get_prompt(pname, pargs))
            except Exception as exc:
                return err(-32602, f"{type(exc).__name__}: {exc}")
        return err(-32601, f"Method not found: {method}")

    def serve(self, stdin: TextIO, stdout: TextIO) -> None:
        """Serve newline-delimited JSON-RPC 2.0 messages over stdio."""
        for raw in stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                response: dict[str, Any] | None = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
            else:
                response = self.handle_request(message)
            if response is not None:
                stdout.write(json.dumps(response, ensure_ascii=True) + "\n")
                stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="seh-mcp", description="SEH Model Context Protocol (MCP) stdio server")
    parser.add_argument("--project-root", type=Path, help="Repository root (otherwise discover from current directory)")
    args = parser.parse_args(argv)
    root = args.project_root.resolve() if args.project_root else cli.find_root(Path.cwd())
    SehMcpServer(root).serve(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
