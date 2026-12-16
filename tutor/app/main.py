"""AI チューター サービス（LMS 内部サービス）

agents/workspace/rag/project/tutor-web/app/tutor_web.py を LMS 向けに移植・拡張したもの。
  - Postgres 有効時は要求ごとに学生状態を復元し、学生単位の DB ロック下で処理
  - Postgres 未設定の開発時のみ、学生ごとのプロセス内セッション（TTL 付き）
  - Postgres（tutor スキーマ）への会話・質問・プロファイルの永続化と、再起動／翌日の引き継ぎ（store.py / state_io.py）
  - 教科書ページ文脈（page_context）の注入
  - 公開 API は LMS backend（/api/tutor/*）からのみ呼ばれる想定。X-Student-Id = LMS の users.id
"""
from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("DEEPRAG_USE_VLLM_EMBED", "1")

APP_DIR = Path(__file__).resolve().parent
CORE_DIR = Path(os.environ.get("TUTOR_CORE_DIR", APP_DIR.parent / "core"))
for d in (str(CORE_DIR), str(APP_DIR)):
    if d not in sys.path:
        sys.path.insert(0, d)

from fastapi import Depends, FastAPI, Header, HTTPException, Query  # noqa: E402
from fastapi.encoders import jsonable_encoder  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

import deeprag_search  # noqa: E402
import tutor_session as tutor_session_mod  # noqa: E402
from deeprag_search import LLM_BASE_URL, LLM_API_KEY  # noqa: E402
from reflection import reflect  # noqa: E402
from sections import SectionMatcher  # noqa: E402
from related import rank as rank_related  # noqa: E402
from state_io import restore_state  # noqa: E402
from store import LockUnavailable, StudentBusy, TutorStore  # noqa: E402
from llm_errors import LLMDownAbort, is_overload_signal  # noqa: E402
from llm_gate import LLMGate, Overloaded  # noqa: E402
from llm_status import LLMStatus, LLMUnavailable, describe, http_probe, is_llm_unavailable  # noqa: E402
import models_catalog  # noqa: E402
import verified_config  # noqa: E402
from tutor_session import TutorSession  # noqa: E402
import v2_adapter as V2A  # noqa: E402  チューター v2（TUTOR_ENGINE=legacy で前の版）

SESSION_TTL_SEC = int(os.environ.get("TUTOR_SESSION_TTL_SEC", str(30 * 60)))
SESSION_MAX = int(os.environ.get("TUTOR_SESSION_MAX", "200"))
# この時間内に活動があった未終了の会話は「同じ会話の続き」として復元する
RESUME_WINDOW_SEC = int(os.environ.get("TUTOR_RESUME_WINDOW_SEC", str(24 * 60 * 60)))
SERVICE_TOKEN = os.environ.get("TUTOR_SERVICE_TOKEN", "").strip()
STAGE4_DIR = os.environ.get("TUTOR_STAGE4_DIR")

LEVEL_JA = {"none": "はじめて", "heard": "聞いたことがある", "can_compute": "計算できる", "can_prove": "証明できる", "unknown": "未設定"}


class _Entry:
    __slots__ = ("session", "lock", "last_used", "conversation_id", "lesson_page_id", "resumed")

    def __init__(self, session: TutorSession, conversation_id: int | None, resumed: bool):
        self.session = session
        self.lock = threading.Lock()
        self.last_used = time.monotonic()
        self.conversation_id = conversation_id
        self.lesson_page_id: int | None = None
        self.resumed = resumed


ANSWER_LENGTHS = ("short", "normal", "long")


