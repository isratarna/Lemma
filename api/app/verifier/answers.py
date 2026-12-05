# ruff: noqa: RUF001 - unicode maths symbols are intentional
"""Parse free-form answers and compare them with computed values.

This is where most real bugs hide, so it is its own module with its own tests. It turns
strings such as ``"0.25"``, ``"1/4"``, ``"25%"``, ``"2.5e-1"``, ``"≈0.250"``,
``"\\frac{1}{4}"``, ``"1 - (5/6)^4"``, ``"0.518 (to 3 dp)"``, ``"9.81 m/s^2"`` or
``"(a) 0.3 (b) 0.7"`` into a structured :data:`Answer`, and compares two answers with a
configurable tolerance.

Safety: answers come from students and from LLMs, so they are never ``eval``-ed as Python.
The text is normalised, then checked against a strict whitelist (digits, operators, a fixed
set of function/constant names and single-letter variables) before it reaches sympy's
parser, which runs with empty builtins and ``evaluate=False``. Numbers are then evaluated
with a small float/complex evaluator, so ``9^9^9^9`` overflows to ``inf`` instantly instead
of asking sympy for a 370-million-digit integer.

Rounding: a decimal written with at least two significant figures (``0.518``, ``0.33``,
``52%``), an approximate answer (``≈0.3``) or an explicit ``to 3 dp`` / ``3 s.f.``
qualifier is allowed to differ from the reference by half a unit in its last place. A
one-significant-figure decimal (``0.5``) or an integer with no qualifier must match within
the relative tolerance.
"""

import cmath
import contextlib
import itertools
import math
import random
import re
from dataclasses import dataclass, field
from typing import Any

import sympy as sp
from pydantic import BaseModel
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_application,
    implicit_multiplication,
    parse_expr,
    standard_transformations,
)

from app.verifier.units import Unit, UnitParseError, dims_str, parse_unit

MAX_ANSWER_CHARS = 1000
MAX_EXPR_CHARS = 300


class AnswerParseError(ValueError):
    """The text is not a numeric/symbolic answer we can compare."""


# --------------------------------------------------------------------------------------
# Answer types
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Quantity:
    """One numeric or symbolic value, optionally with a unit, as written."""

    text: str
    expr: sp.Expr
    unit: Unit | None = None
    approx: bool = False
    #: Half a unit in the last stated place (in the written units), or None if exact.
    rounding: float | None = None

    @property
    def free_symbols(self) -> frozenset[str]:
        return frozenset(str(s) for s in self.expr.free_symbols)

    def value(self, env: dict[str, complex] | None = None) -> complex:
        """Numeric value in the written units (``25%`` -> 25)."""
        return evaluate(self.expr, env or {})


@dataclass(frozen=True)
class AnswerList:
    """Several values with no labels, e.g. the roots ``x = 2 or x = 3``."""

    items: tuple["Answer", ...]
    text: str = ""


@dataclass(frozen=True)
class AnswerParts:
    """Labelled sub-answers, e.g. ``(a) 0.3 (b) 0.7`` -> {"a": ..., "b": ...}."""

    parts: tuple[tuple[str, "Answer"], ...]
    text: str = ""

    def as_dict(self) -> dict[str, "Answer"]:
        return dict(self.parts)


Answer = Quantity | AnswerList | AnswerParts


# --------------------------------------------------------------------------------------
# Normalisation (unicode + LaTeX -> plain text)
# --------------------------------------------------------------------------------------

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
_SUPERSCRIPT_RUN = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+")
_VULGAR = {
    "½": "(1/2)",
    "⅓": "(1/3)",
    "⅔": "(2/3)",
    "¼": "(1/4)",
    "¾": "(3/4)",
    "⅕": "(1/5)",
    "⅙": "(1/6)",
    "⅛": "(1/8)",
}
_CHAR_MAP = {
    "−": "-",
    "–": "-",
    "—": "-",
    "×": "*",
    "✕": "*",
    "·": "*",
    "⋅": "*",
    "∙": "*",
    "÷": "/",
    "π": "pi",
    "∞": "oo",
    "≃": "≈",
    "≅": "≈",
    "µ": "μ",
    " ": " ",
    " ": " ",
    " ": " ",
    "’": "'",
}

_LATEX_SIMPLE = {
    r"\cdot": "*",
    r"\times": "*",
    r"\div": "/",
    r"\pi": "pi",
    r"\infty": "oo",
    r"\approx": "≈",
    r"\simeq": "≈",
    r"\sim": "~",
    r"\left": "",
    r"\right": "",
    r"\,": " ",
    r"\;": " ",
    r"\:": " ",
    r"\!": "",
    r"\quad": " ",
    r"\qquad": " ",
    r"\%": "%",
    r"\degree": "°",
    r"\circ": "°",
    r"\ln": "ln",
    r"\log": "log",
    r"\exp": "exp",
    r"\sin": "sin",
    r"\cos": "cos",
    r"\tan": "tan",
    r"\arcsin": "asin",
    r"\arccos": "acos",
    r"\arctan": "atan",
    r"\sinh": "sinh",
    r"\cosh": "cosh",
    r"\tanh": "tanh",
    r"\Omega": "Ω",
    r"\mu": "μ",
    r"\theta": "theta",
    r"\alpha": "alpha",
    r"\beta": "beta",
    r"\gamma": "gamma",
    r"\delta": "delta",
    r"\lambda": "lambda",
    r"\sigma": "sigma",
    r"\omega": "omega",
    r"\phi": "phi",
    r"\varphi": "phi",
    r"\rho": "rho",
    r"\tau": "tau",
    r"\epsilon": "epsilon",
    r"\varepsilon": "epsilon",
    r"\displaystyle": "",
}


