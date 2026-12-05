"""AI layer units: FakeLLM schema filling, ClaudeLLM request shape (stubbed client), pricing,
provider selection, embeddings, BM25, TrackedLLM ledger + cache."""

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.base import LLM, Embedder, LLMRefusal, SpendCapExceeded, Usage, image_block, text_block
from app.ai.claude import ClaudeLLM
from app.ai.embeddings import LocalEmbedder
from app.ai.factory import make_embedder, make_llm
from app.ai.fake import FakeLLM
from app.ai.pricing import claude_cost
from app.ai.search import bm25_scores
from app.ai.text import content_tokens
from app.ai.tracking import TrackedLLM, record_usage
from app.ai.vectors import cosine
from app.config import Settings
from app.models import LLMCacheEntry, LLMCall

# -- FakeLLM ---------------------------------------------------------------------------


class Item(BaseModel):
    name: str
    description: str
    slide_refs: list[int]
    confidence: float = Field(ge=0, le=1)
    kind: Literal["concept", "method"]
    flags: list[str] = Field(max_length=2)


class Plan(BaseModel):
    items: list[Item]
    count: int = Field(ge=3)
    note: str | None = None


def test_fake_llm_fills_schemas_deterministically() -> None:
    llm = FakeLLM()
    prompt = "\n".join(f"[{i}] Markov chains transition matrix steady state" for i in range(1, 9))
    obj, usage = llm.generate_json(system="s", prompt=prompt, schema=Plan, tier="smart")
    assert isinstance(obj, Plan)
    assert len(obj.items) == 2  # 8 refs -> ceil(8 / 4) items
    assert [i.slide_refs for i in obj.items] == [[1, 2, 3, 4], [5, 6, 7, 8]]
    assert obj.items[0].name == "Markov Chains"
    assert obj.items[0].kind == "concept"
    assert 0 <= obj.items[0].confidence <= 1
    assert len(obj.items[0].flags) == 2
    assert obj.count >= 3
    assert usage.model == "fake-smart"
    assert usage.cost_usd == 0
    assert usage.input_tokens > 0
    again, _ = FakeLLM().generate_json(system="s", prompt=prompt, schema=Plan, tier="smart")
    assert again == obj


def test_fake_llm_conforms_to_protocol() -> None:
    assert isinstance(FakeLLM(), LLM)
    assert isinstance(LocalEmbedder(), Embedder)
    result = FakeLLM().generate(system="s", prompt="Bayes rule and priors", tier="fast")
    assert "bayes" in result.text.lower()


# -- ClaudeLLM with a stubbed SDK client -----------------------------------------------


class _StubMessages:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.requests: list[tuple[str, dict]] = []

    def create(self, **kwargs: Any) -> Any:
        self.requests.append(("create", kwargs))
        return self.response

    def parse(self, **kwargs: Any) -> Any:
        self.requests.append(("parse", kwargs))
        return self.response


def _response(text: str = "ok", stop: str = "end_turn", parsed: Any = None, model: str = "") -> Any:
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        stop_reason=stop,
        stop_details=SimpleNamespace(category="cyber") if stop == "refusal" else None,
        model=model,
        parsed_output=parsed,
        usage=SimpleNamespace(
            input_tokens=1000,
            output_tokens=200,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=3000,
        ),
    )


def _claude(response: Any, **kwargs: Any) -> tuple[ClaudeLLM, _StubMessages]:
    stub = _StubMessages(response)
    client = SimpleNamespace(beta=SimpleNamespace(messages=stub))
    return ClaudeLLM(client=client, **kwargs), stub


def test_claude_generate_request_shape() -> None:
    llm, stub = _claude(_response("transcribed", model="claude-haiku-5-5"))
    prompt = [image_block(b"\x89PNG..."), text_block("Transcribe.")]
    result = llm.generate(system="short system", prompt=prompt, tier="fast", max_tokens=512)
    assert result.text == "transcribed"  # thinking blocks skipped
    method, req = stub.requests[0]
    assert method == "create"
    assert req["model"] == "claude-haiku-5-5"
    assert req["max_tokens"] == 512
    assert req["system"] == "short system"  # short: not worth a cache write
    assert req["messages"] == [{"role": "user", "content": prompt}]
    assert req["output_config"] == {"effort": "low"}
    assert "fallbacks" not in req  # Haiku has no server-side fallback
    assert "temperature" not in req
    assert result.usage.cache_read_input_tokens == 3000
    assert result.usage.cost_usd == pytest.approx((1000 * 0.10 + 200 * 0.50 + 3000 * 0.01) / 1e6)


