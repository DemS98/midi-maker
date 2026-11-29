from tempfile import NamedTemporaryFile
from uuid import uuid4

from src.agent import get_graph, elapsed, Page

from config import log
from models import Task, Event
from errors import TaskNotFoundError

class Agent:
    def __init__(self) -> None:
        self.__agent = get_graph().compile()
        self.__tasks: dict[str, Task] = {}
        self.__log = log.get_logger("Agent")

    def start(self, pages: list[Page]) -> str:
        with NamedTemporaryFile(delete=False, suffix=".mid") as tmp:
            output = tmp.name
                
        task_id = str(uuid4())
        run = self.__agent.astream({"pages": pages, "output": output})

        self.__tasks[task_id] = Task(agent_run=run, output=output)

        return task_id

    async def result(self, task_id: str) -> str:
        task = self.__tasks.pop(task_id, None)
            
        if task is None:
            raise TaskNotFoundError(f"Task {task_id} not found")

        await task.lock.acquire()

        try:
            # Wait for agent completion
            async for _ in task.agent_run:
                pass
        except Exception as err:
            self.__log.error(err)

        return task.output

    async def updates(self, task_id: str):
        task = self.__tasks.get(task_id)

        if task is None or task.lock.locked():
            return

        await task.lock.acquire()

        try:
            async for update in task.agent_run:
                for node, values in update.items():
                    if node == "read_layout":
                        yield Event(message="Read sheet layout." if values["layout"].is_music_sheet else "Not a music sheet.", name="read_layout")
                    elif node == "split_pages":
                        task.lines_total = len(values["lines"])
                        yield Event(message=f"Found {task.lines_total} lines. Start transcribing...", name="split_pages")
                    elif node == "transcribe_line":
                        task.lines_done += 1
                        yield Event(message=f"{task.lines_done}/{task.lines_total} lines transcribed, {elapsed(task.start)} elapsed.", name="transcribe_line")
                    else:
                        yield Event(message=values["result"], name="render_midi")
                        
            yield Event(message=f"Finished in {elapsed(task.start)}.", name="end")
        except Exception as err:
            self.__log.error(err)
        finally:
            task.lock.release()