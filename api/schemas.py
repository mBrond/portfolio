from typing import Literal
from pydantic import BaseModel, Field
from config import MAX_QUESTION_CHARS, MAX_HISTORY


class Message(BaseModel):
    role: Literal["user", "assistant"]

    content: str = Field(max_length=2000)

class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    history: list[Message] = Field(default_factory=list, max_length=MAX_HISTORY)