def _brace_arg(s: str, i: int) -> tuple[str, int]:
    """Return the ``{...}`` group starting at ``s[i]`` (or a single char) and the end index."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        raise AnswerParseError("missing LaTeX argument")
    if s[i] != "{":
        return s[i], i + 1
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
    raise AnswerParseError("unbalanced braces")


def _latex_to_plain(s: str) -> str:
    s = s.replace("$", " ") if s.count("$") >= 2 else s
    for a, b in ((r"\(", " "), (r"\)", " "), (r"\[", " "), (r"\]", " ")):
        s = s.replace(a, b)
    out: list[str] = []
    i = 0
    while i < len(s):
        if s[i] != "\\":
            out.append(s[i])
            i += 1
            continue
        m = re.match(r"\\([A-Za-z]+|.)", s[i:])
        if not m:
            raise AnswerParseError("dangling backslash")
        cmd = "\\" + m.group(1)
        j = i + len(m.group(0))
        if cmd in {r"\frac", r"\dfrac", r"\tfrac"}:
            num, j = _brace_arg(s, j)
            den, j = _brace_arg(s, j)
            out.append(f"(({_latex_to_plain(num)})/({_latex_to_plain(den)}))")
        elif cmd == r"\binom":
            n, j = _brace_arg(s, j)
            k, j = _brace_arg(s, j)
            out.append(f"binomial({_latex_to_plain(n)},{_latex_to_plain(k)})")
        elif cmd == r"\sqrt":
            index = None
            if j < len(s) and s[j] == "[":
                close = s.find("]", j)
                if close < 0:
                    raise AnswerParseError("unbalanced [")
                index, j = s[j + 1 : close], close + 1
            arg, j = _brace_arg(s, j)
            inner = _latex_to_plain(arg)
            out.append(f"(({inner})^(1/({index})))" if index else f"sqrt({inner})")
        elif cmd in {r"\boxed", r"\text", r"\mathrm", r"\textrm", r"\operatorname", r"\mathbf"}:
            arg, j = _brace_arg(s, j)
            out.append(f" {_latex_to_plain(arg)} ")
        elif cmd in _LATEX_SIMPLE:
            out.append(f" {_LATEX_SIMPLE[cmd]} " if cmd[1:].isalpha() else _LATEX_SIMPLE[cmd])
        else:
            raise AnswerParseError(f"unsupported LaTeX command {cmd}")
        i = j
    return "".join(out)


def normalize(text: str) -> str:
    """Unicode + LaTeX normalisation; the result is plain ASCII-ish maths."""
    s = text.strip()
    for a, b in _CHAR_MAP.items():
        s = s.replace(a, b)
    for a, b in _VULGAR.items():
        s = s.replace(a, b)
    s = re.sub(r"√\s*(\d+(?:\.\d+)?|[A-Za-z])", r"sqrt(\1)", s)
    s = s.replace("√", "sqrt")
    s = _SUPERSCRIPT_RUN.sub(lambda m: "^" + m.group(0).translate(_SUPERSCRIPTS), s)
    if "\\" in s or "$" in s:
        s = _latex_to_plain(s)
    # Superscript / subscript groups (also outside LaTeX, e.g. "e^{-2}").
    s = re.sub(r"\^\s*\{([^{}]*)\}", r"^(\1)", s)
    s = re.sub(r"_\s*\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"([A-Za-z])_([A-Za-z0-9])", r"\1\2", s)
    s = s.replace("{", "(").replace("}", ")").replace("**", "^")
    # "^ ( 2 )" from LaTeX/superscripts: tidy spaces so later regexes see the number.
    s = re.sub(r"\s+", " ", s).strip()
    return s


# --------------------------------------------------------------------------------------
# Safe expression parsing
# --------------------------------------------------------------------------------------


class _fact(sp.Function):
    pass


class _binom(sp.Function):
    pass


class _log10(sp.Function):
    pass


_FUNCS: dict[str, Any] = {
    "sqrt": sp.sqrt,
    "cbrt": sp.cbrt,
    "exp": sp.exp,
    "log": sp.log,
    "ln": sp.log,
    "lg": _log10,
    "log10": _log10,
    "sin": sp.sin,
    "cos": sp.cos,
    "tan": sp.tan,
    "sec": sp.sec,
    "csc": sp.csc,
    "cot": sp.cot,
    "asin": sp.asin,
    "acos": sp.acos,
    "atan": sp.atan,
    "arcsin": sp.asin,
    "arccos": sp.acos,
    "arctan": sp.atan,
    "sinh": sp.sinh,
    "cosh": sp.cosh,
    "tanh": sp.tanh,
    "abs": sp.Abs,
    "Abs": sp.Abs,
    "floor": sp.floor,
    "ceil": sp.ceiling,
    "ceiling": sp.ceiling,
    "factorial": _fact,
    "binomial": _binom,
    "nCr": _binom,
    "choose": _binom,
}
_CONSTS: dict[str, Any] = {
    "pi": sp.pi,
    "e": sp.E,
    "i": sp.I,
    "oo": sp.oo,
    "inf": sp.oo,
    "infinity": sp.oo,
}
_GREEK = {
    "alpha",
    "beta",
    "gamma",
    "delta",
    "epsilon",
    "theta",
    "lambda",
    "lam",
    "mu",
    "nu",
    "sigma",
    "tau",
    "phi",
    "omega",
    "rho",
    "kappa",
}
_ALLOWED_CHARS = re.compile(r"^[0-9A-Za-z\s+\-*/^().,!]*$")
_IDENT = re.compile(r"[A-Za-z]+[0-9]*")
_TRANSFORMS = (
    *standard_transformations,
    implicit_multiplication,
    implicit_application,
    convert_xor,
)
_GLOBALS: dict[str, Any] = {
    "__builtins__": {},
    "Integer": sp.Integer,
    "Float": sp.Float,
    "Rational": sp.Rational,
    "Symbol": sp.Symbol,
    "Add": sp.Add,
    "Mul": sp.Mul,
    "Pow": sp.Pow,
    **_FUNCS,
}


def parse_expression(text: str) -> sp.Expr:  # noqa: PLR0912
    """Parse a whitelisted maths expression into an unevaluated sympy expression."""
    s = text.strip()
    if not s:
        raise AnswerParseError("empty expression")
    if len(s) > MAX_EXPR_CHARS:
        raise AnswerParseError("expression too long")
    if not _ALLOWED_CHARS.match(s):
        raise AnswerParseError(f"unsupported characters in {text!r}")
    if re.search(r"\.\s*[A-Za-z]", s):
        raise AnswerParseError("attribute access is not allowed")
    if re.search(r"[\d.]\s+[\d.]", s):
        raise AnswerParseError("two numbers separated by a space are ambiguous")
    local: dict[str, Any] = {}
    for name in set(_IDENT.findall(s)):
        if name in _FUNCS:
            continue
        if name in _CONSTS:
            local[name] = _CONSTS[name]
        elif re.fullmatch(r"[A-Za-z][0-9]*", name) or name in _GREEK:
            local[name] = sp.Symbol("lam" if name == "lambda" else name)
        else:
            raise AnswerParseError(f"unknown name {name!r}")
    s = re.sub(r"\blambda\b", "lam", s)
    if "lambda" in local:
        local["lam"] = local.pop("lambda")
    try:
        expr = parse_expr(
            s,
            local_dict=local,
            global_dict=dict(_GLOBALS),
            transformations=_TRANSFORMS,
            evaluate=False,
        )
    except Exception as exc:  # sympy raises SyntaxError, TypeError, TokenError, ...
        raise AnswerParseError(f"cannot parse {text!r}: {type(exc).__name__}") from exc
    if not isinstance(expr, sp.Expr):
        raise AnswerParseError(f"{text!r} is not a single expression")
    return expr


# --------------------------------------------------------------------------------------
# Safe numeric evaluation
# --------------------------------------------------------------------------------------


class _EvalError(AnswerParseError):
    pass


_INF = complex(math.inf, 0)
_CMATH = {
    sp.exp: cmath.exp,
    sp.log: cmath.log,
    sp.sin: cmath.sin,
    sp.cos: cmath.cos,
    sp.tan: cmath.tan,
    sp.asin: cmath.asin,
    sp.acos: cmath.acos,
    sp.atan: cmath.atan,
    sp.sinh: cmath.sinh,
    sp.cosh: cmath.cosh,
    sp.tanh: cmath.tanh,
    _log10: cmath.log10,
}


def _real(z: complex) -> float:
    if abs(z.imag) > 1e-12 * max(1.0, abs(z.real)):
        raise _EvalError("expected a real argument")
    return z.real


def _gamma(x: float) -> float:
    try:
        return math.gamma(x)
    except OverflowError:
        return math.inf


def _pow(b: complex, e: complex) -> complex:
    try:
        if b.imag == 0 and e.imag == 0:
            br, er = b.real, e.real
            if br >= 0 or float(er).is_integer():
                if br == 0 and er < 0:
                    raise _EvalError("division by zero")
                return complex(math.pow(br, er))
        if b == 0:
            if e.real > 0:
                return 0j
            raise _EvalError("division by zero")
        return b**e
    except OverflowError:
        return _INF
    except ZeroDivisionError as exc:
        raise _EvalError("division by zero") from exc


def evaluate(expr: sp.Basic, env: dict[str, complex]) -> complex:  # noqa: PLR0912
    """Evaluate an (unevaluated) sympy tree with floats; never does big exact arithmetic."""
    if expr.is_Symbol:
        name = str(expr)
        if name not in env:
            raise _EvalError(f"free symbol {name}")
        return complex(env[name])
    if expr.is_Number:
        if expr is sp.nan:
            return complex(math.nan, 0)
        if expr in (sp.oo, sp.zoo):
            return _INF
        if expr is sp.S.NegativeInfinity:
            return complex(-math.inf, 0)
        try:
            if expr.is_Integer:
                return complex(float(int(expr)))
            if expr.is_Rational:
                return complex(int(expr.p) / int(expr.q))
            return complex(float(expr))
        except OverflowError:
            return _INF if expr > 0 else -_INF
    if expr is sp.pi:
        return complex(math.pi)
    if expr is sp.E:
        return complex(math.e)
    if expr is sp.I:
        return 1j
    args = [evaluate(a, env) for a in expr.args]
    if expr.is_Add:
        return sum(args, 0j)
    if expr.is_Mul:
        out = 1 + 0j
        for a in args:
            out *= a
        return out
    if expr.is_Pow:
        if len(args) != 2:
            raise _EvalError("power expects 2 arguments")
        return _pow(args[0], args[1])
    func = expr.func
    try:
        if func in _CMATH:
            if func is sp.log and len(args) == 2:
                return cmath.log(args[0]) / cmath.log(args[1])
            if len(args) != 1:
                raise _EvalError(f"{func} expects 1 argument")
            return _CMATH[func](args[0])
        if func in (sp.Abs, sp.floor, sp.ceiling, sp.sec, sp.csc, sp.cot, _fact):
            if len(args) != 1:
                raise _EvalError(f"{func} expects 1 argument")
            if func is sp.Abs:
                return complex(abs(args[0]))
            if func is sp.floor:
                return complex(math.floor(_real(args[0])))
            if func is sp.ceiling:
                return complex(math.ceil(_real(args[0])))
            if func is _fact:
                return complex(_gamma(_real(args[0]) + 1))
            base = {sp.sec: cmath.cos, sp.csc: cmath.sin, sp.cot: cmath.tan}[func](args[0])
            return 1 / base
        if func is _binom:
            if len(args) != 2:
                raise _EvalError("binomial expects 2 arguments")
            n, k = _real(args[0]), _real(args[1])
            if n.is_integer() and k.is_integer() and 0 <= n <= 1000:
                return complex(math.comb(int(n), int(k)) if 0 <= k <= n else 0)
            return complex(_gamma(n + 1) / (_gamma(k + 1) * _gamma(n - k + 1)))
    except (OverflowError, ValueError, ZeroDivisionError) as exc:
        if isinstance(exc, OverflowError):
            return _INF
        raise _EvalError(str(exc)) from exc
    raise _EvalError(f"cannot evaluate {func}")


# --------------------------------------------------------------------------------------
# Parsing answers
# --------------------------------------------------------------------------------------

_DP_STRICT = re.compile(
    r"[\(\[,;]?\s*(?:\(?\s*(?:correct\s+)?(?:to\s+)?)(\d+)\s*"
    r"(?:d\.\s*p\.?|dp|decimal\s+places?)\s*\)?[\)\]]?",
    re.IGNORECASE,
)
_SF = re.compile(
    r"[\(\[,;]?\s*(?:\(?\s*(?:correct\s+)?(?:to\s+)?)(\d+)\s*"
    r"(?:s\.\s*f\.?|sf|sig\.?\s*figs?\.?|significant\s+figures?)\s*\)?[\)\]]?",
    re.IGNORECASE,
)
_APPROX_WORDS = re.compile(
    r"^(?:approx(?:imately|\.)?|about|around|roughly|circa|ca\.)\s+", re.IGNORECASE
)
_LEADING_WORDS = re.compile(
    r"^(?:(?:the\s+)?(?:final\s+)?(?:answer|ans|result|solution)(?:\s+is)?\s*[:=]?\s*)",
    re.IGNORECASE,
)
_TRAILING_NOTE = re.compile(
    r"\s*\((?:approx\.?|approximately|exact|exactly|rounded|to \w+ places)\)\s*$", re.IGNORECASE
)
_NUMBER_LITERAL = re.compile(r"^[+-]?(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$")
_SCI_TIMES = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*\*\s*10\s*\^\s*\(?\s*([+-]?\d+)\s*\)?$")
_MIXED = re.compile(r"^([+-]?)(\d+)\s+(\d+)\s*/\s*(\d+)$")
_THOUSANDS = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+)(?![\d,])")
_UNIT_START = re.compile(r"[A-Za-zΩμ°%‰$£€]")
_CURRENCY_PREFIX = re.compile(r"^([$£€])\s*(.+)$")
_PART_LABEL = re.compile(
    r"(?:^|(?<=[\s,;.]))(?:part\s*)?\(?\s*([a-h]|i{1,3}|iv|vi{0,3}|ix|x)\s*\)\s*[:.]?\s*"
    r"|(?:^|(?<=[\s,;]))(?:part\s*)?([a-h])\s*:\s*",
    re.IGNORECASE,
)


def _digits_info(mantissa: str) -> tuple[int, int]:
    """Return (significant figures, decimals) of a plain decimal literal like ``0.0250``."""
    m = mantissa.lstrip("+-")
    int_part, _, frac = m.partition(".")
    digits = (int_part + frac).lstrip("0")
    sig = len(digits) if digits else 1
    return sig, len(frac)


def _literal_rounding(num_text: str, *, approx: bool, has_unit: bool) -> float | None:
    """Half a unit in the last place, for values that are evidently rounded.

    Decimals with >= 2 significant figures, integers with a unit and >= 2 significant
    figures (``52%``, ``18 m/s``), and anything marked approximate. Bare integers and
    one-significant-figure decimals are taken as exact.
    """
    t = num_text.replace(" ", "")
    m = _SCI_TIMES.match(t)
    if m:
        mantissa, exp = m.group(1), int(m.group(2))
        has_point = True
    else:
        m2 = _NUMBER_LITERAL.match(t)
        if not m2:
            return None
        mantissa, _, exp_s = t.partition("e") if "e" in t else t.partition("E")
        exp = int(exp_s) if exp_s else 0
        has_point = "." in mantissa or bool(exp_s)
    sig, decimals = _digits_info(mantissa)
    if has_point:
        if sig < 2 and not approx:
            return None
        return 0.5 * 10.0 ** (exp - decimals)
    if not approx:
        # "52%", "18 m/s": rounded to the units place. Bare integers are exact.
        return 0.5 * 10.0**exp if has_unit and sig >= 2 else None
    # "≈1200": rounded at the last non-zero digit.
    digits = mantissa.lstrip("+-")
    trailing = len(digits) - len(digits.rstrip("0")) if digits.strip("0") else 0
    return 0.5 * 10.0 ** (trailing + exp)


def _split_top(s: str, seps: tuple[str, ...]) -> list[str]:
    """Split on separators that are not inside brackets."""
    return _split_top_seps(s, seps)[0]


def _split_top_seps(s: str, seps: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """Like :func:`_split_top`, also returning the separators found (in order)."""
    out: list[str] = []
    found: list[str] = []
    cur: list[str] = []
    depth, i = 0, 0
    while i < len(s):
        ch = s[i]
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if depth == 0:
            hit = next((sep for sep in seps if s.startswith(sep, i)), None)
            if hit is not None:
                out.append("".join(cur))
                found.append(hit)
                cur = []
                i += len(hit)
                continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out, found


def split_parts(text: str) -> dict[str, str] | None:
    """Split ``(a) 0.3 (b) 0.7`` / ``a) 0.3, b) 0.7`` / ``(i) .. (ii) ..`` into parts."""
    matches = list(_PART_LABEL.finditer(text))
    if not matches or matches[0].start() != 0:
        return None
    parts: dict[str, str] = {}
    for k, m in enumerate(matches):
        label = (m.group(1) or m.group(2)).lower()
        end = matches[k + 1].start() if k + 1 < len(matches) else len(text)
        body = text[m.end() : end].strip().rstrip(",;").strip()
        if label in parts or not body:
            return None
        parts[label] = body
    return parts


def _strip_qualifiers(s: str) -> tuple[str, bool, int | None, int | None]:
    approx, dp, sf = False, None, None
    m = _SF.search(s)
    if m and m.end() == len(s):
        sf, s = int(m.group(1)), s[: m.start()].strip()
    m = _DP_STRICT.search(s)
    if m and m.end() == len(s):
        dp, s = int(m.group(1)), s[: m.start()].strip()
    note = _TRAILING_NOTE.search(s)
    if note is not None:
        approx = approx or "approx" in note.group(0).lower() or "round" in note.group(0).lower()
        s = s[: note.start()].strip()
    return s, approx, dp, sf


def _split_unit(s: str) -> tuple[str, Unit | None]:
    """Split ``"9.81 m/s^2"`` into ``("9.81", m/s^2)``; the head must be a pure number."""
    m = _CURRENCY_PREFIX.match(s)
    if m:
        return m.group(2).strip(), parse_unit(m.group(1))
    for um in _UNIT_START.finditer(s):
        head = s[: um.start()].rstrip()
        if not head:
            continue
        try:
            unit = parse_unit(s[um.start() :])
            expr = parse_expression(head)
        except (UnitParseError, AnswerParseError):
            continue
        if not expr.free_symbols:
            return head, unit
    return s, None


def parse_quantity(text: str) -> Quantity:
    """Parse one value (no parts / lists)."""
    s = text.strip().rstrip(".").strip()
    s, approx, dp, sf = _strip_qualifiers(s)
    s = _LEADING_WORDS.sub("", s).strip()
    m = _APPROX_WORDS.match(s)
    if m:
        approx, s = True, s[m.end() :].strip()

    # "P(X=2) = 1 - (5/6)^4 ≈ 0.518": keep the last segment; ≈/~ before it marks approx.
    segments, seps = _split_top_seps(s, ("≈", "=", "~"))
    if len(segments) > 1:
        last = len(segments) - 1
        while last > 0 and not segments[last].strip():
            last -= 1
        approx = approx or (last > 0 and seps[last - 1] in {"≈", "~"})
        s = segments[last].strip()
        m = _APPROX_WORDS.match(s)
        if m:
            approx, s = True, s[m.end() :].strip()
    if not s:
        raise AnswerParseError(f"no value in {text!r}")

    s, unit = _split_unit(s)
    num_text = re.sub(r"(\d)\s*[xX]\s*10\s*\^", r"\1*10^", s)
    m = _MIXED.match(num_text)
    expr_text = f"{m[1]}({m[2]} + {m[3]}/{m[4]})" if m else num_text
    expr = parse_expression(expr_text)

    rounding: float | None = None
    if not expr.free_symbols:
        v = evaluate(expr, {})
        mag = abs(v)
        if dp is not None:
            rounding = 0.5 * 10.0**-dp
        elif sf is not None and mag > 0 and math.isfinite(mag):
            rounding = 0.5 * 10.0 ** (math.floor(math.log10(mag)) - sf + 1)
        else:
            rounding = _literal_rounding(num_text, approx=approx, has_unit=unit is not None)
        if dp is not None or sf is not None:
            approx = True
    return Quantity(text=text.strip(), expr=expr, unit=unit, approx=approx, rounding=rounding)


def parse_answer(text: str) -> Answer:
    """Parse a whole answer: labelled parts, a list of values, or one value."""
    if not isinstance(text, str) or not text.strip():
        raise AnswerParseError("empty answer")
    if len(text) > MAX_ANSWER_CHARS:
        raise AnswerParseError("answer too long")
    s = normalize(text)
    parts = split_parts(s)
    if parts:
        return AnswerParts(
            parts=tuple((k, _parse_unlabelled(v)) for k, v in parts.items()), text=text
        )
    return _parse_unlabelled(s, original=text)


def _parse_unlabelled(s: str, original: str | None = None) -> Answer:
    s = _THOUSANDS.sub(lambda m: m.group(1).replace(",", ""), s.strip())
    # A trailing "(to 3 dp)" applies to every value in a list.
    stripped, _, dp, sf = _strip_qualifiers(s)
    qualifier = ""
    if (dp is not None or sf is not None) and stripped != s:
        qualifier = f" ({dp} dp)" if dp is not None else f" ({sf} sf)"
        s = stripped
    inner = s
    if len(s) >= 2 and s[0] in "([" and s[-1] in ")]" and _matching_close(s) == len(s) - 1:
        inner = s[1:-1]
    items = [x.strip() for x in _split_top(inner, (",", ";", " or ", " and ")) if x.strip()]
    if len(items) > 1:
        return AnswerList(
            items=tuple(parse_quantity(x + qualifier) for x in items), text=original or s
        )
    q = parse_quantity(s + qualifier)
    if original is not None:
        q = Quantity(
            text=original.strip(), expr=q.expr, unit=q.unit, approx=q.approx, rounding=q.rounding
        )
    return q


def _matching_close(s: str) -> int:
    depth = 0
    for i, ch in enumerate(s):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth == 0:
                return i
    return -1


def from_computed(value: Any, unit: Any = None, exact: Any = None) -> Answer:
    """Turn a verification program's ``{"value", "unit", "exact"}`` output into an Answer."""
    if isinstance(value, dict):
        if not value:
            raise AnswerParseError("empty parts")
        units = unit if isinstance(unit, dict) else {}
        exacts = exact if isinstance(exact, dict) else {}
        return AnswerParts(
            parts=tuple(
                (
                    str(k).strip().strip("()").lower(),
                    from_computed(v, units.get(k, None if units else unit), exacts.get(k)),
                )
                for k, v in value.items()
            )
        )
    if isinstance(value, list | tuple):
        if not value:
            raise AnswerParseError("empty list")
        exacts = (
            exact if isinstance(exact, list) and len(exact) == len(value) else [None] * len(value)
        )
        return AnswerList(
            items=tuple(from_computed(v, unit, e) for v, e in zip(value, exacts, strict=True))
        )
    u = _parse_computed_unit(unit)
    if isinstance(value, bool):
        raise AnswerParseError("boolean value")
    if isinstance(value, int | float):
        if isinstance(value, float) and math.isnan(value):
            raise AnswerParseError("NaN value")
        expr = sp.Integer(value) if isinstance(value, int) else sp.Float(value)
        return Quantity(text=repr(value), expr=expr, unit=u)
    if isinstance(value, str) and value.strip():
        q = parse_quantity(normalize(value))
        return Quantity(text=value, expr=q.expr, unit=q.unit or u)
    if value is None and isinstance(exact, str) and exact.strip():
        return from_computed(exact, unit)
    raise AnswerParseError(f"unsupported computed value {value!r}")


