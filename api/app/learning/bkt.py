"""Bayesian Knowledge Tracing (BKT): one hidden "knows it / doesn't yet" state per topic.

Why BKT first (PLAN.md section 3, weeks 7-9):

* Four parameters per topic, each with a plain-English meaning (prior knowledge, learning rate,
  slip, guess), so the app can say "we think you know this with 72% probability" and defend it.
* Closed-form updates after every attempt: no training run, no GPU, works from the first answer.
* Works with the handful of attempts per topic a student makes in exam week. Deep Knowledge
  Tracing, PFA or IRT need far more data per student and per item before they beat BKT.
* A well-known baseline (Corbett & Anderson, 1995), so the write-up can compare later models
  against it. Anything that outputs a per-topic mastery probability can replace it later
  without changing the planner or triage code.

Model (standard BKT, no forgetting). ``L_t`` is "the topic is known before attempt t".

* ``P(L_1) = p_init``
* ``P(correct | known) = 1 - p_slip``, ``P(correct | not known) = p_guess``
* After each attempt, Bayes on the evidence, then the learning transition
  ``P(L_{t+1}) = P(L_t | evidence) + (1 - P(L_t | evidence)) * p_learn``.

Partial credit ``c`` in [0, 1] is treated as *virtual evidence*: the likelihood of the
observation is ``c * P(correct | state) + (1 - c) * P(incorrect | state)``. It reduces to the
binary rule at ``c = 0`` and ``c = 1``, and mastery is monotone in ``c``. The same likelihood is
used by the EM fit, so updates and fitting agree.

Fitting: MAP expectation-maximisation (Baum-Welch on the 2-state HMM) with Beta priors on each
parameter and hard clamps, restarted from a small grid of starting points. The priors keep a
topic with little data near sensible defaults; the clamps (slip <= 0.3, guess <= 0.4) stop the
well-known degenerate solutions where "knowing" makes a correct answer *less* likely.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

Outcome = bool | float
"""A graded attempt: ``True``/``False``, or a partial-credit fraction in [0, 1]."""

MASTERY_THRESHOLD = 0.95
"""Conventional BKT cut-off for "mastered"."""

_EPS = 1e-12


def as_credit(outcome: Outcome) -> float:
    """Normalise an outcome to a credit in [0, 1]. Raises ``ValueError`` on bad input."""
    if isinstance(outcome, bool):
        return 1.0 if outcome else 0.0
    credit = float(outcome)
    if not math.isfinite(credit) or not 0.0 <= credit <= 1.0:
        raise ValueError(f"credit must be a finite number in [0, 1], got {outcome!r}")
    return credit


def _check_prob(name: str, value: float) -> None:
    if not math.isfinite(value) or not 0.0 < value < 1.0:
        raise ValueError(f"{name} must be strictly between 0 and 1, got {value!r}")


@dataclass(frozen=True, slots=True)
class BKTParams:
    """Per-topic BKT parameters. All are probabilities strictly inside (0, 1)."""

    p_init: float = 0.2
    p_learn: float = 0.1
    p_slip: float = 0.1
    p_guess: float = 0.2

    def __post_init__(self) -> None:
        for name in ("p_init", "p_learn", "p_slip", "p_guess"):
            _check_prob(name, getattr(self, name))
        if self.p_slip + self.p_guess >= 1.0:
            raise ValueError(
                "p_slip + p_guess must be < 1, otherwise knowing the topic would not make a "
                "correct answer more likely"
            )

    def to_dict(self) -> dict[str, float]:
        return {
            "p_init": self.p_init,
            "p_learn": self.p_learn,
            "p_slip": self.p_slip,
            "p_guess": self.p_guess,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BKTParams:
        return cls(
            p_init=float(data["p_init"]),
            p_learn=float(data["p_learn"]),
            p_slip=float(data["p_slip"]),
            p_guess=float(data["p_guess"]),
        )


DEFAULT_PARAMS = BKTParams()
"""Used for a topic with no fitted parameters. Equal to the modes of the default fit priors."""


def _likelihoods(params: BKTParams, credit: float) -> tuple[float, float]:
    """(P(evidence | known), P(evidence | not known)) for a credit in [0, 1]."""
    lik_known = credit * (1.0 - params.p_slip) + (1.0 - credit) * params.p_slip
    lik_unknown = credit * params.p_guess + (1.0 - credit) * (1.0 - params.p_guess)
    return lik_known, lik_unknown


def p_correct(p_known: float, params: BKTParams = DEFAULT_PARAMS) -> float:
    """Predicted probability that the next attempt is correct."""
    return p_known * (1.0 - params.p_slip) + (1.0 - p_known) * params.p_guess


def posterior(p_known: float, outcome: Outcome, params: BKTParams = DEFAULT_PARAMS) -> float:
    """P(known | this attempt), before the learning transition."""
    credit = as_credit(outcome)
    lik_known, lik_unknown = _likelihoods(params, credit)
    num = p_known * lik_known
    den = num + (1.0 - p_known) * lik_unknown
    return num / den if den > 0 else p_known


def update(p_known: float, outcome: Outcome, params: BKTParams = DEFAULT_PARAMS) -> float:
    """P(known before the next attempt), given this attempt: evidence, then learning."""
    post = posterior(p_known, outcome, params)
    return post + (1.0 - post) * params.p_learn


@dataclass(frozen=True, slots=True)
class TraceStep:
    """One attempt in a trace: the prediction made before it and the mastery after it."""

    credit: float
    p_correct_predicted: float
    p_known_before: float
    p_known_after: float


def trace(
    outcomes: Iterable[Outcome],
    params: BKTParams = DEFAULT_PARAMS,
    p_start: float | None = None,
) -> list[TraceStep]:
    """Run BKT over a sequence of attempts (oldest first)."""
    p = params.p_init if p_start is None else p_start
    steps: list[TraceStep] = []
    for outcome in outcomes:
        credit = as_credit(outcome)
        nxt = update(p, credit, params)
        steps.append(TraceStep(credit, p_correct(p, params), p, nxt))
        p = nxt
    return steps


def mastery(
    outcomes: Iterable[Outcome],
    params: BKTParams = DEFAULT_PARAMS,
    p_start: float | None = None,
) -> float:
    """Mastery probability P(known) after the given attempts (``p_init`` if there are none)."""
    p = params.p_init if p_start is None else p_start
    for outcome in outcomes:
        p = update(p, outcome, params)
    return p


@dataclass(frozen=True, slots=True)
class TopicKnowledge:
    """Persistable per-student, per-topic BKT state. Immutable: ``observe`` returns a new one."""

    topic_id: str
    p_known: float
    attempts: int = 0
    credit_total: float = 0.0

    @classmethod
    def new(cls, topic_id: str, params: BKTParams = DEFAULT_PARAMS) -> TopicKnowledge:
        return cls(topic_id=topic_id, p_known=params.p_init)

    def observe(self, outcome: Outcome, params: BKTParams = DEFAULT_PARAMS) -> TopicKnowledge:
        credit = as_credit(outcome)
        return TopicKnowledge(
            topic_id=self.topic_id,
            p_known=update(self.p_known, credit, params),
            attempts=self.attempts + 1,
            credit_total=self.credit_total + credit,
        )

    def is_mastered(self, threshold: float = MASTERY_THRESHOLD) -> bool:
        return self.p_known >= threshold

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic_id": self.topic_id,
            "p_known": self.p_known,
            "attempts": self.attempts,
            "credit_total": self.credit_total,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TopicKnowledge:
        return cls(
            topic_id=str(data["topic_id"]),
            p_known=float(data["p_known"]),
            attempts=int(data.get("attempts", 0)),
            credit_total=float(data.get("credit_total", 0.0)),
        )


# --------------------------------------------------------------------------------------------
# Fitting
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BetaPrior:
    """Beta(alpha, beta) prior. With alpha, beta >= 1 the MAP estimate is well defined."""

    alpha: float
    beta: float

    def __post_init__(self) -> None:
        if self.alpha < 1.0 or self.beta < 1.0:
            raise ValueError("alpha and beta must be >= 1 for a MAP estimate")

    @property
    def mode(self) -> float:
        total = self.alpha + self.beta - 2.0
        return 0.5 if total <= 0 else (self.alpha - 1.0) / total

    def log_density(self, x: float) -> float:
        """Unnormalised log density."""
        return (self.alpha - 1.0) * math.log(x) + (self.beta - 1.0) * math.log(1.0 - x)


@dataclass(frozen=True, slots=True)
class FitConfig:
    """Priors, clamps and EM settings. Defaults are weak (worth ~5-10 attempts of evidence)."""

    prior_init: BetaPrior = field(default_factory=lambda: BetaPrior(2.0, 5.0))  # mode 0.2
    prior_learn: BetaPrior = field(default_factory=lambda: BetaPrior(2.0, 10.0))  # mode 0.1
    prior_slip: BetaPrior = field(default_factory=lambda: BetaPrior(2.0, 10.0))  # mode 0.1
    prior_guess: BetaPrior = field(default_factory=lambda: BetaPrior(2.0, 5.0))  # mode 0.2
    bounds_init: tuple[float, float] = (0.01, 0.95)
    bounds_learn: tuple[float, float] = (0.01, 0.6)
    bounds_slip: tuple[float, float] = (0.01, 0.3)
    bounds_guess: tuple[float, float] = (0.01, 0.4)
    max_iter: int = 300
    tol: float = 1e-7
    starts: tuple[BKTParams, ...] = (
        BKTParams(0.2, 0.1, 0.1, 0.2),
        BKTParams(0.5, 0.3, 0.05, 0.1),
        BKTParams(0.1, 0.05, 0.2, 0.3),
        BKTParams(0.4, 0.2, 0.15, 0.25),
        BKTParams(0.7, 0.1, 0.1, 0.3),
    )


DEFAULT_FIT_CONFIG = FitConfig()


@dataclass(frozen=True, slots=True)
class FitResult:
    params: BKTParams
    log_likelihood: float
    log_posterior: float
    iterations: int
    converged: bool
    n_sequences: int
    n_observations: int


def _clamp(x: float, bounds: tuple[float, float]) -> float:
    return min(max(x, bounds[0]), bounds[1])


def _prepare(sequences: Iterable[Iterable[Outcome]]) -> list[list[float]]:
    out = [[as_credit(o) for o in seq] for seq in sequences]
    return [seq for seq in out if seq]


def _forward_backward(
    params: BKTParams, seq: Sequence[float]
) -> tuple[list[float], list[float], float]:
    """Return (gamma_known[t], xi_learn[t], log_likelihood) for one sequence.

    ``gamma_known[t]`` is P(L_t = known | all evidence). ``xi_learn[t]`` (length T - 1) is
    P(L_t = unknown, L_{t+1} = known | all evidence). Scaled forward-backward on 2 states.
    """
    n = len(seq)
    t_learn = params.p_learn
    liks = [_likelihoods(params, c) for c in seq]

    # Forward pass. alpha[t] = (unknown, known), normalised; scale[t] = normaliser.
    alpha: list[tuple[float, float]] = []
    log_lik = 0.0
    prior_u, prior_k = 1.0 - params.p_init, params.p_init
    for t in range(n):
        lk, lu = liks[t]
        au, ak = prior_u * lu, prior_k * lk
        s = au + ak
        s = max(s, _EPS)
        log_lik += math.log(s)
        au, ak = au / s, ak / s
        alpha.append((au, ak))
        prior_u, prior_k = au * (1.0 - t_learn), ak + au * t_learn

    # Backward pass with the same scaling convention (beta normalised per step).
    beta: list[tuple[float, float]] = [(1.0, 1.0)] * n
    for t in range(n - 2, -1, -1):
        lk, lu = liks[t + 1]
        bu_next, bk_next = beta[t + 1]
        bu = (1.0 - t_learn) * lu * bu_next + t_learn * lk * bk_next
        bk = lk * bk_next
        s = max(bu + bk, _EPS)
        beta[t] = (bu / s, bk / s)

    gamma_known: list[float] = []
    for t in range(n):
        au, ak = alpha[t]
        bu, bk = beta[t]
        gu, gk = au * bu, ak * bk
        gamma_known.append(gk / max(gu + gk, _EPS))

    xi_learn: list[float] = []
    for t in range(n - 1):
        au, ak = alpha[t]
        lk, lu = liks[t + 1]
        bu_next, bk_next = beta[t + 1]
        uu = au * (1.0 - t_learn) * lu * bu_next
        uk = au * t_learn * lk * bk_next
        kk = ak * lk * bk_next
        xi_learn.append(uk / max(uu + uk + kk, _EPS))

    return gamma_known, xi_learn, log_lik


def log_likelihood(params: BKTParams, sequences: Iterable[Iterable[Outcome]]) -> float:
    """Log-likelihood of attempt sequences (one per student, oldest first) under ``params``."""
    return sum(_forward_backward(params, seq)[2] for seq in _prepare(sequences))


def _log_prior(params: BKTParams, cfg: FitConfig) -> float:
    return (
        cfg.prior_init.log_density(params.p_init)
        + cfg.prior_learn.log_density(params.p_learn)
        + cfg.prior_slip.log_density(params.p_slip)
        + cfg.prior_guess.log_density(params.p_guess)
    )


def _map(num: float, den: float, prior: BetaPrior, bounds: tuple[float, float]) -> float:
    value = (num + prior.alpha - 1.0) / (den + prior.alpha + prior.beta - 2.0)
    return _clamp(value, bounds)


def _em_step(params: BKTParams, data: list[list[float]], cfg: FitConfig) -> tuple[BKTParams, float]:
    init_num = learn_num = learn_den = 0.0
    slip_num = slip_den = guess_num = guess_den = 0.0
    total_ll = 0.0
    s, g = params.p_slip, params.p_guess
    for seq in data:
        gamma, xi, ll = _forward_backward(params, seq)
        total_ll += ll
        init_num += gamma[0]
        for t, c in enumerate(seq):
            gk = gamma[t]
            gu = 1.0 - gk
            # Posterior that the (latent) response was wrong given known, and right given not.
            p_wrong_known = (1.0 - c) * s / max(c * (1.0 - s) + (1.0 - c) * s, _EPS)
            p_right_unknown = c * g / max(c * g + (1.0 - c) * (1.0 - g), _EPS)
            slip_num += gk * p_wrong_known
            slip_den += gk
            guess_num += gu * p_right_unknown
            guess_den += gu
            if t < len(seq) - 1:
                learn_num += xi[t]
                learn_den += gu
    new = BKTParams(
        p_init=_map(init_num, float(len(data)), cfg.prior_init, cfg.bounds_init),
        p_learn=_map(learn_num, learn_den, cfg.prior_learn, cfg.bounds_learn),
        p_slip=_map(slip_num, slip_den, cfg.prior_slip, cfg.bounds_slip),
        p_guess=_map(guess_num, guess_den, cfg.prior_guess, cfg.bounds_guess),
    )
    return new, total_ll


def _clamped_start(start: BKTParams, cfg: FitConfig) -> BKTParams:
    return BKTParams(
        p_init=_clamp(start.p_init, cfg.bounds_init),
        p_learn=_clamp(start.p_learn, cfg.bounds_learn),
        p_slip=_clamp(start.p_slip, cfg.bounds_slip),
        p_guess=_clamp(start.p_guess, cfg.bounds_guess),
    )


def fit_bkt(
    sequences: Iterable[Iterable[Outcome]], config: FitConfig = DEFAULT_FIT_CONFIG
) -> FitResult:
    """Fit one topic's parameters from attempt logs: one sequence per student, oldest first.

    MAP-EM from each start in ``config.starts``; the result with the highest log posterior wins.
    With no data the prior modes are returned (which equal ``DEFAULT_PARAMS`` by default).
    Deterministic.
    """
    if not config.starts:
        raise ValueError("config.starts must contain at least one starting point")
    data = _prepare(sequences)
    n_obs = sum(len(s) for s in data)
    if not data:
        params = BKTParams(
            p_init=_clamp(config.prior_init.mode, config.bounds_init),
            p_learn=_clamp(config.prior_learn.mode, config.bounds_learn),
            p_slip=_clamp(config.prior_slip.mode, config.bounds_slip),
            p_guess=_clamp(config.prior_guess.mode, config.bounds_guess),
        )
        return FitResult(params, 0.0, _log_prior(params, config), 0, True, 0, 0)

    best: FitResult | None = None
    for start in config.starts:
        params = _clamped_start(start, config)
        prev_lp = -math.inf
        converged = False
        iterations = 0
        for iterations in range(1, config.max_iter + 1):  # noqa: B007 - used after the loop
            new_params, ll_old = _em_step(params, data, config)
            lp_old = ll_old + _log_prior(params, config)
            params = new_params
            if abs(lp_old - prev_lp) < config.tol:
                converged = True
                break
            prev_lp = lp_old
        ll = log_likelihood(params, data)
        lp = ll + _log_prior(params, config)
        result = FitResult(params, ll, lp, iterations, converged, len(data), n_obs)
        if best is None or result.log_posterior > best.log_posterior + 1e-9:
            best = result
    return best  # type: ignore[return-value]  # non-None: config.starts is non-empty
