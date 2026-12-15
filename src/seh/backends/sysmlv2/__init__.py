"""OMG SysML v2 backend package (CST parser, semantic resolver, ModelBackend)."""
from __future__ import annotations

from .backend import SysMLv2Backend, get_resolved_model
from .diff import diff_graphs
from .lsp import SysMLv2LanguageServer, read_lsp_message, serve_stdio, write_lsp_message
from .parser import ParseResult, Span, SyntaxDiagnostic, SysMLNode, parse_text, tokenize
from .resolver import (
    RefOccurrence,
    ResolvedModel,
    SemanticDiagnostic,
    SymbolEntry,
    collect_project_sysml_files,
    project_to_ir,
    resolve_files,
    resolve_path,
)
from .syson import SysONClient, compare_with_remote, pull_to_workcopy, push_workcopy
from .writer import SUPPORTED_ACTIONS, SYSML_NAMESPACE, apply_sysmlv2_proposal, validate_sysmlv2_proposal

__all__ = [
    "ParseResult",
    "RefOccurrence",
    "ResolvedModel",
    "SUPPORTED_ACTIONS",
    "SYSML_NAMESPACE",
    "SemanticDiagnostic",
    "Span",
    "SymbolEntry",
    "SyntaxDiagnostic",
    "SysMLNode",
    "SysMLv2Backend",
    "SysMLv2LanguageServer",
    "SysONClient",
    "apply_sysmlv2_proposal",
    "collect_project_sysml_files",
    "compare_with_remote",
    "diff_graphs",
    "get_resolved_model",
    "parse_text",
    "project_to_ir",
    "pull_to_workcopy",
    "push_workcopy",
    "read_lsp_message",
    "resolve_files",
    "resolve_path",
    "serve_stdio",
    "tokenize",
    "validate_sysmlv2_proposal",
    "write_lsp_message",
]
