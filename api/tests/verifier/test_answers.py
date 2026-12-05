# ruff: noqa: RUF001 - unicode maths symbols are intentional
import math
import time

import pytest

from app.verifier.answers import (
    AnswerList,
    AnswerParseError,
    AnswerParts,
    Quantity,
    Tolerance,
    compare_answers,
    from_computed,
    normalize,
    parse_answer,
    parse_expression,
    split_parts,
)

QUARTER = 0.25
DICE = 1 - (5 / 6) ** 4  # 0.5177469...


def match(candidate, reference, **tol) -> bool | None:
    return compare_answers(candidate, reference, Tolerance(**tol) if tol else None).match


# --- one value, many spellings -------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "0.25",
        ".25",
        "1/4",
        "25%",
        "25 %",
        "2.5e-1",
        "2.5E-1",
        "≈0.250",
        "~0.25",
        "approximately 0.25",
        "approx. 0.25",
        "\\frac{1}{4}",
        "$\\frac{1}{4}$",
        "\\(\\dfrac{1}{4}\\)",
        "\\boxed{\\frac14}",
        "\\tfrac{1}{4}",
        "25\\%",
        "¼",
        "1/2^2",
        "(1/2)²",
        "2.5 × 10^-1",
        "2.5x10^{-1}",
        "2.5 * 10**-1",
        "2.5·10⁻¹",
        "Answer: 0.25",
        "The answer is 1/4",
        "ans = 0.25",
        "x = 0.25",
        "P(X = 2) = 1/4",
        "1/4 = 0.25",
        "0.25.",
        "+0.25",
        "0.25 (exact)",
        "1 - 3/4",
        "sqrt(1/16)",
        "\\sqrt{\\frac{1}{16}}",
        "√(0.0625)",
        "0.5^2",
        "binomial(4,1)/16",
        "\\binom{4}{1}/16",
        "4!/96",
    ],
)
def test_quarter_spellings_agree(text):
    assert match(text, QUARTER) is True, compare_answers(text, QUARTER).reason


@pytest.mark.parametrize("text", ["0.24", "0.26", "1/3", "2.5", "25", "0.025", "-0.25", "4"])
def test_quarter_wrong_values_disagree(text):
    assert match(text, QUARTER) is False


@pytest.mark.parametrize(
    "text",
    [
        "1 - (5/6)^4",
        "1-(5/6)**4",
        "1-(5/6)⁴",
        "1 - \\left(\\frac{5}{6}\\right)^{4}",
        "671/1296",
        "0.518 (to 3 dp)",
        "0.518 (3 d.p.)",
        "0.518, to 3 decimal places",
        "0.5177 (4 s.f.)",
        "0.518",
        "0.52",
        "0.5177",
        "51.8%",
        "52%",
        "≈ 0.52",
        "1 - (5/6)^4 = 0.518",
        "1 - (5/6)^4 ≈ 0.5177",
        "P(at least one six) = 0.5177",
    ],
)
def test_dice_probability_agrees(text):
    assert match(text, DICE) is True, compare_answers(text, DICE).reason


@pytest.mark.parametrize(
    "text",
    [
        "0.5",  # one significant figure: not accepted as a rounding of 0.5177
        "0.517",  # truncated, not rounded
        "0.519",
        "0.518 (to 4 dp)",  # claims more precision than it has
        "1 - (5/6)^3",
        "(1/6)^4",
        "4/6",
        "50%",
    ],
)
def test_dice_probability_wrong(text):
    assert match(text, DICE) is False


def test_one_sig_fig_decimal_needs_explicit_approx():
    assert match("0.3", 1 / 3) is False
    assert match("≈0.3", 1 / 3) is True
    assert match("0.3 (1 dp)", 1 / 3) is True
    assert match("0.33", 1 / 3) is True


def test_integers_are_exact_unless_marked():
    assert match("3", 2.9999999999) is True  # within relative tolerance
    assert match("3", 3.2) is False
    assert match("≈3", 3.2) is True
    assert match("≈1200", 1234) is True
    assert match("≈1200", 1260) is False


def test_rounding_can_be_disabled():
    assert match("0.518", DICE, allow_rounding=False) is False
    assert match("0.518", DICE, rel=1e-2) is True


def test_relative_tolerance_is_configurable():
    assert match("100", 100.00001) is True
    assert match("100", 100.01) is False
    assert match("100", 100.01, rel=1e-3) is True


# --- percentages ---------------------------------------------------------------------


def test_percent_against_fraction_and_percent():
    assert match("25%", 0.25) is True
    assert match("25%", from_computed(25, "%")) is True
    assert match("0.25", from_computed(25, "%")) is True
    assert match("25", from_computed(25, "%")) is True
    assert match("30%", 0.25) is False