_NO_UNIT = frozenset({"", "none", "null", "dimensionless", "1", "-"})


def _parse_computed_unit(unit: Any) -> Unit | None:
    if not isinstance(unit, str) or unit.strip().lower() in _NO_UNIT:
        return None
    try:
        return parse_unit(normalize(unit))
    except (UnitParseError, AnswerParseError):
        return None


# --------------------------------------------------------------------------------------
# Comparison
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Tolerance:
    rel: float = 1e-6
    abs: float = 1e-12
    #: Honour the rounding implied by how the candidate was written (see module docstring).
    allow_rounding: bool = True
    #: Points used to compare expressions with free symbols.
    samples: int = 8


class Comparison(BaseModel):
    """Result of comparing a candidate answer with a reference answer.

    ``match`` is True/False, or None when the two could not be compared (e.g. a structure
    mismatch, or symbolic expressions that could not be evaluated).
    """

    match: bool | None
    reason: str
    candidate_value: float | str | None = None
    reference_value: float | str | None = None
    abs_error: float | None = None
    rel_error: float | None = None
    parts: dict[str, "Comparison"] | None = None


Comparison.model_rebuild()


def _fmt(z: complex) -> float | str:
    if abs(z.imag) <= 1e-12 * max(1.0, abs(z.real)):
        return z.real
    return str(z)


