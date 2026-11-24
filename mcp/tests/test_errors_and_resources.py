"""Error messages, resources, auth, configuration and the transports."""

import os
import socket
import subprocess
import sys
import time
from dataclasses import replace

import httpx2 as httpx
import pytest
from mcp import Client, StdioServerParameters

from lemma_mcp.__main__ import main, parse_args
from lemma_mcp.client import LemmaClient, LemmaError, explain_http_error, require_uuid
from lemma_mcp.config import Config, ConfigError
from lemma_mcp.server import build_server

from .conftest import Session
from .fakeapi import COURSE, FakeLemma

pytestmark = pytest.mark.anyio


# -- errors the assistant can act on --------------------------------------------------------


async def test_unauthorized_tells_the_assistant_to_set_the_token(config: Config):
    fake = FakeLemma(token="secret")
    lemma = LemmaClient(config, transport=fake.transport())  # no token configured
    async with Client(build_server(config, client=lemma)) as client:
        result = await client.call_tool("list_courses", {})
    assert result.is_error
    text = result.content[0].text
    assert "LEMMA_TOKEN" in text and "401" in text
    await lemma.aclose()


async def test_token_is_sent_as_a_bearer_header(config: Config):
    fake = FakeLemma(token="secret")
    lemma = LemmaClient(replace(config, token="secret"), transport=fake.transport())
    async with Client(build_server(config, client=lemma)) as client:
        result = await client.call_tool("list_courses", {})
    assert not result.is_error
    assert fake.requests[0].headers["authorization"] == "Bearer secret"
    await lemma.aclose()


async def test_connection_failure_names_the_url(config: Config):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    lemma = LemmaClient(config, transport=httpx.MockTransport(refuse))
    async with Client(build_server(config, client=lemma)) as client:
        result = await client.call_tool("list_courses", {})
    text = result.content[0].text
    assert result.is_error and "http://lemma.test" in text and "LEMMA_API_URL" in text
    await lemma.aclose()


async def test_timeout_is_explained(config: Config):
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    lemma = LemmaClient(config, transport=httpx.MockTransport(slow))
    async with Client(build_server(config, client=lemma)) as client:
        result = await client.call_tool("list_courses", {})
    assert result.is_error and "LEMMA_TIMEOUT" in result.content[0].text
    await lemma.aclose()


async def test_validation_errors_are_flattened(session: Session):
    session.fake.responses[("POST", "/courses")] = (
        422,
        {
            "detail": [
                {"loc": ["body", "title"], "msg": "String should have at most 200 characters"}
            ]
        },
    )
    message = await session.fail("create_course", title="x")
    assert "title: String should have at most 200 characters" in message


async def test_demo_course_write_is_explained(session: Session):
    session.fake.responses[("POST", "/courses")] = (
        403,
        {"detail": "This is a read-only demo course."},
    )
    assert "read-only demo course" in await session.fail("create_course", title="x")


async def test_non_json_reply_hints_at_a_wrong_url(session: Session):
    session.fake.responses[("GET", "/courses")] = lambda r: httpx.Response(
        200, text="<html>hi</html>"
    )
    assert "not JSON" in await session.fail("list_courses")


async def test_bad_arguments_are_rejected_by_the_schema(session: Session):
    result = await session.client.call_tool("list_slides", {"document_id": "x", "limit": 0})
    assert result.is_error


def test_explain_http_error_covers_the_common_statuses():
    def resp(code: int, body: object = None) -> httpx.Response:
        if body is None:
            return httpx.Response(code, text="boom")
        return httpx.Response(code, json=body)

    assert "Not found" in explain_http_error(resp(404, {"detail": "Course not found"}), "GET", "/x")
    assert "Too large" in explain_http_error(resp(413, {"detail": "File too large"}), "POST", "/x")
    assert "Unsupported file type" in explain_http_error(
        resp(415, {"detail": "pdf only"}), "POST", "/x"
    )
    assert "Rate limited" in explain_http_error(resp(429, {"detail": ""}), "GET", "/x")
    assert "internal error" in explain_http_error(resp(500), "GET", "/x")
    assert "temporarily unavailable" in explain_http_error(
        resp(503, {"detail": "jwks"}), "GET", "/x"
    )


def test_require_uuid_normalises_and_explains():
    assert (
        require_uuid(" 123E4567-E89B-12D3-A456-426614174000 ", "id")
        == "123e4567-e89b-12d3-a456-426614174000"
    )
    with pytest.raises(LemmaError, match="id must be a UUID"):
        require_uuid("abc", "id")


# -- resources ------------------------------------------------------------------------------


