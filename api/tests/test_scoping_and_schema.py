"""Per-user scoping and migration/model parity."""

import uuid

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.config import Settings
from app.models import Base, Course, Document, User


def _other_users_document(client: TestClient) -> tuple[uuid.UUID, uuid.UUID]:
    factory = client.app.state.sessionmaker
    with factory() as session:
        other = User(email="someone-else@example.com")
        course = Course(user=other, title="Not yours")
        doc = Document(
            course=course,
            kind="slides",
            filename="x.pdf",
            content_type="application/pdf",
            size_bytes=1,
            storage_key="documents/missing.pdf",
            page_count=5,
        )
        session.add_all([other, course, doc])
        session.commit()
        return course.id, doc.id


def test_other_users_resources_are_404(client: TestClient) -> None:
    course_id, doc_id = _other_users_document(client)
    assert client.get("/courses").json() == []
    assert client.get(f"/courses/{course_id}").status_code == 404
    assert client.get(f"/courses/{course_id}/documents").status_code == 404
    res = client.post(
        f"/courses/{course_id}/documents",
        files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 404
    assert client.get(f"/documents/{doc_id}").status_code == 404
    assert client.get(f"/documents/{doc_id}/file").status_code == 404
    assert client.get(f"/documents/{doc_id}/notes").status_code == 404
    res = client.put(f"/documents/{doc_id}/pages/1/notes/left", json={"text": "", "strokes": []})
    assert res.status_code == 404


def test_dev_user_created_once(client: TestClient, settings: Settings) -> None:
    client.post("/courses", json={"title": "A"})
    client.post("/courses", json={"title": "B"})
    with client.app.state.sessionmaker() as session:
        users = session.query(User).filter_by(email=settings.dev_user_email).all()
    assert len(users) == 1


def test_migrations_match_models(settings: Settings) -> None:
    """`alembic upgrade head` (run by the fixture) yields exactly the ORM schema."""
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    engine.dispose()
    # On Postgres + pgvector, migration 0002 adds chunks.embedding_vec on purpose outside
    # the ORM (see app/ai/vectors.py); everything else must match.
    diff = [d for d in diff if not _is_pgvector_column(d)]
    assert diff == []


def _is_pgvector_column(entry: object) -> bool:
    return (
        isinstance(entry, tuple)
        and len(entry) == 4
        and entry[0] == "remove_column"
        and entry[2] == "chunks"
        and getattr(entry[3], "name", None) == "embedding_vec"
    )
