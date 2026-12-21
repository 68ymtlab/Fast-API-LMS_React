"""チューター v2（tutor/core/v2）を、LMS のチューターのサービス（app/main.py）から使うための受け口。

main.py は前の版の TutorSession を前提に書かれている。V2Session は同じ使い方（handle_turn・export_state・
debug_state・summarize_weak_points・answer_length などの属性）を持ち、中で v2.turn.handle_turn を呼ぶ。

返す turn には、前の版の画面がそのまま表示できる項目（reply・clarify・citations・banner など）を埋めたうえで、
v2 の応答を丸ごと "v2" に入れる（新しい画面はこちらを使う）。debug は "v2_debug" に分けて、保存だけする。

使うエンジンは環境変数 TUTOR_ENGINE（v2 / legacy）で切り替える。既定は v2。
"""
from __future__ import annotations

import os
import re
import threading
from typing import Any

from llm_errors import LLMDownAbort

ENGINE = (os.environ.get("TUTOR_ENGINE") or "v2").strip().lower()
_lock = threading.Lock()
_configured = False


def use_v2() -> bool:
    return ENGINE != "legacy"


def _v2():
    """v2 を読み込み、検索器などの部品を 1 回だけ用意する（質問ごとに作り直さない）。"""
    global _configured
    from v2 import turn as v2turn

    with _lock:
        if not _configured:
            v2turn.configure(v2turn.Deps())
            _configured = True
    return v2turn


def warmup() -> None:
    """起動時に検索器を読み込んでおく（最初の質問で待たせない）。"""
    v2turn = _v2()
    try:
        s = v2turn._DEFAULT_DEPS.searcher  # noqa: SLF001
        if callable(getattr(s, "warm", None)):  # 塊の埋め込み（並べ替えの前の絞り込み用）を裏で用意する
            import threading
            threading.Thread(target=s.warm, name="units-warm", daemon=True).start()
    except Exception as exc:  # noqa: BLE001 - 読み込めなくても起動は続ける（最初の質問でもう一度試す）
        print(f"  [v2] 検索器の読み込みに失敗: {type(exc).__name__}: {exc}", flush=True)


# ---------------------------------------------------------------- 状態の保存・復元

def export(state: dict) -> dict:
    return {"engine": "v2", "v2": state}


def restore(state_json: Any, *, continue_conversation: bool) -> dict:
    """保存した状態から v2 の状態を戻す。続きでなければ会話の途中の状態（聞き返し・確認問題など）は持ち越さない。"""
    if not (isinstance(state_json, dict) and state_json.get("engine") == "v2"):
        return {}  # 前の版の状態や空のときは、まっさらから
    st = dict(state_json.get("v2") or {})
    if continue_conversation:
        return st
    keep = {k: st[k] for k in ("gaps", "level_signal", "reveal_pref") if k in st}  # reveal_pref：答えの前の確認で選んだ進め方
    return keep


# ---------------------------------------------------------------- 前の版の画面向けの項目

_FIG_RE = re.compile(r"\[\[\s*fig\s*:[^\]]*\]\]")


def _legacy_reply(resp: dict) -> str:
    """前の版の画面でも読めるように、図の印を外し、計算の手順・確認問題を文に足す。"""
    parts = [_FIG_RE.sub("", resp.get("text_md") or "").strip()]
    steps = resp.get("steps") or []
    if steps:
        lines = []
        for i, st in enumerate(steps, 1):
            ops = "、".join(st.get("ops") or [])
            after = st.get("after_latex") or ""
            lines.append(f"{i}. {st.get('label', '')}" + (f"（{ops}）" if ops else "") + (f"\n$${after}$$" if after else ""))
        parts.append("\n".join(lines))
    cq = resp.get("check_question")
    if cq and cq.get("text_md"):
        parts.append("**確認問題**：" + cq["text_md"])
    return "\n\n".join(p for p in parts if p)


def _legacy_citations(resp: dict) -> list[dict]:
    out = []
    for c in resp.get("citations") or []:
        sec = " ".join(x for x in (str(c.get("sec_no") or ""), str(c.get("sec_title") or "")) if x).strip()
        out.append({"entity_id": c.get("uid"), "section": sec or c.get("label") or "", "type": c.get("label") or "",
                    "excerpt": c.get("sub") or ""})
    return out