# --- units ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [
        ("9.81 m/s^2", 9.81, "m/s^2"),
        ("9.81 m s^-2", 9.81, "m/s^2"),
        ("9.81 m/s²", 9.81, "m s^-2"),
        ("9.81 \\text{ m/s}^2", 9.81, "m/s^2"),
        ("981 cm/s^2", 9.81, "m/s^2"),
        ("5 kN", 5000, "N"),
        ("5000 N", 5, "kN"),
        ("36 km/h", 10, "m/s"),
        ("10 m/s", 36, "km/h"),
        ("2.5 h", 9000, "s"),
        ("150 min", 2.5, "h"),
        ("3 mA", 0.003, "A"),
        ("4.7 μF", 4.7e-6, "F"),
        ("4.7 µF", 4.7e-6, "F"),
        ("1.2 kΩ", 1200, "ohm"),
        ("2 L", 0.002, "m^3"),
        ("101.3 kPa", 101300, "Pa"),
        ("$12.50", 12.5, "$"),
        ("25 °C", 25, "°C"),
        ("8.314 J/(mol K)", 8.314, "J/(mol*K)"),
    ],
)
def test_units_convert(text, value, unit):
    assert match(text, from_computed(value, unit)) is True, compare_answers(
        text, from_computed(value, unit)
    ).reason


def test_unit_mismatch_disagrees():
    res = compare_answers("5 s", from_computed(5, "m"))
    assert res.match is False
    assert "units differ" in res.reason


def test_unit_on_one_side_only():
    assert match("5 m", 5) is True
    assert match("5", from_computed(5, "m")) is True
    assert match("500 cm", 5) is True  # SI interpretation of the candidate
    assert match("6 m", 5) is False


def test_wrong_magnitude_with_units():
    assert match("5 N", from_computed(5, "kN")) is False


def test_letters_glued_to_numbers_are_variables_not_units():
    q = parse_answer("3x")
    assert isinstance(q, Quantity)
    assert q.unit is None
    assert q.free_symbols == {"x"}


# --- symbolic expressions ------------------------------------------------------------


@pytest.mark.parametrize(
    ("candidate", "reference"),
    [
        ("3x^2 + 2x", "2*x + 3*x**2"),
        ("x(3x + 2)", "3*x**2 + 2*x"),
        ("(x+1)^2", "x**2 + 2*x + 1"),
        ("\\frac{x^2 - 1}{x - 1}", "x + 1"),
        ("sin(x)^2 + cos(x)^2", "1"),
        ("e^{2x}", "exp(x)**2"),
        ("\\ln(x^2)", "2*log(x)"),
        ("2\\pi r", "2*pi*r"),
        ("\\frac{1}{2} m v^2", "m*v**2/2"),
        ("\\sqrt{2}/2", "1/sqrt(2)"),
        ("y = 2x + 1", "2*x + 1"),
        ("\\lambda e^{-\\lambda t}", "lam*exp(-lam*t)"),
    ],
)
def test_symbolic_equivalence(candidate, reference):
    assert match(candidate, from_computed(reference)) is True


@pytest.mark.parametrize(
    ("candidate", "reference"),
    [
        ("3x^2 + 2", "3*x**2 + 2*x"),
        ("(x+1)^2", "x**2 + 1"),
        ("2\\pi r^2", "2*pi*r"),
        ("e^{-x}", "exp(x)"),
    ],
)
def test_symbolic_differences(candidate, reference):
    assert match(candidate, from_computed(reference)) is False


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("\\sqrt{2}/2", math.sqrt(2) / 2),
        ("2\\pi", 2 * math.pi),
        ("e^{-2}", math.exp(-2)),
        ("e^-2", math.exp(-2)),
        ("\\ln 2", math.log(2)),
        ("log(8, 2)", 3.0),
        ("\\sqrt[3]{27}", 3.0),
        ("\\cos(\\pi/3)", 0.5),
        ("5!", 120),
        ("\\binom{5}{2}", 10),
        ("1 1/2", 1.5),
        ("-1 1/2", -1.5),  # the sign applies to the whole mixed number
        ("3/2", 1.5),
        ("1,234.5", 1234.5),
        ("1,000,000", 1e6),
        ("10^6", 1e6),
        ("1e6", 1e6),
        ("π/4", math.pi / 4),
        ("2i", from_computed("2*i")),
    ],
)
def test_numeric_expressions(text, value):
    assert match(text, value) is True, compare_answers(text, value).reason


# --- multi-part and multi-value answers ----------------------------------------------


def test_split_parts_variants():
    assert split_parts("(a) 0.3 (b) 0.7") == {"a": "0.3", "b": "0.7"}
    assert split_parts("a) 0.3, b) 0.7") == {"a": "0.3", "b": "0.7"}
    assert split_parts("(i) 2 (ii) 3 (iii) 4") == {"i": "2", "ii": "3", "iii": "4"}
    assert split_parts("a: 1/4; b: 3/4") == {"a": "1/4", "b": "3/4"}
    assert split_parts("Part (a) 5 m Part (b) 7 m") == {"a": "5 m", "b": "7 m"}
    assert split_parts("0.3") is None
    assert split_parts("f(a) = 2") is None


