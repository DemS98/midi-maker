from typing import Annotated

from fastapi import APIRouter, Cookie, Request, Response
from fastapi.concurrency import run_in_threadpool

from ..config import log
from ..errors import AuthenticationError
from ..models import Login, SessionResponse
from ..services import Sessions, check_password

auth = APIRouter(prefix="/auth")

logger = log.get_logger("auth")

COOKIE = "midi_maker_session"
LIFETIME = 7 * 24 * 60 * 60  # seconds

_SESSIONS = Sessions(LIFETIME)

SessionCookie = Annotated[str | None, Cookie(alias=COOKIE)]

def require_session(token: SessionCookie = None) -> None:
    """Dependency for the routes that need a signed-in browser."""
    if not _SESSIONS.is_valid(token):
        raise AuthenticationError("Not signed in")

def _cookie_settings(request: Request) -> dict:
    # HttpOnly keeps the token away from scripts, and SameSite=Strict keeps other sites' pages from
    # making requests with it. Secure only over https: the server is usually reached over plain
    # http, where the browser would drop a Secure cookie.
    return {"path": "/", "httponly": True, "samesite": "strict", "secure": request.url.scheme == "https"}

def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown client"

@auth.post("/login", status_code=204)
async def login(body: Login, request: Request, response: Response, token: SessionCookie = None) -> None:
    if not await run_in_threadpool(check_password, body.password):
        logger.warning("Wrong password from %s", _client(request))
        raise AuthenticationError("Wrong password")

    _SESSIONS.delete(token)
    response.set_cookie(COOKIE, _SESSIONS.create(), max_age=LIFETIME, **_cookie_settings(request))

    logger.info("Signed in from %s", _client(request))

@auth.post("/logout", status_code=204)
async def logout(request: Request, response: Response, token: SessionCookie = None) -> None:
    _SESSIONS.delete(token)
    response.delete_cookie(COOKIE, **_cookie_settings(request))

@auth.get("/session")
async def session(token: SessionCookie = None) -> SessionResponse:
    return SessionResponse(authenticated=_SESSIONS.is_valid(token))
