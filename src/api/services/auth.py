"""Password check and sign-in sessions for the API.

The password is checked against the bcrypt hash in `AGENT_PASSWORD_HASH` (environment or .env). The
server refuses to start without a valid one, because it listens on every interface.

Sessions live in memory, like the agent's tasks: a restart (including a reload) signs everyone out.
"""
import os
import secrets
import time

import bcrypt
import dotenv

dotenv.load_dotenv()

_HASH_COMMAND = (
    '.venv/bin/python -c "import bcrypt, getpass; '
    'print(bcrypt.hashpw(getpass.getpass().encode(), bcrypt.gensalt()).decode())"'
)

# bcrypt only uses this many bytes of a password.
_BCRYPT_MAX_BYTES = 72

def _password_hash() -> bytes:
    value = os.getenv("AGENT_PASSWORD_HASH", "").strip()

    if not value:
        raise RuntimeError(
            f"AGENT_PASSWORD_HASH is not set. Put a bcrypt hash of the web UI password in .env. To make one:\n  {_HASH_COMMAND}"
        )

    try:
        bcrypt.checkpw(b"", value.encode())
    except ValueError as error:
        raise RuntimeError(
            f"AGENT_PASSWORD_HASH is not a bcrypt hash ({error}). To make one:\n  {_HASH_COMMAND}"
        ) from error

    return value.encode()

_PASSWORD_HASH = _password_hash()

def check_password(password: str) -> bool:
    """Whether `password` matches the hash. bcrypt is slow on purpose, so call this off the event loop."""
    # bcrypt 5 raises on passwords longer than bcrypt can use, where other implementations truncate
    # them. Truncate too, so that a hash made elsewhere from a long password still matches.
    return bcrypt.checkpw(password.encode()[:_BCRYPT_MAX_BYTES], _PASSWORD_HASH)

class Sessions:
    """Session tokens of signed-in browsers, each valid for `lifetime` seconds after sign-in."""

    def __init__(self, lifetime: int) -> None:
        self.__lifetime = lifetime
        self.__expiry: dict[str, float] = {}

    def create(self) -> str:
        now = time.time()
        # Drop expired sessions, so that tokens that are never used again don't pile up.
        self.__expiry = {token: expiry for token, expiry in self.__expiry.items() if expiry > now}

        token = secrets.token_urlsafe(32)
        self.__expiry[token] = now + self.__lifetime

        return token

    def is_valid(self, token: str | None) -> bool:
        expiry = self.__expiry.get(token) if token else None
        return expiry is not None and expiry > time.time()

    def delete(self, token: str | None) -> None:
        if token:
            self.__expiry.pop(token, None)
