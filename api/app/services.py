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
from app.storage import LocalStorage, Storage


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
        storage=storage or LocalStorage(settings.storage_dir),
        llm=make_llm(settings),
        embedder=make_embedder(settings),
        vectors=make_vector_index(engine),
    )