class SessionManager:
    """DeepRAGSearcher is process-local; with persistence on, learner state is loaded per request from Postgres."""

    def __init__(self, store: TutorStore) -> None:
        self.store = store
        self._searcher = None
        self._entries: dict[str, _Entry] = {}
        self._guard = threading.Lock()
        self.sections = SectionMatcher([])

    def warmup(self) -> None:
        with self._guard:
            if self._searcher is None:
                self._searcher = TutorSession().searcher
                if V2A.use_v2():
                    V2A.warmup()
        self.store.connect(STAGE4_DIR, len(getattr(self._searcher, "entities", {}) or {}) or None)
        # LMS ページ → KG 節 の対応表（KG の節名から）
        ents = getattr(self._searcher, "entities", {}) or {}
        self.sections = SectionMatcher([e.get("section") for e in ents.values()], ents)
        apply_settings(self.store.get_settings())

    @property
    def ready(self) -> bool:
        return self._searcher is not None

    # ---- 内部 ----
    def _evict_locked(self) -> None:
        now = time.monotonic()
        expired = [k for k, e in self._entries.items() if now - e.last_used > SESSION_TTL_SEC]
        for k in expired:
            e = self._entries.pop(k)
            self.store.end_conversation(e.conversation_id, "ttl", state=e.session.export_state())
        if len(self._entries) > SESSION_MAX:
            for k, e in sorted(self._entries.items(), key=lambda kv: kv[1].last_used)[: len(self._entries) - SESSION_MAX]:
                self._entries.pop(k, None)
                self.store.end_conversation(e.conversation_id, "evicted", state=e.session.export_state())

    def _hydrate(self, student_id: str) -> _Entry:
        """Build a request-local session from the selected conversation snapshot and learner profile."""
        session = V2A.new_session(searcher=self._searcher)
        sid = _to_int(student_id)
        if sid is None or not self.store.enabled:
            return _Entry(session, None, resumed=False)
        profile = self.store.load_profile(sid)
        if profile and profile.get("answer_length") in ANSWER_LENGTHS:
            session.answer_length = profile["answer_length"]
        pointer_exists, active_id = self.store.active_session(sid)
        active = self.store.load_conversation(sid, active_id) if active_id is not None else None
        # Before active_sessions existed, recover the most recent unfinished conversation once.
        legacy = self.store.load_latest_conversation(sid) if not pointer_exists else None
        carry = active or legacy or self.store.load_latest_conversation(sid)

        def is_recent(conv: dict[str, Any] | None) -> bool:
            last = conv.get("last_activity_at") if conv else None
            return bool(last) and (datetime.now(timezone.utc) - last) < timedelta(seconds=RESUME_WINDOW_SEC)

        cont = bool(active and active.get("ended_at") is None and is_recent(active))
        if not pointer_exists and legacy and legacy.get("ended_at") is None and is_recent(legacy):
            active = legacy
            carry = legacy
            cont = True
            self.store.set_active_session(sid, int(legacy["id"]))
        elif not pointer_exists:
            if legacy and legacy.get("ended_at") is None:
                self.store.end_conversation(int(legacy["id"]), "ttl", state=legacy.get("state_json"))
            self.store.set_active_session(sid, None)
        elif active_id is not None and not cont:
            # Resume eligibility is a conversation rule; cache expiry must never silently end it.
            if active and active.get("ended_at") is None:
                self.store.end_conversation(active_id, "ttl", state=active.get("state_json"))
            self.store.set_active_session(sid, None)

        if carry:
            same_kb = carry.get("kb_version_id") == self.store.kb_version_id
            V2A.restore_into(session, carry.get("state_json"), same_kb=same_kb, continue_conversation=cont)
        entry = _Entry(session, int(active["id"]) if cont and active else None,
                       resumed=bool(cont and active and int(active.get("turn_count") or 0) > 0))
        if cont and active:
            entry.lesson_page_id = active.get("lesson_page_id")
        return entry

    @contextmanager
    def session(self, student_id: str):
        """Use a fresh DB-backed state under a cross-process lock; retain the old cache only in dev fallback mode."""
        if not self.store.enabled:
            entry = self.get(student_id)
            with entry.lock:
                yield entry
            return
        sid = _to_int(student_id)
        if sid is None:
            raise HTTPException(status_code=401, detail="学生IDが不正です")
        with self.store.student_lock(sid):
            if self._searcher is None:
                raise HTTPException(status_code=503, detail="チューターがまだ初期化されていません")
            entry = self._hydrate(student_id)
            with entry.lock:
                yield entry

    # ---- 公開 ----
    def get(self, student_id: str) -> _Entry:
        with self._guard:
            if self._searcher is None:
                raise HTTPException(status_code=503, detail="チューターがまだ初期化されていません")
            self._evict_locked()
            entry = self._entries.get(student_id)
            if entry is None:
                entry = self._hydrate(student_id)
                self._entries[student_id] = entry
            entry.last_used = time.monotonic()
            return entry

    def ensure_conversation(self, student_id: str, entry: _Entry, context: dict[str, Any] | None) -> None:
        if entry.conversation_id is None:
            sid = _to_int(student_id)
            if sid is not None:
                entry.conversation_id = self.store.start_conversation(sid, context)
        elif context and context.get("lesson_page_id") and context.get("lesson_page_id") != entry.lesson_page_id:
            self.store.touch_context(entry.conversation_id, context)
        # Page identity is request-scoped. In particular, a standalone Tutor request
        # clears the previous page instead of inheriting it from conversation metadata.
        page_id = context.get("lesson_page_id") if context else None
        entry.lesson_page_id = int(page_id) if page_id is not None else None

    def reset_session(self, student_id: str, current: _Entry | None = None) -> tuple[str, _Entry]:
        with self._guard:
            if self._searcher is None:
                raise HTTPException(status_code=503, detail="チューターがまだ初期化されていません")
            old = current if self.store.enabled else self._entries.pop(student_id, None)
            summary = ""
            seed = None
            if old is not None:
                summary = old.session.summarize_weak_points()
                seed = old.session.export_state()
                self.store.end_conversation(old.conversation_id, "reset", summary=summary, state=seed)
            sid = _to_int(student_id)
            if self.store.enabled and sid is not None:
                self.store.set_active_session(sid, None)
            session = V2A.new_session(searcher=self._searcher)
            # 理解度などの長期情報は引き継ぎ、会話は新規
            V2A.restore_into(session, seed, same_kb=True, continue_conversation=False)
            session.answer_length = old.session.answer_length if old is not None else None
            entry = _Entry(session, None, resumed=False)
            if not self.store.enabled:
                self._entries[student_id] = entry
            return summary, entry

    def new_conversation(self, student_id: str, current: _Entry | None = None) -> _Entry:
        """「新しい会話」: いまの会話は終了させずに置いておき（一覧から戻れる）、空の会話に切り替える。"""
        with self._guard:
            if self._searcher is None:
                raise HTTPException(status_code=503, detail="チューターがまだ初期化されていません")
            old = current if self.store.enabled else self._entries.pop(student_id, None)
            seed = old.session.export_state() if old is not None else None
            session = V2A.new_session(searcher=self._searcher)
            V2A.restore_into(session, seed, same_kb=True, continue_conversation=False)
            session.answer_length = old.session.answer_length if old is not None else None
            entry = _Entry(session, None, resumed=False)
            sid = _to_int(student_id)
            if self.store.enabled and sid is not None:
                entry.conversation_id = self.store.start_conversation(sid, None, session.export_state())
            else:
                self._entries[student_id] = entry
            return entry

    def switch_conversation(self, student_id: str, conversation_id: int, current: _Entry | None = None) -> _Entry:
        """保存済みの会話に切り替える（その会話の続きとして復元）。"""
        sid = _to_int(student_id)
        if sid is None or not self.store.enabled:
            raise HTTPException(status_code=404, detail="会話が見つかりません")
        conv = self.store.load_conversation(sid, conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="会話が見つかりません")
        with self._guard:
            if self._searcher is None:
                raise HTTPException(status_code=503, detail="チューターがまだ初期化されていません")
            old = current if self.store.enabled else self._entries.pop(student_id, None)
            same_kb = conv.get("kb_version_id") == self.store.kb_version_id
            session = V2A.new_session(searcher=self._searcher)
            V2A.restore_into(session, conv.get("state_json"), same_kb=same_kb, continue_conversation=True)
            session.answer_length = old.session.answer_length if old is not None else None
            # A deliberate selection is an explicit resume, even after the automatic resume window.
            self.store.reopen_conversation(sid, conversation_id)
            if not self.store.set_active_session(sid, conversation_id):
                raise HTTPException(status_code=404, detail="会話が見つかりません")
            entry = _Entry(session, conversation_id, resumed=True)
            entry.lesson_page_id = conv.get("lesson_page_id")
            if not self.store.enabled:
                self._entries[student_id] = entry
            return entry

    def stats(self) -> dict[str, Any]:
        with self._guard:
            active = self.store.active_session_count() if self.store.enabled else len(self._entries)
            return {
                "active_sessions": active,
                "state_backend": "postgres" if self.store.enabled else "process-memory",
                "ttl_sec": None if self.store.enabled else SESSION_TTL_SEC,
                "store": self.store.stats(),
            }

    def active_conversation_id(self, student_id: str) -> int | None:
        sid = _to_int(student_id)
        if sid is None:
            return None
        if self.store.enabled:
            exists, conversation_id = self.store.active_session(sid)
            return conversation_id if exists else None
        with self._guard:
            entry = self._entries.get(student_id)
            return entry.conversation_id if entry else None


def _to_int(s: str) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def current_model() -> str:
    return str(deeprag_search.LLM_MODEL)


