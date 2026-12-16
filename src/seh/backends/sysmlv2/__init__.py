"""OMG SysML v2 backend package (CST parser, semantic resolver, ModelBackend)."""
from __future__ import annotations

from .backend import SysMLv2Backend, get_resolved_model
from .diff import diff_graphs
from .kerml_expr import ExprEvalError, Quantity, evaluate_expression, extract_expression_refs, quantity_to_python
from .kerml_units import (
    convert_unit,
    is_standard_library_import,
    is_standard_library_type,
    is_time_unit,
    parse_unit,
    unit_dimension,
    units_compatible,
)
from .kpar import KparProject, create_kpar, read_kpar, verify_kpar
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
    "ExprEvalError",
    "KparProject",
    "ParseResult",
    "Quantity",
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
    "convert_unit",
    "create_kpar",
    "diff_graphs",
    "evaluate_expression",
    "extract_expression_refs",
    "get_resolved_model",
    "is_standard_library_import",
    "is_standard_library_type",
    "is_time_unit",
    "parse_text",
    "parse_unit",
    "project_to_ir",
    "pull_to_workcopy",
    "push_workcopy",
    "quantity_to_python",
    "read_kpar",
    "read_lsp_message",
    "resolve_files",
    "resolve_path",
    "serve_stdio",
    "tokenize",
    "unit_dimension",
    "units_compatible",
    "validate_sysmlv2_proposal",
    "verify_kpar",
    "write_lsp_message",
]
