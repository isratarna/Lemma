"""The whole harness on the synthetic fixture course, offline with the scripted model.

These tests check that every PLAN.md section 5 metric is computed from the right inputs and
rendered. The values come from the fixture's deliberate flaws; they are not Lemma results.
"""

import csv
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.models import QuestionTopic
from eval.context import EvalContext, Options
from eval.fixture import FixtureCourse
from eval.report import render_markdown
from eval.run import main, run_eval, score_citations
from eval.stages import answers as answers_stage
from eval.stages import baseline, ocr

from .conftest import make_ctx


def section(run: dict, name: str) -> dict:
    return run["report"]["sections"][name]


def test_every_section_runs_and_none_errors(run: dict):
    sections = run["report"]["sections"]
    assert set(sections) == {
        "overview", "coverage", "mapping", "backtest", "ocr", "baseline", "answers",
        "citations", "cost",
    }  # fmt: skip
    assert {n: s["status"] for n, s in sections.items()} == dict.fromkeys(sections, "ok")


def test_overview_warns_that_the_model_is_fake(run: dict):
    ov = section(run, "overview")
    assert ov["slides"] == 9 and ov["documents"]["past_paper"]["documents"] == 3
    assert ov["topics"] == 3 and ov["questions"] > 0
    assert any("fake offline stand-in" in w for w in run["report"]["warnings"])
    assert any("hashed embedder" in w for w in run["report"]["warnings"])


def test_coverage_comes_from_the_app_report(run: dict):
    cov = section(run, "coverage")
    assert (cov["total_slides"], cov["cited"], cov["missing"], cov["skipped_with_reason"]) == (
        9,
        8,
        0,
        1,
    )
    assert cov["percent_cited"] == pytest.approx(88.89)
    assert cov["percent_accounted_for"] == 100.0
    assert cov["skipped_slides"][0]["slide"].startswith("#9")


def test_mapping_scores_the_auto_rows_against_the_labels(run: dict):
    m = section(run, "mapping")
    assert m["n_questions"] == 9 and m["n_predicted"] == 9
    assert m["top1_accuracy"] == 1.0
    # One question has two gold topics and the scripted mapper finds one of them.
    assert m["micro_precision"] == 1.0 and m["micro_recall"] == pytest.approx(0.9)
    assert m["micro_f1"] == pytest.approx(2 * 0.9 / 1.9)
    assert 0 < m["macro_f1"] < 1
    assert {t["name"] for t in m["per_topic"]} == {
        "Counting", "Conditional probability", "Random variables",
    }  # fmt: skip
    assert m["import"]["matched"] == 9 and not m["import"]["unmatched"]


def test_gold_labels_are_never_left_in_the_database(run: dict, course: FixtureCourse):
    with course.services.sessionmaker() as session:
        manual = session.scalar(
            select(func.count()).select_from(QuestionTopic).where(QuestionTopic.source == "manual")
        )
    assert manual == 0


def test_answers_arms_and_ablations(run: dict):
    a = section(run, "answers")
    arms = {k: v["correct"] for k, v in a["arms"].items()}
    assert arms == {
        "lemma_verifier_off": 4,
        "lemma_verifier_on": 5,
        "no_rag_verifier_off": 2,
        "no_rag_verifier_on": 4,
        "plain_chat": 4,
    }
    assert a["n"] == 5 and a["arms"]["lemma_verifier_on"]["percent"] == 100.0
    ab = a["ablations"]
    assert ab["verifier_effect_with_rag"]["points"] == 20.0
    assert ab["verifier_effect_with_rag"]["wrong_to_right"] == 1
    assert ab["verifier_effect_with_rag"]["right_to_wrong"] == 0
    assert ab["rag_effect_verifier_off"]["points"] == 40.0
    assert ab["lemma_vs_plain_chat"]["points"] == 20.0
    # The verifier disagreed once (the scripted wrong draft) and agreed on the rest.
    assert a["verifier"]["verdicts_with_rag"] == {"agrees": 4, "disagrees": 1}
    # Same gold question, same scoring: g2's draft was wrong until the verifier fixed it.
    g2 = next(r for r in a["items"] if r["id"] == "g2")
    assert g2["arms"]["lemma_verifier_off"]["final"] == "12"
    assert g2["arms"]["lemma_verifier_off"]["correct"] is False
    assert g2["arms"]["lemma_verifier_on"]["correct"] is True
    assert g2["verdict"] == "disagrees"
    assert a["spend"]["total"]["model_calls"] > 0