def _close(a: complex, b: complex, tol: Tolerance, allowance: float) -> bool:
    if cmath.isnan(a) or cmath.isnan(b):
        return False
    if cmath.isinf(a) or cmath.isinf(b):
        return a == b
    diff = abs(a - b)
    bound = max(tol.abs, tol.rel * max(abs(a), abs(b))) + allowance * (1 + 1e-9)
    return diff <= bound


def _errors(a: complex, b: complex) -> tuple[float | None, float | None]:
    if cmath.isinf(a) or cmath.isinf(b) or cmath.isnan(a) or cmath.isnan(b):
        return None, None
    d = abs(a - b)
    return d, (d / abs(b) if b != 0 else None)


@dataclass
class _Interp:
    c_scale: float
    r_scale: float
    note: str
    extra: list[str] = field(default_factory=list)


def _unit_interpretations(c: Quantity, r: Quantity) -> list[_Interp] | Comparison:
    cu, ru = c.unit, r.unit
    if cu and ru:
        if cu.dims != ru.dims:
            return Comparison(
                match=False,
                reason=f"units differ: {cu} ({dims_str(cu.dims)}) vs {ru} ({dims_str(ru.dims)})",
            )
        note = "" if cu.text == ru.text else f" (converted {cu} and {ru} to SI)"
        return [_Interp(cu.factor, ru.factor, note)]
    if cu:
        return [
            _Interp(cu.factor, 1.0, f" (candidate unit {cu} applied; reference has none)"),
            _Interp(1.0, 1.0, f" (candidate unit {cu} ignored; reference has none)"),
        ]
    if ru:
        return [
            _Interp(1.0, ru.factor, f" (reference unit {ru} applied; candidate has none)"),
            _Interp(1.0, 1.0, f" (reference unit {ru} assumed for the candidate)"),
        ]
    return [_Interp(1.0, 1.0, "")]


