from __future__ import annotations
from datetime import datetime
from typing import Optional, Any
from pydantic import BaseModel, ConfigDict

class NoteRecordCreate(BaseModel):
    document_id: str
    upload_id: str
    title: Optional[str] = None
    unit: Optional[str] = None
    markdown: Optional[str] = None
    feedback: Optional[str] = None
    blocks: Optional[list[dict]] = None
    side_blocks: Optional[list[dict]] = None   # 余白のメモと図
    solution_evaluations: Optional[list[dict]] = None
    problem_evaluations: Optional[list[dict]] = None
    unit_tags: Optional[list[str]] = None   # ← 追加
    error_tags: Optional[list[str]] = None  # ← 追加
    image_url: Optional[str] = None

class NoteRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    document_id: str
    upload_id: str
    title: Optional[str] = None
    unit: Optional[str] = None
    markdown: Optional[str] = None
    feedback: Optional[str] = None
    blocks: Optional[list[dict]] = None
    side_blocks: Optional[list[dict]] = None   # 余白のメモと図
    solution_evaluations: Optional[list[dict]] = None
    problem_evaluations: Optional[list[dict]] = None
    unit_tags: Optional[list[str]] = None   # ← 追加
    error_tags: Optional[list[str]] = None  # ← 追加
    image_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime