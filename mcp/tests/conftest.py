from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer

from lemma_mcp.client import LemmaClient
from lemma_mcp.config import Config
from lemma_mcp.server import build_server

from .fakeapi import FakeLemma


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def config() -> Config:
    return Config(
        api_url="http://lemma.test",
        web_url="http://web.test",
        timeout=5.0,
        job_timeout=5.0,
        poll_interval=0.0,
    )


@pytest.fixture
def fake() -> FakeLemma:
    return FakeLemma()


@dataclass
class Session:
    client: Client
    fake: FakeLemma
    server: MCPServer

    async def call(self, name: str, **arguments: object) -> dict:
        """Call a tool, expect success, return its structured content."""
        result = await self.client.call_tool(name, arguments)
        assert not result.is_error, result.content
        content = result.structured_content
        assert content is not None
        return content.get("result", content) if set(content) == {"result"} else content

    async def fail(self, name: str, **arguments: object) -> str:
        """Call a tool, expect a tool error, return the message the assistant would read."""
        result = await self.client.call_tool(name, arguments)
        assert result.is_error, result.structured_content
        return "\n".join(getattr(c, "text", "") for c in result.content)


@pytest.fixture
async def session(fake: FakeLemma, config: Config) -> AsyncIterator[Session]:
    lemma = LemmaClient(config, transport=fake.transport())
    server = build_server(config, client=lemma)
    async with Client(server) as client:
        yield Session(client, fake, server)
    await lemma.aclose()