def test_answers_resolve_questions_by_label_and_inline_text(run: dict):
    items = {r["id"]: r for r in section(run, "answers")["items"]}
    assert "combinations of 2 items from 4" in items["g1"]["question"]
    assert "prevalence 1 percent" in items["g4"]["question"]


def test_baseline_is_scored_like_lemma(run: dict):
    b = section(run, "baseline")
    assert b["slides_with_text"] == 9 and b["slides_in_prompt"] == 9 and not b["truncated"]
    assert b["coverage"]["cited"] == 5
    assert b["coverage"]["percent_cited"] == pytest.approx(55.6, abs=0.1)
    assert b["invalid_citations"] == 1 and b["points_without_citation"] == 1
    assert b["coverage"]["percent_cited"] < section(run, "coverage")["percent_cited"]


def test_citation_sample_is_blind_and_keyed(run: dict):
    c = section(run, "citations")
    csv_path = run["dir"] / c["csv"]
    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == c["rows"] == 13
    assert set(rows[0]) == {"row_id", "claim", "slide", "slide_text", "supports", "comment"}
    assert all(r["supports"] == "" for r in rows)
    text = csv_path.read_text(encoding="utf-8-sig")
    assert "plain_chat" not in text and "lemma" not in text  # judging is blind
    key = json.loads((run["dir"] / c["key"]).read_text(encoding="utf-8"))["rows"]
    assert {v["system"] for v in key.values()} == {"lemma", "plain_chat"}
    assert c["sampled"] == {"lemma": 8, "plain_chat": 5}


