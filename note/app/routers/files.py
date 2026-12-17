from __future__ import annotations

import io
import mimetypes
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import json

import httpx

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import settings
from ..dependencies import get_db
from ..qwen_client import ImageRejected, QwenClientError, check_image, get_qwen_client, _log_timing  # _log_timing: 計時ログ(grep TIMING)
from ..services import documents as document_service
from ..storage import storage_manager
from ..services.layout_parser import parse_layout
import logging
from ..ollama_client import get_ollama_client, OllamaClientError
from ..services.grouping import build_paired_solutions, build_problem_groups, build_segments
from ..services.rule_verify import (
    verify_problem as rule_verify_problem,
    verify_steps as rule_verify_steps,
    merge_steps,
    undecided_problem,
    build_incorrect_problems,
)
from ..services.reconcile import reconcile_by_index
from ..services.sanitize import sanitize_evaluations, sanitize_feedback
from ..services.tag_fixups import apply_tag_fixups
from ..services.deterministic_verify import verify_problems
from ..services.spec_llm import resolve_problem, make_llm_caller

logger = logging.getLogger(__name__)


def _crop_visual_blocks(
    side_blocks: list[dict],
    source_image_path: Path,
    doc_id: str,
    image_width: int,
    image_height: int,
) -> list[dict]:
    """side_blocksのvisualsタグブロックを元画像からクロップして保存し、
    visual_fileキーを付与して返す。重複座標は統合する。"""
    try:
        # 切り抜きの座標は、向きを直した画像(VLM に渡したもの)の上の座標なので、元画像も向きを直してから切る
        source_img = ImageOps.exif_transpose(Image.open(source_image_path)).convert("RGB")
        src_w, src_h = source_img.size
        scale_x = src_w / image_width
        scale_y = src_h / image_height
    except Exception as exc:
        logger.warning("クロップ元画像の読み込みに失敗しました: %s", exc)
        return side_blocks

    seen_boxes: set[tuple] = set()
    visual_index = 0
    result = []
    for block in side_blocks:
        if block["tag"] != "visuals":
            result.append(block)
            continue
        box = block.get("box")
        if not box:
            result.append(block)
            continue
        ymin, xmin, ymax, xmax = box
        box_key = (ymin, xmin, ymax, xmax)
        if box_key in seen_boxes:
            logger.warning("重複するvisuals座標をスキップ: %s", box_key)
            continue
        seen_boxes.add(box_key)
        px_xmin = max(0, round(xmin * scale_x))
        px_ymin = max(0, round(ymin * scale_y))
        px_xmax = min(src_w, round(xmax * scale_x))
        px_ymax = min(src_h, round(ymax * scale_y))
        if px_xmax <= px_xmin or px_ymax <= px_ymin:
            logger.warning("不正なクロップ領域をスキップ: %s", box_key)
            result.append(block)
            continue
        cropped = source_img.crop((px_xmin, px_ymin, px_xmax, px_ymax))
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        crop_path = storage_manager.save_visual_crop(doc_id, visual_index, buf.getvalue())
        visual_index += 1
        result.append({**block, "visual_file": crop_path.name})
    return result


router = APIRouter(prefix="/files", tags=["files"])


def _vlm_base_url(model_id: str) -> str:
    """local_qwen.LocalQwenClient と同じ決め方で、そのモデルの vLLM の接続先を返す"""
    if model_id in getattr(settings, "deepseek_available_models", []):
        url = settings.deepseek_model_endpoints.get(model_id, settings.deepseek_base_url or settings.vllm_base_url)
    elif model_id in getattr(settings, "chandra_available_models", []):
        url = settings.chandra_model_endpoints.get(model_id, settings.chandra_base_url or settings.vllm_base_url)
    else:
        url = settings.vllm_model_endpoints.get(model_id, settings.vllm_base_url)
    return (url or "").strip().rstrip("/")