def to_turn(resp: dict, debug_state: dict) -> dict:
    """v2 の応答 → main.py が扱う turn（前の版の項目＋v2 の応答そのもの）。"""
    public = {k: v for k, v in resp.items() if k != "debug"}
    options = resp.get("options") or []
    return {
        "engine": "v2",
        "reply": _legacy_reply(resp),
        "state": debug_state,
        "diagnosis": None,
        "clarify": {"prompt": "", "choices": options} if options else None,
        "citations": _legacy_citations(resp),
        "knowledge_mode": {"textbook": "textbook", "partial": "partial", "none": "general"}.get(resp.get("grounding") or "", "textbook"),
        "banner": resp.get("notice") or "",
        "retrieval_path": str((resp.get("debug") or {}).get("route") or ""),
        "turn_class": str(resp.get("kind") or ""),
        "viz": None,
        "planner": None,
        "v2": public,
        "v2_debug": resp.get("debug"),
    }


# ---------------------------------------------------------------- セッション

class _CompatLearner:
    understanding_level = ""
    goal = None
    style = None


class _CompatState:
    """main.py の挨拶（_greeting）が読む項目だけを持つ。"""

    def __init__(self, st: dict):
        self.focus_concept = None
        self.learner_state = _CompatLearner()
        self.raw = st


class V2Session:
    engine = "v2"

    def __init__(self, searcher=None):
        self.searcher = searcher       # 前の版の検索器（v2 は使わない。振り返りの互換のために持つだけ）
        self.v2_state: dict = {}
        self.answer_length: str | None = None
        self.page_context: dict | None = None
        self.learner_evidence: list = []
        self.client = None

    # main.py は「session.state = 復元した状態」と代入するので、v2 の dict か前の版の状態を受け取れるようにする
    @property
    def state(self):
        return _CompatState(self.v2_state)

    @state.setter
    def state(self, value):
        self.v2_state = value if isinstance(value, dict) else {}

    def handle_turn(self, text: str, choice_id: str | None = None, *, matrix: dict | None = None,
                    answer: str | None = None, prefs: dict | None = None, on_progress=None) -> dict:
        v2turn = _v2()
        if not choice_id and matrix is None and answer is None:
            text, reply = page_reference(text or "", self.page_context, first_turn=not (self.v2_state or {}).get("turn"))
            if reply:
                # 「この式の意味は？」：どの式か決まらない。推測で別の式を説明しないよう、選んでもらう（状態は変えない）
                return to_turn({"kind": "short", "text_md": reply, "debug": {"route": "page_reference"}},
                               self.debug_state())
        req = {"text": "" if choice_id else (text or ""), "choice_id": choice_id, "matrix": matrix,
               "answer": answer, "prefs": dict(prefs or {})}
        resp, new_state = v2turn.handle_turn(self.v2_state, req, on_progress=on_progress)
        if resp.get("kind") == "error":
            # v2 は LLM の失敗を応答（kind=error）にして返す。LMS では llm_guard が回路遮断と「メンテナンス中」の表示を
            # 受け持つので、LLM の失敗は例外に戻す（状態は変えない）
            if resp.get("text_md") in (v2turn.MSG_LLM_DOWN, v2turn.MSG_LLM_SLOW):
                dbg = resp.get("debug") or {}
                why = str(dbg.get("error") or resp.get("text_md"))
                # 時間切れ・429 だったことを残す。落とすと llm_guard が故障とみなし、1 人の時間切れで全員に「メンテナンス中」と出る
                raise LLMDownAbort(why) from (TimeoutError(why) if dbg.get("overload") else None)
        self.v2_state = new_state
        return to_turn(resp, self.debug_state())

    def export_state(self) -> dict:
        return export(self.v2_state)

    def debug_state(self) -> dict:
        st = self.v2_state or {}
        pend = st.get("pending") or {}
        return {"engine": "v2", "turn": st.get("turn", 0), "pending": pend.get("type"),
                "phase": "idle" if not pend else str(pend.get("type")), "last_kind": st.get("last_kind"),
                "focus_concept": None, "learner_state": {}}

    def summarize_weak_points(self, turns: list[dict] | None = None, scope: str = "current", truncated: bool = False) -> str:
        """短い振り返り（LLM は使わない）。教科書で見つからなかった質問を挙げる。

        turns（保存した会話の記録）を渡せば、それから数える（前回・全会話を選んでも、いまの会話の状態だけで
        数えていた：Codex のレビュー）。渡さなければ、いまの会話の状態から。
        """
        # いまの会話で記録が読めない（DB を使わない設定など）ときは、会話の状態から数える（「まだ質問がありません」と言わない）
        if turns is not None and (turns or scope != "current"):
            return _summary_from_turns(turns, scope, truncated)
        st = self.v2_state or {}
        gaps = [g.get("question") for g in (st.get("gaps") or []) if g.get("question")]
        n = int(st.get("turn", 0) or 0)
        lines = [f"この会話では {n} 回やり取りしました。"]
        if gaps:
            lines.append("教科書で答えが見つからなかった質問：")
            lines += [f"- {q}" for q in gaps[-5:]]
            lines.append("先生や他の資料でも確かめてみてください。")
        return "\n".join(lines)


