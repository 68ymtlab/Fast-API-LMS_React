from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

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

# note から返ってきたとき、失敗にせず待機中に戻して、あとでやり直す状態
#   409: そのノートは note でまだ処理中(LMS が待つのをやめたあとも、note は処理を続けているため)
#   429: note が別のノートを処理中(1件ずつしか処理しない)
#     → このノートのせいではないので、回数に数えない
#   503: note が一時的に使えない
#   None: 接続できない・時間切れ(note がこのノートの処理中に落ちた、もありうる)
#     → 回数に数える。上限(note_records_repo.MAX_ATTEMPTS)を超えたら失敗にする
NOT_COUNTED_STATUSES = {409, 429}
COUNTED_STATUSES = {503, None}
RETRYABLE_STATUSES = NOT_COUNTED_STATUSES | COUNTED_STATUSES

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
        # 応答がおかしい(空・ページなし)のは、接続できないのとは違う。やり直しても同じなので、失敗にする(status 502)
        if not digitalize_result:
            raise AIServerError("AIサーバーから変換結果が返りませんでした。", status_code=502)
        document = digitalize_result[0]
        pages = (document.get("layout") or {}).get("pages") or []
        if not pages:
            raise AIServerError("AIサーバーの変換結果にページがありませんでした。", status_code=502)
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


async def _back_to_queue(job_id: int, attempt: datetime, *, count: bool, delay_seconds: float) -> None:
    async with _db_session() as db:
        state = await NoteJobRepository(db).release(job_id, attempt, count=count, delay_seconds=delay_seconds)
    if state == "failed":
        logger.warning("処理待ちの列: job=%s は再試行の回数の上限を超えたため、失敗にしました", job_id)


async def _process_job(job_id: int, attempt: datetime, user_id: int, upload_id: str, filename: str | None) -> bool:
    """1件を処理する。今は処理できない(AIの停止・note が混んでいる・note がまだ前の処理中)ときは、
    待機中に戻して False を返す(短い停止で、列のノートが失敗になり、学生がそれぞれ送り直すことにならないように)。
    attempt: この回の印(取り出したときの started_at)。完了・失敗・戻すときに、この回のものか確かめる"""
    ai_client = AIClient()
    service = NotesService(ai_client)

    health = await ai_client.ai_health()
    if not health.get("ok"):
        # まだ何もしていない(このノートのせいではない)ので、回数には数えない
        logger.warning("処理待ちの列: AI停止中のため、待機中に戻します job=%s health=%s", job_id, health)
        await _back_to_queue(job_id, attempt, count=False, delay_seconds=WORKER_AI_DOWN_RETRY_SECONDS)
        return False

    async with _db_session() as db:
        tags = await available_unit_tags(db)

    try:
        result = await service.digitalize_uploaded(upload_id, tags, timeout=WORKER_DIGITALIZE_TIMEOUT)
    except AIServerError as exc:
        status_code = getattr(exc, "status_code", None)
        # note が混んでいる・まだ前の処理中・接続できない → 失敗にせず、あとでやり直す
        # (note は upload ごとに、処理中なら 409、処理済みなら同じ結果を返すので、やり直しても二重にならない)
        if status_code in RETRYABLE_STATUSES:
            counted = status_code in COUNTED_STATUSES
            logger.warning("処理待ちの列: 今は処理できないため、待機中に戻します job=%s status=%s 回数に数える=%s",
                           job_id, status_code, counted)
            await _back_to_queue(job_id, attempt, count=counted, delay_seconds=WORKER_AI_DOWN_RETRY_SECONDS)
            return False
        if not (await ai_client.ai_health()).get("ok"):
            # 途中で vLLM / Ollama が止まった(note は答えている)。このノートのせいではないので、数えない
            logger.warning("処理待ちの列: 変換中にAIが止まったため、待機中に戻します job=%s status=%s", job_id, status_code)
            await _back_to_queue(job_id, attempt, count=False, delay_seconds=WORKER_AI_DOWN_RETRY_SECONDS)
            return False
        logger.warning("処理待ちの列: 変換に失敗 job=%s: %s", job_id, exc)
        async with _db_session() as db:
            await NoteJobRepository(db).finish(job_id, attempt, "failed", error=AI_FAILED_MESSAGE)
        return True

    # 結果の保存は、途中で止められないようにする(記録の作成と「完了」を、1つの取引で確定させる)
    saving = asyncio.ensure_future(_save_result(job_id, attempt, user_id, filename, result))
    try:
        await asyncio.shield(saving)
    except asyncio.CancelledError:
        await saving          # 保存が終わるまで待ってから、停止を続ける
        raise
    return True