def _compare_quantities(c: Quantity, r: Quantity, tol: Tolerance) -> Comparison:
    interps = _unit_interpretations(c, r)
    if isinstance(interps, Comparison):
        return interps
    if c.free_symbols or r.free_symbols:
        return _compare_symbolic(c, r, tol, interps[0])
    try:
        vc, vr = c.value(), r.value()
    except _EvalError as exc:
        return Comparison(match=None, reason=f"could not evaluate: {exc}")
    allowance = c.rounding if (tol.allow_rounding and c.rounding) else 0.0
    best: Comparison | None = None
    for it in interps:
        a, b = vc * it.c_scale, vr * it.r_scale
        abs_err, rel_err = _errors(a, b)
        ok = _close(a, b, tol, allowance * it.c_scale)
        how = "within rounding of" if ok and allowance and abs_err else "equal to"
        cmp = Comparison(
            match=ok,
            reason=(f"{c.text} is {how} {_fmt(b)}" if ok else f"{_fmt(a)} != {_fmt(b)}") + it.note,
            candidate_value=_fmt(a),
            reference_value=_fmt(b),
            abs_error=abs_err,
            rel_error=rel_err,
        )
        if ok:
            return cmp
        if best is None or (rel_err is not None and (best.rel_error or math.inf) > rel_err):
            best = cmp
    if best is None:  # pragma: no cover - interps is never empty
        raise AssertionError("no unit interpretation")
    return best


