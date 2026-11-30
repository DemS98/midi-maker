from fastapi import FastAPI, APIRouter, Request
from fastapi.responses import JSONResponse

from controllers import midi
from errors import UnsupportedMediaError, MidiReadError, TaskNotFoundError

app = FastAPI()

app.include_router(midi)

@app.exception_handler(UnsupportedMediaError)
async def unsupport_media_error_handler(request: Request, exc: UnsupportedMediaError):
    return JSONResponse(status_code=400, content={"message": exc.message})

@app.exception_handler(MidiReadError)
async def midi_read_error_handler(request: Request, exc: MidiReadError):
    return JSONResponse(status_code=400, content={"message": exc.message})

@app.exception_handler(TaskNotFoundError)
async def task_not_found_error_handler(request: Request, exc: MidiReadError):
    return JSONResponse(status_code=404, content={"message": exc.message})

@app.exception_handler(Exception)
async def server_error_handler(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"message": "Something has gone wrong in the server"})

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)