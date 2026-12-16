from __future__ import annotations

import json

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from .. import models, schemas
from ..storage import storage_manager


def ensure_document(db: Session, document_id: str) -> models.Document:
    document = db.get(models.Document, document_id)
    if not document:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


def build_source_file(document: models.Document) -> schemas.DocumentSourceFile | None:
    if not (
        document.source_stored_name
        and document.source_original_name
        and document.source_mime_type
        and document.source_size is not None
    ):
        return None
    return schemas.DocumentSourceFile(
        name=document.source_original_name,
        mime_type=document.source_mime_type,
        size=document.source_size,
        download_url=f"/api/documents/{document.id}/original",
    )


def document_to_detail(document: models.Document, *, content: str | None = None) -> schemas.DocumentDetail:
    resolved_content = content if content is not None else storage_manager.load_document(document.stored_name)
    layout_payload: schemas.LayoutDocument | None = None
    response_content = resolved_content

    if document.format == "layout":
        try:
            payload = json.loads(resolved_content) if resolved_content else {}
        except json.JSONDecodeError as exc:  # pragma: no cover - corrupted storage should surface clearly
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Stored layout data is invalid") from exc

        pages = []
        for page in payload.get("pages", []):
            index = page.get("index")
            if index is None:
                continue
            image_info = page.get("image", {})
            pages.append(
                schemas.LayoutPage(
                    index=index,
                    text=page.get("text", ""),
                    markdown=page.get("markdown", ""),
                    feedback=page.get("feedback"),
                    feedback_context=page.get("feedback_context", ""),
                    blocks=page.get("blocks", []),
                    side_blocks=page.get("side_blocks", []),
                    solution_evaluations=page.get("solution_evaluations", []),
                    problem_evaluations=page.get("problem_evaluations", []),
                    unit_tags=page.get("unit_tags", []),
                    error_tags=page.get("error_tags", []),
                    image=schemas.LayoutImage(
                        url=f"/api/documents/{document.id}/layout/pages/{index}/image",
                        width=image_info.get("width", 0),
                        height=image_info.get("height", 0),
                    ),
                )
            )

        layout_payload = schemas.LayoutDocument(
            version=payload.get("version", 1),
            pages=pages,
        )
        response_content = ""

    return schemas.DocumentDetail(
        id=document.id,
        upload_id=document.upload_id,
        title=document.title,
        format=document.format,  # type: ignore[arg-type]
        created_at=document.created_at,
        updated_at=document.updated_at,
        content=response_content,
        source_file=build_source_file(document),
        layout=layout_payload,
    )


def delete_document_files(document: models.Document) -> None:
    storage_manager.delete_document(document.stored_name)
    storage_manager.delete_document_source(document.source_stored_name)
    if document.format == "layout":
        storage_manager.delete_layout_assets(document.id)


# ============================================================================
# ノートの採点(ブロックの一覧 → ステップ判定・問題判定・フィードバック・タグ)
#  ・再評価(routers/documents.py)が使う。アップロード時(routers/files.py)と同じ考え方で採点する。
#  ・ルールと計算(SymPy)を先に使い、決められないものだけAIに回す。
# ============================================================================
import logging
import threading
import time
from datetime import datetime

logger = logging.getLogger(__name__)

# 計時ログ(grep TIMING)。ハンドラは qwen_client 側で設定済み(未設定なら何も出さない)
_tlog = logging.getLogger("notevlm.timing")


def _log_stage(stage: str, started: float, **fields) -> None:
    extra = " ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in fields.items())
    _tlog.info("[TIMING] stage=%s thread=%s seconds=%.2f %s",
               stage, threading.current_thread().name, time.monotonic() - started, extra)

# 同時に採点できる数。細工した入力で、サーバーのスレッドを使い切られないようにする
# (超えたときは、待たせずに 429 を返す。ai-health などの応答が止まらないようにするため)
MAX_CONCURRENT_EVALUATIONS = 4
_EVAL_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_EVALUATIONS)
# ノートの変換(処理待ちの列から、1件ずつ呼ばれる)専用の枠。再評価が枠を埋めても、変換は止まらないようにする
_DIGITALIZE_SLOTS = threading.BoundedSemaphore(1)
# 1回の採点で、重い計算(simplify・solveset など)に使ってよい時間の合計(秒)。
# 使い切ったあとの重い計算は、すぐ「判定不能」になるので、細工した入力でも、枠は、この時間のうちに空く
EVAL_COMPUTE_BUDGET_SECONDS = 30.0
# ヒント(×の行・問題へのAIの指摘)を作り始めてよいのは、採点を始めてからこの秒数まで。
# 過ぎたら、ヒントは作らず、固定の文のままにする(LLM の待ち時間で、採点が長引き続けないように)
EVAL_HINT_WALL_SECONDS = 180.0

