"""Loaders for the hand-made evaluation inputs, with errors that say what to fix.

The formats are documented, with templates, in ``eval/README.md`` and ``eval/templates/``.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class FormatError(ValueError):
    """An input file is malformed. The message names the file and the entry."""


def read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise FormatError(f"{what} file not found: {path}") from None
    except json.JSONDecodeError as exc:
        raise FormatError(f"{what} file {path} is not valid JSON: {exc}") from None


# -- topic labels ---------------------------------------------------------------------------


def load_labels(path: Path) -> dict[str, Any]:
    """Gold topic labels, in the format of ``GET /courses/{id}/labels``.

    Only ``questions[].topics`` (names) or ``topic_ids`` matter, next to a way to find the
    question: ``question_id``, or ``paper`` (file name) plus ``label``.
    """
    data = read_json(path, "Labels")
    if isinstance(data, list):
        data = {"questions": data}
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
        raise FormatError(f"Labels file {path} needs a 'questions' list.")
    for i, item in enumerate(data["questions"]):
        where = f"{path}: questions[{i}]"
        if not isinstance(item, dict):
            raise FormatError(f"{where} must be an object.")
        if "topics" not in item and "topic_ids" not in item:
            raise FormatError(f"{where} needs 'topics' (names) or 'topic_ids'.")
        if not (item.get("question_id") or (item.get("paper") and item.get("label"))):
            raise FormatError(f"{where} needs 'question_id', or both 'paper' and 'label'.")
    return data


# -- gold answers ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GoldAnswer:
    id: str
    gold: str
    question: str | None = None
    paper: str | None = None
    label: str | None = None
    question_id: str | None = None
    marks: float | None = None
    note: str | None = None


def load_gold_answers(path: Path) -> list[GoldAnswer]:
    data = read_json(path, "Gold answers")
    items = data.get("answers") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise FormatError(f"Gold answers file {path} needs a non-empty 'answers' list.")
    out: list[GoldAnswer] = []
    seen: set[str] = set()
    for i, item in enumerate(items):
        where = f"{path}: answers[{i}]"
        if not isinstance(item, dict):
            raise FormatError(f"{where} must be an object.")
        gold = str(item.get("gold", "")).strip()
        if not gold:
            raise FormatError(f"{where} needs a non-empty 'gold' answer.")
        qid = str(item.get("id") or f"g{i + 1}")
        if qid in seen:
            raise FormatError(f"{where}: duplicate id {qid!r}.")
        seen.add(qid)
        question = str(item["question"]).strip() if item.get("question") else None
        paper, label = item.get("paper"), item.get("label")
        question_id = item.get("question_id")
        if not (question or question_id or (paper and label)):
            raise FormatError(
                f"{where} needs 'question' (the text), 'question_id', or 'paper' plus 'label'."
            )
        marks = item.get("marks")
        out.append(
            GoldAnswer(
                id=qid,
                gold=gold,
                question=question,
                paper=str(paper) if paper else None,
                label=str(label) if label else None,
                question_id=str(question_id) if question_id else None,
                marks=float(marks) if marks is not None else None,
                note=item.get("note"),
            )
        )
    return out


# -- OCR ground truth -----------------------------------------------------------------------

_OCR_NAME = re.compile(r"^(?P<stem>.+)\.p(?P<page>\d+)\.txt$", re.IGNORECASE)


@dataclass(frozen=True)
class OcrTruth:
    document: str
    page: int
    text: str
    path: Path


def load_ocr_truth(directory: Path) -> list[OcrTruth]:
    """Ground-truth page texts: ``<document file name without .pdf>.p<page>.txt``."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FormatError(f"OCR ground-truth directory not found: {directory}")
    out: list[OcrTruth] = []
    for path in sorted(directory.glob("*.txt")):
        m = _OCR_NAME.match(path.name)
        if not m:
            continue
        page = int(m["page"])
        if page < 1:
            raise FormatError(f"{path}: page numbers start at 1.")
        out.append(OcrTruth(m["stem"], page, path.read_text(encoding="utf-8"), path))
    if not out:
        raise FormatError(
            f"No ground-truth files in {directory}: name them '<paper file name without .pdf>."
            "p<page>.txt', for example 'final_2019.p3.txt'."
        )
    return out