def _reachable(url: str) -> bool:
    try:
        return httpx.get(url, timeout=3.0).status_code == 200
    except httpx.HTTPError:
        return False


# LMS が、アップロードを受け付ける前・処理を始める前に呼ぶ。
# 5分待ってから失敗するのを防ぐため、3秒で答える。
#  - VLM(vLLM): 常時動いている前提。届くかを見る(このコンテナからは、起動・停止をしない)
#  - Ollama: 常時動いている前提。届くかを見る
# /{upload_id} より前に置く(同じ形のパスに吸い込まれないように)。
@router.get("/ai-health")
def ai_health() -> dict:
    model_id = settings.qwen_local_model
    base = _vlm_base_url(model_id)
    vlm_running = bool(base) and _reachable(f"{base}/v1/models")
    vlm_ok = vlm_running
    ollama_ok = _reachable(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
    if not (vlm_ok and ollama_ok):
        logger.warning("AIの状態確認: vlm=%s ollama=%s model=%s", vlm_ok, ollama_ok, model_id)
    return {
        "ok": vlm_ok and ollama_ok,
        "vlm": vlm_ok,
        "vlm_running": vlm_running,   # vlm と同じ値(以前の画面・LMSが読むため、残してある)
        "ollama": ollama_ok,
    }


@router.get("", response_model=list[schemas.UploadDetail])
def list_files(db: Session = Depends(get_db)) -> list[schemas.UploadDetail]:
    uploads = (
        db.query(models.Upload)
        .filter(models.Upload.mime_type != "application/x-archived")
        .order_by(models.Upload.created_at.desc())
        .all()
    )
    return [schemas.UploadDetail.model_validate(upload) for upload in uploads]


@router.post("", response_model=schemas.UploadDetail, status_code=status.HTTP_201_CREATED)
# async にしない。同期の DB(SQLite)を使うので、async だとイベントループの上で commit どうしが待ち合い、
# 同時のアップロードで「database is locked」になって、/health まで止まる。def ならスレッドで動く
def upload_file(file: UploadFile = File(...), db: Session = Depends(get_db)) -> schemas.UploadDetail:
    if not file.filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing filename")
    if settings.allowed_mime_types and file.content_type not in settings.allowed_mime_types:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported file type")

    file.file.seek(0, os.SEEK_END)
    size = file.file.tell()
    file.file.seek(0)

    upload_id = str(uuid4())
    stored_path = storage_manager.save_upload(upload_id, file)

    # 中身で形式と大きさを確かめる。拡張子は、確かめた形式から決め直す
    # (ファイル名が .pdf などでも、画像として扱う。受け付けないものは保存せずに断る)
    try:
        ext = check_image(stored_path)
    except ImageRejected as exc:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc))
    stem = (Path(file.filename).stem or "note")[:100]
    original_name = f"{stem}.{ext}"
    fixed_path = stored_path.with_name(f"{upload_id}_upload.{ext}")
    stored_path.rename(fixed_path)
    stored_path = fixed_path

    upload = models.Upload(
        id=upload_id,
        original_name=original_name,
        stored_name=stored_path.name,
        mime_type=mimetypes.guess_type(original_name)[0] or "application/octet-stream",
        size=size,
        created_at=datetime.utcnow(),
    )
    db.add(upload)
    db.flush()
    db.refresh(upload)
    return schemas.UploadDetail.model_validate(upload)


@router.get("/{upload_id}")
def download_file(upload_id: str, preview: bool = Query(False), db: Session = Depends(get_db)) -> FileResponse:
    upload = db.get(models.Upload, upload_id)
    if not upload:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    path = storage_manager.get_upload_path(upload.stored_name)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Stored file missing")
    media_type = upload.mime_type or mimetypes.guess_type(upload.original_name)[0] or "application/octet-stream"
    safe_name = Path(upload.original_name).name
    response = FileResponse(path, media_type=media_type, filename=safe_name)
    if preview:
        disposition = response.headers.get("Content-Disposition")
        if disposition:
            response.headers["Content-Disposition"] = disposition.replace("attachment", "inline", 1)
    return response