# ノートの文字数の上限(1ブロック・合計)。採点の計算や正規表現の時間は、文字数とともに増えるので、
# 細工した長い行で止められないよう、受け付ける前に断る。backend(notes_router.py)も同じ値で確かめる
MAX_BLOCK_CHARS = 2000
MAX_TOTAL_CHARS = 30000

_eval_local = threading.local()     # 採点を始めた時刻(ヒントのスレッドに渡す)


def check_blocks_size(blocks) -> None:
    """ブロックの文字数を確かめる。長すぎれば 413"""
    total = 0
    for b in blocks or []:
        text = b.get("text") if isinstance(b, dict) else None
        n = len(text) if isinstance(text, str) else 0
        if n > MAX_BLOCK_CHARS:
            raise HTTPException(status_code=413,
                                detail=f"1つの行が長すぎます({MAX_BLOCK_CHARS}文字まで)。行を分けてください。")
        total += n
    if total > MAX_TOTAL_CHARS:
        raise HTTPException(status_code=413, detail=f"ノートが長すぎます(合計 {MAX_TOTAL_CHARS} 文字まで)。")


def _hint_allowed() -> bool:
    started = getattr(_eval_local, "started", None)
    return started is None or time.monotonic() - started < EVAL_HINT_WALL_SECONDS

GRADABLE_QUESTION_TAGS = ("main_question", "sub_question", "qa_pair", "question")


def is_gradable(blocks: list[dict]) -> bool:
    """採点できるノートか(問題のブロックがあり、解答か穴埋めのブロックがある)"""
    tags = {b.get("tag") for b in blocks}
    return bool(tags & set(GRADABLE_QUESTION_TAGS)) and bool(tags & {"solution", "qa_pair"})


def _grouping_blocks(blocks: list[dict]) -> list[dict]:
    return [{"tag": b.get("tag", ""), "text": b.get("text", "")} for b in blocks]


def _leaks_reference(hint: str, reference: str) -> bool:
    """ヒントの中に、正しい答えと「同じ値になる式」が書かれていないか(書き方が違っても見つける)"""
    import re

    from .math_check import latex_to_expr, same_value

    ref = latex_to_expr(reference)
    if ref is None:
        return False
    for run in re.findall(r"[0-9A-Za-z\\^_{}()+\-*/.\s]{5,}", hint):
        cand = latex_to_expr(run.strip())
        if cand is not None and same_value(cand, ref) is True:
            return True
    return False


