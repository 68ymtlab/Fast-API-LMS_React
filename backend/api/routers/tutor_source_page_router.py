"""AI チューターの出典 → LMS の教科書ページの対応。

チューターの出典（教科書の塊。/api/tutor/source の本文）は、LMS の教科書ページと同じ文章から作られている。
学習者が「教科書で見る」を押したとき、根拠の部分だけでなくページ全体と前後のページを読めるよう、
出典の文章がどのページに載っているかを、本文の一致（12 文字ずつの断片の一致率）で探して返す。

- 探す範囲は、学習者が登録しているコースの教科書ページだけ（course_id を渡すと、そのコースを優先する）
- 見つからない（LMS に載っていない章など）ときは found: false。画面は出典の部分だけを出す
"""
import re
import unicodedata
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.core.security import get_current_active_user
from api.db.session import get_db
from api.models.users_model import Users

tutor_source_page_router = APIRouter(tags=["AIチューター"])

_SHINGLE = 12
_STEP = 4
_MIN_SCORE = 0.35

_TEX_CMD = re.compile(r"\\[a-zA-Z]+")
_TAG = re.compile(r"<[^>]+>")
_IMG = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_DROP = re.compile(r"[\s$\\{}()（）,，、．.。*_#|`~\[\]:：;&]")


def normalize(t: str) -> str:
    """記号・TeX の命令・HTML タグ・空白を落として、文章の一致だけを比べられる形にする"""
    t = unicodedata.normalize("NFKC", t or "")
    t = t.replace("&emsp;", "").replace("&nbsp;", "")
    t = _IMG.sub("", t)
    t = _TAG.sub("", t)
    t = _TEX_CMD.sub("", t)
    return _DROP.sub("", t).lower()


def shingles(n: str) -> list[str]:
    if len(n) <= _SHINGLE:
        return [n] if len(n) >= 6 else []
    return [n[i : i + _SHINGLE] for i in range(0, len(n) - _SHINGLE + 1, _STEP)]


@tutor_source_page_router.get("/tutor/source-page", summary="出典の文章が載っている教科書ページ")
async def tutor_source_page(
    q: str = Query(..., min_length=6, max_length=4000, description="出典の本文（根拠の部分）"),
    course_id: Optional[int] = Query(default=None),
    current_user: Users = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db),
):
    sh = shingles(normalize(q))
    if not sh:
        return {"found": False}
    rows = (
        await db.execute(
            text(
                """
                -- 教科書ページは回（course_lessons）に付く（lesson-items/{id}/lesson-pages と同じ対応）。
                -- 同じ回に教科書の項目が複数あるときは、いちばん前の項目のページとして開く
                SELECT DISTINCT ON (lp.id)
                       cl.course_id, li.id AS lesson_item_id, li.title AS item_title,
                       lp.page_number, lp.title AS page_title, c.content_body,
                       (SELECT count(*) FROM lesson_pages p2
                          WHERE p2.lesson_id = lp.lesson_id AND p2.is_active) AS total_pages
                FROM course_enrollments ce
                JOIN course_lessons cl ON cl.course_id = ce.course_id
                JOIN lesson_items li ON li.lesson_id = cl.id AND li.is_active
                JOIN lesson_pages lp ON lp.lesson_id = cl.id AND lp.is_active
                JOIN contents c ON c.id = coalesce(lp.rendered_content_id, lp.raw_content_id)
                WHERE ce.user_id = :uid AND li.item_content_type = 'textbook'
                ORDER BY lp.id, li.display_order, li.id
                """
            ),
            {"uid": current_user.id},
        )
    ).mappings().all()

    best = None
    for r in rows:
        body = normalize(r["content_body"])
        score = sum(1 for s in sh if s in body) / len(sh)
        # 同じ点なら、いま開いているコースを優先する
        key = (round(score, 3), r["course_id"] == course_id, -r["lesson_item_id"])
        if best is None or key > best[0]:
            best = (key, score, r)
    if best is None or best[1] < _MIN_SCORE:
        return {"found": False}
    r = best[2]
    return {
        "found": True,
        "score": round(best[1], 3),
        "course_id": r["course_id"],
        "lesson_item_id": r["lesson_item_id"],
        "item_title": r["item_title"],
        "page_number": r["page_number"],
        "page_title": r["page_title"],
        "total_pages": r["total_pages"],
    }
