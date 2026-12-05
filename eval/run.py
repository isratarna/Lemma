"""Run the evaluation: ``python -m eval.run --course <id> ...`` (from the repo root, with the
api venv).

Why in-process, against the database, and not over HTTP: the harness has to do things the API
does not offer. It switches the verifier on and off inside one run, swaps in the plain-chat
baseline and a scripted model, reads the usage ledger directly, and applies gold labels in a
transaction it then rolls back. Through HTTP each of those would need a server restart with
different settings, or a new endpoint. It does use the app's own code for every measurement
(coverage, mapping eval, trends, retrieval, answer drafting, the verifier), so the numbers are
the product's. The ``--fixture`` mode builds its course through the real HTTP routes.

Outputs go to ``eval/results/<timestamp>/``: ``report.md``, ``report.json`` and, for the
hand-judged citation sample, ``citations.csv`` plus ``citations_key.json``.
"""

import argparse
import json
import shlex
import sys
import traceback
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval import REPO_DIR
from eval.context import SECTIONS, EvalContext, Options
from eval.formats import FormatError
from eval.report import render_markdown
from eval.stages import (
    answers,
    backtest,
    baseline,
    citations,
    cost,
    coverage,
    mapping,
    ocr,
    overview,
)

RESULTS_DIR = REPO_DIR / "eval" / "results"

# Cheap, offline sections first; the LLM-spending ones next; cost last so it sees everything.
STAGES: tuple[tuple[str, Callable[[EvalContext], dict[str, Any]]], ...] = (
    ("overview", overview.run),
    ("coverage", coverage.run),
    ("mapping", mapping.run),
    ("backtest", backtest.run),
    ("ocr", ocr.run),
    ("baseline", baseline.run),
    ("answers", answers.run),
    ("citations", citations.run),
    ("cost", cost.run),
)


def run_eval(ctx: EvalContext, *, command: str = "") -> dict[str, Any]:
    """Run every wanted section and return the report dict. A failing section is recorded
    as an error and does not stop the others."""
    ctx.shared["ledger_before"] = ctx.ledger()
    sections: dict[str, Any] = {}
    for name, fn in STAGES:
        if name != "overview" and not ctx.options.wants(name):
            sections[name] = {"status": "skipped", "reason": "Not selected (--only / --skip)."}
            continue
        ctx.say(f"== {name}")
        try:
            sections[name] = fn(ctx)
        except FormatError as exc:
            sections[name] = {"status": "error", "error": str(exc)}
        except Exception as exc:  # one broken section must not lose the others
            ctx.say(traceback.format_exc())
            sections[name] = {
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
            }
    overview_ = sections["overview"]
    return {
        "meta": {
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "course_id": str(ctx.course_id),
            "course_title": overview_.get("course_title", ""),
            "llm": overview_.get("llm", {}),
            "command": command,
            "options": {
                k: (str(v) if isinstance(v, Path) else sorted(v) if isinstance(v, frozenset) else v)
                for k, v in vars(ctx.options).items()
            },
        },
        "warnings": overview_.get("warnings", []),
        "sections": sections,
    }