def _add_wrong_answer_hints(problem_evaluations: list[dict], problem_groups: list[dict], ollama) -> None:
    """ルールで×と決まった問題のコメント(固定の文)を、学生の答えに合わせたヒントに置き換える。
    ○×は変えない。作れないとき・失敗したときは、固定の文のままにする。内部の欄 _spec は、ここで必ず取り除く。"""
    from concurrent.futures import ThreadPoolExecutor

    from .rule_verify import reference_answer

    by_idx = {pg["question_index"]: pg for pg in problem_groups}
    jobs = []
    for pe in problem_evaluations:
        spec = pe.pop("_spec", None)
        direct = pe.pop("_ref", None)          # 行列の別検証が持っている、正しい答え
        # ×のときだけ。一部正(定義域の書き忘れなど)は、その専用のコメントを残す
        if pe.get("is_correct") is not False or pe.get("is_complete") is False:
            continue
        pg = by_idx.get(pe.get("question_index"))
        steps = (pg or {}).get("solution_steps") or []
        if not steps:
            continue
        if direct:
            ref = direct
        elif spec and pe.get("verification_method") == "rule":
            ref = reference_answer(spec, steps)
        else:
            continue
        if ref:
            # 書いた答えと正しい答えの関係(2倍・符号が逆など)。分かれば、AIには正しい答えを見せない
            facts = []
            if spec and spec.get("task") == "integrate":
                try:   # 手がかりが作れなくても、採点は止めない
                    from . import integral_check as ic
                    written = ic.final_expression(steps)
                    facts = ic.answer_relation(written, ref) if written else []
                except Exception as exc:
                    logger.warning("答えの関係の計算に失敗: %s", exc)
                    facts = []
            jobs.append((pe, pg["question_text"], steps[-1], ref, facts))
    if not jobs:
        return
    if not _hint_allowed():
        logger.info("採点に時間がかかったため、問題へのヒントは作りません(固定の文のまま)")
        return
    t0 = time.monotonic()
    from .safe_expr import current_budget, inherit_budget
    budget = current_budget()       # ヒントのスレッドでも、同じ計算の予算を使う(_leaks_reference の計算など)

    def run(job):
        with inherit_budget(budget):
            return _run_answer_hint(job)

    def _run_answer_hint(job):
        pe, q, final, ref, facts = job
        # 関係(facts)が分かるときは、正しい答えを渡さない(書き写されにくくする)。
        # 正しい答えを書かないことはプロンプトで指示する。書いてしまった場合も、そのまま使う(記録だけ残す)
        shown_ref = None if facts else ref
        try:
            hint = ollama.make_wrong_answer_hint(q, final, shown_ref, facts=facts)
        except Exception as exc:  # ヒントが作れなくても採点は止めない
            logger.warning("ヒントの生成で例外: %s", exc)
            return None
        if hint and _leaks_reference(hint, ref):
            logger.info("ヒントに正しい答えと同じ式が含まれています(そのまま使います)。")
        return hint

    with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as ex:
        hints = list(ex.map(run, jobs))
    for (pe, *_), hint in zip(jobs, hints):
        if hint:
            pe["comment"] = hint
    _log_stage("eval:wrong_answer_hints", t0, problems=len(jobs), made=sum(1 for h in hints if h))


MAX_STEP_HINTS = 6   # 1枚のノートで、AIに指摘を書かせる×の行の数の上限(時間をかけすぎないため)


def _add_wrong_step_hints(solution_evaluations: list[dict], ollama) -> None:
    """ルールと計算で×と決まった行のコメント(固定の文)を、AIが書いた指摘に置き換える。
    ○×は変えない。作れないとき・失敗したときは、固定の文のままにする。内部の欄 _hint_ctx は、ここで必ず取り除く。"""
    from concurrent.futures import ThreadPoolExecutor

    jobs = []
    for se in solution_evaluations:
        ctx = se.pop("_hint_ctx", None)
        if ctx and se.get("is_correct") is False and len(jobs) < MAX_STEP_HINTS:
            jobs.append((se, ctx))
    if not jobs:
        return
    if not _hint_allowed():
        logger.info("採点に時間がかかったため、行への指摘は作りません(固定の文のまま)")
        return
    t0 = time.monotonic()
    from .safe_expr import current_budget, inherit_budget
    budget = current_budget()

    def run(job):
        with inherit_budget(budget):
            return _run_step_hint(job)

    def _run_step_hint(job):
        _, ctx = job
        try:
            return ollama.make_wrong_step_hint(ctx["question"], ctx["prev"], ctx["line"], ctx["facts"])
        except Exception as exc:  # 指摘が作れなくても採点は止めない
            logger.warning("行の指摘の生成で例外: %s", exc)
            return None

    with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as ex:
        hints = list(ex.map(run, jobs))
    for (se, _), hint in zip(jobs, hints):
        if hint:
            se["comment"] = hint
    _log_stage("eval:wrong_step_hints", t0, steps=len(jobs), made=sum(1 for h in hints if h))


