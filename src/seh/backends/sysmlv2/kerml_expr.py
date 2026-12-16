"""Clean-room, safe, deterministic, unit-aware KerML / SysML v2 expression evaluator.

Evaluates the numeric, unit-bearing, boolean, comparison, conditional, and
``calc def`` invocation subset of OMG KerML / SysML v2 expressions with:
- Zero ``eval()`` / ``exec()`` usage (pure recursive-descent AST parser & evaluator).
- Bounded expression length and recursion depth.
- Full SI / ISQ dimensional arithmetic via :mod:`seh.backends.sysmlv2.kerml_units`
  (e.g. ``1.2 [ms] + 500 [us] -> 1.7 [ms]``, ``1.8 [V] * 10 [mA] -> 0.018 [W]``,
  ``(1.8 [V] * 10 [mA]) [mW] -> 18.0 [mW]``, ``2500 [us] <= 3.0 [ms] -> True``)
  while rejecting incompatible physical dimensions deterministically.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import math
from typing import Any

from .kerml_units import (
    DIM_BANDWIDTH,
    DIM_CAPACITANCE,
    DIM_CHARGE,
    DIM_COMPUTE_RATE,
    DIM_CURRENT,
    DIM_DIMENSIONLESS,
    DIM_ENERGY,
    DIM_FORCE,
    DIM_FREQUENCY,
    DIM_INFO,
    DIM_LENGTH,
    DIM_MASS,
    DIM_OPS,
    DIM_POWER,
    DIM_PRESSURE,
    DIM_RESISTANCE,
    DIM_TEMPERATURE,
    DIM_TIME,
    DIM_VOLTAGE,
    Dimension,
    UnitValue,
    convert_unit,
    dimension_name,
    parse_unit,
)

_MAX_EXPR_LENGTH = 4096
_MAX_DEPTH = 32

_CANONICAL_COHERENT_UNITS: dict[Dimension, str] = {
    DIM_TIME: "s",
    DIM_LENGTH: "m",
    DIM_MASS: "kg",
    DIM_CURRENT: "A",
    DIM_TEMPERATURE: "K",
    DIM_INFO: "b",
    DIM_OPS: "OP",
    DIM_FREQUENCY: "Hz",
    DIM_FORCE: "N",
    DIM_PRESSURE: "Pa",
    DIM_ENERGY: "J",
    DIM_POWER: "W",
    DIM_CHARGE: "C",
    DIM_VOLTAGE: "V",
    DIM_RESISTANCE: "Ohm",
    DIM_CAPACITANCE: "F",
    DIM_BANDWIDTH: "bps",
    DIM_COMPUTE_RATE: "OP/s",
}


class ExprEvalError(Exception):
    """Deterministic KerML expression syntax, type, or dimensional evaluation error."""


@dataclass(frozen=True)
class Quantity:
    """Numeric value optionally carrying a parsed SI / ISQ unit."""

    value: float
    unit: str | None = None
    unit_val: UnitValue | None = None

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            raise ExprEvalError(f"Non-finite numeric value: {self.value!r}")
        if self.unit is not None and self.unit_val is None:
            try:
                uv = parse_unit(self.unit)
            except ValueError as exc:
                raise ExprEvalError(str(exc)) from exc
            object.__setattr__(self, "unit_val", uv)

    @property
    def is_dimensional(self) -> bool:
        return self.unit_val is not None and (
            self.unit_val.scale != "linear" or self.unit_val.dim != DIM_DIMENSIONLESS
        )

    def to_si(self) -> tuple[float, Dimension, str]:
        if self.unit_val is None:
            return self.value, DIM_DIMENSIONLESS, "linear"
        return self.value * self.unit_val.factor, self.unit_val.dim, self.unit_val.scale


EvalValue = Quantity | bool | str
VarResolver = Callable[[str], EvalValue]
CalcCaller = Callable[[str, list[EvalValue], dict[str, EvalValue], int], EvalValue]


def _canonical_unit_for_dim(dim: Dimension) -> str | None:
    if dim == DIM_DIMENSIONLESS:
        return None
    if dim in _CANONICAL_COHERENT_UNITS:
        return _CANONICAL_COHERENT_UNITS[dim]
    base_syms = ("m", "kg", "s", "A", "K", "b", "OP")
    num_parts: list[str] = []
    den_parts: list[str] = []
    for sym, exp in zip(base_syms, dim):
        if exp > 0:
            num_parts.append(f"{sym}^{exp}" if exp != 1 else sym)
        elif exp < 0:
            aexp = -exp
            den_parts.append(f"{sym}^{aexp}" if aexp != 1 else sym)
    num_s = "*".join(num_parts) if num_parts else "1"
    if not den_parts:
        return num_s
    den_s = "*".join(den_parts)
    return f"{num_s}/({den_s})" if len(den_parts) > 1 else f"{num_s}/{den_s}"


def _dim_add(a: Dimension, b: Dimension) -> Dimension:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3], a[4] + b[4], a[5] + b[5], a[6] + b[6])


def _dim_sub(a: Dimension, b: Dimension) -> Dimension:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2], a[3] - b[3], a[4] - b[4], a[5] - b[5], a[6] - b[6])


def _dim_scale(a: Dimension, p: int) -> Dimension:
    return (a[0] * p, a[1] * p, a[2] * p, a[3] * p, a[4] * p, a[5] * p, a[6] * p)


def _as_quantity(val: EvalValue, context: str) -> Quantity:
    if isinstance(val, Quantity):
        return val
    raise ExprEvalError(f"Expected numeric quantity in {context}, got {type(val).__name__} ({val!r})")


def _as_bool(val: EvalValue, context: str) -> bool:
    if isinstance(val, bool):
        return val
    raise ExprEvalError(f"Expected boolean in {context}, got {type(val).__name__} ({val!r})")


def _align_quantities(lhs: Quantity, rhs: Quantity, op: str) -> tuple[float, float, str | None, UnitValue | None]:
    """Align ``lhs`` and ``rhs`` into a common compatible unit, rejecting dimension mismatches."""
    if lhs.unit_val is None and rhs.unit_val is None:
        return lhs.value, rhs.value, None, None
    if lhs.unit_val is None or rhs.unit_val is None:
        # Allow pure dimensionless units like `%` with dimensionless numbers
        l_dim = lhs.unit_val.dim if lhs.unit_val else DIM_DIMENSIONLESS
        l_scale = lhs.unit_val.scale if lhs.unit_val else "linear"
        r_dim = rhs.unit_val.dim if rhs.unit_val else DIM_DIMENSIONLESS
        r_scale = rhs.unit_val.scale if rhs.unit_val else "linear"
        if l_scale != r_scale or l_dim != r_dim:
            raise ExprEvalError(
                f"Incompatible dimensions for '{op}': "
                f"'{lhs.unit or 'dimensionless'}' ({dimension_name(l_dim, l_scale)}) vs "
                f"'{rhs.unit or 'dimensionless'}' ({dimension_name(r_dim, r_scale)})"
            )
        l_si = lhs.value * (lhs.unit_val.factor if lhs.unit_val else 1.0)
        r_si = rhs.value * (rhs.unit_val.factor if rhs.unit_val else 1.0)
        return l_si, r_si, None, None

    if lhs.unit_val.scale != rhs.unit_val.scale or lhs.unit_val.dim != rhs.unit_val.dim:
        raise ExprEvalError(
            f"Incompatible dimensions for '{op}': "
            f"'{lhs.unit}' ({dimension_name(lhs.unit_val.dim, lhs.unit_val.scale)}) vs "
            f"'{rhs.unit}' ({dimension_name(rhs.unit_val.dim, rhs.unit_val.scale)})"
        )
    rhs_in_lhs = rhs.value * (rhs.unit_val.factor / lhs.unit_val.factor)
    return lhs.value, rhs_in_lhs, lhs.unit, lhs.unit_val


def _mul_div(lhs: Quantity, rhs: Quantity, *, divide: bool) -> Quantity:
    op = "/" if divide else "*"
    if divide and rhs.value == 0.0:
        raise ExprEvalError("Division by zero in KerML expression")

    if lhs.unit_val is None and rhs.unit_val is None:
        return Quantity(lhs.value / rhs.value if divide else lhs.value * rhs.value)

    if rhs.unit_val is None:
        res = lhs.value / rhs.value if divide else lhs.value * rhs.value
        return Quantity(res, lhs.unit, lhs.unit_val)

    if lhs.unit_val is None and not divide:
        return Quantity(lhs.value * rhs.value, rhs.unit, rhs.unit_val)

    l_si, l_dim, l_scale = lhs.to_si()
    r_si, r_dim, r_scale = rhs.to_si()
    if l_scale != "linear" or r_scale != "linear":
        raise ExprEvalError(f"Logarithmic unit cannot be used with '{op}'")
    out_si = l_si / r_si if divide else l_si * r_si
    out_dim = _dim_sub(l_dim, r_dim) if divide else _dim_add(l_dim, r_dim)
    out_unit = _canonical_unit_for_dim(out_dim)
    if out_unit is None:
        return Quantity(out_si)
    uv = parse_unit(out_unit)
    return Quantity(out_si / uv.factor, out_unit, uv)


def _pow_qty(base: Quantity, exp: Quantity) -> Quantity:
    if exp.is_dimensional:
        raise ExprEvalError(f"Exponent must be dimensionless, got unit '{exp.unit}'")
    exp_val = exp.to_si()[0]
    is_int_exp = abs(exp_val - round(exp_val)) <= 1e-12
    if base.value < 0.0 and not is_int_exp:
        raise ExprEvalError(
            f"Non-real power result: negative base ({base.value}) raised to non-integer exponent ({exp_val})"
        )
    if base.value == 0.0 and exp_val < 0.0:
        raise ExprEvalError("Division by zero in negative power")
    if base.unit_val is None:
        try:
            raw_res: Any = base.value**exp_val
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
            raise ExprEvalError(f"Invalid power operation: {exc}") from exc
        if isinstance(raw_res, complex):
            raise ExprEvalError("Power operation produced non-real complex result")
        try:
            res = float(raw_res)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ExprEvalError(f"Invalid power operation result: {exc}") from exc
        if not math.isfinite(res):
            raise ExprEvalError("Power operation produced non-finite result")
        return Quantity(res)
    if base.unit_val.scale != "linear":
        raise ExprEvalError(f"Logarithmic unit '{base.unit}' cannot be raised to a power")
    if not is_int_exp:
        raise ExprEvalError(f"Dimensional quantity exponent must be an integer, got {exp_val}")
    ipow = int(round(exp_val))
    b_si, b_dim, _ = base.to_si()
    if ipow < 0 and b_si == 0.0:
        raise ExprEvalError("Division by zero in negative power")
    try:
        out_si = float(b_si**ipow)
    except (TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
        raise ExprEvalError(f"Invalid dimensional power operation: {exc}") from exc
    if not math.isfinite(out_si):
        raise ExprEvalError("Dimensional power operation produced non-finite result")
    out_dim = _dim_scale(b_dim, ipow)
    out_unit = _canonical_unit_for_dim(out_dim)
    if out_unit is None:
        return Quantity(out_si)
    uv = parse_unit(out_unit)
    return Quantity(out_si / uv.factor, out_unit, uv)


# ---------------------------------------------------------------------------
# Lexer & Recursive-Descent Parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Tok:
    kind: str  # NUM, STR, IDENT, UNIT, OP, EOF
    value: str
    pos: int
    end: int = 0


_TWO_OPS = frozenset({"==", "!=", "<=", ">=", "**", "&&", "||", "::"})
_ONE_OPS = frozenset("+-*/^().,?!=<>|&")


def _lex(expr: str) -> list[_Tok]:
    if len(expr) > _MAX_EXPR_LENGTH:
        raise ExprEvalError(f"Expression exceeds maximum length ({_MAX_EXPR_LENGTH} chars)")
    tokens: list[_Tok] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "[":
            start = i
            i += 1
            depth = 1
            buf: list[str] = []
            while i < n and depth > 0:
                if expr[i] == "[":
                    depth += 1
                    buf.append(expr[i])
                elif expr[i] == "]":
                    depth -= 1
                    if depth > 0:
                        buf.append(expr[i])
                else:
                    buf.append(expr[i])
                i += 1
            if depth != 0:
                raise ExprEvalError(f"Unclosed '[' unit bracket at position {start}")
            tokens.append(_Tok("UNIT", "".join(buf).strip(), start, i))
            continue
        if ch == '"':
            start = i
            i += 1
            sbuf: list[str] = []
            closed = False
            while i < n:
                if expr[i] == "\\" and i + 1 < n:
                    sbuf.append(expr[i + 1])
                    i += 2
                    continue
                if expr[i] == '"':
                    i += 1
                    closed = True
                    break
                sbuf.append(expr[i])
                i += 1
            if not closed:
                raise ExprEvalError(f"Unterminated string literal at position {start}")
            tokens.append(_Tok("STR", "".join(sbuf), start, i))
            continue
        if ch == "'":
            start = i
            i += 1
            qbuf: list[str] = []
            closed = False
            while i < n:
                if expr[i] == "\\" and i + 1 < n:
                    qbuf.append(expr[i + 1])
                    i += 2
                    continue
                if expr[i] == "'":
                    i += 1
                    closed = True
                    break
                qbuf.append(expr[i])
                i += 1
            if not closed:
                raise ExprEvalError(f"Unterminated quoted identifier at position {start}")
            tokens.append(_Tok("IDENT", "".join(qbuf), start, i))
            continue
        if ch.isdigit():
            start = i
            while i < n and expr[i].isdigit():
                i += 1
            if i + 1 < n and expr[i] == "." and expr[i + 1].isdigit():
                i += 1
                while i < n and expr[i].isdigit():
                    i += 1
            if i < n and expr[i] in "eE":
                i += 1
                if i < n and expr[i] in "+-":
                    i += 1
                if i >= n or not expr[i].isdigit():
                    raise ExprEvalError(f"Invalid scientific notation near position {start}")
                while i < n and expr[i].isdigit():
                    i += 1
            tokens.append(_Tok("NUM", expr[start:i], start, i))
            continue
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (expr[i].isalnum() or expr[i] == "_"):
                i += 1
            tokens.append(_Tok("IDENT", expr[start:i], start, i))
            continue
        if expr[i : i + 2] in _TWO_OPS:
            tokens.append(_Tok("OP", expr[i : i + 2], i, i + 2))
            i += 2
            continue
        if ch in _ONE_OPS:
            tokens.append(_Tok("OP", ch, i, i + 1))
            i += 1
            continue
        raise ExprEvalError(f"Unexpected character '{ch}' at position {i} in expression '{expr}'")
    tokens.append(_Tok("EOF", "", n, n))
    return tokens


class _ExprEvaluator:
    def __init__(
        self,
        tokens: list[_Tok],
        resolve_var: VarResolver,
        call_calc: CalcCaller | None,
        depth: int,
    ) -> None:
        self.tokens = tokens
        self.pos = 0
        self.resolve_var = resolve_var
        self.call_calc = call_calc
        self.depth = depth

    def peek(self, offset: int = 0) -> _Tok:
        idx = self.pos + offset
        return self.tokens[idx] if idx < len(self.tokens) else self.tokens[-1]

    def consume(self) -> _Tok:
        tok = self.tokens[self.pos]
        if tok.kind != "EOF":
            self.pos += 1
        return tok

    def match_op(self, *ops: str) -> str | None:
        tok = self.peek()
        if tok.kind == "OP" and tok.value in ops:
            self.consume()
            return tok.value
        return None

    def match_kw(self, *kws: str) -> str | None:
        tok = self.peek()
        if tok.kind == "IDENT" and tok.value in kws:
            self.consume()
            return tok.value
        return None

    def parse_expr(self) -> EvalValue:
        if self.depth > _MAX_DEPTH:
            raise ExprEvalError("Maximum expression recursion depth exceeded")
        # KerML conditional: `if <cond> ? <then_expr> else <else_expr>`
        if self.match_kw("if"):
            cond = _as_bool(self.parse_or(), "if condition")
            if not self.match_op("?"):
                raise ExprEvalError("Expected '?' after 'if' condition in KerML conditional expression")
            if cond:
                result = self.parse_expr()
                if not self.match_kw("else"):
                    raise ExprEvalError("Expected 'else' in KerML conditional expression")
                self._skip_branch()
                return result
            self._skip_branch_until_else()
            if not self.match_kw("else"):
                raise ExprEvalError("Expected 'else' in KerML conditional expression")
            return self.parse_expr()
        return self.parse_or()

    def _skip_branch(self) -> None:
        # Evaluate/consume unused branch by scanning balanced parens to stop at top-level delimiter
        depth = 0
        while self.peek().kind != "EOF":
            tok = self.peek()
            if tok.kind == "OP" and tok.value == "(":
                depth += 1
            elif tok.kind == "OP" and tok.value == ")":
                if depth == 0:
                    return
                depth -= 1
            elif depth == 0 and tok.kind == "OP" and tok.value == ",":
                return
            self.consume()

    def _skip_branch_until_else(self) -> None:
        depth = 0
        if_depth = 0
        while self.peek().kind != "EOF":
            tok = self.peek()
            if tok.kind == "OP" and tok.value == "(":
                depth += 1
            elif tok.kind == "OP" and tok.value == ")":
                if depth == 0:
                    return
                depth -= 1
            elif depth == 0 and tok.kind == "IDENT":
                if tok.value == "if":
                    if_depth += 1
                elif tok.value == "else":
                    if if_depth == 0:
                        return
                    if_depth -= 1
            self.consume()

    def parse_or(self) -> EvalValue:
        val = self.parse_xor()
        while self.match_kw("or") or self.match_op("||", "|"):
            rhs = self.parse_xor()
            val = _as_bool(val, "or") or _as_bool(rhs, "or")
        return val

    def parse_xor(self) -> EvalValue:
        val = self.parse_and()
        while self.match_kw("xor"):
            rhs = self.parse_and()
            val = _as_bool(val, "xor") != _as_bool(rhs, "xor")
        return val

    def parse_and(self) -> EvalValue:
        val = self.parse_equality()
        while self.match_kw("and") or self.match_op("&&", "&"):
            rhs = self.parse_equality()
            val = _as_bool(val, "and") and _as_bool(rhs, "and")
        return val

    def parse_equality(self) -> EvalValue:
        val = self.parse_relational()
        while True:
            op = self.match_op("==", "!=")
            if op is None:
                break
            rhs = self.parse_relational()
            if isinstance(val, Quantity) and isinstance(rhs, Quantity):
                lv, rv, _, _ = _align_quantities(val, rhs, op)
                eq = math.isclose(lv, rv, rel_tol=1e-9, abs_tol=1e-12)
            elif type(val) is type(rhs):
                eq = val == rhs
            else:
                raise ExprEvalError(f"Cannot compare {type(val).__name__} and {type(rhs).__name__} with '{op}'")
            val = eq if op == "==" else not eq
        return val

    def parse_relational(self) -> EvalValue:
        val = self.parse_additive()
        while True:
            op = self.match_op("<=", ">=", "<", ">")
            if op is None:
                break
            rhs = self.parse_additive()
            lq = _as_quantity(val, f"'{op}'")
            rq = _as_quantity(rhs, f"'{op}'")
            lv, rv, _, _ = _align_quantities(lq, rq, op)
            if op == "<":
                val = lv < rv
            elif op == "<=":
                val = lv <= rv + 1e-12
            elif op == ">":
                val = lv > rv
            else:
                val = lv >= rv - 1e-12
        return val

    def parse_additive(self) -> EvalValue:
        val = self.parse_multiplicative()
        while True:
            op = self.match_op("+", "-")
            if op is None:
                break
            rhs = self.parse_multiplicative()
            lq = _as_quantity(val, f"'{op}'")
            rq = _as_quantity(rhs, f"'{op}'")
            lv, rv, out_u, out_uv = _align_quantities(lq, rq, op)
            res = lv + rv if op == "+" else lv - rv
            val = Quantity(res, out_u, out_uv)
        return val

    def parse_multiplicative(self) -> EvalValue:
        val = self.parse_power()
        while True:
            op = self.match_op("*", "/")
            if op is None:
                break
            rhs = self.parse_power()
            lq = _as_quantity(val, f"'{op}'")
            rq = _as_quantity(rhs, f"'{op}'")
            val = _mul_div(lq, rq, divide=(op == "/"))
        return val

    def parse_power(self) -> EvalValue:
        val = self.parse_unary()
        if self.match_op("^", "**"):
            rhs = self.parse_power()
            return _pow_qty(_as_quantity(val, "'^'"), _as_quantity(rhs, "'^'"))
        return val

    def parse_unary(self) -> EvalValue:
        if self.match_op("-"):
            q = _as_quantity(self.parse_unary(), "unary '-'")
            return Quantity(-q.value, q.unit, q.unit_val)
        if self.match_op("+"):
            return _as_quantity(self.parse_unary(), "unary '+'")
        if self.match_kw("not") or self.match_op("!"):
            return not _as_bool(self.parse_unary(), "unary 'not'")
        return self.parse_primary()

    def _apply_unit_cast(self, val: EvalValue, unit_str: str) -> Quantity:
        q = _as_quantity(val, f"unit annotation '[{unit_str}]'")
        if q.unit is None:
            return Quantity(q.value, unit_str)
        try:
            converted = convert_unit(q.value, q.unit, unit_str)
        except ValueError as exc:
            raise ExprEvalError(str(exc)) from exc
        return Quantity(converted, unit_str)

    def parse_primary(self) -> EvalValue:
        tok = self.peek()
        if tok.kind == "NUM":
            self.consume()
            num = float(tok.value)
            unit: str | None = None
            if self.peek().kind == "UNIT":
                unit = self.consume().value
            return Quantity(num, unit)

        if tok.kind == "STR":
            self.consume()
            return tok.value

        if tok.kind == "OP" and tok.value == "(":
            self.consume()
            inner = self.parse_expr()
            if not self.match_op(")"):
                raise ExprEvalError("Expected closing ')' in expression")
            if self.peek().kind == "UNIT":
                return self._apply_unit_cast(inner, self.consume().value)
            return inner

        if tok.kind == "IDENT":
            if tok.value == "true":
                self.consume()
                return True
            if tok.value == "false":
                self.consume()
                return False

            # Parse qualified / dotted identifier chain (e.g. `Pkg::Calc`, `step1.execution_time`)
            parts: list[str] = [self.consume().value]
            while True:
                if self.match_op("::"):
                    if self.peek().kind != "IDENT":
                        raise ExprEvalError("Expected identifier after '::'")
                    parts.append("::" + self.consume().value)
                elif self.match_op("."):
                    if self.peek().kind != "IDENT":
                        raise ExprEvalError("Expected identifier after '.'")
                    parts.append("." + self.consume().value)
                else:
                    break
            full_name = "".join(parts)

            # Function / calc def invocation: `name(arg1, k = arg2)`
            if self.match_op("("):
                pos_args: list[EvalValue] = []
                kw_args: dict[str, EvalValue] = {}
                if not self.match_op(")"):
                    while True:
                        if (
                            self.peek().kind == "IDENT"
                            and self.peek(1).kind == "OP"
                            and self.peek(1).value == "="
                        ):
                            k_name = self.consume().value
                            self.consume()  # '='
                            kw_args[k_name] = self.parse_expr()
                        else:
                            if kw_args:
                                raise ExprEvalError("Positional argument cannot follow named argument")
                            pos_args.append(self.parse_expr())
                        if self.match_op(","):
                            continue
                        if not self.match_op(")"):
                            raise ExprEvalError(f"Expected ',' or ')' in call to '{full_name}'")
                        break
                val = self._eval_call(full_name, pos_args, kw_args)
                if self.peek().kind == "UNIT":
                    return self._apply_unit_cast(val, self.consume().value)
                return val

            val = self.resolve_var(full_name)
            if self.peek().kind == "UNIT":
                return self._apply_unit_cast(val, self.consume().value)
            return val

        raise ExprEvalError(f"Unexpected token '{tok.value or tok.kind}' at position {tok.pos}")

    def _eval_call(self, name: str, pos_args: list[EvalValue], kw_args: dict[str, EvalValue]) -> EvalValue:
        short = name.rsplit("::", 1)[-1]
        if short in ("min", "max", "sum") and not kw_args:
            if not pos_args:
                raise ExprEvalError(f"Built-in '{short}' requires at least one argument")
            first = _as_quantity(pos_args[0], f"{short}()")
            vals: list[float] = [first.value]
            for arg in pos_args[1:]:
                q = _as_quantity(arg, f"{short}()")
                _, rv, _, _ = _align_quantities(first, q, short)
                vals.append(rv)
            out = min(vals) if short == "min" else (max(vals) if short == "max" else sum(vals))
            return Quantity(out, first.unit, first.unit_val)

        if short in ("abs", "ceil", "floor") and not kw_args:
            if len(pos_args) != 1:
                raise ExprEvalError(f"Built-in '{short}' takes exactly 1 argument")
            q = _as_quantity(pos_args[0], f"{short}()")
            if short == "abs":
                return Quantity(abs(q.value), q.unit, q.unit_val)
            if short == "ceil":
                return Quantity(float(math.ceil(q.value)), q.unit, q.unit_val)
            return Quantity(float(math.floor(q.value)), q.unit, q.unit_val)

        if short == "round" and not kw_args:
            if len(pos_args) not in (1, 2):
                raise ExprEvalError("Built-in 'round' takes 1 or 2 arguments")
            q = _as_quantity(pos_args[0], "round()")
            digits = 0
            if len(pos_args) == 2:
                dq = _as_quantity(pos_args[1], "round() digits")
                if dq.is_dimensional:
                    raise ExprEvalError("round() digits argument must be dimensionless")
                digits = int(round(dq.value))
            return Quantity(float(round(q.value, digits)), q.unit, q.unit_val)

        if short == "sqrt" and not kw_args:
            if len(pos_args) != 1:
                raise ExprEvalError("Built-in 'sqrt' takes exactly 1 argument")
            q = _as_quantity(pos_args[0], "sqrt()")
            if q.value < 0:
                raise ExprEvalError("sqrt() of negative number")
            if q.unit_val is None:
                return Quantity(math.sqrt(q.value))
            if q.unit_val.scale != "linear":
                raise ExprEvalError(f"sqrt() cannot be applied to logarithmic unit '{q.unit}'")
            si_v, dim, _ = q.to_si()
            if any(e % 2 != 0 for e in dim):
                raise ExprEvalError(
                    f"sqrt() requires even dimension exponents, got '{q.unit}' ({dimension_name(dim)})"
                )
            half_dim: Dimension = (
                dim[0] // 2,
                dim[1] // 2,
                dim[2] // 2,
                dim[3] // 2,
                dim[4] // 2,
                dim[5] // 2,
                dim[6] // 2,
            )
            out_u = _canonical_unit_for_dim(half_dim)
            if out_u is None:
                return Quantity(math.sqrt(si_v))
            uv = parse_unit(out_u)
            return Quantity(math.sqrt(si_v) / uv.factor, out_u, uv)

        if short == "log10" and not kw_args:
            if len(pos_args) != 1:
                raise ExprEvalError("Built-in 'log10' takes exactly 1 argument")
            q = _as_quantity(pos_args[0], "log10()")
            if q.is_dimensional:
                raise ExprEvalError(f"log10() requires dimensionless input, got '{q.unit}'")
            v = q.to_si()[0]
            if v <= 0:
                raise ExprEvalError("log10() requires positive input")
            return Quantity(math.log10(v))

        if self.call_calc is not None:
            return self.call_calc(name, pos_args, kw_args, self.depth + 1)

        raise ExprEvalError(f"Unknown function or calc definition '{name}'")


def evaluate_expression(
    expr: str,
    resolve_var: VarResolver,
    *,
    call_calc: CalcCaller | None = None,
    depth: int = 0,
) -> EvalValue:
    """Safely parse and evaluate a KerML / SysML v2 expression string."""
    if depth > _MAX_DEPTH:
        raise ExprEvalError("Maximum expression/calc recursion depth exceeded")
    cleaned = expr.strip()
    if not cleaned:
        raise ExprEvalError("Empty KerML expression")
    tokens = _lex(cleaned)
    evaluator = _ExprEvaluator(tokens, resolve_var, call_calc, depth=depth)
    result = evaluator.parse_expr()
    if evaluator.peek().kind != "EOF":
        tok = evaluator.peek()
        raise ExprEvalError(f"Unexpected trailing token '{tok.value}' at position {tok.pos} in '{expr}'")
    return result


_EXPR_KEYWORDS: frozenset[str] = frozenset({"true", "false", "if", "else", "and", "or", "xor", "not"})
_BUILTIN_FUNCS: frozenset[str] = frozenset({"min", "max", "sum", "abs", "ceil", "floor", "round", "sqrt", "log10"})


def extract_expression_refs(expr: str) -> list[tuple[str, int, int, str]]:
    """Extract ``(ref_name, rel_start, rel_end, ref_kind)`` spans from a KerML expression.

    ``ref_kind`` is ``"expr_calc"`` for user-defined ``calc def`` calls and
    ``"expr"`` for variable/feature-chain references. Keywords, built-in pure
    math functions, string literals, unit brackets, and named-call parameter
    labels (``k = ...``) are skipped so refactoring rewrites only real symbol
    references.
    """
    try:
        tokens = _lex(expr)
    except ExprEvalError:
        return []
    refs: list[tuple[str, int, int, str]] = []
    paren_depth = 0
    i = 0
    n = len(tokens) - 1  # exclude EOF
    while i < n:
        tok = tokens[i]
        if tok.kind == "OP":
            if tok.value == "(":
                paren_depth += 1
            elif tok.value == ")" and paren_depth > 0:
                paren_depth -= 1
            i += 1
            continue
        if tok.kind != "IDENT":
            i += 1
            continue
        if tok.value in _EXPR_KEYWORDS:
            i += 1
            continue
        # Skip named call argument parameter key: `CalcName(param = expr)`
        if paren_depth > 0 and i + 1 < n and tokens[i + 1].kind == "OP" and tokens[i + 1].value == "=":
            i += 2
            continue

        start_pos = tok.pos
        end_pos = tok.end
        parts: list[str] = [tok.value]
        j = i + 1
        while j + 1 < n and tokens[j].kind == "OP" and tokens[j].value in ("::", ".") and tokens[j + 1].kind == "IDENT":
            parts.append(tokens[j].value + tokens[j + 1].value)
            end_pos = tokens[j + 1].end
            j += 2
        full_name = "".join(parts)
        is_call = j < n and tokens[j].kind == "OP" and tokens[j].value == "("
        if is_call:
            if full_name.rsplit("::", 1)[-1] not in _BUILTIN_FUNCS:
                refs.append((full_name, start_pos, end_pos, "expr_calc"))
        else:
            refs.append((full_name, start_pos, end_pos, "expr"))
        i = j
    return refs


def quantity_to_python(val: EvalValue) -> tuple[Any, str | None]:
    """Convert an ``EvalValue`` into full-precision ``(python_scalar, optional_unit)`` for IR / JSON storage.

    Preserves exact IEEE-754 floating-point values (including tiny positive/negative
    quantities such as ``1e-10 [J]``) without premature rounding.
    """
    if isinstance(val, Quantity):
        fval = float(val.value)
        if val.unit is None and fval.is_integer() and abs(fval) < 1e15:
            return int(fval), None
        return fval, val.unit
    return val, None
