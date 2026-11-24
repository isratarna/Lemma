"""What was evaluated: course size, models, and every reason the numbers may not be real."""

from typing import Any

from sqlalchemy import func, select

from app.models import Document, Question, Topic
from eval.context import EvalContext

FAKE_MODEL_CLASSES = {"FakeLLM", "FixtureLLM", "ScriptedLLM"}


def _model(llm: Any, tier: str) -> str | None:
    fn = getattr(llm, "model_for", None)
    return fn(tier) if callable(fn) else None


def run(ctx: EvalContext) -> dict[str, Any]:
    services = ctx.services
    with services.sessionmaker() as session:
        docs = session.execute(
            select(
                Document.kind,
                func.count(Document.id),
                func.coalesce(func.sum(Document.page_count), 0),
            )
            .where(Document.course_id == ctx.course_id)
            .group_by(Document.kind)
        ).all()
        topics = session.scalar(
            select(func.count(Topic.id)).where(Topic.course_id == ctx.course_id)
        )
        questions = session.scalar(
            select(func.count(Question.id)).where(Question.course_id == ctx.course_id)
        )
        not_ready = session.scalar(
            select(func.count(Document.id)).where(
                Document.course_id == ctx.course_id, Document.status != "ready"
            )
        )
    by_kind = {kind: {"documents": n, "pages": int(pages)} for kind, n, pages in docs}
    llm = services.llm
    provider = getattr(llm, "provider", type(llm).__name__)
    embedder = getattr(services.embedder, "name", type(services.embedder).__name__)

    warnings: list[str] = []
    if provider == "fake" or type(llm).__name__ in FAKE_MODEL_CLASSES:
        warnings.append(
            "The AI model is a fake offline stand-in: every AI-dependent number (topics, notes, "
            "mapping, answers, baseline) is a placeholder, not a measurement. Set "
            "ANTHROPIC_API_KEY (or AI_BACKENDS) and run against a real course."
        )
    if "local" in str(embedder).lower():
        warnings.append(
            "Search uses the offline hashed embedder, not a real embedding model, so retrieval "
            "quality (and the RAG numbers) will be worse than in production."
        )
    if not_ready:
        warnings.append(f"{not_ready} document(s) are not 'ready'; results cover only what exists.")
    if not by_kind.get("slides"):
        warnings.append("The course has no slide decks.")
    if not by_kind.get("past_paper"):
        warnings.append("The course has no past papers: mapping, trends and answers need them.")

    return {
        "status": "ok",
        "course_id": str(ctx.course_id),
        "course_title": ctx.course_title(),
        "documents": by_kind,
        "slides": len(ctx.slides()),
        "topics": int(topics or 0),
        "questions": int(questions or 0),
        "llm": {
            "provider": provider,
            "class": type(llm).__name__,
            "smart_model": _model(llm, "smart"),
            "fast_model": _model(llm, "fast"),
        },
        "embedder": str(embedder),
        "verifier_enabled": services.settings.verifier_enabled,
        "warnings": warnings,
    }
