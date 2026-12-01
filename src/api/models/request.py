from typing import Literal

from fastapi import UploadFile
from pydantic import BaseModel, field_validator

from ..errors import UnsupportedMediaError

_ALLOWED_GENERATE_MIME_TYPES: frozenset[str] = frozenset(["image/png", "image/jpeg", "image/webp", "application/pdf"])
_ALLOWED_CONVERT_MIME_TYPES: frozenset[str] = frozenset(["audio/midi"])

class Generate(BaseModel):
    sheets: list[UploadFile]

    @field_validator("sheets")
    @classmethod
    def check_mime_type(cls, v: list[UploadFile]) -> list[UploadFile]:
        for file in v:
            if file.content_type not in _ALLOWED_GENERATE_MIME_TYPES:
                raise UnsupportedMediaError(f"Unsupported format: {file.content_type}")

        return v

class Login(BaseModel):
    password: str

class Convert(BaseModel):
    midi: UploadFile
    format: Literal["mp3", "ogg", "wav"]

    @field_validator("midi")
    @classmethod
    def check_mime_type(cls, v: UploadFile) -> UploadFile:
        if v.content_type not in _ALLOWED_CONVERT_MIME_TYPES:
            raise UnsupportedMediaError(f"Unsupported format: {v.content_type}")

        return v