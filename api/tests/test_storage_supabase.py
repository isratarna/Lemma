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
from app.main import create_app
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
            return httpx.Response(200, headers={"Content-Length": str(len(self.objects[key]))})
        if request.method == "GET":
            data = self.objects[key]
            rng = request.headers.get("range")
            if rng and rng.startswith("bytes="):
                start_s, _, end_s = rng[6:].partition("-")
                start = int(start_s)
                end = min(len(data) - 1, int(end_s)) if end_s else len(data) - 1
                return httpx.Response(
                    206,
                    content=data[start : end + 1],
                    headers={"Content-Range": f"bytes {start}-{end}/{len(data)}"},
                )
            return httpx.Response(200, content=data)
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

    # Full stream advertises Accept-Ranges and returns the exact PDF.
    res = client.get(f"/documents/{doc['id']}/file")
    assert res.status_code == 200
    assert res.content == deck
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["accept-ranges"] == "bytes"
    assert 'filename="remote.pdf"' in res.headers["content-disposition"]

    # Range requests return 206 Partial Content with exact byte slices (used by PDF.js).
    r1 = client.get(f"/documents/{doc['id']}/file", headers={"Range": "bytes=0-7"})
    assert r1.status_code == 206
    assert r1.content == deck[:8]
    assert r1.headers["content-range"] == f"bytes 0-7/{len(deck)}"
    assert r1.headers["content-length"] == "8"

    r2 = client.get(f"/documents/{doc['id']}/file", headers={"Range": "bytes=-16"})
    assert r2.status_code == 206
    assert r2.content == deck[-16:]

    r_bad = client.get(
        f"/documents/{doc['id']}/file", headers={"Range": f"bytes={len(deck) + 10}-"}
    )
    assert r_bad.status_code == 416
    assert r_bad.headers["content-range"] == f"bytes */{len(deck)}"

    # Slide crop PNG rendering works from remote storage as well.
    img = client.get(f"/slides/{slides[0]['id']}/image")
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"
    assert img.content.startswith(b"\x89PNG")


def test_create_app_uses_make_storage(settings: Settings) -> None:
    cfg = settings.model_copy(
        update={
            "storage_backend": "supabase",
            "supabase_url": URL,
            "supabase_service_role_key": KEY,
        }
    )
    app = create_app(cfg)
    assert isinstance(app.state.storage, SupabaseStorage)