def evaluate_blocks(blocks: list[dict], ollama, available_unit_tags: list[str] | None = None,
                    reserved: bool = False) -> dict:
    """採点の入口。同時実行の数と、計算に使える時間の合計を制限してから、_evaluate_blocks を呼ぶ。
    reserved=True は、ノートの変換から呼ぶときの専用の枠(再評価と枠を取り合わない)。
    返す前に、内部用の欄(「_」で始まるキー: _spec / _ref / _hint_ctx など)を、必ず取り除く。
    (取り除かずに返すと、note の保存・LMS の DB・学生への応答に、そのまま入ってしまう)"""
    from .safe_expr import clear_budget, start_budget
    check_blocks_size(blocks)
    slots = _DIGITALIZE_SLOTS if reserved else _EVAL_SLOTS
    if not slots.acquire(blocking=False):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="採点が混み合っています。しばらくしてから、もう一度お試しください。",
        )
    start_budget(EVAL_COMPUTE_BUDGET_SECONDS)
    _eval_local.started = time.monotonic()
    try:
        result = _evaluate_blocks(blocks, ollama, available_unit_tags)
    finally:
        clear_budget()
        _eval_local.started = None
        slots.release()
    for key in ("solution_evaluations", "problem_evaluations"):
        for ev in result.get(key) or []:
            if isinstance(ev, dict):
                for k in [k for k in ev if isinstance(k, str) and k.startswith("_")]:
                    ev.pop(k, None)
    return result


def _evaluate_blocks(blocks: list[dict], ollama, available_unit_tags: list[str] | None = None) -> dict:
    """ブロックの一覧を採点する。戻り値:
    {"solution_evaluations": [...], "problem_evaluations": [...], "unit_assignments": {問題番号: 単元}}"""
    from ..config import settings
    from ..ollama_client import OllamaClientError
    from .deterministic_verify import verify_problems
    from .grouping import build_paired_solutions, build_problem_groups, build_segments
    from .reconcile import reconcile_by_index
    from .rule_verify import merge_steps, undecided_problem, verify_steps as rule_verify_steps
    from .sanitize import sanitize_evaluations
    from .spec_llm import make_llm_caller, resolve_problem

    result = {"solution_evaluations": [], "problem_evaluations": [], "unit_assignments": {}}
    if not is_gradable(blocks):
        return result
    gblocks = _grouping_blocks(blocks)

    # ステップごとの判定(ルール → 決められないものだけAI)
    paired = build_paired_solutions(gblocks)
    rule_steps = rule_verify_steps(paired)
    # 「主張」「文章」の行は、直前の行からの変形ではないので、AI(直前の行と比べる)には回さない
    undecided = [p for p, r in zip(paired, rule_steps)
                 if r["is_correct"] is None and r.get("step_kind") not in ("claim", "text")]
    ai_steps: list[dict] = []
    if undecided:
        try:
            ai_steps = ollama.evaluate_solutions(solutions=undecided)
            ai_steps = reconcile_by_index(ai_steps, "block_index", [s["block_index"] for s in undecided])
            ai_steps = sanitize_evaluations(ai_steps)
        except OllamaClientError as exc:
            logger.warning("ステップ評価(AI)に失敗しました: %s", exc)
            ai_steps = []
    solution_evaluations = merge_steps(paired, rule_steps, ai_steps)

    # 問題ごとの判定(単元判定 → 決定的検証 → 仕様書+ルール → 残りはAI)
    problem_groups = build_problem_groups(gblocks)
    units = list(available_unit_tags or [])
    t_vp = time.monotonic()
    deterministic_results, remaining_groups, unit_assignments = verify_problems(
        problem_groups=problem_groups, ollama=ollama, available_unit_tags=units,
    )
    # 単元判定(AI1回)+行列の翻訳(AI)+SymPy をまとめた時間。内訳は ollama:* / verify:matrix
    _log_stage("eval:verify_problems", t_vp, problems=len(problem_groups), decided=len(deterministic_results))
    spec_call = make_llm_caller(settings.ollama_base_url, settings.ollama_feedback_model)
    rule_results: dict[int, dict] = {}
    t_sp = time.monotonic()
    for pg in problem_groups:
        rr = resolve_problem(pg, spec_call)
        if rr is not None:
            rule_results[pg["question_index"]] = rr
    # 全問題を1問ずつ順番に仕様書AI(1〜3回)にかけた合計。内訳は spec:problem / spec:llm_call
    _log_stage("eval:spec_loop", t_sp, problems=len(problem_groups), resolved=len(rule_results))
    deterministic_results.update(rule_results)
    remaining_groups = [pg for pg in remaining_groups if pg["question_index"] not in rule_results]

    ai_evaluations: list[dict] = []
    if remaining_groups:
        try:
            ai_evaluations = ollama.evaluate_problems(problem_groups=remaining_groups)
            ai_evaluations = reconcile_by_index(
                ai_evaluations, "question_index", [pg["question_index"] for pg in remaining_groups])
            ai_evaluations = sanitize_evaluations(ai_evaluations)
        except OllamaClientError as exc:
            logger.warning("問題評価に失敗しました: %s", exc)
            ai_evaluations = []

    merged = {e["question_index"]: e for e in ai_evaluations}
    merged.update(deterministic_results)
    for pg in problem_groups:  # どちらでも決まらなかった問題も欠落させない
        merged.setdefault(pg["question_index"], undecided_problem(pg["question_index"]))
    problem_evaluations = [merged[i] for i in sorted(merged.keys())]
    _add_wrong_answer_hints(problem_evaluations, problem_groups, ollama)
    _add_wrong_step_hints(solution_evaluations, ollama)

    # 画面の位置(ブロック番号)を付ける
    segs = build_segments(gblocks)
    qblock = {s.question_index: s.question_block_index for s in segs}
    for pe in problem_evaluations:
        pe["block_index"] = qblock.get(pe.get("question_index"), -1)
    # ルールで決まった問題は、最終ステップの判定を問題の判定に合わせる
    last = {s.question_index: s.steps[-1].block_index for s in segs if s.steps}
    sol_by = {e.get("block_index"): e for e in solution_evaluations}
    for pe in problem_evaluations:
        want = pe.get("last_step_correct", pe.get("is_correct"))
        if pe.get("verification_method") == "rule" and want in (True, False):
            se = sol_by.get(last.get(pe.get("question_index")))
            if se is not None and se.get("verification_method") != "rule" and se.get("is_correct") != want:
                se["is_correct"] = want
                se["comment"] = None if want else pe.get("comment")
                se["verification_method"] = "rule(problem)"

    result["solution_evaluations"] = solution_evaluations
    result["problem_evaluations"] = problem_evaluations
    result["unit_assignments"] = unit_assignments
    return result


