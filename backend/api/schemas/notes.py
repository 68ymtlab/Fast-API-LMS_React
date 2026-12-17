from pydantic import BaseModel
from typing import Optional


class NoteUploadResponse(BaseModel):
    """ノートのアップロード・デジタル化結果"""
    upload_id: str
    document_id: str
    markdown: str
    feedback: Optional[str] = None
    blocks: list[dict]
    side_blocks: list[dict] = []
    solution_evaluations: list[dict] = []
    problem_evaluations: list[dict] = []
    unit_tags: list[str] = []
    error_tags: list[str] = []
    image: dict