from __future__ import annotations
from datetime import datetime
from sqlalchemy import Integer, String, Text, TIMESTAMP, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from api.db.session import Base

class NoteRecord(Base):
    __tablename__ = "note_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE", use_alter=True, name="fk_note_records_user_id"),
        nullable=False
    )
    document_id: Mapped[str] = mapped_column(String(36), nullable=False)
    upload_id: Mapped[str] = mapped_column(String(36), nullable=False)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(255), nullable=True)
    markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    blocks: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    side_blocks: Mapped[list | None] = mapped_column(JSONB, nullable=True)   # 余白のメモと図
    solution_evaluations: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    problem_evaluations: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_tags: Mapped[dict | None] = mapped_column(JSONB, nullable=True)   # ← 追加
    unit_tags: Mapped[dict | None] = mapped_column(JSONB, nullable=True)    # ← 追加
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP, default=datetime.utcnow, nullable=False)


class NoteJob(Base):
    """ノートの処理待ちの列。アップロードを受けたら1行作り、裏の処理が1件ずつ取り出して変換・採点する。
    status: queued(待機中) → processing(処理中) → done(完了) / failed(失敗)
    時刻は note_records と同じく、UTC(タイムゾーンなし)で入れる。"""
    __tablename__ = "note_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE", use_alter=True, name="fk_note_jobs_user_id"),
        nullable=False
    )
    upload_id: Mapped[str] = mapped_column(String(36), nullable=False)       # AIサーバーに預けた画像の番号
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)           # 学生に見せる失敗の理由
    note_record_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("note_records.id", ondelete="SET NULL", name="fk_note_jobs_note_record_id"),
        nullable=True
    )
    queued_at: Mapped[datetime] = mapped_column(TIMESTAMP, default=datetime.utcnow, nullable=False)  # 並ぶ順番(再試行で並び直す)
    started_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP, default=datetime.utcnow, nullable=False)
    # 再試行(接続できない・途中で落ちた、など)の回数と、次に試してよい時刻。上限を超えたら失敗にする
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(TIMESTAMP, nullable=True)