def _compare_symbolic(c: Quantity, r: Quantity, tol: Tolerance, it: _Interp) -> Comparison:
    names = sorted(c.free_symbols | r.free_symbols)
    rng = random.Random(1234)  # noqa: S311 - deterministic sampling, not crypto
    agree = 0
    strict = Tolerance(rel=max(tol.rel, 1e-9), abs=tol.abs, allow_rounding=False)
    for _ in range(tol.samples * 2):
        env = {n: complex(rng.uniform(0.5, 2.5)) for n in names}
        try:
            a, b = c.value(env) * it.c_scale, r.value(env) * it.r_scale
        except _EvalError:
            continue
        if not all(map(cmath.isfinite, (a, b))):
            continue
        if not _close(a, b, strict, 0.0):
            return Comparison(
                match=False,
                reason=f"expressions differ at { {k: v.real for k, v in env.items()} }: "
                f"{_fmt(a)} vs {_fmt(b)}" + it.note,
                candidate_value=str(c.expr),
                reference_value=str(r.expr),
            )
        agree += 1
        if agree >= tol.samples:
            break
    if agree >= min(3, tol.samples):
        return Comparison(
            match=True,
            reason=f"expressions agree at {agree} sample points" + it.note,
            candidate_value=str(c.expr),
            reference_value=str(r.expr),
        )
    if c.free_symbols != r.free_symbols:
        return Comparison(
            match=None,
            reason=f"different variables: {sorted(c.free_symbols)} vs {sorted(r.free_symbols)}",
        )
    with contextlib.suppress(Exception):
        diff = sp.Add(c.expr.doit(), -r.expr.doit())
        if sp.count_ops(diff) <= 60 and sp.simplify(diff) == 0:
            return Comparison(match=True, reason="expressions are symbolically equal")
    return Comparison(match=None, reason="could not compare the expressions numerically")


