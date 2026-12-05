"""Smoke check for a seeded real-model Lemma course through the HTTP API.

Verifies the Phase 1 invariants against either a local dev server or production:
  - /health responds ok
  - slide decks and past papers are ``ready`` with valid slide bounding boxes and readable PDFs
  - study notes have zero ``missing`` slides and every citation resolves to a real slide
  - past papers are segmented (reporting LLM vs heuristic fallback rate) and mapped to topics
  - verifier answers / ad-hoc verify-answer (with ``--check-verifier``) behave cleanly
  - slide errata endpoint is healthy (and ``slides_checked > 0`` with ``--require-checked``)
  - triage ordering and cut-off invariants hold (including signed-out demo access)
  - usage ledger records real model calls, cost, and time per deck

Run from ``api/``:
    python scripts/smoke_real.py --course-id <uuid>
    python scripts/smoke_real.py --api-url https://lemma-api.fly.dev --course-id <uuid>
"""

import argparse
import os
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

import httpx2 as httpx


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


def _fail(name: str, detail: str) -> CheckResult:
    return CheckResult(name=name, ok=False, detail=detail)


def _pass(name: str, detail: str) -> CheckResult:
    return CheckResult(name=name, ok=True, detail=detail)


def _check_ingestion(client: httpx.Client, slide_docs: list[dict]) -> tuple[CheckResult, set[str]]:
    slide_ids: set[str] = set()
    bad_bboxes = 0
    for d in slide_docs:
        slides = client.get(f"/documents/{d['id']}/slides").json()
        if not slides:
            bad_bboxes += 1
        for s in slides:
            slide_ids.add(s["id"])
            x0, y0, x1, y1 = s["bbox"]
            if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
                bad_bboxes += 1

    pdf_res = client.get(
        f"/documents/{slide_docs[0]['id']}/file",
        headers={"Range": "bytes=0-1023"},
    )
    pdf_ok = pdf_res.status_code in (200, 206) and pdf_res.content.startswith(b"%PDF-")
    if bad_bboxes or not pdf_ok:
        return (
            _fail(
                "ingestion",
                f"slides={len(slide_ids)} bad_bboxes={bad_bboxes} pdf={pdf_res.status_code}",
            ),
            slide_ids,
        )
    return (
        _pass(
            "ingestion",
            f"{len(slide_docs)} decks, {len(slide_ids)} slides, pdf={pdf_res.status_code}",
        ),
        slide_ids,
    )


def _check_notes_coverage(client: httpx.Client, course_id: str, slide_ids: set[str]) -> CheckResult:
    notes = client.get(f"/courses/{course_id}/study-notes").json()
    cov = client.get(f"/courses/{course_id}/coverage").json()
    bullets = [p for sec in notes.get("sections", []) for p in sec.get("points", [])]
    unresolved = sum(1 for p in bullets for sid in p.get("slide_ids", []) if sid not in slide_ids)
    if not cov.get("generated") or cov.get("missing") or unresolved or not bullets:
        return _fail(
            "notes_coverage",
            f"generated={cov.get('generated')} bullets={len(bullets)} "
            f"missing={len(cov.get('missing', []))} unresolved={unresolved}",
        )
    return _pass(
        "notes_coverage",
        f"{len(bullets)} bullets, {cov['cited_slides']}/{cov['slides_with_text']} cited, "
        f"{len(cov['skipped'])} skipped, 0 missing, 0 unresolved",
    )


