"""Semantic diff engine for Canonical ArchitectureGraph IR (SysML v2 & Federated)."""
from __future__ import annotations

from typing import Any

from ...ir import ArchitectureGraph


def _clean_attrs(attrs: dict[str, Any] | None) -> dict[str, Any]:
    """Strip source-location trivia (`span`) so formatting shifts never look like semantic edits."""
    if not attrs:
        return {}
    return {k: v for k, v in attrs.items() if k != "span"}


def diff_graphs(
    before_graph: ArchitectureGraph,
    after_graph: ArchitectureGraph,
    before_label: str,
    after_label: str,
) -> dict[str, Any]:
    """Compute a deterministic semantic diff between two ArchitectureGraph IRs.

    Returns the exact JSON schema consumed by SEH Explorer, ``compare-alternatives``,
    and audit trails.
    """
    b_elems = before_graph.elements
    a_elems = after_graph.elements

    added: list[dict[str, Any]] = [a_elems[uid] for uid in sorted(set(a_elems) - set(b_elems))]
    removed: list[dict[str, Any]] = [b_elems[uid] for uid in sorted(set(b_elems) - set(a_elems))]
    modified: list[dict[str, Any]] = []

    for uid in sorted(set(a_elems) & set(b_elems)):
        before, after = b_elems[uid], a_elems[uid]
        changes: dict[str, dict[str, Any]] = {}
        for field in ("name", "type", "layer", "category", "parent", "nature", "is_actor", "model_id"):
            if before.get(field) != after.get(field):
                changes[field] = {"before": before.get(field), "after": after.get(field)}
        b_attrs = _clean_attrs(before.get("attributes"))
        a_attrs = _clean_attrs(after.get("attributes"))
        if b_attrs != a_attrs:
            attr_diff: dict[str, dict[str, Any]] = {}
            for key in sorted(set(b_attrs) | set(a_attrs)):
                if b_attrs.get(key) != a_attrs.get(key):
                    attr_diff[key] = {"before": b_attrs.get(key), "after": a_attrs.get(key)}
            if attr_diff:
                changes["attributes"] = attr_diff
        if changes:
            modified.append({"id": uid, "before": before, "after": after, "changes": changes})

    b_rel_map = {r["id"]: r for r in before_graph.relations}
    a_rel_map = {r["id"]: r for r in after_graph.relations}
    added_rels = [a_rel_map[rid] for rid in sorted(set(a_rel_map) - set(b_rel_map))]
    removed_rels = [b_rel_map[rid] for rid in sorted(set(b_rel_map) - set(a_rel_map))]
    modified_rels: list[dict[str, Any]] = []
    for rid in sorted(set(a_rel_map) & set(b_rel_map)):
        br, ar = b_rel_map[rid], a_rel_map[rid]
        if (
            br.get("name"),
            br.get("source"),
            br.get("target"),
            br.get("type"),
            _clean_attrs(br.get("attributes")),
        ) != (
            ar.get("name"),
            ar.get("source"),
            ar.get("target"),
            ar.get("type"),
            _clean_attrs(ar.get("attributes")),
        ):
            modified_rels.append({"id": rid, "before": br, "after": ar})

    layer_keys = sorted(
        {
            *(x.get("layer") or "SYSML" for x in added),
            *(x.get("layer") or "SYSML" for x in removed),
            *(x["after"].get("layer") or "SYSML" for x in modified),
            *before_graph.layers,
            *after_graph.layers,
        }
    )
    by_layer: dict[str, dict[str, int]] = {}
    for layer_code in layer_keys:
        by_layer[layer_code] = {
            "added": sum(1 for x in added if (x.get("layer") or "SYSML") == layer_code),
            "removed": sum(1 for x in removed if (x.get("layer") or "SYSML") == layer_code),
            "modified": sum(1 for x in modified if (x["after"].get("layer") or "SYSML") == layer_code),
        }

    return {
        "before_label": before_label,
        "after_label": after_label,
        "before_digest": before_graph.model_digest,
        "after_digest": after_graph.model_digest,
        "summary": {
            "added_elements": len(added),
            "removed_elements": len(removed),
            "modified_elements": len(modified),
            "added_relations": len(added_rels),
            "removed_relations": len(removed_rels),
            "modified_relations": len(modified_rels),
            "by_layer": by_layer,
        },
        "added_elements": added,
        "removed_elements": removed,
        "modified_elements": modified,
        "added_relations": added_rels,
        "removed_relations": removed_rels,
        "modified_relations": modified_rels,
    }
