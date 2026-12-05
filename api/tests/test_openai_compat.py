"""OpenAI-compatible backends and the fallback chain, against a mocked HTTP transport."""

import json
import logging
from typing import Any

import httpx2 as httpx
import pytest
from pydantic import BaseModel

from app.ai.base import LLMError, LLMRefusal, image_block, text_block
from app.ai.factory import make_llm
from app.ai.fake import FakeLLM
from app.ai.openai_compat import BackendUnavailable, FallbackLLM, OpenAICompatLLM
from app.config import Settings


class Topic(BaseModel):
    name: str
    slide_refs: list[int]


def reply(content: str, finish: str = "stop", model: str = "m") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        },
    )


def backend(handler: Any, name: str = "test", **kw: Any) -> tuple[OpenAICompatLLM, list]:
    seen: list[dict] = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        seen.append({"url": str(req.url), "headers": req.headers, "body": json.loads(req.content)})
        return handler(req, len(seen))

    llm = OpenAICompatLLM(
        name=name,
        base_url="https://example.test/v1/",
        model_fast="small",
        model_smart="big",
        api_key=kw.pop("api_key", "key-1"),
        client=httpx.Client(transport=httpx.MockTransport(wrapped)),
        **kw,
    )
    return llm, seen


def test_generate_request_shape_and_usage() -> None:
    llm, seen = backend(lambda req, n: reply("<think>hmm</think>Hello", model="big-001"))
    out = llm.generate(system="sys", prompt="hi", tier="smart", max_tokens=99)
    assert out.text == "Hello"
    assert out.usage.model == "big-001"
    assert out.usage.provider == "test"
    assert (out.usage.input_tokens, out.usage.output_tokens, out.usage.cost_usd) == (11, 7, 0.0)
    req = seen[0]
    assert req["url"] == "https://example.test/v1/chat/completions"
    assert req["headers"]["authorization"] == "Bearer key-1"
    assert req["body"]["model"] == "big"
    assert req["body"]["max_tokens"] == 99
    assert req["body"]["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
    ]
    assert "response_format" not in req["body"]


