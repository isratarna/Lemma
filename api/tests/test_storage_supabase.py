"""SupabaseStorage against an in-memory fake of the Supabase Storage REST API.

Everything goes through ``httpx2.MockTransport``: no network.
"""

import io
import json
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import make_engine, make_sessionmaker
from app.services import build_services
from app.storage import LocalStorage
from app.storage_supabase import SupabaseStorage, make_storage

from . import pdfgen

URL = "https://abcd1234.supabase.co"
KEY = "service-role-key"
BUCKET = "documents"
PREFIX = f"/storage/v1/object/{BUCKET}/"


@dataclass
class FakeSupabaseStorage:
    """Just enough of storage-api: upload (upsert), download, HEAD, bulk delete."""

    objects: dict[str, bytes] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    fail_with: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert request.headers["apikey"] == KEY
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, json={"error": "boom"})
        path = request.url.raw_path.decode().split("?")[0]
        if request.method == "DELETE" and path == f"/storage/v1/object/{BUCKET}":
            for key in json.loads(request.content)["prefixes"]:
                self.objects.pop(key, None)
            return httpx.Response(200, json=[])
        assert path.startswith(PREFIX), path
        key = httpx.URL(path).path[len(PREFIX) :]  # percent-decoded
        if request.method == "POST":
            assert request.headers["x-upsert"] == "true"
            self.objects[key] = request.content
            return httpx.Response(200, json={"Key": f"{BUCKET}/{key}"})
        if key not in self.objects:
            # storage-api answers a missing object with 400 and statusCode "404".
            return httpx.Response(400, json={"statusCode": "404", "error": "not_found"})
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.method == "GET":
            return httpx.Response(200, content=self.objects[key])
        return httpx.Response(405)


@pytest.fixture
def fake() -> FakeSupabaseStorage:
    return FakeSupabaseStorage()


@pytest.fixture
def storage(fake: FakeSupabaseStorage) -> SupabaseStorage:
    return SupabaseStorage(
        URL + "/", KEY, BUCKET, client=httpx.Client(transport=httpx.MockTransport(fake))
    )


def test_round_trip(storage: SupabaseStorage, fake: FakeSupabaseStorage) -> None:
    key = "documents/a b+c.pdf"
    assert not storage.exists(key)
    storage.save(key, io.BytesIO(b"%PDF-1.4 hello"))
    assert fake.objects == {key: b"%PDF-1.4 hello"}
    # Spaces etc. are percent-encoded, slashes kept.
    upload = fake.requests[-1]
    assert upload.method == "POST"
    assert upload.url.raw_path.decode() == f"{PREFIX}documents/a%20b%2Bc.pdf"
    assert upload.headers["content-type"] == "application/octet-stream"

    assert storage.exists(key)
    with storage.open(key) as fh:
        assert fh.read() == b"%PDF-1.4 hello"
    assert storage.local_path(key) is None

    storage.save(key, io.BytesIO(b"v2"))  # upsert overwrites
    with storage.open(key) as fh:
        assert fh.read() == b"v2"

    storage.delete(key)
    assert not storage.exists(key)
    storage.delete(key)  # deleting a missing object is fine
    with pytest.raises(FileNotFoundError):
        storage.open(key)


def test_large_objects_spool_to_disk(storage: SupabaseStorage) -> None:
    data = bytes(range(256)) * (40 * 1024)  # 10 MB, above the 8 MB in-memory spool
    storage.save("documents/big.pdf", io.BytesIO(data))
    with storage.open("documents/big.pdf") as fh:
        assert fh.read() == data


@pytest.mark.parametrize("key", ["", "/etc/passwd", "../secret", "documents/../../x"])
def test_bad_keys_are_rejected(storage: SupabaseStorage, key: str) -> None:
    with pytest.raises(ValueError, match="bad storage key"):
        storage.exists(key)


def test_server_errors_raise(storage: SupabaseStorage, fake: FakeSupabaseStorage) -> None:
    fake.fail_with = 500
    with pytest.raises(httpx.HTTPStatusError):
        storage.save("documents/x.pdf", io.BytesIO(b"x"))
    with pytest.raises(httpx.HTTPStatusError):
        storage.exists("documents/x.pdf")
    with pytest.raises(httpx.HTTPStatusError):
        storage.open("documents/x.pdf")
    with pytest.raises(httpx.HTTPStatusError):
        storage.delete("documents/x.pdf")
    fake.fail_with = 403  # e.g. a wrong service key: never mistaken for "missing"
    with pytest.raises(httpx.HTTPStatusError):
        storage.exists("documents/x.pdf")


# -- selection by STORAGE_BACKEND ----------------------------------------------------------


def test_storage_backend_setting_selects_the_backend(tmp_path) -> None:
    local = make_storage(Settings(storage_dir=tmp_path))
    assert isinstance(local, LocalStorage)

    remote = make_storage(
        Settings(
            storage_backend="supabase",
            supabase_url=URL,
            supabase_service_role_key=KEY,
            supabase_storage_bucket="lemma-files",
        )
    )
    assert isinstance(remote, SupabaseStorage)
    assert remote.base == f"{URL}/storage/v1"
    assert remote.bucket == "lemma-files"

    with pytest.raises(ValueError, match="SUPABASE_SERVICE_ROLE_KEY"):
        Settings(storage_backend="supabase", supabase_url=URL)
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        Settings(storage_backend="supabase", supabase_service_role_key=KEY)


def test_env_selects_supabase(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", URL)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", KEY)
    assert isinstance(make_storage(Settings()), SupabaseStorage)


def test_worker_services_use_the_configured_backend(settings: Settings) -> None:

    cfg = settings.model_copy(
        update={
            "storage_backend": "supabase",
            "supabase_url": URL,
            "supabase_service_role_key": KEY,
        }
    )
    engine = make_engine(cfg.database_url)
    try:
        services = build_services(cfg, engine, make_sessionmaker(engine))
        assert isinstance(services.storage, SupabaseStorage)
    finally:
        engine.dispose()


# -- the API on Supabase storage -----------------------------------------------------------


def test_upload_ingest_and_serve_from_supabase(
    make_client: Callable[[Settings], TestClient],
    settings: Settings,
    storage: SupabaseStorage,
    fake: FakeSupabaseStorage,
) -> None:
    client = make_client(settings)
    # What main.py does once it calls make_storage(settings).
    client.app.state.storage = storage
    client.app.state.services.storage = storage

    course = client.post("/courses", json={"title": "Remote"}).json()
    deck = pdfgen.deck([("Remote slide", ["stored in a bucket"])])
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("remote.pdf", deck, "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text
    doc = res.json()
    assert fake.objects == {f"documents/{doc['id']}.pdf": deck}
    assert not (settings.storage_dir / "documents").exists()

    # The ingest job read the PDF back from the bucket.
    assert client.get(f"/documents/{doc['id']}").json()["status"] == "ready"
    slides = client.get(f"/documents/{doc['id']}/slides").json()
    assert slides[0]["title"] == "Remote slide"

    # Streamed (no Range support without a local file).
    res = client.get(f"/documents/{doc['id']}/file")
    assert res.status_code == 200
    assert res.content == deck
    assert res.headers["content-type"] == "application/pdf"
    assert 'filename="remote.pdf"' in res.headers["content-disposition"]
