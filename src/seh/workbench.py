"""Review a frozen Explorer snapshot and preview bounded proposals on copies."""
import argparse
import copy
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import sys
from threading import Lock
import tomllib
from typing import Any
import webbrowser

from . import architecture, evidence, explorer, guided, lifecycle, live, workflow
from .inspection import InspectionError, inside

Document = dict[str, Any]


def default_records(root, workcopy):
    if workcopy:
        folder, _, _ = lifecycle.load_state(root, workcopy)
        receipt = folder / "application.json"
        if receipt.is_file():
            app = json.loads(receipt.read_bytes())
            if not app.get("linked_evidence_digest") and app.get("evidence_digest"):
                source = inside(root, folder / "evidence.json")
                if evidence.digest(json.loads(source.read_bytes())) != app["evidence_digest"]:
                    raise InspectionError("Candidate evidence differs from the saved application.")
                return source.relative_to(root)
    elif (root / "config/ci.toml").is_file():
        settings = tomllib.loads((root / "config/ci.toml").read_text(encoding="utf-8"))
        if path := settings.get("evidence", {}).get("records"):
            return Path(path)
    return None


def review_gaps(data):
    """Keep untraced ownership findings separate from requirement coverage."""
    owned = {r["target"] for r in data["relations"] if r["type"] == "ComponentFunctionalAllocation"}
    scoped = {g.get("model_id") for g in data["gaps"]} | owned
    return data["gaps"] + [
        dict(id=n["layer"], model_id=n["id"], text="No owner assigned.")
        for n in data["elements"].values() if n["category"] == "function" and not n.get("group")
        and n["id"] not in scoped
    ]


class Workbench:
    def __init__(self, root: Path, args: argparse.Namespace):
        self.root, self.workcopy = root, args.workcopy
        self.connected = (root / live.CONFIG).exists() and self.workcopy == live.current(root)
        args.records = args.records or default_records(root, args.workcopy)
        self.records_path = args.records
        self.data, self.context, self.inputs, _ = explorer.snapshot(root, args)
        from .backends import load_federated_bundle
        self.federation_bundle = load_federated_bundle(root, workcopy=args.workcopy, records=self.data["records"])
        self.token = secrets.token_hex(24)
        self.data["workbench"] = {
            "token": self.token,
            "nativePath": str(args.native_report or ""),
            "supportsDrafting": self.data.get("backend", "capella") == "capella",
        }
        self.data["gaps"] = review_gaps(self.data)
        self.pending: dict[str, str] = {}
        self.check_revision()

    def check_revision(self):
        if self.workcopy:
            lifecycle.load_state(self.root, self.workcopy)
        from .backends import verify_frozen_bundle
        fed_status = verify_frozen_bundle(
            self.root, self.federation_bundle, workcopy=self.workcopy, records=self.data["records"]
        )
        if ((self.connected and live.current(self.root) != self.workcopy)
                or any(p.read_bytes() != raw for p, raw in self.inputs.items())
                or guided.read_records(self.root, self.records_path, self.workcopy) != self.data["records"]
                or evidence.model_context(self.root, self.workcopy)["base_digest"] != self.data["model_digest"]
                or not fed_status["passed"]):
            raise InspectionError("Inputs changed. Restart seh serve to review the latest revision.")

    def draft(self, body: Document) -> Document:
        self.check_revision()
        if self.data.get("backend", "capella") != "capella":
            raise InspectionError(
                "Interactive Arcadia layer drafting is not supported for SysML v2 models; "
                "submit a SysML v2 proposal via `seh run-workflow` or `seh apply-change`."
            )
        if (body["base"] != self.data["model_digest"] or body["evidence"] != self.data["evidence_digest"]):
            raise InspectionError("Stale revision. Reload Explorer.")
        fields = {"base", "evidence", "action", "requirement", "owner", "rationale"}
        extra = {"function"} if body["action"] == "allocate" else {"name", "parent", "realizes"}
        if set(body) != fields | extra or not all(isinstance(v, str) for v in body.values()):
            raise InspectionError("Unexpected proposal fields.")
        if self.data["issues"] or self.data["unresolved_references"]:
            raise InspectionError("Resolve model reference and viewpoint issues before drafting.")
        rid, why = body["requirement"], body["rationale"].strip()
        owner = self.data["elements"].get(body["owner"])
        if not why or not owner or owner["category"] != "component" or (
                owner["layer"] == "PA" and owner["nature"] != "BEHAVIOR"):
            raise InspectionError("Choose a valid owner and explain the change.")
        run_id = "draft-" + secrets.token_hex(8)
        records = copy.deepcopy(self.data["records"])
        if body["action"] == "refine":
            args = argparse.Namespace(run_id=run_id, request=why, description=why, requirement=rid,
                layer=owner["layer"], name=body["name"].strip(), parent=body["parent"], owner=owner["id"],
                realizes=body["realizes"] or None, create_owner=None, owner_parent=None, actor=False)
            proposal = guided.draft_layer(self.context, records, args)
        elif body["action"] == "allocate":
            uid = body["function"]
            fn = self.data["elements"].get(uid)
            if (not fn or fn["category"] != "function" or fn.get("group")
                    or fn["layer"] != owner["layer"] or fn["system"] != owner["system"]
                    or any(r["type"] == "ComponentFunctionalAllocation" and r["target"] == uid
                           for r in self.data["relations"])):
                raise InspectionError("Choose an unallocated leaf function in the owner's layer and system.")
            scope = [uid, owner["id"]]
            guided.propose_placements(records, rid, scope, why)
            proposal = dict(schema_version=1, id="PROP-" + run_id, status="draft", review_required=True,
                base_digest=self.data["model_digest"], evidence_digest=evidence.digest(records),
                requirement_ids=[rid], affected_ids=scope, rationale=why,
                expected_checks=["Check unique ownership on reload", "Review native validation and diagrams"],
                operations=[dict(action="allocate_function", id="OP-ALLOCATE", function_id=uid, component_id=owner["id"])])
        else:
            raise InspectionError("Unsupported proposal type.")
        if self.federation_bundle.config.subsystems:
            proposal["federation_digest"] = self.federation_bundle.federation_digest
        run = workflow.run(self.root, run_id, why, records, proposal, workcopy=self.workcopy)
        checked(run)
        self.check_revision()
        if len(self.pending) >= 64:
            self.pending.pop(next(iter(self.pending)))
        self.pending[run_id] = evidence.digest(run)
        return dict(plan=run_id, proposal=proposal, links=records["links"][len(self.data["records"]["links"]):])

    def preview(self, body: Document) -> Document:
        plan = body.get("plan")
        if set(body) != {"plan"} or plan not in self.pending:
            raise InspectionError("Check a new proposal before previewing.")
        self.check_revision()
        folder, run = workflow.read_run(self.root, plan)
        records = json.loads((folder / "inputs/evidence.json").read_bytes())
        proposal = json.loads((folder / "inputs/proposal.json").read_bytes())
        if (self.pending.pop(plan) != evidence.digest(run) or evidence.digest(records) != run["evidence_digest"]
                or evidence.digest(proposal) != run["proposal_digest"]
                or run.get("federation_digest") != self.federation_bundle.federation_digest):
            raise InspectionError("The reviewed proposal changed.")
        name = "preview-" + secrets.token_hex(8)
        result = workflow.run(self.root, name, "Preview " + plan, records, proposal,
                              destination=name, workcopy=self.workcopy, allow_draft=True)
        checked(result)
        self.check_revision()
        lifecycle.load_state(self.root, name)
        after = evidence.model_context(self.root, name)
        linked = guided.read_records(self.root, None, name) if proposal.get("anchor_operations") else records
        view = architecture.build(after, linked)
        view["gaps"] = review_gaps(view)
        diff = explorer.semantic_diff(self.context, after, self.workcopy or "reference", name)
        return dict(run=name, diff=diff, native=result["native_validation"], review=result["human_review"],
                    resolved=[g for g in self.data["gaps"] if g not in view["gaps"]],
                    introduced=[g for g in view["gaps"] if g not in self.data["gaps"]],
                    issues=view["issues"], unresolved=view["unresolved_references"])


