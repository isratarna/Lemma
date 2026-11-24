"""Answer correctness against a gold answers file, and the ablations built on it.

Every gold question is answered five ways, scored by the same ``compare_answers`` with the
same tolerance, so the arms differ only in the one thing named:

=====================  ==============  =========
arm                    retrieval       verifier
=====================  ==============  =========
lemma_verifier_off     slides (RAG)    off
lemma_verifier_on      slides (RAG)    on
no_rag_verifier_off    none            off
no_rag_verifier_on     none            on
plain_chat             whole course    none
=====================  ==============  =========

``lemma_*`` and ``no_rag_*`` share one drafted answer per question (so "verifier on" is
exactly "verifier off" plus the verifier). The verifier-on answer is the draft's final answer,
or the re-computed value when the verifier disagrees (``VerifierOutcome.corrected``). An
answer that is missing or does not parse counts as wrong.
"""

import dataclasses
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from app.ai.tracking import TrackedLLM
from app.models import Course, Document, Question
from app.papers import answers as lemma_answers
from app.papers import store
from app.papers.verifying import sandbox_for, verify_final
from app.services import Services
from app.verifier import AnswerParseError, compare_answers, parse_answer
from eval.context import EvalContext, delta
from eval.formats import GoldAnswer, load_gold_answers
from eval.metrics import pct, ratio, wilson_interval
from eval.stages import baseline, skipped

ARMS = (
    "lemma_verifier_off",
    "lemma_verifier_on",
    "no_rag_verifier_off",
    "no_rag_verifier_on",
    "plain_chat",
)


@dataclass
class _Spend:
    cost_usd: float = 0.0
    seconds: float = 0.0
    calls: int = 0

    def add(self, cost: float, seconds: float, calls: int) -> None:
        self.cost_usd += cost
        self.seconds += seconds
        self.calls += calls

    def out(self) -> dict[str, float]:
        return {
            "cost_usd": round(self.cost_usd, 6),
            "seconds": round(self.seconds, 2),
            "model_calls": self.calls,
        }


def score(final: str | None, gold: str) -> tuple[bool, str]:
    """Is ``final`` the gold answer? Missing and unparseable answers are wrong.

    Gold values are often rounded (``0.0833`` for 1/12) while a verifier-corrected answer is
    the full-precision value, or the other way round. So an answer matches when either side
    is an evident rounding of the other (``compare_answers`` allows that for the candidate
    side only, hence the two calls). A different value matches in neither direction.
    """
    if final is None or not final.strip():
        return False, "no final answer"
    try:
        forward = compare_answers(final, gold)
        backward = compare_answers(gold, final)
    except AnswerParseError as exc:
        return False, f"could not parse {final!r}: {exc}"
    if forward.match is True:
        return True, forward.reason or ""
    if backward.match is True:
        return True, f"gold is a rounding of the answer: {backward.reason or ''}".strip()
    return False, forward.reason or ""


def with_verifier(services: Services, *, enabled: bool = True) -> Services:
    """A copy of ``services`` whose settings switch the verifier on (or off), sharing the
    sandbox, so one run can score both arms."""
    sandbox = sandbox_for(services)
    copy = dataclasses.replace(
        services, settings=services.settings.model_copy(update={"verifier_enabled": enabled})
    )
    copy.verifier_sandbox = sandbox  # type: ignore[attr-defined]
    return copy


def _resolve(
    ctx: EvalContext, items: list[GoldAnswer]
) -> tuple[list[tuple[GoldAnswer, str, float | None]], list[dict[str, str]]]:
    """(item, question text, marks) for each resolvable item, and the ones that were not."""
    resolved: list[tuple[GoldAnswer, str, float | None]] = []
    problems: list[dict[str, str]] = []
    with ctx.services.sessionmaker() as session:
        all_qs = store.questions_of(session, course_id=ctx.course_id)
        by_id = {q.id: q for q in all_qs}
        docs = {
            d.id: d.filename
            for d in session.scalars(select(Document).where(Document.course_id == ctx.course_id))
        }
        by_paper_label: dict[tuple[str, str], Question] = {}
        for q in all_qs:
            by_paper_label.setdefault((docs.get(q.document_id, ""), q.label), q)
        for item in items:
            try:
                parse_answer(item.gold)
            except AnswerParseError as exc:
                problems.append(
                    {"id": item.id, "problem": f"gold {item.gold!r} does not parse: {exc}"}
                )
                continue
            if item.question:
                resolved.append((item, item.question, item.marks))
                continue
            q = None
            if item.question_id:
                q = next((x for x in all_qs if str(x.id) == item.question_id), None)
            elif item.paper and item.label:
                q = by_paper_label.get((item.paper, item.label))
            if q is None:
                where = item.question_id or f"{item.paper} {item.label}"
                problems.append({"id": item.id, "problem": f"question not found: {where}"})
                continue
            resolved.append((item, store.full_text(q, by_id), item.marks or q.marks))
    return resolved, problems


