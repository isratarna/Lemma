"""Learner model and planning algorithms: pure functions and dataclasses, no DB, no LLM.

Modules:

* ``bkt``: Bayesian Knowledge Tracing, per-topic mastery and parameter fitting.
* ``srs``: FSRS spaced-repetition scheduling (wrapping py-fsrs) and the mistake bank.
* ``trends``: past-paper topic analytics, next-exam prediction and its backtest.
* ``gain``: the study-gain model shared by the planner and triage.
* ``planner``: the day-by-day study plan up to exam day.
* ``triage``: "N days, H hours" ranked list with a cut-off line.

See README.md in this folder.
"""

from app.learning.bkt import (
    DEFAULT_PARAMS,
    MASTERY_THRESHOLD,
    BetaPrior,
    BKTParams,
    FitConfig,
    FitResult,
    TopicKnowledge,
    TraceStep,
    fit_bkt,
    log_likelihood,
    mastery,
    p_correct,
    posterior,
    trace,
    update,
)
from app.learning.planner import (
    BlockKind,
    DayPlan,
    PlanBlock,
    PlannerConfig,
    PlanTopic,
    StudyPlan,
    build_plan,
)
from app.learning.srs import (
    CardPhase,
    CardState,
    CaughtMistake,
    FSRSConfig,
    FSRSScheduler,
    Grade,
    MistakeCard,
    MistakeSource,
    ReviewOutcome,
    Scheduler,
    due_counts_by_day,
    mistake_card_id,
    mistake_to_card,
)
from app.learning.trends import (
    BacktestFold,
    BacktestResult,
    PaperQuestion,
    TopicTrend,
    TrendDirection,
    TrendReport,
    analyse_trends,
    backtest_topic_prediction,
)
from app.learning.triage import TriageEntry, TriageItem, TriageResult, slide_items, triage

__all__ = [
    "DEFAULT_PARAMS",
    "MASTERY_THRESHOLD",
    "BKTParams",
    "BacktestFold",
    "BacktestResult",
    "BetaPrior",
    "BlockKind",
    "CardPhase",
    "CardState",
    "CaughtMistake",
    "DayPlan",
    "FSRSConfig",
    "FSRSScheduler",
    "FitConfig",
    "FitResult",
    "Grade",
    "MistakeCard",
    "MistakeSource",
    "PaperQuestion",
    "PlanBlock",
    "PlanTopic",
    "PlannerConfig",
    "ReviewOutcome",
    "Scheduler",
    "StudyPlan",
    "TopicKnowledge",
    "TopicTrend",
    "TraceStep",
    "TrendDirection",
    "TrendReport",
    "TriageEntry",
    "TriageItem",
    "TriageResult",
    "analyse_trends",
    "backtest_topic_prediction",
    "build_plan",
    "due_counts_by_day",
    "fit_bkt",
    "log_likelihood",
    "mastery",
    "mistake_card_id",
    "mistake_to_card",
    "p_correct",
    "posterior",
    "slide_items",
    "trace",
    "triage",
    "update",
]