# 開いているページの中の 1 つを指す言い方（どれのことかは質問からは決まらない）
_PAGE_ITEM = re.compile(r"(?:この|その|上の|下の)\s*(式|数式|定理|例題|例|図|問題|証明|定義|記号|部分(?!空間)|行(?!列)|変形)|ここ(?:の|で(?!(?:いう|言う))|に|は|って)")
# ページ全体を指す言い方
_PAGE_WHOLE = re.compile(r"この\s*(?:ページ|節|章|単元|セクション)")
_QUOTED = re.compile(r"^「[\s\S]+?」について")       # 本文から選んで引用した質問（画面が付ける形）
_HAS_DATA = re.compile(r"\[\[|[0-9０-９]|\\begin\{|[(（][^)）]*,")


def page_reference(text: str, page: dict | None, *, first_turn: bool) -> tuple[str, str | None]:
    """教科書を開いたまま聞いた質問が、ページの中を指しているとき。(質問, 返す文 or None)。

    v2 はページの本文を読まないので、「このページ」はページの題に置き換えて検索できるようにし、「この式」のように
    ページの中の 1 つを指すときは、どれか分からないので選んでもらう（Codex のレビュー：ページを特定できなかった）。
    会話の 2 回目以降の「この行列」などは前の回答を指すことが多いので、最初の質問だけを見る。
    """
    title = str((page or {}).get("title") or "").strip()
    if not title or not first_turn or _QUOTED.match(text) or _HAS_DATA.search(text):
        return text, None
    if _PAGE_WHOLE.search(text):
        # 置き換えの文は関数で渡す（題に \mathbb などの \ があると、文字列のままでは re.error になった）
        return _PAGE_WHOLE.sub(lambda _m: f"教科書の「{title}」", text, count=1), None
    m = _PAGE_ITEM.search(text)
    if m:
        what = m.group(1) or "部分"
        if what == "図":  # 図は文字として選べない
            return text, ("どの図のことか、質問の文だけでは分かりませんでした。図の番号（例：図 3.2）を書いて質問するか、"
                          "図のまわりの説明の文を選んで（なぞって）から質問してください。")
        return text, (f"どの{what}のことか、質問の文だけでは分かりませんでした。教科書の本文でその{what}を選んで"
                      f"（なぞって）から、もう一度質問してください。選んだ部分を引用して答えます。")
    return text, None


_SCOPE_JA = {"current": "この会話", "previous": "前回の会話", "all": "これまでの会話"}


def _summary_from_turns(turns: list[dict], scope: str, truncated: bool = False) -> str:
    """保存した記録（学生とチューターが交互）から。教科書に答えが無かった・一部だけの回答の前の質問を挙げる。"""
    rows = [dict(t) for t in turns or []]
    asked = [r for r in rows if r.get("role") == "student" and str(r.get("text") or "").strip()]
    where = _SCOPE_JA.get(scope, "この会話")
    if not asked:
        return f"{where}には、まだ質問がありません。"
    gaps: list[str] = []
    last_q = None
    for r in rows:
        if r.get("role") == "student":
            last_q = str(r.get("text") or "").strip()
        elif last_q and r.get("knowledge_mode") in ("general", "partial") and last_q not in gaps:
            gaps.append(last_q)
    # truncated：読み込んだ記録が上限に達した（それより前の質問は数えていない）
    lines = [f"{where}では、直近の記録で {len(asked)} 回質問しました。" if truncated else f"{where}では {len(asked)} 回質問しました。"]
    if gaps:
        lines.append("教科書で答えが見つからなかった（一部だけだった）質問：")
        lines += [f"- {q[:80]}" for q in gaps[-5:]]
        lines.append("先生や他の資料でも確かめてみてください。")
    return "\n".join(lines)


def new_session(searcher=None):
    """エンジンの設定に応じたセッション。"""
    if use_v2():
        return V2Session(searcher=searcher)
    from tutor_session import TutorSession

    return TutorSession(searcher=searcher)


def restore_into(session, state_json: Any, *, same_kb: bool, continue_conversation: bool) -> None:
    """保存した状態を、セッションのエンジンに合わせて戻す。"""
    if getattr(session, "engine", "") == "v2":
        session.state = restore(state_json, continue_conversation=continue_conversation)
        return
    from state_io import restore_state

    session.state = restore_state(state_json, same_kb=same_kb, continue_conversation=continue_conversation)