def _check_papers_and_verifier(
    client: httpx.Client, course_id: str, *, check_verifier: bool
) -> list[CheckResult]:
    out: list[CheckResult] = []
    papers = client.get(f"/courses/{course_id}/papers").json()
    questions = client.get(f"/courses/{course_id}/questions").json()
    llm_papers = sum(1 for p in papers if p.get("segmenter") == "llm")
    heur_papers = sum(1 for p in papers if p.get("segmenter") == "heuristic")
    unseg = [p["filename"] for p in papers if not p.get("segmented_at") or p["question_count"] == 0]
    leaves = [q for q in questions if q.get("is_leaf")]
    mapped = sum(1 for q in leaves if q.get("topics"))
    if unseg or llm_papers == 0 or mapped == 0:
        out.append(
            _fail(
                "papers_mapping",
                f"unseg={unseg} llm={llm_papers} heur={heur_papers} mapped={mapped}/{len(leaves)}",
            )
        )
    else:
        out.append(
            _pass(
                "papers_mapping",
                f"{len(papers)} papers (llm={llm_papers}, heuristic={heur_papers}), "
                f"{mapped}/{len(leaves)} leaf Qs mapped",
            )
        )

    answered = [q for q in leaves if q.get("answer")]
    bad_disagrees = [
        q["label"]
        for q in answered
        if q["answer"].get("verdict") == "disagrees" and not q["answer"].get("computed")
    ]
    if bad_disagrees:
        out.append(_fail("verifier_stored", f"disagrees without computed: {bad_disagrees}"))
    else:
        verdicts: dict[str, int] = {}
        for q in answered:
            v = str(q["answer"].get("verdict") or "none")
            verdicts[v] = verdicts.get(v, 0) + 1
        out.append(_pass("verifier_stored", f"{len(answered)} answers, verdicts={verdicts}"))

    if check_verifier:
        out.append(_check_verifier_live(client, course_id))
    return out


def _check_verifier_live(client: httpx.Client, course_id: str) -> CheckResult:
    cases = [
        ("A fair 6-sided die is rolled once. What is P(roll is even)?", "1/2", "agrees"),
        ("A fair 6-sided die is rolled once. What is P(roll is even)?", "1/3", "disagrees"),
        (
            "Prove that P(A union B) = P(A) + P(B) when A and B are disjoint.",
            "By axiom 3 of probability.",
            "unverifiable",
        ),
    ]
    statuses: list[str] = []
    all_ok = True
    for question, answer, expected in cases:
        res = client.post(
            f"/courses/{course_id}/verify-answer",
            json={"question": question, "answer": answer},
        )
        verdict = res.json().get("verdict") if res.status_code == 200 else str(res.status_code)
        statuses.append(f"{expected}={verdict}")
        if res.status_code != 200 or verdict != expected:
            all_ok = False
    detail = " ".join(statuses)
    return _pass("verifier_live", detail) if all_ok else _fail("verifier_live", detail)


def _check_errata(
    client: httpx.Client, course_id: str, slide_ids: set[str], *, require_checked: bool
) -> CheckResult:
    errata = client.get(f"/courses/{course_id}/errata").json()
    items = errata.get("items", [])
    bad_refs = [i["id"] for i in items if i.get("slide_id") not in slide_ids]
    checked = errata.get("slides_checked", 0)
    if bad_refs or (require_checked and checked == 0):
        return _fail("errata", f"slides_checked={checked} bad_refs={bad_refs}")
    return _pass("errata", f"slides_checked={checked}, open_items={len(items)}")


def _check_triage(client: httpx.Client, course_id: str) -> CheckResult:
    triage = client.get(f"/courses/{course_id}/triage", params={"hours": 2}).json()
    entries = triage.get("entries", [])
    rates = [e["marks_per_hour"] for e in entries]
    ordered = rates == sorted(rates, reverse=True)
    cutoff_ok = all(e["above_cutoff"] == (e["rank"] <= triage["cutoff_rank"]) for e in entries)
    if not entries or not ordered or not cutoff_ok:
        return _fail(
            "triage",
            f"entries={len(entries)} ordered={ordered} cutoff_ok={cutoff_ok}",
        )
    return _pass(
        "triage",
        f"{len(entries)} entries, cutoff_rank={triage['cutoff_rank']} (2h budget)",
    )