def _as_answer(x: Answer | str | float | int) -> Answer:
    if isinstance(x, Quantity | AnswerList | AnswerParts):
        return x
    if isinstance(x, str):
        return parse_answer(x)
    return from_computed(x)


def compare_answers(
    candidate: Answer | str, reference: Answer | str | float | int, tol: Tolerance | None = None
) -> Comparison:
    """Compare ``candidate`` (what a student/LLM/slide stated) with ``reference`` (computed).

    Raises :class:`AnswerParseError` if either side is a string that does not parse.
    """
    tol = tol or Tolerance()
    c, r = _as_answer(candidate), _as_answer(reference)
    return _compare(c, r, tol)


def _compare(c: Answer, r: Answer, tol: Tolerance) -> Comparison:
    if isinstance(c, Quantity) and isinstance(r, Quantity):
        return _compare_quantities(c, r, tol)
    if isinstance(r, AnswerParts) and isinstance(c, AnswerParts):
        return _compare_parts(c, r, tol)
    if isinstance(r, AnswerParts) and len(r.parts) == 1:
        return _compare(c, r.parts[0][1], tol)
    if isinstance(c, AnswerParts) and len(c.parts) == 1:
        return _compare(c.parts[0][1], r, tol)
    if isinstance(c, AnswerList) and isinstance(r, AnswerList):
        return _compare_lists(c.items, r.items, tol)
    if isinstance(r, AnswerList) and len(r.items) == 1:
        return _compare(c, r.items[0], tol)
    if isinstance(c, AnswerList) and len(c.items) == 1:
        return _compare(c.items[0], r, tol)
    if isinstance(c, AnswerList) and isinstance(r, Quantity):
        return Comparison(match=False, reason=f"expected one value, got {len(c.items)}")
    if isinstance(r, AnswerList) and isinstance(c, Quantity):
        return Comparison(match=False, reason=f"expected {len(r.items)} values, got one")
    return Comparison(match=None, reason="answer structures differ (parts vs single value)")


