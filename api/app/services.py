"""Process-wide service container shared by the API and the worker.

The API builds one in its lifespan (``app.state.services``); ``python -m app.worker`` builds
its own. Tests can swap ``services.llm`` / ``services.embedder`` (e.g. ``FakeLLM(vision=True)``).
"""

from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.ai.base import LLM, Embedder
from app.ai.factory import make_embedder, make_llm
from app.ai.vectors import VectorIndex, make_vector_index
from app.config import Settings
from app.storage import Storage
from app.storage_supabase import make_storage


@dataclass
class Services:
    settings: Settings
    engine: Engine
    sessionmaker: sessionmaker[Session]
    storage: Storage
    llm: LLM
    embedder: Embedder
    vectors: VectorIndex


def build_services(
    settings: Settings,
    engine: Engine,
    factory: sessionmaker[Session],
    storage: Storage | None = None,
) -> Services:
    return Services(
        settings=settings,
        engine=engine,
        sessionmaker=factory,
        # The worker passes none: STORAGE_BACKEND picks local disk or Supabase Storage.
        storage=storage or make_storage(settings),
        llm=make_llm(settings),
        embedder=make_embedder(settings),
        vectors=make_vector_index(engine),
    )