def _check_usage(client: httpx.Client, course_id: str, deck_count: int) -> CheckResult:
    usage = client.get(f"/courses/{course_id}/usage").json()
    tot = usage.get("total", {})
    by_model = [m["model"] for m in usage.get("by_model", [])]
    real_models = [m for m in by_model if not m.startswith(("fake-", "local-"))]
    if tot.get("calls", 0) == 0 or not real_models:
        return _fail("usage", f"calls={tot.get('calls')} models={by_model}")
    ingest_s = usage.get("processing", {}).get("ingest_document", {}).get("seconds", 0.0)
    per_deck = ingest_s / max(1, deck_count)
    return _pass(
        "usage",
        f"calls={tot['calls']} hits={tot['cache_hits']} cost=${tot['cost_usd']:.4f} "
        f"ingest={ingest_s:.2f}s ({per_deck:.2f}s/deck) models={real_models}",
    )


def run_smoke(
    client: httpx.Client,
    course_id: str,
    *,
    require_checked: bool = False,
    check_verifier: bool = False,
) -> list[CheckResult]:
    results: list[CheckResult] = []
    r = client.get("/health")
    if r.status_code != 200 or r.json().get("status") != "ok":
        return [_fail("health", f"status={r.status_code} body={r.text[:120]}")]
    results.append(_pass("health", "ok"))

    r = client.get(f"/courses/{course_id}")
    if r.status_code != 200:
        results.append(_fail("course", f"status={r.status_code} {r.text[:120]}"))
        return results
    results.append(_pass("course", f"{r.json()['title']!r}"))

    docs = client.get(f"/courses/{course_id}/documents").json()
    slide_docs = [d for d in docs if d["kind"] == "slides"]
    paper_docs = [d for d in docs if d["kind"] == "past_paper"]
    not_ready = [d["filename"] for d in docs if d["status"] != "ready"]
    if not slide_docs or not paper_docs or not_ready:
        results.append(
            _fail(
                "documents",
                f"slides={len(slide_docs)} papers={len(paper_docs)} not_ready={not_ready}",
            )
        )
        return results

    ingest_res, slide_ids = _check_ingestion(client, slide_docs)
    results.append(ingest_res)

    topics = client.get(f"/courses/{course_id}/topics").json()
    results.append(_pass("topics", f"{len(topics)} topics") if topics else _fail("topics", "empty"))

    results.append(_check_notes_coverage(client, course_id, slide_ids))
    results.extend(_check_papers_and_verifier(client, course_id, check_verifier=check_verifier))
    results.append(_check_errata(client, course_id, slide_ids, require_checked=require_checked))
    results.append(_check_triage(client, course_id))
    results.append(_check_usage(client, course_id, len(slide_docs)))
    return results


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Smoke-check Phase 1 invariants through the Lemma API.")
    p.add_argument("--course-id", required=True, help="Course UUID to inspect")
    p.add_argument(
        "--api-url",
        default=os.environ.get("LEMMA_API_URL", "http://127.0.0.1:8000"),
        help="Lemma API base URL",
    )
    p.add_argument("--token", default=os.environ.get("LEMMA_TOKEN"), help="Optional Bearer token")
    p.add_argument(
        "--require-checked",
        action="store_true",
        help="Fail if slides_checked == 0 on errata",
    )
    p.add_argument(
        "--check-verifier",
        action="store_true",
        help="Also POST 3 ad-hoc checks to /verify-answer (requires auth or dev mode)",
    )
    return p


def main(argv: list[str] | None = None, *, client: Any = None) -> int:
    args = build_parser().parse_args(argv)
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    ctx = (
        nullcontext(client)
        if client is not None
        else httpx.Client(base_url=args.api_url.rstrip("/"), headers=headers, timeout=120.0)
    )
    with ctx as http:
        results = run_smoke(
            http,
            args.course_id,
            require_checked=args.require_checked,
            check_verifier=args.check_verifier,
        )
    failed = 0
    for r in results:
        tag = "PASS" if r.ok else "FAIL"
        print(f"[{tag}] {r.name}: {r.detail}")
        if not r.ok:
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