def _compare_lists(cs: tuple[Answer, ...], rs: tuple[Answer, ...], tol: Tolerance) -> Comparison:
    if len(cs) != len(rs):
        return Comparison(match=False, reason=f"expected {len(rs)} values, got {len(cs)}")
    ordered = [_compare(a, b, tol) for a, b in zip(cs, rs, strict=True)]
    if all(x.match for x in ordered):
        return Comparison(match=True, reason=f"all {len(rs)} values match")
    if len(cs) <= 6:
        for perm in itertools.permutations(range(len(cs))):
            if all(_compare(cs[i], rs[j], tol).match for j, i in enumerate(perm)):
                return Comparison(match=True, reason=f"all {len(rs)} values match (any order)")
    if any(x.match is None for x in ordered) and not any(x.match is False for x in ordered):
        return Comparison(match=None, reason="some values could not be compared")
    bad = next(x for x in ordered if x.match is not True)
    return Comparison(match=False, reason=f"values differ: {bad.reason}")


def _compare_parts(c: AnswerParts, r: AnswerParts, tol: Tolerance) -> Comparison:
    cd, rd = c.as_dict(), r.as_dict()
    pairs: list[tuple[str, Answer | None, Answer]]
    note = ""
    if set(rd) <= set(cd):
        pairs = [(k, cd[k], v) for k, v in rd.items()]
    elif len(cd) == len(rd):
        pairs = [(rk, cv, rv) for (rk, rv), (_, cv) in zip(rd.items(), cd.items(), strict=True)]
        note = " (labels differ; matched by position)"
    else:
        pairs = [(k, cd.get(k), v) for k, v in rd.items()]
    results: dict[str, Comparison] = {}
    for k, cv, rv in pairs:
        results[k] = (
            Comparison(match=False, reason=f"missing part ({k})")
            if cv is None
            else _compare(cv, rv, tol)
        )
    if all(x.match is True for x in results.values()):
        return Comparison(
            match=True, reason=f"all {len(results)} parts match" + note, parts=results
        )
    wrong = [k for k, x in results.items() if x.match is False]
    if wrong:
        return Comparison(
            match=False,
            reason="part(s) " + ", ".join(f"({k})" for k in wrong) + " differ" + note,
            parts=results,
        )
    return Comparison(match=None, reason="some parts could not be compared" + note, parts=results)


def display(answer: Answer) -> str:
    """Human-readable form of a parsed answer (used for computed values)."""
    if isinstance(answer, Quantity):
        try:
            v = answer.value()
            body = f"{_fmt(v):.10g}" if isinstance(_fmt(v), float) else str(_fmt(v))
        except _EvalError:
            body = str(answer.expr)
        return f"{body} {answer.unit}" if answer.unit else body
    if isinstance(answer, AnswerList):
        return ", ".join(display(x) for x in answer.items)
    return " ".join(f"({k}) {display(v)}" for k, v in answer.parts)
