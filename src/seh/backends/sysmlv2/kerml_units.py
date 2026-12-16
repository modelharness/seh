"""Clean-room KerML / SysML v2 Standard Library catalog and SI/ISQ dimensional algebra.

Provides zero-dependency, Apache-2.0 clean-room support for:
- Standard OMG KerML / SysML v2 library namespaces (``ScalarValues``, ``ISQ``,
  ``SI``, ``Quantities``, ``Base``, etc.) so models importing standard library
  packages resolve cleanly without false ``SYS-002`` unresolved-type errors.
- Exact SI / ISQ dimensional analysis using integer exponent vectors
  ``(L, M, T, I, Theta, Info, Ops)`` covering base, prefixed, and compound
  derived units (e.g. ``mW*h -> mWh``, ``W*s -> J``, ``KiB/s -> kbps``,
  ``mA*V -> mW``, ``MHz -> Hz``, ``ms -> s``) while rejecting dimensionally
  incompatible conversions.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re

# Exponent vector: (Length L, Mass M, Time T, Current I, Temp Theta, Info bit, Compute Ops)
Dimension = tuple[int, int, int, int, int, int, int]

DIM_DIMENSIONLESS: Dimension = (0, 0, 0, 0, 0, 0, 0)
DIM_LENGTH: Dimension = (1, 0, 0, 0, 0, 0, 0)
DIM_MASS: Dimension = (0, 1, 0, 0, 0, 0, 0)
DIM_TIME: Dimension = (0, 0, 1, 0, 0, 0, 0)
DIM_CURRENT: Dimension = (0, 0, 0, 1, 0, 0, 0)
DIM_TEMPERATURE: Dimension = (0, 0, 0, 0, 1, 0, 0)
DIM_INFO: Dimension = (0, 0, 0, 0, 0, 1, 0)
DIM_OPS: Dimension = (0, 0, 0, 0, 0, 0, 1)

DIM_FREQUENCY: Dimension = (0, 0, -1, 0, 0, 0, 0)
DIM_FORCE: Dimension = (1, 1, -2, 0, 0, 0, 0)
DIM_PRESSURE: Dimension = (-1, 1, -2, 0, 0, 0, 0)
DIM_ENERGY: Dimension = (2, 1, -2, 0, 0, 0, 0)
DIM_POWER: Dimension = (2, 1, -3, 0, 0, 0, 0)
DIM_CHARGE: Dimension = (0, 0, 1, 1, 0, 0, 0)
DIM_VOLTAGE: Dimension = (2, 1, -3, -1, 0, 0, 0)
DIM_RESISTANCE: Dimension = (2, 1, -3, -2, 0, 0, 0)
DIM_CAPACITANCE: Dimension = (-2, -1, 4, 2, 0, 0, 0)
DIM_BANDWIDTH: Dimension = (0, 0, -1, 0, 0, 1, 0)
DIM_COMPUTE_RATE: Dimension = (0, 0, -1, 0, 0, 0, 1)

_NAMED_DIMENSIONS: dict[Dimension, str] = {
    DIM_DIMENSIONLESS: "dimensionless",
    DIM_LENGTH: "length",
    DIM_MASS: "mass",
    DIM_TIME: "time",
    DIM_CURRENT: "electric_current",
    DIM_TEMPERATURE: "temperature",
    DIM_INFO: "memory",
    DIM_OPS: "operations",
    DIM_FREQUENCY: "frequency",
    DIM_FORCE: "force",
    DIM_PRESSURE: "pressure",
    DIM_ENERGY: "energy",
    DIM_POWER: "power",
    DIM_CHARGE: "electric_charge",
    DIM_VOLTAGE: "voltage",
    DIM_RESISTANCE: "resistance",
    DIM_CAPACITANCE: "capacitance",
    DIM_BANDWIDTH: "bandwidth",
    DIM_COMPUTE_RATE: "compute",
}


@dataclass(frozen=True)
class UnitValue:
    """Normalized physical unit: ``factor`` relative to coherent SI/ISQ base + exact dimension."""

    factor: float
    dim: Dimension
    scale: str = "linear"  # linear | log_db | log_dbm


# Decimal SI prefixes (and uppercase K for KMAC/KB compatibility)
_SI_PREFIXES: dict[str, float] = {
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "µ": 1e-6,
    "μ": 1e-6,
    "m": 1e-3,
    "c": 1e-2,
    "d": 1e-1,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
}

# Binary IEC prefixes (applied to information / bit-rate units)
_IEC_PREFIXES: dict[str, float] = {
    "Ki": 1024.0,
    "Mi": float(1024**2),
    "Gi": float(1024**3),
    "Ti": float(1024**4),
}

# Atomic base and derived units: symbol -> (UnitValue, allow_si_prefix, allow_iec_prefix)
_ATOMIC_UNITS: dict[str, tuple[UnitValue, bool, bool]] = {
    # Time
    "s": (UnitValue(1.0, DIM_TIME), True, False),
    "sec": (UnitValue(1.0, DIM_TIME), False, False),
    "min": (UnitValue(60.0, DIM_TIME), False, False),
    "h": (UnitValue(3600.0, DIM_TIME), False, False),
    "hr": (UnitValue(3600.0, DIM_TIME), False, False),
    "day": (UnitValue(86400.0, DIM_TIME), False, False),
    # Length & Mass
    "m": (UnitValue(1.0, DIM_LENGTH), True, False),
    "g": (UnitValue(1e-3, DIM_MASS), True, False),
    # Electromagnetism
    "A": (UnitValue(1.0, DIM_CURRENT), True, False),
    "V": (UnitValue(1.0, DIM_VOLTAGE), True, False),
    "W": (UnitValue(1.0, DIM_POWER), True, False),
    "J": (UnitValue(1.0, DIM_ENERGY), True, False),
    "Wh": (UnitValue(3600.0, DIM_ENERGY), True, False),
    "C": (UnitValue(1.0, DIM_CHARGE), True, False),
    "Ah": (UnitValue(3600.0, DIM_CHARGE), True, False),
    "Ohm": (UnitValue(1.0, DIM_RESISTANCE), True, False),
    "ohm": (UnitValue(1.0, DIM_RESISTANCE), True, False),
    "Ω": (UnitValue(1.0, DIM_RESISTANCE), True, False),
    "F": (UnitValue(1.0, DIM_CAPACITANCE), True, False),
    # Frequency & Mechanics
    "Hz": (UnitValue(1.0, DIM_FREQUENCY), True, False),
    "N": (UnitValue(1.0, DIM_FORCE), True, False),
    "Pa": (UnitValue(1.0, DIM_PRESSURE), True, False),
    "K": (UnitValue(1.0, DIM_TEMPERATURE), False, False),
    # Information & Bandwidth
    "b": (UnitValue(1.0, DIM_INFO), True, True),
    "bit": (UnitValue(1.0, DIM_INFO), True, True),
    "B": (UnitValue(8.0, DIM_INFO), True, True),
    "byte": (UnitValue(8.0, DIM_INFO), True, True),
    "bps": (UnitValue(1.0, DIM_BANDWIDTH), True, True),
    "Bps": (UnitValue(8.0, DIM_BANDWIDTH), True, True),
    # Compute Operations
    "MAC": (UnitValue(1.0, DIM_OPS), True, False),
    "FLOP": (UnitValue(1.0, DIM_OPS), True, False),
    "OP": (UnitValue(1.0, DIM_OPS), True, False),
    "cycle": (UnitValue(1.0, DIM_OPS), True, False),
    "IPS": (UnitValue(1.0, DIM_COMPUTE_RATE), True, False),
    "OPS": (UnitValue(1.0, DIM_COMPUTE_RATE), True, False),
    "FLOPS": (UnitValue(1.0, DIM_COMPUTE_RATE), True, False),
    # Dimensionless & Logarithmic
    "%": (UnitValue(0.01, DIM_DIMENSIONLESS), False, False),
    "percent": (UnitValue(0.01, DIM_DIMENSIONLESS), False, False),
    "ppm": (UnitValue(1e-6, DIM_DIMENSIONLESS), False, False),
    "1": (UnitValue(1.0, DIM_DIMENSIONLESS), False, False),
    "dB": (UnitValue(1.0, DIM_DIMENSIONLESS, scale="log_db"), False, False),
    "dBm": (UnitValue(1.0, DIM_DIMENSIONLESS, scale="log_dbm"), False, False),
}

# Standard OMG KerML / SysML v2 library package roots (clean-room catalog)
STDLIB_ROOT_PACKAGES: frozenset[str] = frozenset(
    {
        "Base",
        "Links",
        "Occurrences",
        "Objects",
        "Performances",
        "Transfers",
        "ScalarValues",
        "DataFunctions",
        "ScalarFunctions",
        "NumericalFunctions",
        "ControlFunctions",
        "VectorValues",
        "Quantities",
        "MeasurementReferences",
        "ISQ",
        "ISQBase",
        "ISQSpaceTime",
        "ISQMechanics",
        "ISQElectromagnetism",
        "ISQThermodynamics",
        "ISQAcoustics",
        "ISQInformation",
        "SI",
        "SIPrefixes",
        "USCustomaryUnits",
        "Systems",
        "Parts",
        "Ports",
        "Items",
        "Actions",
        "States",
        "Requirements",
        "Constraints",
        "Calculations",
        "VerificationCases",
        "AnalysisCases",
        "UseCases",
        "Metadata",
        "ModelingMetadata",
        "Views",
        "KerML",
        "SysML",
    }
)

# Unqualified built-in / standard library scalar and common ISQ type names
STDLIB_UNQUALIFIED_TYPES: frozenset[str] = frozenset(
    {
        # ScalarValues
        "Real",
        "Integer",
        "Natural",
        "Positive",
        "Rational",
        "Complex",
        "Boolean",
        "String",
        "ScalarValue",
        "NumericalValue",
        # Base / Kernel
        "Anything",
        "DataValue",
        "Occurrence",
        "Object",
        "Performance",
        "Feature",
        # Common ISQ / Quantities types
        "QuantityValue",
        "ScalarQuantityValue",
        "DurationValue",
        "TimeValue",
        "LengthValue",
        "MassValue",
        "PowerValue",
        "EnergyValue",
        "FrequencyValue",
        "ElectricCurrentValue",
        "ElectricPotentialDifferenceValue",
        "VoltageValue",
        "ElectricChargeValue",
        "ResistanceValue",
        "CapacitanceValue",
        "ForceValue",
        "PressureValue",
        "TemperatureValue",
        "ThermodynamicTemperatureValue",
        "SoundPressureLevelValue",
        "StorageCapacityValue",
        "InformationValue",
        "BitRateValue",
        "DataRateValue",
        # Package names sometimes referenced directly
        "ISQ",
        "SI",
        "ScalarValues",
        "Quantities",
    }
)

_UNIT_TOKEN_RE = re.compile(
    r"\s*(?:(?P<op>[*/()^·⋅])|(?P<exp>-?\d+)|(?P<ident>(?:[A-Za-z_][A-Za-z0-9_]*::)*[A-Za-z_%µμΩ][A-Za-z0-9_%µμΩ]*))"
)


def is_standard_library_import(import_target: str) -> bool:
    """Return True if ``import_target`` references an OMG KerML / SysML v2 standard library package."""
    target = import_target.strip()
    if not target:
        return False
    root = target.split("::", 1)[0]
    return root in STDLIB_ROOT_PACKAGES


def is_standard_library_type(type_ref: str, imports: list[str] | None = None) -> bool:
    """Return True if ``type_ref`` is a recognized KerML / SysML v2 standard library type."""
    ref = type_ref.strip()
    if not ref:
        return False
    if ref in STDLIB_UNQUALIFIED_TYPES:
        return True
    if "::" in ref:
        root = ref.split("::", 1)[0]
        return root in STDLIB_ROOT_PACKAGES
    # If the user imported a stdlib wildcard (e.g. `ISQ::*`, `SI::*`, `Quantities::*`),
    # accept known unit symbols or `*Value` ISQ quantity types without swallowing arbitrary typos.
    if imports:
        has_si_import = any(
            imp.startswith(("SI::", "ISQ::", "Quantities::", "ScalarValues::")) for imp in imports
        )
        if has_si_import:
            if ref.endswith("Value") and len(ref) > 5 and ref[0].isupper():
                return True
            try:
                parse_unit(ref)
                return True
            except ValueError:
                pass
    return False


def _dim_add(a: Dimension, b: Dimension) -> Dimension:
    return (
        a[0] + b[0],
        a[1] + b[1],
        a[2] + b[2],
        a[3] + b[3],
        a[4] + b[4],
        a[5] + b[5],
        a[6] + b[6],
    )


def _dim_sub(a: Dimension, b: Dimension) -> Dimension:
    return (
        a[0] - b[0],
        a[1] - b[1],
        a[2] - b[2],
        a[3] - b[3],
        a[4] - b[4],
        a[5] - b[5],
        a[6] - b[6],
    )


def _dim_scale(a: Dimension, power: int) -> Dimension:
    return (
        a[0] * power,
        a[1] * power,
        a[2] * power,
        a[3] * power,
        a[4] * power,
        a[5] * power,
        a[6] * power,
    )


def _resolve_atomic_unit(raw_symbol: str) -> UnitValue:
    """Resolve one atomic unit symbol (with optional ``SI::`` / ``ISQ::`` prefix and SI/IEC metric prefix)."""
    sym = raw_symbol.strip()
    if "::" in sym:
        pkg, tail = sym.rsplit("::", 1)
        root_pkg = pkg.split("::", 1)[0]
        if root_pkg not in ("SI", "ISQ", "SIPrefixes", "Quantities"):
            raise ValueError(f"Unsupported unit namespace in '{raw_symbol}'")
        sym = tail

    if sym in _ATOMIC_UNITS:
        return _ATOMIC_UNITS[sym][0]

    # Try IEC binary prefixes first (2 chars: Ki, Mi, Gi, Ti)
    for pref, mult in _IEC_PREFIXES.items():
        if sym.startswith(pref):
            base = sym[len(pref) :]
            if base in _ATOMIC_UNITS and _ATOMIC_UNITS[base][2]:
                uv = _ATOMIC_UNITS[base][0]
                return UnitValue(uv.factor * mult, uv.dim, uv.scale)

    # Try SI decimal prefixes (1 char: p, n, u, µ, m, c, d, k, K, M, G, T)
    for pref, mult in _SI_PREFIXES.items():
        if sym.startswith(pref):
            base = sym[len(pref) :]
            if base in _ATOMIC_UNITS and _ATOMIC_UNITS[base][1]:
                uv = _ATOMIC_UNITS[base][0]
                return UnitValue(uv.factor * mult, uv.dim, uv.scale)

    raise ValueError(f"Unknown engineering unit '{raw_symbol}'")


def parse_unit(expr: str) -> UnitValue:
    """Parse a base, prefixed, or compound SI/ISQ unit expression (e.g. ``mW*h``, ``KiB/s``, ``mA*V``)."""
    cleaned = expr.strip()
    if not cleaned:
        raise ValueError("Empty unit expression")

    # Normalize Unicode superscripts and `**` into `^`
    cleaned = (
        cleaned.replace("**", "^")
        .replace("²", "^2")
        .replace("³", "^3")
        .replace("⁻¹", "^-1")
        .replace("⁻²", "^-2")
    )

    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(cleaned):
        m = _UNIT_TOKEN_RE.match(cleaned, pos)
        if not m:
            raise ValueError(f"Invalid syntax in unit expression '{expr}' near '{cleaned[pos:]}'")
        pos = m.end()
        if m.group("op") is not None:
            op = m.group("op")
            if op in ("·", "⋅"):
                op = "*"
            tokens.append(("OP", op))
        elif m.group("exp") is not None:
            tokens.append(("NUM", m.group("exp")))
        elif m.group("ident") is not None:
            tokens.append(("IDENT", m.group("ident")))

    if not tokens:
        raise ValueError(f"Empty unit expression '{expr}'")

    idx = 0

    def peek() -> tuple[str, str] | None:
        return tokens[idx] if idx < len(tokens) else None

    def consume() -> tuple[str, str]:
        nonlocal idx
        tok = tokens[idx]
        idx += 1
        return tok

    def parse_atom() -> UnitValue:
        tok = peek()
        if tok is None:
            raise ValueError(f"Unexpected end of unit expression '{expr}'")
        if tok == ("OP", "("):
            consume()
            val = parse_expr()
            if peek() != ("OP", ")"):
                raise ValueError(f"Unclosed '(' in unit expression '{expr}'")
            consume()
            return val
        if tok == ("NUM", "1"):
            consume()
            return UnitValue(1.0, DIM_DIMENSIONLESS)
        if tok[0] == "IDENT":
            consume()
            return _resolve_atomic_unit(tok[1])
        raise ValueError(f"Unexpected token '{tok[1]}' in unit expression '{expr}'")

    def parse_power() -> UnitValue:
        base = parse_atom()
        if peek() == ("OP", "^"):
            consume()
            exp_tok = peek()
            if exp_tok is None or exp_tok[0] != "NUM":
                raise ValueError(f"Expected integer exponent after '^' in unit expression '{expr}'")
            consume()
            exp = int(exp_tok[1])
            if base.scale != "linear":
                raise ValueError(f"Logarithmic unit '{expr}' cannot be raised to a power")
            return UnitValue(base.factor**exp, _dim_scale(base.dim, exp))
        return base

    def parse_expr() -> UnitValue:
        acc = parse_power()
        while True:
            tok = peek()
            if tok is not None and tok[0] == "OP" and tok[1] in ("*", "/"):
                op = consume()[1]
                rhs = parse_power()
                if acc.scale != "linear" or rhs.scale != "linear":
                    raise ValueError(f"Logarithmic unit cannot be combined in compound expression '{expr}'")
                if op == "*":
                    acc = UnitValue(acc.factor * rhs.factor, _dim_add(acc.dim, rhs.dim))
                else:
                    acc = UnitValue(acc.factor / rhs.factor, _dim_sub(acc.dim, rhs.dim))
            else:
                break
        return acc

    result = parse_expr()
    if idx != len(tokens):
        raise ValueError(f"Trailing tokens in unit expression '{expr}': '{tokens[idx][1]}'")
    return result


def dimension_name(dim: Dimension, scale: str = "linear") -> str:
    """Return a readable engineering dimension name for diagnostics."""
    if scale != "linear":
        return scale
    if dim in _NAMED_DIMENSIONS:
        return _NAMED_DIMENSIONS[dim]
    labels = ("L", "M", "T", "I", "Theta", "Info", "Ops")
    parts = [f"{lbl}^{p}" if p != 1 else lbl for lbl, p in zip(labels, dim) if p != 0]
    return "*".join(parts) or "dimensionless"


def unit_dimension(unit: str) -> str | None:
    """Return the canonical dimension name for ``unit``, or ``None`` if unrecognized."""
    try:
        uv = parse_unit(unit)
    except ValueError:
        return None
    return dimension_name(uv.dim, uv.scale)


def is_time_unit(unit: str) -> bool:
    """Return True if ``unit`` has pure physical time dimension ``T^1``."""
    try:
        uv = parse_unit(unit)
    except ValueError:
        return False
    return uv.scale == "linear" and uv.dim == DIM_TIME


def units_compatible(unit_a: str, unit_b: str) -> bool:
    """Return True if ``unit_a`` and ``unit_b`` share the exact same physical dimension and scale."""
    try:
        ua = parse_unit(unit_a)
        ub = parse_unit(unit_b)
    except ValueError:
        return False
    return ua.scale == ub.scale and ua.dim == ub.dim


def convert_unit(value: float, from_unit: str, to_unit: str) -> float:
    """Convert ``value`` between dimensionally compatible SI/ISQ units.

    Supports base, prefixed, and compound derived units (e.g. ``mW*h -> mWh``,
    ``W*s -> J``, ``KiB/s -> kbps``, ``mA*V -> mW``, ``MHz -> Hz``, ``s -> ms``)
    and raises ``ValueError`` for non-finite values, unknown units, or
    incompatible physical dimensions.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"Contribution value must be a finite number, got {value!r}")
    if from_unit.strip() == to_unit.strip():
        # Still validate that the unit itself is recognized if non-empty
        parse_unit(from_unit)
        return float(value)
    try:
        u_from = parse_unit(from_unit)
        u_to = parse_unit(to_unit)
    except ValueError as exc:
        raise ValueError(f"Unsupported engineering unit conversion: '{from_unit}' -> '{to_unit}' ({exc})") from exc
    if u_from.scale != u_to.scale or u_from.dim != u_to.dim:
        raise ValueError(
            f"Incompatible unit dimensions: '{from_unit}' ({dimension_name(u_from.dim, u_from.scale)}) "
            f"cannot convert to '{to_unit}' ({dimension_name(u_to.dim, u_to.scale)})"
        )
    return float(value) * (u_from.factor / u_to.factor)
