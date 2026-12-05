"""Usage ledger + content-hash result cache around any ``LLM``.

``TrackedLLM`` implements the ``LLM`` protocol itself, so callers use it like the raw
provider::

    llm = TrackedLLM(services.llm, services.sessionmaker, purpose="topics", course_id=cid)
    obj, usage = llm.generate_json(system=..., prompt=..., schema=MySchema, tier="smart")

Every call writes one ``llm_calls`` row (in its own short transaction, so the row survives
even if the caller's transaction rolls back: the tokens were paid for either way). With
``cache=True`` (the default), results are stored in ``llm_cache`` under
sha256(model, system, prompt, schema); an identical later call is answered from the cache,
recorded with ``cache_hit=True`` and cost 0. That makes re-ingesting a document free.
"""

import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.ai.base import LLM, LLMResult, SpendCapExceeded, Tier, Usage, supports_vision
from app.ai.text import sha256_hex
from app.models import LLMCacheEntry, LLMCall

log = logging.getLogger(__name__)


def record_usage(
    factory: sessionmaker[Session],
    usage: Usage,
    *,
    purpose: str,
    course_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
) -> None:
    with factory() as session:
        session.add(
            LLMCall(
                course_id=course_id,
                document_id=document_id,
                job_id=job_id,
                purpose=purpose,
                provider=usage.provider,
                model=usage.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_creation_input_tokens=usage.cache_creation_input_tokens,
                cache_read_input_tokens=usage.cache_read_input_tokens,
                cost_usd=usage.cost_usd,
                latency_ms=usage.latency_ms,
                cache_hit=usage.cache_hit,
            )
        )
        session.commit()


def _model_name(llm: Any, tier: Tier) -> str:
    model_for = getattr(llm, "model_for", None)
    return model_for(tier) if callable(model_for) else f"{type(llm).__name__}:{tier}"


def _canonical_prompt(prompt: str | list) -> str:
    return prompt if isinstance(prompt, str) else json.dumps(prompt, sort_keys=True)


_UNSET = object()


def _check_period_caps(
    session: Session,
    *,
    spend_cap_usd: float | None,
    call_cap: int | None,
    since: datetime | None,
    prefix: str,
) -> None:
    if spend_cap_usd is not None:
        q = select(func.coalesce(func.sum(LLMCall.cost_usd), 0.0))
        if since is not None:
            q = q.where(LLMCall.created_at >= since)
        spent = float(session.scalar(q) or 0.0)
        if spent >= spend_cap_usd:
            raise SpendCapExceeded(
                f"{prefix} spend cap reached (${spent:.4f} >= ${spend_cap_usd:.4f})."
            )
    if call_cap is not None:
        q = select(func.count(LLMCall.id)).where(LLMCall.cache_hit.is_(False))
        if since is not None:
            q = q.where(LLMCall.created_at >= since)
        calls = int(session.scalar(q) or 0)
        if calls >= call_cap:
            raise SpendCapExceeded(
                f"{prefix} call cap reached ({calls} >= {call_cap} uncached calls)."
            )


def check_spend_cap(
    factory: sessionmaker[Session],
    *,
    spend_cap_usd: float | None = None,
    call_cap: int | None = None,
    daily_spend_cap_usd: float | None = None,
    daily_call_cap: int | None = None,
) -> None:
    """Abort before calling the model if recorded ``llm_calls`` reached total or daily caps."""
    if all(x is None for x in (spend_cap_usd, call_cap, daily_spend_cap_usd, daily_call_cap)):
        return
    with factory() as session:
        _check_period_caps(
            session, spend_cap_usd=spend_cap_usd, call_cap=call_cap, since=None, prefix="AI"
        )
        if daily_spend_cap_usd is not None or daily_call_cap is not None:
            day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            _check_period_caps(
                session,
                spend_cap_usd=daily_spend_cap_usd,
                call_cap=daily_call_cap,
                since=day_start,
                prefix="Daily AI",
            )


