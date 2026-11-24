"""Pure pieces: edit distance, CER, intervals, judgement parsing, and the input formats."""

import json
from pathlib import Path

import pytest

from eval.formats import (
    FormatError,
    load_gold_answers,
    load_labels,
    load_ocr_truth,
)
from eval.metrics import (
    character_error_rate,
    edit_distance,
    is_blank,
    normalise_text,
    parse_judgement,
    pct,
    wilson_interval,
)


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("", "", 0),
        ("abc", "abc", 0),
        ("", "abc", 3),
        ("abc", "", 3),
        ("kitten", "sitting", 3),
        ("flaw", "lawn", 2),
        ("abcdef", "abcxef", 1),
        ("prefix-same-suffix", "prefix-diff-suffix", 4),
    ],
)
def test_edit_distance(a: str, b: str, expected: int):
    assert edit_distance(a, b) == expected
    assert edit_distance(b, a) == expected


def test_character_error_rate():
    assert character_error_rate("hello world", "hello world").cer == 0.0
    # One substitution in 10 characters.
    r = character_error_rate("0123456789", "0123456780")
    assert (r.edits, r.ref_chars) == (1, 10) and r.cer == pytest.approx(0.1)
    # Whitespace and unicode form do not count as errors.
    assert character_error_rate("a  b\n c", "a b c").cer == 0.0
    assert character_error_rate("ﬁnd", "find").cer == 0.0  # the "fi" ligature (NFKC)
    # A much longer hypothesis can exceed 100%.
    assert character_error_rate("ab", "abcdefgh").cer == 3.0
    assert character_error_rate("", "").cer == 0.0
    assert character_error_rate("", "x").cer == 1.0
    assert normalise_text("  A\tB  ") == "A B"


def test_wilson_interval():
    lo, hi = wilson_interval(8, 10)
    assert 0.49 < lo < 0.51 and 0.93 < hi < 0.95
    assert wilson_interval(0, 0) == (0.0, 1.0)
    lo, hi = wilson_interval(10, 10)
    assert hi == 1.0 and lo > 0.7
    assert pct(0.12345) == 12.3


@pytest.mark.parametrize(
    ("raw", "credit"),
    [("y", 1.0), (" YES ", 1.0), ("1", 1.0), ("p", 0.5), ("partial", 0.5), ("n", 0.0), ("No", 0.0)],
)
def test_parse_judgement(raw: str, credit: float):
    assert parse_judgement(raw) == credit


def test_parse_judgement_blank_and_unknown_are_not_credit():
    assert parse_judgement("") is None and parse_judgement(None) is None
    assert parse_judgement("dunno") is None
    assert is_blank("  ") and is_blank(None) and not is_blank("dunno")


# -- formats ------------------------------------------------------------------------------


def write(tmp_path: Path, name: str, data: object) -> Path:
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def test_load_labels_accepts_minimal_entries(tmp_path: Path):
    path = write(
        tmp_path,
        "labels.json",
        {"questions": [{"paper": "a.pdf", "label": "1(a)", "topics": ["Counting"]}]},
    )
    assert load_labels(path)["questions"][0]["topics"] == ["Counting"]
    bare = write(tmp_path, "bare.json", [{"question_id": "x", "topic_ids": []}])
    assert load_labels(bare)["questions"][0]["question_id"] == "x"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"nothing": 1}, "needs a 'questions' list"),
        ({"questions": ["x"]}, "must be an object"),
        ({"questions": [{"paper": "a", "label": "1"}]}, "needs 'topics'"),
        ({"questions": [{"topics": ["A"]}]}, "needs 'question_id'"),
    ],
)
def test_load_labels_errors_name_the_entry(tmp_path: Path, data: object, message: str):
    with pytest.raises(FormatError, match=message):
        load_labels(write(tmp_path, "labels.json", data))


def test_load_labels_bad_json_and_missing_file(tmp_path: Path):
    with pytest.raises(FormatError, match="not valid JSON"):
        load_labels(write(tmp_path, "bad.json", "{oops"))
    with pytest.raises(FormatError, match="not found"):
        load_labels(tmp_path / "missing.json")


def test_load_gold_answers(tmp_path: Path):
    path = write(
        tmp_path,
        "gold.json",
        {
            "answers": [
                {"id": "a", "paper": "p.pdf", "label": "1(a)", "gold": "0.5"},
                {"question": "What is 1+1?", "gold": 2, "marks": 3},
                {"question_id": "abc", "gold": "x = 2 or x = 3"},
            ]
        },
    )
    items = load_gold_answers(path)
    assert [i.id for i in items] == ["a", "g2", "g3"]
    assert items[1].gold == "2" and items[1].marks == 3.0


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"answers": []}, "non-empty 'answers' list"),
        ({"answers": [{"question": "q"}]}, "non-empty 'gold'"),
        ({"answers": [{"gold": "1"}]}, "needs 'question'"),
        (
            {"answers": [{"id": "a", "question": "q", "gold": "1"}] * 2},
            "duplicate id",
        ),
    ],
)
def test_load_gold_answers_errors(tmp_path: Path, data: object, message: str):
    with pytest.raises(FormatError, match=message):
        load_gold_answers(write(tmp_path, "gold.json", data))


def test_load_ocr_truth(tmp_path: Path):
    (tmp_path / "final_2019.p3.txt").write_text("page three", encoding="utf-8")
    (tmp_path / "my.paper.p12.txt").write_text("twelve", encoding="utf-8")
    (tmp_path / "README.txt").write_text("ignored", encoding="utf-8")
    truths = load_ocr_truth(tmp_path)
    assert [(t.document, t.page) for t in truths] == [("final_2019", 3), ("my.paper", 12)]


def test_load_ocr_truth_errors(tmp_path: Path):
    with pytest.raises(FormatError, match="not found"):
        load_ocr_truth(tmp_path / "nope")
    with pytest.raises(FormatError, match="No ground-truth files"):
        load_ocr_truth(tmp_path)
    (tmp_path / "x.p0.txt").write_text("zero", encoding="utf-8")
    with pytest.raises(FormatError, match="start at 1"):
        load_ocr_truth(tmp_path)


def test_shipped_templates_load():
    templates = Path(__file__).resolve().parent.parent / "templates"
    assert load_labels(templates / "labels.template.json")["questions"]
    assert len(load_gold_answers(templates / "gold_answers.template.json")) == 4
    assert load_ocr_truth(templates / "ocr_gt")[0].page == 3