def test_scoring_judged_citations_updates_the_report(run: dict, tmp_path: Path):
    # Work on a copy of the run folder so other tests keep an unjudged one.
    copy = tmp_path / "run"
    copy.mkdir()
    for name in ("report.json", "report.md", "citations.csv", "citations_key.json"):
        (copy / name).write_bytes((run["dir"] / name).read_bytes())
    key = json.loads((copy / "citations_key.json").read_text(encoding="utf-8"))["rows"]
    with (copy / "citations.csv").open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    # Lemma: 6 y, 1 p, 1 blank. Plain chat: 2 y, 3 n, but one typo.
    lemma_i = plain_i = 0
    for r in rows:
        if key[r["row_id"]]["system"] == "lemma":
            r["supports"] = ("y", "y", "y", "y", "y", "y", "p", "")[lemma_i]
            lemma_i += 1
        else:
            r["supports"] = ("y", "y", "n", "n", "maybe?")[plain_i]
            plain_i += 1
    with (copy / "citations.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    report = score_citations(copy)
    systems = report["sections"]["citations"]["scored"]["systems"]
    lemma, plain = systems["lemma"], systems["plain_chat"]
    assert (lemma["judged"], lemma["supported"], lemma["partial"], lemma["unjudged"]) == (
        7,
        6,
        1,
        1,
    )
    assert lemma["strict_precision_percent"] == pytest.approx(85.7, abs=0.1)
    assert lemma["precision_percent"] == pytest.approx(92.9, abs=0.1)
    assert (plain["judged"], plain["supported"], plain["unsupported"]) == (4, 2, 2)
    assert plain["unrecognised"] == ["c" + plain["unrecognised"][0][1:4] + ": 'maybe?'"]
    lo, hi = lemma["ci95_percent"]
    assert lo < 85.7 < hi
    md = (copy / "report.md").read_text(encoding="utf-8")
    assert "Citation precision (strict, hand-judged)" in md and "85.7%" in md
    assert json.loads((copy / "report.json").read_text(encoding="utf-8"))["sections"]["citations"][
        "scored"
    ]


def test_ocr_cer_from_ground_truth(run: dict):
    o = section(run, "ocr")
    assert o["all_pages"]["pages"] == 1 and o["all_pages"]["mean_cer"] == 0.0
    assert o["ocr_pages"] is None and "text layer" in o["note"]


def test_ocr_cer_counts_real_differences_and_reports_unmatched(
    course: FixtureCourse, tmp_path: Path
):
    gt = tmp_path / "gt"
    gt.mkdir()
    lines = (course.inputs["ocr_gt"] / "final_fall_2019.p1.txt").read_text(encoding="utf-8")
    # Corrupt ten characters of the truth, so the extracted text differs from it.
    corrupted = lines.replace("Probability", "Probabilxty", 1).replace("marks", "mxrks", 2)
    (gt / "final_fall_2019.p1.txt").write_text(corrupted, encoding="utf-8")
    (gt / "no_such_paper.p1.txt").write_text("x", encoding="utf-8")
    (gt / "final_fall_2019.p9.txt").write_text("x", encoding="utf-8")
    ctx = make_ctx(course, tmp_path, ocr_gt=gt)
    out = ocr.run(ctx)
    page = out["pages"][0]
    assert page["edits"] == 3 and 0 < page["cer"] < 0.01
    assert len(out["unmatched"]) == 2
    assert any("no document named" in u for u in out["unmatched"])
    assert any("has no page 9" in u for u in out["unmatched"])


def test_cost_reports_course_processing_and_the_evals_own_spend(run: dict):
    c = section(run, "cost")
    cp = c["course_processing"]
    assert cp["slides"] == 9 and cp["model_calls"] > 0
    assert c["jobs"]["ingest_document"]["jobs"] == 4
    assert "rebuild_topics" in c["jobs"] and "generate_notes" in c["jobs"]
    assert "topics" in c["by_purpose_all_time"] and "eval_rag_answer" in c["by_purpose_all_time"]
    # The evaluation's own calls are counted apart from the course's processing.
    assert c["evaluation_itself"]["calls"] > 0
    assert cp["model_calls"] + c["evaluation_itself"]["calls"] == sum(
        v["calls"] for v in c["by_purpose_all_time"].values()
    )


def test_backtest_rolling_with_and_without_gold_labels(run: dict):
    bt = section(run, "backtest")
    assert set(bt["variants"]) == {"with gold labels", "with the stored mapping"}
    assert bt["headline"] == "with gold labels"
    gold = bt["variants"]["with gold labels"]
    assert gold["mode"] == "rolling" and gold["k"] == 3
    # 2019 has nothing earlier, so only 2020 and 2021 are held out.
    assert [f["paper"] for f in gold["folds"]] == ["final_fall_2020.pdf", "final_fall_2021.pdf"]
    assert gold["folds"][1]["train_papers"] == 2
    assert "baseline_mean_precision" in gold and "random_mean_precision" in gold


def test_markdown_report_has_every_section(run: dict):
    md = (run["dir"] / "report.md").read_text(encoding="utf-8")
    for heading in (
        "## Headline", "## Coverage", "## Question to topic mapping",
        "## Answer correctness and ablations", "## Plain-chat baseline", "## Citation precision",
        "## OCR character error rate", "## Cost and latency", "## Topic-prediction backtest",
    ):  # fmt: skip
        assert heading in md, heading
    assert "**Warning:**" in md
    assert "Verifier (with RAG): 80% -> 100% (+20 points" in md
    assert "Lemma (verifier on) vs plain chat: 100% vs 80%" in md
    assert json.loads((run["dir"] / "report.json").read_text(encoding="utf-8"))["meta"]["command"]
    assert render_markdown(run["report"]) == md


# -- missing inputs and failures ----------------------------------------------------------


def test_sections_without_their_inputs_are_skipped_with_a_reason(
    course: FixtureCourse, tmp_path: Path
):
    ctx = EvalContext(
        course.services,
        course.course_id,
        Options(baseline=False),
        run_dir=tmp_path,
        log=lambda _: None,
    )
    report = run_eval(ctx)
    sections = report["sections"]
    assert (
        sections["mapping"]["status"] == "skipped" and "--labels" in sections["mapping"]["reason"]
    )
    assert sections["answers"]["status"] == "skipped" and "--gold" in sections["answers"]["reason"]
    assert sections["ocr"]["status"] == "skipped" and "--ocr-gt" in sections["ocr"]["reason"]
    assert sections["baseline"]["status"] == "skipped"
    assert sections["coverage"]["status"] == "ok"
    md = render_markdown(report)
    assert "not run: No gold answers" in md


def test_only_and_skip_select_sections(course: FixtureCourse, tmp_path: Path):
    ctx = make_ctx(course, tmp_path, only=frozenset({"coverage"}))
    report = run_eval(ctx)
    status = {n: s["status"] for n, s in report["sections"].items()}
    assert status["coverage"] == "ok" and status["overview"] == "ok"
    assert all(s == "skipped" for n, s in status.items() if n not in ("coverage", "overview"))


def test_a_failing_section_is_recorded_and_the_rest_still_run(
    course: FixtureCourse, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    def boom(ctx: EvalContext) -> dict:
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(baseline, "run", boom)
    import eval.run as run_module

    stages = tuple((n, boom if n == "baseline" else fn) for n, fn in run_module.STAGES)
    monkeypatch.setattr(run_module, "STAGES", stages)
    ctx = make_ctx(course, tmp_path, only=frozenset({"baseline", "coverage"}))
    report = run_module.run_eval(ctx)
    assert report["sections"]["baseline"] == {
        "status": "error",
        "error": "RuntimeError: provider exploded",
    }
    assert report["sections"]["coverage"]["status"] == "ok"
    assert "failed: RuntimeError: provider exploded" in render_markdown(report)
    assert "## Errors" in render_markdown(report)


def test_unusable_gold_items_are_reported_not_fatal(course: FixtureCourse, tmp_path: Path):
    gold = tmp_path / "gold.json"
    gold.write_text(
        json.dumps(
            {
                "answers": [
                    {"id": "ok", "paper": "final_fall_2019.pdf", "label": "1(a)", "gold": "6"},
                    {"id": "nowhere", "paper": "final_fall_2019.pdf", "label": "9(z)", "gold": "1"},
                    {"id": "prose", "question": "Explain.", "gold": "because of the theorem"},
                ]
            }
        ),
        encoding="utf-8",
    )
    ctx = make_ctx(course, tmp_path, gold=gold, baseline=False)
    out = answers_stage.run(ctx)
    assert out["status"] == "ok" and out["n"] == 1
    problems = {p["id"]: p["problem"] for p in out["problems"]}
    assert "question not found" in problems["nowhere"]
    assert "does not parse" in problems["prose"]
    assert "plain_chat" not in out["arms"]


@pytest.mark.parametrize(
    ("final", "gold", "ok"),
    [
        ("6", "6", True),
        ("0.08333333333", "0.0833", True),  # gold is a rounding of the answer
        ("0.0833", "1/12", True),
        ("0.5", "0.0833", False),
        (None, "6", False),
        ("", "6", False),
        ("not a number at all (see slide 3)", "6", False),
    ],
)
def test_answer_scoring_is_symmetric_about_rounding(final: str | None, gold: str, ok: bool):
    assert answers_stage.score(final, gold)[0] is ok


# -- the command line ---------------------------------------------------------------------


def test_cli_fixture_run_writes_reports(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    out = tmp_path / "out"
    code = main(["--fixture", "--out", str(out), "--only", "coverage,mapping", "--no-baseline"])
    assert code == 0
    assert (out / "report.md").is_file() and (out / "report.json").is_file()
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["sections"]["coverage"]["status"] == "ok"
    assert report["sections"]["mapping"]["status"] == "ok"
    assert report["sections"]["answers"]["status"] == "skipped"
    assert "Report:" in capsys.readouterr().out


def test_cli_score_citations_round_trip(
    run: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    copy = tmp_path / "r"
    copy.mkdir()
    for name in ("report.json", "report.md", "citations.csv", "citations_key.json"):
        (copy / name).write_bytes((run["dir"] / name).read_bytes())
    with (copy / "citations.csv").open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["supports"] = "y"
    with (copy / "citations.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    assert main(["--score-citations", str(copy)]) == 0
    out = capsys.readouterr().out
    assert "lemma: 8 supported" in out and "plain_chat: 5 supported" in out
    assert main(["--score-citations", str(tmp_path / "nowhere")]) == 2


def test_cli_rejects_unknown_sections_and_bad_ids(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit, match="unknown section"):
        main(["--fixture", "--only", "nonsense"])
    with pytest.raises(SystemExit, match="unknown section"):
        main(["--fixture", "--stages", "nonsense"])
    assert main(["--course", "not-a-uuid"]) == 2
    assert "must be a UUID" in capsys.readouterr().err


def test_cli_stages_alias_selects_sections(tmp_path: Path):
    out = tmp_path / "stages_out"
    code = main(["--fixture", "--out", str(out), "--stages", "coverage,cost", "--no-baseline"])
    assert code == 0
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["sections"]["coverage"]["status"] == "ok"
    assert report["sections"]["cost"]["status"] == "ok"
    assert report["sections"]["mapping"]["status"] == "skipped"
    assert report["sections"]["answers"]["status"] == "skipped"
