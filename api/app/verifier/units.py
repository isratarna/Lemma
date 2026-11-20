"""A deliberately small unit parser: enough for exam answers like ``9.81 m/s^2`` or ``5 kN``.

Every unit is a scale factor to SI plus a dimension vector. Offset units (°C, °F) are their
own dimensions, so they only compare with themselves; ``%`` is dimensionless with factor
0.01. Anything not in the table fails to parse, which callers treat as "this suffix is not
a unit".
"""

import math
import re
from dataclasses import dataclass

Dims = tuple[tuple[str, int], ...]


def _dims(**exps: int) -> Dims:
    return tuple(sorted((k, v) for k, v in exps.items() if v))


_LEN, _MASS, _TIME = _dims(m=1), _dims(kg=1), _dims(s=1)
_NONE: Dims = ()

# name -> (factor to SI, dims)
_BASE: dict[str, tuple[float, Dims]] = {
    "m": (1.0, _LEN),
    "g": (1e-3, _MASS),
    "s": (1.0, _TIME),
    "A": (1.0, _dims(A=1)),
    "K": (1.0, _dims(K=1)),
    "mol": (1.0, _dims(mol=1)),
    "Hz": (1.0, _dims(s=-1)),
    "N": (1.0, _dims(kg=1, m=1, s=-2)),
    "J": (1.0, _dims(kg=1, m=2, s=-2)),
    "W": (1.0, _dims(kg=1, m=2, s=-3)),
    "Pa": (1.0, _dims(kg=1, m=-1, s=-2)),
    "V": (1.0, _dims(kg=1, m=2, s=-3, A=-1)),
    "C": (1.0, _dims(s=1, A=1)),
    "Ω": (1.0, _dims(kg=1, m=2, s=-3, A=-2)),
    "ohm": (1.0, _dims(kg=1, m=2, s=-3, A=-2)),
    "F": (1.0, _dims(kg=-1, m=-2, s=4, A=2)),
    "T": (1.0, _dims(kg=1, s=-2, A=-1)),
    "L": (1e-3, _dims(m=3)),
    "l": (1e-3, _dims(m=3)),
    "eV": (1.602176634e-19, _dims(kg=1, m=2, s=-2)),
}
# Units that take SI prefixes.
_PREFIXABLE = set(_BASE) - {"K"}
_PREFIXES = {
    "T": 1e12,
    "G": 1e9,
    "M": 1e6,
    "k": 1e3,
    "h": 1e2,
    "d": 1e-1,
    "c": 1e-2,
    "m": 1e-3,
    "u": 1e-6,
    "μ": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
}
_EXTRA: dict[str, tuple[float, Dims]] = {
    "kg": (1.0, _MASS),
    "tonne": (1e3, _MASS),
    "min": (60.0, _TIME),
    "h": (3600.0, _TIME),
    "hr": (3600.0, _TIME),
    "hrs": (3600.0, _TIME),
    "hour": (3600.0, _TIME),
    "hours": (3600.0, _TIME),
    "day": (86400.0, _TIME),
    "days": (86400.0, _TIME),
    "sec": (1.0, _TIME),
    "secs": (1.0, _TIME),
    "seconds": (1.0, _TIME),
    "minutes": (60.0, _TIME),
    "mph": (0.44704, _dims(m=1, s=-1)),
    "kWh": (3.6e6, _dims(kg=1, m=2, s=-2)),
    "cal": (4.184, _dims(kg=1, m=2, s=-2)),
    "kcal": (4184.0, _dims(kg=1, m=2, s=-2)),
    "bar": (1e5, _dims(kg=1, m=-1, s=-2)),
    "atm": (101325.0, _dims(kg=1, m=-1, s=-2)),
    "rad": (1.0, _NONE),
    "deg": (math.pi / 180, _NONE),
    "°": (math.pi / 180, _NONE),
    "%": (0.01, _NONE),
    "‰": (0.001, _NONE),
    "°C": (1.0, _dims(degC=1)),
    "degC": (1.0, _dims(degC=1)),
    "°F": (1.0, _dims(degF=1)),
    "degF": (1.0, _dims(degF=1)),
    "$": (1.0, _dims(USD=1)),
    "USD": (1.0, _dims(USD=1)),
    "£": (1.0, _dims(GBP=1)),
    "GBP": (1.0, _dims(GBP=1)),
    "€": (1.0, _dims(EUR=1)),
    "EUR": (1.0, _dims(EUR=1)),
}

