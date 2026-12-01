from pydantic import BaseModel


class Generate(BaseModel):
    task: str
    message: str

class Session(BaseModel):
    authenticated: bool