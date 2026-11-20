"""Pydantic request/response models (the public API contract)."""

import math
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

DocumentKind = Literal["slides", "past_paper"]
DocumentStatus = Literal["uploaded"]
Side = Literal["left", "right"]

# Sanity caps for the autosave payload (the whole request body is also capped at ~2 MB).
MAX_NOTE_TEXT_CHARS = 100_000
MAX_STROKES = 5_000
MAX_POINTS_PER_STROKE = 10_000
MAX_STROKE_SIZE = 200.0


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CourseCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Course(ORMModel):
    id: uuid.UUID
    title: str
    created_at: datetime


class Document(ORMModel):
    id: uuid.UUID
    course_id: uuid.UUID
    kind: DocumentKind
    filename: str
    page_count: int
    status: DocumentStatus
    created_at: datetime


class Stroke(BaseModel):
    """One ink stroke. Points are ``[x, y, pressure]`` with x/y normalised 0..1 to the pad.

    ``[x, y]`` (no pressure) is also accepted and stored with pressure 0.5. Coordinates and
    pressure are clamped into 0..1 so a pointer that slips just past the pad edge doesn't
    make the autosave fail.
    """

    model_config = ConfigDict(extra="forbid")

    points: Annotated[list[list[float]], Field(max_length=MAX_POINTS_PER_STROKE)]
    color: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[#\w(),.%\s/+-]+$"
        ),
    ]
    size: Annotated[float, Field(gt=0, le=MAX_STROKE_SIZE, allow_inf_nan=False)]

    @field_validator("points")
    @classmethod
    def _normalise_points(cls, points: list[list[float]]) -> list[list[float]]:
        out: list[list[float]] = []
        for i, p in enumerate(points):
            if len(p) not in (2, 3):
                raise ValueError(f"point {i} must be [x, y, pressure]")
            if not all(math.isfinite(v) for v in p):
                raise ValueError(f"point {i} contains a non-finite number")
            x, y = p[0], p[1]
            pressure = p[2] if len(p) == 3 else 0.5
            out.append([_clamp01(x), _clamp01(y), _clamp01(pressure)])
        return out


def _clamp01(v: float) -> float:
    return min(1.0, max(0.0, v))


class MarginNoteUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(max_length=MAX_NOTE_TEXT_CHARS)] = ""
    strokes: Annotated[list[Stroke], Field(max_length=MAX_STROKES)] = []


class MarginNote(ORMModel):
    document_id: uuid.UUID
    page: int
    side: Side
    text: str
    strokes: list[Stroke]
    updated_at: datetime


class Health(BaseModel):
    status: Literal["ok"]
