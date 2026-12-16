from __future__ import annotations
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from api.models.note_records_model import NoteJob, NoteRecord
import api.schemas.note_records as schema
from datetime import datetime, timedelta


class NoteRecordRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, user_id: int, data: schema.NoteRecordCreate, commit: bool = True) -> NoteRecord:
        """記録を作る。commit=False なら、確定は呼び出し側(ほかの更新と1つの取引にまとめるとき)"""
        record = NoteRecord(
            user_id=user_id,
            document_id=data.document_id,
            upload_id=data.upload_id,
            title=data.title,
            unit=data.unit,
            markdown=data.markdown,
            feedback=data.feedback,
            blocks=data.blocks,
            solution_evaluations=data.solution_evaluations,
            problem_evaluations=data.problem_evaluations,
            unit_tags=data.unit_tags,
            error_tags=data.error_tags,
            image_url=data.image_url,
        )
        self.db.add(record)
        if not commit:
            await self.db.flush()      # id だけ決める(確定はまだ)
            return record
        await self.db.commit()
        await self.db.refresh(record)
        return record

    async def get_by_upload_id(self, user_id: int, upload_id: str) -> NoteRecord | None:
        result = await self.db.execute(
            select(NoteRecord).where(NoteRecord.user_id == user_id, NoteRecord.upload_id == upload_id)
            .order_by(NoteRecord.id).limit(1)
        )
        return result.scalar_one_or_none()

    async def list_by_user(self, user_id: int) -> list[NoteRecord]:
        result = await self.db.execute(
            select(NoteRecord)
            .where(NoteRecord.user_id == user_id)
            .order_by(NoteRecord.created_at.desc())
        )
        return list(result.scalars().all())

    async def get_by_id(self, record_id: int, user_id: int) -> NoteRecord | None:
        result = await self.db.execute(
            select(NoteRecord)
            .where(NoteRecord.id == record_id, NoteRecord.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def get_by_document_id(self, document_id: str, user_id: int) -> NoteRecord | None:
        """文書番号から、そのユーザー自身の記録を探す(他人の記録は見つからない扱い)"""
        result = await self.db.execute(
            select(NoteRecord).where(
                NoteRecord.document_id == document_id,
                NoteRecord.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def update_blocks_by_document_id(
        self,
        document_id: str,
        user_id: int,
        blocks: list[dict],
    ) -> None:
        result = await self.db.execute(
            select(NoteRecord).where(
                NoteRecord.document_id == document_id,
                NoteRecord.user_id == user_id,
            )
        )
        record = result.scalar_one_or_none()
        if record:
            # ブロックの数やタグの並びが変わると、採点結果の位置(block_index)がずれる。
            # note 側(record_block_edit)も同じ条件で採点結果を消すので、こちらも合わせて消す
            old_tags = [b.get("tag") for b in (record.blocks or []) if isinstance(b, dict)]
            new_tags = [b.get("tag") for b in blocks if isinstance(b, dict)]
            if old_tags != new_tags:
                record.solution_evaluations = []
                record.problem_evaluations = []
            record.blocks = blocks
            record.updated_at = datetime.utcnow()
            self.db.add(record)
            await self.db.commit()

    async def delete(self, record_id: int, user_id: int) -> bool:
        record = await self.get_by_id(record_id, user_id)
        if not record:
            return False
        await self.db.delete(record)
        await self.db.commit()
        return True

    async def update_evaluations_by_document_id(
        self,
        document_id: str,
        user_id: int,
        blocks: list[dict],
        solution_evaluations: list[dict],
        problem_evaluations: list[dict],
        feedback: str | None = None,
        unit_tags: list[str] | None = None,
        error_tags: list[str] | None = None,
    ) -> None:
        result = await self.db.execute(
            select(NoteRecord).where(
                NoteRecord.document_id == document_id,
                NoteRecord.user_id == user_id,
            )
        )
        record = result.scalar_one_or_none()
        if record:
            record.blocks = blocks
            record.solution_evaluations = solution_evaluations
            record.problem_evaluations = problem_evaluations
            # 再評価ではフィードバックも作り直す。作れなかったとき(None)は、古い文を残さず空にする
            record.feedback = feedback
            # タグは、返ってきたときだけ入れ替える(返ってこなければ今のタグを残す)
            if unit_tags is not None:
                record.unit_tags = unit_tags
            if error_tags is not None:
                record.error_tags = error_tags
            record.updated_at = datetime.utcnow()
            self.db.add(record)
            await self.db.commit()


# ============================================================
# ノートの処理待ちの列(note_jobs)
# ============================================================
ACTIVE_STATUSES = ("queued", "processing")
_CLAIM_LOCK_KEY = 7340021          # 取り出しを1か所ずつにするための、DBのロックの番号(何でもよい固定値)
_USER_LOCK_KEY = 7340022           # 1人ごとの「数えて → 追加」を1か所ずつにするためのロックの番号(ユーザーIDと組で使う)
STALE_AFTER = timedelta(minutes=20) # 処理中のまま、これより長いものは、中断されたとみなす


class NoteJobRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def count_active(self, user_id: int) -> int:
        result = await self.db.execute(
            select(func.count()).select_from(NoteJob)
            .where(NoteJob.user_id == user_id, NoteJob.status.in_(ACTIVE_STATUSES))
        )
        return int(result.scalar_one())

    async def create(self, user_id: int, upload_id: str, filename: str | None) -> NoteJob:
        now = datetime.utcnow()
        job = NoteJob(user_id=user_id, upload_id=upload_id, filename=filename,
                      status="queued", queued_at=now, created_at=now)
        self.db.add(job)
        await self.db.commit()
        await self.db.refresh(job)
        return job

    async def _lock_user(self, user_id: int) -> None:
        """この取引(commit / rollback まで)の間、同じユーザーの「数えて → 追加・並び直し」を1か所ずつにする。
        LMS のプロセスが複数あっても、DB のロックなので全体で効く"""
        await self.db.execute(text("SELECT pg_advisory_xact_lock(:k, :u)"), {"k": _USER_LOCK_KEY, "u": int(user_id)})

    async def create_limited(self, user_id: int, upload_id: str, filename: str | None,
                             max_active: int) -> NoteJob | None:
        """待機中・処理中が max_active 枚より少ないときだけ、列に追加する。超えるときは None。
        数えるのと追加するのを、ユーザーごとのロックの中で行う(同時に送っても、上限を超えない)"""
        await self._lock_user(user_id)
        if await self.count_active(user_id) >= max_active:
            await self.db.rollback()          # ロックも外れる
            return None
        return await self.create(user_id, upload_id, filename)   # commit でロックも外れる

    async def requeue_limited(self, job: NoteJob, max_active: int) -> bool:
        """失敗したものを並び直す。待機中・処理中が max_active 枚以上なら、並び直さずに False"""
        user_id, job_id = job.user_id, job.id
        await self._lock_user(user_id)
        if await self.count_active(user_id) >= max_active:
            await self.db.rollback()
            return False
        result = await self.db.execute(
            update(NoteJob)
            .where(NoteJob.id == job_id, NoteJob.status == "failed")
            .values(status="queued", error=None, queued_at=datetime.utcnow(),
                    started_at=None, finished_at=None)
        )
        await self.db.commit()
        return result.rowcount == 1

    async def delete_if_status(self, job_id: int, user_id: int, statuses: tuple[str, ...]) -> bool:
        """状態が statuses のどれかのときだけ削除する。削除できたら True。
        確かめてから消すまでの間に、裏の処理が取り出して「処理中」にしていたら、消さずに False"""
        result = await self.db.execute(
            delete(NoteJob)
            .where(NoteJob.id == job_id, NoteJob.user_id == user_id, NoteJob.status.in_(statuses))
            .returning(NoteJob.id)
        )
        deleted = result.first() is not None
        await self.db.commit()
        return deleted

    async def get(self, job_id: int, user_id: int) -> NoteJob | None:
        result = await self.db.execute(
            select(NoteJob).where(NoteJob.id == job_id, NoteJob.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def list_recent(self, user_id: int, hours: int = 24, limit: int = 20) -> list[NoteJob]:
        """待機中・処理中はすべて、完了・失敗は最近のものだけ"""
        since = datetime.utcnow() - timedelta(hours=hours)
        result = await self.db.execute(
            select(NoteJob)
            .where(NoteJob.user_id == user_id)
            .where((NoteJob.status.in_(ACTIVE_STATUSES)) | (NoteJob.queued_at >= since))
            .order_by(NoteJob.queued_at.desc(), NoteJob.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def queue_order(self) -> tuple[list[int], bool]:
        """待機中の番号を並ぶ順に、と、いま処理中があるか"""
        queued = await self.db.execute(
            select(NoteJob.id).where(NoteJob.status == "queued")
            .order_by(NoteJob.queued_at, NoteJob.id)
        )
        processing = await self.db.execute(
            select(func.count()).select_from(NoteJob).where(NoteJob.status == "processing")
        )
        return [r[0] for r in queued.all()], int(processing.scalar_one()) > 0

    async def average_seconds(self, last: int = 10, default: float = 150.0) -> float:
        """最近の完了分から、1件あたりの処理時間の目安(秒)"""
        result = await self.db.execute(
            select(NoteJob.started_at, NoteJob.finished_at)
            .where(NoteJob.status == "done", NoteJob.started_at.is_not(None), NoteJob.finished_at.is_not(None))
            .order_by(NoteJob.finished_at.desc())
            .limit(last)
        )
        secs = [(f - s).total_seconds() for s, f in result.all() if f and s and f > s]
        return sum(secs) / len(secs) if secs else default

    async def claim_next(self) -> NoteJob | None:
        """次に処理する1件を「処理中」にして返す。すでに処理中があれば None(同時に1件だけ)。
        LMS が複数のプロセスで動いても、DBのロックで、取り出しは1か所ずつになる。"""
        now = datetime.utcnow()
        await self.db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CLAIM_LOCK_KEY})
        # 処理中のまま長く止まっているもの(LMSの再起動などで中断)は、失敗にする
        await self.db.execute(
            update(NoteJob)
            .where(NoteJob.status == "processing", NoteJob.started_at < now - STALE_AFTER)
            .values(status="failed", finished_at=now,
                    error="処理が中断されました。もう一度お試しください。")
        )
        busy = await self.db.execute(
            select(func.count()).select_from(NoteJob).where(NoteJob.status == "processing")
        )
        if int(busy.scalar_one()) > 0:
            await self.db.commit()
            return None
        result = await self.db.execute(
            select(NoteJob).where(NoteJob.status == "queued")
            .order_by(NoteJob.queued_at, NoteJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        job = result.scalar_one_or_none()
        if job is None:
            await self.db.commit()
            return None
        job.status = "processing"
        job.started_at = now
        job.error = None
        await self.db.commit()   # ここでロックも外れる
        await self.db.refresh(job)
        return job

    # ---- 「取り出し1回ごと」の印(attempt) ----
    # 取り出したときの started_at を、その回の印として使う(取り出しは1か所ずつで、時刻はマイクロ秒まで違う)。
    # 完了・失敗・戻すときは、印が同じときだけ更新する。印が違えば、それは別のワーカーが取り出し直した後なので、
    # 古い回の処理が、新しい回の状態を書き換えない(停止のときに、別のワーカーの処理中を戻してしまう、などを防ぐ)

    def _same_attempt(self, job_id: int, attempt: datetime):
        return (NoteJob.id == job_id, NoteJob.status == "processing", NoteJob.started_at == attempt)

    async def finish(self, job_id: int, attempt: datetime, status: str, error: str | None = None,
                     note_record_id: int | None = None, commit: bool = True) -> bool:
        """この回の処理を、完了・失敗にする。印が違う(別の回になっている)ときは何もせず False"""
        result = await self.db.execute(
            update(NoteJob).where(*self._same_attempt(job_id, attempt))
            .values(status=status, error=error, note_record_id=note_record_id,
                    finished_at=datetime.utcnow())
        )
        if commit:
            await self.db.commit()
        return result.rowcount == 1

    async def release(self, job_id: int, attempt: datetime) -> bool:
        """この回の処理を、待機中に戻す(停止・AIの停止・note が混んでいるとき)。
        並ぶ順番(queued_at)はそのままなので、次に最初に取り出される。印が違うときは何もしない"""
        result = await self.db.execute(
            update(NoteJob).where(*self._same_attempt(job_id, attempt))
            .values(status="queued", started_at=None, error=None)
        )
        await self.db.commit()
        return result.rowcount == 1

    async def release_orphans(self, started_before: datetime) -> int:
        """started_before より前に取り出されて「処理中」のままのものを、待機中に戻す。
        LMS(backend のコンテナ)が起動する前に取り出されたものは、強制終了などで取り残されたものなので、
        20分(STALE_AFTER)待たずに、すぐ戻す"""
        result = await self.db.execute(
            update(NoteJob)
            .where(NoteJob.status == "processing", NoteJob.started_at < started_before)
            .values(status="queued", started_at=None, error=None)
        )
        await self.db.commit()
        return result.rowcount or 0

    async def requeue(self, job: NoteJob) -> None:
        """失敗したものを、列の最後に並び直させる"""
        job.status = "queued"
        job.error = None
        job.queued_at = datetime.utcnow()
        job.started_at = None
        job.finished_at = None
        self.db.add(job)
        await self.db.commit()

    async def delete(self, job: NoteJob) -> None:
        await self.db.delete(job)
        await self.db.commit()