def test_multi_part_answers():
    ref = from_computed({"a": 0.3, "b": 0.7})
    assert match("(a) 0.3 (b) 0.7", ref) is True
    assert match("(a) 30% (b) 70%", ref) is True
    assert match("(a) 3/10 (b) 1 - 3/10", ref) is True
    res = compare_answers("(a) 0.3 (b) 0.6", ref)
    assert res.match is False
    assert res.parts is not None
    assert res.parts["a"].match is True
    assert res.parts["b"].match is False
    assert "(b)" in res.reason


def test_multi_part_missing_part():
    res = compare_answers("(a) 0.3", from_computed({"a": 0.3, "b": 0.7}))
    assert res.match is False
    assert "missing part (b)" in res.parts["b"].reason


def test_multi_part_positional_fallback():
    # Labels differ ("a/b" vs "i/ii") but the counts match: compared in order.
    res = compare_answers("(a) 2 (b) 3", from_computed({"i": 2, "ii": 3}))
    assert res.match is True
    assert "position" in res.reason


def test_multi_part_with_units_and_parentheses_in_values():
    ref = from_computed({"a": 9.81, "b": 19.62}, "m/s^2")
    assert match("(a) 9.81 m/s^2 (b) 2(9.81) m/s^2", ref) is True


def test_single_part_against_scalar():
    assert match("(a) 0.25", 0.25) is True


def test_parts_vs_scalar_is_inconclusive():
    assert match("(a) 0.3 (b) 0.7", 0.3) is None


def test_lists_are_order_insensitive():
    assert match("x = 2 or x = 3", from_computed([3, 2])) is True
    assert match("2, 3", from_computed([2, 3])) is True
    assert match("(2, 3)", from_computed([3, 2])) is True
    assert match("x = -1 and x = 4", from_computed([4, -1])) is True
    assert match("2, 4", from_computed([2, 3])) is False
    assert match("2", from_computed([2, 3])) is False
    assert match("2, 3, 4", from_computed([2, 3])) is False


def test_list_qualifier_applies_to_every_item():
    roots = [1.4142135, -1.4142135]
    assert match("1.41, -1.41 (2 dp)", from_computed(roots)) is True


def test_computed_values_from_json_shapes():
    assert isinstance(from_computed(0.5), Quantity)
    assert isinstance(from_computed([1, 2]), AnswerList)
    assert isinstance(from_computed({"a": 1}), AnswerParts)
    assert match("1/3", from_computed("1/3")) is True
    assert match("1/3", from_computed(None, exact="1/3")) is True
    with pytest.raises(AnswerParseError):
        from_computed(True)
    with pytest.raises(AnswerParseError):
        from_computed(float("nan"))
    with pytest.raises(AnswerParseError):
        from_computed({})


# --- things that must not parse ------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "The function is increasing on (0, 1)",
        "see graph",
        "Proof: by induction on n",
        "Q.E.D.",
        "0.3 0.7",  # two numbers and no labels: ambiguous
        "__import__('os').system('echo hi')",
        "open('secrets.txt').read()",
        "x.__class__",
        "lambda: 1",
        "[1, 2][0]",
        "exec('1')",
        "eval('2')",
        "\\unknowncommand{3}",
        "1" * 400,
    ],
)
def test_unparseable_answers_raise(text):
    with pytest.raises(AnswerParseError):
        parse_answer(text)


def test_power_towers_do_not_hang():
    t = time.monotonic()
    res = compare_answers("9^9^9^9", 1.0)
    assert res.match is False
    big = compare_answers("10^10^10", 1e300)
    assert big.match is False
    fact = compare_answers("100000!", 1.0)
    assert fact.match is False
    assert time.monotonic() - t < 2


def test_expression_parser_has_no_builtins():
    with pytest.raises(AnswerParseError):
        parse_expression("abs.__globals__")
    with pytest.raises(AnswerParseError):
        parse_expression("Symbol('x')")  # quotes are rejected before sympy sees them


def test_normalize_unicode_and_latex():
    assert normalize("2 × 10⁻³") == "2 * 10^-3"
    assert normalize("−0.5") == "-0.5"
    assert normalize("\\frac{1}{2}") == "((1)/(2))"
    assert normalize("e^{-2}") == "e^(-2)"


def test_comparison_reports_errors():
    res = compare_answers("0.5", DICE)
    assert res.match is False
    assert res.candidate_value == pytest.approx(0.5)
    assert res.reference_value == pytest.approx(DICE)
    assert res.rel_error == pytest.approx(abs(0.5 - DICE) / DICE)


def test_infinite_and_complex_values():
    assert match("oo", float("inf")) is True
    assert match("1 + 2i", from_computed("1 + 2*i")) is True
    assert match("1 - 2i", from_computed("1 + 2*i")) is False


@pytest.mark.parametrize(
    "text",
    [
        "48 choose 22",
        "48 nCr 22",
        "binomial(48)",
        "binomial()",
        "factorial()",
        "sin()",
        "abs()",
        "1/0",
    ],
)
def test_bad_arity_or_zero_div_raises_parse_error(text):
    with pytest.raises(AnswerParseError):
        parse_answer(text)
