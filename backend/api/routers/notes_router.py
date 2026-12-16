from __future__ import annotations

import fcntl
import logging
import os
import re
import tempfile
from datetime import datetime
from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, status, Response
from pydantic import BaseModel, ConfigDict, Field, StrictStr, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, or_, select

from api.core.security import get_current_active_user, require_admin
from api.fastApi.ai_client import AIServerError, get_ai_client, AIClient
from api.services.notes_service import AI_DOWN_MESSAGE, NotesService
from api.db.session import get_db
from api.repositories.note_records_repo import NoteJobRepository, NoteRecordRepository
import api.schemas.note_records as note_record_schema
import api.models.users_model as user_model
from api.models.questions_model import Questions, Tags, question_tags
from api.models.note_records_model import NoteRecord

logger = logging.getLogger(__name__)

notes_router = APIRouter(tags=["ノート"])

MAX_UPLOAD_BYTES = 20 * 1024 * 1024   # 1回のアップロードの上限(20MB)
MAX_BLOCKS = 500                      # 保存・再評価で受け取るブロック数の上限
MAX_BLOCK_CHARS = 2000                # 1ブロックの文字数の上限(note の services/documents.py と同じ値)
MAX_TOTAL_CHARS = 30000               # 全ブロックの文字数の合計の上限(同上)


def _lock_user_reeval(user_id: int) -> int | None:
    """再評価を、1人につき同時に1件までにする。取れたらロックの番号、すでに実行中なら None。
    ワーカー(プロセス)が4つあっても全体で1件になるよう、ファイルのロック(flock)を使う。
    プロセスが落ちても、OS がロックを外すので、取り残されない。"""
    path = os.path.join(tempfile.gettempdir(), f"lms-note-reeval-{int(user_id)}.lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except OSError:
        os.close(fd)
        return None


def _unlock_user_reeval(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
# アップロードで受け付ける画像(note が読めるのは、この3つだけ。HEIC・GIF などは受け付けない)
_UPLOAD_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}


# note に渡すファイル名(拡張子は、中身で確かめた形式に合わせる)
_UPLOAD_FILENAMES = {"image/png": "note.png", "image/jpeg": "note.jpg", "image/webp": "note.webp"}
MAX_DISPLAY_FILENAME = 200   # 表示用のファイル名の長さの上限(note_jobs.filename は VARCHAR(255))


def _display_filename(name: str | None) -> str | None:
    """学生が付けたファイル名を、表示用に整える(フォルダ部分・制御文字を除き、長すぎれば切る)。
    切らないと、256 文字以上の名前で、note に画像を預けたあとに DB の保存で 500 になり、画像が残る"""
    if not name:
        return None
    name = re.split(r"[\\/]", name)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:MAX_DISPLAY_FILENAME] or None


def _sniff_image_type(content: bytes) -> str | None:
    """中身の先頭の印から、画像の種類を判定する(名前や申告された種類は、あてにしない)"""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def get_notes_service(
    ai_client: AIClient = Depends(get_ai_client),
) -> NotesService:
    return NotesService(ai_client=ai_client)


class _NoteBlock(BaseModel):
    """保存・再評価で受け取るブロック1つ。画面が使うのは tag・text・box だけなので、ほかの欄は捨てる"""
    model_config = ConfigDict(extra="ignore")
    tag: Annotated[StrictStr, Field(min_length=1, max_length=50)]
    text: StrictStr                       # null を保存すると、学生と管理者の画面が壊れ続けるため、文字列だけ
    box: Annotated[list[int | float], Field(max_length=4)] | None = None


_BLOCKS_ADAPTER = TypeAdapter(Annotated[list[_NoteBlock], Field(max_length=MAX_BLOCKS)])


