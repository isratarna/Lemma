"""Offline tests for scripts/smoke_real.py (mocked transport + real FastAPI TestClient)."""

import json
from collections.abc import Callable
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from scripts import seed_demo, smoke_real

from .conftest import FakeOcw

COURSE_ID = "c1"


def _base_routes() -> dict[str, Any]:
    return {
        "/health": {"status": "ok"},
        f"/courses/{COURSE_ID}": {"id": COURSE_ID, "title": "6.041 Demo"},
        f"/courses/{COURSE_ID}/documents": [
            {"id": "d_slide", "kind": "slides", "filename": "L01.pdf", "status": "ready"},
            {"id": "d_paper", "kind": "past_paper", "filename": "Q1.pdf", "status": "ready"},
        ],
        "/documents/d_slide/slides": [
            {"id": "s1", "bbox": [0.0, 0.0, 0.5, 1.0]},
            {"id": "s2", "bbox": [0.5, 0.0, 1.0, 1.0]},
        ],
        f"/courses/{COURSE_ID}/topics": [{"id": "t1", "name": "Axioms"}],
        f"/courses/{COURSE_ID}/study-notes": {
            "sections": [{"points": [{"text": "Axioms", "slide_ids": ["s1"]}]}]
        },
        f"/courses/{COURSE_ID}/coverage": {
            "generated": True,
            "cited_slides": 1,
            "slides_with_text": 2,
            "skipped": [{"slide_id": "s2", "reason": "admin"}],
            "missing": [],
        },
        f"/courses/{COURSE_ID}/papers": [
            {
                "id": "p1",
                "filename": "Q1.pdf",
                "segmenter": "llm",
                "segmented_at": "2026-01-01T00:00:00Z",
                "question_count": 1,
            }
        ],
        f"/courses/{COURSE_ID}/questions": [
            {
                "id": "q1",
                "label": "1(a)",
                "is_leaf": True,
                "topics": [{"id": "t1", "name": "Axioms"}],
                "answer": {"verdict": "agrees", "computed": "0.5"},
            }
        ],
        f"/courses/{COURSE_ID}/errata": {"slides_checked": 2, "items": []},
        f"/courses/{COURSE_ID}/triage": {
            "cutoff_rank": 1,
            "entries": [
                {"rank": 1, "marks_per_hour": 12.0, "above_cutoff": True},
                {"rank": 2, "marks_per_hour": 4.0, "above_cutoff": False},
            ],
        },
        f"/courses/{COURSE_ID}/usage": {
            "total": {"calls": 10, "cache_hits": 2, "cost_usd": 0.01},
            "by_model": [{"model": "gemini-3.5-flash-lite"}],
            "processing": {"ingest_document": {"seconds": 1.5}},
        },
    }


