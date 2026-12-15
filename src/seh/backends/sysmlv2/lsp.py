"""Zero-dependency SysML v2 Language Server (LSP 3.17 JSON-RPC 2.0 over stdio).

Provides core IDE capabilities directly from SEH's own SysML v2 CST parser,
lexically scoped symbol resolver, and quality linter:
- Strict LSP 3.17 UTF-16 code-unit position mapping (handles supplementary
  Unicode characters accurately alongside ASCII and CRLF).
- Lexically scoped symbol & import resolution (never picks the wrong package on
  duplicate simple names; handles `'quoted identifiers'`).
- Exact identifier token ``name_span`` ranges for ``documentSymbol`` and
  ``textDocument/definition``.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, BinaryIO
from urllib import parse as urlparse

from .linter_rules import collect_sysmlv2_findings
from .parser import Span
from .resolver import (
    ResolvedModel,
    SymbolEntry,
    project_to_ir,
    resolve_files,
    resolve_ref_in_scope,
    scope_at_offset,
)


def _utf16_len(text: str) -> int:
    """Return length of ``text`` in UTF-16 code units (LSP 3.17 character coordinate)."""
    return len(text.encode("utf-16-le")) // 2


def char_col_to_utf16_col(line_text: str, char_col_0: int) -> int:
    """Convert a 0-based Python character column on ``line_text`` to a 0-based UTF-16 column."""
    clamped = max(0, min(char_col_0, len(line_text)))
    return _utf16_len(line_text[:clamped])


def utf16_col_to_char_col(line_text: str, utf16_col_0: int) -> int:
    """Convert a 0-based LSP UTF-16 column on ``line_text`` to a 0-based Python char index."""
    if utf16_col_0 <= 0:
        return 0
    units = 0
    for idx, ch in enumerate(line_text):
        if units >= utf16_col_0:
            return idx
        units += 2 if ord(ch) > 0xFFFF else 1
    return len(line_text)


def _line_offset_map(text: str) -> tuple[list[str], list[int]]:
    """Return ``(lines_without_eol, line_start_char_offsets)`` preserving CRLF/LF offsets."""
    lines: list[str] = []
    starts: list[int] = [0]
    i = 0
    n = len(text)
    line_start = 0
    while i < n:
        if text[i] == "\n":
            end = i - 1 if (i > line_start and text[i - 1] == "\r") else i
            lines.append(text[line_start:end])
            line_start = i + 1
            starts.append(line_start)
        i += 1
    lines.append(text[line_start:n].rstrip("\r"))
    return lines, starts


def _lsp_range_from_span(text: str, span: Span) -> dict[str, Any]:
    lines, _ = _line_offset_map(text)
    sline = max(0, min(span.line - 1, len(lines) - 1)) if lines else 0
    eline = max(0, min(span.end_line - 1, len(lines) - 1)) if lines else 0
    s_char = char_col_to_utf16_col(lines[sline], span.col - 1) if lines else 0
    e_char = char_col_to_utf16_col(lines[eline], span.end_col - 1) if lines else 0
    return {
        "start": {"line": sline, "character": s_char},
        "end": {"line": eline, "character": max(s_char, e_char)},
    }


def _uri_to_relpath(uri: str, root: Path | None) -> str:
    parsed = urlparse.urlparse(uri)
    raw_path = urlparse.unquote(parsed.path)
    if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
        raw_path = raw_path[1:]
    p = Path(raw_path)
    if root is not None:
        try:
            return p.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return p.name or uri


def _path_to_uri(rel_or_uri: str, uri_by_rel: dict[str, str], root: Path | None) -> str:
    if rel_or_uri in uri_by_rel:
        return uri_by_rel[rel_or_uri]
    if root is not None:
        return (root / rel_or_uri).resolve().as_uri()
    return rel_or_uri


def _lsp_severity(sev: str) -> int:
    return {"error": 1, "warning": 2, "info": 3}.get(sev.lower(), 2)


def _symbol_kind(kind: str, is_def: bool) -> int:
    return {
        "package": 4,
        "part": 5 if is_def else 23,
        "port": 11,
        "item": 23,
        "action": 12,
        "requirement": 11,
        "state": 5,
        "use_case": 6,
        "actor": 5,
    }.get(kind, 13)


def _token_at_char_col(row: str, char_col: int) -> str:
    """Extract the SysML identifier, qualified name, or `'quoted identifier'` at ``char_col``."""
    if not row:
        return ""
    col = min(max(char_col, 0), len(row) - 1)

    # Check if cursor is inside a `'quoted identifier'`
    in_quote = False
    q_start = -1
    i = 0
    while i < len(row):
        if row[i] == "'":
            if not in_quote:
                in_quote = True
                q_start = i
            else:
                if q_start <= col <= i:
                    return row[q_start + 1 : i]
                in_quote = False
        elif row[i] == "\\" and in_quote:
            i += 1
        i += 1

    valid = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:.-")
    start = col
    while start > 0 and row[start - 1] in valid:
        start -= 1
    end = col
    while end < len(row) and row[end] in valid:
        end += 1
    return row[start:end].strip(":.")


class SysMLv2LanguageServer:
    """Deterministic in-process / stdio JSON-RPC 2.0 LSP server for ``.sysml`` files."""

    def __init__(self, root: Path | None = None) -> None:
        self.root: Path | None = root.resolve() if root is not None else None
        self.documents: dict[str, str] = {}
        self.uri_by_rel: dict[str, str] = {}
        self.rel_by_uri: dict[str, str] = {}
        self.resolved: ResolvedModel | None = None
        self._shutdown = False

    def _rebuild(self) -> ResolvedModel:
        self.uri_by_rel = {}
        self.rel_by_uri = {}
        sources: list[tuple[str, str]] = []
        for uri in sorted(self.documents):
            rel = _uri_to_relpath(uri, self.root)
            self.uri_by_rel[rel] = uri
            self.rel_by_uri[uri] = rel
            sources.append((rel, self.documents[uri]))
        self.resolved = resolve_files(sources)
        return self.resolved

    def _diagnostics_notifications(self) -> list[dict[str, Any]]:
        resolved = self._rebuild()
        graph = project_to_ir(resolved, model_digest="lsp-live")
        findings = collect_sysmlv2_findings(resolved, graph)

        per_file: dict[str, list[dict[str, Any]]] = {rel: [] for rel in self.uri_by_rel}
        for syn in resolved.syntax_diagnostics:
            text = resolved.source_texts.get(syn.file, "")
            lines, _ = _line_offset_map(text)
            li = max(0, min(syn.line - 1, len(lines) - 1)) if lines else 0
            u_col = char_col_to_utf16_col(lines[li], syn.col - 1) if lines else 0
            per_file.setdefault(syn.file, []).append(
                {
                    "range": {
                        "start": {"line": li, "character": u_col},
                        "end": {"line": li, "character": u_col + 1},
                    },
                    "severity": 1,
                    "code": "SYS-001",
                    "source": "seh-sysmlv2",
                    "message": syn.message,
                }
            )
        for sem in resolved.semantic_diagnostics:
            text = resolved.source_texts.get(sem.file, "")
            lines, _ = _line_offset_map(text)
            li = max(0, min(sem.line - 1, len(lines) - 1)) if lines else 0
            u_col = char_col_to_utf16_col(lines[li], sem.col - 1) if lines else 0
            per_file.setdefault(sem.file, []).append(
                {
                    "range": {
                        "start": {"line": li, "character": u_col},
                        "end": {"line": li, "character": u_col + 4},
                    },
                    "severity": _lsp_severity(sem.severity),
                    "code": sem.code,
                    "source": "seh-sysmlv2",
                    "message": sem.message,
                }
            )
        for f in findings:
            if f["rule"] in ("SYS-001", "SYS-002", "SYS-006", "SYS-008"):
                continue
            eid = f.get("element_id")
            sym = resolved.symbols.get(str(eid)) if eid else None
            if sym is None:
                continue
            sp = sym.node.name_span or sym.node.span
            text = resolved.source_texts.get(sp.file, "")
            per_file.setdefault(sp.file, []).append(
                {
                    "range": _lsp_range_from_span(text, sp),
                    "severity": _lsp_severity(f["severity"]),
                    "code": f["rule"],
                    "source": "seh-sysmlv2",
                    "message": f"{f['message']} ({f['remediation']})",
                }
            )

        return [
            {
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": per_file.get(rel, [])},
            }
            for rel, uri in sorted(self.uri_by_rel.items())
        ]

    def _resolve_at_position(self, uri: str, line: int, utf16_char: int) -> SymbolEntry | None:
        if self.resolved is None:
            self._rebuild()
        assert self.resolved is not None
        text = self.documents.get(uri, "")
        rel = self.rel_by_uri.get(uri, _uri_to_relpath(uri, self.root))
        lines, starts = _line_offset_map(text)
        if line < 0 or line >= len(lines):
            return None
        char_col = utf16_col_to_char_col(lines[line], utf16_char)
        offset = starts[line] + char_col

        # 1. Exact hit on a resolved RefOccurrence token span!
        for ref in self.resolved.references:
            if ref.file == rel and ref.start <= offset <= ref.end:
                sym = self.resolved.symbols.get(ref.target_id)
                if sym is not None:
                    return sym

        # 2. Exact hit on a declaration's name_span!
        for sym in self.resolved.symbols.values():
            nsp = sym.node.name_span
            if nsp is not None and nsp.file == rel and nsp.start <= offset <= nsp.end:
                return sym

        # 3. Scoped lexical + import resolution at the exact cursor offset!
        token = _token_at_char_col(lines[line], char_col)
        if not token:
            return None
        scope = scope_at_offset(self.resolved, rel, offset)
        uid, _ = resolve_ref_in_scope(
            self.resolved.symbols,
            self.resolved.by_qname,
            self.resolved.by_short_name,
            self.resolved.imports_by_scope,
            token,
            scope,
        )
        return self.resolved.symbols.get(uid) if uid else None

    def _document_symbols(self, uri: str) -> list[dict[str, Any]]:
        if self.resolved is None:
            self._rebuild()
        assert self.resolved is not None
        rel = self.rel_by_uri.get(uri, _uri_to_relpath(uri, self.root))
        text = self.documents.get(uri, "")
        out: list[dict[str, Any]] = []
        for sym in self.resolved.symbols.values():
            if sym.node.span.file != rel:
                continue
            full_rng = _lsp_range_from_span(text, sym.node.span)
            sel_span = sym.node.name_span or sym.node.span
            sel_rng = _lsp_range_from_span(text, sel_span)
            out.append(
                {
                    "name": sym.name,
                    "detail": sym.qualified_name,
                    "kind": _symbol_kind(sym.kind, sym.is_definition),
                    "range": full_rng,
                    "selectionRange": sel_rng,
                }
            )
        return out

    def _hover(self, uri: str, line: int, character: int) -> dict[str, Any] | None:
        sym = self._resolve_at_position(uri, line, character)
        if sym is None:
            return None
        kind_label = f"{sym.kind} def" if sym.is_definition else sym.kind
        md = [f"**`{sym.qualified_name}`** (`{kind_label}`)"]
        if sym.id != sym.qualified_name:
            md.append(f"- `@seh::id`: `{sym.id}`")
        if sym.node.doc:
            md.append(f"- {sym.node.doc}")
        if sym.attributes:
            for k, v in sorted(sym.attributes.items()):
                unit = f" [{sym.units[k]}]" if k in sym.units else ""
                md.append(f"- `{k}` = `{v}{unit}`")
        return {"contents": {"kind": "markdown", "value": "\n".join(md)}}

    def _definition(self, uri: str, line: int, character: int) -> dict[str, Any] | None:
        sym = self._resolve_at_position(uri, line, character)
        if sym is None:
            return None
        assert self.resolved is not None
        sp = sym.node.name_span or sym.node.span
        target_uri = _path_to_uri(sp.file, self.uri_by_rel, self.root)
        target_text = self.documents.get(target_uri, self.resolved.source_texts.get(sp.file, ""))
        return {
            "uri": target_uri,
            "range": _lsp_range_from_span(target_text, sp),
        }

    def handle_message(self, msg: dict[str, Any]) -> list[dict[str, Any]]:
        """Process one incoming JSON-RPC 2.0 LSP message and return outgoing responses/notifications."""
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            root_uri = params.get("rootUri")
            if isinstance(root_uri, str) and root_uri and self.root is None:
                raw = urlparse.unquote(urlparse.urlparse(root_uri).path)
                if len(raw) >= 3 and raw[0] == "/" and raw[2] == ":":
                    raw = raw[1:]
                self.root = Path(raw).resolve()
            return [
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "capabilities": {
                            "textDocumentSync": 1,
                            "hoverProvider": True,
                            "definitionProvider": True,
                            "documentSymbolProvider": True,
                        },
                        "serverInfo": {"name": "seh-sysmlv2-lsp", "version": "0.2.0"},
                    },
                }
            ]

        if method == "initialized":
            return []

        if method == "shutdown":
            self._shutdown = True
            return [{"jsonrpc": "2.0", "id": req_id, "result": None}]

        if method == "exit":
            return []

        if method == "textDocument/didOpen":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri", ""))
            self.documents[uri] = str(td.get("text", ""))
            return self._diagnostics_notifications()

        if method == "textDocument/didChange":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri", ""))
            changes = params.get("contentChanges") or []
            if changes:
                self.documents[uri] = str(changes[-1].get("text", ""))
            return self._diagnostics_notifications()

        if method == "textDocument/didSave":
            return self._diagnostics_notifications()

        if method == "textDocument/didClose":
            td = params.get("textDocument") or {}
            uri = str(td.get("uri", ""))
            self.documents.pop(uri, None)
            self._rebuild()
            return [
                {
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {"uri": uri, "diagnostics": []},
                }
            ]

        if method == "textDocument/documentSymbol":
            uri = str((params.get("textDocument") or {}).get("uri", ""))
            return [{"jsonrpc": "2.0", "id": req_id, "result": self._document_symbols(uri)}]

        if method == "textDocument/hover":
            uri = str((params.get("textDocument") or {}).get("uri", ""))
            pos = params.get("position") or {}
            res = self._hover(uri, int(pos.get("line", 0)), int(pos.get("character", 0)))
            return [{"jsonrpc": "2.0", "id": req_id, "result": res}]

        if method == "textDocument/definition":
            uri = str((params.get("textDocument") or {}).get("uri", ""))
            pos = params.get("position") or {}
            res = self._definition(uri, int(pos.get("line", 0)), int(pos.get("character", 0)))
            return [{"jsonrpc": "2.0", "id": req_id, "result": res}]

        if req_id is not None:
            return [
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            ]
        return []


def read_lsp_message(stream: BinaryIO) -> dict[str, Any] | None:
    """Read one Content-Length-framed JSON-RPC 2.0 LSP message from ``stream``."""
    content_length: int | None = None
    while True:
        line = stream.readline()
        if not line:
            return None
        decoded = line.decode("ascii", errors="replace").strip()
        if decoded == "":
            break
        if decoded.lower().startswith("content-length:"):
            content_length = int(decoded.split(":", 1)[1].strip())
    if content_length is None:
        return None
    body = stream.read(content_length)
    if not body:
        return None
    parsed = json.loads(body.decode("utf-8"))
    return parsed if isinstance(parsed, dict) else None


def write_lsp_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    """Write one Content-Length-framed JSON-RPC 2.0 LSP message to ``stream``."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    stream.write(header + body)
    stream.flush()


def serve_stdio(
    *,
    root: Path | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Run the SysML v2 Language Server loop over stdio until ``exit`` or EOF."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    server = SysMLv2LanguageServer(root=root)
    while True:
        msg = read_lsp_message(in_stream)
        if msg is None:
            return 0
        responses = server.handle_message(msg)
        for resp in responses:
            write_lsp_message(out_stream, resp)
        if msg.get("method") == "exit":
            return 0 if server._shutdown else 1