def _parsed_from_blocks(blocks: list[dict]):
    """ブロックの一覧から ParsedLayout を作る(フィードバックの材料・markdown用)。作れなければ None"""
    try:
        from .layout_parser import ParsedBlock, ParsedLayout
        parsed = ParsedLayout()
        for b in blocks:
            tag = b.get("tag", "")
            lst = getattr(parsed, tag, None)
            if isinstance(lst, list):
                lst.append(ParsedBlock(tag=tag, text=b.get("text", ""), box=tuple(b.get("box") or (0, 0, 0, 0))))
        return parsed
    except Exception as exc:  # layout_parser の形が違っても、再評価そのものは止めない
        logger.warning("ParsedLayout を作れませんでした: %s", exc)
        return None


def note_texts(blocks: list[dict]) -> tuple[str, str]:
    """(フィードバックの材料, markdown)。ParsedLayout が使えなければ、素朴な形で代用する。"""
    parsed = _parsed_from_blocks(blocks)
    if parsed is not None:
        try:
            return parsed.to_feedback_context(), parsed.to_markdown()
        except Exception as exc:
            logger.warning("フィードバックの材料の作成に失敗: %s", exc)
    simple = "\n".join(f"[{b.get('tag', '')}] {b.get('text', '')}" for b in blocks)
    return simple, ""


def make_feedback(blocks: list[dict], solution_evaluations: list[dict], problem_evaluations: list[dict],
                  feedback_context: str, ollama) -> str | None:
    """採点結果に基づくフィードバック。採点できていないのに「よくできました」は出さない(None)。"""
    from ..ollama_client import OllamaClientError
    from .grouping import build_segments
    from .rule_verify import build_incorrect_problems
    from .sanitize import sanitize_feedback

    if not problem_evaluations:
        return None
    is_all_correct = all(e.get("is_correct") is True for e in problem_evaluations)
    has_wrong = any(e.get("is_correct") is False for e in problem_evaluations)
    if not has_wrong and not is_all_correct:
        return None   # 判定不能が残っているので、ほめない
    incorrect = build_incorrect_problems(build_segments(_grouping_blocks(blocks)),
                                         solution_evaluations, problem_evaluations)
    try:
        r = ollama.generate_feedback(feedback_context=feedback_context, is_all_correct=is_all_correct,
                                     incorrect_problems=incorrect)
        return sanitize_feedback(r.feedback)
    except OllamaClientError as exc:
        logger.warning("フィードバック生成に失敗しました: %s", exc)
        return None


