"""Side-by-side multi-alternative architecture proposal comparison.

Evaluates two or more candidate ``proposal.json`` files against the same base
model (reference or workcopy) inside ephemeral temporary workspaces — never
mutating ``model/`` or ``work/`` — and reports for each alternative:

- Semantic diff summary (added/removed/modified elements & relations by layer)
- Arcadia quality lint score & finding delta (``seh.linter``)
- Requirement 4-layer traceability coverage & structural gap delta
- Optional HW/SW co-design margin delta (``seh.codesign``)

All results are deterministic draft comparisons. Selecting or applying a
winning alternative still requires explicit human engineering review.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import tomllib
from typing import Any

from . import architecture, changes, codesign, evidence, explorer, guided, linter
from .inspection import InspectionError, inside


def _stage_ephemeral_root(root: Path, workcopy: str | None) -> tuple[tempfile.TemporaryDirectory[str], Path]:
    """Copy minimal base model/workcopy state into a disposable workspace root."""
    tmp = tempfile.TemporaryDirectory(prefix=".seh-alt-")
    stage = Path(tmp.name)
    (stage / "config").mkdir(parents=True, exist_ok=True)
    for cfg in ("model.toml", "model-manifest.json"):
        src = root / "config" / cfg
        if src.exists():
            shutil.copy2(src, stage / "config" / cfg)
    raw_cfg = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))
    model_cfg = raw_cfg["reference_model"]
    entry_rel = Path(model_cfg["entrypoint"])
    ref_dir = (root / entry_rel).parent
    shutil.copytree(ref_dir, stage / entry_rel.parent)
    for sub in raw_cfg.get("subsystems", []):
        sub_entry = sub.get("entrypoint")
        if sub_entry:
            sub_dir = (root / sub_entry).parent
            dst_dir = stage / Path(sub_entry).parent
            if sub_dir.is_dir() and not dst_dir.exists():
                shutil.copytree(sub_dir, dst_dir)
        bc = sub.get("boundary_contract")
        if bc:
            bc_src = root / bc
            bc_dst = stage / bc
            if bc_src.is_file() and not bc_dst.exists():
                bc_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bc_src, bc_dst)
    if workcopy:
        src_wc = root / "work" / workcopy
        if not src_wc.exists():
            tmp.cleanup()
            raise InspectionError(f"Unknown workcopy: {workcopy}")
        shutil.copytree(src_wc, stage / "work" / workcopy)
    return tmp, stage


def _lint_delta(base_lint: dict[str, Any], cand_lint: dict[str, Any]) -> dict[str, Any]:
    def key(f: dict[str, Any]) -> tuple[str, str, str, str]:
        return (f["rule"], f["layer"], f.get("element_id") or "", f["message"])

    base_keys = {key(f) for f in base_lint["findings"]}
    cand_keys = {key(f) for f in cand_lint["findings"]}
    introduced = [f for f in cand_lint["findings"] if key(f) not in base_keys]
    resolved = [f for f in base_lint["findings"] if key(f) not in cand_keys]
    return {
        "score": cand_lint["score"],
        "grade": cand_lint["grade"],
        "score_delta": cand_lint["score"] - base_lint["score"],
        "counts": cand_lint["counts"],
        "introduced_count": len(introduced),
        "resolved_count": len(resolved),
        "introduced_rules": sorted({f["rule"] for f in introduced}),
        "resolved_rules": sorted({f["rule"] for f in resolved}),
        "introduced": introduced,
        "resolved": resolved,
    }


def _codesign_delta(base_cd: dict[str, Any], cand_cd: dict[str, Any]) -> dict[str, Any]:
    bs, cs = base_cd["summary"], cand_cd["summary"]
    b_slack, c_slack = bs["worst_slack_ms"], cs["worst_slack_ms"]
    return {
        "errors": cand_cd["counts"]["error"],
        "warnings": cand_cd["counts"]["warning"],
        "error_delta": cand_cd["counts"]["error"] - base_cd["counts"]["error"],
        "nodes_over": cs["nodes_over"],
        "links_over": cs["links_over"],
        "max_node_utilization_pct": cs["max_node_utilization_pct"],
        "max_link_utilization_pct": cs["max_link_utilization_pct"],
        "chains_met": cs["chains_met"],
        "chains_missed": cs["chains_missed"],
        "worst_slack_ms": c_slack,
        "slack_delta_ms": None if (b_slack is None or c_slack is None) else round(c_slack - b_slack, 6),
        "suggestions_count": len(cand_cd["suggestions"]),
    }


def compare_alternatives(
    root: Path,
    *,
    records_path: Path | None,
    proposals: list[tuple[str, Path]],
    workcopy: str | None = None,
    resources_path: Path | None = None,
    allow_draft: bool = True,
) -> dict[str, Any]:
    """Simulate and compare 2+ candidate proposals against the same base model."""
    if len(proposals) < 2:
        raise InspectionError("Supply at least 2 candidate proposals to compare")
    labels = [label for label, _ in proposals]
    if len(set(labels)) != len(labels):
        raise InspectionError("Alternative labels must be unique")
    for label in labels:
        if not label.strip():
            raise InspectionError("Alternative labels must be non-empty")

    from .backends import backend_for_project, load_federated_bundle, verify_proposal_federation
    from .backends.sysmlv2.backend import get_resolved_model
    from .backends.sysmlv2.linter_rules import lint_sysmlv2

    cfg, backend = backend_for_project(root, require_reference=workcopy is None)
    is_sysml = cfg.backend == "sysmlv2"
    is_standalone = is_sysml and records_path is None
    records = guided.read_records(root, records_path, workcopy) if records_path is not None else {
        "schema_version": 1,
        "sources": [],
        "assumptions": [],
        "needs": [],
        "requirements": [],
        "decisions": [],
        "links": [],
    }
    base_bundle = load_federated_bundle(root, workcopy=workcopy, records=None if is_standalone else records)
    base_ctx = base_bundle.root_context
    if is_sysml:
        base_graph = backend.project(base_ctx)
        base_lint = lint_sysmlv2(get_resolved_model(base_ctx), base_graph)
        base_arch: dict[str, Any] = {"traces": [], "gaps": []}
    else:
        base_arch = architecture.build(base_ctx, records)
        base_lint = linter.lint_architecture(base_ctx, records=records)

    resource_spec: dict[str, Any] | None = None
    base_cd: dict[str, Any] | None = None
    if resources_path is not None and not is_sysml:
        resource_spec = json.loads(inside(root, str(resources_path)).read_text(encoding="utf-8-sig"))
        base_cd = codesign.evaluate(base_ctx, resource_spec)

    loaded_proposals: list[tuple[str, Path, dict[str, Any]]] = []
    for label, prop_path in proposals:
        resolved = inside(root, str(prop_path))
        loaded_proposals.append((label, prop_path, json.loads(resolved.read_text(encoding="utf-8-sig"))))

    tmp, stage = _stage_ephemeral_root(root, workcopy)
    alternatives: list[dict[str, Any]] = []
    try:
        for idx, (label, prop_path, proposal) in enumerate(loaded_proposals, start=1):
            dest = f"alt-{idx}"
            entry: dict[str, Any] = {
                "label": label,
                "proposal_id": proposal.get("id", ""),
                "proposal_path": prop_path.as_posix(),
                "operations_count": len(proposal.get("operations", [])),
            }
            try:
                fed_check = verify_proposal_federation(
                    root, proposal, workcopy=workcopy, records=None if is_standalone else records, bundle=base_bundle
                )
                if not fed_check["passed"]:
                    raise InspectionError("; ".join(fed_check["errors"]))
                apply_report = changes.apply_change(
                    stage,
                    None if is_standalone else records,
                    proposal,
                    dest,
                    workcopy=workcopy,
                    allow_draft=allow_draft,
                    standalone=is_standalone,
                )
                cand_ctx = evidence.model_context(stage, dest)
                if is_sysml:
                    cand_graph = backend.project(cand_ctx)
                    cand_lint = lint_sysmlv2(get_resolved_model(cand_ctx), cand_graph)
                    cand_arch: dict[str, Any] = {"traces": [], "gaps": []}
                else:
                    cand_arch = architecture.build(cand_ctx, records)
                    cand_lint = linter.lint_architecture(cand_ctx, records=records)
                diff = explorer.semantic_diff(base_ctx, cand_ctx, workcopy or "reference", label)

                base_4l = sum(1 for t in base_arch["traces"] if t["all_layers"])
                cand_4l = sum(1 for t in cand_arch["traces"] if t["all_layers"])
                entry.update(
                    status="evaluated",
                    model_digest=cand_ctx["base_digest"],
                    outcomes_count=len(apply_report.get("outcomes", [])),
                    diff_summary=diff["summary"],
                    quality=_lint_delta(base_lint, cand_lint),
                    traceability={
                        "active_requirements": len(cand_arch["traces"]),
                        "four_layer_requirements": cand_4l,
                        "four_layer_delta": cand_4l - base_4l,
                        "structural_gaps": len(cand_arch["gaps"]),
                        "structural_gaps_delta": len(cand_arch["gaps"]) - len(base_arch["gaps"]),
                    },
                )
                if resource_spec is not None and base_cd is not None:
                    cand_cd = codesign.evaluate(cand_ctx, resource_spec)
                    entry["codesign"] = _codesign_delta(base_cd, cand_cd)
            except Exception as exc:
                entry.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            alternatives.append(entry)
    finally:
        tmp.cleanup()

    evaluated = [a for a in alternatives if a["status"] == "evaluated"]

    def _rank_key(a: dict[str, Any]) -> tuple[int, int, int, int, str]:
        cd_err = a.get("codesign", {}).get("errors", 0)
        q_err = a["quality"]["counts"]["error"]
        gaps = a["traceability"]["structural_gaps"]
        neg_score = -a["quality"]["score"]
        return (cd_err, q_err, gaps, neg_score, a["label"])

    ranking = [a["label"] for a in sorted(evaluated, key=_rank_key)]
    baseline_summary: dict[str, Any] = {
        "workcopy": workcopy or "reference",
        "model_digest": base_ctx["base_digest"],
        "quality_score": base_lint["score"],
        "quality_grade": base_lint["grade"],
        "quality_counts": base_lint["counts"],
        "four_layer_requirements": sum(1 for t in base_arch["traces"] if t["all_layers"]),
        "structural_gaps": len(base_arch["gaps"]),
    }
    if base_cd is not None:
        baseline_summary["codesign"] = {
            "errors": base_cd["counts"]["error"],
            "warnings": base_cd["counts"]["warning"],
            "max_node_utilization_pct": base_cd["summary"]["max_node_utilization_pct"],
            "worst_slack_ms": base_cd["summary"]["worst_slack_ms"],
        }

    return {
        "schema_version": 1,
        "baseline": baseline_summary,
        "alternatives": alternatives,
        "evaluated_count": len(evaluated),
        "failed_count": len(alternatives) - len(evaluated),
        "advisory_ranking": ranking,
        "passed": len(evaluated) == len(alternatives),
        "engineering_approval": "pending",
        "note": "Ephemeral comparison only — no repository workcopies were created or modified. Select and apply a reviewed proposal explicitly.",
    }


def format_text(report: dict[str, Any]) -> str:
    base = report["baseline"]
    lines = [
        f"SEH Multi-Alternative Architecture Comparison ({report['evaluated_count']}/{len(report['alternatives'])} evaluated)",
        f"Baseline: {base['workcopy']} ({base['model_digest'][:16]}) · Health {base['quality_score']}/100 ({base['quality_grade']}) · {base['structural_gaps']} structural gap(s)",
        "",
    ]
    for alt in report["alternatives"]:
        if alt["status"] != "evaluated":
            lines.append(f"  [FAILED   ] {alt['label']} ({alt['proposal_path']}): {alt['error']}")
            continue
        q = alt["quality"]
        d = alt["diff_summary"]
        t = alt["traceability"]
        delta_s = f"{q['score_delta']:+d}"
        line = (
            f"  [EVALUATED] {alt['label']}: Health {q['score']}/100 ({q['grade']}, {delta_s}) · "
            f"Δelems +{d['added_elements']}/-{d['removed_elements']}/~{d['modified_elements']} · "
            f"Δrels +{d['added_relations']}/-{d['removed_relations']} · "
            f"gaps {t['structural_gaps']} ({t['structural_gaps_delta']:+d})"
        )
        if "codesign" in alt:
            cd = alt["codesign"]
            line += f" · co-design {cd['errors']} err, slack {cd['worst_slack_ms']} ms"
        lines.append(line)
        if q["introduced_rules"]:
            lines.append(f"              introduced lint rules: {', '.join(q['introduced_rules'])}")
    if report["advisory_ranking"]:
        lines.extend(["", "Advisory ranking (fewest errors/gaps, highest Health Score): " + " > ".join(report["advisory_ranking"])])
    lines.append("Engineering approval: pending (ephemeral comparison; model unchanged)")
    return "\n".join(lines)


def format_markdown(report: dict[str, Any], *, title: str = "SEH Multi-Alternative Comparison") -> str:
    base = report["baseline"]
    has_cd = any("codesign" in a for a in report["alternatives"])
    lines = [
        f"## {title}",
        "",
        f"- **Baseline:** `{base['workcopy']}` (`{base['model_digest'][:16]}`) — Health **{base['quality_score']}/100 ({base['quality_grade']})**, `{base['structural_gaps']}` structural gap(s)",
        "",
    ]
    headers = ["Alternative", "Status", "Health Score", "Lint Δ", "Elements Δ", "Relations Δ", "Gaps"]
    if has_cd:
        headers.extend(["Co-design Err", "Worst Slack"])
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(":---" if i == 0 else ":---:" for i in range(len(headers))) + " |")
    for alt in report["alternatives"]:
        if alt["status"] != "evaluated":
            row = [f"**{alt['label']}**", "`failed`", "—", alt["error"], "—", "—", "—"]
            if has_cd:
                row.extend(["—", "—"])
        else:
            q = alt["quality"]
            d = alt["diff_summary"]
            t = alt["traceability"]
            row = [
                f"**{alt['label']}**",
                "`evaluated`",
                f"{q['score']}/100 ({q['grade']})",
                f"{q['score_delta']:+d} (+{q['introduced_count']}/-{q['resolved_count']})",
                f"+{d['added_elements']}/-{d['removed_elements']}/~{d['modified_elements']}",
                f"+{d['added_relations']}/-{d['removed_relations']}",
                f"{t['structural_gaps']} ({t['structural_gaps_delta']:+d})",
            ]
            if has_cd:
                cd = alt.get("codesign", {})
                row.extend([str(cd.get("errors", "—")), f"{cd.get('worst_slack_ms', '—')} ms"])
        lines.append("| " + " | ".join(row) + " |")
    if report["advisory_ranking"]:
        lines.extend(["", "**Advisory ranking:** " + " → ".join(f"`{x}`" for x in report["advisory_ranking"])])
    lines.extend(["", "> *Ephemeral comparison only; no repository files were modified. Human review is required before applying a proposal.*"])
    return "\n".join(lines) + "\n"