@router.delete(
    "/{upload_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_file(upload_id: str, cascade: bool = False, db: Session = Depends(get_db)) -> Response:
    """アップロードを消す。文書が残っていれば、消さずに「保管扱い」にする。
    cascade=true なら、そのアップロードから作られた文書も、まとめて消す(LMS が、どの記録からも
    使われていないと分かっているときに付ける。取り消し・列に入れられなかったときなど)"""
    upload = db.get(models.Upload, upload_id)
    if not upload:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")

    if cascade:
        # 変換中は消さない(LMS は、あとでやり直す)。消している間に、変換が始まらないようにする
        with _DIGITALIZE_GUARD:
            if upload_id in _DIGITALIZING:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="このノートは変換中です")
            for document in list(upload.documents):
                document_service.delete_document_files(document)
                db.delete(document)
            if upload.stored_name:
                storage_manager.delete_upload(upload.stored_name)
            db.delete(upload)
            db.flush()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    if upload.mime_type == "application/x-archived":
        if upload.stored_name:
            storage_manager.delete_upload(upload.stored_name)
            upload.stored_name = ""
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    if upload.documents:
        upload.mime_type = "application/x-archived"
        db.add(upload)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    storage_manager.delete_upload(upload.stored_name)
    db.delete(upload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# 変換は1件ずつ(採点の専用枠も1つ)。upload ごとに「処理中か」を覚えておき、同じ依頼が重なっても二重に処理しない。
# (note は1プロセスで動くので、メモリ上の記録でよい)
_DIGITALIZE_GUARD = threading.Lock()
_DIGITALIZING: set[str] = set()


@router.post("/{upload_id}/digitalize", response_model=list[schemas.DocumentDetail])
def digitalize_file(upload_id: str, payload: schemas.DigitalizeRequest, db: Session = Depends(get_db)) -> list[schemas.DocumentDetail]:
    """変換の入口。同じノート(upload)について、何度呼ばれても同じ結果になるようにする(冪等)。
    - すでに変換済み → 作ってある文書を、そのまま返す(LMS が待つのをやめたあとに、やり直したときなど)
    - いま変換中 → 409(LMS は、あとでやり直す)
    - 別のノートを変換中 → 429(LMS は、あとでやり直す)"""
    if not db.get(models.Upload, upload_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    with _DIGITALIZE_GUARD:
        if upload_id in _DIGITALIZING:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="このノートは変換中です")
        done = (
            db.query(models.Document)
            .filter(models.Document.upload_id == upload_id)
            .order_by(models.Document.created_at)
            .all()
        )
        if done:
            logger.info("digitalize: 変換済みのため、同じ結果を返します upload=%s", upload_id[:8])
            return [document_service.document_to_detail(d) for d in done]
        if _DIGITALIZING:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="別のノートを変換中です")
        _DIGITALIZING.add(upload_id)
    created: list[str] = []
    try:
        return _digitalize(upload_id, payload, db, created)
    except BaseException:
        # 途中で失敗したら、この変換で作ったファイル(ページの画像・切り抜き・元画像・JSON)を消す
        # (DB の行は作られないので、残すと、どこからも使われないファイルになる)
        for doc_id in created:
            for path in storage_manager.documents_dir.glob(f"{doc_id}*"):
                try:
                    path.unlink()
                except OSError:
                    pass
        raise
    finally:
        with _DIGITALIZE_GUARD:
            _DIGITALIZING.discard(upload_id)


