from pathlib import Path

from fastapi import FastAPI, APIRouter, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from controllers import auth, midi
from errors import UnsupportedMediaError, MidiReadError, TaskNotFoundError, AuthenticationError

app = FastAPI()

app.include_router(auth)
app.include_router(midi)

# The web UI (src/ui), served from the same origin as the API so it needs no CORS. A mount at "/"
# catches every path, so it must come after the routes.
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "ui", html=True), name="ui")

@app.exception_handler(UnsupportedMediaError)
async def unsupport_media_error_handler(request: Request, exc: UnsupportedMediaError):
    return JSONResponse(status_code=400, content={"message": exc.message})

@app.exception_handler(MidiReadError)
async def midi_read_error_handler(request: Request, exc: MidiReadError):
    return JSONResponse(status_code=400, content={"message": exc.message})

@app.exception_handler(AuthenticationError)
async def authentication_error_handler(request: Request, exc: AuthenticationError):
    return JSONResponse(status_code=401, content={"message": exc.message})

@app.exception_handler(TaskNotFoundError)
async def task_not_found_error_handler(request: Request, exc: MidiReadError):
    return JSONResponse(status_code=404, content={"message": exc.message})

@app.exception_handler(Exception)
async def server_error_handler(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"message": "Something has gone wrong in the server"})

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)