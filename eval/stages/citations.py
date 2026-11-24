"""Citation precision: of the slides a note point cites, how many really support it?

Only a person can judge that, so this is two steps:

1. The run samples (claim, cited slide) pairs from Lemma's study notes and, when the baseline
   ran, from the plain-chat notes, shuffles them together and writes ``citations.csv``. The CSV
   does not say which system a row came from (``citations_key.json`` does), so judging is blind.
2. After filling the ``supports`` column (y / p / n), ``python -m eval.run --score-citations
   RUN_DIR`` scores each system and adds the result to the report.
"""

import csv
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.context import EvalContext, NotePointRow, SlideRow
from eval.metrics import is_blank, mean, parse_judgement, pct, ratio, wilson_interval
from eval.stages import skipped

CSV_NAME = "citations.csv"
KEY_NAME = "citations_key.json"
COLUMNS = ["row_id", "claim", "slide", "slide_text", "supports", "comment"]
SLIDE_TEXT_CHARS = 1500

INSTRUCTIONS = (
    "Open citations.csv and, for each row, read the claim and the slide text, then fill "
    "'supports': y = the slide clearly supports the claim, p = partly (related, or only "
    "some of the claim), n = it does not. Leave a row blank to skip it. Then run: "
    "python -m eval.run --score-citations <this run folder>"
)


@dataclass(frozen=True)
class Pair:
    system: str
    heading: str
    claim: str
    slide: SlideRow


def _pairs(system: str, points: list[NotePointRow], slides: dict[Any, SlideRow]) -> list[Pair]:
    return [
        Pair(system, p.heading, p.text, slides[sid])
        for p in points
        for sid in dict.fromkeys(p.slide_ids)
        if sid in slides
    ]


def run(ctx: EvalContext) -> dict[str, Any]:
    if ctx.run_dir is None:
        return skipped("No run folder to write citations.csv into.")
    slides = {s.id: s for s in ctx.slides()}
    lemma = _pairs("lemma", ctx.note_points(), slides)
    if not lemma:
        return skipped("The course has no generated study notes to sample citations from.")
    rng = random.Random(ctx.options.seed)
    n = ctx.options.citation_sample
    picked = rng.sample(lemma, min(n, len(lemma)))
    baseline_pool: list[Pair] = []
    baseline_notes = ctx.shared.get("baseline_notes")
    if baseline_notes:
        baseline_pool = _pairs("plain_chat", baseline_notes, slides)
        picked += rng.sample(baseline_pool, min(n, len(baseline_pool)))
    rng.shuffle(picked)

    key: dict[str, dict[str, str]] = {}
    path = ctx.run_dir / CSV_NAME
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        for i, pair in enumerate(picked, start=1):
            row_id = f"c{i:03d}"
            key[row_id] = {
                "system": pair.system,
                "slide_id": str(pair.slide.id),
                "slide": pair.slide.ref,
                "claim": pair.claim,
            }
            writer.writerow(
                [
                    row_id,
                    pair.claim,
                    pair.slide.ref,
                    " ".join(pair.slide.text.split())[:SLIDE_TEXT_CHARS],
                    "",
                    "",
                ]
            )
    (ctx.run_dir / KEY_NAME).write_text(
        json.dumps({"seed": ctx.options.seed, "rows": key}, indent=2), encoding="utf-8"
    )
    counts = {s: sum(1 for v in key.values() if v["system"] == s) for s in ("lemma", "plain_chat")}
    return {
        "status": "ok",
        "csv": CSV_NAME,
        "key": KEY_NAME,
        "rows": len(picked),
        "sampled": counts,
        "pool": {"lemma": len(lemma), "plain_chat": len(baseline_pool)},
        "scored": None,
        "instructions": INSTRUCTIONS,
    }


def score_run(run_dir: Path, judgements: Path | None = None) -> dict[str, Any]:
    """Score the judged CSV against the key. Strict precision counts only ``y``; ``precision``
    gives ``p`` half credit. Wilson 95% intervals are for the strict figure."""
    run_dir = Path(run_dir)
    key_path = run_dir / KEY_NAME
    if not key_path.is_file():
        raise FileNotFoundError(f"{key_path} not found: is {run_dir} an evaluation run folder?")
    key = json.loads(key_path.read_text(encoding="utf-8"))["rows"]
    csv_path = Path(judgements) if judgements else run_dir / CSV_NAME
    if not csv_path.is_file():
        raise FileNotFoundError(f"Judgements file not found: {csv_path}")
    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = {"row_id", "supports"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"{csv_path} needs the columns {sorted(missing)}; keep the exported header."
            )
        given = {row["row_id"]: row.get("supports") for row in reader}

    per_system: dict[str, dict[str, Any]] = {}
    unknown_rows = sorted(set(given) - set(key))
    for system in sorted({v["system"] for v in key.values()}):
        credits: list[float] = []
        strict_yes = 0
        unjudged = 0
        unrecognised: list[str] = []
        for row_id, info in key.items():
            if info["system"] != system:
                continue
            raw = given.get(row_id)
            if is_blank(raw):
                unjudged += 1
                continue
            credit = parse_judgement(raw)
            if credit is None:
                unrecognised.append(f"{row_id}: {raw!r}")
                continue
            credits.append(credit)
            strict_yes += credit == 1.0
        n = len(credits)
        lo, hi = wilson_interval(strict_yes, n)
        per_system[system] = {
            "judged": n,
            "unjudged": unjudged,
            "unrecognised": unrecognised,
            "supported": strict_yes,
            "partial": sum(1 for c in credits if c == 0.5),
            "unsupported": sum(1 for c in credits if c == 0.0),
            "strict_precision_percent": pct(ratio(strict_yes, n)),
            "ci95_percent": [pct(lo), pct(hi)],
            "precision_percent": pct(mean(credits)),
        }
    return {"csv": str(csv_path), "systems": per_system, "rows_not_in_key": unknown_rows}
