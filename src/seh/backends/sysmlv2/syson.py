"""Eclipse SysON & OMG Systems Modeling API v2 REST bridge.

Speaks the standard OMG Systems Modeling API & Services REST specification
(``/projects``, ``/projects/{id}/commits``, ``/projects/{id}/commits/{cid}/elements``)
plus Eclipse SysON's textual ``.sysml`` export/import endpoints using only the
Python standard library (``urllib.request``).

Safety invariants:
- Never mutates ``model/`` reference files directly; pulls always stage into a
  brand-new isolated ``work/<destination>/`` bundle with SHA-256 verification.
- Never pushes a workcopy that fails ``SYS-001`` syntax validation.
- Credentials (optional Bearer token) are read from arguments or environment
  variables (``SEH_SYSON_TOKEN``), never persisted in receipts or repo files.
"""
from __future__ import annotations

from collections.abc import Callable
import json
import os
from pathlib import Path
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
from .resolver import project_to_ir, resolve_path


def _render_omg_elements_to_sysml(project_name: str, elements: list[dict[str, Any]]) -> str:
    """Deterministically render OMG REST JSON elements into valid ``.sysml`` textual notation."""
    pkg = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in (project_name or "SysONModel"))
    if not pkg or pkg[0].isdigit():
        pkg = "Pkg_" + pkg
    lines: list[str] = [f"package {pkg} {{"]
    for el in elements:
        el_type = str(el.get("@type", "")).strip()
        el_id = str(el.get("@id", "")).strip()
        name = str(el.get("name") or el.get("declaredName") or "").strip()
        if not name:
            continue
        safe_name = name if name.isidentifier() else f"'{name}'"
        id_line = f'        @seh::id {{ value = "{el_id}"; }}' if el_id else ""
        if el_type in ("PartDefinition", "PartUsage"):
            kw = "part def" if el_type == "PartDefinition" else "part"
            lines.append(f"    {kw} {safe_name} {{")
            if id_line:
                lines.append(id_line)
            lines.append("    }")
        elif el_type in ("ActionDefinition", "ActionUsage"):
            kw = "action def" if el_type == "ActionDefinition" else "action"
            lines.append(f"    {kw} {safe_name} {{")
            if id_line:
                lines.append(id_line)
            lines.append("    }")
        elif el_type in ("ItemDefinition", "PortDefinition"):
            kw = "item def" if el_type == "ItemDefinition" else "port def"
            lines.append(f"    {kw} {safe_name} {{")
            if id_line:
                lines.append(id_line)
            lines.append("    }")
        elif el_type in ("RequirementDefinition", "RequirementUsage"):
            kw = "requirement def" if el_type == "RequirementDefinition" else "requirement"
            lines.append(f"    {kw} {safe_name} {{")
            if id_line:
                lines.append(id_line)
            lines.append("    }")
    lines.append("}")
    return "\n".join(lines) + "\n"