def _extract_blocks(body: dict) -> list:
    """保存・再評価で受け取ったblocksの形と大きさを確かめ、決まった形({tag, text, box})に揃えて返す"""
    try:
        blocks = [b.model_dump() for b in _BLOCKS_ADAPTER.validate_python(body.get("blocks", []))]
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="ブロックの形式が正しくありません。",
        )
    # 文字数も確かめる(細工した長い行で、採点の計算を止められないように)
    total = 0
    for b in blocks:
        text = b.get("text") if isinstance(b, dict) else None
        n = len(text) if isinstance(text, str) else 0
        if n > MAX_BLOCK_CHARS:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"1つの行が長すぎます({MAX_BLOCK_CHARS}文字まで)。行を分けてください。",
            )
        total += n
    if total > MAX_TOTAL_CHARS:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"ノートが長すぎます(合計 {MAX_TOTAL_CHARS} 文字まで)。",
        )
    return blocks


def _image_response(content: bytes, content_type: str) -> Response:
    """AIサーバーの画像を、持ち主に返す(画像以外の型はそのまま解釈させない)"""
    media_type = (content_type or "").split(";")[0].strip().lower()
    if media_type not in _IMAGE_TYPES:
        media_type = "application/octet-stream"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


RECOMMEND_LIMIT = 3             # 解析直後に出す演習問題の数
DASHBOARD_RECOMMEND_LIMIT = 6   # ダッシュボードに出す演習問題の数
# 推薦に出す問題の形式。その場で解ける形式だけ(記述式は、完全一致の判定で数式を正しく採点できないため除く)
PRACTICE_TYPES = ("mcq", "numeric", "multiple_numeric")
MAX_ACTIVE_JOBS = 4   # 1人が処理待ちの列に同時に入れられる枚数


def _job_view(job, order: list[int], busy: bool, avg_seconds: float) -> dict:
    """画面に返す、処理待ちの1件の状況"""
    view = {
        "id": job.id,
        "status": job.status,
        "filename": job.filename,
        "error": job.error,
        "note_record_id": job.note_record_id,
        "queued_at": job.queued_at,
        "ahead": None,           # 自分より前にいる件数(処理中の1件を含む)
        "eta_seconds": None,     # 終わるまでの目安(秒)
    }
    if job.status == "queued" and job.id in order:
        ahead = order.index(job.id) + (1 if busy else 0)
        view["ahead"] = ahead
        view["eta_seconds"] = round((ahead + 1) * avg_seconds)
    elif job.status == "processing":
        view["ahead"] = 0
        view["eta_seconds"] = round(avg_seconds)
    return view


async def _jobs_view(db: AsyncSession, jobs: list) -> list[dict]:
    repo = NoteJobRepository(db)
    order, busy = await repo.queue_order()
    avg = await repo.average_seconds()
    return [_job_view(j, order, busy, avg) for j in jobs]


@notes_router.post(
    "/notes/upload",
    status_code=status.HTTP_202_ACCEPTED,
    summary="ノートのアップロード(処理待ちの列に入れて、すぐ返す)",
)
async def upload_note(
    file: UploadFile = File(...),
    service: NotesService = Depends(get_notes_service),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    # GPUサーバーに重い処理を渡す前に、大きさと種類を確かめる(受け付けるのは画像だけ。PDF は扱わない)
    file_content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(file_content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"ファイルが大きすぎます(上限{MAX_UPLOAD_BYTES // (1024 * 1024)}MB)。",
        )
    if not file_content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="空のファイルです。")
    # 申告された種類ではなく、中身で確かめる(HEIC を .jpg の名前や image/jpeg で送られても、ここで止める)
    sniffed = _sniff_image_type(file_content)
    if sniffed not in _UPLOAD_IMAGE_TYPES:
        raise HTTPException(
            status_code=415,
            detail="対応していない画像の形式です。JPEG・PNG・WebP の画像をアップロードしてください。",
        )

    jobs = NoteJobRepository(db)
    if await jobs.count_active(current_user.id) >= MAX_ACTIVE_JOBS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"処理待ちのノートは{MAX_ACTIVE_JOBS}枚までです。終わってから追加してください。",
        )

    # AIが止まっていれば、受け付けずにすぐ知らせる
    health = await service.ai_client.ai_health()
    if not health.get("ok"):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=AI_DOWN_MESSAGE)

    # 画像だけ先にAIサーバーへ預ける(数秒で終わる)。変換・採点は、裏で順番に行う
    try:
        upload_id = await service.upload_only(
            file_content=file_content,
            # 名前は、中身で確かめた形式から決める(学生が付けた名前・拡張子は、note に渡さない)
            filename=_UPLOAD_FILENAMES[sniffed],
            content_type=sniffed,
        )
    except AIServerError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AIサーバーとの通信に失敗しました。",
        )

    # 上の確認のあと、待っている間に同じ人の別のアップロードが入っていることがある。
    # 数えるのと追加するのを、ロックの中でもう一度行う(同時に送っても、上限を超えない)
    try:
        job = await jobs.create_limited(current_user.id, upload_id, _display_filename(file.filename), MAX_ACTIVE_JOBS)
    except Exception:
        # 列に入れられなかった(DB のエラーなど)。預けた画像は、どこからも使われないので消す
        await db.rollback()
        try:
            await service.ai_client.delete_note_data(None, upload_id, cascade=True)
        except AIServerError as exc:
            logger.warning("預けた画像の削除に失敗: %s", exc)
        raise
    if job is None:
        try:   # 預けた画像は使わないので消す(失敗しても、学生への応答は変えない)
            await service.ai_client.delete_note_data(None, upload_id, cascade=True)
        except AIServerError as exc:
            logger.warning("預けた画像の削除に失敗: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"処理待ちのノートは{MAX_ACTIVE_JOBS}枚までです。終わってから追加してください。",
        )
    return (await _jobs_view(db, [job]))[0]