def test_images_become_data_urls() -> None:
    llm, seen = backend(lambda req, n: reply("ok"), vision=True)
    llm.generate(system="s", prompt=[image_block(b"png"), text_block("what?")], tier="fast")
    parts = seen[0]["body"]["messages"][1]["content"]
    assert parts[0]["type"] == "image_url"
    assert parts[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert parts[1] == {"type": "text", "text": "what?"}


def test_no_key_sends_no_auth_header() -> None:
    llm, seen = backend(lambda req, n: reply("ok"), api_key=None)
    llm.generate(system="s", prompt="p", tier="fast")
    assert "authorization" not in seen[0]["headers"]


def test_generate_json_parses_fenced_reply_and_repairs_once() -> None:
    answers = ['{"name": "Markov"}', '```json\n{"name": "Markov", "slide_refs": [1, 2]}\n```']
    llm, seen = backend(lambda req, n: reply(answers[n - 1]))
    obj, usage = llm.generate_json(system="sys", prompt="p", schema=Topic, tier="fast")
    assert obj == Topic(name="Markov", slide_refs=[1, 2])
    assert usage.input_tokens == 22  # both attempts counted
    first = seen[0]["body"]
    assert first["response_format"] == {"type": "json_object"}
    assert "slide_refs" in first["messages"][0]["content"]  # schema is in the system prompt
    repair = seen[1]["body"]["messages"]
    assert repair[-2] == {"role": "assistant", "content": answers[0]}
    assert "did not match" in repair[-1]["content"]


def test_generate_json_gives_up_after_two_bad_replies() -> None:
    llm, _ = backend(lambda req, n: reply("not json"))
    with pytest.raises(LLMError, match="did not match Topic"):
        llm.generate_json(system="s", prompt="p", schema=Topic, tier="fast")


def test_response_format_dropped_when_rejected() -> None:
    def handler(req: httpx.Request, n: int) -> httpx.Response:
        if "response_format" in json.loads(req.content):
            return httpx.Response(400, text="response_format is not supported")
        return reply('{"name": "x", "slide_refs": []}')

    llm, seen = backend(handler)
    llm.generate_json(system="s", prompt="p", schema=Topic, tier="fast")
    assert llm.json_mode is False
    llm.generate_json(system="s", prompt="p", schema=Topic, tier="fast")
    assert len(seen) == 3  # rejected once, then never sent again


def test_stop_reasons() -> None:
    llm, _ = backend(lambda req, n: reply("", finish="content_filter"))
    with pytest.raises(LLMRefusal):
        llm.generate(system="s", prompt="p", tier="fast")
    llm, _ = backend(lambda req, n: reply("cut", finish="length"))
    with pytest.raises(LLMError, match="max_tokens"):
        llm.generate(system="s", prompt="p", tier="fast")


def test_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ai.openai_compat.time.sleep", lambda s: None)
    llm, seen = backend(lambda req, n: httpx.Response(503), max_retries=2)
    with pytest.raises(BackendUnavailable):
        llm.generate(system="s", prompt="p", tier="fast")
    assert len(seen) == 3
    llm, seen = backend(lambda req, n: httpx.Response(401, text="bad key"))
    with pytest.raises(LLMError, match="401"):
        llm.generate(system="s", prompt="p", tier="fast")
    assert len(seen) == 1
    # A 429 is waited out only within rate_limit_wait.
    llm, seen = backend(
        lambda req, n: httpx.Response(429, headers={"retry-after": "5"}) if n == 1 else reply("ok"),
        rate_limit_wait=10,
    )
    assert llm.generate(system="s", prompt="p", tier="fast").text == "ok"
    llm, seen = backend(lambda req, n: httpx.Response(429), rate_limit_wait=0)
    with pytest.raises(BackendUnavailable, match="rate limited"):
        llm.generate(system="s", prompt="p", tier="fast")
    assert len(seen) == 1


def test_fallback_moves_on_and_skips_non_vision(caplog: pytest.LogCaptureFixture) -> None:
    limited, _ = backend(lambda req, n: httpx.Response(429), name="gemini")
    text_only, b = backend(lambda req, n: reply("from groq"), name="groq")
    vision, _ = backend(lambda req, n: reply("from github"), name="github", vision=True)
    chain = FallbackLLM([limited, text_only, vision])
    assert limited.rate_limit_wait == 0
    assert vision.rate_limit_wait > 0
    assert chain.supports_vision
    assert chain.model_for("fast") == "gemini:small|groq:small|github:small"
    with caplog.at_level(logging.WARNING):
        out = chain.generate(system="s", prompt="p", tier="fast")
    assert out.text == "from groq"
    assert out.usage.provider == "groq"
    assert "gemini failed" in caplog.text
    out = chain.generate(system="s", prompt=[image_block(b"x"), text_block("?")], tier="fast")
    assert out.text == "from github"
    assert len(b) == 1  # the text-only backend never saw the image prompt


def test_fallback_raises_last_error_and_does_not_retry_refusals() -> None:
    down, _ = backend(lambda req, n: httpx.Response(429), name="a")
    bad, _ = backend(lambda req, n: httpx.Response(400, text="nope"), name="b")
    with pytest.raises(LLMError, match="nope"):
        FallbackLLM([down, bad]).generate(system="s", prompt="p", tier="fast")
    refuse, _ = backend(lambda req, n: reply("", finish="content_filter"), name="a")
    unused, seen = backend(lambda req, n: reply("ok"), name="b")
    with pytest.raises(LLMRefusal):
        FallbackLLM([refuse, unused]).generate(system="s", prompt="p", tier="fast")
    assert seen == []


def test_factory(caplog: pytest.LogCaptureFixture) -> None:
    local = make_llm(Settings(anthropic_api_key=None, ai_backends="ollama", ai_max_retries=6))
    assert isinstance(local, OpenAICompatLLM)
    assert local.provider == "ollama"
    assert local.api_key is None
    assert local.url == "http://localhost:11434/v1/chat/completions"
    assert local.models == {"fast": "qwen2.5:3b", "smart": "qwen2.5:7b"}
    assert local.max_retries == 6
    assert local.rate_limit_wait == 95.0

    with caplog.at_level(logging.WARNING):
        chain = make_llm(
            Settings(
                anthropic_api_key=None,
                ai_backends="gemini, groq ,openrouter",
                gemini_api_key="g",
                openrouter_api_key="o",
                ai_backend_models={"openrouter": {"smart": "qwen/qwen3:free", "vision": True}},
            )
        )
    assert isinstance(chain, FallbackLLM)
    assert [b.provider for b in chain.backends] == ["gemini", "openrouter"]
    assert "'groq' has no API key" in caplog.text
    assert chain.backends[1].models["smart"] == "qwen/qwen3:free"
    assert chain.backends[1].supports_vision is True

    # An Anthropic key still wins when AI_PROVIDER is unset.
    assert not isinstance(
        make_llm(Settings(anthropic_api_key="sk-ant", ai_backends="ollama")), OpenAICompatLLM
    )
    assert isinstance(make_llm(Settings(anthropic_api_key=None, ai_backends="")), FakeLLM)
    with pytest.raises(ValueError, match="Unknown AI backend"):
        make_llm(Settings(ai_provider="openai_compat", ai_backends="chatgpt"))
    with pytest.raises(ValueError, match="has an API key"):
        make_llm(Settings(ai_provider="openai_compat", ai_backends="groq"))
    with pytest.raises(ValueError, match="needs AI_BACKENDS"):
        make_llm(Settings(ai_provider="openai_compat", ai_backends=""))
