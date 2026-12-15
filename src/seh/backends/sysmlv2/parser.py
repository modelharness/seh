"""Zero-dependency, span-tracking Concrete Syntax Tree (CST) parser for OMG SysML v2.

Parses standard SysML v2 textual notation (``.sysml`` files, including Eclipse
SysON textual exports) into a structured CST with exact character offsets and
line/column spans. Exact byte spans power:
- accurate syntax/semantic diagnostics (Phase 2 & LSP),
- deterministic IR projection (components, hardware nodes, actions, ports,
  flows, connections, allocations, requirements, states, use cases), and
- comment- and formatting-preserving surgical edits (Phase 3).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Span:
    """Exact source span (character offsets + 1-based line/column coordinates)."""

    file: str
    start: int
    end: int
    line: int
    col: int
    end_line: int
    end_col: int
    body_start: int | None = None
    body_end: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "start": self.start,
            "end": self.end,
            "line": self.line,
            "col": self.col,
            "end_line": self.end_line,
            "end_col": self.end_col,
            "body_start": self.body_start,
            "body_end": self.body_end,
        }


@dataclass(frozen=True)
class SyntaxDiagnostic:
    """Parse error with exact source location."""

    file: str
    line: int
    col: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "line": self.line,
            "col": self.col,
            "message": self.message,
        }


@dataclass(frozen=True)
class Token:
    kind: str  # IDENT, QUOTED_IDENT, STRING, NUMBER, COMMENT, OP, EOF
    value: str
    start: int
    end: int
    line: int
    col: int


@dataclass
class SysMLNode:
    """Parsed SysML v2 declaration or relationship node."""

    kind: str
    name: str
    span: Span
    short_name: str | None = None
    is_definition: bool = False
    direction: str | None = None
    modifiers: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    typed_by: list[str] = field(default_factory=list)
    specializes: list[str] = field(default_factory=list)
    redefines: list[str] = field(default_factory=list)
    conjugated: bool = False
    multiplicity: str | None = None
    value: Any = None
    unit: str | None = None
    doc: str = ""
    props: dict[str, Any] = field(default_factory=dict)
    children: list[SysMLNode] = field(default_factory=list)


@dataclass
class ParseResult:
    """Complete parse output for one ``.sysml`` source file."""

    file: str
    nodes: list[SysMLNode]
    diagnostics: list[SyntaxDiagnostic]


_TWO_CHAR_OPS = frozenset({"::", ":>", "..", "->", "!=", "<=", ">=", "=="})
_SINGLE_CHAR_OPS = frozenset("{}()[];:,.=@#*<>~+-/")

_PREFIX_MODIFIERS = frozenset(
    {"abstract", "ref", "readonly", "derived", "variation", "variant", "individual", "private", "public", "protected"}
)
_DIRECTIONS = frozenset({"in", "out", "inout"})
_DEF_KINDS = frozenset(
    {
        "part",
        "action",
        "port",
        "item",
        "attribute",
        "interface",
        "connection",
        "allocation",
        "requirement",
        "state",
        "verification",
        "constraint",
        "calc",
        "metadata",
        "view",
        "viewpoint",
        "occurrence",
        "enumeration",
    }
)


def tokenize(text: str, filename: str = "<memory>") -> tuple[list[Token], list[SyntaxDiagnostic]]:
    """Lex SysML v2 textual notation into tokens (preserving doc block comments)."""
    tokens: list[Token] = []
    diags: list[SyntaxDiagnostic] = []
    n = len(text)
    i = 0
    line = 1
    col = 1

    def advance(count: int = 1) -> None:
        nonlocal i, line, col
        for _ in range(count):
            if text[i] == "\n":
                line += 1
                col = 1
            else:
                col += 1
            i += 1

    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            advance()
            continue

        # Single-line comment
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                advance()
            continue

        # Block comment (kept as COMMENT token so `doc /* ... */` can consume it)
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            start, sline, scol = i, line, col
            advance(2)
            closed = False
            while i + 1 < n:
                if text[i] == "*" and text[i + 1] == "/":
                    advance(2)
                    closed = True
                    break
                advance()
            if not closed:
                while i < n:
                    advance()
                diags.append(SyntaxDiagnostic(filename, sline, scol, "Unterminated block comment"))
            body = text[start + 2 : i - 2] if closed else text[start + 2 : i]
            tokens.append(Token("COMMENT", body.strip(), start, i, sline, scol))
            continue

        # Unrestricted SysML identifier: 'Audio DSP' or 'REQ-01'
        if ch == "'":
            start, sline, scol = i, line, col
            advance()
            buf: list[str] = []
            closed = False
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    advance()
                    buf.append(text[i])
                    advance()
                    continue
                if text[i] == "'":
                    advance()
                    closed = True
                    break
                buf.append(text[i])
                advance()
            if not closed:
                diags.append(SyntaxDiagnostic(filename, sline, scol, "Unterminated quoted identifier"))
            tokens.append(Token("QUOTED_IDENT", "".join(buf), start, i, sline, scol))
            continue

        # String literal: "..."
        if ch == '"':
            start, sline, scol = i, line, col
            advance()
            buf = []
            closed = False
            while i < n:
                if text[i] == "\\" and i + 1 < n:
                    advance()
                    buf.append(text[i])
                    advance()
                    continue
                if text[i] == '"':
                    advance()
                    closed = True
                    break
                buf.append(text[i])
                advance()
            if not closed:
                diags.append(SyntaxDiagnostic(filename, sline, scol, "Unterminated string literal"))
            tokens.append(Token("STRING", "".join(buf), start, i, sline, scol))
            continue

        # Numeric literal
        if ch.isdigit() or (ch == "-" and i + 1 < n and text[i + 1].isdigit()):
            start, sline, scol = i, line, col
            if ch == "-":
                advance()
            while i < n and text[i].isdigit():
                advance()
            if i + 1 < n and text[i] == "." and text[i + 1].isdigit():
                advance()
                while i < n and text[i].isdigit():
                    advance()
            if i < n and text[i] in "eE":
                advance()
                if i < n and text[i] in "+-":
                    advance()
                while i < n and text[i].isdigit():
                    advance()
            tokens.append(Token("NUMBER", text[start:i], start, i, sline, scol))
            continue

        # Identifier / keyword
        if ch.isalpha() or ch == "_":
            start, sline, scol = i, line, col
            while i < n and (text[i].isalnum() or text[i] == "_"):
                advance()
            tokens.append(Token("IDENT", text[start:i], start, i, sline, scol))
            continue

        # Three-char operator :>>
        if text[i : i + 3] == ":>>":
            start, sline, scol = i, line, col
            advance(3)
            tokens.append(Token("OP", ":>>", start, i, sline, scol))
            continue

        # Two-char operators
        if text[i : i + 2] in _TWO_CHAR_OPS:
            start, sline, scol = i, line, col
            op = text[i : i + 2]
            advance(2)
            tokens.append(Token("OP", op, start, i, sline, scol))
            continue

        # Single-char operators
        if ch in _SINGLE_CHAR_OPS:
            start, sline, scol = i, line, col
            advance()
            tokens.append(Token("OP", ch, start, i, sline, scol))
            continue

        diags.append(SyntaxDiagnostic(filename, line, col, f"Unexpected character '{ch}'"))
        advance()

    tokens.append(Token("EOF", "", n, n, line, col))
    return tokens, diags


class _Parser:
    def __init__(self, tokens: list[Token], filename: str, diagnostics: list[SyntaxDiagnostic]) -> None:
        self.tokens = tokens
        self.filename = filename
        self.diagnostics = diagnostics
        self.pos = 0

    def _skip_comments(self) -> None:
        while self.pos < len(self.tokens) and self.tokens[self.pos].kind == "COMMENT":
            self.pos += 1

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos
        seen = 0
        while idx < len(self.tokens):
            if self.tokens[idx].kind != "COMMENT":
                if seen == offset:
                    return self.tokens[idx]
                seen += 1
            idx += 1
        return self.tokens[-1]

    def peek_raw(self) -> Token:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else self.tokens[-1]

    def next(self) -> Token:
        self._skip_comments()
        tok = self.tokens[self.pos]
        if tok.kind != "EOF":
            self.pos += 1
        return tok

    def match_op(self, op: str) -> bool:
        tok = self.peek()
        if tok.kind == "OP" and tok.value == op:
            self.next()
            return True
        return False

    def match_kw(self, kw: str) -> bool:
        tok = self.peek()
        if tok.kind == "IDENT" and tok.value == kw:
            self.next()
            return True
        return False

    def error(self, tok: Token, msg: str) -> None:
        self.diagnostics.append(SyntaxDiagnostic(self.filename, tok.line, tok.col, msg))

    def _make_span(
        self,
        start_tok: Token,
        end_tok: Token,
        body_start: int | None = None,
        body_end: int | None = None,
    ) -> Span:
        return Span(
            file=self.filename,
            start=start_tok.start,
            end=end_tok.end,
            line=start_tok.line,
            col=start_tok.col,
            end_line=end_tok.line,
            end_col=end_tok.col + max(1, end_tok.end - end_tok.start),
            body_start=body_start,
            body_end=body_end,
        )

    def parse_qualified_name(self) -> str:
        """Parse ``A::B::C`` or ``a.b.c`` or wildcard ``Pkg::*``."""
        parts: list[str] = []
        tok = self.peek()
        if tok.kind not in ("IDENT", "QUOTED_IDENT"):
            return ""
        parts.append(self.next().value)
        while True:
            nxt = self.peek()
            if nxt.kind == "OP" and nxt.value in ("::", "."):
                sep = self.next().value
                after = self.peek()
                if after.kind in ("IDENT", "QUOTED_IDENT"):
                    parts.append(sep + self.next().value)
                elif after.kind == "OP" and after.value == "*":
                    self.next()
                    if self.peek().kind == "OP" and self.peek().value == "*":
                        self.next()
                        parts.append(sep + "**")
                    else:
                        parts.append(sep + "*")
                else:
                    break
            else:
                break
        return "".join(parts)

    def parse_short_name(self) -> str | None:
        if not self.match_op("<"):
            return None
        tok = self.peek()
        short: str | None = None
        if tok.kind in ("IDENT", "QUOTED_IDENT", "STRING", "NUMBER"):
            short = self.next().value
        if not self.match_op(">"):
            self.error(self.peek(), "Expected '>' after short name")
        return short

    def parse_multiplicity(self) -> str | None:
        if not self.match_op("["):
            return None
        parts: list[str] = []
        while self.peek().kind != "EOF" and not (self.peek().kind == "OP" and self.peek().value == "]"):
            parts.append(self.next().value)
        if not self.match_op("]"):
            self.error(self.peek(), "Expected ']' closing multiplicity or unit")
        return "".join(parts)

    def parse_value_and_unit(self) -> tuple[Any, str | None]:
        """Parse literal/expression value after ``=`` and optional ``[unit]``."""
        tok = self.peek()
        val: Any
        if tok.kind == "NUMBER":
            raw = self.next().value
            val = float(raw) if ("." in raw or "e" in raw or "E" in raw) else int(raw)
        elif tok.kind == "STRING":
            val = self.next().value
        elif tok.kind == "IDENT" and tok.value in ("true", "false"):
            val = self.next().value == "true"
        else:
            buf: list[str] = []
            while self.peek().kind != "EOF" and not (
                self.peek().kind == "OP" and self.peek().value in (";", "{", "}", "[")
            ):
                buf.append(self.next().value)
            val = " ".join(buf).strip()

        unit: str | None = None
        if self.peek().kind == "OP" and self.peek().value == "[":
            unit = self.parse_multiplicity()
        return val, unit

    def parse_block_or_semi(self) -> tuple[list[SysMLNode], str, Token, int | None, int | None]:
        """Parse either ``;`` or ``{ ... }``, returning children, doc text, end token, and body offsets."""
        if self.peek().kind == "OP" and self.peek().value == ";":
            end_tok = self.next()
            return [], "", end_tok, None, None
        if self.peek().kind == "OP" and self.peek().value == "{":
            open_tok = self.next()
            children: list[SysMLNode] = []
            docs: list[str] = []
            while self.peek().kind != "EOF" and not (self.peek().kind == "OP" and self.peek().value == "}"):
                if self.peek().kind == "IDENT" and self.peek().value == "doc":
                    self.next()
                    doc_text = self._consume_doc_comment()
                    if doc_text:
                        docs.append(doc_text)
                    continue
                child = self.parse_statement()
                if child is not None:
                    children.append(child)
            if self.peek().kind == "OP" and self.peek().value == "}":
                close_tok = self.next()
            else:
                close_tok = self.peek()
                self.error(close_tok, "Expected '}' to close block")
            return children, "\n".join(docs), close_tok, open_tok.end, close_tok.start
        tok = self.peek()
        self.error(tok, f"Expected ';' or '{{', found '{tok.value or tok.kind}'")
        self._recover()
        return [], "", tok, None, None

    def _consume_doc_comment(self) -> str:
        # Optional doc name before comment
        if self.peek_raw().kind in ("IDENT", "QUOTED_IDENT"):
            self.next()
        tok = self.peek_raw()
        if tok.kind == "COMMENT":
            self.pos += 1
            return tok.value
        if self.peek().kind == "STRING":
            val = self.next().value
            self.match_op(";")
            return val
        self.match_op(";")
        return ""

    def _recover(self) -> None:
        while self.peek().kind != "EOF":
            tok = self.peek()
            if tok.kind == "OP" and tok.value == ";":
                self.next()
                return
            if tok.kind == "OP" and tok.value == "}":
                return
            self.next()

    def parse_file(self) -> list[SysMLNode]:
        nodes: list[SysMLNode] = []
        while self.peek().kind != "EOF":
            node = self.parse_statement()
            if node is not None:
                nodes.append(node)
        return nodes

    def parse_statement(self) -> SysMLNode | None:
        start_tok = self.peek()
        if start_tok.kind == "EOF":
            return None

        # Standalone metadata annotation: @seh::id { value = "..."; } or @Tag;
        if start_tok.kind == "OP" and start_tok.value == "@":
            self.next()
            meta_name = self.parse_qualified_name()
            children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
            return SysMLNode(
                kind="metadata_annotation",
                name=meta_name,
                span=self._make_span(start_tok, end_tok, bstart, bend),
                doc=doc,
                children=children,
            )

        # Prefix metadata tags (#hardware #actor) and modifiers (abstract, ref, in/out/inout)
        tags: list[str] = []
        modifiers: list[str] = []
        direction: str | None = None

        while True:
            tok = self.peek()
            if tok.kind == "OP" and tok.value == "#":
                self.next()
                tag = self.parse_qualified_name()
                if tag:
                    tags.append(tag)
                continue
            if tok.kind == "IDENT" and tok.value in _PREFIX_MODIFIERS:
                modifiers.append(self.next().value)
                continue
            if tok.kind == "IDENT" and tok.value in _DIRECTIONS:
                direction = self.next().value
                continue
            break

        kw_tok = self.peek()
        if kw_tok.kind != "IDENT":
            self.error(kw_tok, f"Unexpected token '{kw_tok.value or kw_tok.kind}' at statement start")
            self._recover()
            return None
        kw = kw_tok.value

        if kw == "package":
            return self._parse_package(start_tok, modifiers, tags)
        if kw == "import":
            return self._parse_import(start_tok, modifiers)
        if kw == "allocate":
            return self._parse_allocate(start_tok)
        if kw == "flow":
            return self._parse_flow(start_tok, tags)
        if kw == "perform":
            return self._parse_perform(start_tok, tags)
        if kw == "satisfy":
            return self._parse_req_link(start_tok, "satisfy")
        if kw == "verify":
            return self._parse_req_link(start_tok, "verify")
        if kw == "transition":
            return self._parse_transition(start_tok)
        if kw == "use" and self.peek(1).kind == "IDENT" and self.peek(1).value == "case":
            return self._parse_use_case(start_tok, modifiers, tags)
        if kw == "include" and self.peek(1).kind == "IDENT" and self.peek(1).value == "use":
            return self._parse_include_use_case(start_tok)
        if kw in ("actor", "subject"):
            return self._parse_typed_member(start_tok, kw, modifiers, tags, direction)
        if kw in ("entry", "do", "exit"):
            return self._parse_state_action(start_tok)
        if kw == "doc":
            self.next()
            doc_text = self._consume_doc_comment()
            end_tok = self.tokens[max(0, self.pos - 1)]
            return SysMLNode(kind="doc", name="", span=self._make_span(start_tok, end_tok), doc=doc_text)
        if kw in _DEF_KINDS:
            return self._parse_element(start_tok, kw, modifiers, tags, direction)

        # Fallback: simple assignment inside metadata/attribute body (e.g. `value = "uuid-123";`)
        if self.peek(1).kind == "OP" and self.peek(1).value == "=":
            attr_name = self.next().value
            self.next()  # '='
            val, unit = self.parse_value_and_unit()
            end_tok = self.next() if (self.peek().kind == "OP" and self.peek().value == ";") else self.peek()
            return SysMLNode(
                kind="assignment",
                name=attr_name,
                span=self._make_span(start_tok, end_tok),
                value=val,
                unit=unit,
            )

        self.error(kw_tok, f"Unsupported or unexpected statement starting with '{kw}'")
        self._recover()
        return None

    def _parse_package(self, start_tok: Token, modifiers: list[str], tags: list[str]) -> SysMLNode:
        self.next()  # 'package'
        short = self.parse_short_name()
        name = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="package",
            name=name,
            short_name=short,
            modifiers=modifiers,
            tags=tags,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            children=children,
        )

    def _parse_import(self, start_tok: Token, modifiers: list[str]) -> SysMLNode:
        self.next()  # 'import'
        target = self.parse_qualified_name()
        end_tok = self.next() if self.peek().kind == "OP" and self.peek().value == ";" else self.peek()
        return SysMLNode(
            kind="import",
            name=target,
            modifiers=modifiers,
            span=self._make_span(start_tok, end_tok),
        )

    def _parse_allocate(self, start_tok: Token) -> SysMLNode:
        self.next()  # 'allocate'
        src = self.parse_qualified_name()
        if not self.match_kw("to"):
            self.error(self.peek(), "Expected 'to' in allocate statement")
        dst = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="allocate",
            name=f"{src} -> {dst}",
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props={"source": src, "target": dst},
            children=children,
        )

    def _parse_flow(self, start_tok: Token, tags: list[str]) -> SysMLNode:
        self.next()  # 'flow'
        name = ""
        item_type: str | None = None
        if self.peek().kind in ("IDENT", "QUOTED_IDENT") and self.peek().value not in ("of", "from"):
            name = self.next().value
        if self.match_kw("of"):
            item_type = self.parse_qualified_name()
        if not self.match_kw("from"):
            self.error(self.peek(), "Expected 'from' in flow statement")
        src = self.parse_qualified_name()
        if not self.match_kw("to"):
            self.error(self.peek(), "Expected 'to' in flow statement")
        dst = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="flow",
            name=name or (item_type or f"{src}->{dst}"),
            tags=tags,
            typed_by=[item_type] if item_type else [],
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props={"source": src, "target": dst, "item_type": item_type},
            children=children,
        )

    def _parse_perform(self, start_tok: Token, tags: list[str]) -> SysMLNode:
        self.next()  # 'perform'
        is_action_decl = self.match_kw("action")
        short = self.parse_short_name()
        target = self.parse_qualified_name()
        typed_by: list[str] = []
        specializes: list[str] = []
        if self.match_op(":"):
            typed_by.append(self.parse_qualified_name())
        if self.match_op(":>"):
            specializes.append(self.parse_qualified_name())
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="perform",
            name=target,
            short_name=short,
            tags=tags,
            typed_by=typed_by,
            specializes=specializes,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props={"inline_action": is_action_decl},
            children=children,
        )

    def _parse_req_link(self, start_tok: Token, kind: str) -> SysMLNode:
        self.next()  # 'satisfy' | 'verify'
        self.match_kw("requirement")
        short = self.parse_short_name()
        req_ref = ""
        if self.peek().kind in ("IDENT", "QUOTED_IDENT") and self.peek().value != "by":
            req_ref = self.parse_qualified_name()
        req_ref = req_ref or (short or "")
        target = ""
        if self.match_kw("by"):
            target = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind=kind,
            name=f"{req_ref} by {target}".strip(),
            short_name=short,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props={"requirement": req_ref, "target": target},
            children=children,
        )

    def _parse_transition(self, start_tok: Token) -> SysMLNode:
        self.next()  # 'transition'
        name = ""
        if self.peek().kind in ("IDENT", "QUOTED_IDENT") and self.peek().value != "first":
            name = self.next().value
        source = ""
        trigger: str | None = None
        guard: str | None = None
        effect: str | None = None
        target = ""
        if self.match_kw("first"):
            source = self.parse_qualified_name()
        if self.match_kw("accept"):
            trigger = self.parse_qualified_name()
        if self.match_kw("if"):
            buf: list[str] = []
            while self.peek().kind != "EOF" and not (
                self.peek().kind == "IDENT" and self.peek().value in ("do", "then")
            ) and not (self.peek().kind == "OP" and self.peek().value in (";", "{")):
                buf.append(self.next().value)
            guard = " ".join(buf).strip()
        if self.match_kw("do"):
            effect = self.parse_qualified_name()
        if self.match_kw("then"):
            target = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="transition",
            name=name or (trigger or f"{source}->{target}"),
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props={"source": source, "target": target, "trigger": trigger, "guard": guard, "effect": effect},
            children=children,
        )

    def _parse_use_case(self, start_tok: Token, modifiers: list[str], tags: list[str]) -> SysMLNode:
        self.next()  # 'use'
        self.next()  # 'case'
        is_def = self.match_kw("def")
        short = self.parse_short_name()
        name = ""
        if self.peek().kind in ("IDENT", "QUOTED_IDENT"):
            name = self.next().value
        typed_by, specializes, redefines, conjugated = self._parse_type_clauses()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="use_case",
            name=name or (short or ""),
            short_name=short,
            is_definition=is_def,
            modifiers=modifiers,
            tags=tags,
            typed_by=typed_by,
            specializes=specializes,
            redefines=redefines,
            conjugated=conjugated,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            children=children,
        )

    def _parse_include_use_case(self, start_tok: Token) -> SysMLNode:
        self.next()  # 'include'
        self.next()  # 'use'
        self.match_kw("case")
        target = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind="include_use_case",
            name=target,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props={"target": target},
            children=children,
        )

    def _parse_state_action(self, start_tok: Token) -> SysMLNode:
        kind = self.next().value  # entry | do | exit
        if self.match_kw("action"):
            pass
        name = ""
        if self.peek().kind in ("IDENT", "QUOTED_IDENT") and not (
            self.peek().kind == "OP" and self.peek().value in (";", "{")
        ):
            name = self.parse_qualified_name()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind=f"state_{kind}",
            name=name,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            children=children,
        )

    def _parse_typed_member(
        self,
        start_tok: Token,
        kind: str,
        modifiers: list[str],
        tags: list[str],
        direction: str | None,
    ) -> SysMLNode:
        self.next()  # actor | subject
        short = self.parse_short_name()
        name = self.next().value if self.peek().kind in ("IDENT", "QUOTED_IDENT") else ""
        typed_by, specializes, redefines, conjugated = self._parse_type_clauses()
        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind=kind,
            name=name,
            short_name=short,
            modifiers=modifiers,
            tags=tags,
            direction=direction,
            typed_by=typed_by,
            specializes=specializes,
            redefines=redefines,
            conjugated=conjugated,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            children=children,
        )

    def _parse_type_clauses(self) -> tuple[list[str], list[str], list[str], bool]:
        typed_by: list[str] = []
        specializes: list[str] = []
        redefines: list[str] = []
        conjugated = False
        while True:
            tok = self.peek()
            if tok.kind == "OP" and tok.value == ":":
                self.next()
                if self.match_op("~"):
                    conjugated = True
                q = self.parse_qualified_name()
                if q:
                    typed_by.append(q)
                while self.match_op(","):
                    if self.match_op("~"):
                        conjugated = True
                    q2 = self.parse_qualified_name()
                    if q2:
                        typed_by.append(q2)
                continue
            if tok.kind == "OP" and tok.value == ":>":
                self.next()
                q = self.parse_qualified_name()
                if q:
                    specializes.append(q)
                while self.match_op(","):
                    q2 = self.parse_qualified_name()
                    if q2:
                        specializes.append(q2)
                continue
            if tok.kind == "OP" and tok.value == ":>>":
                self.next()
                q = self.parse_qualified_name()
                if q:
                    redefines.append(q)
                continue
            break
        return typed_by, specializes, redefines, conjugated

    def _parse_element(
        self,
        start_tok: Token,
        kind: str,
        modifiers: list[str],
        tags: list[str],
        direction: str | None,
    ) -> SysMLNode:
        self.next()  # keyword
        is_def = self.match_kw("def")
        short = self.parse_short_name()

        name = ""
        if self.peek().kind in ("IDENT", "QUOTED_IDENT") and self.peek().value != "connect":
            name = self.next().value

        typed_by, specializes, redefines, conjugated = self._parse_type_clauses()

        mult: str | None = None
        if self.peek().kind == "OP" and self.peek().value == "[":
            mult = self.parse_multiplicity()

        props: dict[str, Any] = {}
        # Optional `connect a to b` on interface / connection / allocation
        if self.match_kw("connect"):
            src = self.parse_qualified_name()
            if self.match_kw("to"):
                dst = self.parse_qualified_name()
                props["source"] = src
                props["target"] = dst

        val: Any = None
        unit: str | None = None
        if self.match_op("="):
            val, unit = self.parse_value_and_unit()

        children, doc, end_tok, bstart, bend = self.parse_block_or_semi()
        return SysMLNode(
            kind=kind,
            name=name or (short or ""),
            short_name=short,
            is_definition=is_def,
            direction=direction,
            modifiers=modifiers,
            tags=tags,
            typed_by=typed_by,
            specializes=specializes,
            redefines=redefines,
            conjugated=conjugated,
            multiplicity=mult,
            value=val,
            unit=unit,
            span=self._make_span(start_tok, end_tok, bstart, bend),
            doc=doc,
            props=props,
            children=children,
        )


def parse_text(text: str, filename: str = "<memory>") -> ParseResult:
    """Parse SysML v2 textual notation into a span-tracked CST."""
    tokens, diags = tokenize(text, filename)
    parser = _Parser(tokens, filename, diags)
    nodes = parser.parse_file()
    return ParseResult(file=filename, nodes=nodes, diagnostics=diags)
