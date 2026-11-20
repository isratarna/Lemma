import math
import random

import pytest

from app.learning.bkt import (
    DEFAULT_PARAMS,
    BKTParams,
    FitConfig,
    TopicKnowledge,
    fit_bkt,
    log_likelihood,
    mastery,
    p_correct,
    posterior,
    trace,
    update,
)

P = BKTParams(p_init=0.2, p_learn=0.1, p_slip=0.1, p_guess=0.2)


def test_default_params_match_docs() -> None:
    assert P == DEFAULT_PARAMS


def test_correct_update_hand_computed() -> None:
    # posterior = 0.2*0.9 / (0.2*0.9 + 0.8*0.2) = 0.18/0.34; then + (1 - post) * 0.1
    post = 0.18 / 0.34
    assert posterior(0.2, True, P) == pytest.approx(post)
    assert update(0.2, True, P) == pytest.approx(post + (1 - post) * 0.1)
    assert update(0.2, True, P) == pytest.approx(0.576470588, abs=1e-8)


def test_incorrect_update_hand_computed() -> None:
    # posterior = 0.2*0.1 / (0.2*0.1 + 0.8*0.8) = 0.02/0.66
    post = 0.02 / 0.66
    assert posterior(0.2, False, P) == pytest.approx(post)
    assert update(0.2, False, P) == pytest.approx(0.127272727, abs=1e-8)


def test_half_credit_is_uninformative_with_symmetric_params() -> None:
    # With these params P(evidence | known) = P(evidence | unknown) = 0.5 at credit 0.5,
    # so only the learning transition moves mastery: 0.2 + 0.8 * 0.1.
    assert posterior(0.2, 0.5, P) == pytest.approx(0.2)
    assert update(0.2, 0.5, P) == pytest.approx(0.28)


def test_two_step_sequences_hand_computed() -> None:
    assert mastery([True, True], P) == pytest.approx(0.873684211, abs=1e-8)
    assert mastery([True, False], P) == pytest.approx(0.230860534, abs=1e-8)
    assert mastery([], P) == pytest.approx(P.p_init)


def test_monotone_in_outcome_and_prior() -> None:
    for p in (0.01, 0.2, 0.5, 0.9, 0.99):
        credits = [update(p, c / 10, P) for c in range(11)]
        assert credits == sorted(credits)
        assert update(p, True, P) > update(p, False, P)
    priors = [update(p / 20, True, P) for p in range(1, 20)]
    assert priors == sorted(priors)


def test_streak_of_correct_answers_increases_mastery() -> None:
    steps = trace([True] * 8, P)
    values = [s.p_known_after for s in steps]
    assert values == sorted(values)
    assert values[-1] > 0.95
    assert steps[0].p_correct_predicted == pytest.approx(p_correct(P.p_init, P))


def test_topic_knowledge_roundtrip_and_mastered() -> None:
    k = TopicKnowledge.new("t1", P)
    for outcome in (True, True, 0.75, True, True, True):
        k = k.observe(outcome, P)
    assert k.attempts == 6
    assert k.credit_total == pytest.approx(5.75)
    assert k.is_mastered()
    assert TopicKnowledge.from_dict(k.to_dict()) == k


@pytest.mark.parametrize("bad", [-0.1, 1.5, math.nan, math.inf])
def test_bad_credit_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="credit"):
        update(0.5, bad, P)


def test_params_validation() -> None:
    with pytest.raises(ValueError, match="p_slip"):
        BKTParams(p_slip=0.0)
    with pytest.raises(ValueError, match=r"p_slip \+ p_guess"):
        BKTParams(p_slip=0.6, p_guess=0.5)
    assert BKTParams.from_dict(P.to_dict()) == P


def simulate(params: BKTParams, students: int, attempts: int, seed: int) -> list[list[bool]]:
    rng = random.Random(seed)  # noqa: S311 - synthetic data, not crypto
    data = []
    for _ in range(students):
        known = rng.random() < params.p_init
        seq = []
        for _ in range(attempts):
            seq.append(rng.random() > params.p_slip if known else rng.random() < params.p_guess)
            if not known and rng.random() < params.p_learn:
                known = True
        data.append(seq)
    return data


@pytest.mark.parametrize(
    ("true", "seed"),
    [
        (BKTParams(0.3, 0.15, 0.08, 0.25), 1),
        (BKTParams(0.1, 0.25, 0.15, 0.15), 2),
    ],
)
def test_fit_recovers_parameters(true: BKTParams, seed: int) -> None:
    data = simulate(true, students=500, attempts=10, seed=seed)
    result = fit_bkt(data)
    assert result.converged
    assert result.n_sequences == 500
    assert result.n_observations == 5000
    fitted = result.params
    assert fitted.p_init == pytest.approx(true.p_init, abs=0.05)
    assert fitted.p_learn == pytest.approx(true.p_learn, abs=0.05)
    assert fitted.p_slip == pytest.approx(true.p_slip, abs=0.04)
    assert fitted.p_guess == pytest.approx(true.p_guess, abs=0.05)
    # The MAP fit explains the data better than the prior defaults do.
    assert result.log_likelihood > log_likelihood(DEFAULT_PARAMS, data)


def test_fit_without_data_returns_prior_modes() -> None:
    result = fit_bkt([])
    assert result.params == DEFAULT_PARAMS
    assert result.n_observations == 0
    assert fit_bkt([[], []]).params == DEFAULT_PARAMS


def test_fit_respects_clamps_on_degenerate_data() -> None:
    cfg = FitConfig()
    result = fit_bkt([[True] * 6] * 40, cfg)
    p = result.params
    assert cfg.bounds_init[0] <= p.p_init <= cfg.bounds_init[1]
    assert cfg.bounds_learn[0] <= p.p_learn <= cfg.bounds_learn[1]
    assert cfg.bounds_slip[0] <= p.p_slip <= cfg.bounds_slip[1]
    assert cfg.bounds_guess[0] <= p.p_guess <= cfg.bounds_guess[1]
    assert p.p_init > 0.5  # everyone gets it right from the start


def test_fit_with_little_data_stays_near_prior() -> None:
    p = fit_bkt([[True, False, True]]).params
    assert abs(p.p_slip - DEFAULT_PARAMS.p_slip) < 0.1
    assert abs(p.p_guess - DEFAULT_PARAMS.p_guess) < 0.15


def test_fit_accepts_partial_credit_and_is_deterministic() -> None:
    data = [[0.0, 0.5, 0.5, 1.0, 1.0], [0.25, 0.75, 1.0], [1.0, 1.0, 0.5]]
    a, b = fit_bkt(data), fit_bkt(data)
    assert a == b
    assert math.isfinite(a.log_likelihood)


def test_fit_rejects_empty_starts() -> None:
    with pytest.raises(ValueError, match="starts"):
        fit_bkt([[True]], FitConfig(starts=()))
