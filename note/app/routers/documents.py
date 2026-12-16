from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import unicodedata
import logging
logger = logging.getLogger(__name__)
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session

from .. import models, schemas
from ..dependencies import get_db
from ..services import documents as document_service
from ..storage import storage_manager

router = APIRouter(prefix="/documents", tags=["documents"])


def _load_layout(document) -> dict:
    """保存されている layout を読む。読めないときは HTTPException"""
    try:
        raw = storage_manager.load_document(document.stored_name)
    except FileNotFoundError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored layout not found")
    try:
        return json.loads(raw) if raw else {"version": 1, "pages": []}
    except json.JSONDecodeError:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Stored layout data is invalid")


def build_content_disposition(filename: str) -> str:
    base_name, ext = os.path.splitext(filename)
    normalized = unicodedata.normalize("NFKD", base_name).encode("ascii", "ignore").decode("ascii")
    sanitized = re.sub(r"[^A-Za-z0-9._-]", "_", normalized).strip("._-")
    if not sanitized:
        sanitized = "document"
    safe_filename = f"{sanitized}{ext}"
    quoted = quote(filename)
    return f"attachment; filename=\"{safe_filename}\"; filename*=UTF-8''{quoted}"


@router.get("", response_model=list[schemas.DocumentSummary])
def list_documents(db: Session = Depends(get_db)) -> list[schemas.DocumentSummary]:
    documents = db.query(models.Document).order_by(models.Document.updated_at.desc()).all()
    return [schemas.DocumentSummary.model_validate(doc) for doc in documents]


@router.get("/{document_id}", response_model=schemas.DocumentDetail)
def get_document(document_id: str, db: Session = Depends(get_db)) -> schemas.DocumentDetail:
    document = document_service.ensure_document(db, document_id)
    return document_service.document_to_detail(document)


@router.put("/{document_id}", response_model=schemas.DocumentDetail)
def update_document(document_id: str, payload: schemas.UpdateDocumentRequest, db: Session = Depends(get_db)) -> schemas.DocumentDetail:
    document = document_service.ensure_document(db, document_id)

    if payload.title:
        document.title = payload.title
    document.updated_at = datetime.utcnow()

    if document.format == "layout":
        if payload.layout is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Layout payload is required")
        # 読む → 直す → 書く を、文書ごとのロックの中で行う(同時の保存で、片方の変更が消えないように)
        with storage_manager.document_lock(document.id):
            stored_layout = _load_layout(document)
            payload_pages = {page.index: page for page in payload.layout.pages}
            updated_pages: list[dict] = []
            for page in stored_layout.get("pages", []):
                index = page.get("index")
                if index in payload_pages:
                    page["text"] = payload_pages[index].text
                updated_pages.append(page)
            stored_layout["pages"] = updated_pages
            stored_layout["version"] = payload.layout.version
            serialized = json.dumps(stored_layout, ensure_ascii=False)
            path = storage_manager.save_document(document.id, document.format, serialized)
        document.stored_name = path.name
        return document_service.document_to_detail(document, content=serialized)

    if payload.content is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Content is required")

    with storage_manager.document_lock(document.id):
        path = storage_manager.save_document(document.id, document.format, payload.content)
    document.stored_name = path.name

    return document_service.document_to_detail(document, content=payload.content)


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def delete_document(document_id: str, db: Session = Depends(get_db)) -> Response:
    document = document_service.ensure_document(db, document_id)

    document_service.delete_document_files(document)
    db.delete(document)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{document_id}/download")
