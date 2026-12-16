from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from sqlalchemy import select

from api.fastApi.ai_client import AIClient, AIServerError
from api.db.session import get_db
from api.models.questions_model import Tags
from api.repositories.note_records_repo import NoteJobRepository, NoteRecordRepository
import api.schemas.notes as notes_schema
import api.schemas.note_records as note_record_schema

logger = logging.getLogger(__name__)

# 裏の処理で、1件の変換・採点を待つ上限(秒)。画面の通信ではないので、長めにしてよい
WORKER_DIGITALIZE_TIMEOUT = 900.0
# 待機中の列が空のとき、次を見に行く間隔(秒)
WORKER_IDLE_SECONDS = 2.0
# AIが止まっているとき、次に確かめるまでの間隔(秒)。その間、列のノートは待機中のまま待つ
WORKER_AI_DOWN_RETRY_SECONDS = 15.0

AI_DOWN_MESSAGE = "AIが一時的に停止しています。しばらくしてから、もう一度お試しください。"
AI_FAILED_MESSAGE = "AIでの処理に失敗しました。もう一度お試しください。"


class NotesService:
    """ノートのデジタル化とフィードバック生成サービス"""

    def __init__(self, ai_client: AIClient) -> None:
        self.ai_client = ai_client

    async def upload_only(self, file_content: bytes, filename: str, content_type: str) -> str:
        """ノート画像をAIサーバーに預けて、番号(upload_id)を返す(変換はまだしない)"""
        try:
            upload_result = await self.ai_client.upload_note(
                file_content=file_content,
                filename=filename,
                content_type=content_type,
            )
        except AIServerError as exc:
            logger.error("ノートのアップロードに失敗: %s", exc)
            raise
        return upload_result["id"]

    async def digitalize_uploaded(
        self,
        upload_id: str,
        available_unit_tags: list[str] | None = None,
        timeout: float | None = None,
    ) -> notes_schema.NoteUploadResponse:
        """預けたノートを、デジタル化・採点・フィードバック生成する"""
        try:
            digitalize_result = await self.ai_client.digitalize_note(
                upload_id=upload_id,
                available_unit_tags=available_unit_tags or [],
                timeout=timeout,
            )
        except AIServerError as exc:
            logger.error("デジタル化に失敗: %s", exc)
            raise

        # 最初のページの結果を取得する。
        # 学習者のノートの中身(layout全体など)は個人情報なので、ログには出さない。
        if not digitalize_result:
            raise AIServerError("AIサーバーから変換結果が返りませんでした。")
        document = digitalize_result[0]
        pages = (document.get("layout") or {}).get("pages") or []
        if not pages:
            raise AIServerError("AIサーバーの変換結果にページがありませんでした。")
        page = pages[0]

        return notes_schema.NoteUploadResponse(
            upload_id=upload_id,
            document_id=document["id"],
            markdown=page.get("markdown", ""),
            feedback=page.get("feedback"),
            blocks=page.get("blocks", []),
            side_blocks=page.get("side_blocks", []),
            solution_evaluations=page.get("solution_evaluations", []),
            problem_evaluations=page.get("problem_evaluations", []),
            unit_tags=page.get("unit_tags", []),
            error_tags=page.get("error_tags", []),
            image=page.get("image", {}),
        )

    async def upload_and_digitalize(
        self,
        file_content: bytes,
        filename: str,
        content_type: str,
        available_unit_tags: list[str] | None = None,
    ) -> notes_schema.NoteUploadResponse:
        """(従来の、待たせる方式。今は使っていないが、互換のために残す)"""
        upload_id = await self.upload_only(file_content, filename, content_type)
        return await self.digitalize_uploaded(upload_id, available_unit_tags)


# ============================================================
# 処理待ちの列を、1件ずつ処理する(LMSの起動時に始まり、終了時に止まる)
# ============================================================

@asynccontextmanager
async def _db_session():
    """API の外(裏の処理)で、DBの接続を1つ借りる"""
    agen = get_db()
    db = await agen.__anext__()
    try:
        yield db
    finally:
        await agen.aclose()


async def available_unit_tags(db) -> list[str]:
    result = await db.execute(select(Tags))
    return [t.name for t in result.scalars().all()]


async def _back_to_queue(job_id: int) -> None:
    async with _db_session() as db:
        await NoteJobRepository(db).release(job_id)


