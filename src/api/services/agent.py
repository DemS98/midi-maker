import asyncio
import time
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

from src.agent import Page, elapsed, get_graph

from ..config import log
from ..errors import TaskNotFoundError
from ..models import Event, Task


class Agent:
    def __init__(self) -> None:
        self.__agent = get_graph().compile()
        self.__tasks: dict[str, Task] = {}
        self.__log = log.get_logger("Agent")

    async def __run_agent(self, params: dict[str, Any], queue: asyncio.Queue):
        start = time.monotonic()
        lines_total = None
        lines_done = 0
        
        try:
            async for update in self.__agent.astream(params):
                for node, values in update.items():
                    if node == "read_layout":
                        message = "Read sheet layout." if values["layout"].is_music_sheet else "Not a music sheet."
                    elif node == "split_pages":
                        lines_total = len(values["lines"])
                        message = f"Found {lines_total} lines. Start transcribing..."
                    elif node == "transcribe_line":
                        lines_done += 1
                        message = f"{lines_done}/{lines_total} lines transcribed, {elapsed(start)} elapsed."
                    else:
                        message=values["result"]

                    await queue.put(Event(message=message, name=node))
        except Exception as err:
            await queue.put(Event(message="MIDI agent error", name="error"))
            self.__log.error(err)
        finally:
            await queue.put(Event(message=f"Finished in {elapsed(start)}.", name="end"))

    def start(self, pages: list[Page]) -> str:
        with NamedTemporaryFile(delete=False, suffix=".mid") as tmp:
            output = tmp.name
                
        task_id = str(uuid4())
        queue = asyncio.Queue()
        run = asyncio.create_task(self.__run_agent({"pages": pages, "output": output}, queue))

        self.__tasks[task_id] = Task(agent_run=run, events=queue, output=output)

        return task_id

    async def result(self, task_id: str) -> str:
        task = self.__tasks.pop(task_id, None)
        
        if task is None:
            raise TaskNotFoundError(f"Task {task_id} not found")

        # Wait for agent completion
        await asyncio.shield(task.agent_run)

        return task.output

    async def updates(self, task_id: str):
        task = self.__tasks.get(task_id)

        if task is None:
            return

        while True:
            event = await task.events.get()
            if event.name == "end":
                await task.events.put(event)  # pass it on to the other streams
            yield event
            if event.name == "end":
                return