def download_document(document_id: str, db: Session = Depends(get_db)) -> FileResponse:
    document = document_service.ensure_document(db, document_id)

    if document.format == "layout":
        raw = storage_manager.load_document(document.stored_name)
        try:
            layout = json.loads(raw) if raw else {}
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Stored layout data is invalid") from exc

        pages = layout.get("pages", [])
        if not pages:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Layout document has no pages")

        buffer = io.BytesIO()
        pdf_canvas: canvas.Canvas | None = None

        for idx, page in enumerate(pages):
            image_info = page.get("image", {})
            file_name = image_info.get("file")
            if not file_name:
                continue
            image_path = storage_manager.layout_image_path(file_name)
            if not image_path.exists():
                continue

            width = float(image_info.get("width") or 595)
            height = float(image_info.get("height") or 842)

            if pdf_canvas is None:
                pdf_canvas = canvas.Canvas(buffer, pagesize=(width, height))
            else:
                pdf_canvas.setPageSize((width, height))

            with image_path.open("rb") as handle:
                pdf_canvas.drawImage(ImageReader(handle), 0, 0, width=width, height=height)

            try:
                pdf_canvas.saveState()
                pdf_canvas.setFillAlpha(0.82)
                pdf_canvas.setFillColorRGB(1, 1, 1)
                pdf_canvas.rect(0, 0, width, height, stroke=0, fill=1)
                pdf_canvas.restoreState()
            except AttributeError:
                pass

            margin = max(36.0, min(width, height) * 0.06)
            box_width = max(120.0, width - margin * 2)
            box_height = max(120.0, height - margin * 2)

            pdf_canvas.saveState()
            pdf_canvas.setFillColorRGB(1, 1, 1)
            pdf_canvas.rect(margin, margin, box_width, box_height, stroke=0, fill=1)
            pdf_canvas.restoreState()

            text_content = page.get("text", "")
            if text_content.strip():
                text_left = margin + 18
                text_top = height - margin - 36
                text_obj = pdf_canvas.beginText(text_left, text_top)
                text_obj.setFont("Helvetica", 12)
                text_obj.setLeading(18)
                available_width = max(120.0, box_width - 36)
                for raw_line in text_content.splitlines():
                    if not raw_line.strip():
                        text_obj.textLine("")
                        continue
                    for wrapped in simpleSplit(raw_line, "Helvetica", 11, available_width):
                        text_obj.textLine(wrapped)
                pdf_canvas.drawText(text_obj)

            if idx < len(pages) - 1:
                pdf_canvas.showPage()

        if pdf_canvas is None:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to render layout PDF")

        pdf_canvas.save()
        buffer.seek(0)

        filename = f"{document.title}.pdf"
        headers = {
            "Content-Disposition": build_content_disposition(filename),
        }
        return StreamingResponse(buffer, media_type="application/pdf", headers=headers)

    path = storage_manager.documents_dir / document.stored_name
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Stored document missing")

    media_type = (
        "text/markdown"
        if document.format == "markdown"
        else mimetypes.types_map.get(".tex", "application/x-tex")
    )
    filename = document.title
    suffix = ".md" if document.format == "markdown" else ".tex"
    return FileResponse(path, media_type=media_type, filename=f"{filename}{suffix}")


@router.get("/{document_id}/original")
def download_document_original(document_id: str, preview: bool = Query(False), db: Session = Depends(get_db)) -> FileResponse:
    document = document_service.ensure_document(db, document_id)
    if not document.source_stored_name or not document.source_original_name:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Original file not stored")

    path = storage_manager.documents_dir / document.source_stored_name
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Stored original file missing")

    media_type = document.source_mime_type or mimetypes.guess_type(document.source_original_name)[0] or "application/octet-stream"
    safe_name = Path(document.source_original_name).name
    response = FileResponse(path, media_type=media_type, filename=safe_name)
    if preview:
        disposition = response.headers.get("Content-Disposition")
        if disposition:
            response.headers["Content-Disposition"] = disposition.replace("attachment", "inline", 1)
    return response


@router.get("/{document_id}/layout/pages/{page_index}/image")
def get_layout_page_image(document_id: str, page_index: int, db: Session = Depends(get_db)) -> FileResponse:
    document = document_service.ensure_document(db, document_id)
    if document.format != "layout":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Layout not available for this document")

    raw = storage_manager.load_document(document.stored_name)
    try:
        layout = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Stored layout data is invalid") from exc

    target_page = None
    for page in layout.get("pages", []):
        if page.get("index") == page_index:
            target_page = page
            break

    if not target_page:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Requested page image not found")

    image_info = target_page.get("image", {})
    file_name = image_info.get("file")
    if not file_name:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not stored")

    path = storage_manager.layout_image_path(file_name)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Stored image missing")

    return FileResponse(path, media_type="image/png", filename=f"{document.title}_page{page_index}.png")