def checked(run):
    if not run["passed"]:
        step = run["steps"][-1]
        detail = step.get("error") or " ".join(step.get("result", {}).get("errors", []))
        raise InspectionError(f"{run['run_id']} · {detail or run['error']}")


def server(root, args):
    session = Workbench(root, args)
    lock = Lock()
    html = explorer.render_html(session.data).encode()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data, mime="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path != "/" or self.headers.get("Host") != host:
                self.send_error(404)
                return
            self.reply(200, html, "text/html")

        def do_POST(self):
            if (self.headers.get("Host") != host or self.headers.get("Origin") != "http://" + host
                    or self.headers.get("X-SEH-Session") != session.token
                    or self.headers.get_content_type() != "application/json"):
                self.send_error(403)
                return
            action = {"/draft": session.draft, "/preview": session.preview}.get(self.path)
            if not action:
                self.send_error(404)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384:
                    raise InspectionError("Invalid request size.")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise InspectionError("Expected a JSON object.")
                with lock:
                    result = action(body)
            except (InspectionError, ValueError, OSError, KeyError, TypeError, RecursionError) as error:
                self.reply(400, json.dumps({"error": str(error)}).encode())
                return
            self.reply(200, json.dumps(result).encode())

    class _WorkbenchHTTPServer(ThreadingHTTPServer):
        # On Windows, SO_REUSEADDR allows a second process to bind an already-active port
        # and silently route browser requests to the older server. Enforce exclusive binding.
        allow_reuse_address = sys.platform != "win32"

        def server_bind(self):
            if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    try:
        httpd = _WorkbenchHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as error:
        if error.errno in (errno.EADDRINUSE, 10048, 10013):
            raise InspectionError(
                f"Port {args.port} is already in use (another 'seh serve' may be running). "
                "Stop the other server or pass --port <other-port>."
            ) from error
        raise
    host = f"127.0.0.1:{httpd.server_port}"
    return httpd


def serve(root, args):
    with server(root, args) as httpd:
        url = f"http://127.0.0.1:{httpd.server_port}/"
        print("Review & Proposal Workbench · " + url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
