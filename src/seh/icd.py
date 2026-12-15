"""Automated Interface Control Document (ICD) extraction and publishing.

Reads a verified reference model or workcopy via ``py-capellambse`` on an
isolated temporary copy (never mutating the source) and extracts:
- ExchangeItem data dictionary (mechanism, owned ExchangeItemElements, types)
- Functional Exchanges across OA / SA / LA / PA (with endpoints, owning
  components/actors, attached ExchangeItems, and cross-layer realizations)
- Component Exchanges across OA / SA / LA / PA (with ports, convoyed items,
  and allocated functional exchanges)
- Physical Links on PA (with ports, physical nodes, and allocated component
  exchanges)
- Explicit untyped-interface gap findings (functional exchanges lacking any
  attached ExchangeItem).
"""
from __future__ import annotations

import csv
import io
from pathlib import Path
import shutil
import tempfile
import tomllib
from typing import Any

import capellambse

from . import evidence, guided, lifecycle
from .inspection import InspectionError, hashes, inside, verify_reference

LAYERS: tuple[tuple[str, str], ...] = (
    ("OA", "oa"),
    ("SA", "sa"),
    ("LA", "la"),
    ("PA", "pa"),
)


def _mechanism_name(obj: Any) -> str:
    mech = getattr(obj, "exchange_mechanism", None)
    if mech is None:
        return "UNSET"
    return str(mech.name if hasattr(mech, "name") else mech)


def _layer_of(obj: Any) -> str:
    cur = obj
    while cur is not None:
        cls_name = type(cur).__name__
        if cls_name == "OperationalAnalysis":
            return "OA"
        if cls_name == "SystemAnalysis":
            return "SA"
        if cls_name == "LogicalArchitecture":
            return "LA"
        if cls_name == "PhysicalArchitecture":
            return "PA"
        cur = getattr(cur, "parent", None)
    return "UNKNOWN"


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _load_model_readonly(root: Path, workcopy: str | None) -> tuple[Path, str, dict[str, str], Path]:
    if workcopy:
        folder, state, before = lifecycle.load_state(root, workcopy, strict=False)
        return folder / "project", state["entrypoint"], before, folder
    config = tomllib.loads((root / "config/model.toml").read_text(encoding="utf-8"))["reference_model"]
    entry_path, before = verify_reference(root, config)
    return entry_path.parent, entry_path.name, before, entry_path.parent