def write_report(report: dict[str, Any], run_dir: Path) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.json").write_text(
        json.dumps(report, indent=2, default=str, ensure_ascii=False), encoding="utf-8"
    )
    (run_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")


def new_run_dir(base: Path = RESULTS_DIR) -> Path:
    stamp = datetime.now(UTC).strftime("%Y-%m-%d_%H%M%S")
    path = base / stamp
    n = 1
    while path.exists():
        n += 1
        path = base / f"{stamp}-{n}"
    return path


def score_citations(run_dir: Path, judgements: Path | None = None) -> dict[str, Any]:
    """Score the judged ``citations.csv`` of an earlier run and rewrite its reports."""
    report_path = Path(run_dir) / "report.json"
    if not report_path.is_file():
        raise FileNotFoundError(f"{report_path} not found: is {run_dir} an evaluation run folder?")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    section = report["sections"].get("citations")
    if not section or section.get("status") != "ok":
        raise ValueError("That run has no citation sample to score (see its report).")
    section["scored"] = citations.score_run(Path(run_dir), judgements)
    write_report(report, Path(run_dir))
    return report


# -- services for a real course --------------------------------------------------------------


def make_services(*, offline: bool = False) -> Any:
    from app.config import get_settings
    from app.db import make_engine, make_sessionmaker
    from app.services import build_services

    settings = get_settings()
    if offline:
        settings = settings.model_copy(
            update={
                "ai_provider": "fake",
                "ai_backends": "",
                "anthropic_api_key": None,
                "embedder": "local",
                "voyage_api_key": None,
            }
        )
    engine = make_engine(settings.database_url)
    return build_services(settings, engine, make_sessionmaker(engine))


def _csv_set(value: str | None, flag: str) -> frozenset[str] | None:
    if not value:
        return None
    names = frozenset(part.strip() for part in value.split(",") if part.strip())
    unknown = sorted(names - set(SECTIONS))
    if unknown:
        raise SystemExit(f"{flag}: unknown section(s) {unknown}; choose from {list(SECTIONS)}")
    return names


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m eval.run",
        description="Evaluate Lemma on a course (PLAN.md section 5). Real numbers need a real "
        "API key and your own hand-labelled data: see eval/README.md.",
    )
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--course", metavar="UUID", help="course id in the local database")
    target.add_argument(
        "--fixture",
        action="store_true",
        help="build and evaluate the synthetic offline course (a smoke test of the harness)",
    )
    target.add_argument(
        "--score-citations",
        metavar="RUN_DIR",
        help="score the judged citations.csv of an earlier run and update its report",
    )
    p.add_argument("--labels", type=Path, help="gold topic labels JSON")
    p.add_argument("--gold", type=Path, help="gold answers JSON")
    p.add_argument("--ocr-gt", type=Path, help="directory of ground-truth page texts")
    p.add_argument("--judgements", type=Path, help="with --score-citations: a CSV elsewhere")
    p.add_argument("--k", type=int, default=3, help="backtest: topics predicted per paper")
    p.add_argument("--min-confidence", type=float, default=0.0, help="mapping: drop weaker picks")
    p.add_argument("--citation-sample", type=int, default=30, help="pairs per system for judging")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument(
        "--generate-notes", action="store_true", help="regenerate notes first (LLM cost)"
    )
    p.add_argument("--no-baseline", action="store_true", help="skip the plain-chat baseline")
    p.add_argument("--independent-check", action="store_true", help="verifier: second solution")
    p.add_argument("--no-cache", action="store_true", help="eval LLM calls skip the result cache")
    p.add_argument("--baseline-max-chars", type=int, default=600_000)
    p.add_argument("--baseline-max-tokens", type=int, default=16_000)
    p.add_argument("--offline", action="store_true", help="use the fake model and local embedder")
    p.add_argument(
        "--only",
        "--stages",
        dest="only",
        help=f"comma-separated sections/stages to run: {','.join(SECTIONS)}",
    )
    p.add_argument("--skip", help="comma-separated sections to skip")
    p.add_argument("--out", type=Path, help="output folder (default eval/results/<timestamp>)")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    command = "python -m eval.run " + shlex.join(list(argv if argv is not None else sys.argv[1:]))

    if args.score_citations:
        try:
            report = score_citations(Path(args.score_citations), args.judgements)
        except (FileNotFoundError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        scored = report["sections"]["citations"]["scored"]["systems"]
        for name, e in scored.items():
            print(
                f"{name}: {e['supported']} supported, {e['partial']} partial, "
                f"{e['unsupported']} unsupported of {e['judged']} judged "
                f"-> strict precision {e['strict_precision_percent']}%"
            )
        print(f"Updated {Path(args.score_citations) / 'report.md'}")
        return 0

    options = Options(
        labels=args.labels,
        gold=args.gold,
        ocr_gt=args.ocr_gt,
        backtest_k=args.k,
        min_confidence=args.min_confidence,
        citation_sample=args.citation_sample,
        seed=args.seed,
        baseline=not args.no_baseline,
        generate_notes=args.generate_notes,
        independent_check=args.independent_check,
        cache=not args.no_cache,
        baseline_max_chars=args.baseline_max_chars,
        baseline_max_tokens=args.baseline_max_tokens,
        only=_csv_set(args.only, "--only"),
        skip=_csv_set(args.skip, "--skip") or frozenset(),
    )
    run_dir = args.out or new_run_dir()

    fixture = None
    try:
        if args.fixture:
            from eval.fixture import build_fixture

            print(
                "Building the synthetic fixture course (offline, scripted model)...",
                file=sys.stderr,
            )
            fixture = build_fixture()
            services, course_id = fixture.services, fixture.course_id
            options.labels = options.labels or fixture.inputs["labels"]
            options.gold = options.gold or fixture.inputs["gold"]
            options.ocr_gt = options.ocr_gt or fixture.inputs["ocr_gt"]
        else:
            try:
                course_id = uuid.UUID(args.course)
            except ValueError:
                print(f"error: --course must be a UUID, got {args.course!r}", file=sys.stderr)
                return 2
            services = make_services(offline=args.offline)
        ctx = EvalContext(services, course_id, options, run_dir=run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        try:
            ctx.course_title()
        except LookupError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:
            print(
                f"error: cannot read the database ({type(exc).__name__}: {exc}). Run "
                "`alembic upgrade head` in api/ first, or check DATABASE_URL.",
                file=sys.stderr,
            )
            return 2
        report = run_eval(ctx, command=command)
        write_report(report, run_dir)
    finally:
        if fixture is not None:
            fixture.close()
    errors = [n for n, s in report["sections"].items() if s.get("status") == "error"]
    print(f"Report: {run_dir / 'report.md'}")
    if errors:
        print(f"Sections with errors: {', '.join(errors)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