MAX_TAGS = 10   # 1つのノートに付けるタグの数の上限(LLM がおかしな量を返したときのため)


def _clean_tags(value, allowed=None) -> list[str]:
    """LLM が返したタグを確かめる。リストで、中身が文字列のものだけを残す。
    allowed があれば、その中にあるものだけ。重複は除き、順番は保つ。
    (dict 以外や文字列そのものが返ると、500 になったり、集計で1文字ずつ数えられたりするため)"""
    if not isinstance(value, list):
        return []
    allowed_set = set(allowed) if allowed else None
    out: list[str] = []
    for v in value:
        if not isinstance(v, str):
            continue
        t = v.strip()
        if not t or len(t) > 100 or t in out:
            continue
        if allowed_set is not None and t not in allowed_set:
            continue
        out.append(t)
        if len(out) >= MAX_TAGS:
            break
    return out


def classify_after_eval(feedback_context: str, problem_evaluations: list[dict], unit_assignments: dict,
                        available_unit_tags: list[str], previous_unit_tags: list[str], ollama) -> dict:
    """単元タグは問題ごとの判定を集約し、ミスタグだけを判定する。どちらも決まらなければ、前の単元タグを残す。
    LLM の出力は、型と中身(決められた一覧にあるか)を確かめてから使う。"""
    allowed_errors = getattr(ollama, "ERROR_TAGS", None)
    previous = _clean_tags(list(previous_unit_tags or []))
    try:
        if unit_assignments:
            err = ollama.classify_error_tags(feedback_context=feedback_context, problem_evaluations=problem_evaluations)
            units = _clean_tags(sorted({v for v in unit_assignments.values() if isinstance(v, str)}))
            error_tags = _clean_tags(err.get("error_tags") if isinstance(err, dict) else None, allowed_errors)
            return {"unit_tags": units or previous, "error_tags": error_tags}
        if available_unit_tags:
            res = ollama.classify_tags(feedback_context=feedback_context, problem_evaluations=problem_evaluations,
                                       available_unit_tags=available_unit_tags)
            if not isinstance(res, dict):
                res = {}
            units = _clean_tags(res.get("unit_tags"), available_unit_tags)
            return {"unit_tags": units or previous,
                    "error_tags": _clean_tags(res.get("error_tags"), allowed_errors)}
    except Exception as exc:
        logger.warning("タグ分類に失敗しました: %s", exc)
    return {"unit_tags": previous, "error_tags": []}


# ---------- ノートの保存(ブロックの更新・編集の記録) ----------
def pick_page(stored_layout: dict, page_index: int | None) -> dict | None:
    pages = stored_layout.get("pages", [])
    if page_index is None:
        return pages[0] if pages else None
    for p in pages:
        if p.get("index") == page_index:
            return p
    return None


def _block_key(b: dict) -> tuple:
    return (b.get("tag"), b.get("text"))


def record_block_edit(page: dict, new_blocks: list[dict]) -> bool:
    """ブロックを更新する。元の読み取り結果(blocks_original)は最初の1回だけ残し、
    編集の内容(どの行を、何から何へ)を edit_log に記録する。
    ブロックの数やタグの並びが変わったときは、判定の位置がずれるので判定を消す。戻り値: 構造が変わったか"""
    old = page.get("blocks", [])
    if "blocks_original" not in page:
        page["blocks_original"] = old
    structure_changed = [b.get("tag") for b in old] != [b.get("tag") for b in new_blocks]
    changes = []
    if len(old) == len(new_blocks):
        for i, (a, b) in enumerate(zip(old, new_blocks)):
            if _block_key(a) != _block_key(b):
                changes.append({"index": i, "tag_before": a.get("tag"), "tag_after": b.get("tag"),
                                "before": a.get("text"), "after": b.get("text")})
    log = page.setdefault("edit_log", [])
    if changes or structure_changed:
        log.append({"at": datetime.utcnow().isoformat() + "Z", "structure_changed": structure_changed,
                    "count_before": len(old), "count_after": len(new_blocks), "changes": changes})
        del log[:-200]          # 記録は最新の200件まで
    page["blocks"] = new_blocks
    if structure_changed:
        page["solution_evaluations"] = []
        page["problem_evaluations"] = []
    return structure_changed