async def _save_result(job_id: int, attempt: datetime, user_id: int, filename: str | None,
                       result: notes_schema.NoteUploadResponse) -> None:
    """記録の作成と「完了」を、1つの取引(commit 1回)で行う。
    - 途中で落ちても、「記録はあるのに失敗」「やり直して記録が2件」にならない
    - この回の処理でなくなっていた(別の回が取り出し直していた)ら、記録も作らずに取り消す
    - 同じノート(upload_id)の記録がすでにあれば、それを使う(二重に作らない)"""
    async with _db_session() as db:
        records = NoteRecordRepository(db)
        jobs = NoteJobRepository(db)
        existing = await records.get_by_upload_id(user_id, result.upload_id) if result.upload_id else None
        if existing is not None:
            record = existing
        else:
            record = await records.create(
                user_id=user_id,
                data=note_record_schema.NoteRecordCreate(
                    document_id=result.document_id,
                    upload_id=result.upload_id,
                    title=filename,
                    unit=None,
                    markdown=result.markdown,
                    feedback=result.feedback,
                    blocks=result.blocks,
                    side_blocks=result.side_blocks,     # 余白のメモと図(保存しないと、どの画面にも出ない)
                    solution_evaluations=result.solution_evaluations,
                    problem_evaluations=result.problem_evaluations,
                    unit_tags=result.unit_tags,
                    error_tags=result.error_tags,
                    image_url=result.image.get("url") if result.image else None,
                ),
                commit=False,
            )
        record_id = record.id
        if not await jobs.finish(job_id, attempt, "done", note_record_id=record_id, commit=False):
            await db.rollback()
            logger.warning("処理待ちの列: job=%s は別の回で処理し直されているため、結果を保存しません", job_id)
            return
        await db.commit()
    logger.info("処理待ちの列: 完了 job=%s record=%s", job_id, record_id)


async def _release_job(job_id: int, attempt: datetime) -> None:
    """停止で中断した1件を、待機中に戻す(戻さないと「処理中」のまま残り、20分たつまで、全員の処理が止まる)。
    この回のものだけを戻す(別のワーカーが処理中のものは戻さない)"""
    async def _do() -> None:
        async with _db_session() as db:
            await NoteJobRepository(db).release(job_id, attempt, count=False)   # 停止のため。このノートのせいではない
    try:
        await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(_do())), timeout=5.0)
        logger.info("処理待ちの列: 停止のため、処理中の job=%s を待機中に戻しました", job_id)
    except BaseException:
        # 戻せなかったときは、次の起動時(_release_orphans)に戻る
        logger.exception("処理待ちの列: 処理中の job=%s を戻せませんでした", job_id)


def _container_started_at() -> datetime | None:
    """このコンテナ(PID 1)が起動した時刻(UTC)。読めなければ None。
    これより前に取り出されて「処理中」のままのものは、前のコンテナで処理が途切れたもの"""
    try:
        with open("/proc/stat") as f:
            btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
        with open("/proc/1/stat") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        start_ticks = int(fields[19])            # 22番目の項目(starttime)。")" の後ろでは 20番目
        return datetime.utcfromtimestamp(btime + start_ticks / os.sysconf("SC_CLK_TCK"))
    except Exception:
        return None


async def _release_orphans() -> None:
    """強制終了(SIGKILL・OOM など)で「処理中」のまま残ったものを、起動時にすぐ待機中に戻す
    (20分待たずに、列が動き出すように)。backend のワーカーはどれも同じコンテナなので、条件は同じ"""
    started = _container_started_at()
    if started is None:
        return
    try:
        async with _db_session() as db:
            n = await NoteJobRepository(db).release_orphans(started - timedelta(seconds=1))
        if n:
            logger.warning("処理待ちの列: 前の起動で途切れた %d 件を、待機中に戻しました", n)
    except Exception:
        logger.exception("処理待ちの列: 途切れたものを戻せませんでした")


async def run_note_worker() -> None:
    """待機中のノートを、古い順に1件ずつ処理し続ける"""
    logger.info("処理待ちの列: 開始")
    await _release_orphans()
    while True:
        try:
            async with _db_session() as db:
                job = await NoteJobRepository(db).claim_next()
                info = (job.id, job.started_at, job.user_id, job.upload_id, job.filename) if job else None
        except asyncio.CancelledError:
            logger.info("処理待ちの列: 停止")
            raise
        except Exception:
            logger.exception("処理待ちの列: 取り出しに失敗しました")
            await asyncio.sleep(5.0)
            continue
        if info is None:
            await asyncio.sleep(WORKER_IDLE_SECONDS)
            continue

        retry_later = False
        # ここから先(処理中)だけが「停止したら、この回を待機中に戻す」範囲。待つ処理(sleep)は、この外に置く
        try:
            retry_later = not await _process_job(*info)
        except asyncio.CancelledError:
            await _release_job(info[0], info[1])
            logger.info("処理待ちの列: 停止")
            raise
        except Exception:
            logger.exception("処理待ちの列: 想定外のエラー job=%s", info[0])
            try:
                async with _db_session() as db:
                    await NoteJobRepository(db).finish(info[0], info[1], "failed", error=AI_FAILED_MESSAGE)
            except Exception:
                logger.exception("処理待ちの列: 失敗の記録もできませんでした job=%s", info[0])

        if retry_later:
            await asyncio.sleep(WORKER_AI_DOWN_RETRY_SECONDS)   # AIが戻る・note が空くのを待つ(この回はもう戻してある)