def apply_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """tutor.settings を実行時に反映（再起動不要）。対象: llm_model / page_section_overrides。"""
    applied: dict[str, Any] = {}
    model = settings.get("llm_model")
    if isinstance(model, str) and model.strip():
        deeprag_search.LLM_MODEL = model.strip()
        tutor_session_mod.LLM_MODEL = model.strip()   # tutor_session は値を import しているので両方に書く
        applied["llm_model"] = model.strip()
    if "maintenance" in settings:
        # 手動のメンテナンス（学内の AI サーバーの計画停止など）。tutor.settings に保存され、再起動後も続く
        llm_status.set_forced(bool(settings.get("maintenance")), str(settings.get("maintenance_message") or ""))
        applied["maintenance"] = bool(settings.get("maintenance"))
    ov = settings.get("page_section_overrides")
    if isinstance(ov, dict):
        manager.sections.set_overrides(ov)
        applied["page_section_overrides"] = len(ov)
    return applied


store = TutorStore(os.environ.get("TUTOR_DATABASE_URL"))
manager = SessionManager(store)

# LLM（学内の AI サーバー）の状態。繋がらないとき、学生に「メンテナンス中」と伝え、長く待たせない（app/llm_status.py）
llm_status = LLMStatus(
    probe_fn=lambda: http_probe(LLM_BASE_URL, LLM_API_KEY, timeout=3.0),
    breaker_sec=float(os.environ.get("TUTOR_LLM_BREAKER_SEC", "30")),
    probe_ttl_sec=float(os.environ.get("TUTOR_LLM_PROBE_TTL_SEC", "30")),
    forced=os.environ.get("TUTOR_FORCE_MAINTENANCE", "").strip().lower() in ("1", "true", "yes"),
    forced_message=os.environ.get("TUTOR_MAINTENANCE_MESSAGE", ""),
)


# LLM を使う質問の同時数の上限と順番待ち（app/llm_gate.py）。LLM サーバーは同時に処理できる数が少ないため、人数が増えても
# 全員が長く待たされてタイムアウトにならないよう、枠を絞って順番に処理し、待ちが長いときはすぐ「混み合っています」と返す
llm_gate = LLMGate(
    max_concurrent=int(os.environ.get("TUTOR_LLM_MAX_CONCURRENT", "4")),
    max_wait_sec=float(os.environ.get("TUTOR_LLM_MAX_WAIT_SEC", "45")),
    max_queue=int(os.environ.get("TUTOR_LLM_MAX_QUEUE", "30")),
)


def _fail_llm(exc: BaseException, reason: str) -> LLMUnavailable | Overloaded:
    """LLM 呼び出しの失敗を、「混雑」か「故障」かに分けて、利用者向けの例外を返す。

    応答が遅い・429 の失敗は、サーバーが落ちているのではなく混み合っているだけのことがある。その場合に全員へ
    「メンテナンス中」と出して回路遮断すると、動いているのに使えなくなる。そこで、いま疎通確認をして、通れば「混雑」として扱う
    （遮断しない）。通らなければ故障として遮断する。
    """
    if is_overload_signal(exc):
        alive, probe_reason = llm_status.probe_now()
        if alive:
            llm_status.record_success()   # サーバーは生きている
            print(f"  [llm] 混み合っています（サーバーは応答します）: {reason}", flush=True)
            return Overloaded(retry_after_sec=llm_gate.snapshot()["waiting"] * 5 + 20, reason=reason)
        reason = f"{reason}（疎通確認も失敗: {probe_reason}）"
    llm_status.record_failure(reason)
    print(f"  [llm] 使えません（以降しばらく即座に断ります）: {reason}", flush=True)
    return LLMUnavailable(reason=reason)


@contextmanager
def llm_guard(key: str = ""):
    """LLM を使う処理を囲む。
    1. 使えないと分かっていれば、ロック用接続を握る前に即座に断る（LLMUnavailable = 503 + code=llm_unavailable）
    2. 同時数の上限を超えるときは、順番を待つ。待ちが長いときは断る（Overloaded = 503 + code=overloaded）
    3. 処理中の失敗は、混雑か故障かを見分けて、故障のときだけ以降しばらく即座に断る
    """
    # 疎通確認が古ければ、ここで確認する（最大 3 秒）。接続は受けるのに応答しないサーバーを、質問を何十秒も待たせる前に見つける。
    # 確認は 30 秒に1回まで。落ちていると分かっている間は、遮断時間が過ぎるまで確認しない
    llm_status.refresh()
    llm_status.check()
    with llm_gate.slot(key or f"anon-{id(object())}"):
        try:
            yield
        except (LLMUnavailable, Overloaded):
            raise
        except LLMDownAbort as abort:   # core が、LLM が使えない原因の失敗を見つけて質問を打ち切った（BaseException）
            raise _fail_llm(abort, str(abort) or describe(abort)) from abort
        except Exception as exc:  # noqa: BLE001
            if is_llm_unavailable(exc):
                raise _fail_llm(exc, describe(exc)) from exc
            raise
        else:
            llm_status.record_success()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    print("TutorSession/DeepRAGSearcher 初期化中（初回は数十秒かかることがあります）...", flush=True)
    manager.warmup()
    print("チューター準備完了。", flush=True)
    for line in verified_config.startup_lines(current_model()):  # 監査したときの設定と違えば知らせる（止めない）
        print(line, flush=True)
    yield
    store.close()


app = FastAPI(title="LMS AI Tutor Service", version="0.2", lifespan=lifespan)


# 1人の連打・全体の混雑で他の学生を止めないための応答（store.student_lock が送出する）
@app.exception_handler(StudentBusy)
def _student_busy_handler(_request, _exc):
    return JSONResponse(status_code=429, content={"detail": "前の質問に回答中です。回答が表示されてからもう一度お試しください。", "code": "busy"})


@app.exception_handler(LockUnavailable)
def _lock_unavailable_handler(_request, _exc):
    return JSONResponse(status_code=503, content={"detail": "チューターが混み合っています。少し待ってから再度お試しください。", "code": "overloaded"})


@app.exception_handler(Overloaded)
def _overloaded_handler(_request, exc):
    return JSONResponse(
        status_code=503,
        content={"detail": exc.message, "code": "overloaded", "retry_after_sec": exc.retry_after_sec},
        headers={"Retry-After": str(exc.retry_after_sec)},
    )


@app.exception_handler(LLMUnavailable)
def _llm_unavailable_handler(_request, exc):
    # 利用者に見せるのは message だけ。内部の原因（reason）はログと /health に残す
    return JSONResponse(
        status_code=503,
        content={"detail": exc.message, "code": "llm_unavailable", "state": exc.state, "retry_after_sec": exc.retry_after_sec},
        headers={"Retry-After": str(exc.retry_after_sec)},
    )


# ---- 認証（内部サービス用の簡易トークン + 学生ID） ----
def _service_auth(x_tutor_token: str | None = Header(default=None, alias="X-Tutor-Token")) -> None:
    if SERVICE_TOKEN and (x_tutor_token or "") != SERVICE_TOKEN:
        raise HTTPException(status_code=401, detail="invalid service token")