class SysONClient:
    """Stdlib HTTP client for Eclipse SysON and OMG Systems Modeling API v2 servers."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 30.0,
        transport: Callable[[str, str, bytes | None, dict[str, str]], tuple[int, str, bytes]] | None = None,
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

    def _request_bytes(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        accept: str = "application/json",
        content_type: str | None = None,
    ) -> tuple[int, str, bytes]:
        headers = self._headers(accept=accept, content_type=content_type)
        if self._transport is not None:
            status, ctype, raw = self._transport(method, path, body, headers)
            if status >= 400:
                detail = raw.decode("utf-8", errors="replace")[:300]
                raise InspectionError(f"SysON HTTP {status} on {method} {path}: {detail}")
            return status, ctype, raw
        url = f"{self.base_url}{path}"
        req = urlrequest.Request(
            url,
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with urlrequest.urlopen(req, timeout=self.timeout) as resp:
                status = int(getattr(resp, "status", 200))
                ctype = str(resp.headers.get("Content-Type", ""))
                return status, ctype, resp.read()
        except urlerror.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise InspectionError(f"SysON HTTP {exc.code} on {method} {path}: {detail}")
        except urlerror.URLError as exc:
            raise InspectionError(f"Cannot reach SysON server at {url}: {exc.reason}")

    def _get_json(self, path: str) -> Any:
        _, _, raw = self._request_bytes("GET", path)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise InspectionError(f"Invalid JSON from SysON {path}: {exc}")

    def list_projects(self) -> list[dict[str, Any]]:
        """List projects via ``GET /projects`` (OMG Systems Modeling API v2)."""
        data = self._get_json("/projects")
        if not isinstance(data, list):
            raise InspectionError("Expected a JSON list from GET /projects")
        return [dict(item) for item in data if isinstance(item, dict)]

    def get_project(self, project_id: str) -> dict[str, Any]:
        """Fetch one project record via ``GET /projects/{project_id}``."""
        pid = urlparse.quote(project_id, safe="")
        data = self._get_json(f"/projects/{pid}")
        if not isinstance(data, dict):
            raise InspectionError(f"Unexpected project payload for '{project_id}'")
        return dict(data)

    def list_commits(self, project_id: str) -> list[dict[str, Any]]:
        """List commits via ``GET /projects/{project_id}/commits``."""
        pid = urlparse.quote(project_id, safe="")
        data = self._get_json(f"/projects/{pid}/commits")
        if not isinstance(data, list):
            raise InspectionError("Expected a JSON list from GET /projects/{id}/commits")
        return [dict(item) for item in data if isinstance(item, dict)]

    def get_elements(self, project_id: str, commit_id: str) -> list[dict[str, Any]]:
        """Fetch OMG elements via ``GET /projects/{project_id}/commits/{commit_id}/elements``."""
        pid = urlparse.quote(project_id, safe="")
        cid = urlparse.quote(commit_id, safe="")
        data = self._get_json(f"/projects/{pid}/commits/{cid}/elements")
        if not isinstance(data, list):
            raise InspectionError("Expected a JSON list from GET .../elements")
        return [dict(item) for item in data if isinstance(item, dict)]

    def export_textual(self, project_id: str, commit_id: str | None = None) -> tuple[str, str]:
        """Export standard ``.sysml`` textual notation for a project/commit.

        Tries Eclipse SysON's textual export endpoint first; falls back to
        fetching OMG JSON elements and rendering canonical ``.sysml`` text.
        Returns ``(commit_id, sysml_text)``.
        """
        resolved_commit = commit_id
        if not resolved_commit:
            commits = self.list_commits(project_id)
            if not commits:
                raise InspectionError(f"SysON project '{project_id}' has no commits yet")
            resolved_commit = str(commits[-1].get("@id") or commits[-1].get("id") or "")
        pid = urlparse.quote(project_id, safe="")
        cid = urlparse.quote(resolved_commit, safe="")

        try:
            _, _, raw = self._request_bytes(
                "GET",
                f"/projects/{pid}/commits/{cid}/textual",
                accept="text/plain, text/x-sysml, */*",
            )
            text = raw.decode("utf-8")
            if text.strip():
                return resolved_commit, text
        except InspectionError:
            pass

        proj = self.get_project(project_id)
        elems = self.get_elements(project_id, resolved_commit)
        return resolved_commit, _render_omg_elements_to_sysml(str(proj.get("name", project_id)), elems)

    def push_commit(self, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Submit a commit via ``POST /projects/{project_id}/commits``."""
        pid = urlparse.quote(project_id, safe="")
        blob = json.dumps(payload, sort_keys=True).encode("utf-8")
        _, _, raw = self._request_bytes(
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
    filename: str = "model.sysml",
) -> dict[str, Any]:
    """Pull a remote Eclipse SysON / OMG SysML v2 revision into a new isolated workcopy."""
    root = root.resolve()
    target = directory(root, destination)
    if target.exists():
        raise InspectionError(f"Destination workcopy already exists: {target}")

    resolved_commit, sysml_text = client.export_textual(project_id, commit_id=commit_id)

    with tempfile.TemporaryDirectory(prefix=".seh-syson-pull-", dir=target.parent) as tmp:
        stage = Path(tmp) / "bundle"
        project_dir = stage / "project"
        project_dir.mkdir(parents=True)
        out_file = project_dir / filename
        out_file.write_text(sysml_text, encoding="utf-8")

        file_hashes = hashes(project_dir)
        model_digest = digest(file_hashes)
        resolved = resolve_path(out_file)
        graph = project_to_ir(resolved, model_digest=model_digest)
        lint_rep = lint_sysmlv2(resolved, graph)

        receipt: dict[str, Any] = {
            "schema_version": 1,
            "backend": "sysmlv2",
            "action": "syson_pull",
            "server_url": client.base_url,
            "project_id": project_id,
            "commit_id": resolved_commit,
            "workcopy": destination,
            "entrypoint": filename,
            "model_digest": model_digest,
            "hashes": file_hashes,
            "element_count": len(graph.elements),
            "relation_count": len(graph.relations),
            "syntax_valid": not resolved.syntax_diagnostics,
            "quality_score": lint_rep["score"],
            "quality_grade": lint_rep["grade"],
        }
        write_json(
            stage / "state.json",
            {
                "schema_version": 1,
                "backend": "sysmlv2",
                "entrypoint": filename,
                "hashes": file_hashes,
                "origin": f"syson:{project_id}@{resolved_commit}",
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
) -> dict[str, Any]:
    """Compare a local SEH SysML v2 model against a remote Eclipse SysON commit ephemerally."""
    from .backend import SysMLv2Backend

    be = SysMLv2Backend()
    local_ctx = be.model_context(root, workcopy=workcopy)
    local_graph = be.project(local_ctx)

    resolved_commit, remote_text = client.export_textual(project_id, commit_id=commit_id)
    with tempfile.TemporaryDirectory(prefix=".seh-syson-diff-") as tmp:
        rfile = Path(tmp) / "remote.sysml"
        rfile.write_text(remote_text, encoding="utf-8")
        rhashes = hashes(Path(tmp))
        remote_resolved = resolve_path(rfile)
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
        "commit_id": resolved_commit,
        "local_workcopy": workcopy or "reference",
        "diff": sem_diff,
    }


