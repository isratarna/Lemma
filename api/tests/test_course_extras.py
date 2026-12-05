"""Course description, single-slide lookup and the ad-hoc verify-answer endpoint."""

import uuid

from fastapi.testclient import TestClient

from app.models import Slide

from .papers_helpers import JsonSandbox, course_with_paper, other_users_course, program


def test_course_description_create_get_update(client: TestClient) -> None:
    res = client.post(
        "/courses", json={"title": "MIT 6.041", "description": "  CC BY-NC-SA 4.0, MIT OCW  "}
    )
    assert res.status_code == 201, res.text
    course = res.json()
    assert course["description"] == "CC BY-NC-SA 4.0, MIT OCW"
    assert client.get(f"/courses/{course['id']}").json()["description"] == course["description"]

    # Without a description the field is present and null.
    plain = client.post("/courses", json={"title": "Plain"}).json()
    assert plain["description"] is None

    res = client.patch(f"/courses/{course['id']}", json={"title": "Probability"})
    assert res.status_code == 200, res.text
    assert res.json()["title"] == "Probability"
    assert res.json()["description"] == "CC BY-NC-SA 4.0, MIT OCW"  # untouched

    res = client.patch(f"/courses/{course['id']}", json={"description": None})
    assert res.json()["description"] is None

    assert client.patch(f"/courses/{course['id']}", json={"title": ""}).status_code == 422
    assert client.patch(f"/courses/{course['id']}", json={"colour": "red"}).status_code == 422


def test_course_update_is_scoped(client: TestClient) -> None:
    other_course, _doc, _q = other_users_course(client)
    res = client.patch(f"/courses/{other_course}", json={"title": "Mine now"})
    assert res.status_code == 404


def test_get_single_slide(client: TestClient) -> None:
    pc = course_with_paper(client)
    slides = client.get(f"/documents/{pc.deck['id']}/slides").json()
    assert slides
    one = client.get(f"/slides/{slides[1]['id']}")
    assert one.status_code == 200, one.text
    assert one.json() == slides[1]

    img = client.get(f"/slides/{slides[1]['id']}/image")
    assert img.status_code == 200, img.text
    assert img.headers["content-type"] == "image/png"
    assert img.content.startswith(b"\x89PNG")

    assert client.get(f"/slides/{uuid.uuid4()}").status_code == 404
    assert client.get(f"/slides/{uuid.uuid4()}/image").status_code == 404


def test_get_single_slide_is_scoped(client: TestClient) -> None:
    other_course, other_doc, _q = other_users_course(client)
    with client.app.state.sessionmaker() as session:
        slide = Slide(
            document_id=other_doc,
            course_id=other_course,
            page=1,
            index_on_page=0,
            number=1,
            bbox=[0.0, 0.0, 1.0, 1.0],
            text="secret",
        )
        session.add(slide)
        session.commit()
        slide_id = slide.id
    assert client.get(f"/slides/{slide_id}").status_code == 404
    assert client.get(f"/slides/{slide_id}/image").status_code == 404


def test_verify_answer_endpoint(client: TestClient) -> None:
    pc = course_with_paper(client, responders={"SolutionProgram": program})
    sandbox = JsonSandbox(6)
    client.app.state.services.verifier_sandbox = sandbox
    url = f"/courses/{pc.course_id}/verify-answer"
    question = "How many ways can you choose 2 of 4 items?"

    wrong = client.post(url, json={"question": question, "answer": "7"})
    assert wrong.status_code == 200, wrong.text
    wrong_body = wrong.json()
    assert wrong_body["verdict"] == "disagrees"
    assert wrong_body["corrected_answer"] == "6"
    assert wrong_body["program"] is not None
    assert "computed" in wrong_body["program"]
    assert wrong_body["output"] is not None
    assert '"value": 6' in wrong_body["output"]
    assert wrong_body["attempts"] >= 1

    right = client.post(url, json={"question": question, "answer": "6", "context": "C(4,2)"})
    assert right.json()["verdict"] == "agrees"
    assert sandbox.runs

    assert client.post(url, json={"question": question, "answer": ""}).status_code == 422
    other_course, _doc, _q = other_users_course(client)
    res = client.post(
        f"/courses/{other_course}/verify-answer", json={"question": "q", "answer": "1"}
    )
    assert res.status_code == 404


def test_verify_answer_endpoint_verifier_off(client: TestClient) -> None:
    client.app.state.settings.verifier_enabled = False
    pc = course_with_paper(client, responders={"SolutionProgram": program})
    sandbox = JsonSandbox(6)
    client.app.state.services.verifier_sandbox = sandbox
    res = client.post(
        f"/courses/{pc.course_id}/verify-answer", json={"question": "2 of 4?", "answer": "7"}
    )
    assert res.status_code == 200, res.text
    assert res.json()["verdict"] == "unverifiable"
    assert "VERIFIER_ENABLED" in res.json()["reason"]
    assert sandbox.runs == []
