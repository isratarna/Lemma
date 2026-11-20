import pytest

from app.verifier import prompts
from app.verifier.answers import AnswerParseError, Tolerance
from app.verifier.sandbox.base import SandboxResult
from app.verifier.verify import SolutionProgram, parse_program_output, verify_answer
from tests.verifier.conftest import FakeLLM, FakeSandbox, program

DICE_Q = "A fair die is rolled 4 times. What is the probability of at least one six?"
DICE_CODE = """
import json
from fractions import Fraction
p = 1 - Fraction(5, 6) ** 4
print("working:", p)
print(json.dumps({"value": float(p), "unit": None, "exact": str(p)}))
"""


def test_agrees_with_real_sandbox(sandbox, vsettings):
    llm = FakeLLM([program(DICE_CODE)])
    v = verify_answer(DICE_Q, "0.518 (to 3 dp)", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "agrees", v.reason
    assert v.computed is not None
    assert v.computed.exact == "671/1296"
    assert v.computed.value == pytest.approx(0.5177469)
    assert v.comparison is not None
    assert v.comparison.match is True
    assert v.attempts == 1
    assert v.primary is not None
    assert v.primary.program == DICE_CODE
    assert v.primary.attempts[0].result.stdout.startswith("working:")
    assert v.independent is None
    assert v.corrected_answer() == "0.518 (to 3 dp)"
    # The LLM is asked with the smart tier and never sees the candidate answer.
    (call,) = llm.calls
    assert call["tier"] == "smart"
    assert call["schema"] is SolutionProgram
    assert call["system"] == prompts.PRIMARY_SYSTEM
    assert "0.518" not in call["prompt"]
    assert DICE_Q in call["prompt"]


def test_disagrees(sandbox, vsettings):
    llm = FakeLLM([program(DICE_CODE)])
    v = verify_answer(DICE_Q, "4/6", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "disagrees"
    assert v.comparison is not None
    assert v.comparison.candidate_value == pytest.approx(2 / 3)
    assert v.comparison.reference_value == pytest.approx(0.5177469)
    assert v.corrected_answer() == v.computed.display == "0.5177469136"


def test_context_is_passed_to_the_llm(sandbox, vsettings):
    llm = FakeLLM([program(DICE_CODE)])
    verify_answer(DICE_Q, "0.518", "Slide 4: independent events", llm, sandbox, settings=vsettings)
    assert "<context>\nSlide 4: independent events\n</context>" in llm.calls[0]["prompt"]


def test_retry_after_traceback(sandbox, vsettings):
    buggy = "import json\nfrom fractions import Fraction\np = 1 - Fraction(5, 6) ** 4\nprint(q)\n"
    llm = FakeLLM([program(buggy), program(DICE_CODE)])
    v = verify_answer(DICE_Q, "0.5177", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "agrees"
    assert v.attempts == 2
    first, second = v.primary.attempts
    assert first.error is not None
    assert "NameError" in first.error
    assert second.error is None
    # The second LLM call carries the failing program and its traceback.
    retry_prompt = llm.calls[1]["prompt"]
    assert "print(q)" in retry_prompt
    assert "NameError: name 'q' is not defined" in retry_prompt
    assert 'File "solution.py", line 4' in retry_prompt
    assert DICE_Q in retry_prompt


def test_retries_are_bounded(sandbox, vsettings):
    llm = FakeLLM([program("raise RuntimeError('nope')")] * 3)
    v = verify_answer(DICE_Q, "0.5", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "unverifiable"
    assert "failed after 3 attempt" in v.reason
    assert v.attempts == 3
    assert len(llm.calls) == 3
    assert v.computed is None
    assert v.corrected_answer() == "0.5"


def test_max_retries_override(sandbox, vsettings):
    llm = FakeLLM([program("raise RuntimeError('nope')")])
    v = verify_answer(DICE_Q, "0.5", None, llm, sandbox, settings=vsettings, max_retries=0)
    assert v.attempts == 1
    assert v.verdict == "unverifiable"


def test_missing_json_line_is_retried(sandbox, vsettings):
    llm = FakeLLM([program("print('the answer is 0.5177')"), program(DICE_CODE)])
    v = verify_answer(DICE_Q, "0.5177", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "agrees"
    assert "no JSON line" in v.primary.attempts[0].error
    assert "the answer is 0.5177" in llm.calls[1]["prompt"]


def test_timeout_is_retried(sandbox, vsettings):
    llm = FakeLLM([program("while True:\n    pass\n"), program(DICE_CODE)])
    v = verify_answer(DICE_Q, "0.5177", None, llm, sandbox, settings=vsettings, timeout_s=1.5)
    assert v.verdict == "agrees"
    assert v.primary.attempts[0].result.timed_out
    assert "Timed out" in llm.calls[1]["prompt"]


def test_blocked_operation_is_reported_back(sandbox, vsettings):
    sneaky = "import socket\nsocket.create_connection(('example.com', 80))\n"
    llm = FakeLLM([program(sneaky), program(DICE_CODE)])
    v = verify_answer(DICE_Q, "0.5177", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "agrees"
    assert "blocked by verifier sandbox" in v.primary.attempts[0].error


def test_code_fences_are_stripped(sandbox, vsettings):
    llm = FakeLLM([program(f"```python\n{DICE_CODE}\n```")])
    v = verify_answer(DICE_Q, "0.518", None, llm, sandbox, settings=vsettings)
    assert v.verdict == "agrees"
    assert not v.primary.program.startswith("```")


def test_not_verifiable_question():
    llm = FakeLLM([SolutionProgram(verifiable=False, reason="it asks for a proof", code="")])
    sb = FakeSandbox()
    v = verify_answer("Prove that sqrt(2) is irrational.", "42", None, llm, sb)
    assert v.verdict == "unverifiable"
    assert "proof" in v.reason
    assert sb.runs == []
    assert v.attempts == 0


def test_unparseable_candidate_makes_no_llm_calls():
    llm = FakeLLM([])
    v = verify_answer("Sketch y = x^2.", "a parabola opening upwards", None, llm, FakeSandbox())
    assert v.verdict == "unverifiable"
    assert "not a numeric or symbolic answer" in v.reason
    assert llm.calls == []
    assert v.usage.calls == 0


def test_no_candidate_returns_computed_value():
    sb = FakeSandbox({"MARK": SandboxResult(stdout='{"value": 0.25}', stderr="", exit_code=0)})
    llm = FakeLLM([program("# MARK")])
    v = verify_answer("What is 1/4?", None, None, llm, sb)
    assert v.verdict == "unverifiable"
    assert "no candidate" in v.reason
    assert v.computed.value == 0.25
    assert v.corrected_answer() == "0.25"


def test_independent_check_agreement():
    sb = FakeSandbox(
        {
            "# A": SandboxResult(stdout='{"value": 0.5177469135802469}', stderr="", exit_code=0),
            "# B": SandboxResult(stdout='{"value": 0.5177469135802468}', stderr="", exit_code=0),
        }
    )
    llm = FakeLLM([program("# A"), program("# B", reason="by enumeration")])
    v = verify_answer(DICE_Q, "0.518", None, llm, sb, independent_check=True)
    assert v.verdict == "agrees"
    assert v.solutions_agree is True
    assert v.independent is not None
    assert v.independent.reason == "by enumeration"
    assert llm.calls[1]["system"] == prompts.INDEPENDENT_SYSTEM
    assert v.attempts == 2


def test_independent_check_disagreement_is_unverifiable():
    sb = FakeSandbox(
        {
            "# A": SandboxResult(stdout='{"value": 0.5177}', stderr="", exit_code=0),
            "# B": SandboxResult(stdout='{"value": 0.4823}', stderr="", exit_code=0),
        }
    )
    llm = FakeLLM([program("# A"), program("# B")])
    v = verify_answer(DICE_Q, "0.5177", None, llm, sb, independent_check=True)
    assert v.verdict == "unverifiable"
    assert v.solutions_agree is False
    assert "disagree" in v.reason
    assert v.computed.value == 0.5177


def test_independent_failure_falls_back_to_primary():
    sb = FakeSandbox(
        {
            "# A": SandboxResult(stdout='{"value": 0.25}', stderr="", exit_code=0),
            "# B": SandboxResult(stdout="", stderr="Traceback: boom", exit_code=1),
        }
    )
    llm = FakeLLM([program("# A"), program("# B"), program("# B"), program("# B")])
    v = verify_answer("1/4?", "0.25", None, llm, sb, independent_check=True)
    assert v.verdict == "agrees"
    assert v.solutions_agree is None
    assert len(v.independent.attempts) == 3


def test_usage_is_summed_over_all_calls(sandbox, vsettings):
    llm = FakeLLM([program("raise SystemExit(1)"), program(DICE_CODE)])
    v = verify_answer(DICE_Q, "0.518", None, llm, sandbox, settings=vsettings)
    assert v.usage.calls == 2
    assert v.usage.input_tokens == 200
    assert v.usage.output_tokens == 100
    assert v.usage.cost_usd == pytest.approx(0.002)


def test_multi_part_question(sandbox, vsettings):
    code = "import json\nprint(json.dumps({'value': {'a': 0.3, 'b': 0.7}, 'unit': None}))"
    v = verify_answer(
        "P(A)=0.3. (a) P(A)? (b) P(not A)?",
        "(a) 0.3 (b) 0.7",
        None,
        FakeLLM([program(code)]),
        sandbox,
        settings=vsettings,
    )
    assert v.verdict == "agrees"
    v = verify_answer(
        "P(A)=0.3. (a) P(A)? (b) P(not A)?",
        "(a) 0.3 (b) 0.6",
        None,
        FakeLLM([program(code)]),
        sandbox,
        settings=vsettings,
    )
    assert v.verdict == "disagrees"
    assert v.comparison.parts["b"].match is False


def test_units_flow_through(sandbox, vsettings):
    code = "import json\nprint(json.dumps({'value': 9.81 * 2, 'unit': 'm/s'}))"
    v = verify_answer(
        "A ball falls for 2 s from rest. Speed?",
        "70.6 km/h",
        None,
        FakeLLM([program(code)]),
        sandbox,
        settings=vsettings,
    )
    assert v.verdict == "agrees", v.reason
    assert v.computed.display == "19.62 m/s"


def test_symbolic_answer(sandbox, vsettings):
    code = (
        "import json, sympy as sp\nx = sp.symbols('x')\n"
        "print(json.dumps({'value': str(sp.diff(x**3 + x**2, x)), 'unit': None}))"
    )
    v = verify_answer(
        "Differentiate x^3 + x^2.",
        "3x^2 + 2x",
        None,
        FakeLLM([program(code)]),
        sandbox,
        settings=vsettings,
    )
    assert v.verdict == "agrees", v.reason


def test_tolerance_override(sandbox, vsettings):
    llm = FakeLLM([program(DICE_CODE)])
    v = verify_answer(
        DICE_Q,
        "0.518",
        None,
        llm,
        sandbox,
        settings=vsettings,
        tolerance=Tolerance(allow_rounding=False),
    )
    assert v.verdict == "disagrees"


def test_verification_serialises(sandbox, vsettings):
    v = verify_answer(
        DICE_Q, "0.518", None, FakeLLM([program(DICE_CODE)]), sandbox, settings=vsettings
    )
    data = v.model_dump(mode="json")
    assert data["verdict"] == "agrees"
    assert data["usage"]["calls"] == 1
    assert data["primary"]["attempts"][0]["result"]["exit_code"] == 0


@pytest.mark.parametrize(
    ("stdout", "value"),
    [
        ('{"value": 1}', 1),
        ('working\n{"value": 2, "unit": "m"}\n', 2),
        ('{"value": 1}\n{"value": 3}', 3),
        ('{"value": 4}\nnot json {', 4),
        ('{"value": {"a": 1, "b": 2}}', {"a": 1, "b": 2}),
        ('{"value": null, "exact": "1/3"}', None),
    ],
)
def test_parse_program_output(stdout, value):
    computed, _ = parse_program_output(stdout)
    assert computed.value == value


@pytest.mark.parametrize("stdout", ["", "0.25", '{"answer": 1}', '{"value": null}', "[1, 2]"])
def test_parse_program_output_rejects(stdout):
    with pytest.raises(AnswerParseError):
        parse_program_output(stdout)
