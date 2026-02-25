from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, ConfigDict


class Device(BaseModel):
    device_id: str
    vendor: str
    model: str
    category: str
    protocol: str
    ecosystem: str
    hub_required: bool = Field(default=False)
    hub_list: list[str] | None = None
    connectivity: str | None = None
    power: str | None = None
    features: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)
    price: float | None = None


class KbChunk(BaseModel):
    doc_id: str
    chunk_id: str
    text: str
    topic: str | None = None
    tags: list[str] = Field(default_factory=list)
    source_ref: str | None = None


class RetrievedContext(BaseModel):
    kind: Literal["device", "kb"]
    score: float
    device: Device | None = None
    kb_chunk: KbChunk | None = None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class ChatRequest(BaseModel):
    message: str
    history: list[ChatMessage] = Field(default_factory=list)


class TableRow(BaseModel):
    device: str
    role: str
    reason: str
    constraints: str | None = None


class SelectedDevice(BaseModel):
    device_id: str
    qty: int | None = None
    role: str | None = None


class CompatibilityNote(BaseModel):
    device_id: str
    note: str


class SourceRef(BaseModel):
    doc_id: str
    chunk_id: str | None = None


class AssistantJsonPayload(BaseModel):
    selected_devices: list[SelectedDevice] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    compatibility_notes: list[CompatibilityNote] = Field(default_factory=list)
    estimated_budget: float | None = None
    sources: list[SourceRef] = Field(default_factory=list)


class ChatResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    summary: str
    table: list[TableRow]
    payload: AssistantJsonPayload = Field(alias="json")
    report_path: str | None = None  # путь к сгенерированному отчёту при запросе пользователя
