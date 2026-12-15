"""Eclipse SysON & OMG Systems Modeling API v2 REST bridge (bounded & loss-aware).

Speaks the standard OMG Systems Modeling API & Services REST specification
(``/projects``, ``/projects/{id}/branches``, ``/projects/{id}/commits``,
``/projects/{id}/commits/{cid}/elements``) with pagination and optional Eclipse
SysON textual export endpoints using only the Python standard library.

Safety & interoperability invariants:
- Output filenames are validated as a single local ``.sysml`` basename BEFORE
  any HTTP request or filesystem write (rejects absolute, nested, and ``..`` paths).
- Only HTTP 404/405/501 triggers fallback from textual export to OMG JSON
  element rendering; auth (401/403), server (5xx), and network errors propagate.
- Partial/lossy OMG JSON imports explicitly record ``lost_kinds`` and ``lost_ids``
  and mark ``writable_baseline = False`` so lossy imports cannot be pushed back.
- Remote pushes require explicit opt-in (``confirm_remote_write=True``), server
  commit-creation capability confirmation (Eclipse SysON 2026.9 documents single
  commit per project), matching ``expected_base_commit_id``, zero syntax/semantic
  errors across ALL workcopy ``.sysml`` files, a confirmed non-empty remote
  commit ID, and post-push read-back verification.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

from ...evidence import digest
from ...inspection import InspectionError, hashes
from ...lifecycle import directory, load_state, write_json
from .diff import diff_graphs
from .linter_rules import lint_sysmlv2
from .resolver import collect_project_sysml_files, project_to_ir, resolve_path

_SUPPORTED_OMG_TYPES: frozenset[str] = frozenset(
    {
        "Package",
        "PartDefinition",
        "PartUsage",
        "PortDefinition",
        "PortUsage",
        "ActionDefinition",
        "ActionUsage",
        "ItemDefinition",
        "ItemUsage",
        "RequirementDefinition",
        "RequirementUsage",
        "ConnectionUsage",
        "AllocationUsage",
    }
)


class SysONHTTPError(InspectionError):
    """HTTP error from a SysON / OMG Systems Modeling API server with status code."""

    def __init__(self, status_code: int, method: str, path: str, detail: str) -> None:
        self.status_code = status_code
        self.method = method
        self.path = path
        self.detail = detail
        super().__init__(f"SysON HTTP {status_code} on {method} {path}: {detail}")


def validate_local_sysml_filename(filename: str) -> str:
    """Validate that ``filename`` is a single safe local ``.sysml`` basename."""
    if not isinstance(filename, str) or not filename.strip():
        raise InspectionError("Output filename must be a non-empty .sysml basename")
    if filename != filename.strip():
        raise InspectionError(f"Invalid .sysml filename (leading/trailing whitespace): {filename!r}")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise InspectionError(f"Output filename must be a single local basename without path separators: {filename!r}")
    p = Path(filename)
    if p.is_absolute() or p.name != filename or p.drive or p.root:
        raise InspectionError(f"Output filename must be a relative single basename: {filename!r}")
    if not filename.endswith(".sysml") or len(filename) <= len(".sysml"):
        raise InspectionError(f"Output filename must end with '.sysml': {filename!r}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", filename):
        raise InspectionError(f"Output filename contains unsupported characters: {filename!r}")
    return filename


def _safe_sysml_ident(name: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return name
    escaped = name.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def _owner_id(el: dict[str, Any]) -> str | None:
    for key in ("owner", "owningNamespace", "owningMembership"):
        val = el.get(key)
        if isinstance(val, dict) and val.get("@id"):
            return str(val["@id"])
        if isinstance(val, str) and val:
            return val
    return None


def _ref_id(val: Any) -> str | None:
    if isinstance(val, dict) and val.get("@id"):
        return str(val["@id"])
    if isinstance(val, str) and val:
        return val
    return None


def render_omg_elements_to_sysml(
    project_name: str,
    elements: list[dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    """Render OMG REST JSON elements into hierarchy-preserving ``.sysml`` + loss report.

    Preserves ownership trees, typing, ports, connections, and allocations.
    Explicitly records any unsupported element kinds or unnamed elements in
    ``fidelity["lost_elements"]`` so lossy imports are never silently treated as
    lossless or writable baselines.
    """
    by_id: dict[str, dict[str, Any]] = {}
    for el in elements:
        eid = str(el.get("@id") or "").strip()
        if eid:
            by_id[eid] = el

    lost: list[dict[str, str]] = []
    renderable: dict[str, dict[str, Any]] = {}
    children_by_owner: dict[str | None, list[str]] = defaultdict(list)

    for idx, el in enumerate(elements):
        el_type = str(el.get("@type") or "").strip()
        el_id = str(el.get("@id") or f"anon-{idx}").strip()
        name = str(el.get("name") or el.get("declaredName") or "").strip()

        if el_type not in _SUPPORTED_OMG_TYPES:
            lost.append({"id": el_id, "kind": el_type or "Unknown", "reason": "unsupported_omg_type"})
            continue
        if not name and el_type not in ("ConnectionUsage", "AllocationUsage"):
            lost.append({"id": el_id, "kind": el_type, "reason": "unnamed_element"})
            continue

        renderable[el_id] = el
        owner = _owner_id(el)
        if owner not in by_id or owner not in renderable and owner not in {
            str(e.get("@id", "")) for e in elements if str(e.get("@type", "")) in _SUPPORTED_OMG_TYPES
        }:
            owner = None
        children_by_owner[owner].append(el_id)

    name_by_id: dict[str, str] = {}
    for eid, el in renderable.items():
        nm = str(el.get("name") or el.get("declaredName") or "").strip()
        if nm:
            name_by_id[eid] = nm

    def _type_clause(el: dict[str, Any]) -> str:
        tref = _ref_id(el.get("type")) or _ref_id(el.get("definition"))
        if tref and tref in name_by_id:
            return f" : {_safe_sysml_ident(name_by_id[tref])}"
        if isinstance(el.get("typeName"), str) and el["typeName"].strip():
            return f" : {el['typeName'].strip()}"
        return ""

    def _emit_node(eid: str, indent: str, out: list[str]) -> None:
        el = renderable[eid]
        el_type = str(el["@type"])
        name = str(el.get("name") or el.get("declaredName") or "").strip()
        kids = children_by_owner.get(eid, [])

        if el_type == "ConnectionUsage":
            src = _ref_id(el.get("source"))
            dst = _ref_id(el.get("target"))
            src_name = _safe_sysml_ident(name_by_id[src]) if src and src in name_by_id else None
            dst_name = _safe_sysml_ident(name_by_id[dst]) if dst and dst in name_by_id else None
            if not src_name or not dst_name:
                lost.append({"id": eid, "kind": el_type, "reason": "unresolved_connection_endpoints"})
                return
            cname = f" {_safe_sysml_ident(name)}" if name else ""
            out.append(f"{indent}connection{cname} connect {src_name} to {dst_name};")
            return

        if el_type == "AllocationUsage":
            src = _ref_id(el.get("source"))
            dst = _ref_id(el.get("target"))
            src_name = _safe_sysml_ident(name_by_id[src]) if src and src in name_by_id else None
            dst_name = _safe_sysml_ident(name_by_id[dst]) if dst and dst in name_by_id else None
            if not src_name or not dst_name:
                lost.append({"id": eid, "kind": el_type, "reason": "unresolved_allocation_endpoints"})
                return
            out.append(f"{indent}allocate {src_name} to {dst_name};")
            return

        kw_map = {
            "Package": "package",
            "PartDefinition": "part def",
            "PartUsage": "part",
            "PortDefinition": "port def",
            "PortUsage": "port",
            "ActionDefinition": "action def",
            "ActionUsage": "action",
            "ItemDefinition": "item def",
            "ItemUsage": "item",
            "RequirementDefinition": "requirement def",
            "RequirementUsage": "requirement",
        }
        kw = kw_map[el_type]
        direction = str(el.get("direction") or "").strip()
        dir_prefix = f"{direction} " if direction in ("in", "out", "inout") and el_type in ("PortUsage", "ItemUsage") else ""
        tclause = _type_clause(el) if el_type != "Package" else ""
        out.append(f"{indent}{dir_prefix}{kw} {_safe_sysml_ident(name)}{tclause} {{")
        if eid and not eid.startswith("anon-") and el_type != "Package":
            escaped = eid.replace("\\", "\\\\").replace('"', '\\"')
            out.append(f'{indent}    @seh::id {{ value = "{escaped}"; }}')
        for kid in kids:
            _emit_node(kid, indent + "    ", out)
        out.append(f"{indent}}}")

    roots = children_by_owner.get(None, [])
    lines: list[str] = []
    all_roots_are_packages = bool(roots) and all(renderable[r]["@type"] == "Package" for r in roots)
    if all_roots_are_packages:
        for r in roots:
            _emit_node(r, "", lines)
    else:
        pkg = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in (project_name or "SysONModel"))
        if not pkg or pkg[0].isdigit():
            pkg = "Pkg_" + pkg
        lines.append(f"package {pkg} {{")
        for r in roots:
            _emit_node(r, "    ", lines)
        lines.append("}")

    lossy = bool(lost)
    fidelity = {
        "import_fidelity": "omg_json_lossy_partial" if lossy else "omg_json_lossless",
        "writable_baseline": not lossy,
        "rendered_count": len(renderable),
        "lost_count": len(lost),
        "lost_kinds": sorted({item["kind"] for item in lost}),
        "lost_ids": [item["id"] for item in lost],
        "lost_elements": lost,
    }
    return "\n".join(lines) + "\n", fidelity


def _next_page_path(headers: dict[str, str], base_url: str) -> str | None:
    """Extract RFC 5988 ``Link: <...>; rel="next"`` pagination path if present."""
    link = headers.get("Link") or headers.get("link") or ""
    match = re.search(r'<([^>]+)>\s*;\s*rel="next"', link)
    if not match:
        return None
    href = match.group(1).strip()
    if href.startswith(base_url):
        return href[len(base_url) :]
    parsed = urlparse.urlparse(href)
    if parsed.scheme in ("http", "https"):
        return parsed.path + (f"?{parsed.query}" if parsed.query else "")
    return href


class SysONClient:
    """Stdlib HTTP client for Eclipse SysON and OMG Systems Modeling API v2 servers."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 30.0,
        transport: Callable[[str, str, bytes | None, dict[str, str]], tuple[int, str, bytes] | tuple[int, dict[str, str], bytes]] | None = None,
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        parsed = urlparse.urlparse(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise InspectionError(f"Invalid SysON server URL: '{base_url}'")
        self.base_url = cleaned
        self.token = token if token is not None else os.environ.get("SEH_SYSON_TOKEN")
        self.timeout = timeout
        self._transport = transport

    def _headers(self, *, accept: str = "application/json", content_type: str | None = None) -> dict[str, str]:
        hdrs = {"Accept": accept, "User-Agent": "SEH-SysMLv2-Client/0.2"}
        if content_type:
            hdrs["Content-Type"] = content_type
        if self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        return hdrs

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        accept: str = "application/json",
        content_type: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        headers = self._headers(accept=accept, content_type=content_type)
        if self._transport is not None:
            resp = self._transport(method, path, body, headers)
            status = int(resp[0])
            raw_hdrs = resp[1]
            resp_headers = raw_hdrs if isinstance(raw_hdrs, dict) else {"Content-Type": str(raw_hdrs)}
            raw = resp[2]
            if status >= 400:
                detail = raw.decode("utf-8", errors="replace")[:300]
                raise SysONHTTPError(status, method, path, detail)
            return status, resp_headers, raw
        url = f"{self.base_url}{path}"
        req = urlrequest.Request(url, data=body, headers=headers, method=method)
        try:
            with urlrequest.urlopen(req, timeout=self.timeout) as resp_obj:
                status = int(getattr(resp_obj, "status", 200))
                resp_headers = {k: v for k, v in resp_obj.headers.items()}
                return status, resp_headers, resp_obj.read()
        except urlerror.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise SysONHTTPError(int(exc.code), method, path, detail)
        except urlerror.URLError as exc:
            raise InspectionError(f"Cannot reach SysON server at {url}: {exc.reason}")

    def _get_json(self, path: str) -> tuple[Any, dict[str, str]]:
        _, hdrs, raw = self._request_raw("GET", path)
        try:
            return json.loads(raw.decode("utf-8")), hdrs
        except json.JSONDecodeError as exc:
            raise InspectionError(f"Invalid JSON from SysON {path}: {exc}")

    def _get_paginated_list(self, path: str, *, max_pages: int = 50) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        current: str | None = path
        seen_paths: set[str] = set()
        for _ in range(max_pages):
            if current is None or current in seen_paths:
                break
            seen_paths.add(current)
            data, hdrs = self._get_json(current)
            if not isinstance(data, list):
                raise InspectionError(f"Expected a JSON list from GET {current}")
            items.extend(dict(item) for item in data if isinstance(item, dict))
            current = _next_page_path(hdrs, self.base_url)
        return items

    def list_projects(self) -> list[dict[str, Any]]:
        """List projects via paginated ``GET /projects``."""
        return self._get_paginated_list("/projects")

    def get_project(self, project_id: str) -> dict[str, Any]:
        pid = urlparse.quote(project_id, safe="")
        data, _ = self._get_json(f"/projects/{pid}")
        if not isinstance(data, dict):
            raise InspectionError(f"Unexpected project payload for '{project_id}'")
        return dict(data)

    def list_branches(self, project_id: str) -> list[dict[str, Any]]:
        pid = urlparse.quote(project_id, safe="")
        return self._get_paginated_list(f"/projects/{pid}/branches")

    def list_commits(self, project_id: str) -> list[dict[str, Any]]:
        pid = urlparse.quote(project_id, safe="")
        return self._get_paginated_list(f"/projects/{pid}/commits")

    def resolve_commit_id(
        self,
        project_id: str,
        *,
        commit_id: str | None = None,
        branch_id: str | None = None,
    ) -> str:
        """Resolve an explicit commit_id, branch head, or latest project commit."""
        if commit_id and branch_id:
            raise InspectionError("Specify either commit_id or branch_id, not both")
        if commit_id:
            return commit_id
        if branch_id:
            pid = urlparse.quote(project_id, safe="")
            bid = urlparse.quote(branch_id, safe="")
            branch, _ = self._get_json(f"/projects/{pid}/branches/{bid}")
            head = branch.get("head") if isinstance(branch, dict) else None
            head_id = _ref_id(head)
            if not head_id:
                raise InspectionError(f"SysON branch '{branch_id}' has no head commit")
            return head_id
        commits = self.list_commits(project_id)
        if not commits:
            raise InspectionError(f"SysON project '{project_id}' has no commits yet")
        latest = str(commits[-1].get("@id") or commits[-1].get("id") or "").strip()
        if not latest:
            raise InspectionError(f"SysON project '{project_id}' returned a commit without '@id'")
        return latest

    def get_elements(self, project_id: str, commit_id: str) -> list[dict[str, Any]]:
        pid = urlparse.quote(project_id, safe="")
        cid = urlparse.quote(commit_id, safe="")
        return self._get_paginated_list(f"/projects/{pid}/commits/{cid}/elements")

    def capabilities(self, project_id: str) -> dict[str, Any]:
        """Probe server commit-creation capability.

        Defaults to ``supports_commit_creation = False`` (matching Eclipse SysON
        2026.9's documented single-commit-per-project API limitation) unless the
        server explicitly advertises commit creation via ``/capabilities`` or
        ``OPTIONS /projects/{id}/commits`` returning ``POST`` in ``Allow``.
        """
        pid = urlparse.quote(project_id, safe="")
        try:
            data, _ = self._get_json("/capabilities")
            if isinstance(data, dict) and "supports_commit_creation" in data:
                return {
                    "supports_commit_creation": bool(data["supports_commit_creation"]),
                    "server": str(data.get("server", "unknown")),
                    "source": "capabilities_endpoint",
                }
        except SysONHTTPError as exc:
            if exc.status_code not in (404, 405, 501):
                raise

        try:
            _, hdrs, _ = self._request_raw("OPTIONS", f"/projects/{pid}/commits")
            allow = hdrs.get("Allow") or hdrs.get("allow") or ""
            methods = {m.strip().upper() for m in allow.split(",") if m.strip()}
            return {
                "supports_commit_creation": "POST" in methods,
                "server": hdrs.get("Server", "unknown"),
                "source": "options_allow",
            }
        except SysONHTTPError as exc:
            if exc.status_code not in (404, 405, 501):
                raise
            return {
                "supports_commit_creation": False,
                "server": "unknown",
                "source": "default_read_only",
            }

    def export_textual(
        self,
        project_id: str,
        *,
        commit_id: str | None = None,
        branch_id: str | None = None,
    ) -> tuple[str, str, dict[str, Any]]:
        """Export ``.sysml`` textual notation plus a fidelity report.

        Only falls back from ``/textual`` to OMG JSON element rendering on HTTP
        404/405/501 (unsupported endpoint). Authentication, server, and network
        errors always raise immediately.
        """
        resolved_commit = self.resolve_commit_id(project_id, commit_id=commit_id, branch_id=branch_id)
        pid = urlparse.quote(project_id, safe="")
        cid = urlparse.quote(resolved_commit, safe="")

        try:
            _, _, raw = self._request_raw(
                "GET",
                f"/projects/{pid}/commits/{cid}/textual",
                accept="text/plain, text/x-sysml, */*",
            )
            text = raw.decode("utf-8")
            if not text.strip():
                raise InspectionError(f"SysON textual export for {project_id}@{resolved_commit} returned empty content")
            return resolved_commit, text, {
                "import_fidelity": "textual_exact",
                "writable_baseline": True,
                "lost_count": 0,
                "lost_kinds": [],
                "lost_ids": [],
                "lost_elements": [],
            }
        except SysONHTTPError as exc:
            if exc.status_code not in (404, 405, 501):
                raise

        proj = self.get_project(project_id)
        elems = self.get_elements(project_id, resolved_commit)
        rendered, fidelity = render_omg_elements_to_sysml(str(proj.get("name", project_id)), elems)
        return resolved_commit, rendered, fidelity

    def push_commit(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        pid = urlparse.quote(project_id, safe="")
        blob = json.dumps(payload, sort_keys=True).encode("utf-8")
        _, _, raw = self._request_raw(
            "POST",
            f"/projects/{pid}/commits",
            body=blob,
            content_type="application/json",
        )
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise InspectionError("Expected JSON object response from POST /projects/{id}/commits")
        return dict(data)


def pull_to_workcopy(
    root: Path,
    client: SysONClient,
    project_id: str,
    destination: str,
    *,
    commit_id: str | None = None,
    branch_id: str | None = None,
    filename: str = "model.sysml",
) -> dict[str, Any]:
    """Pull a remote Eclipse SysON / OMG SysML v2 revision into a new isolated workcopy."""
    safe_name = validate_local_sysml_filename(filename)
    root = root.resolve()
    target = directory(root, destination)
    if target.exists():
        raise InspectionError(f"Destination workcopy already exists: {target}")

    resolved_commit, sysml_text, fidelity = client.export_textual(
        project_id, commit_id=commit_id, branch_id=branch_id
    )

    with tempfile.TemporaryDirectory(prefix=".seh-syson-pull-", dir=target.parent) as tmp:
        stage = Path(tmp) / "bundle"
        project_dir = stage / "project"
        project_dir.mkdir(parents=True)
        out_file = (project_dir / safe_name).resolve()
        if out_file.parent != project_dir.resolve():
            raise InspectionError(f"Output filename escaped staging directory: {filename!r}")
        out_file.write_text(sysml_text, encoding="utf-8")

        file_hashes = hashes(project_dir)
        model_digest = digest(file_hashes)
        resolved = resolve_path(project_dir)
        graph = project_to_ir(resolved, model_digest=model_digest)
        lint_rep = lint_sysmlv2(resolved, graph)

        receipt: dict[str, Any] = {
            "schema_version": 1,
            "backend": "sysmlv2",
            "action": "syson_pull",
            "server_url": client.base_url,
            "project_id": project_id,
            "branch_id": branch_id,
            "commit_id": resolved_commit,
            "workcopy": destination,
            "entrypoint": safe_name,
            "model_digest": model_digest,
            "hashes": file_hashes,
            "element_count": len(graph.elements),
            "relation_count": len(graph.relations),
            "syntax_valid": not resolved.syntax_diagnostics,
            "quality_score": lint_rep["score"],
            "quality_grade": lint_rep["grade"],
            "import_fidelity": fidelity["import_fidelity"],
            "writable_baseline": fidelity["writable_baseline"],
            "lost_count": fidelity["lost_count"],
            "lost_kinds": fidelity["lost_kinds"],
            "lost_ids": fidelity["lost_ids"],
        }
        write_json(
            stage / "state.json",
            {
                "schema_version": 1,
                "backend": "sysmlv2",
                "entrypoint": safe_name,
                "hashes": file_hashes,
                "origin": f"syson:{project_id}@{resolved_commit}",
                "writable_baseline": fidelity["writable_baseline"],
            },
        )
        write_json(stage / "syson-sync.json", receipt)
        stage.rename(target)
    return receipt


def compare_with_remote(
    root: Path,
    client: SysONClient,
    project_id: str,
    *,
    workcopy: str | None = None,
    commit_id: str | None = None,
    branch_id: str | None = None,
) -> dict[str, Any]:
    """Compare a local SEH SysML v2 model against a remote Eclipse SysON commit ephemerally."""
    from .backend import SysMLv2Backend

    be = SysMLv2Backend()
    local_ctx = be.model_context(root, workcopy=workcopy)
    local_graph = be.project(local_ctx)

    resolved_commit, remote_text, fidelity = client.export_textual(
        project_id, commit_id=commit_id, branch_id=branch_id
    )
    with tempfile.TemporaryDirectory(prefix=".seh-syson-diff-") as tmp:
        rfile = Path(tmp) / "remote.sysml"
        rfile.write_text(remote_text, encoding="utf-8")
        rhashes = hashes(Path(tmp))
        remote_resolved = resolve_path(Path(tmp))
        remote_graph = project_to_ir(remote_resolved, model_digest=digest(rhashes))

    sem_diff = diff_graphs(
        local_graph,
        remote_graph,
        workcopy or "reference",
        f"syson:{project_id}@{resolved_commit[:12]}",
    )
    return {
        "schema_version": 1,
        "server_url": client.base_url,
        "project_id": project_id,
        "branch_id": branch_id,
        "commit_id": resolved_commit,
        "local_workcopy": workcopy or "reference",
        "import_fidelity": fidelity["import_fidelity"],
        "lost_count": fidelity["lost_count"],
        "lost_kinds": fidelity["lost_kinds"],
        "diff": sem_diff,
    }


def push_workcopy(
    root: Path,
    client: SysONClient,
    project_id: str,
    workcopy: str,
    *,
    message: str = "SEH audited SysML v2 commit",
    expected_base_commit_id: str | None = None,
    confirm_remote_write: bool = False,
) -> dict[str, Any]:
    """Capability-gated, revision-verified push of a local SysML v2 workcopy to a remote server."""
    if not confirm_remote_write:
        raise InspectionError(
            "Remote SysON write requires explicit opt-in (confirm_remote_write=True / --confirm-remote-write)."
        )

    folder, state, actual = load_state(root, workcopy, strict=True)
    if state.get("writable_baseline") is False:
        raise InspectionError(
            f"Refusing to push workcopy '{workcopy}': imported as a lossy partial projection (writable_baseline=False)."
        )
    sync_file = folder / "syson-sync.json"
    if sync_file.is_file():
        sync_meta = json.loads(sync_file.read_text(encoding="utf-8"))
        if sync_meta.get("writable_baseline") is False:
            raise InspectionError(
                f"Refusing to push workcopy '{workcopy}': lossy partial SysON import ({sync_meta.get('lost_count')} lost elements)."
            )

    # Check server commit-creation capability before modifying remote state!
    caps = client.capabilities(project_id)
    if not caps["supports_commit_creation"]:
        raise InspectionError(
            f"Remote server at {client.base_url} does not advertise commit creation for project '{project_id}' "
            f"(source={caps['source']}; note: Eclipse SysON 2026.9 supports single-commit projects). Push disabled."
        )

    # Verify remote base commit matches expected_base_commit_id!
    remote_head = client.resolve_commit_id(project_id)
    if not expected_base_commit_id:
        raise InspectionError(
            f"Remote push requires explicit expected_base_commit_id (current remote head: '{remote_head}')."
        )
    if remote_head != expected_base_commit_id:
        raise InspectionError(
            f"Remote base revision mismatch: expected '{expected_base_commit_id}', remote head is '{remote_head}'."
        )

    # Validate ALL .sysml files in the workcopy (unified source-set!)
    project_dir = folder / "project"
    resolved = resolve_path(project_dir)
    if resolved.syntax_diagnostics:
        first = resolved.syntax_diagnostics[0]
        raise InspectionError(
            f"Refusing to push workcopy '{workcopy}' with syntax error at {first.file}:{first.line}:{first.col}: {first.message}"
        )
    sem_errors = [d for d in resolved.semantic_diagnostics if d.severity == "error"]
    if sem_errors:
        first_s = sem_errors[0]
        raise InspectionError(
            f"Refusing to push workcopy '{workcopy}' with semantic error {first_s.code} at "
            f"{first_s.file}:{first_s.line}:{first_s.col}: {first_s.message}"
        )

    all_sysml = collect_project_sysml_files(project_dir)
    files_payload = {
        p.relative_to(project_dir).as_posix(): p.read_text(encoding="utf-8")
        for p in all_sysml
    }
    change_items = [
        {
            "@type": f"SysML:{sym.kind.title()}{'Definition' if sym.is_definition else 'Usage'}",
            "@id": sym.id,
            "name": sym.name,
            "qualifiedName": sym.qualified_name,
        }
        for sym in resolved.symbols.values()
    ]
    commit_payload = {
        "@type": "Commit",
        "previousCommit": {"@id": expected_base_commit_id},
        "description": message,
        "modelDigest": digest(actual),
        "change": change_items,
        "textualFiles": files_payload,
    }
    remote_resp = client.push_commit(project_id, commit_payload)
    remote_commit_id = str(remote_resp.get("@id") or remote_resp.get("id") or "").strip()
    if not remote_commit_id:
        raise InspectionError("Remote server response did not include a confirmed commit '@id'")

    # Post-push read-back verification!
    verified_commit, _, readback_fidelity = client.export_textual(project_id, commit_id=remote_commit_id)
    if verified_commit != remote_commit_id:
        raise InspectionError(
            f"Post-push verification mismatch: pushed '{remote_commit_id}', read back '{verified_commit}'"
        )

    receipt = {
        "schema_version": 1,
        "action": "syson_push",
        "server_url": client.base_url,
        "project_id": project_id,
        "workcopy": workcopy,
        "base_commit_id": expected_base_commit_id,
        "remote_commit_id": remote_commit_id,
        "model_digest": digest(actual),
        "elements_pushed": len(change_items),
        "files_pushed": sorted(files_payload),
        "readback_verified": True,
        "readback_fidelity": readback_fidelity["import_fidelity"],
    }
    write_json(folder / "syson-push.json", receipt)
    return receipt