def test_claude_generate_json_caches_long_system_and_uses_fallbacks() -> None:
    plan = Plan(items=[], count=3)
    llm, stub = _claude(_response(plan.model_dump_json(), parsed=plan), server_fallbacks=True)
    course_context = "Course context. " * 200
    obj, usage = llm.generate_json(system=course_context, prompt="go", schema=Plan, tier="smart")
    assert obj == plan
    method, req = stub.requests[0]
    assert method == "parse"
    assert req["output_format"] is Plan
    assert req["model"] == "claude-sonnet-5-5"
    assert req["output_config"] == {"effort": "medium"}
    assert req["system"] == [
        {"type": "text", "text": course_context, "cache_control": {"type": "ephemeral"}}
    ]
    assert req["fallbacks"] == "default"
    assert req["betas"] == ["server-side-fallback-2026-07-01"]
    assert usage.model == "claude-sonnet-5-5"
    assert usage.cost_usd == pytest.approx((1000 * 2 + 200 * 10 + 3000 * 0.10) / 1e6)


def test_claude_server_fallbacks_off_by_default() -> None:
    plan = Plan(items=[], count=3)
    llm, stub = _claude(_response(plan.model_dump_json(), parsed=plan))
    llm.generate_json(system="s", prompt="go", schema=Plan, tier="smart")
    _, req = stub.requests[0]
    assert "fallbacks" not in req
    assert "betas" not in req


def test_claude_refusal_raises() -> None:
    llm, _ = _claude(_response(stop="refusal"))
    with pytest.raises(LLMRefusal, match="cyber"):
        llm.generate(system="s", prompt="p", tier="smart")


def test_pricing() -> None:
    assert claude_cost("claude-sonnet-5-5", input_tokens=1_000_000, output_tokens=0) == 2.0
    # Haiku 5.5 long-prompt tier above 100K prompt tokens.
    assert claude_cost("claude-haiku-5-5", input_tokens=200_000, output_tokens=0) == 0.1
    assert claude_cost("unknown-model", input_tokens=10, output_tokens=10) == 0.0


