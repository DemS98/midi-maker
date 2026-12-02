import asyncio

from pydantic import BaseModel


class Task(BaseModel):
    agent_run: asyncio.Task
    events: asyncio.Queue
    output: str

    model_config = {
        "arbitrary_types_allowed": True
    }

class Event(BaseModel):
    name: str
    message: str