def extract_icd(
    root: Path,
    *,
    workcopy: str | None = None,
    records: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract a complete structured ICD dataset from a verified Capella model."""
    source_dir, entrypoint, before_hashes, _ = _load_model_readonly(root, workcopy)
    base_digest = evidence.digest(before_hashes)

    links_by_model_id: dict[str, list[dict[str, str]]] = {}
    if records is not None:
        for link in records.get("links", []):
            if link.get("status") == "rejected":
                continue
            links_by_model_id.setdefault(link["model_id"], []).append(
                {
                    "link_id": link["id"],
                    "record_id": link["record_id"],
                    "relation": link["relation"],
                    "status": link["status"],
                }
            )

    with tempfile.TemporaryDirectory(prefix=".seh-icd-") as tmp:
        copy_dir = Path(tmp) / "project"
        shutil.copytree(source_dir, copy_dir)
        if hashes(copy_dir) != before_hashes:
            raise InspectionError("Model changed during ICD staging")

        with lifecycle.library_warnings() as warnings:
            model = capellambse.MelodyModel(copy_dir / entrypoint)

            # 1. ExchangeItems catalog
            used_by: dict[str, list[str]] = {}
            exchange_items_map: dict[str, dict[str, Any]] = {}
            for ei in sorted(model.search("ExchangeItem"), key=lambda x: (_layer_of(x), x.name, x.uuid)):
                elements: list[dict[str, Any]] = []
                for elem in getattr(ei, "elements", []):
                    etype = getattr(elem, "type", None)
                    elements.append(
                        {
                            "id": elem.uuid,
                            "name": elem.name,
                            "type_id": etype.uuid if etype is not None else None,
                            "type_name": etype.name if etype is not None else None,
                        }
                    )
                parent_pkg = getattr(ei, "parent", None)
                exchange_items_map[ei.uuid] = {
                    "id": ei.uuid,
                    "name": ei.name,
                    "layer": _layer_of(ei),
                    "package_id": parent_pkg.uuid if parent_pkg is not None else None,
                    "package_name": getattr(parent_pkg, "name", "") if parent_pkg is not None else "",
                    "mechanism": _mechanism_name(ei),
                    "description": _text(getattr(ei, "description", "")),
                    "elements": elements,
                    "used_by_exchange_ids": [],
                    "linked_records": links_by_model_id.get(ei.uuid, []),
                }

            # 2. Functional Exchanges (OA/SA/LA/PA)
            functional_exchanges: list[dict[str, Any]] = []
            layer_stats: dict[str, dict[str, int]] = {}
            for layer_code, attr in LAYERS:
                layer_obj = getattr(model, attr, None)
                if layer_obj is None:
                    continue
                fx_attr = "all_activity_exchanges" if layer_code == "OA" else "all_function_exchanges"
                fxs = sorted(getattr(layer_obj, fx_attr, []), key=lambda x: (x.name, x.uuid))
                typed_count = 0
                for fx in fxs:
                    src = getattr(fx, "source", None)
                    tgt = getattr(fx, "target", None)
                    if layer_code == "OA":
                        src_fn, tgt_fn = src, tgt
                        src_port_id, src_port_name = None, ""
                        tgt_port_id, tgt_port_name = None, ""
                    else:
                        src_port_id = src.uuid if src is not None else None
                        src_port_name = getattr(src, "name", "") if src is not None else ""
                        tgt_port_id = tgt.uuid if tgt is not None else None
                        tgt_port_name = getattr(tgt, "name", "") if tgt is not None else ""
                        src_fn = getattr(src, "parent", None) if src is not None else None
                        tgt_fn = getattr(tgt, "parent", None) if tgt is not None else None

                    src_owner = getattr(src_fn, "owner", None) if src_fn is not None else None
                    tgt_owner = getattr(tgt_fn, "owner", None) if tgt_fn is not None else None

                    attached_items: list[dict[str, str]] = []
                    for ei in getattr(fx, "exchanged_items", []):
                        used_by.setdefault(ei.uuid, []).append(fx.uuid)
                        attached_items.append(
                            {
                                "id": ei.uuid,
                                "name": ei.name,
                                "mechanism": _mechanism_name(ei),
                            }
                        )
                    is_typed = bool(attached_items)
                    if is_typed:
                        typed_count += 1

                    realized_ids = sorted(
                        r.uuid for r in getattr(fx, "realized_functional_exchanges", [])
                    )
                    functional_exchanges.append(
                        {
                            "id": fx.uuid,
                            "name": fx.name,
                            "layer": layer_code,
                            "description": _text(getattr(fx, "description", "")),
                            "source_port_id": src_port_id,
                            "source_port_name": src_port_name,
                            "source_function_id": src_fn.uuid if src_fn is not None else None,
                            "source_function_name": getattr(src_fn, "name", "") if src_fn is not None else "",
                            "source_owner_id": src_owner.uuid if src_owner is not None else None,
                            "source_owner_name": getattr(src_owner, "name", "") if src_owner is not None else "",
                            "target_port_id": tgt_port_id,
                            "target_port_name": tgt_port_name,
                            "target_function_id": tgt_fn.uuid if tgt_fn is not None else None,
                            "target_function_name": getattr(tgt_fn, "name", "") if tgt_fn is not None else "",
                            "target_owner_id": tgt_owner.uuid if tgt_owner is not None else None,
                            "target_owner_name": getattr(tgt_owner, "name", "") if tgt_owner is not None else "",
                            "exchange_items": attached_items,
                            "typed": is_typed,
                            "realized_exchange_ids": realized_ids,
                            "linked_records": links_by_model_id.get(fx.uuid, []),
                        }
                    )
                layer_stats[layer_code] = {
                    "functional_exchanges": len(fxs),
                    "typed_functional_exchanges": typed_count,
                    "untyped_functional_exchanges": len(fxs) - typed_count,
                }

            # 3. Component Exchanges (OA/SA/LA/PA)
            component_exchanges: list[dict[str, Any]] = []
            for layer_code, attr in LAYERS:
                layer_obj = getattr(model, attr, None)
                if layer_obj is None:
                    continue
                cx_attr = "all_communication_means" if layer_code == "OA" else "all_component_exchanges"
                cxs = sorted(getattr(layer_obj, cx_attr, []), key=lambda x: (x.name, x.uuid))
                for cx in cxs:
                    src = getattr(cx, "source", None)
                    tgt = getattr(cx, "target", None)
                    src_comp = getattr(src, "parent", None) if src is not None else None
                    tgt_comp = getattr(tgt, "parent", None) if tgt is not None else None
                    convoyed: list[dict[str, str]] = []
                    for ei in getattr(cx, "convoyed_informations", []):
                        used_by.setdefault(ei.uuid, []).append(cx.uuid)
                        convoyed.append(
                            {
                                "id": ei.uuid,
                                "name": ei.name,
                                "mechanism": _mechanism_name(ei),
                            }
                        )
                    alloc_fx = sorted(f.uuid for f in getattr(cx, "allocated_functional_exchanges", []))
                    kind_val = getattr(cx, "kind", None)
                    kind_str = str(kind_val.name if kind_val is not None and hasattr(kind_val, "name") else (kind_val or ""))
                    component_exchanges.append(
                        {
                            "id": cx.uuid,
                            "name": cx.name,
                            "layer": layer_code,
                            "kind": kind_str,
                            "description": _text(getattr(cx, "description", "")),
                            "source_port_id": src.uuid if src is not None else None,
                            "source_port_name": getattr(src, "name", "") if src is not None else "",
                            "source_component_id": src_comp.uuid if src_comp is not None else None,
                            "source_component_name": getattr(src_comp, "name", "") if src_comp is not None else "",
                            "target_port_id": tgt.uuid if tgt is not None else None,
                            "target_port_name": getattr(tgt, "name", "") if tgt is not None else "",
                            "target_component_id": tgt_comp.uuid if tgt_comp is not None else None,
                            "target_component_name": getattr(tgt_comp, "name", "") if tgt_comp is not None else "",
                            "exchange_items": convoyed,
                            "allocated_functional_exchange_ids": alloc_fx,
                            "linked_records": links_by_model_id.get(cx.uuid, []),
                        }
                    )

            # 4. Physical Links (PA)
            physical_links: list[dict[str, Any]] = []
            pa_layer = getattr(model, "pa", None)
            if pa_layer is not None:
                for pl in sorted(getattr(pa_layer, "all_physical_links", []), key=lambda x: (x.name, x.uuid)):
                    ends: list[dict[str, Any]] = []
                    for port in getattr(pl, "ends", []):
                        comp = getattr(port, "parent", None)
                        ends.append(
                            {
                                "port_id": port.uuid,
                                "port_name": getattr(port, "name", ""),
                                "component_id": comp.uuid if comp is not None else None,
                                "component_name": getattr(comp, "name", "") if comp is not None else "",
                            }
                        )
                    alloc_cx = sorted(c.uuid for c in getattr(pl, "allocated_component_exchanges", []))
                    physical_links.append(
                        {
                            "id": pl.uuid,
                            "name": pl.name,
                            "layer": "PA",
                            "description": _text(getattr(pl, "description", "")),
                            "endpoints": ends,
                            "allocated_component_exchange_ids": alloc_cx,
                            "linked_records": links_by_model_id.get(pl.uuid, []),
                        }
                    )

            for ei_id, ex_list in used_by.items():
                if ei_id in exchange_items_map:
                    exchange_items_map[ei_id]["used_by_exchange_ids"] = sorted(set(ex_list))

            model_name = getattr(model, "name", entrypoint)

    if hashes(source_dir) != before_hashes:
        raise InspectionError("Source model changed during ICD extraction")

    # 5. Explicit interface gaps (never fabricated, always traceable to UUIDs)
    gaps: list[dict[str, Any]] = []
    for fx in functional_exchanges:
        if not fx["typed"]:
            gaps.append(
                {
                    "kind": "untyped_functional_exchange",
                    "layer": fx["layer"],
                    "id": fx["id"],
                    "name": fx["name"],
                    "detail": "Functional exchange has no attached ExchangeItem.",
                }
            )
    for ei in exchange_items_map.values():
        if not ei["used_by_exchange_ids"]:
            gaps.append(
                {
                    "kind": "unused_exchange_item",
                    "layer": ei["layer"],
                    "id": ei["id"],
                    "name": ei["name"],
                    "detail": "ExchangeItem is defined in a package but not conveyed by any Functional or Component Exchange.",
                }
            )

    total_fx = len(functional_exchanges)
    typed_fx = sum(1 for fx in functional_exchanges if fx["typed"])
    coverage = round(100.0 * typed_fx / total_fx, 1) if total_fx else None

    return {
        "schema_version": 1,
        "model_name": model_name,
        "workcopy": workcopy,
        "base_digest": base_digest,
        "summary": {
            "exchange_item_count": len(exchange_items_map),
            "functional_exchange_count": total_fx,
            "typed_functional_exchange_count": typed_fx,
            "untyped_functional_exchange_count": total_fx - typed_fx,
            "typing_coverage_pct": coverage,
            "component_exchange_count": len(component_exchanges),
            "physical_link_count": len(physical_links),
            "gap_count": len(gaps),
            "by_layer": layer_stats,
        },
        "exchange_items": list(exchange_items_map.values()),
        "functional_exchanges": functional_exchanges,
        "component_exchanges": component_exchanges,
        "physical_links": physical_links,
        "gaps": gaps,
        "warnings": sorted(warnings),
        "scope": "Structural interface inventory extracted via py-capellambse; not native Capella validation or behavioral verification.",
    }


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip() or "-"


def render_markdown(icd_data: dict[str, Any]) -> str:
    """Render an ICD dictionary as a clean Markdown document."""
    s = icd_data["summary"]
    cov = f"{s['typing_coverage_pct']}%" if s["typing_coverage_pct"] is not None else "n/a"
    lines: list[str] = [
        f"# Interface Control Document (ICD) — {icd_data['model_name']}",
        "",
        f"- **Workcopy:** `{icd_data['workcopy'] or 'reference'}`",
        f"- **Model revision digest:** `{icd_data['base_digest']}`",
        f"- **ExchangeItems:** {s['exchange_item_count']}",
        f"- **Functional Exchanges:** {s['functional_exchange_count']} ({s['typed_functional_exchange_count']} typed, {s['untyped_functional_exchange_count']} untyped; coverage {cov})",
        f"- **Component Exchanges:** {s['component_exchange_count']}",
        f"- **Physical Links:** {s['physical_link_count']}",
        f"- **Interface Gaps:** {s['gap_count']}",
        f"- **Scope note:** {icd_data['scope']}",
        "",
        "## Layer Summary",
        "",
        "| Layer | Functional Exchanges | Typed | Untyped |",
        "| --- | ---: | ---: | ---: |",
    ]
    for layer_code, counts in s["by_layer"].items():
        lines.append(
            f"| {layer_code} | {counts['functional_exchanges']} | {counts['typed_functional_exchanges']} | {counts['untyped_functional_exchanges']} |"
        )

    lines.extend(["", "## ExchangeItem Data Dictionary", ""])
    if icd_data["exchange_items"]:
        lines.append("| Layer | Name | Mechanism | Package | Elements | UUID |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for ei in icd_data["exchange_items"]:
            elems = ", ".join(
                f"{e['name']}: {e['type_name'] or 'untyped'}" for e in ei["elements"]
            ) or "-"
            lines.append(
                f"| {ei['layer']} | {_md_cell(ei['name'])} | {ei['mechanism']} | {_md_cell(ei['package_name'])} | {_md_cell(elems)} | `{ei['id']}` |"
            )
    else:
        lines.append("_No ExchangeItems defined in model._")

    lines.extend(["", "## Functional Interface Matrix", ""])
    if icd_data["functional_exchanges"]:
        lines.append("| Layer | Exchange | Source (Owner / Function) | Target (Owner / Function) | ExchangeItems | UUID |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for fx in icd_data["functional_exchanges"]:
            src = f"{fx['source_owner_name'] or '-'} / {fx['source_function_name'] or '-'}"
            tgt = f"{fx['target_owner_name'] or '-'} / {fx['target_function_name'] or '-'}"
            items = ", ".join(f"{i['name']} ({i['mechanism']})" for i in fx["exchange_items"]) or "**UNTYPED**"
            lines.append(
                f"| {fx['layer']} | {_md_cell(fx['name'])} | {_md_cell(src)} | {_md_cell(tgt)} | {_md_cell(items)} | `{fx['id']}` |"
            )
    else:
        lines.append("_No Functional Exchanges present._")

    lines.extend(["", "## Component Interface Matrix", ""])
    if icd_data["component_exchanges"]:
        lines.append("| Layer | Name | Kind | Source Component (Port) | Target Component (Port) | Convoyed Items | Allocated FEs | UUID |")
        lines.append("| --- | --- | --- | --- | --- | --- | ---: | --- |")
        for cx in icd_data["component_exchanges"]:
            src = f"{cx['source_component_name'] or '-'} ({cx['source_port_name'] or '-'})"
            tgt = f"{cx['target_component_name'] or '-'} ({cx['target_port_name'] or '-'})"
            items = ", ".join(i["name"] for i in cx["exchange_items"]) or "-"
            lines.append(
                f"| {cx['layer']} | {_md_cell(cx['name'])} | {_md_cell(cx['kind'])} | {_md_cell(src)} | {_md_cell(tgt)} | {_md_cell(items)} | {len(cx['allocated_functional_exchange_ids'])} | `{cx['id']}` |"
            )
    else:
        lines.append("_No Component Exchanges present._")

    lines.extend(["", "## Physical Link Matrix", ""])
    if icd_data["physical_links"]:
        lines.append("| Name | Endpoints | Allocated Component Exchanges | UUID |")
        lines.append("| --- | --- | ---: | --- |")
        for pl in icd_data["physical_links"]:
            eps = " <-> ".join(
                f"{e['component_name'] or '-'} ({e['port_name'] or '-'})" for e in pl["endpoints"]
            )
            lines.append(
                f"| {_md_cell(pl['name'])} | {_md_cell(eps)} | {len(pl['allocated_component_exchange_ids'])} | `{pl['id']}` |"
            )
    else:
        lines.append("_No Physical Links present._")

    lines.extend(["", "## Explicit Interface Gaps", ""])
    if icd_data["gaps"]:
        lines.append("| Kind | Layer | Name | UUID | Detail |")
        lines.append("| --- | --- | --- | --- | --- |")
        for g in icd_data["gaps"]:
            lines.append(
                f"| {g['kind']} | {g['layer']} | {_md_cell(g['name'])} | `{g['id']}` | {_md_cell(g['detail'])} |"
            )
    else:
        lines.append("No interface typing or unused-item gaps detected.")

    return "\n".join(lines) + "\n"


def render_csv(icd_data: dict[str, Any]) -> str:
    """Render flat interface matrix CSV (functional, component, and physical)."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "category",
            "layer",
            "id",
            "name",
            "source_owner",
            "source_function",
            "source_port",
            "target_owner",
            "target_function",
            "target_port",
            "exchange_items",
            "mechanisms",
            "typed",
            "linked_records",
        ]
    )
    for fx in icd_data["functional_exchanges"]:
        writer.writerow(
            [
                "functional_exchange",
                fx["layer"],
                fx["id"],
                fx["name"],
                fx["source_owner_name"],
                fx["source_function_name"],
                fx["source_port_name"],
                fx["target_owner_name"],
                fx["target_function_name"],
                fx["target_port_name"],
                "; ".join(i["name"] for i in fx["exchange_items"]),
                "; ".join(i["mechanism"] for i in fx["exchange_items"]),
                "true" if fx["typed"] else "false",
                "; ".join(r["record_id"] for r in fx["linked_records"]),
            ]
        )
    for cx in icd_data["component_exchanges"]:
        writer.writerow(
            [
                "component_exchange",
                cx["layer"],
                cx["id"],
                cx["name"],
                cx["source_component_name"],
                "",
                cx["source_port_name"],
                cx["target_component_name"],
                "",
                cx["target_port_name"],
                "; ".join(i["name"] for i in cx["exchange_items"]),
                "; ".join(i["mechanism"] for i in cx["exchange_items"]),
                "true" if cx["exchange_items"] else "false",
                "; ".join(r["record_id"] for r in cx["linked_records"]),
            ]
        )
    for pl in icd_data["physical_links"]:
        ep0 = pl["endpoints"][0] if len(pl["endpoints"]) > 0 else {}
        ep1 = pl["endpoints"][1] if len(pl["endpoints"]) > 1 else {}
        writer.writerow(
            [
                "physical_link",
                pl["layer"],
                pl["id"],
                pl["name"],
                ep0.get("component_name", ""),
                "",
                ep0.get("port_name", ""),
                ep1.get("component_name", ""),
                "",
                ep1.get("port_name", ""),
                "",
                "",
                "n/a",
                "; ".join(r["record_id"] for r in pl["linked_records"]),
            ]
        )
    return buf.getvalue()