def _auth(
    x_student_id: str = Header(..., alias="X-Student-Id"),
    _: None = Depends(_service_auth),
) -> str:
    sid = (x_student_id or "").strip()
    if not sid:
        raise HTTPException(status_code=400, detail="X-Student-Id が必要です")
    return sid


# ---- スキーマ ----
class PageContext(BaseModel):
    """学生がいま開いている教科書ページ（LMS backend が本文を埋めて渡す）。"""
    course_id: int | None = None
    lesson_item_id: int | None = None
    lesson_page_id: int | None = None
    title: str = ""
    text: str = Field(default="", max_length=20000)


class OpenRequest(BaseModel):
    page_context: PageContext | None = None


class MessageRequest(BaseModel):
    text: str = Field(default="")
    choice_id: str | None = Field(default=None)
    page_context: PageContext | None = None
    answer_length: str | None = None  # short / normal / long（指定があれば設定として保存）
    learner_evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    # チューター v2：行列の入力欄・確認問題への答え・図の設定
    matrix: dict[str, Any] | None = None
    answer: str | None = Field(default=None, max_length=2000)
    prefs: dict[str, Any] | None = None


class PreferencesRequest(BaseModel):
    answer_length: str | None = None


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class MessageResponse(BaseModel):
    reply: str
    state: dict[str, Any]
    diagnosis: dict[str, Any] | None = None
    clarify: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    knowledge_mode: str = "textbook"
    banner: str = ""
    retrieval_path: str = ""
    turn_class: str = ""
    viz: dict[str, Any] | None = None
    conversation_id: int | None = None
    turn_id: int | None = None          # フィードバック用（チュータ返答の turns.id）
    page_section: str | None = None     # 開いていたページに対応付いた KG の節
    v2: dict[str, Any] | None = None    # チューター v2 の応答そのもの（新しい画面はこちらを表示する）


class SummaryResponse(BaseModel):
    summary: str
    state: dict[str, Any]


def _ctx_dict(pc: PageContext | None) -> dict[str, Any] | None:
    if pc is None:
        return None
    return {"course_id": pc.course_id, "lesson_item_id": pc.lesson_item_id, "lesson_page_id": pc.lesson_page_id,
            "page_title": pc.title or None}


def _apply_page_context(session: TutorSession, pc: PageContext | None) -> None:
    if pc is None or not (pc.title or pc.text):
        session.page_context = None
        return
    section = manager.sections.match(pc.title, pc.lesson_page_id)   # 対応する KG の節（検索の一次候補をこの節に寄せる）
    session.page_context = {
        "course_id": pc.course_id,
        "lesson_page_id": pc.lesson_page_id,
        "title": pc.title,
        "text": pc.text,
        "section": section,
    }


