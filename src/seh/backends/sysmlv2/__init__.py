"""OMG SysML v2 backend package (CST parser, semantic resolver, ModelBackend)."""
from __future__ import annotations

from .backend import SysMLv2Backend
from .parser import ParseResult, Span, SyntaxDiagnostic, SysMLNode, parse_text, tokenize
from .resolver import ResolvedModel, SemanticDiagnostic, SymbolEntry, project_to_ir, resolve_files, resolve_path

__all__ = [
    "ParseResult",
    "ResolvedModel",
    "SemanticDiagnostic",
    "Span",
    "SymbolEntry",
    "SyntaxDiagnostic",
    "SysMLNode",
    "SysMLv2Backend",
    "parse_text",
    "project_to_ir",
    "resolve_files",
    "resolve_path",
    "tokenize",
]
