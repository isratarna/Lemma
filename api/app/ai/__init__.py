"""AI provider layer: LLM + embedder interfaces, Claude/fake implementations, usage ledger,
result cache, vector storage and hybrid search.

Typical use from a job or service::

    from app.ai import TrackedLLM
    llm = TrackedLLM(services.llm, services.sessionmaker, purpose="notes", course_id=cid)
    result = llm.generate(system=course_ctx, prompt="...", tier="smart")
"""

from app.ai.base import (
    LLM,
    Embedder,
    EmbedResult,
    LLMError,
    LLMRefusal,
    LLMResult,
    SpendCapExceeded,
    Tier,
    Usage,
    image_block,
    supports_vision,
    text_block,
)
from app.ai.tracking import TrackedLLM, record_usage

__all__ = [
    "LLM",
    "EmbedResult",
    "Embedder",
    "LLMError",
    "LLMRefusal",
    "LLMResult",
    "SpendCapExceeded",
    "Tier",
    "TrackedLLM",
    "Usage",
    "image_block",
    "record_usage",
    "supports_vision",
    "text_block",
]
