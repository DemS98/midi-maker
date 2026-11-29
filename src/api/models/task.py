from asyncio import Lock
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, Field
import time

class Task(BaseModel):
    start: float = Field(default_factory=time.monotonic)
    lines_total: int | None = None
    lines_done: int = 0
    agent_run: AsyncIterator[dict[str, Any] | Any]
    lock: Lock = Field(default_factory=Lock)
    output: str

    model_config = {
        "arbitrary_types_allowed": True
    }

class Event(BaseModel):
    name: str
    message: str
