"""Pydantic request and response models for the FastAPI endpoints."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    evaluate: bool = False
    use_query_transform: bool = True

    model_config = ConfigDict(str_strip_whitespace=True)


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    file_type: str
    created_at: datetime
    status: str
    chunks_total: int
    chunks_done: int
    error_message: str
    chunk_count: int


class DocumentStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    chunks_total: int
    chunks_done: int
    error_message: str
