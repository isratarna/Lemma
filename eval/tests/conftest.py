"""Shared fixtures: one synthetic course per test module (built offline, a few seconds)."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from eval.context import EvalContext, Options
from eval.fixture import FixtureCourse, build_fixture
from eval.run import run_eval, write_report


@pytest.fixture(scope="module")
def course(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FixtureCourse]:
    workdir = tmp_path_factory.mktemp("fixture")
    fixture = build_fixture(workdir)
    yield fixture
    fixture.close()


def make_ctx(course: FixtureCourse, run_dir: Path, **overrides: object) -> EvalContext:
    defaults: dict[str, object] = {
        "labels": course.inputs["labels"],
        "gold": course.inputs["gold"],
        "ocr_gt": course.inputs["ocr_gt"],
    }
    options = Options(**{**defaults, **overrides})  # type: ignore[arg-type]
    return EvalContext(
        course.services, course.course_id, options, run_dir=run_dir, log=lambda _: None
    )


@pytest.fixture(scope="module")
def run(course: FixtureCourse, tmp_path_factory: pytest.TempPathFactory) -> dict:
    """A full run of every section on the fixture course, written to disk."""
    run_dir = tmp_path_factory.mktemp("run") / "results"
    ctx = make_ctx(course, run_dir)
    run_dir.mkdir(parents=True)
    report = run_eval(ctx, command="test")
    write_report(report, run_dir)
    return {"report": report, "dir": run_dir, "ctx": ctx}