async def test_resource_templates_are_advertised(session: Session):
    listing = await session.client.list_resource_templates()
    assert {t.uri_template for t in listing.resource_templates} == {
        "lemma://courses/{course_id}/topics",
        "lemma://courses/{course_id}/study-notes",
    }
    resources = {str(r.uri) for r in (await session.client.list_resources()).resources}
    assert "lemma://courses" in resources


async def test_courses_resource(session: Session):
    result = await session.client.read_resource("lemma://courses")
    assert f"Probability (id: {COURSE})" in result.contents[0].text


async def test_topics_resource_is_markdown_with_slide_refs(session: Session):
    result = await session.client.read_resource(f"lemma://courses/{COURSE}/topics")
    text = result.contents[0].text
    assert result.contents[0].mime_type == "text/markdown"
    assert "1. **Bayes** (1 slides)" in text
    assert "Slides: lecture1.pdf#2, lecture1.pdf#3" in text


async def test_study_notes_resource_has_linked_citations_and_gaps(session: Session):
    result = await session.client.read_resource(f"lemma://courses/{COURSE}/study-notes")
    text = result.contents[0].text
    assert "Coverage: 2 of 3 slides cited (66.7%)." in text
    assert "## Bayes" in text
    assert "[lecture1.pdf#1](http://web.test/documents/" in text
    assert "## Not covered" in text and "lecture1.pdf#2 (Binomial)" in text


async def test_study_notes_resource_before_generation(session: Session):
    session.fake.notes_generated = False
    result = await session.client.read_resource(f"lemma://courses/{COURSE}/study-notes")
    assert "generate_study_notes" in result.contents[0].text


async def test_resource_errors_are_readable(session: Session):
    session.fake.responses[("GET", f"/courses/{COURSE}/topics")] = (
        404,
        {"detail": "Course not found"},
    )
    with pytest.raises(Exception, match="Course not found"):
        await session.client.read_resource(f"lemma://courses/{COURSE}/topics")


# -- configuration and the command line -----------------------------------------------------


def test_config_defaults_and_overrides():
    cfg = Config.from_env({})
    assert cfg.api_url == "http://localhost:8000" and cfg.token is None
    cfg = Config.from_env(
        {
            "LEMMA_API_URL": "https://api.example.com/",
            "LEMMA_TOKEN": "Bearer abc ",
            "LEMMA_WEB_URL": "https://app.example.com",
            "LEMMA_TIMEOUT": "30",
            "LEMMA_JOB_TIMEOUT": "90",
            "LEMMA_POLL_INTERVAL": "0.5",
        }
    )
    assert cfg.api_url == "https://api.example.com" and cfg.token == "abc"
    assert (cfg.timeout, cfg.job_timeout, cfg.poll_interval) == (30.0, 90.0, 0.5)


@pytest.mark.parametrize(
    "env",
    [
        {"LEMMA_API_URL": "localhost:8000"},
        {"LEMMA_TIMEOUT": "soon"},
        {"LEMMA_TIMEOUT": "0"},
        {"LEMMA_POLL_INTERVAL": "-1"},
    ],
)
def test_config_rejects_bad_values(env):
    with pytest.raises(ConfigError):
        Config.from_env(env)


def test_cli_defaults_to_stdio_and_reports_bad_config(monkeypatch, capsys):
    args = parse_args([])
    assert args.transport == "stdio" and args.port == 8765
    assert parse_args(["--transport", "streamable-http", "--port", "9000"]).port == 9000
    monkeypatch.setenv("LEMMA_API_URL", "nonsense")
    assert main([]) == 2
    captured = capsys.readouterr()
    assert "LEMMA_API_URL" in captured.err and captured.out == ""


# -- the real transports: a subprocess of this package. Listing tools needs no Lemma API. --


def _env() -> dict[str, str]:
    return {**os.environ, "LEMMA_API_URL": "http://127.0.0.1:9", "PYTHONUNBUFFERED": "1"}


async def test_stdio_transport_lists_the_tools():
    params = StdioServerParameters(command=sys.executable, args=["-m", "lemma_mcp"], env=_env())
    async with Client(params) as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert {"list_courses", "check_my_notes", "verify_answer"} <= names
        # A tool call reaches the (absent) API and fails readably instead of crashing.
        result = await client.call_tool("list_courses", {})
        assert result.is_error and "Cannot reach Lemma" in result.content[0].text


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_streamable_http_transport_lists_the_tools():
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "lemma_mcp", "--transport", "streamable-http", "--port", str(port)],
        env=_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                async with Client(f"http://127.0.0.1:{port}/mcp") as client:
                    names = {t.name for t in (await client.list_tools()).tools}
                assert "list_courses" in names
                return
            except Exception as exc:  # the server is still starting
                last = exc
                time.sleep(0.5)
        pytest.fail(f"server did not come up: {last!r}")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