class TrackedLLM:
    def __init__(
        self,
        llm: LLM,
        factory: sessionmaker[Session],
        *,
        purpose: str,
        course_id: uuid.UUID | None = None,
        document_id: uuid.UUID | None = None,
        job_id: uuid.UUID | None = None,
        cache: bool = True,
        spend_cap_usd: Any = _UNSET,
        call_cap: Any = _UNSET,
        daily_spend_cap_usd: Any = _UNSET,
        daily_call_cap: Any = _UNSET,
    ) -> None:
        self.llm = llm
        self.factory = factory
        self.purpose = purpose
        self.course_id = course_id
        self.document_id = document_id
        self.job_id = job_id
        self.cache = cache
        self.spend_cap_usd: float | None = (
            getattr(llm, "_spend_cap_usd", None) if spend_cap_usd is _UNSET else spend_cap_usd
        )
        self.call_cap: int | None = (
            getattr(llm, "_call_cap", None) if call_cap is _UNSET else call_cap
        )
        self.daily_spend_cap_usd: float | None = (
            getattr(llm, "_daily_spend_cap_usd", None)
            if daily_spend_cap_usd is _UNSET
            else daily_spend_cap_usd
        )
        self.daily_call_cap: int | None = (
            getattr(llm, "_daily_call_cap", None) if daily_call_cap is _UNSET else daily_call_cap
        )

    @property
    def supports_vision(self) -> bool:
        return supports_vision(self.llm)

    def model_for(self, tier: Tier) -> str:
        return _model_name(self.llm, tier)

    def with_purpose(self, purpose: str) -> "TrackedLLM":
        return TrackedLLM(
            self.llm,
            self.factory,
            purpose=purpose,
            course_id=self.course_id,
            document_id=self.document_id,
            job_id=self.job_id,
            cache=self.cache,
            spend_cap_usd=self.spend_cap_usd,
            call_cap=self.call_cap,
            daily_spend_cap_usd=self.daily_spend_cap_usd,
            daily_call_cap=self.daily_call_cap,
        )

    # -- ledger / cache ----------------------------------------------------------------

    def _record(self, usage: Usage) -> None:
        record_usage(
            self.factory,
            usage,
            purpose=self.purpose,
            course_id=self.course_id,
            document_id=self.document_id,
            job_id=self.job_id,
        )

    def _key(self, kind: str, tier: Tier, system: str, prompt: str | list, extra: str) -> str:
        return sha256_hex(
            kind, _model_name(self.llm, tier), system, _canonical_prompt(prompt), extra
        )

    def _lookup(self, key: str) -> LLMCacheEntry | None:
        if not self.cache:
            return None
        with self.factory() as session:
            return session.get(LLMCacheEntry, key)

    def _store(self, key: str, model: str, result: dict[str, Any]) -> None:
        if not self.cache:
            return
        with self.factory() as session:
            session.add(LLMCacheEntry(key=key, purpose=self.purpose, model=model, result=result))
            try:
                session.commit()
            except IntegrityError:  # stored concurrently by another worker
                session.rollback()

    def _hit_usage(self, entry: LLMCacheEntry, started: float) -> Usage:
        return Usage(
            model=entry.model,
            provider=getattr(self.llm, "provider", "unknown"),
            latency_ms=int((time.perf_counter() - started) * 1000),
            cache_hit=True,
        )

    # -- LLM protocol --------------------------------------------------------------------

    def generate(
        self, *, system: str, prompt: str | list, tier: Tier, max_tokens: int = 2048
    ) -> LLMResult:
        started = time.perf_counter()
        key = self._key("generate", tier, system, prompt, "")
        entry = self._lookup(key)
        if entry is not None:
            usage = self._hit_usage(entry, started)
            self._record(usage)
            return LLMResult(text=str(entry.result.get("text", "")), usage=usage)
        check_spend_cap(
            self.factory,
            spend_cap_usd=self.spend_cap_usd,
            call_cap=self.call_cap,
            daily_spend_cap_usd=self.daily_spend_cap_usd,
            daily_call_cap=self.daily_call_cap,
        )
        result = self.llm.generate(system=system, prompt=prompt, tier=tier, max_tokens=max_tokens)
        self._record(result.usage)
        self._store(key, result.usage.model, {"text": result.text})
        return result

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Tier,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Usage]:
        started = time.perf_counter()
        schema_sig = json.dumps(schema.model_json_schema(), sort_keys=True)
        key = self._key("generate_json", tier, system, prompt, schema_sig)
        entry = self._lookup(key)
        if entry is not None:
            try:
                obj = schema.model_validate(entry.result.get("json"))
            except ValueError:
                log.warning("Stale cache entry %s for %s; re-running.", key[:12], schema.__name__)
            else:
                usage = self._hit_usage(entry, started)
                self._record(usage)
                return obj, usage
        check_spend_cap(
            self.factory,
            spend_cap_usd=self.spend_cap_usd,
            call_cap=self.call_cap,
            daily_spend_cap_usd=self.daily_spend_cap_usd,
            daily_call_cap=self.daily_call_cap,
        )
        obj, usage = self.llm.generate_json(
            system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
        )
        self._record(usage)
        if entry is None:
            self._store(key, usage.model, {"json": obj.model_dump(mode="json")})
        return obj, usage