async def _process_job(job_id: int, user_id: int, upload_id: str, filename: str | None) -> bool:
    """1件を処理する。AIが止まっていて処理できなかったときは、待機中に戻して False を返す。
    (短い停止で、列のノートが全部失敗になり、学生がそれぞれ送り直すことにならないように)"""
    ai_client = AIClient()
    service = NotesService(ai_client)

    health = await ai_client.ai_health()
    if not health.get("ok"):
        logger.warning("処理待ちの列: AI停止中のため、待機中に戻します job=%s health=%s", job_id, health)
        await _back_to_queue(job_id)
        return False

    async with _db_session() as db:
        tags = await available_unit_tags(db)

    try:
        result = await service.digitalize_uploaded(upload_id, tags, timeout=WORKER_DIGITALIZE_TIMEOUT)
    except AIServerError as exc:
        # 途中でAIが止まったのなら、失敗にせず、待機中に戻す(AIが戻ったら、もう一度処理する)
        if not (await ai_client.ai_health()).get("ok"):
            logger.warning("処理待ちの列: 変換中にAIが止まったため、待機中に戻します job=%s: %s", job_id, exc)
            await _back_to_queue(job_id)
            return False
        logger.warning("処理待ちの列: 変換に失敗 job=%s: %s", job_id, exc)
        async with _db_session() as db:
            await NoteJobRepository(db).finish(job_id, "failed", error=AI_FAILED_MESSAGE)
        return True

    # 結果の保存は、途中で止められないようにする。止めると、記録だけできて、処理が「完了」にならず、
    # 再起動後にもう一度処理されて、同じノートの記録が2つできてしまう
    saving = asyncio.ensure_future(_save_result(job_id, user_id, filename, result))
    try:
        await asyncio.shield(saving)
    except asyncio.CancelledError:
        await saving          # 保存が終わるまで待ってから、停止を続ける
        raise
    return True


async def _save_result(job_id: int, user_id: int, filename: str | None,
                       result: notes_schema.NoteUploadResponse) -> None:
    async with _db_session() as db:
        record = await NoteRecordRepository(db).create(
            user_id=user_id,
            data=note_record_schema.NoteRecordCreate(
                document_id=result.document_id,
                upload_id=result.upload_id,
                title=filename,
                unit=None,
                markdown=result.markdown,
                feedback=result.feedback,
                blocks=result.blocks,
                solution_evaluations=result.solution_evaluations,
                problem_evaluations=result.problem_evaluations,
                unit_tags=result.unit_tags,
                error_tags=result.error_tags,
                image_url=result.image.get("url") if result.image else None,
            ),
        )
        await NoteJobRepository(db).finish(job_id, "done", note_record_id=record.id)
    logger.info("処理待ちの列: 完了 job=%s record=%s", job_id, record.id)


async def _release_job(job_id: int) -> None:
    """停止で中断した1件を、待機中に戻す(戻さないと「処理中」のまま残り、20分たつまで、全員の処理が止まる)"""
    async def _do() -> None:
        async with _db_session() as db:
            await NoteJobRepository(db).release(job_id)
    try:
        await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(_do())), timeout=5.0)
        logger.info("処理待ちの列: 停止のため、処理中の job=%s を待機中に戻しました", job_id)
    except BaseException:
        # 戻せなかったときは、STALE_AFTER を過ぎたら失敗になる(従来どおり)
        logger.exception("処理待ちの列: 処理中の job=%s を戻せませんでした", job_id)


async def run_note_worker() -> None:
    """待機中のノートを、古い順に1件ずつ処理し続ける"""
    logger.info("処理待ちの列: 開始")
    while True:
        try:
            async with _db_session() as db:
                job = await NoteJobRepository(db).claim_next()
                info = (job.id, job.user_id, job.upload_id, job.filename) if job else None
            if info is None:
                await asyncio.sleep(WORKER_IDLE_SECONDS)
                continue
            try:
                if not await _process_job(*info):
                    await asyncio.sleep(WORKER_AI_DOWN_RETRY_SECONDS)   # AIが戻るのを待つ
            except asyncio.CancelledError:
                await _release_job(info[0])
                raise
            except Exception:
                logger.exception("処理待ちの列: 想定外のエラー job=%s", info[0])
                async with _db_session() as db:
                    await NoteJobRepository(db).finish(info[0], "failed", error=AI_FAILED_MESSAGE)
        except asyncio.CancelledError:
            logger.info("処理待ちの列: 停止")
            raise
        except Exception:
            logger.exception("処理待ちの列: 取り出しに失敗しました")
            await asyncio.sleep(5.0)