def _sanitize_learner_evidence(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Accept only bounded, backend-shaped exercise evidence; never persist it as mastery."""
    safe: list[dict[str, Any]] = []
    for item in items[:40]:
        if not isinstance(item, dict):
            continue
        ref = str(item.get("ref") or "")
        if not re.fullmatch(r"exercise:\d+:\d+", ref):
            continue
        tags = item.get("topic_tags") if isinstance(item.get("topic_tags"), list) else []
        result = str(item.get("result") or "unknown")
        if result not in ("correct", "incorrect", "unknown"):
            result = "unknown"
        outcomes = item.get("recent_outcomes") if isinstance(item.get("recent_outcomes"), list) else []
        try:
            attempt_count = min(50, max(1, int(item.get("attempt_count") or 1)))
        except (TypeError, ValueError):
            attempt_count = 1
        safe.append({
            "ref": ref,
            "source": "exercise",
            "topic_tags": [str(tag)[:80] for tag in tags[:8]],
            "item_title": str(item.get("item_title") or "")[:180],
            "result": result,
            "recorded_at": str(item.get("recorded_at") or "")[:40],
            "attempt_count": attempt_count,
            "recent_outcomes": [
                str(value) if str(value) in ("correct", "incorrect", "unknown") else "unknown"
                for value in outcomes[:6]
            ] or [result],
        })
    return safe


def _concept_label(focus: str | None) -> str:
    """挨拶に出してよい概念名か。発話そのもの（文）が焦点に入っているときは名指ししない。"""
    f = (focus or "").strip()
    if not f or len(f) > 14 or any(ch in f for ch in "、。？?！!"):
        return ""
    return f


def _greeting(entry: _Entry, pc: PageContext | None, profile: dict[str, Any] | None) -> str:
    st = entry.session.state
    ls = st.learner_state
    parts: list[str] = []
    if entry.resumed:
        name = _concept_label(st.focus_concept)
        if name:
            parts.append(f"前回の続きです。「{name}」について話していました。そのまま続けてください。")
        else:
            parts.append("前回の続きです。そのまま続けてください。")
    elif profile and (profile.get("last_focus_concept") or profile.get("turn_count")):
        lvl = LEVEL_JA.get(str(ls.understanding_level), "")
        name = _concept_label(profile.get("last_focus_concept"))
        if name:
            parts.append(
                f"おかえりなさい。前回は「{name}」を学んでいましたね"
                + (f"（理解度: {lvl}）" if lvl and lvl != "未設定" else "")
                + "。続きからでも、別の質問でも大丈夫です。"
            )
        else:
            parts.append("おかえりなさい。わからないところをそのまま聞いてください。")
    else:
        parts.append("はじめまして。わからないところをそのまま聞いてください。教科書の該当箇所を引用しながら説明します。")
    if pc is not None and pc.title:
        parts.append(f"いま開いている「{pc.title}」のページについても、そのまま聞けます（「この式は？」だけでも大丈夫です）。")
    return " ".join(parts)


def _history_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        out.append({
            "id": r.get("id"), "seq": r["seq"], "role": r["role"], "text": r["text"], "choice_id": r.get("choice_id"),
            "banner": r.get("banner") or "", "citations": r.get("citations") or [], "viz": r.get("viz"),
            "diagnosis": r.get("diagnosis"), "clarify": r.get("clarify"), "knowledge_mode": r.get("knowledge_mode"),
            "v2": r.get("v2_response"),
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        })
    return out


# ---- エンドポイント ----
@app.get("/health")
def health():
    # ok はコンテナの生存（LLM が落ちていても true のまま。docker の healthcheck をメンテナンス中に unhealthy にしない）。
    # LLM の状態は llm に入れる（疎通確認は 30 秒に1回まで。落ちていれば遮断時間ごとに再確認し、復旧を自動で検知する）
    # config：誤りの監査をしたときの設定で動いているか（モデルは管理画面からも変わるので、呼ばれるたびに見る）
    return {"ok": manager.ready, **manager.stats(), "llm": llm_status.snapshot(probe=True),
            "config": verified_config.snapshot(current_model())}


@app.post("/session/open")
def open_session(body: OpenRequest, student_id: str = Depends(_auth)):
    """画面を開いたとき: 引き継ぎ状況・挨拶・（継続なら）直近の履歴を返す。LLM は呼ばない。"""
    sid = _to_int(student_id)
    with manager.session(student_id) as entry:
        profile = store.load_profile(sid) if sid is not None else None
        history = _history_items(store.load_turns(entry.conversation_id, student_id=sid)) if entry.resumed and entry.conversation_id else []
        return {
            "resumed": entry.resumed,
            "conversation_id": entry.conversation_id,
            "greeting": _greeting(entry, body.page_context, profile),
            "history": history,
            "state": entry.session.debug_state(),
            "persistence": store.enabled,
            "answer_length": entry.session.answer_length or "normal",
            "conversations": _conv_items(store.list_conversations(sid)) if sid is not None else [],
        }


def _conv_items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        out.append({
            "id": r["id"], "title": r.get("title") or r.get("page_title") or "（無題）",
            "page_title": r.get("page_title"), "lesson_page_id": r.get("lesson_page_id"), "course_id": r.get("course_id"),
            "turn_count": r.get("turn_count"), "ended": r.get("ended_at") is not None,
            "started_at": r["started_at"].isoformat() if r.get("started_at") else None,
            "last_activity_at": r["last_activity_at"].isoformat() if r.get("last_activity_at") else None,
        })
    return out


@app.get("/session/conversations")
def list_conversations(student_id: str = Depends(_auth)):
    sid = _to_int(student_id)
    with manager.session(student_id) as entry:
        return {"current_id": entry.conversation_id, "items": _conv_items(store.list_conversations(sid)) if sid is not None else []}


@app.post("/session/conversations")
def new_conversation(student_id: str = Depends(_auth)):
    with manager.session(student_id) as current:
        entry = manager.new_conversation(student_id, current=current)
        return {"conversation_id": entry.conversation_id, "state": entry.session.debug_state()}


@app.post("/session/conversations/{conversation_id}/switch")
def switch_conversation(conversation_id: int, student_id: str = Depends(_auth)):
    with manager.session(student_id) as current:
        entry = manager.switch_conversation(student_id, conversation_id, current=current)
        last = store.load_turns(conversation_id, 40, student_id=_to_int(student_id))
        return {"conversation_id": conversation_id, "history": _history_items(last), "state": entry.session.debug_state()}


@app.put("/session/conversations/{conversation_id}")
def rename_conversation(conversation_id: int, body: RenameRequest, student_id: str = Depends(_auth)):
    sid = _to_int(student_id)
    if sid is None or not store.rename_conversation(sid, conversation_id, body.title.strip()):
        raise HTTPException(status_code=404, detail="会話が見つかりません")
    return {"ok": True}


@app.delete("/session/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, student_id: str = Depends(_auth)):
    sid = _to_int(student_id)
    if sid is None:
        raise HTTPException(status_code=404, detail="会話が見つかりません")
    with manager.session(student_id) as entry:
        if not store.delete_conversation(sid, conversation_id):
            raise HTTPException(status_code=404, detail="会話が見つかりません")
        if entry.conversation_id == conversation_id:
            manager.new_conversation(student_id, current=entry)
        return {"ok": True}


@app.post("/session/preferences")
def set_preferences(body: PreferencesRequest, student_id: str = Depends(_auth)):
    if body.answer_length is not None and body.answer_length not in ANSWER_LENGTHS:
        raise HTTPException(status_code=400, detail="answer_length は short / normal / long")
    with manager.session(student_id) as entry:
        entry.session.answer_length = body.answer_length
        sid = _to_int(student_id)
        if sid is not None:
            store.save_preferences(sid, answer_length=body.answer_length)
        return {"ok": True, "answer_length": body.answer_length or "normal"}


@app.post("/session/message", response_model=MessageResponse)
def post_message(body: MessageRequest, student_id: str = Depends(_auth)):
    # LLM が使えないときは、DB のロック用接続を握る前に即座に断る（学生には「メンテナンス中」と伝わる）
    with llm_guard(str(student_id)):
        return _post_message(body, student_id)


def _post_message(body: MessageRequest, student_id: str, on_progress=None):
    text = (body.text or "").strip()
    choice_id = (body.choice_id or "").strip() or None
    answer = (body.answer or "").strip() or None
    if not text and not choice_id and not body.matrix and answer is None:
        raise HTTPException(status_code=400, detail="text・choice_id・matrix・answer のどれかが必要です")
    sid = _to_int(student_id)
    with manager.session(student_id) as entry:
        session = entry.session
        manager.ensure_conversation(student_id, entry, _ctx_dict(body.page_context))
        _apply_page_context(session, body.page_context)
        session.learner_evidence = _sanitize_learner_evidence(body.learner_evidence)
        if body.answer_length in ANSWER_LENGTHS and body.answer_length != (session.answer_length or "normal"):
            session.answer_length = body.answer_length
            if sid is not None:
                store.save_preferences(sid, answer_length=body.answer_length)
        t0 = time.monotonic()
        if getattr(session, "engine", "") == "v2":
            turn = session.handle_turn(text, choice_id=choice_id, matrix=body.matrix, answer=answer,
                                       prefs=body.prefs, on_progress=on_progress)
        else:
            turn = session.handle_turn(text or choice_id or "", choice_id=choice_id)
        latency_ms = int((time.monotonic() - t0) * 1000)
        # 保存する学生の発話：行列や答えを送ったときは、それと分かる文にする
        if not text and answer is not None:
            text = f"（確認問題への答え）{answer}"
        elif not text and body.matrix:
            text = "（行列を入力）"
        session.learner_evidence = []
        state = turn.get("state") or session.debug_state()
        turn_id = None
        if sid is not None and store.enabled:
            try:
                turn_id = store.record_turn_pair(
                    conversation_id=entry.conversation_id, student_id=sid, student_text=text, choice_id=choice_id,
                    turn=turn, state=session.export_state(), debug_state=session.debug_state(),
                    lesson_page_id=entry.lesson_page_id, latency_ms=latency_ms, llm_model=current_model(),
                )
            except Exception as exc:
                print(f"  [store] record failed: {exc}", flush=True)
                raise HTTPException(status_code=503, detail="会話を保存できませんでした。再度お試しください。") from exc
            if turn_id is None:
                raise HTTPException(status_code=503, detail="会話を保存できませんでした。再度お試しください。")
    return MessageResponse(
        reply=str(turn.get("reply") or ""),
        state=state,
        diagnosis=turn.get("diagnosis"),
        clarify=turn.get("clarify"),
        citations=list(turn.get("citations") or []),
        knowledge_mode=str(turn.get("knowledge_mode") or "textbook"),
        banner=str(turn.get("banner") or ""),
        retrieval_path=str(turn.get("retrieval_path") or ""),
        turn_class=str(turn.get("turn_class") or ""),
        viz=turn.get("viz"),
        conversation_id=entry.conversation_id,
        turn_id=turn_id,
        page_section=(session.page_context or {}).get("section") if session.page_context else None,
        v2=turn.get("v2"),
    )


def _stream_error(exc: BaseException) -> dict:
    """ストリームの途中で起きた失敗を、画面に送る知らせにする（例外ハンドラと同じ文面・コード）。"""
    if isinstance(exc, HTTPException):
        return {"type": "error", "status": exc.status_code, "detail": exc.detail}
    if isinstance(exc, StudentBusy):
        return {"type": "error", "status": 429, "code": "busy",
                "detail": "前の質問に回答中です。回答が表示されてからもう一度お試しください。"}
    if isinstance(exc, LockUnavailable):
        return {"type": "error", "status": 503, "code": "overloaded",
                "detail": "チューターが混み合っています。少し待ってから再度お試しください。"}
    if isinstance(exc, Overloaded):
        return {"type": "error", "status": 503, "code": "overloaded", "detail": exc.message,
                "retry_after_sec": exc.retry_after_sec}
    if isinstance(exc, LLMUnavailable):
        return {"type": "error", "status": 503, "code": "llm_unavailable", "detail": exc.message,
                "state": exc.state, "retry_after_sec": exc.retry_after_sec}
    print(f"  [stream] 失敗: {type(exc).__name__}: {exc}", flush=True)
    return {"type": "error", "status": 500, "detail": "内部でエラーが起きました。もう一度お試しください。"}


def _ping_sec() -> float:
    """流している途中の生きている知らせの間隔（秒）。空・読めない値は既定 15、小さすぎる値は 1 秒にする（0 だと送り続けた）。"""
    try:
        return max(1.0, float(os.environ.get("TUTOR_STREAM_PING_SEC", "") or 15))
    except ValueError:
        return 15.0


STREAM_PING_SEC = _ping_sec()


@app.post("/session/message_stream")
def post_message_stream(body: MessageRequest, student_id: str = Depends(_auth)):
    """/session/message と同じ処理を、進み具合（stage）と書いている途中の下書き（draft）を流しながら行う。
    1 行に 1 つの JSON（NDJSON）。最後は {"type": "done", "response": MessageResponse} か {"type": "error", ...}。"""
    q: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            with llm_guard(str(student_id)):
                resp = _post_message(body, student_id, on_progress=q.put)
            q.put({"type": "done", "response": jsonable_encoder(resp)})
        except BaseException as exc:  # noqa: BLE001 - LLMDownAbort（BaseException）も画面に返す
            q.put(_stream_error(exc))

    threading.Thread(target=work, daemon=True).start()

    def lines():
        while True:
            try:
                ev = q.get(timeout=STREAM_PING_SEC)
            except queue.Empty:
                # 考えている間（説明を書く呼び出しは 1 回で 1 分を超えることがある）は知らせが途切れる。中継（backend）は
                # 110 秒途切れると時間切れにし、「メンテナンス中」と出していた（Codex のレビュー）。生きていることだけを知らせる
                ev = {"type": "ping"}
            yield json.dumps(jsonable_encoder(ev), ensure_ascii=False) + "\n"
            if ev.get("type") in ("done", "error"):
                return

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/session/history")
def get_history(limit: int = Query(default=40, ge=1, le=200), student_id: str = Depends(_auth)):
    with manager.session(student_id) as entry:
        if entry.conversation_id is None:
            return {"conversation_id": None, "items": []}
        return {"conversation_id": entry.conversation_id,
                "items": _history_items(store.load_turns(entry.conversation_id, limit, student_id=_to_int(student_id)))}


class ReflectRequest(BaseModel):
    """backend が LMS 側の事実（演習の結果）を添えて呼ぶ。"""
    exercise: list[dict[str, Any]] = Field(default_factory=list)   # [{title, status, attempts, last_at}]
    scope: str = Field(default="current", pattern="^(current|previous|all)$")
    days: int = Field(default=30, ge=1, le=365)


@app.get("/session/summary", response_model=SummaryResponse)
def get_summary(student_id: str = Depends(_auth)):
    """互換: 研究側テンプレの振り返り（LLM 不使用）。"""
    with manager.session(student_id) as entry:
        return SummaryResponse(summary=entry.session.summarize_weak_points(), state=entry.session.debug_state())


@app.post("/session/reflect")
def post_reflect(body: ReflectRequest, student_id: str = Depends(_auth)):
    """深い振り返り: 会話ログ・理解度・演習結果・KG を材料に LLM で構造化（1 回の呼び出し）。失敗時はテンプレに戻す。"""
    sid = _to_int(student_id)
    with manager.session(student_id) as entry:
        profile = store.load_profile(sid) if sid is not None else None
        limit = {"current": 60, "previous": 80}.get(body.scope, 120)
        if body.scope == "current":
            turns = store.load_turns(entry.conversation_id, limit, student_id=sid) if entry.conversation_id else []
        elif body.scope == "previous":
            prev_id = store.previous_conversation_id(sid, entry.conversation_id) if sid is not None else None
            turns = store.load_recent_turns(sid, days=365, limit=limit, only_conversation_id=prev_id) if prev_id else []
        else:
            turns = store.load_recent_turns(sid, days=body.days, limit=limit) if sid is not None else []
        if getattr(entry.session, "engine", "") == "v2":
            out = {"summary": entry.session.summarize_weak_points(turns=turns, scope=body.scope, truncated=len(turns) >= limit),
                   "structured": None, "facts": {},
                   "source": "v2_template", "scope": body.scope}
        else:
            out = reflect(entry.session, turns=turns, exercise=body.exercise, profile=profile, scope=body.scope, days=body.days)
        out["state"] = entry.session.debug_state()
        return out


@app.get("/session/state")
def get_state(student_id: str = Depends(_auth)):
    with manager.session(student_id) as entry:
        return {"exists": True, "conversation_id": entry.conversation_id, "resumed": entry.resumed,
                "state": entry.session.debug_state()}


@app.post("/session/reset", response_model=SummaryResponse)
def post_reset(student_id: str = Depends(_auth)):
    with manager.session(student_id) as current:
        summary, entry = manager.reset_session(student_id, current=current)
        return SummaryResponse(summary=summary, state=entry.session.debug_state())


# ---- 類似問題（既存の教員作成問題のランキング。生成はしない） ----
EXPOSURE_COOLDOWN_DAYS = int(os.environ.get("TUTOR_EXPOSURE_COOLDOWN_DAYS", "30"))  # 0 = 期限なし（一度出したら出さない）
# 学生の解答履歴に基づく優先度（前回不正解 > 未回答 > 正解済み）。類似度への加点として効かせる
STATUS_BONUS = {"wrong": 0.08, "unanswered": 0.03, "correct": -0.05}


class RelatedCandidate(BaseModel):
    id: int
    text: str = Field(max_length=4000)
    status: str = "unknown"         # wrong / unanswered / correct / unknown（LMS の解答履歴。backend が付ける）
    difficulty: float | None = None
    tags: list[str] = Field(default_factory=list)


class RelatedRankRequest(BaseModel):
    query: str = Field(max_length=2000)
    candidates: list[RelatedCandidate] = Field(default_factory=list, max_length=2000)
    top_k: int = Field(default=3, ge=1, le=20)
    min_score: float = 0.53           # bge-m3 の実測: 無関係 ≈0.50 / 関係あり 0.55〜0.66
    max_gap: float = 0.07            # 上位との類似度差がこれより大きい候補は別話題とみなして落とす
    mastery: float | None = None     # 科目の習熟度（0..1）。難易度の並びに使う
    record: bool = True              # 返した問題を「提示した」として記録する
    student_id: int | None = None    # 省略時は X-Student-Id


@app.post("/related/rank")
def related_rank(
    body: RelatedRankRequest,
    _: None = Depends(_service_auth),
    x_student_id: str | None = Header(default=None, alias="X-Student-Id"),
):
    """類似度で絞る → 既に出した問題を除外（不正解の問題は例外） → 解答履歴・タグ・習熟度で並べ替え → 提示を記録。"""
    if manager._searcher is None:
        raise HTTPException(status_code=503, detail="チューターがまだ初期化されていません")
    llm_status.check()   # 埋め込みも LLM サーバーを使う。使えないと分かっていれば待たずに断る
    model_id = getattr(manager._searcher, "embed_model_id", "BAAI/bge-m3")
    sid = body.student_id if body.student_id is not None else _to_int(x_student_id or "")
    cands = {c.id: c for c in body.candidates}
    ranked = rank_related(model_id, body.query, [{"id": c.id, "text": c.text} for c in body.candidates],
                          top_k=max(body.top_k * 4, 12), min_score=body.min_score)
    if ranked:
        top = float(ranked[0]["score"])
        ranked = [r for r in ranked if float(r["score"]) >= top - body.max_gap]
    # トピック固定: 問い合わせ（焦点概念＋発話）に単元タグ名が含まれていれば、そのタグの問題だけにする。
    # 「不正解なら再提示」もこの中だけで効くので、隣のトピック（単位行列の話題中に行列式など）は混ざらない。
    # 候補の大半に付いているタグ（線形代数 など教科名）は単元を表さないので無視する
    q_lower = body.query.lower()
    n_cand = max(len(body.candidates), 1)
    tag_freq: dict[str, int] = {}
    for c in body.candidates:
        for t in set(c.tags):
            tag_freq[t] = tag_freq.get(t, 0) + 1
    topic_tags = {t for t, n in tag_freq.items() if len(t) >= 2 and n / n_cand <= 0.5 and t.lower() in q_lower}
    if topic_tags:
        locked = [r for r in ranked if set(cands[r["id"]].tags) & topic_tags]
        if locked:
            ranked = locked
    # ここまでで「いまの話題に関係ある問題」だけに絞れている（min_score と上位差、タグ一致）。
    # 以降の「不正解なら再提示」「不正解に加点」は、この絞り込みを通った問題にしか効かない
    # → 話題と関係ない不正解問題が浮いてくることはない。
    # 既に出した問題は外す。ただし「前回不正解」はもう一度出す
    exposures = store.load_exposures(sid, EXPOSURE_COOLDOWN_DAYS) if sid is not None else {}
    suppressed: list[int] = []
    kept = []
    for r in ranked:
        c = cands[r["id"]]
        if r["id"] in exposures and c.status != "wrong":
            suppressed.append(r["id"])
            continue
        kept.append(r)
    for r in kept:
        c = cands[r["id"]]
        adj = float(r["score"]) + STATUS_BONUS.get(c.status, 0.0)
        if any(t and t.lower() in q_lower for t in c.tags):
            adj += 0.05
        if body.mastery is not None and c.difficulty is not None:
            adj += (c.difficulty - 2.5) * 0.01 * (1 if body.mastery >= 0.7 else -1)
        r["adj_score"] = round(adj, 4)
        r["status"] = c.status
        ex = exposures.get(r["id"])
        r["shown_before"] = bool(ex)
        r["shown_times"] = int(ex["times"]) if ex else 0
    kept.sort(key=lambda r: -r["adj_score"])
    eligible = len(kept)  # 今回出せる問題の総数（top_k で切る前）。「他の問題も解く」の案内に使う
    kept = kept[: body.top_k]
    if body.record and sid is not None and kept:
        with store.student_lock(sid):
            conv_id = manager.active_conversation_id(str(sid))
            store.record_exposures(sid, conv_id, [(r["id"], r["status"]) for r in kept])
    return {"items": kept, "suppressed": suppressed, "eligible": eligible, "topic_tags": sorted(topic_tags),
            "model": model_id, "cooldown_days": EXPOSURE_COOLDOWN_DAYS}


class RelatedEventRequest(BaseModel):
    question_id: int
    kind: str = Field(pattern="^(revealed|clicked)$")


@app.post("/related/event")
def related_event(body: RelatedEventRequest, student_id: str = Depends(_auth)):
    """「答えを確認」「演習ページで解く」を記録する。"""
    sid = _to_int(student_id)
    ok = store.mark_exposure(sid, body.question_id, body.kind) if sid is not None else False
    return {"ok": ok}


class FeedbackRequest(BaseModel):
    turn_id: int
    rating: int = Field(ge=-1, le=1)
    comment: str | None = Field(default=None, max_length=1000)


@app.post("/session/feedback")
def post_feedback(body: FeedbackRequest, student_id: str = Depends(_auth)):
    """チュータ返答への 👍👎（rating=1/-1）と任意コメント。"""
    if body.rating not in (-1, 1):
        raise HTTPException(status_code=400, detail="rating は 1 か -1")
    sid = _to_int(student_id)
    ok = store.save_feedback(sid, body.turn_id, body.rating, (body.comment or "").strip() or None) if sid is not None else False
    return {"ok": ok}


class EventRequest(BaseModel):
    """画面での操作の記録（実験用）。例：source_open（出典を開いた）、figure_play（図を動かした）、
    understanding（回答ごとの「分かった／一部／分からない」：payload={"level": "yes"|"partial"|"no"}）。"""
    event: str = Field(pattern=r"^[a-z][a-z_]{1,39}$")
    payload: dict[str, Any] = Field(default_factory=dict)
    turn_id: int | None = None


@app.post("/session/event")
def post_event(body: EventRequest, student_id: str = Depends(_auth)):
    if len(json.dumps(body.payload, ensure_ascii=False)) > 4000:
        raise HTTPException(status_code=413, detail="payload が大きすぎます")
    sid = _to_int(student_id)
    ok = store.record_event(sid, body.event, body.payload, turn_id=body.turn_id) if sid is not None else False
    return {"ok": ok}


# ---- 出典の本文と教科書の図（チューター v2） ----
BOOK_DIR = Path(os.environ.get("TUTOR_BOOK_DIR") or (APP_DIR.parent / "data" / "book"))


@app.get("/session/source")
def get_source(uid: str | None = None, line: int | None = None, label: str | None = None,
               _: str = Depends(_auth)):
    """出典の本文。uid（教科書の塊）があれば塊の本文（例題なら解答も）、無ければ教科書の該当行のまわり。"""
    try:
        if uid:
            from v2.units import passage as unit_passage

            return unit_passage(uid)
        if line is None:
            raise HTTPException(status_code=400, detail="uid か line が必要です")
        from v2.source import passage

        return passage(line, label or None)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"塊が見つかりません: {exc}") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="教科書のデータが見つかりません") from exc


@app.get("/session/book-images/{path:path}")
def get_book_image(path: str, _: str = Depends(_auth)):
    """教科書の図。教科書のフォルダの images/ の外は読ませない。"""
    root = (BOOK_DIR / "images").resolve()
    p = (root / path).resolve()
    if root not in p.parents or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".svg") or not p.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(p)


@app.get("/session/aux-figures/{fig_id}")
def get_aux_figure(fig_id: str, _: str = Depends(_auth)):
    """補足の図（事前に作って点検した図の HTML）。対応表にある図だけを返す。画面は sandbox の iframe に入れて出す。"""
    from v2 import auxfig as AX
    p = AX.html_path(fig_id)
    if p is None:
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(p, media_type="text/html; charset=utf-8")


# ---- 教員／管理用（LMS backend が教員権限を確認してから呼ぶ） ----
@app.get("/admin/stats")
def admin_stats(days: int = Query(default=30, ge=1, le=365), course_id: int | None = None, _: None = Depends(_service_auth)):
    return store.teacher_stats(days=days, course_id=course_id)


@app.get("/admin/settings")
def admin_get_settings(_: None = Depends(_service_auth)):
    saved = store.get_settings()
    return {"settings": saved, "effective": {"llm_model": current_model(), "llm_base_url": LLM_BASE_URL,
            "embed_model": getattr(manager._searcher, "embed_model_id", None), "rerank_model": getattr(manager._searcher, "rerank_model_id", None),
            "kb_version_id": store.kb_version_id, "persistence": store.enabled,
            "llm_status": llm_status.snapshot(), "maintenance": llm_status.forced}}


class SettingsRequest(BaseModel):
    llm_model: str | None = Field(default=None, max_length=200)
    page_section_overrides: dict[str, str] | None = None
    maintenance: bool | None = None                              # 手動のメンテナンス（True で、学生に「メンテナンス中」と表示）
    maintenance_message: str | None = Field(default=None, max_length=300)   # 学生に見せる文面（空なら既定）
    updated_by: int | None = None


@app.put("/admin/settings")
def admin_put_settings(body: SettingsRequest, _: None = Depends(_service_auth)):
    """再起動なしで反映し、tutor.settings に保存（次回起動時にも適用）。"""
    changes: dict[str, Any] = {}
    if body.llm_model is not None:
        changes["llm_model"] = body.llm_model.strip()
    if body.page_section_overrides is not None:
        changes["page_section_overrides"] = body.page_section_overrides
    if body.maintenance is not None:
        changes["maintenance"] = bool(body.maintenance)
        changes["maintenance_message"] = (body.maintenance_message or "").strip()
    for k, v in changes.items():
        store.set_setting(k, v, body.updated_by)
    applied = apply_settings(changes)
    return {"ok": True, "applied": applied, "effective_model": current_model(), "llm": llm_status.snapshot()}


def _env_model_choices() -> list[str]:
    return [m.strip() for m in os.environ.get("TUTOR_MODEL_CHOICES", "").split(",") if m.strip()]


@app.get("/admin/models")
def admin_models(_: None = Depends(_service_auth)):
    """管理画面の「モデルの選択」の候補。vllm-manager で起動中のチャットモデルを自動で取る（app/models_catalog.py）。"""
    res = models_catalog.list_models(
        manager_url=deeprag_search.VLLM_MANAGER_URL,
        manager_token=deeprag_search.VLLM_MANAGER_TOKEN,
        gateway_url=LLM_BASE_URL,
        gateway_key=LLM_API_KEY,
        env_choices=_env_model_choices(),
        current=current_model(),
        exclude_ids=set(),
    )
    return {"items": res["items"], "models": [i["id"] for i in res["items"]], "error": res["error"],
            "current": current_model(), "source": res["source"]}


class ModelTestRequest(BaseModel):
    model: str


@app.post("/admin/models/test")
def admin_models_test(body: ModelTestRequest, _: None = Depends(_service_auth)):
    """選んだモデルで、短い質問を1回だけ行い、使えるかを確かめる（保存の前に試せる）。"""
    model = (body.model or "").strip()
    if not model:
        raise HTTPException(status_code=422, detail="model が空です")
    return models_catalog.test_model(
        model, client_factory=deeprag_search.make_llm_client, extra_body=deeprag_search.LLM_EXTRA_BODY
    )


class SectionsRequest(BaseModel):
    pages: list[dict[str, Any]] = Field(default_factory=list)   # [{lesson_page_id, title}]


@app.post("/admin/sections")
def admin_sections(body: SectionsRequest, _: None = Depends(_service_auth)):
    """LMS のページ → KG の節 の対応表（教員ビュー用）。"""
    return {"items": manager.sections.table(body.pages), "sections": manager.sections.sections}


@app.get("/admin/questions")
def admin_questions(
    limit: int = Query(default=100, ge=1, le=1000),
    course_id: int | None = None,
    student_id: int | None = None,
    since: datetime | None = None,
    _: None = Depends(_service_auth),
):
    rows = store.list_questions(limit=limit, course_id=course_id, student_id=student_id, since=since)
    for r in rows:
        if r.get("created_at"):
            r["created_at"] = r["created_at"].isoformat()
    return {"items": rows, "persistence": store.enabled}


@app.get("/admin/experiment_export")
def admin_experiment_export(
    student_ids: str = Query(..., pattern=r"^\d+(,\d+)*$", description="カンマ区切りの users.id"),
    since: datetime | None = None,
    _: None = Depends(_service_auth),
):
    """実験の分析用の書き出し（参加者ごとのターン・操作の記録・👍👎）。LMS backend が管理者権限を確かめてから呼ぶ。"""
    ids = [int(x) for x in student_ids.split(",")][:200]
    out = store.experiment_export(ids, since=since)
    return {"persistence": store.enabled, **jsonable_encoder(out)}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=os.environ.get("TUTOR_HOST", "0.0.0.0"), port=int(os.environ.get("TUTOR_PORT", "8765")))


if __name__ == "__main__":
    main()