_TOKEN = re.compile(r"\s*(?:(?P<name>[A-Za-zΩμ°%‰$£€]+)|(?P<op>[*/^()])|(?P<num>[+-]?\d+))")


@dataclass(frozen=True)
class Unit:
    text: str
    factor: float
    dims: Dims

    @property
    def dimensionless(self) -> bool:
        return not self.dims

    def __str__(self) -> str:
        return self.text


class UnitParseError(ValueError):
    pass


def _lookup(name: str) -> tuple[float, Dims]:
    if name in _EXTRA:
        return _EXTRA[name]
    if name in _BASE:
        return _BASE[name]
    if len(name) > 1 and name[0] in _PREFIXES and name[1:] in _PREFIXABLE:
        factor, dims = _BASE[name[1:]]
        return factor * _PREFIXES[name[0]], dims
    raise UnitParseError(f"unknown unit {name!r}")


def _combine(a: dict[str, int], dims: Dims, power: int) -> None:
    for k, v in dims:
        a[k] = a.get(k, 0) + v * power


def _read_power(tokens: list[tuple[str, str]], i: int) -> tuple[int, int]:
    if i < len(tokens) and tokens[i] == ("op", "^"):
        if i + 1 >= len(tokens) or tokens[i + 1][0] != "num":
            raise UnitParseError("bad exponent")
        return int(tokens[i + 1][1]), i + 2
    if i < len(tokens) and tokens[i][0] == "num":  # "m2", "s-1"
        return int(tokens[i][1]), i + 1
    return 1, i


def _parse_seq(tokens: list[tuple[str, str]], i: int) -> tuple[float, dict[str, int], int]:
    """Parse a product/quotient of units starting at ``tokens[i]``, stopping at ``)``."""
    factor, dims, denominator = 1.0, {}, False
    while i < len(tokens):
        kind, val = tokens[i]
        if kind == "op" and val == ")":
            break
        if kind == "op" and val == "/":
            denominator, i = True, i + 1
            continue
        if kind == "op" and val == "*":
            i += 1
            continue
        if kind == "op" and val == "(":
            f, inner, i = _parse_seq(tokens, i + 1)
            if i >= len(tokens) or tokens[i] != ("op", ")"):
                raise UnitParseError("unbalanced parentheses")
            i += 1
            d: Dims = tuple(inner.items())
        elif kind == "name":
            f, d = _lookup(val)
            i += 1
        else:
            raise UnitParseError(f"unexpected {val!r} in unit")
        power, i = _read_power(tokens, i)
        if denominator:
            power = -power
        factor *= f**power
        _combine(dims, d, power)
    return factor, dims, i


def parse_unit(text: str) -> Unit:
    """Parse ``m/s^2``, ``kg m s^-2``, ``J/(mol K)``, ``km/h``, ``%`` ... into a :class:`Unit`.

    Everything after a ``/`` up to the next ``/`` is in the denominator, so ``J/mol K`` means
    J/(mol K) as it is usually written.
    """
    raw = text.strip()
    if not raw or len(raw) > 40:
        raise UnitParseError("empty or overlong unit")
    s = raw.replace("·", "*").replace("⋅", "*").replace("**", "^").replace("µ", "μ")
    s = s.replace("° C", "°C").replace("° F", "°F")
    s = re.sub(r"\^\s*\(\s*([+-]?\d+)\s*\)", r"^\1", s)  # "s^(-2)" from LaTeX "s^{-2}"
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(s):
        if s[pos:].strip() == "":
            break
        m = _TOKEN.match(s, pos)
        if not m or m.end() == pos:
            raise UnitParseError(f"bad unit syntax in {raw!r}")
        kind = m.lastgroup or ""
        tokens.append((kind, m.group(kind)))
        pos = m.end()

    if not any(k == "name" for k, _ in tokens):
        raise UnitParseError("no unit name")
    if (tokens[-1][0] == "op" and tokens[-1][1] != ")") or tokens[0][1] in {"/", "*", "^"}:
        raise UnitParseError(f"dangling operator in {raw!r}")
    factor, dims, i = _parse_seq(tokens, 0)
    if i != len(tokens):
        raise UnitParseError(f"unbalanced parentheses in {raw!r}")
    clean = tuple(sorted((k, v) for k, v in dims.items() if v))
    return Unit(text=raw, factor=factor, dims=clean)


def dims_str(dims: Dims) -> str:
    return " ".join(f"{k}^{v}" if v != 1 else k for k, v in dims) or "dimensionless"