def _spend(ctx: EvalContext, spend: _Spend, started: float, before: dict[str, float]) -> None:
    d = delta(ctx.ledger(), before)
    spend.add(d["cost_usd"], time.perf_counter() - started, int(d["calls"]))


def run(ctx: EvalContext) -> dict[str, Any]:
    if ctx.options.gold is None:
        return skipped(
            "No gold answers. Pass --gold FILE (format in eval/README.md): numerical "
            "questions with their correct answers."
        )
    items = load_gold_answers(ctx.options.gold)
    resolved, problems = _resolve(ctx, items)
    if not resolved:
        return {"status": "error", "error": "No gold item could be used.", "problems": problems}

    services = ctx.services
    svc_on = with_verifier(services, enabled=True)
    with services.sessionmaker() as session:
        course = session.get(Course, ctx.course_id)
        topics = store.course_topics(session, ctx.course_id)
        session.expunge_all()
    system = lemma_answers.course_system(course, topics)
    use_baseline = ctx.options.baseline

    def tracked(purpose: str) -> TrackedLLM:
        return TrackedLLM(
            services.llm,
            services.sessionmaker,
            purpose=purpose,
            course_id=ctx.course_id,
            cache=ctx.options.cache,
        )

    spend = {
        k: _Spend()
        for k in ("rag_draft", "rag_verify", "no_rag_draft", "no_rag_verify", "plain_chat")
    }
    rows: list[dict[str, Any]] = []
    for n, (item, question, marks) in enumerate(resolved, start=1):
        ctx.say(f"answers {n}/{len(resolved)}: {item.id}")
        row: dict[str, Any] = {
            "id": item.id,
            "question": " ".join(question.split())[:300],
            "gold": item.gold,
            "arms": {},
        }

        def verify(final: str | None, context: str | None, question: str = question) -> Any:
            return verify_final(
                svc_on,
                course_id=ctx.course_id,
                question=question,
                final_answer=final,
                context=context,
                independent_check=ctx.options.independent_check or None,
            )

        # Lemma: retrieval, then draft, then (arm B) the verifier.
        b, t = ctx.ledger(), time.perf_counter()
        slides = lemma_answers.retrieve(services, ctx.course_id, question[:1500] or "q", 6)
        rag = lemma_answers.draft_answer(
            tracked("eval_rag_answer"), system, question, marks, slides
        )
        _spend(ctx, spend["rag_draft"], t, b)
        b, t = ctx.ledger(), time.perf_counter()
        rag_out = verify(rag.final_answer, rag.context)
        _spend(ctx, spend["rag_verify"], t, b)

        # No retrieval: the same model and prompt with no slides.
        b, t = ctx.ledger(), time.perf_counter()
        bare = lemma_answers.draft_answer(
            tracked("eval_no_rag_answer"), system, question, marks, []
        )
        _spend(ctx, spend["no_rag_draft"], t, b)
        b, t = ctx.ledger(), time.perf_counter()
        bare_out = verify(bare.final_answer, None)
        _spend(ctx, spend["no_rag_verify"], t, b)

        finals: dict[str, str | None] = {
            "lemma_verifier_off": rag.final_answer,
            "lemma_verifier_on": rag_out.corrected or rag.final_answer,
            "no_rag_verifier_off": bare.final_answer,
            "no_rag_verifier_on": bare_out.corrected or bare.final_answer,
        }
        if use_baseline:
            b, t = ctx.ledger(), time.perf_counter()
            finals["plain_chat"] = baseline.answer_question(ctx, question, marks).final_answer
            _spend(ctx, spend["plain_chat"], t, b)
        for arm, final in finals.items():
            ok, why = score(final, item.gold)
            row["arms"][arm] = {"final": final, "correct": ok, "reason": why}
        row["verdict"] = rag_out.verdict
        row["verifier_reason"] = rag_out.reason
        row["verifier_computed"] = rag_out.computed
        row["no_rag_verdict"] = bare_out.verdict
        rows.append(row)

    arms = [a for a in ARMS if a in rows[0]["arms"]]
    summary: dict[str, Any] = {}
    for arm in arms:
        correct = sum(r["arms"][arm]["correct"] for r in rows)
        lo, hi = wilson_interval(correct, len(rows))
        summary[arm] = {
            "correct": correct,
            "n": len(rows),
            "percent": pct(ratio(correct, len(rows))),
            "ci95_percent": [pct(lo), pct(hi)],
            "no_final_answer": sum(r["arms"][arm]["final"] in (None, "") for r in rows),
        }

    def flips(off: str, on: str) -> dict[str, int]:
        fixed = sum(1 for r in rows if not r["arms"][off]["correct"] and r["arms"][on]["correct"])
        broke = sum(1 for r in rows if r["arms"][off]["correct"] and not r["arms"][on]["correct"])
        return {"wrong_to_right": fixed, "right_to_wrong": broke}

    verdicts: dict[str, int] = {}
    for r in rows:
        key = r["verdict"] or ("not_checked" if services.settings.verifier_enabled else "off")
        verdicts[key] = verdicts.get(key, 0) + 1

    def point_diff(a: str, b: str) -> float:
        return round(summary[a]["percent"] - summary[b]["percent"], 1)

    ablations: dict[str, Any] = {
        "verifier_effect_with_rag": {
            "off": summary["lemma_verifier_off"]["percent"],
            "on": summary["lemma_verifier_on"]["percent"],
            "points": point_diff("lemma_verifier_on", "lemma_verifier_off"),
            **flips("lemma_verifier_off", "lemma_verifier_on"),
        },
        "verifier_effect_without_rag": {
            "off": summary["no_rag_verifier_off"]["percent"],
            "on": summary["no_rag_verifier_on"]["percent"],
            "points": point_diff("no_rag_verifier_on", "no_rag_verifier_off"),
            **flips("no_rag_verifier_off", "no_rag_verifier_on"),
        },
        "rag_effect_verifier_off": {
            "with_rag": summary["lemma_verifier_off"]["percent"],
            "without_rag": summary["no_rag_verifier_off"]["percent"],
            "points": point_diff("lemma_verifier_off", "no_rag_verifier_off"),
        },
        "rag_effect_verifier_on": {
            "with_rag": summary["lemma_verifier_on"]["percent"],
            "without_rag": summary["no_rag_verifier_on"]["percent"],
            "points": point_diff("lemma_verifier_on", "no_rag_verifier_on"),
        },
    }
    if "plain_chat" in summary:
        ablations["lemma_vs_plain_chat"] = {
            "lemma_verifier_on": summary["lemma_verifier_on"]["percent"],
            "plain_chat": summary["plain_chat"]["percent"],
            "points": point_diff("lemma_verifier_on", "plain_chat"),
        }

    total = _Spend()
    for s in spend.values():
        total.add(s.cost_usd, s.seconds, s.calls)
    return {
        "status": "ok",
        "n": len(rows),
        "gold_file": str(ctx.options.gold),
        "problems": problems,
        "arms": summary,
        "verifier": {
            "verdicts_with_rag": verdicts,
            "unverifiable_percent": pct(ratio(verdicts.get("unverifiable", 0), len(rows))),
            "independent_check": ctx.options.independent_check,
            "sandbox": type(sandbox_for(services)).__name__,
        },
        "ablations": ablations,
        "spend": {**{k: v.out() for k, v in spend.items()}, "total": total.out()},
        "items": rows,
        "note": (
            "Small gold sets give wide error bars (see ci95_percent). 'no final answer' counts "
            "as wrong in every arm. The verifier cannot overturn what it cannot parse or compute."
        ),
    }
