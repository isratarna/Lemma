"""Question -> topic mapping evaluation (PLAN.md section 5: ~150 hand-labelled questions).

Pure functions: gold labels and predictions in, metrics out. Multi-label, so several views:

- ``exact_match``: predicted topic set == gold set (subset accuracy).
- ``top1_accuracy``: the most confident prediction is one of the gold topics. For
  single-topic questions this is plain accuracy, the headline number.
- ``jaccard``: mean size of (pred and gold) / size of (pred or gold) per question.
- micro precision / recall / F1: pooled over every (question, topic) decision.
- macro precision / recall / F1: per topic, then averaged over every topic that appears in
  the gold labels or the predictions (a topic with no predictions scores 0 precision, like
  scikit-learn's ``zero_division=0``).

Questions without gold labels are not scored. A gold question with no prediction counts as
an empty prediction (it costs recall, and top-1 accuracy).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class TopicScore:
    topic_id: str
    support: int
    """Gold questions with this topic."""
    predicted: int
    true_positives: int
    precision: float
    recall: float
    f1: float


@dataclass(frozen=True, slots=True)
class MappingEval:
    n_questions: int
    n_predicted: int
    """Gold questions that got at least one predicted topic."""
    exact_match: float
    top1_accuracy: float
    jaccard: float
    micro_precision: float
    micro_recall: float
    micro_f1: float
    macro_precision: float
    macro_recall: float
    macro_f1: float
    per_topic: tuple[TopicScore, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _f1(p: float, r: float) -> float:
    return 2 * p * r / (p + r) if p + r > 0 else 0.0


def _div(a: float, b: float) -> float:
    return a / b if b else 0.0


def evaluate_mapping(
    gold: Mapping[str, Iterable[str]],
    predicted: Mapping[str, Sequence[str]],
) -> MappingEval:
    """Score ``predicted`` (question id -> topic ids, most confident first) against ``gold``
    (question id -> topic ids). Only questions with a non-empty gold set are scored."""
    items = [(qid, set(topics)) for qid, topics in gold.items()]
    items = [(qid, g) for qid, g in items if g]
    n = len(items)
    exact = top1 = jac = 0.0
    tp_all = pred_all = gold_all = 0
    support: dict[str, int] = {}
    pred_count: dict[str, int] = {}
    tp_count: dict[str, int] = {}
    n_pred = 0
    for qid, g in items:
        ranked = list(dict.fromkeys(predicted.get(qid, ())))
        p = set(ranked)
        n_pred += bool(p)
        exact += p == g
        top1 += bool(ranked) and ranked[0] in g
        jac += _div(len(p & g), len(p | g))
        tp_all += len(p & g)
        pred_all += len(p)
        gold_all += len(g)
        for t in g:
            support[t] = support.get(t, 0) + 1
        for t in p:
            pred_count[t] = pred_count.get(t, 0) + 1
            if t in g:
                tp_count[t] = tp_count.get(t, 0) + 1

    per_topic: list[TopicScore] = []
    for t in sorted(set(support) | set(pred_count)):
        tp = tp_count.get(t, 0)
        prec = _div(tp, pred_count.get(t, 0))
        rec = _div(tp, support.get(t, 0))
        per_topic.append(
            TopicScore(t, support.get(t, 0), pred_count.get(t, 0), tp, prec, rec, _f1(prec, rec))
        )
    micro_p, micro_r = _div(tp_all, pred_all), _div(tp_all, gold_all)
    k = len(per_topic)
    return MappingEval(
        n_questions=n,
        n_predicted=n_pred,
        exact_match=_div(exact, n),
        top1_accuracy=_div(top1, n),
        jaccard=_div(jac, n),
        micro_precision=micro_p,
        micro_recall=micro_r,
        micro_f1=_f1(micro_p, micro_r),
        macro_precision=_div(sum(s.precision for s in per_topic), k),
        macro_recall=_div(sum(s.recall for s in per_topic), k),
        macro_f1=_div(sum(s.f1 for s in per_topic), k),
        per_topic=tuple(per_topic),
    )