@router.patch(
    "/{document_id}/blocks",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    response_model=None,
)
def update_document_blocks(document_id: str, payload: dict, db: Session = Depends(get_db)) -> None:
    document = document_service.ensure_document(db, document_id)
    # 型を確かめて、決まった形に揃える(text が null・list でないなどは 422)。長すぎる行は、保存もしない
    blocks = document_service.validate_blocks(payload.get("blocks", []))
    # 読む → 直す → 書く を、文書ごとのロックの中で行う(別タブの保存・再評価の書き戻しと重ならないように)
    with storage_manager.document_lock(document.id):
        stored_layout = _load_layout(document)
        page = document_service.pick_page(stored_layout, payload.get("page_index"))
        if page is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
        # 元の読み取り結果と編集の記録を残したうえで、このページのブロックだけを更新する
        document_service.record_block_edit(page, blocks)
        serialized = json.dumps(stored_layout, ensure_ascii=False)
        storage_manager.save_document(document.id, document.format, serialized)
    document.updated_at = datetime.utcnow()
    db.add(document)
    db.commit()


@router.post(
    "/{document_id}/re-evaluate",
    status_code=status.HTTP_200_OK,
)
def re_evaluate_document(
    document_id: str,
    payload: dict,
    db: Session = Depends(get_db),
) -> dict:
    """編集後のブロックを、アップロード時と同じ採点の処理でもう一度採点し、結果を保存する。"""
    from ..config import settings
    from ..ollama_client import get_ollama_client

    document = document_service.ensure_document(db, document_id)
    with storage_manager.document_lock(document.id):
        page = document_service.pick_page(_load_layout(document), payload.get("page_index"))
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
    # 採点の開始時のブロック。採点(数十秒)はロックの外で行い、書き戻すときに、この間に保存がなかったか確かめる
    blocks_at_start = json.dumps(page.get("blocks", []), ensure_ascii=False, sort_keys=True)

    blocks = document_service.validate_blocks(payload.get("blocks", []))
    logger.info("re-evaluate: ブロック %d件", len(blocks))

    ollama = get_ollama_client(base_url=settings.ollama_base_url, model=settings.ollama_feedback_model)
    previous_units = list(page.get("unit_tags", []))

    result = document_service.evaluate_blocks(blocks, ollama, previous_units)
    solution_evaluations = result["solution_evaluations"]
    problem_evaluations = result["problem_evaluations"]

    feedback_context, markdown = document_service.note_texts(blocks)
    feedback = document_service.make_feedback(
        blocks, solution_evaluations, problem_evaluations, feedback_context, ollama)
    tags = document_service.classify_after_eval(
        feedback_context, problem_evaluations, result["unit_assignments"], previous_units, previous_units, ollama)

    # 結果を保存する(画面を読み込み直しても、再評価の結果が残る)。
    # 開始時に読んだ layout ではなく、今の layout を読み直して書き戻す(採点中に行われた保存を消さないため)
    with storage_manager.document_lock(document.id):
        stored_layout = _load_layout(document)
        page = document_service.pick_page(stored_layout, payload.get("page_index"))
        if page is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
        if json.dumps(page.get("blocks", []), ensure_ascii=False, sort_keys=True) != blocks_at_start:
            # 採点中に、別のタブなどからノートが保存された。古い内容の採点結果で上書きしない
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="採点中にノートが変更されました。もう一度、再評価してください。",
            )
        document_service.record_block_edit(page, blocks)
        page["solution_evaluations"] = solution_evaluations
        page["problem_evaluations"] = problem_evaluations
        page["feedback"] = feedback
        page["feedback_context"] = feedback_context
        if markdown:
            page["markdown"] = markdown
        page["unit_tags"] = tags.get("unit_tags", previous_units)
        page["error_tags"] = tags.get("error_tags", [])
        page["last_reevaluated_at"] = datetime.utcnow().isoformat() + "Z"
        serialized = json.dumps(stored_layout, ensure_ascii=False)
        storage_manager.save_document(document.id, document.format, serialized)
    document.updated_at = datetime.utcnow()
    db.add(document)
    db.commit()

    return {
        "solution_evaluations": solution_evaluations,
        "problem_evaluations": problem_evaluations,
        "feedback": feedback,
        "unit_tags": page["unit_tags"],
        "error_tags": page["error_tags"],
    }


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