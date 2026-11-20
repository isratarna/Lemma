"""Study-gain model shared by the planner and triage mode.

Mastery approaches 1 exponentially with study time (diminishing returns)::

    m(t) = 1 - (1 - m0) * exp(-t / tau)

``tau`` (hours) comes from the estimated ``hours_to_learn``: the hours a student starting from
zero needs to reach ``LEARN_TARGET`` mastery, so ``tau = hours_to_learn / ln(1 / (1 - target))``.

The marginal value of the next hour on a topic is then

    d(marks)/dt = exam_weight * (1 - mastery) * learnability,   learnability = 1 / tau

which is the "weight x (1 - mastery) x learnability" rule. Because the gain is concave in time,
handing out time in small blocks to whichever topic has the highest marginal value is optimal for
independent topics (it is water-filling); prerequisites are handled on top of that in the
planner.
"""

from __future__ import annotations

import math

LEARN_TARGET = 0.9
"""``hours_to_learn`` means: hours from zero to this mastery."""


def time_constant(hours_to_learn: float, learn_target: float = LEARN_TARGET) -> float:
    """tau in hours. ``hours_to_learn`` must be > 0."""
    if not math.isfinite(hours_to_learn) or hours_to_learn <= 0:
        raise ValueError(f"hours_to_learn must be a positive number, got {hours_to_learn!r}")
    return hours_to_learn / math.log(1.0 / (1.0 - learn_target))


def learnability(hours_to_learn: float) -> float:
    """Fraction of the remaining gap closed per hour, at the margin (1 / tau)."""
    return 1.0 / time_constant(hours_to_learn)


def mastery_after(mastery: float, hours: float, tau: float) -> float:
    return 1.0 - (1.0 - mastery) * math.exp(-max(hours, 0.0) / tau)


def hours_to_reach(mastery: float, target: float, tau: float) -> float:
    """Hours of study to lift ``mastery`` to ``target`` (0 if already there)."""
    if mastery >= target:
        return 0.0
    return tau * math.log((1.0 - mastery) / (1.0 - target))


def marks_per_hour(exam_weight: float, mastery: float, tau: float) -> float:
    """Marginal expected marks (as a fraction of the paper) per hour of study."""
    return exam_weight * (1.0 - mastery) / tau


def block_gain(exam_weight: float, mastery: float, hours: float, tau: float) -> float:
    """Expected marks (fraction of the paper) gained by ``hours`` of study."""
    return exam_weight * (mastery_after(mastery, hours, tau) - mastery)
