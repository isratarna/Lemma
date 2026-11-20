from app.verifier import prompts
from app.verifier.sandbox.base import SandboxResult
from app.verifier.slides import (
    ExtractedClaim,
    ExtractedClaims,
    check_slide,
    check_slide_example,
)
from tests.verifier.conftest import FakeLLM, FakeSandbox, program

SLIDE = """\
Example: rolling dice
A fair die is rolled 4 times.
P(at least one six) = 1 - (5/6)^4 = 0.482
Mean of 2, 4 and 9 = 5
"""

DICE_CLAIM = ExtractedClaim(
    claim="P(at least one six) = 1 - (5/6)^4 = 0.482",
    stated_value="0.482",
    inputs=["4 rolls", "fair six-sided die"],
    question="A fair die is rolled 4 times. What is the probability of at least one six?",
)
MEAN_CLAIM = ExtractedClaim(
    claim="Mean of 2, 4 and 9 = 5",
    stated_value="5",
    inputs=["2", "4", "9"],
    question="What is the mean of 2, 4 and 9?",
)
DICE = "import json\nprint(json.dumps({'value': 1 - (5/6)**4, 'exact': '671/1296'}))"
MEAN = "import json\nprint(json.dumps({'value': (2 + 4 + 9) / 3}))"


def test_wrong_slide_value_is_flagged(sandbox, vsettings):
    llm = FakeLLM([ExtractedClaims(claims=[DICE_CLAIM, MEAN_CLAIM]), program(DICE), program(MEAN)])
    issues = check_slide_example(SLIDE, llm, sandbox, independent_check=False, settings=vsettings)
    assert len(issues) == 1
    (issue,) = issues
    assert issue.claim == DICE_CLAIM.claim
    assert issue.stated == "0.482"
    assert issue.computed == "0.5177469136"
    assert "0.482" in issue.explanation
    assert "0.5177" in issue.explanation
    assert 0 < issue.confidence <= 1
    assert issue.inputs == DICE_CLAIM.inputs
    # Extraction uses the fast tier and the slide is passed as context to the re-computation.
    assert llm.calls[0]["schema"] is ExtractedClaims
    assert llm.calls[0]["tier"] == "fast"
    assert "<slide>" in llm.calls[0]["prompt"]
    assert llm.calls[1]["tier"] == "smart"
    assert "<context>" in llm.calls[1]["prompt"]
    assert "0.482" in llm.calls[1]["prompt"]  # the slide is context ...
    assert "0.482" not in llm.calls[1]["prompt"].split("<context>")[0]  # ... not the question


def test_correct_slide_has_no_issues():
    sb = FakeSandbox({"MEAN": SandboxResult(stdout='{"value": 5.0}', stderr="", exit_code=0)})
    llm = FakeLLM([ExtractedClaims(claims=[MEAN_CLAIM]), program("# MEAN")])
    check = check_slide(SLIDE, llm, sb, independent_check=False)
    assert check.issues == []
    assert len(check.claims) == 1
    assert check.claims[0].verification.verdict == "agrees"
    assert check.usage.calls == 2


def test_independent_check_raises_confidence():
    sb = FakeSandbox(
        {
            "# A": SandboxResult(stdout='{"value": 0.5177469}', stderr="", exit_code=0),
            "# B": SandboxResult(stdout='{"value": 0.5177469}', stderr="", exit_code=0),
        }
    )
    llm = FakeLLM([ExtractedClaims(claims=[DICE_CLAIM]), program("# A"), program("# B")])
    with_check = check_slide_example(SLIDE, llm, sb)  # independent check is the default
    sb2 = FakeSandbox({"# A": SandboxResult(stdout='{"value": 0.5177469}', stderr="", exit_code=0)})
    llm2 = FakeLLM([ExtractedClaims(claims=[DICE_CLAIM]), program("# A")])
    without = check_slide_example(SLIDE, llm2, sb2, independent_check=False)
    assert with_check[0].confidence > without[0].confidence
    assert "independent" in with_check[0].explanation


def test_disagreeing_solutions_do_not_produce_an_issue():
    sb = FakeSandbox(
        {
            "# A": SandboxResult(stdout='{"value": 0.5177}', stderr="", exit_code=0),
            "# B": SandboxResult(stdout='{"value": 0.9}', stderr="", exit_code=0),
        }
    )
    llm = FakeLLM([ExtractedClaims(claims=[DICE_CLAIM]), program("# A"), program("# B")])
    check = check_slide(SLIDE, llm, sb)
    assert check.issues == []
    assert check.claims[0].verification.verdict == "unverifiable"


def test_rounding_on_slides_is_not_an_error():
    claim = DICE_CLAIM.model_copy(update={"stated_value": "0.52"})
    sb = FakeSandbox({"# A": SandboxResult(stdout='{"value": 0.5177469}', stderr="", exit_code=0)})
    llm = FakeLLM([ExtractedClaims(claims=[claim]), program("# A")])
    assert check_slide_example(SLIDE, llm, sb, independent_check=False) == []


def test_empty_slide_makes_no_calls():
    llm = FakeLLM([])
    assert check_slide_example("   ", llm, FakeSandbox()) == []
    assert llm.calls == []


def test_slide_without_claims():
    llm = FakeLLM([ExtractedClaims(claims=[])])
    check = check_slide("Definition: a random variable is a function.", llm, FakeSandbox())
    assert check.issues == []
    assert check.claims == []


def test_max_claims_is_enforced_and_in_the_prompt():
    claims = [MEAN_CLAIM] * 5
    sb = FakeSandbox({"MEAN": SandboxResult(stdout='{"value": 5}', stderr="", exit_code=0)})
    llm = FakeLLM([ExtractedClaims(claims=claims)] + [program("# MEAN")] * 2)
    check = check_slide(SLIDE, llm, sb, max_claims=2, independent_check=False)
    assert len(check.claims) == 2
    assert llm.calls[0]["system"] == prompts.EXTRACT_SYSTEM.format(max_claims=2)


def test_unparseable_stated_value_is_skipped_without_llm_call():
    claim = MEAN_CLAIM.model_copy(update={"stated_value": "roughly five"})
    llm = FakeLLM([ExtractedClaims(claims=[claim])])
    check = check_slide(SLIDE, llm, FakeSandbox())
    assert check.issues == []
    assert check.claims[0].verification.verdict == "unverifiable"
    assert len(llm.calls) == 1


def test_extraction_as_dict_is_accepted():
    llm = FakeLLM([{"claims": [MEAN_CLAIM.model_dump()]}, program("# MEAN")])
    sb = FakeSandbox({"MEAN": SandboxResult(stdout='{"value": 6}', stderr="", exit_code=0)})
    issues = check_slide_example(SLIDE, llm, sb, independent_check=False)
    assert [i.stated for i in issues] == ["5"]
