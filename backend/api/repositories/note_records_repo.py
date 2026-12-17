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
            side_blocks=getattr(data, "side_blocks", None),   # 余白のメモと図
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

    async def get_by_document_id(self, document_id: str, user_id: int,
                                 for_update: bool = False) -> NoteRecord | None:
        """文書番号から、そのユーザー自身の記録を探す(他人の記録は見つからない扱い)。
        for_update=True なら、行をロックして、DB の最新の値で読み直す(commit / rollback まで、ほかの保存を待たせる)"""
        stmt = select(NoteRecord).where(
            NoteRecord.document_id == document_id,
            NoteRecord.user_id == user_id,
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(stmt)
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
            old_blocks = [b for b in (record.blocks or []) if isinstance(b, dict)]
            old_tags = [b.get("tag") for b in old_blocks]
            new_tags = [b.get("tag") for b in blocks if isinstance(b, dict)]
            if old_tags != new_tags:
                record.solution_evaluations = []
                record.problem_evaluations = []
            else:
                # 並びは同じで、本文だけ直した行は、その行の採点結果を消す
                # (残すと、行ごとの表示(rows)に、直す前の式が出続ける)。note 側の record_block_edit と同じ
                changed = {i for i, (a, b) in enumerate(zip(old_blocks, blocks)) if a.get("text") != b.get("text")}
                if changed:
                    record.solution_evaluations = [
                        e for e in (record.solution_evaluations or [])
                        if not (isinstance(e, dict) and e.get("block_index") in changed)
                    ]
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
        unless_saved_after: datetime | None = None,
    ) -> bool:
        """再評価の結果を保存する。unless_saved_after を渡すと、その時刻より後に、別の保存(別のタブなど)が
        あったときは保存せずに False を返す(note には、その保存のほうが後に入っているため。上書きすると食い違う)"""
        record = await self.get_by_document_id(document_id, user_id, for_update=True)
        if record and unless_saved_after is not None and record.updated_at > unless_saved_after:
            await self.db.rollback()
            return False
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
        return True


# ============================================================
# ノートの処理待ちの列(note_jobs)
# ============================================================
ACTIVE_STATUSES = ("queued", "processing")
_CLAIM_LOCK_KEY = 7340021          # 取り出しを1か所ずつにするための、DBのロックの番号(何でもよい固定値)
_USER_LOCK_KEY = 7340022           # 1人ごとの「数えて → 追加」を1か所ずつにするためのロックの番号(ユーザーIDと組で使う)
MAX_ATTEMPTS = 5                    # 再試行の回数の上限(これを超えたら失敗にする)
RETRY_BASE_SECONDS = 15             # 再試行の間隔(回数ごとに2倍。上限 RETRY_MAX_SECONDS)
RETRY_MAX_SECONDS = 300
RETRY_FAILED_MESSAGE = "AIでの処理を何度か試しましたが、できませんでした。もう一度お試しください。"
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
                    started_at=None, finished_at=None, attempt_count=0, next_attempt_at=None)
        )
        await self.db.commit()
        return result.rowcount == 1

    async def delete_if_status(self, job_id: int, user_id: int, statuses: tuple[str, ...],
                               commit: bool = True) -> bool:
        """状態が statuses のどれかのときだけ削除する。削除できたら True。
        確かめてから消すまでの間に、裏の処理が取り出して「処理中」にしていたら、消さずに False。
        commit=False なら確定しない(呼び出し元が、ほかの後片付けに成功してから commit / 失敗したら rollback する)"""
        result = await self.db.execute(
            delete(NoteJob)
            .where(NoteJob.id == job_id, NoteJob.user_id == user_id, NoteJob.status.in_(statuses))
            .returning(NoteJob.id)
        )
        deleted = result.first() is not None
        if commit:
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
        # 再試行を待っているもの(next_attempt_at が先)は飛ばし、後ろのものを先に処理する
        result = await self.db.execute(
            select(NoteJob).where(NoteJob.status == "queued")
            .where((NoteJob.next_attempt_at.is_(None)) | (NoteJob.next_attempt_at <= now))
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

    async def release(self, job_id: int, attempt: datetime, *, count: bool = False,
                      delay_seconds: float = 0.0) -> str | None:
        """この回の処理を、待機中に戻す。印が違うときは何もせず None。
        - count=True: 再試行の1回として数える(接続できない・途中で落ちた、など)。上限を超えたら失敗にして "failed"
          (同じノートで、列がずっと止まらないように)。間隔は回数ごとに2倍にする
        - count=False: 数えない(停止のため・AIの停止・note が別のノートを処理中、など。このノートのせいではない)
        - delay_seconds: これだけ待つまで、このノートは取り出さない(その間、後ろのノートを先に処理する)
        並ぶ順番(queued_at)はそのまま。戻したときは "queued" を返す"""
        now = datetime.utcnow()
        row = (await self.db.execute(
            select(NoteJob.attempt_count).where(*self._same_attempt(job_id, attempt))
        )).first()
        if row is None:
            await self.db.commit()
            return None
        attempts = int(row[0] or 0) + (1 if count else 0)
        if count and attempts >= MAX_ATTEMPTS:
            await self.db.execute(
                update(NoteJob).where(*self._same_attempt(job_id, attempt))
                .values(status="failed", attempt_count=attempts, finished_at=now, error=RETRY_FAILED_MESSAGE)
            )
            await self.db.commit()
            return "failed"
        if count:
            delay_seconds = max(delay_seconds, min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * 2 ** (attempts - 1)))
        await self.db.execute(
            update(NoteJob).where(*self._same_attempt(job_id, attempt))
            .values(status="queued", started_at=None, error=None, attempt_count=attempts,
                    next_attempt_at=(now + timedelta(seconds=delay_seconds)) if delay_seconds > 0 else None)
        )
        await self.db.commit()
        return "queued"

    async def release_orphans(self, started_before: datetime) -> int:
        """started_before より前に取り出されて「処理中」のままのものを、待機中に戻す。
        LMS(backend のコンテナ)が起動する前に取り出されたものは、強制終了などで取り残されたものなので、
        20分(STALE_AFTER)待たずに、すぐ戻す"""
        # 途中で途切れたのも、再試行の1回として数える(同じノートで落ち続ける、を繰り返さないように)
        now = datetime.utcnow()
        orphan = (NoteJob.status == "processing", NoteJob.started_at < started_before)
        failed = await self.db.execute(
            update(NoteJob).where(*orphan, NoteJob.attempt_count + 1 >= MAX_ATTEMPTS)
            .values(status="failed", attempt_count=NoteJob.attempt_count + 1, finished_at=now,
                    error=RETRY_FAILED_MESSAGE)
        )
        result = await self.db.execute(
            update(NoteJob).where(*orphan)
            .values(status="queued", started_at=None, error=None, attempt_count=NoteJob.attempt_count + 1,
                    next_attempt_at=now + timedelta(seconds=RETRY_BASE_SECONDS))
        )
        await self.db.commit()
        return (result.rowcount or 0) + (failed.rowcount or 0)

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