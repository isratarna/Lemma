import json
import uuid
from datetime import datetime

from fastapi.testclient import TestClient

STROKE = {"points": [[0.1, 0.2, 0.5], [0.15, 0.25, 0.6]], "color": "#1e293b", "size": 4}


def note_url(doc: dict, page: int = 1, side: str = "left") -> str:
    return f"/documents/{doc['id']}/pages/{page}/notes/{side}"


def test_upsert_creates_then_overwrites(client: TestClient, document: dict) -> None:
    assert client.get(f"/documents/{document['id']}/notes").json() == []

    res = client.put(note_url(document, 2, "left"), json={"text": "first", "strokes": [STROKE]})
    assert res.status_code == 200, res.text
    note = res.json()
    assert set(note) == {"document_id", "page", "side", "text", "strokes", "updated_at"}
    assert note["document_id"] == document["id"]
    assert (note["page"], note["side"], note["text"]) == (2, "left", "first")
    assert note["strokes"] == [STROKE]
    first_updated = datetime.fromisoformat(note["updated_at"])
    assert first_updated.tzinfo is not None

    res = client.put(note_url(document, 2, "left"), json={"text": "second", "strokes": []})
    assert res.status_code == 200
    second = res.json()
    assert second["text"] == "second"
    assert second["strokes"] == []
    assert datetime.fromisoformat(second["updated_at"]) >= first_updated

    notes = client.get(f"/documents/{document['id']}/notes").json()
    assert len(notes) == 1
    assert notes[0] == second


def test_left_and_right_are_independent(client: TestClient, document: dict) -> None:
    client.put(note_url(document, 1, "right"), json={"text": "R1", "strokes": []})
    client.put(note_url(document, 1, "left"), json={"text": "L1", "strokes": []})
    client.put(note_url(document, 3, "left"), json={"text": "L3", "strokes": [STROKE]})
    notes = client.get(f"/documents/{document['id']}/notes").json()
    assert [(n["page"], n["side"], n["text"]) for n in notes] == [
        (1, "left", "L1"),
        (1, "right", "R1"),
        (3, "left", "L3"),
    ]


def test_page_out_of_range(client: TestClient, document: dict) -> None:
    assert document["page_count"] == 3
    res = client.put(note_url(document, 4), json={"text": "x", "strokes": []})
    assert res.status_code == 422
    assert "out of range" in res.json()["detail"]
    assert client.put(note_url(document, 0), json={"text": "x", "strokes": []}).status_code == 422
    assert client.put(note_url(document, 3), json={"text": "x", "strokes": []}).status_code == 200


def test_invalid_side(client: TestClient, document: dict) -> None:
    res = client.put(note_url(document, 1, "top"), json={"text": "x", "strokes": []})
    assert res.status_code == 422


def test_unknown_document_notes(client: TestClient) -> None:
    doc = {"id": str(uuid.uuid4())}
    assert client.get(f"/documents/{doc['id']}/notes").status_code == 404
    assert client.put(note_url(doc), json={"text": "x", "strokes": []}).status_code == 404


def test_stroke_validation(client: TestClient, document: dict) -> None:
    bad_strokes = [
        {"points": [[0.1, 0.2, 0.3, 0.4]], "color": "#000", "size": 2},  # 4-tuple
        {"points": [[0.1]], "color": "#000", "size": 2},  # 1-tuple
        {"points": [["a", 0.2, 0.3]], "color": "#000", "size": 2},  # not a number
        {"points": [[0.1, 0.2, 0.3]], "size": 2},  # missing colour
        {"points": [[0.1, 0.2, 0.3]], "color": "#000", "size": 0},  # zero size
        {"points": [[0.1, 0.2, 0.3]], "color": "red; }", "size": 2},  # junk colour
        {"points": [[0.1, 0.2, 0.3]], "color": "#000", "size": 2, "extra": 1},
        {"points": "nope", "color": "#000", "size": 2},
    ]
    for stroke in bad_strokes:
        res = client.put(note_url(document), json={"text": "", "strokes": [stroke]})
        assert res.status_code == 422, stroke


def test_stroke_normalisation(client: TestClient, document: dict) -> None:
    stroke = {
        "points": [[-0.02, 1.01, 1.4], [0.5, 0.5]],
        "color": "rgb(30, 41, 59)",
        "size": 2.5,
    }
    res = client.put(note_url(document), json={"text": "", "strokes": [stroke]})
    assert res.status_code == 200, res.text
    assert res.json()["strokes"][0]["points"] == [[0.0, 1.0, 1.0], [0.5, 0.5, 0.5]]


def test_notes_payload_cap(client: TestClient, document: dict) -> None:
    # ~2.5 MB of points: rejected by the request body limit before parsing.
    points = [[0.123456789, 0.987654321, 0.5]] * 9_000
    strokes = [{"points": points, "color": "#000", "size": 2}] * 8
    body = json.dumps({"text": "", "strokes": strokes})
    assert len(body) > 2 * 1024 * 1024
    res = client.put(
        note_url(document),
        content=body,
        headers={"Content-Type": "application/json", "Origin": "http://localhost:3000"},
    )
    assert res.status_code == 413
    # The browser can only read the error if CORS headers are on it.
    assert res.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_note_text_cap(client: TestClient, document: dict) -> None:
    res = client.put(note_url(document), json={"text": "a" * 100_001, "strokes": []})
    assert res.status_code == 422
