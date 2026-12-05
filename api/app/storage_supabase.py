"""Supabase Storage backend for the ``Storage`` protocol, and ``make_storage(settings)``.

Production runs the API and the worker on separate machines, so uploads must live in
shared object storage, not on one machine's disk. This talks to the Storage REST API of
the Supabase project with the service-role key (server side only; the bucket stays
private and the browser never gets a storage URL). ``local_path`` is ``None``, and
:meth:`SupabaseStorage.open_range` forwards HTTP ``Range`` requests so ``GET /documents/{id}/file``
serves ``206 Partial Content`` to PDF.js without buffering the whole object.

Wiring: ``app.main`` (``app.state.storage``) and ``app.services.build_services`` (the
worker) both call ``make_storage(settings)`` so API and worker share Supabase Storage when
``STORAGE_BACKEND=supabase``.

Missing objects: storage-api answers 400 (with ``statusCode: "404"``) or 404; both mean
"not found" here. Any other error status raises ``httpx.HTTPStatusError``.
"""

import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

import httpx2 as httpx

from app.config import Settings
from app.storage import LocalStorage, Storage

SPOOL_BYTES = 8 * 1024 * 1024


class SupabaseStorage:
    def __init__(
        self,
        url: str,
        service_key: str,
        bucket: str,
        *,
        client: httpx.Client | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.base = f"{url.rstrip('/')}/storage/v1"
        self.bucket = bucket
        self._client = client or httpx.Client(timeout=timeout)
        self._headers = {"Authorization": f"Bearer {service_key}", "apikey": service_key}

    def _object_url(self, key: str) -> str:
        if not key or key.startswith("/") or ".." in key.split("/"):
            raise ValueError(f"bad storage key: {key!r}")
        return f"{self.base}/object/{quote(self.bucket)}/{quote(key)}"

    def save(self, key: str, data: BinaryIO) -> None:
        response = self._client.post(
            self._object_url(key),
            content=data.read(),
            headers=self._headers
            | {"x-upsert": "true", "Content-Type": "application/octet-stream"},
        )
        response.raise_for_status()

    def open(self, key: str) -> BinaryIO:
        out = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)  # noqa: SIM115 - returned
        with self._client.stream("GET", self._object_url(key), headers=self._headers) as res:
            if res.status_code in (400, 404):
                out.close()
                raise FileNotFoundError(key)
            res.raise_for_status()
            for chunk in res.iter_bytes():
                out.write(chunk)
        out.seek(0)
        return out  # type: ignore[return-value]

    def delete(self, key: str) -> None:
        response = self._client.request(
            "DELETE",
            f"{self.base}/object/{quote(self.bucket)}",
            json={"prefixes": [key]},
            headers=self._headers,
        )
        if response.status_code not in (400, 404):
            response.raise_for_status()

    def exists(self, key: str) -> bool:
        response = self._client.head(self._object_url(key), headers=self._headers)
        if response.status_code in (400, 404):
            return False
        response.raise_for_status()
        return True

    def size(self, key: str) -> int | None:
        """Total byte size from HEAD Content-Length, or None if not advertised."""
        response = self._client.head(self._object_url(key), headers=self._headers)
        if response.status_code in (400, 404):
            raise FileNotFoundError(key)
        response.raise_for_status()
        raw = response.headers.get("content-length")
        return int(raw) if raw and raw.isdigit() else None

    def open_range(self, key: str, start: int, end: int) -> Iterator[bytes]:
        """Stream an inclusive byte range ``bytes=start-end`` from the object."""
        with self._client.stream(
            "GET",
            self._object_url(key),
            headers=self._headers | {"Range": f"bytes={start}-{end}"},
        ) as res:
            if res.status_code in (400, 404):
                raise FileNotFoundError(key)
            res.raise_for_status()
            if res.status_code == 206:
                yield from res.iter_bytes()
            else:
                # Defensive fallback if an intermediary ignores Range and sends 200 OK.
                pos = 0
                for chunk in res.iter_bytes():
                    c_start = pos
                    c_end = pos + len(chunk) - 1
                    pos += len(chunk)
                    if c_end < start:
                        continue
                    if c_start > end:
                        break
                    yield chunk[max(0, start - c_start) : min(len(chunk), end - c_start + 1)]

    def local_path(self, key: str) -> Path | None:
        return None


def make_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "supabase":
        if not (settings.supabase_url and settings.supabase_service_role_key):
            raise ValueError("STORAGE_BACKEND=supabase needs SUPABASE_URL and the service key")
        return SupabaseStorage(
            settings.supabase_url,
            settings.supabase_service_role_key,
            settings.supabase_storage_bucket,
        )
    return LocalStorage(settings.storage_dir)