def _valid_classification(value, n_blocks: int) -> list[dict]:
    """LLM のブロック分類の結果を確かめる。dict で、index が 0〜n_blocks-1 の整数、tag が文字列のものだけを残す
    (index が無い・dict 以外などが混ざると、tag_fixups.py と layout_parser.py で 500 になるため)。
    ほかの欄は、文字列のものだけ残す。残らなければ空(= 分類に失敗、として扱われる)"""
    if not isinstance(value, list):
        return []
    out: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        idx, tag = item.get("index"), item.get("tag")
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < n_blocks:
            continue
        if not isinstance(tag, str) or not tag.strip():
            continue
        clean = {k: v for k, v in item.items() if isinstance(k, str) and isinstance(v, str)}
        clean["index"] = idx
        out.append(clean)
    return out


def _digitalize(upload_id: str, payload: schemas.DigitalizeRequest, db: Session,
                created: list[str]) -> list[schemas.DocumentDetail]:
    t_req = time.monotonic()
    _log_timing("req_start", upload=upload_id[:8])
    upload = db.get(models.Upload, upload_id)
    if not upload:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")

    file_path = storage_manager.get_upload_path(upload.stored_name)
    if not file_path.exists():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Stored file missing")

    model_id = payload.model or settings.qwen_local_model
    if model_id not in settings.available_models:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported model_id",
        )

    qwen = get_qwen_client()
    try:
        result = qwen.digitalize(file_path, payload.target_format, model_id=model_id)
    except QwenClientError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))

    pages = result.pages
    if not pages:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Digitalization produced no content")

    base_title = payload.title or Path(upload.original_name).stem
    results: list[schemas.DocumentDetail] = []
    document_ids: list[str] = []
    document_titles: list[str] = []

    t_vlm_done = time.monotonic()  # ここまでが前処理+VLM(qwen_* のログと対応)
    for index, page in enumerate(pages, start=1):
        t_page = time.monotonic()
        content = page.content
        document_id = str(uuid4())
        created.append(document_id)
        title = base_title if len(pages) == 1 else f"{base_title} (Page {index})"
        document = models.Document(
            id=document_id,
            upload_id=upload.id,
            title=title,
            format=payload.target_format,
            stored_name="",
            source_stored_name=None,
            source_original_name=None,
            source_mime_type=None,
            source_size=None,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )

        if payload.target_format == "layout":
            if not page.image:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Layout data missing page image")
            image_path = storage_manager.save_layout_image(document_id, index, page.image.data)

            ollama = get_ollama_client(
                base_url=settings.ollama_base_url,
                model=settings.ollama_feedback_model,
            )

            import re as _re
            raw_pattern = _re.compile(
                r'<ref>(.*?)</ref>\s*<box>\s*\(?\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)?\s*>?\s*</box>',
                _re.DOTALL,
            )
            raw_blocks = []
            for i, m in enumerate(raw_pattern.finditer(content)):
                raw_blocks.append({
                    "index": i,
                    "text": m.group(1).strip(),
                })

            classified_blocks = []
            t_cls = time.monotonic()
            cls_attempts = 0
            if raw_blocks:
                for _attempt in range(2):
                    cls_attempts += 1
                    try:
                        classified_blocks = _valid_classification(ollama.classify_blocks(raw_blocks), len(raw_blocks))
                        logger.info("タグ分類結果: %d ブロック", len(classified_blocks or []))   # 中身(学生の文字)はログに出さない
                        if classified_blocks:
                            break
                    except Exception as exc:
                        logger.warning("タグ分類に失敗しました(試行%d): %s", _attempt + 1, exc)

            _log_timing("req_classify_blocks", seconds=time.monotonic() - t_cls, blocks=len(raw_blocks),
                        attempts=cls_attempts, ok=bool(classified_blocks))
            # 分類の誤りを、決まった規則で直す(tag_fixups.py)。
            #  - 「λ = 1,3」のような、前の問題の結論の行が、別の問題(qa_pair)にされていたら、解答の行に直す
            #  - 公式・定義の書き留め(ページに1〜2行だけの qa_pair)は、メモに直す
            if classified_blocks:
                classified_blocks = apply_tag_fixups(raw_blocks, classified_blocks)
            t_parse = time.monotonic()
            parsed = parse_layout(
                content,
                classified_blocks=classified_blocks if classified_blocks else None,
                image_width=page.image.width,
                image_height=page.image.height,
            )
            _log_timing("req_parse_layout", seconds=time.monotonic() - t_parse)

            # フィードバック生成の条件判定
            has_solution = len(parsed.solution) > 0
            has_qa_pair = len(parsed.qa_pair) > 0
            has_gradable = (
                len(parsed.main_question) > 0
                or len(parsed.sub_question) > 0
                or len(parsed.qa_pair) > 0
                or len(parsed.question) > 0
            ) and (has_solution or has_qa_pair)
            logger.warning(
                "=== DEBUG === has_gradable: %s, has_solution: %s (%d件), has_qa_pair: %s (%d件), "
                "main_question: %d件, sub_question: %d件, qa_pair: %d件, question: %d件",
                has_gradable, has_solution, len(parsed.solution), has_qa_pair, len(parsed.qa_pair),
                len(parsed.main_question), len(parsed.sub_question),
                len(parsed.qa_pair), len(parsed.question),
            )

            # 採点結果を使わない全体フィードバック(「全問正解」前提)。
            # 使うのは、採点を飛ばすノートと、採点しても問題ごとの結果が空だったときだけ。
            # 通常の採点では後で make_feedback が作るので、必要になった場所でだけ呼ぶ。
            def _generate_initial_feedback() -> str | None:
                t_fb0 = time.monotonic()
                try:
                    if not raw_blocks:
                        raise OllamaClientError('読み取れたブロックがありません')
                    feedback_result = ollama.generate_feedback(
                        feedback_context=parsed.to_feedback_context(),
                        is_all_correct=True,
                        incorrect_problems=[],
                    )
                    fb = sanitize_feedback(feedback_result.feedback)
                except OllamaClientError as exc:
                    logger.warning("フィードバック生成に失敗しました: %s", exc)
                    fb = None
                _log_timing("req_feedback_initial", seconds=time.monotonic() - t_fb0)
                return fb

            feedback = None
            feedback_made_after_eval = False

            read_error = None
            if not raw_blocks:
                read_error = "ノートの文字を読み取れませんでした。画像が不鮮明、または未対応のレイアウトの可能性があります。撮り直して再度アップロードしてください。（採点は行っていません）"
            elif not classified_blocks:
                read_error = "ノートの内容の整理に失敗したため、採点できませんでした。時間をおいて再度アップロードしてください。（採点は行っていません）"
            if read_error:
                logger.warning("読み取り失敗: %s", read_error)
                feedback = read_error

            # solutionもqa_pairもない場合は採点工程をスキップ
            if not has_solution and not has_qa_pair:
                logger.warning("solutionブロックなし → 採点工程をスキップ")
                if not read_error:
                    feedback = _generate_initial_feedback()
                solution_evaluations = []
                problem_evaluations = []
                tags_result = {"unit_tags": [], "error_tags": []}
                try:
                    available_unit_tags = payload.available_unit_tags or []
                    if available_unit_tags and not read_error:
                        res = ollama.classify_tags(
                            feedback_context=parsed.to_feedback_context(),
                            problem_evaluations=[],
                            available_unit_tags=available_unit_tags,
                        )
                        # 採点したときと同じく、型と中身(決められた一覧にあるか)を確かめてから使う
                        res = res if isinstance(res, dict) else {}
                        tags_result = {
                            "unit_tags": document_service._clean_tags(res.get("unit_tags"), available_unit_tags),
                            "error_tags": document_service._clean_tags(res.get("error_tags"), getattr(ollama, "ERROR_TAGS", None)),
                        }
                        logger.info("タグ分類結果（採点スキップ）を取得しました")   # 中身はログに出さない
                except Exception as exc:
                    logger.warning("タグ分類に失敗しました: %s", exc)

                source_path = storage_manager.save_document_source(document_id, file_path, upload.original_name)
                cropped_side_blocks = _crop_visual_blocks(
                    side_blocks=[
                        {"tag": b.tag, "text": b.text, "box": list(b.box) if b.box else None}
                        for b in parsed.side_blocks()
                    ],
                    source_image_path=source_path,
                    doc_id=document_id,
                    image_width=page.image.width,
                    image_height=page.image.height,
                )

                layout_payload = {
                    "version": 1,
                    "pages": [
                        {
                            "index": index,
                            "text": content,
                            "markdown": parsed.to_markdown(),
                            "feedback_context": parsed.to_feedback_context(),
                            "feedback": feedback,
                            "solution_evaluations": [],
                            "problem_evaluations": [],
                            "unit_tags": tags_result.get("unit_tags", []),
                            "error_tags": tags_result.get("error_tags", []),
                            "blocks": [
                                {
                                    "tag": b.tag,
                                    "text": b.text,
                                    "box": list(b.box) if b.box else None,
                                }
                                for b in parsed.main_blocks()
                            ],
                            "side_blocks": cropped_side_blocks,
                            "image": {
                                "file": image_path.name,
                                "width": page.image.width,
                                "height": page.image.height,
                            },
                        }
                    ],
                }
                content_to_store = json.dumps(layout_payload, ensure_ascii=False)
                storage_path = storage_manager.save_document(document_id, document.format, content_to_store)
                document.stored_name = storage_path.name
                document.source_stored_name = source_path.name
                document.source_original_name = upload.original_name
                document.source_mime_type = upload.mime_type
                document.source_size = source_path.stat().st_size
                db.add(document)
                db.flush()
                db.refresh(document)
                results.append(document_service.document_to_detail(document, content=content_to_store))
                document_ids.append(document.id)
                document_titles.append(document.title)
                _log_timing("req_page_total", page=index, graded=False, seconds=time.monotonic() - t_page)
                continue  # 次のページへ

            # 採点(ステップ・問題)。再評価と同じ共通処理を使う
            available_unit_tags = payload.available_unit_tags or []
            blocks_for_eval = [
                {"tag": b.tag, "text": b.text} for b in parsed.main_blocks()
            ]
            solution_evaluations = []
            problem_evaluations = []
            unit_assignments: dict[int, str] = {}
            if has_gradable:
                t_ev = time.monotonic()
                graded = document_service.evaluate_blocks(blocks_for_eval, ollama, available_unit_tags, reserved=True)
                solution_evaluations = graded["solution_evaluations"]
                problem_evaluations = graded["problem_evaluations"]
                unit_assignments = graded["unit_assignments"]
                # 内訳は rule:*(SymPy)と ollama:*(AI)のログを、同じ thread で見る
                _log_timing("req_evaluate_blocks", seconds=time.monotonic() - t_ev,
                            steps=len(solution_evaluations), problems=len(problem_evaluations))

            # 採点結果を使ってフィードバックを再生成(判定不能が残るときはほめない)
            if (has_solution or has_qa_pair) and problem_evaluations:
                t_mf = time.monotonic()
                feedback = document_service.make_feedback(
                    blocks_for_eval, solution_evaluations, problem_evaluations,
                    parsed.to_feedback_context(), ollama,
                )
                _log_timing("req_make_feedback", seconds=time.monotonic() - t_mf)
                feedback_made_after_eval = True

            # 採点後のフィードバックを作らなかった(問題ごとの結果が空など)ときは、ここで作る
            if not feedback_made_after_eval and not read_error:
                feedback = _generate_initial_feedback()

            # タグ分類: 単元タグは問題ごとの判定を集約し、ミスタグのみ追加で判定する
            t_ct = time.monotonic()
            tags_result = document_service.classify_after_eval(
                parsed.to_feedback_context(), problem_evaluations, unit_assignments,
                available_unit_tags, [], ollama,
            )
            _log_timing("req_classify_after_eval", seconds=time.monotonic() - t_ct)

            source_path = storage_manager.save_document_source(document_id, file_path, upload.original_name)
            cropped_side_blocks = _crop_visual_blocks(
                side_blocks=[
                    {"tag": b.tag, "text": b.text, "box": list(b.box) if b.box else None}
                    for b in parsed.side_blocks()
                ],
                source_image_path=source_path,
                doc_id=document_id,
                image_width=page.image.width,
                image_height=page.image.height,
            )

            layout_payload = {
                "version": 1,
                "pages": [
                    {
                        "index": index,
                        "text": content,
                        "markdown": parsed.to_markdown(),
                        "feedback_context": parsed.to_feedback_context(),
                        "feedback": feedback,
                        "solution_evaluations": solution_evaluations,
                        "problem_evaluations": problem_evaluations,
                        "unit_tags": tags_result.get("unit_tags", []),
                        "error_tags": tags_result.get("error_tags", []),
                        "blocks": [
                            {
                                "tag": b.tag,
                                "text": b.text,
                                "box": list(b.box) if b.box else None,
                            }
                            for b in parsed.main_blocks()
                        ],
                        "side_blocks": cropped_side_blocks,
                        "image": {
                            "file": image_path.name,
                            "width": page.image.width,
                            "height": page.image.height,
                        },
                    }
                ],
            }
            content_to_store = json.dumps(layout_payload, ensure_ascii=False)
        else:
            content_to_store = content

        storage_path = storage_manager.save_document(document_id, document.format, content_to_store)
        document.stored_name = storage_path.name

        source_path = storage_manager.save_document_source(document_id, file_path, upload.original_name)
        document.source_stored_name = source_path.name
        document.source_original_name = upload.original_name
        document.source_mime_type = upload.mime_type
        document.source_size = source_path.stat().st_size

        db.add(document)
        db.flush()
        db.refresh(document)

        results.append(document_service.document_to_detail(document, content=content_to_store))
        document_ids.append(document.id)
        document_titles.append(document.title)
        _log_timing("req_page_total", page=index, graded=True, seconds=time.monotonic() - t_page)

    try:
        storage_manager.append_log(
            "conversions.log",
            {
                "timestamp": datetime.utcnow().isoformat(timespec="milliseconds") + "Z",
                "upload_id": upload.id,
                "document_ids": document_ids,
                "titles": document_titles,
                "target_format": payload.target_format,
                "model_id": model_id,
                "page_count": len(pages),
                "generation_seconds": round(result.total_seconds, 4),
                "model_prepare_seconds": round(sum(page.model_prepare_seconds for page in pages), 4),
                "inference_seconds": round(sum(page.inference_seconds for page in pages), 4),
                "per_page": [
                    {
                        "index": idx,
                        "model_prepare_seconds": round(page.model_prepare_seconds, 4),
                        "inference_seconds": round(page.inference_seconds, 4),
                    }
                    for idx, page in enumerate(pages, start=1)
                ],
            },
        )
    except Exception:
        pass

    now = time.monotonic()
    _log_timing("req_total", all=now - t_req, until_vlm_done=t_vlm_done - t_req,
                after_vlm=now - t_vlm_done, pages=len(pages), upload=upload_id[:8])
    return results
@router.get("/{document_id}/visuals/{filename}")
def get_visual_crop(document_id: str, filename: str, db: Session = Depends(get_db)) -> FileResponse:
    document = document_service.ensure_document(db, document_id)
    if document.format != "layout":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Layout not available for this document")

    # ファイル名がこのdocument_idに属することを検証（パストラバーサル対策）
    if not filename.startswith(f"{document_id}_visual_"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid visual filename")

    path = storage_manager.documents_dir / filename
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Visual crop image not found")

    return FileResponse(path, media_type="image/png")