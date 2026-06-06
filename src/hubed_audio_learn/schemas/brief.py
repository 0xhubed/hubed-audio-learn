"""Schema for the scoping-chat brief that drives generation."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ScopeBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str
    angle: str
    audience: str
    depth: str
    length: Literal["short", "medium", "long"]
    must_cover: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