def push_workcopy(
    root: Path,
    client: SysONClient,
    project_id: str,
    workcopy: str,
    *,
    message: str = "SEH audited SysML v2 commit",
) -> dict[str, Any]:
    """Validate and push a local SysML v2 workcopy to an Eclipse SysON / OMG REST server."""
    folder, state, actual = load_state(root, workcopy, strict=True)
    project_dir = folder / "project"
    entry_file = project_dir / str(state["entrypoint"])
    resolved = resolve_path(entry_file if entry_file.is_file() else project_dir)
    if resolved.syntax_diagnostics:
        first = resolved.syntax_diagnostics[0]
        raise InspectionError(
            f"Refusing to push workcopy '{workcopy}' with syntax error at {first.file}:{first.line}:{first.col}: {first.message}"
        )

    files_payload = {
        p.relative_to(project_dir).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(project_dir.rglob("*.sysml"))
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
        "description": message,
        "modelDigest": digest(actual),
        "change": change_items,
        "textualFiles": files_payload,
    }
    remote_resp = client.push_commit(project_id, commit_payload)
    receipt = {
        "schema_version": 1,
        "action": "syson_push",
        "server_url": client.base_url,
        "project_id": project_id,
        "workcopy": workcopy,
        "model_digest": digest(actual),
        "remote_commit_id": remote_resp.get("@id") or remote_resp.get("id"),
        "elements_pushed": len(change_items),
        "files_pushed": sorted(files_payload),
    }
    write_json(folder / "syson-push.json", receipt)
    return receipt