def generate(
    root: Path,
    output: Path,
    *,
    workcopy: str | None = None,
    records_path: Path | None = None,
) -> dict[str, Any]:
    """Generate an atomic ICD report bundle under reports/."""
    target = inside(root, str(output))
    if (root / "reports") not in target.parents or target.exists():
        raise InspectionError("Choose a new directory under reports/")

    records = None
    if records_path is not None:
        records = guided.read_records(root, records_path, workcopy)
    elif workcopy and (lifecycle.directory(root, workcopy) / "linked-evidence.json").is_file():
        records = guided.read_records(root, None, workcopy)

    data = extract_icd(root, workcopy=workcopy, records=records)
    md_text = render_markdown(data)
    csv_text = render_csv(data)

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".seh-icd-") as tmp:
        stage = Path(tmp) / "icd"
        stage.mkdir()
        lifecycle.write_json(stage / "ICD.json", data)
        (stage / "ICD.md").write_text(md_text, encoding="utf-8")
        (stage / "interfaces.csv").write_text(csv_text, encoding="utf-8")
        stage.rename(target)

    return {
        "passed": True,
        "workcopy": workcopy,
        "base_digest": data["base_digest"],
        "summary": data["summary"],
        "outputs": {
            "json": (target / "ICD.json").relative_to(root).as_posix(),
            "markdown": (target / "ICD.md").relative_to(root).as_posix(),
            "csv": (target / "interfaces.csv").relative_to(root).as_posix(),
        },
        "scope": data["scope"],
    }
