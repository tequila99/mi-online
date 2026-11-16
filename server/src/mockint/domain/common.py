from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Contract we own and validate strictly: unknown fields are an error."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class TolerantModel(BaseModel):
    """Contract read across versions: unknown fields are ignored, not rejected."""

    model_config = ConfigDict(frozen=True, extra="ignore")


class CEFRLevel(StrEnum):
    A1 = "A1"
    A2 = "A2"
    B1 = "B1"
    B2 = "B2"
    C1 = "C1"
    C2 = "C2"


Score = Annotated[int, Field(ge=0, le=10)]
"""Score on a 0..10 scale used across the report."""

LanguageTag = Annotated[
    str, Field(min_length=2, max_length=35, pattern=r"^[a-zA-Z]{2,3}(-[a-zA-Z0-9]+)*$")
]
"""BCP-47 language tag, e.g. "en" or "en-US"."""


def utc_now() -> datetime:
    return datetime.now(UTC)
