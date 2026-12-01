import shutil
from collections.abc import AsyncIterable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, BinaryIO

from fastapi import APIRouter, Depends, Form
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.sse import EventSourceResponse, ServerSentEvent
from starlette.background import BackgroundTask

from src.agent import read_pages

from ..config import log
from ..errors import MidiReadError, SheetReadError
from ..models import Convert, Generate, GenerateResponse
from ..services import MEDIA_TYPES, Agent, render_audio
from .auth import require_session

midi = APIRouter(prefix="/midi", dependencies=[Depends(require_session)])

# Setup logging
log.setup_logging()
logger = log.get_logger("midi")
################

_AGENT = Agent()

def spooled_to_path(spooled: BinaryIO, media_type: str) -> str:
    with NamedTemporaryFile(delete=False, suffix=f".{media_type.split('/')[1]}") as tmp:
        shutil.copyfileobj(spooled, tmp)
    return tmp.name

def delete_files(files: list[str]):
    for file in files:
        Path(file).unlink(missing_ok=True)

@midi.post("/generate")
async def generate(body: Annotated[Generate, Form()]) -> GenerateResponse:
    page_files = [spooled_to_path(sheet.file, str(sheet.content_type)) for sheet in body.sheets]
    try:
        pages = await run_in_threadpool(read_pages, page_files)
    except (OSError, ValueError) as error:
        logger.error("Sheets read error: %s", error)
        raise SheetReadError("Sheets read error") from error
    finally:
        delete_files(page_files)

    task_id = _AGENT.start(pages)

    logger.info("Started agent with task id: %s", task_id)

    return GenerateResponse(task=task_id, message="Started agent")

@midi.get("/download/{task_id}")
async def download(task_id: str) -> FileResponse:
    midi_file = await _AGENT.result(task_id)

    if Path(midi_file).stat().st_size == 0:
        delete_files([midi_file])
        raise MidiReadError("MIDI file was not generated")

    logger.info("Retrieved output midi file for task id: %s", task_id)

    return FileResponse(midi_file, media_type="audio/midi", background=BackgroundTask(lambda: delete_files([midi_file])))

@midi.post("/convert")
async def convert(body: Annotated[Convert, Form()]) -> FileResponse:
    with NamedTemporaryFile(delete=False, suffix=f".{body.format}") as tmp:
        output = tmp.name

    try:
        # Synthesis is CPU-bound: keep it off the event loop.
        await run_in_threadpool(render_audio, body.midi.file, body.format, output)
    except Exception as error:
        delete_files([output])
        logger.error("MIDI conversion error: %s", error)
        raise

    logger.info("Converted input midi file to %s", body.format)

    return FileResponse(output, media_type=MEDIA_TYPES[body.format], background=BackgroundTask(delete_files, [output]))

@midi.get("/progress/{task_id}", response_class=EventSourceResponse)
async def progress(task_id: str) -> AsyncIterable[ServerSentEvent]:
    has_events = False

    logger.debug("Listening to events for task id: %s", task_id)

    async for update in _AGENT.updates(task_id):
        has_events = True
        yield ServerSentEvent(data=update.message, event=update.name, id=f"{task_id}_{update.name}", retry=5000)

    if not has_events:
        yield ServerSentEvent(data=f"Task {task_id} not found", event="not_found", id=f"{task_id}_not_found", retry=5000)