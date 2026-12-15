"""OMG SysML v2 backend package (CST parser, semantic resolver, ModelBackend)."""
from __future__ import annotations

from .backend import SysMLv2Backend
from .diff import diff_graphs
from .parser import ParseResult, Span, SyntaxDiagnostic, SysMLNode, parse_text, tokenize
from .resolver import ResolvedModel, SemanticDiagnostic, SymbolEntry, project_to_ir, resolve_files, resolve_path
from .writer import SUPPORTED_ACTIONS, SYSML_NAMESPACE, apply_sysmlv2_proposal

__all__ = [
    "ParseResult",
    "ResolvedModel",
    "SUPPORTED_ACTIONS",
    "SYSML_NAMESPACE",
    "SemanticDiagnostic",
    "Span",
    "SymbolEntry",
    "SyntaxDiagnostic",
    "SysMLNode",
    "SysMLv2Backend",
    "apply_sysmlv2_proposal",
    "diff_graphs",
    "parse_text",
    "project_to_ir",
    "resolve_files",
    "resolve_path",
    "tokenize",
]