def _mock_client(
    overrides: dict[str, Any] | None = None,
    *,
    pdf_bytes: bytes = b"%PDF-1.4\n%",
    pdf_status: int = 206,
    health_status: int = 200,
    verify_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> httpx.Client:
    routes = _base_routes()
    if overrides:
        routes.update(overrides)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/health" and health_status != 200:
            return httpx.Response(health_status, text="down")
        if path == "/documents/d_slide/file":
            return httpx.Response(pdf_status, content=pdf_bytes)
        if path == f"/courses/{COURSE_ID}/verify-answer":
            body = json.loads(request.content.decode("utf-8"))
            if verify_handler is not None:
                return httpx.Response(200, json=verify_handler(body))
            ans = body.get("answer", "")
            q = body.get("question", "")
            if "Prove" in q:
                verdict = "unverifiable"
            elif ans == "1/2":
                verdict = "agrees"
            else:
                verdict = "disagrees"
            return httpx.Response(200, json={"verdict": verdict})
        if path in routes:
            return httpx.Response(200, json=routes[path])
        return httpx.Response(404, text=f"unhandled {path}")

    return httpx.Client(base_url="http://test.local", transport=httpx.MockTransport(handler))


def test_smoke_main_passes_all_invariants_against_mock_api(capsys):
    with _mock_client() as client:
        code = smoke_real.main(
            ["--course-id", COURSE_ID, "--require-checked", "--check-verifier"],
            client=client,
        )
    assert code == 0
    out = capsys.readouterr().out
    lines = [line for line in out.strip().splitlines() if line]
    assert len(lines) == 11
    assert all(line.startswith("[PASS] ") for line in lines)


@pytest.mark.parametrize(
    ("name", "client_kwargs"),
    [
        ("health", {"health_status": 503}),
        (
            "ingestion",
            {
                "overrides": {
                    "/documents/d_slide/slides": [{"id": "s1", "bbox": [0.8, 0.0, 0.2, 1.0]}]
                }
            },
        ),
        (
            "ingestion",
            {"pdf_bytes": b"<html>not-a-pdf</html>", "pdf_status": 200},
        ),
        (
            "notes_coverage",
            {
                "overrides": {
                    f"/courses/{COURSE_ID}/coverage": {
                        "generated": True,
                        "cited_slides": 1,
                        "slides_with_text": 2,
                        "skipped": [],
                        "missing": ["s2"],
                    }
                }
            },
        ),
        (
            "notes_coverage",
            {
                "overrides": {
                    f"/courses/{COURSE_ID}/study-notes": {
                        "sections": [{"points": [{"text": "bad", "slide_ids": ["nonexistent"]}]}]
                    }
                }
            },
        ),
        (
            "verifier_stored",
            {
                "overrides": {
                    f"/courses/{COURSE_ID}/questions": [
                        {
                            "id": "q1",
                            "label": "1(a)",
                            "is_leaf": True,
                            "topics": [{"id": "t1", "name": "Axioms"}],
                            "answer": {"verdict": "disagrees", "computed": None},
                        }
                    ]
                }
            },
        ),
        (
            "errata",
            {"overrides": {f"/courses/{COURSE_ID}/errata": {"slides_checked": 0, "items": []}}},
        ),
        (
            "triage",
            {
                "overrides": {
                    f"/courses/{COURSE_ID}/triage": {
                        "cutoff_rank": 1,
                        "entries": [
                            {"rank": 1, "marks_per_hour": 3.0, "above_cutoff": True},
                            {"rank": 2, "marks_per_hour": 9.0, "above_cutoff": False},
                        ],
                    }
                }
            },
        ),
        (
            "usage",
            {
                "overrides": {
                    f"/courses/{COURSE_ID}/usage": {
                        "total": {"calls": 3, "cache_hits": 0, "cost_usd": 0.0},
                        "by_model": [{"model": "fake-model"}],
                        "processing": {},
                    }
                }
            },
        ),
    ],
)
def test_smoke_detects_broken_invariants(name: str, client_kwargs: dict[str, Any]):
    with _mock_client(**client_kwargs) as client:
        results = {r.name: r for r in smoke_real.run_smoke(client, COURSE_ID, require_checked=True)}
    assert name in results
    assert not results[name].ok


def test_smoke_main_returns_nonzero_when_any_check_fails(capsys):
    with _mock_client(overrides={f"/courses/{COURSE_ID}/topics": []}) as client:
        code = smoke_real.main(["--course-id", COURSE_ID], client=client)
    assert code == 1
    assert "[FAIL] topics:" in capsys.readouterr().out


def test_smoke_endpoint_contracts_against_real_fastapi_app(ocw: FakeOcw, api: TestClient, capsys):
    assert seed_demo.main(["--limit", "1", "--generate"], ocw=ocw.client(), api=api) == 0
    out = capsys.readouterr().out
    course_id = out.rsplit("DEMO_COURSE_IDS=", 1)[1].split(maxsplit=1)[0]

    results = {
        r.name: r
        for r in smoke_real.run_smoke(api, course_id, require_checked=False, check_verifier=False)
    }
    assert results["health"].ok
    assert results["course"].ok
    assert results["ingestion"].ok
    assert results["topics"].ok
    assert results["notes_coverage"].ok
    assert results["verifier_stored"].ok
    assert results["errata"].ok
    assert results["triage"].ok
    # Offline fixture uses FakeLLM, which smoke_real intentionally rejects on usage.
    assert not results["usage"].ok and "fake-" in results["usage"].detail