def test_provider_selection(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        llm = make_llm(Settings(_env_file=None, ai_provider=None, anthropic_api_key=None))
    assert isinstance(llm, FakeLLM)
    assert "using FakeLLM" in caplog.text
    claude = make_llm(Settings(_env_file=None, ai_provider=None, anthropic_api_key="sk-ant-test"))
    assert isinstance(claude, ClaudeLLM)
    assert claude.models == {"smart": "claude-sonnet-5-5", "fast": "claude-haiku-5-5"}
    assert isinstance(
        make_llm(Settings(_env_file=None, ai_provider="fake", anthropic_api_key="k")), FakeLLM
    )
    assert isinstance(
        make_embedder(Settings(_env_file=None, embedder=None, voyage_api_key=None)), LocalEmbedder
    )
    with pytest.raises(ValueError, match="VOYAGE_API_KEY"):
        make_embedder(Settings(_env_file=None, embedder="voyage", voyage_api_key=None))


# -- embeddings + BM25 -----------------------------------------------------------------


def test_local_embedder_similarity() -> None:
    emb = LocalEmbedder()
    a, b, c = emb.embed(
        [
            "Markov chain transition matrix and steady state",
            "steady state of a Markov chain",
            "Poisson distribution of rare arrivals",
        ],
        input_type="document",
    ).vectors
    assert len(a) == emb.dim
    assert cosine(a, b) > 0.4 > cosine(a, c)
    assert (
        emb.embed(["same"], input_type="query").vectors
        == emb.embed(["same"], input_type="document").vectors
    )


def test_bm25_prefers_matching_docs() -> None:
    docs = [content_tokens(t) for t in ["bayes rule prior", "poisson rate", "bayes bayes"]]
    scores = bm25_scores(content_tokens("bayes"), docs)
    assert scores[1] == 0
    assert scores[2] > scores[0] > 0


# -- TrackedLLM ------------------------------------------------------------------------


def test_tracked_llm_records_and_caches(client: TestClient, course: dict) -> None:
    factory = client.app.state.sessionmaker
    inner = FakeLLM()
    llm = TrackedLLM(inner, factory, purpose="unit", course_id=None)
    obj1, u1 = llm.generate_json(system="s", prompt="[1] [2] sets", schema=Plan, tier="fast")
    obj2, u2 = llm.generate_json(system="s", prompt="[1] [2] sets", schema=Plan, tier="fast")
    assert obj1 == obj2
    assert (u1.cache_hit, u2.cache_hit) == (False, True)
    assert len(inner.calls) == 1
    llm.with_purpose("other").generate(system="s", prompt="hello world", tier="fast")
    nocache = TrackedLLM(inner, factory, purpose="nocache", cache=False)
    nocache.generate(system="s", prompt="hello world", tier="fast")
    assert len(inner.calls) == 3
    with factory() as session:
        rows = list(session.scalars(select(LLMCall).where(LLMCall.purpose != "embed")))
        entries = session.scalars(select(LLMCacheEntry)).all()
    by_purpose = sorted((r.purpose, r.cache_hit) for r in rows if r.course_id is None)
    assert by_purpose == [("nocache", False), ("other", False), ("unit", False), ("unit", True)]
    assert len(entries) == 2


def test_tracked_llm_spend_and_call_caps(client: TestClient) -> None:
    factory = client.app.state.sessionmaker
    configured = make_llm(Settings(ai_provider="fake", ai_spend_cap_usd=0.05, ai_call_cap=3))
    llm = TrackedLLM(configured, factory, purpose="cap-test").with_purpose("notes")
    assert llm.spend_cap_usd == 0.05
    assert llm.call_cap == 3

    # Warm the cache with one call.
    res1 = llm.generate(system="s", prompt="cached-prompt", tier="fast")
    assert not res1.usage.cache_hit

    # Push recorded cost past the USD cap -> new uncached call fails, cache hit still works.
    record_usage(factory, Usage(model="m", provider="claude", cost_usd=0.05), purpose="seed")
    with pytest.raises(SpendCapExceeded, match="spend cap"):
        llm.generate(system="s", prompt="uncached-prompt", tier="fast")
    cached = llm.generate(system="s", prompt="cached-prompt", tier="fast")
    assert cached.usage.cache_hit

    # Call cap alone also blocks uncached calls once uncached count reaches the limit.
    call_limited = TrackedLLM(
        make_llm(Settings(ai_provider="fake", ai_call_cap=2)),
        factory,
        purpose="call-cap",
    )
    with pytest.raises(SpendCapExceeded, match="call cap"):
        call_limited.generate_json(system="s", prompt="uncached-json", schema=Plan, tier="fast")


def test_tracked_llm_daily_caps_ignore_yesterday(client: TestClient) -> None:
    factory = client.app.state.sessionmaker
    yesterday = datetime.now(UTC) - timedelta(days=1)
    with factory() as s:
        s.add(
            LLMCall(
                purpose="old",
                provider="claude",
                model="m",
                cost_usd=10.0,
                cache_hit=False,
                created_at=yesterday,
            )
        )
        s.commit()

    daily_llm = TrackedLLM(
        make_llm(
            Settings(
                _env_file=None,
                ai_provider="fake",
                ai_daily_spend_cap_usd=0.05,
                ai_daily_call_cap=2,
            )
        ),
        factory,
        purpose="daily",
    )
    assert daily_llm.daily_spend_cap_usd == 0.05
    assert daily_llm.daily_call_cap == 2
    res = daily_llm.generate(system="s", prompt="daily-ok", tier="fast")
    assert res.text

    record_usage(factory, Usage(model="m", provider="claude", cost_usd=0.05), purpose="today")
    with pytest.raises(SpendCapExceeded, match="Daily AI spend cap"):
        daily_llm.generate(system="s", prompt="daily-over-usd", tier="fast")

    daily_calls = TrackedLLM(
        make_llm(Settings(_env_file=None, ai_provider="fake", ai_daily_call_cap=2)),
        factory,
        purpose="daily-calls",
    )
    with pytest.raises(SpendCapExceeded, match="Daily AI call cap"):
        daily_calls.generate(system="s", prompt="daily-over-calls", tier="fast")


def test_per_ip_ai_rate_limit_returns_429(client: TestClient, settings: Settings) -> None:
    course = client.post("/courses", json={"title": "RL"}).json()
    settings.ai_rate_limit_per_minute = 2
    settings.ai_rate_limit_per_hour = 10
    url = f"/courses/{course['id']}/search?q=bayes"
    assert client.get(url).status_code == 200
    assert client.get(url).status_code == 200
    res = client.get(url)
    assert res.status_code == 429
    assert "retry-after" in {k.lower() for k in res.headers}
