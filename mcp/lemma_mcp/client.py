"""HTTP client for the Lemma API, with errors written for an AI assistant to read.

Every failure becomes a :class:`LemmaError` whose message says what went wrong and what to
do next, so a tool can pass it straight back to the model instead of a stack trace.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import anyio
import httpx2 as httpx

from lemma_mcp.config import Config

JSON = Any

#: ``(progress 0..1, message)``. Tools wire this to MCP progress notifications.
ProgressFn = Callable[[float, str], Awaitable[None]]


class LemmaError(Exception):
    """A readable failure: show ``str(error)`` to the assistant as-is."""

    def __init__(self, message: str, *, status: int | None = None, detail: str = "") -> None:
        super().__init__(message)
        #: HTTP status of the failed request, when there was one.
        self.status = status
        #: The API's own ``detail`` text.
        self.detail = detail


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
    except (ValueError, AttributeError):
        return False
    return True


def require_uuid(value: str, name: str, *, hint: str = "") -> str:
    """Normalise a UUID argument, or explain what a valid one looks like."""
    try:
        return str(uuid.UUID(str(value).strip()))
    except (ValueError, AttributeError):
        extra = f" {hint}" if hint else ""
        raise LemmaError(
            f"{name} must be a UUID like 123e4567-e89b-12d3-a456-426614174000, "
            f"got {value!r}.{extra}"
        ) from None


def _detail_text(detail: Any) -> str:
    """FastAPI puts a string, or a list of ``{loc, msg}``, in ``detail``."""
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                loc = ".".join(str(p) for p in item.get("loc", []) if p not in ("body", "query"))
                msg = str(item.get("msg", item))
                parts.append(f"{loc}: {msg}" if loc else msg)
            else:
                parts.append(str(item))
        return "; ".join(parts)
    return str(detail)


def error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    detail = _detail_text(body.get("detail")) if isinstance(body, dict) and "detail" in body else ""
    return detail or (response.text or "").strip()[:300]


def explain_http_error(response: httpx.Response, method: str, path: str) -> str:
    detail = error_detail(response)
    code = response.status_code
    where = f"{method} {path}"
    if code == 401:
        return (
            f"Lemma rejected the credentials ({where}: 401 {detail}). Set LEMMA_TOKEN to a "
            "current Supabase access token, or run the API with AUTH_MODE=dev."
        )
    if code == 403:
        return f"Not allowed ({where}): {detail}"
    if code == 404:
        return (
            f"Not found ({where}): {detail}. Check the id with list_courses, list_documents "
            "or the tool that returned it."
        )
    if code == 409:
        return f"Conflict ({where}): {detail}"
    if code == 413:
        return f"Too large ({where}): {detail}"
    if code == 415:
        return f"Unsupported file type ({where}): {detail}"
    if code == 422:
        return f"Invalid request ({where}): {detail}"
    if code == 429:
        return f"Rate limited by Lemma ({where}). Wait a moment and try again."
    if code == 503:
        return f"Lemma is temporarily unavailable ({where}): {detail or 'try again shortly'}."
    if code >= 500:
        return f"Lemma had an internal error ({where}: {code}). {detail}".strip()
    return f"Unexpected response ({where}: {code}): {detail}"


@dataclass
class SlideRef:
    id: str
    document_id: str
    filename: str
    number: int
    title: str | None
    url: str

    @property
    def ref(self) -> str:
        return f"{self.filename}#{self.number}"


class LemmaClient:
    def __init__(self, config: Config, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        headers = {"Accept": "application/json", "User-Agent": "lemma-mcp"}
        if config.token:
            headers["Authorization"] = f"Bearer {config.token}"
        self._http = httpx.AsyncClient(
            base_url=config.api_url,
            headers=headers,
            timeout=config.timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- requests -----------------------------------------------------------------------

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: JSON = None,
        files: Any = None,
        data: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> JSON:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = await self._http.request(
                method,
                path,
                params=params or None,
                json=json,
                files=files,
                data=data,
                timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
            )
        except httpx.TimeoutException as exc:
            raise LemmaError(
                f"Lemma did not answer {method} {path} in time ({type(exc).__name__}). "
                "It may be busy; try again, or raise LEMMA_TIMEOUT."
            ) from exc
        except httpx.TransportError as exc:
            raise LemmaError(
                f"Cannot reach Lemma at {self.config.api_url} ({type(exc).__name__}: {exc}). "
                "Is the API running, and is LEMMA_API_URL right?"
            ) from exc
        if response.status_code >= 400:
            raise LemmaError(
                explain_http_error(response, method, path),
                status=response.status_code,
                detail=error_detail(response),
            )
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise LemmaError(
                f"{method} {path} returned something that is not JSON. Is LEMMA_API_URL "
                f"({self.config.api_url}) really the Lemma API?"
            ) from exc

    async def get(self, path: str, **params: Any) -> JSON:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, json: JSON = None, **kwargs: Any) -> JSON:
        return await self.request("POST", path, json=json, **kwargs)

    async def put(self, path: str, json: JSON = None) -> JSON:
        return await self.request("PUT", path, json=json)

    async def patch(self, path: str, json: JSON = None) -> JSON:
        return await self.request("PATCH", path, json=json)

    # -- polling ------------------------------------------------------------------------

    async def wait_for_job(
        self,
        job: dict[str, Any],
        *,
        label: str,
        progress: ProgressFn | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Poll ``GET /jobs/{id}`` until the job is ``done`` or ``failed``.

        Returns the last job state. A job still running at the timeout is returned as-is
        (status ``queued`` or ``running``), so the caller can say so and hand back the job id.
        A failed job raises, with the job's own error message.
        """
        timeout = self.config.job_timeout if timeout is None else timeout
        job_id = job["id"]
        elapsed = 0.0
        while True:
            status = job.get("status")
            if progress is not None:
                await progress(
                    float(job.get("progress") or 0.0), f"{label}: {status} ({elapsed:.0f}s)"
                )
            if status == "done":
                return job
            if status == "failed":
                raise LemmaError(
                    f"{label} failed after {job.get('attempts')} attempt(s): "
                    f"{job.get('error') or 'no error message'}. "
                    f"You can retry with POST /jobs/{job_id}/retry or by running the tool again."
                )
            if elapsed >= timeout:
                return job
            await anyio.sleep(self.config.poll_interval)
            elapsed += max(self.config.poll_interval, 0.001)
            job = await self.get(f"/jobs/{job_id}")

    async def wait_for_document(
        self,
        document: dict[str, Any],
        *,
        progress: ProgressFn | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Poll ``GET /documents/{id}`` until it is ``ready`` or ``failed``."""
        timeout = self.config.job_timeout if timeout is None else timeout
        elapsed = 0.0
        name = document.get("filename", "document")
        while True:
            status = document.get("status")
            if progress is not None:
                await progress(
                    float(document.get("progress") or 0.0), f"{name}: {status} ({elapsed:.0f}s)"
                )
            if status in ("ready", "failed") or elapsed >= timeout:
                return document
            await anyio.sleep(self.config.poll_interval)
            elapsed += max(self.config.poll_interval, 0.001)
            document = await self.get(f"/documents/{document['id']}")

    # -- slide references ---------------------------------------------------------------

    def slide_url(self, document_id: str, number: int) -> str:
        return f"{self.config.web_url}/documents/{document_id}?slide={number}"

    async def slide_index(
        self, course_id: str, *, documents: list[dict[str, Any]] | None = None
    ) -> dict[str, SlideRef]:
        """Slide id -> reference, across every ready document of the course."""
        documents = (
            documents
            if documents is not None
            else await self.get(f"/courses/{course_id}/documents")
        )
        index: dict[str, SlideRef] = {}
        for doc in documents:
            if doc.get("status") != "ready" or not doc.get("slide_count"):
                continue
            for slide in await self.get(f"/documents/{doc['id']}/slides"):
                index[slide["id"]] = SlideRef(
                    id=slide["id"],
                    document_id=doc["id"],
                    filename=doc["filename"],
                    number=slide["number"],
                    title=slide.get("title"),
                    url=self.slide_url(doc["id"], slide["number"]),
                )
        return index