@notes_router.get("/notes/jobs", summary="自分のノートの処理状況(待機中・処理中・最近の完了と失敗)")
async def list_my_jobs(
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    jobs = await NoteJobRepository(db).list_recent(current_user.id)
    return await _jobs_view(db, jobs)


@notes_router.post("/notes/jobs/{job_id}/retry", summary="失敗したノートを、列の最後に並び直す")
async def retry_job(
    job_id: int,
    service: NotesService = Depends(get_notes_service),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    repo = NoteJobRepository(db)
    job = await repo.get(job_id, current_user.id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="見つかりません")
    if job.status != "failed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="失敗したノートだけ、やり直せます。")
    health = await service.ai_client.ai_health()
    if not health.get("ok"):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=AI_DOWN_MESSAGE)
    # 数えるのと並び直すのを、ロックの中で行う(同時に押しても、上限を超えない)
    if not await repo.requeue_limited(job, MAX_ACTIVE_JOBS):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"処理待ちのノートは{MAX_ACTIVE_JOBS}枚までです。終わってから追加してください。",
        )
    job = await repo.get(job_id, current_user.id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="見つかりません")
    return (await _jobs_view(db, [job]))[0]


@notes_router.delete(
    "/notes/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="待機中のノートの取り消し・終わった表示の消去",
)
async def delete_job(
    job_id: int,
    ai_client: AIClient = Depends(get_ai_client),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    repo = NoteJobRepository(db)
    job = await repo.get(job_id, current_user.id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="見つかりません")
    if job.status == "processing":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="処理中のノートは取り消せません。")
    seen_status, upload_id = job.status, job.upload_id
    # 確かめたときと同じ状態のときだけ消す。その間に裏の処理が取り出して「処理中」にしていたら、消さない
    # (消すと、取り消したはずのノートが履歴に残り、「処理中があるか」の確認もすり抜けてしまう)
    # まだ確定しない(行はロックされたまま。裏の処理は、ロックされた行を飛ばすので、取り出さない)
    if not await repo.delete_if_status(job_id, current_user.id, (seen_status,), commit=False):
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="処理が始まったため、取り消せませんでした。",
        )
    if seen_status in ("queued", "failed"):
        # 結果のないノートは、AIサーバーに預けた画像(と、途中まで作られた文書)も消す。
        # 消せなければ(AIサーバーが止まっているなど)、取り消し自体をやめる(列は消さずに残す)。
        # 先に列だけ消すと、画像を消す手がかりが無くなり、画像が残り続けるため
        # (どの記録からも使われていないので、cascade で文書ごと消してよい)
        try:
            await ai_client.delete_note_data(None, upload_id, cascade=True)
        except AIServerError as exc:
            await db.rollback()
            logger.warning("預けた画像の削除に失敗したため、取り消しをやめました: %s", exc)
            if exc.status_code == 409:   # AIサーバーで、まだ変換が続いている(待つのをやめたあと、など)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="AIサーバーでの処理が続いているため、今は取り消せません。しばらくしてから、もう一度お試しください。",
                )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AIサーバーに接続できないため、今は取り消せません。しばらくしてから、もう一度お試しください。",
            )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _require_owned_document(db: AsyncSession, document_id: str, user_id: int):
    """AIサーバーに触る前に、その文書が自分のものか確認する。違えば404(存在の有無も教えない)"""
    record = await NoteRecordRepository(db).get_by_document_id(document_id, user_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ノートが見つかりません")
    return record


@notes_router.put(
    "/notes/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
async def update_note_document(
    document_id: str,
    body: dict,
    ai_client: AIClient = Depends(get_ai_client),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    blocks = _extract_blocks(body)
    repo = NoteRecordRepository(db)
    # 記録の行をロックしてから、note → DB の順に保存する(commit までロックしたまま)。
    # 別のタブから同時に保存しても、note と DB に入る順番が同じになり、内容が食い違わない
    if not await repo.get_by_document_id(document_id, current_user.id, for_update=True):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ノートが見つかりません")

    # AIサーバーのSQLiteを更新
    try:
        await ai_client.update_document(document_id=document_id, blocks=blocks)
    except AIServerError as exc:
        await db.rollback()
        logger.error("AIサーバーの文書更新に失敗: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AIサーバーとの通信に失敗しました。",
        )

    # LMSのPostgreSQLも更新(ここで commit し、ロックも外れる)
    await repo.update_blocks_by_document_id(
        document_id=document_id,
        user_id=current_user.id,
        blocks=blocks,
    )


@notes_router.get(
    "/notes/history",
    response_model=list[note_record_schema.NoteRecordResponse],
    summary="ノート履歴一覧",
)
async def list_note_history(
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> list[note_record_schema.NoteRecordResponse]:
    repo = NoteRecordRepository(db)
    return await repo.list_by_user(user_id=current_user.id)


@notes_router.get(
    "/notes/history/{record_id}",
    response_model=note_record_schema.NoteRecordResponse,
    summary="ノート履歴詳細",
)
async def get_note_history(
    record_id: int,
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> note_record_schema.NoteRecordResponse:
    repo = NoteRecordRepository(db)
    record = await repo.get_by_id(record_id=record_id, user_id=current_user.id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="記録が見つかりません")
    return record


@notes_router.get(
    "/notes/history/{record_id}/image",
    summary="ノート画像(サムネイル・元画像)",
)
async def get_note_image(
    record_id: int,
    ai_client: AIClient = Depends(get_ai_client),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """AIサーバーが持つノートの画像を、LMS経由で返す(持ち主だけが見られる)。
    ブラウザからAIサーバーへ直接つながなくてよいので、AIサーバーを移しても壊れない。"""
    repo = NoteRecordRepository(db)
    record = await repo.get_by_id(record_id=record_id, user_id=current_user.id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="記録が見つかりません")

    # 保存済みの画像パスは、このノート自身の画像の形のときだけ使う(それ以外は1ページ目の画像にする)
    doc = record.document_id
    stored = record.image_url or ""
    if re.fullmatch(rf"/api/documents/{re.escape(doc)}/layout/pages/\d+/image", stored):
        path = stored
    else:
        path = f"/api/documents/{doc}/layout/pages/1/image"

    try:
        fetched = await ai_client.fetch_binary(path)
    except AIServerError as exc:
        logger.warning("ノート画像の取得に失敗: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="AIサーバーとの通信に失敗しました。")
    if fetched is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="画像が見つかりません")

    return _image_response(*fetched)


@notes_router.delete(
    "/notes/history/{record_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
    summary="ノート履歴削除",
)
async def delete_note_history(
    record_id: int,
    ai_client: AIClient = Depends(get_ai_client),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    repo = NoteRecordRepository(db)
    record = await repo.get_by_id(record_id=record_id, user_id=current_user.id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="記録が見つかりません")

    # 先にAIサーバーのデータ(画像・結果・元ファイル)を消す。
    # 失敗したときは、LMSの記録を残す(消したのに残骸がAIサーバーに残る、という状態を避け、もう一度削除できるようにする)
    try:
        await ai_client.delete_note_data(record.document_id, record.upload_id)
    except AIServerError as exc:
        logger.error("AIサーバーのデータ削除に失敗: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AIサーバーのデータを削除できませんでした。時間をおいて、もう一度お試しください。",
        )

    await repo.delete(record_id=record_id, user_id=current_user.id)


@notes_router.put(
    "/notes/documents/{document_id}/re-evaluate",
    response_model=None,
    summary="ノートの再評価",
)
async def re_evaluate_note_document(
    document_id: str,
    body: dict,
    ai_client: AIClient = Depends(get_ai_client),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    blocks = _extract_blocks(body)
    await _require_owned_document(db, document_id, current_user.id)

    # 同じユーザーの再評価は、1件ずつ(終わるまで、次は受け付けない)
    lock_fd = _lock_user_reeval(current_user.id)
    if lock_fd is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="再評価の処理中です。終わってから、もう一度お試しください。",
        )
    try:
        # 実行中の保存(行をロックしている)が終わるのを待ってから、始めた時刻を決める。
        # これより後に DB に入った保存は、note でも、この再評価より後に入っている
        repo = NoteRecordRepository(db)
        if not await repo.get_by_document_id(document_id, current_user.id, for_update=True):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ノートが見つかりません")
        started_at = datetime.utcnow()
        await db.commit()     # ロックを外す(採点の間、保存を待たせない)

        # AIサーバーで再評価
        try:
            result = await ai_client.re_evaluate_document(
                document_id=document_id,
                blocks=blocks,
            )
        except AIServerError as exc:
            # 採点中の変更(409)・長すぎる(413)・採点できない式(422)・混雑(429)は、その理由をそのまま伝える(AIの故障ではないため)
            if exc.status_code in (409, 413, 422, 429) and exc.detail:
                logger.warning("再評価を受け付けられませんでした: %s", exc)
                raise HTTPException(status_code=exc.status_code, detail=exc.detail)
            # 詳細(内部のホスト名などを含みうる)はログだけに残し、画面には出さない
            logger.error("再評価に失敗: %s", exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="AIサーバーとの通信に失敗しました。",
            )

        # DBを更新(始めたあとに別の保存があったら、保存しない。note にはその保存のほうが後に入っている)
        saved = await repo.update_evaluations_by_document_id(
            document_id=document_id,
            user_id=current_user.id,
            blocks=blocks,
            solution_evaluations=result.get("solution_evaluations", []),
            problem_evaluations=result.get("problem_evaluations", []),
            # AIサーバーが返した値はそのまま保存する(フィードバックが無いときは空にして、古いものを残さない)
            feedback=result.get("feedback"),
            unit_tags=result.get("unit_tags"),
            error_tags=result.get("error_tags"),
            unless_saved_after=started_at,
        )
        if not saved:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="採点中に、別の画面でノートが保存されました。もう一度「保存して再評価」を押してください。",
            )
    finally:
        _unlock_user_reeval(lock_fd)

    return result


# ============================================================
# 演習問題の選び方(タグが合う問題を、合ったタグの数が多い順に選ぶ)
# ============================================================
async def _pick_questions(db: AsyncSession, tags: list[str], limit: int) -> list[dict]:
    """tags のどれかが付いた有効な問題(その場で解ける形式だけ)を、合ったタグの数が多い順に、limit 件返す。
    同じ数のときは、易しい順(難易度が未設定は後ろ)、さらに番号順で、毎回同じ結果になる。
    matched_tags は、その問題に実際に付いていて、tags に含まれるタグだけ。"""
    tags = list(dict.fromkeys(t for t in tags if t))
    if not tags:
        return []
    result = await db.execute(
        select(Questions, Tags.name)
        .join(question_tags, Questions.id == question_tags.c.question_id)
        .join(Tags, Tags.id == question_tags.c.tag_id)
        .where(Tags.name.in_(tags))
        .where(Questions.is_active == True)
        .where(Questions.question_type.in_(PRACTICE_TYPES))
    )
    found: dict[int, tuple] = {}
    for q, tag_name in result.all():
        entry = found.setdefault(q.id, (q, []))
        if tag_name not in entry[1]:
            entry[1].append(tag_name)

    def sort_key(item):
        q, matched = item
        difficulty = q.difficulty if q.difficulty is not None else float("inf")
        return (-len(matched), difficulty, q.id)

    ranked = sorted(found.values(), key=sort_key)[:limit]
    return [
        {
            "id": q.id,
            "title": q.title,
            "question_type": q.question_type,
            "difficulty": q.difficulty,
            "question": (q.content_data or {}).get("question", ""),
            "answer": (q.content_data or {}).get("answer", ""),
            # その場で解くのに使う(選択肢・正解・許容誤差・ヒント・解説)
            "content_data": q.content_data or {},
            # 「選ぶ時に使ったタグ」の並び順にそろえる
            "matched_tags": [t for t in tags if t in matched],
        }
        for q, matched in ranked
    ]


@notes_router.get(
    "/notes/dashboard",
    summary="ダッシュボードデータ取得",
)
async def get_dashboard(
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from sqlalchemy import select
    from api.models.note_records_model import NoteRecord
    from collections import Counter

    # 全ノートを取得
    result = await db.execute(
        select(NoteRecord)
        .where(NoteRecord.user_id == current_user.id)
        .order_by(NoteRecord.created_at.desc())
    )
    records = list(result.scalars().all())

    total_notes = len(records)

    # 正答率の集計
    total_problems = 0
    correct_problems = 0
    for r in records:
        if r.problem_evaluations:
            for pe in r.problem_evaluations:
                total_problems += 1
                if pe.get("is_correct"):
                    correct_problems += 1

    accuracy = round(correct_problems / total_problems * 100, 1) if total_problems > 0 else 0.0

    # ミスタグの集計
    error_tag_counter: Counter = Counter()
    for r in records:
        if r.error_tags:
            for tag in r.error_tags:
                error_tag_counter[tag] += 1

    # 単元タグの集計
    unit_tag_counter: Counter = Counter()
    for r in records:
        if r.unit_tags:
            for tag in r.unit_tags:
                unit_tag_counter[tag] += 1

    # 最近のノート
    recent_notes = [
        {
            "id": r.id,
            "title": r.title,
            "created_at": r.created_at.isoformat(),
            "unit_tags": r.unit_tags or [],
            "error_tags": r.error_tags or [],
            "correct": sum(1 for pe in (r.problem_evaluations or []) if pe.get("is_correct")),
            "total": len(r.problem_evaluations or []),
        }
        for r in records[:5]
    ]

    # 時系列データ
    timeline = []
    cumulative_correct = 0
    cumulative_total = 0

    # よく間違えている単元のタグを集計
    mistake_unit_tags: Counter = Counter()
    for r in records:
        if r.problem_evaluations and r.unit_tags:
            has_mistake = any(
                pe.get("is_correct") is False
                for pe in r.problem_evaluations
            )
            if has_mistake:
                for tag in r.unit_tags:
                    mistake_unit_tags[tag] += 1

    # 上位3タグに対応する演習問題を取得
    top_mistake_tags = [tag for tag, _ in mistake_unit_tags.most_common(3)]
    # 合ったタグの数が多い順に、最大6問
    recommended_questions = await _pick_questions(db, top_mistake_tags, DASHBOARD_RECOMMEND_LIMIT)

    # 古い順に並べ直して累積計算
    for r in reversed(records):
        if r.problem_evaluations:
            for pe in r.problem_evaluations:
                cumulative_total += 1
                if pe.get("is_correct"):
                    cumulative_correct += 1
            acc = round(cumulative_correct / cumulative_total * 100, 1) if cumulative_total > 0 else 0.0
            timeline.append({
                "date": r.created_at.strftime("%m/%d"),
                "accuracy": acc,
                "note_title": r.title or "無題",
            })

    return {
        "total_notes": total_notes,
        "accuracy": accuracy,
        "total_problems": total_problems,
        "correct_problems": correct_problems,
        "error_tag_ranking": error_tag_counter.most_common(10),
        "unit_tag_ranking": unit_tag_counter.most_common(10),
        "recent_notes": recent_notes,
        "timeline": timeline,
        "recommended_questions": recommended_questions,
    }


@notes_router.post(
    "/notes/recommend",
    summary="解析結果に基づく演習問題の推薦",
)
async def recommend_questions(
    body: dict,
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> list:
    all_tags = list(dict.fromkeys((body.get("unit_tags") or []) + (body.get("error_tags") or [])))
    if not all_tags:
        return []

    # 合ったタグの数が多い順に、最大3問(単元とミスの両方に合う問題が先に出る)
    return await _pick_questions(db, all_tags, RECOMMEND_LIMIT)


@notes_router.get(
    "/notes/documents/{document_id}/visuals/{filename}",
    summary="visuals crop image proxy",
)
async def get_visual_image(
    document_id: str,
    filename: str,
    ai_client: AIClient = Depends(get_ai_client),
    current_user: user_model.Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    # ファイル名にパス操作(../ など)が入っていないことを、AIサーバーに触る前に確認する
    if (
        not filename
        or len(filename) > 200
        or filename.startswith(".")
        or any(c in filename for c in ("/", "\\", "\x00"))
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不正なファイル名です")
    await _require_owned_document(db, document_id, current_user.id)

    # ?や#などが入っていても、AIサーバー側で別の意味にならないよう、符号化して渡す
    path = f"/api/documents/{quote(document_id, safe='')}/visuals/{quote(filename, safe='')}"
    try:
        fetched = await ai_client.fetch_binary(path)
    except AIServerError as exc:
        logger.warning("図の取得に失敗: %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="AIサーバーとの通信に失敗しました。")
    if fetched is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="図が見つかりません")

    return _image_response(*fetched)


# ============================================================
# 管理者用: 学生のノートの閲覧(閲覧だけ。編集・削除・再評価はできない。すべて require_admin で守る)
# ============================================================
ADMIN_MAX_LIMIT = 100


def _safe_filename_or_400(filename: str) -> None:
    """ファイル名にパス操作(../ など)が入っていないことを、AIサーバーに触る前に確認する"""
    if (not filename or len(filename) > 200 or filename.startswith(".")
            or any(c in filename for c in ("/", "\\", "\x00"))):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不正なファイル名です")


def _visual_path(document_id: str, filename: str) -> str:
    return f"/api/documents/{quote(document_id, safe='')}/visuals/{quote(filename, safe='')}"


def _summary(problem_evaluations) -> dict:
    evals = problem_evaluations or []
    ok = sum(1 for e in evals if isinstance(e, dict) and e.get("is_correct") is True)
    ng = sum(1 for e in evals if isinstance(e, dict) and e.get("is_correct") is False)
    return {"total": len(evals), "ok": ok, "ng": ng, "unknown": len(evals) - ok - ng}


def _student_info(user: user_model.Users, student: Optional[user_model.Students]) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "student_number": student.student_number if student else None,
        "department": student.department if student else None,
        "grade": student.grade if student else None,
        "class_number": student.class_number if student else None,
    }


@notes_router.get("/admin/notes", summary="学生のノート一覧(管理者)")
async def admin_list_notes(
    q: Optional[str] = Query(None, max_length=100, description="学生の名前・学籍番号・メール、ファイル名で検索"),
    user_id: Optional[int] = Query(None),
    limit: int = Query(20, ge=1, le=ADMIN_MAX_LIMIT),
    offset: int = Query(0, ge=0),
    admin: user_model.Users = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    conds = []
    if user_id is not None:
        conds.append(NoteRecord.user_id == user_id)
    if q and q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        conds.append(or_(
            user_model.Users.username.ilike(like, escape="\\"),
            user_model.Users.display_name.ilike(like, escape="\\"),
            user_model.Users.email.ilike(like, escape="\\"),
            user_model.Students.student_number.ilike(like, escape="\\"),
            NoteRecord.title.ilike(like, escape="\\"),
        ))

    base = (
        select(NoteRecord.id)
        .join(user_model.Users, user_model.Users.id == NoteRecord.user_id)
        .outerjoin(user_model.Students, user_model.Students.user_id == user_model.Users.id)
        .where(*conds)
    )
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()

    # 一覧では、重い本文(markdown・blocks)は読まない
    stmt = (
        select(
            NoteRecord.id, NoteRecord.document_id, NoteRecord.title, NoteRecord.created_at,
            NoteRecord.unit_tags, NoteRecord.error_tags, NoteRecord.problem_evaluations,
            user_model.Users, user_model.Students,
        )
        .join(user_model.Users, user_model.Users.id == NoteRecord.user_id)
        .outerjoin(user_model.Students, user_model.Students.user_id == user_model.Users.id)
        .where(*conds)
        .order_by(NoteRecord.created_at.desc(), NoteRecord.id.desc())
        .limit(limit).offset(offset)
    )
    rows = (await db.execute(stmt)).all()
    items = [
        {
            "id": r.id,
            "document_id": r.document_id,
            "title": r.title,
            "created_at": r.created_at,
            "unit_tags": r.unit_tags or [],
            "error_tags": r.error_tags or [],
            "summary": _summary(r.problem_evaluations),
            "student": _student_info(r.Users, r.Students),
        }
        for r in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def _get_record(db: AsyncSession, record_id: int):
    stmt = (
        select(NoteRecord, user_model.Users, user_model.Students)
        .join(user_model.Users, user_model.Users.id == NoteRecord.user_id)
        .outerjoin(user_model.Students, user_model.Students.user_id == user_model.Users.id)
        .where(NoteRecord.id == record_id)
    )
    row = (await db.execute(stmt)).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ノートが見つかりません")
    return row


@notes_router.get("/admin/notes/{record_id}", summary="学生のノート詳細(管理者)")
async def admin_get_note(
    record_id: int,
    admin: user_model.Users = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    record, user, student = await _get_record(db, record_id)
    # 他人の手書きを見るので、誰がどのノートを見たかを残す
    logger.info("管理者閲覧 admin_id=%s record_id=%s student_id=%s", admin.id, record.id, user.id)
    return {
        "id": record.id,
        "user_id": record.user_id,
        "document_id": record.document_id,
        "title": record.title,
        "unit": record.unit,
        "markdown": record.markdown,
        "feedback": record.feedback,
        "blocks": record.blocks,
        "side_blocks": record.side_blocks or [],
        "solution_evaluations": record.solution_evaluations,
        "problem_evaluations": record.problem_evaluations,
        "unit_tags": record.unit_tags or [],
        "error_tags": record.error_tags or [],
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "student": _student_info(user, student),
    }


@notes_router.get("/admin/notes/{record_id}/image", summary="ノート画像(管理者)")
async def admin_get_note_image(
    record_id: int,
    admin: user_model.Users = Depends(require_admin),
    ai_client: AIClient = Depends(get_ai_client),
    db: AsyncSession = Depends(get_db),
) -> Response:
    record, _user, _student = await _get_record(db, record_id)
    doc = record.document_id
    stored = record.image_url or ""
    if re.fullmatch(rf"/api/documents/{re.escape(doc)}/layout/pages/\d+/image", stored):
        path = stored
    else:
        path = f"/api/documents/{doc}/layout/pages/1/image"
    try:
        fetched = await ai_client.fetch_binary(path)
    except AIServerError as exc:
        logger.warning("ノート画像の取得に失敗(管理者): %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="AIサーバーとの通信に失敗しました。")
    if fetched is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="画像が見つかりません")
    return _image_response(*fetched)


@notes_router.get("/admin/notes/{record_id}/visuals/{filename}", summary="ノートの図(管理者)")
async def admin_get_note_visual(
    record_id: int,
    filename: str,
    admin: user_model.Users = Depends(require_admin),
    ai_client: AIClient = Depends(get_ai_client),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _safe_filename_or_400(filename)
    record, _user, _student = await _get_record(db, record_id)
    try:
        fetched = await ai_client.fetch_binary(_visual_path(record.document_id, filename))
    except AIServerError as exc:
        logger.warning("図の取得に失敗(管理者): %s", exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="AIサーバーとの通信に失敗しました。")
    if fetched is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="図が見つかりません")
    return _image_response(*fetched)