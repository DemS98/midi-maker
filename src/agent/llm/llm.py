from functools import lru_cache

from langchain_openai import ChatOpenAI

from .. import config


@lru_cache
def get_llm(model: str) -> ChatOpenAI:
    return ChatOpenAI(model=model, reasoning_effort=config.REASONING_EFFORT)
