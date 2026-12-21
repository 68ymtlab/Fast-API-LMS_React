"""1ターンの処理（tutor_v2 v0）。契約: scratchpad/orca/contract_turn.md

    handle_turn(state, request) -> (response, new_state)

state は呼び出し側がセッションごとに持つ JSON の dict（会話の中だけの状態、設計書 2章）。
"""
from __future__ import annotations

import copy
import json
from concurrent.futures import ThreadPoolExecutor
import os
import re
import threading
import time
import traceback
from contextlib import contextmanager
from types import SimpleNamespace

from llm_errors import LLMDownAbort, describe, is_llm_unavailable, is_overload_signal, is_timeout

from . import calc_tools as CTL
from . import calc_inputs as CI
from . import plan as PL
from . import ground as GR
from . import claim_check as CC
from . import contrast as CTR
from . import answerable as AJ
from . import figplan as FP
from . import figures as FG
from . import auxfig as AX
from . import rules as RL
from . import worked_example as WE
from . import book_example as BX
from . import prompts_v2 as P
from . import calc_flow as CF
from . import check_question as CQ
from . import clarify as CL
from . import generate as G
from . import mathtext as MT
from . import strict_answer as SA
from . import qa_flow as QA
from . import verdict as V
from . import followup as FU
from . import progress as PG
from . import step_help as SH
from . import student_answer as SAN
from . import verify_claims as VC
from .llm import LLM
from .retrieval import build_context, citations, default_searcher, search, sections_for_prompt
from .router import GOAL_TO_ROUTE, classify, normalize, rule_route
from .verify import char_count

MAX_INPUT_CHARS = 2000
HISTORY_KEEP = 12
TIMING_KEYS = ("m1", "retrieval", "extract", "sympy", "generate", "verify", "total")

MSG_LLM_DOWN = "AIサーバーに接続できないため、いまは答えられません。少し待ってからもう一度送ってください。"
MSG_LLM_SLOW = "AIサーバーの応答が遅れていて、答えを作れませんでした。少し待ってからもう一度送ってください。"
MSG_INTERNAL = "内部でエラーが起きて、答えを作れませんでした。言い方を変えてもう一度送ってください。"
MSG_GREETING = "こんにちは。線形代数の質問をどうぞ。行列を書いてもらえれば、計算の手順も示します。"
MSG_OFFTOPIC = "ここでは線形代数の質問に答えています。行列・ベクトル・行列式・固有値などについて聞いてください。"
MSG_EMPTY = "質問を入力してください。"
MSG_TOO_LONG = "長いので、質問を1つに絞ってもらえますか。"
PROBLEM_CALC_NOTE = ("回答の最後に、システムが質問の数そのもので計算した結果（答え・手順・検算）を「この問題の計算」として付ける。"
                     "本文では考え方を説明し、数は書かずに「下の計算」と触れる。質問の問い（はい・いいえ、どちらか など）には本文で答える。")
OFFTOPIC_RESCUE_SCORE = 0.5  # 線形代数でないと判定されても、教科書の塊がこの点数以上なら答える
MSG_CHECK_WORK = ("計算を確かめるので、元の行列（または式）と、あなたの途中式・答えを書いて送ってください。"
                  "行列だけ送ってもらえれば、計算の手順も示します。")
# 「教科書のどこにもない」とは言わない（検索で見つからなかっただけのこともある）。探した結果として伝える
MSG_NOT_IN_TEXTBOOK = "教科書を探しましたが、この質問の答えは見つかりませんでした。以下は一般的な説明なので、先生や他の資料でも確かめてください。"
MSG_FIGURE = "この説明に対応する教科書の図はありません。"
# 計算の問いを、確かめた計算で答えられなかったとき（別の計算に落として誤った「答え」を出さない。5 つ目の 60 問：g002・g013）
MSG_CALC_UNVERIFIED = "この問題の数での計算はシステムで確かめられなかったので、求め方の手順だけ示します。"
YES_RE = re.compile(r"^(?:はい|合って|あって|OK|ok|うん|そう|正しい|大丈夫)")


class Deps:
    """外から差し込める依存（テストでは偽物）。"""

    def __init__(self, llm_client=None, model: str | None = None, searcher=None, compute=None):
        self.llm_client = llm_client
        self.model = model
        self._searcher = searcher
        self._compute = compute

    @property
    def searcher(self):
        if self._searcher is None:
            self._searcher = default_searcher()
        return self._searcher

    def compute(self, problem):
        if self._compute is not None:
            return self._compute(problem)
        from calc.engine import compute

        return compute(problem, timeout_s=3.0)


_DEFAULT_DEPS: Deps | None = None


def configure(deps: Deps | None) -> None:
    """プロセス全体の既定の依存を差しかえる（プレイグラウンドのサーバーやテスト用）。"""
    global _DEFAULT_DEPS
    _DEFAULT_DEPS = deps


def new_state() -> dict:
    return {
        "turn": 0,
        "pending": None,          # clarify / confirm_matrix / request_input / choose_operation
        "check_q": None,          # 出した確認問題（正解を含む。応答には出さない）
        "step_view": None,        # 手順を出した回答の段（画面に出した形と、値を伏せる前の形）。「ここが分からない」が指す
        "step_q": None,           # 「一緒に一手」で出した小さな段（段・番号・値。値は応答に出さない）
        "step_offer": None,       # 「次の 1 つもやる」で出した [段, 番号]（このボタンだけを受ける）
        "clarify_used": [],       # 聞き返した話題
        "last_kind": None,
        "last_answer": None,      # チップ（もっと詳しく・短く）で作り直す元
        "last_problem": None,     # 直前に解いた問題と CalcResult
        "last_clarify": None,     # 直前の聞き返し（残りの切り口のチップ用）
        "level_signal": "novice",
        "history": [],
    }


# 進み具合の表示（画面に出す段階の名前）。キーは ctx.timer のキー。(いまの段階, 終わった段階)
STAGES = {
    "m1": ("質問を読んでいます", "質問を読んだ"),
    "retrieval": ("教科書を探しています", "教科書を探した"),
    "judge": ("教科書に答えが書いてあるか確かめています", "教科書に答えがあるか確かめた"),
    "example": ("説明に使う例を計算しています", "例を計算した"),
    "extract": ("問題の行列を読み取っています", "問題を読み取った"),
    "sympy": ("計算しています", "計算した"),
    "check_question": ("確認問題を用意しています", "確認問題を用意した"),
    "generate": ("回答を書いています", "回答を書いた"),
    "generate_think": ("教科書に答えが無かったので、時間をかけて考えています（1〜3 分かかります）", "考えて書いた"),
    "regenerate": ("確かめで直す所が見つかったので、書き直しています", "書き直した"),
    "retrieval_again": ("教科書に足りない所を探し直しています", "足りない所を探し直した"),
    "judge_again": ("探し直した結果を確かめています", "探し直した結果を確かめた"),
    "verify": ("数・用語・図の説明を確かめています", "確かめた"),
    "claim_check": ("回答の文を 1 つずつ確かめています", "回答の文を確かめた"),
    "claim_fix": ("誤りのある文を直しています", "誤りのある文を直した"),
    "ground": ("教科書と照らし合わせて確かめています", "教科書と照らし合わせた"),
    "verdict": ("質問の考えが正しいかを先に確かめています", "考えが正しいか確かめた"),
    "verify_claims": ("書いた回答の数学を確かめています", "回答の数学を確かめた"),
    "entail": ("回答の文が教科書・計算から言えるかを確かめています", "文の根拠を確かめた"),
    "qa_subs": ("質問を小さな問いに分けています", "小さな問いに分けた"),
    "qa_answer": ("小さな問いに教科書だけで答えています", "教科書で答えた"),
    "qa_compose": ("説明を組み立てています", "説明を組み立てた"),
    "qa_example_walk": ("教科書の例をたどっています", "教科書の例をたどった"),
    "qa_impl": ("説明の「ならば」の向きを確かめています", "向きを確かめた"),
    "cover": ("質問の問いにすべて答えたか確かめています", "問いに答えたか確かめた"),
    "fill": ("答えていない問いを書き足しています", "答えていない問いを書き足した"),
}


class Ctx:
    def __init__(self, state: dict, deps: Deps):
        self.state = state
        self.deps = deps
        self.llm = LLM(deps.llm_client, deps.model)
        self.debug: dict = {"route": "other", "type_json": {}, "ambiguity": {}, "extraction": {}, "calc_result": {},
                            "verify": {}, "char_count": 0, "timings_ms": {k: 0 for k in TIMING_KEYS},
                            "retrieval": []}
        self.t0 = time.monotonic()
        self.prefs: dict = {}
        self.on_progress = None  # 進み具合を受け取る関数（画面に段階を出す）。無ければ何もしない
        self.thinking = False  # 説明を考えさせて書くか（教科書に答えが無い・一部だけのとき。進み具合の表示を変える）
        self._n_generate = 0
        self._n_stage: dict[str, int] = {}
        # 数の防火壁が確かめ済みとして通した行列（コードの結果・質問の行列）。回答を返す直前の積・名前の行列の書き直し
        # （_finish）がこれを書きかえないように持っておく（g046：防火壁の後の書き直しが、正しい行列を誤った行列にした）
        self.verified_keys: set | None = None
        self.first_ranking: list[str] = []  # 最初の検索の並び（qa の流れが上位の塊を材料に必ず入れる）
        # 聞かれたことだけに答える回答（strict_answer）：本文の [[quote:qa]] の中身（教科書の原文）。返す直前に表示する
        self.quotes: dict = {}
        # 会話の途中で発言を書き直したとき（followup.py）の、学生の発言そのもの。学生が書いた答え・計算の途中・「計算したら」を
        # コードで読む判定（次の一手・解の 1 つ・学生の式のなぞり）は、書き直した文ではなくこれを読む（r17：書き直しの言い回しで
        # 判定が逆になる）
        self.said: str | None = None
        self._time_lock = threading.Lock()  # 検索を同時に流すので、時間の足し算を 1 つずつにする

    def inline_figures(self) -> bool:
        return bool(self.prefs.get("inline_figures", True))

    def hidden_figures(self) -> set[str]:
        return {str(x) for x in (self.prefs.get("hidden_figures") or [])}

    def add_time(self, key: str, ms: int) -> None:
        with self._time_lock:
            t = self.debug["timings_ms"]
            t[key] = t.get(key, 0) + int(ms)

    def progress(self, key: str) -> None:
        """段階が始まったことを知らせる。知らせる先の失敗で回答を止めない。"""
        if key == "generate":
            self._n_generate += 1
            if self._n_generate >= 2:  # 2回目からは書き直し（確かめで直す所が見つかった。考えた下書きは直すだけ）
                key = "regenerate"
            elif self.thinking:
                key = "generate_think"
        elif key in ("retrieval", "judge"):
            n = self._n_stage[key] = self._n_stage.get(key, 0) + 1
            if n >= 2:  # 教科書に一部しか無いときの探し直し
                key = f"{key}_again"
        if not self.on_progress or key not in STAGES:
            return
        now, done = STAGES[key]
        try:
            self.on_progress({"type": "stage", "key": key, "label": now, "done_label": done,
                              "elapsed_ms": int((time.monotonic() - self.t0) * 1000)})
        except Exception:  # noqa: BLE001 - 表示の失敗は回答に影響させない
            pass

    def draft(self, text: str, attempt: int) -> None:
        """書いている途中の回答（まだ確かめていない下書き）を画面に送る。図の印と例の数の置き場所は伏せる。"""
        if not self.on_progress:
            return
        t = re.sub(r"\[\[\s*(?:fig|quote|引用)\s*[:：][^\]]*\]\]", "", text or "")
        t = re.sub(r"\{\{[^}]*\}\}", "…", t)
        try:
            self.on_progress({"type": "draft", "attempt": attempt, "text": t,
                              "elapsed_ms": int((time.monotonic() - self.t0) * 1000)})
        except Exception:  # noqa: BLE001 - 表示の失敗は回答に影響させない
            pass

    @contextmanager
    def timer(self, key: str):
        self.progress(key)
        t0 = time.monotonic()
        try:
            yield
        finally:
            self.add_time(key, (time.monotonic() - t0) * 1000)

    def retrieve(self, query: str, *, top_k: int = 5, decompose: bool = False, extra_queries: list[str] | None = None) -> dict:
        with self.timer("retrieval"):
            hit = search(self.deps.searcher, query, top_k=top_k, decompose=decompose, extra_queries=extra_queries)
        rec = {"query": query, "top_k": top_k, "sections": [r.get("section", "") for r in hit["results"]],
               "scores": [round(float(r.get("rerank_score") or 0), 3) for r in hit["results"]]}
        fb = (hit.get("prefilter") or {}).get("fallback")
        if fb:  # 絞り込みが使えず全塊を並べ替えた（埋め込みの API の故障・混雑に気づけるように）
            rec["prefilter_fallback"] = fb
            print(f"  [retrieval] 絞り込みを使わず全塊を並べ替えました: {fb}"[:300], flush=True)
        self.debug["retrieval"].append(rec)
        return hit

    def retrieve_many(self, queries: list[str], **kw) -> list:
        """いくつもの検索を同時に流す。戻り値は queries と同じ順の、検索結果か例外（呼ぶ側が今までどおり 1 つずつ扱う）。
        検索 1 回は教科書の全塊（338 個）を並べ替えるので 1.3〜2.7 秒かかり、語ごとに順に流すと語の数だけ待った
        （「行列式ってそもそも何？」で概念の語 3 つの検索が順に 4 秒、小問の探し直し 2 つが順に 3 秒）。結果は順に流したときと同じ。"""
        def one(q):
            try:
                return self.retrieve(q, **kw)
            except Exception as exc:  # noqa: BLE001 - 呼ぶ側が今までどおり扱う
                return exc
        qs = list(queries)
        if len(qs) <= 1:
            return [one(q) for q in qs]
        with ThreadPoolExecutor(min(len(qs), 4), thread_name_prefix="tutor-search") as ex:
            return list(ex.map(one, qs))

    def response(self, kind: str, text_md: str, **kw) -> dict:
        resp = {
            "kind": kind,
            "text_md": text_md,
            "echo": kw.get("echo"),
            "steps": kw.get("steps") or [],
            "options": kw.get("options") or [],
            "allow_free_text": kw.get("allow_free_text", True),
            "check_question": kw.get("check_question"),
            "chips": (kw.get("chips") or [])[:2],
            "citations": kw.get("citations") or [],
            "figures": kw.get("figures") or [],
            "grounding": kw.get("grounding"),
            "notice": kw.get("notice"),
            "debug": self.debug,
        }
        return resp

    def short(self, text: str, reason: str = "") -> dict:
        if reason:
            self.debug["short_reason"] = reason
        return self.response("short", text)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def handle_turn(state: dict, request: dict, deps: Deps | None = None, on_progress=None) -> tuple[dict, dict]:
    """Returns (response, new_state). state is a plain JSON-serialisable dict kept by the caller per session.
    on_progress: 段階が始まるたびに {"type": "stage", "key", "label", "done_label", "elapsed_ms"} を受け取る関数（任意）。"""
    base = new_state()
    base.update(copy.deepcopy(state or {}))
    deps = deps or _DEFAULT_DEPS or Deps()
    ctx = Ctx(base, deps)
    ctx.on_progress = on_progress
    req = dict(request or {})   # 入力欄の行列を文に書き込んだとき、_dispatch が text を書き換える（記録にも書き込んだ文を残す）
    ctx.prefs = dict(req.get("prefs") or {})
    try:
        resp = _dispatch(ctx, req)
        if req.get("choice_id") not in NO_GATE_CHOICES and not (req.get("answer") is not None and str(req.get("answer")).strip()):
            # ボタン（読み取りの確認・操作の選択・聞き返しの選択肢）から出た計算の答えも通す（astra6.3 の見直し：素通りしていた）
            resp = _reveal_gate(ctx, resp)
        ctx.debug.pop("progress_spec", None)  # 預けなかったときの残り（記録に行列を残さない）
        resp = _with_hold_buttons(ctx, resp)
    except LLMDownAbort as exc:
        resp = _error(ctx, MSG_LLM_DOWN, exc)
        return _finish(ctx, resp, req, keep_state=state)
    except Exception as exc:  # noqa: BLE001
        if is_timeout(exc):
            resp = _error(ctx, MSG_LLM_SLOW, exc)
        elif is_llm_unavailable(exc):
            resp = _error(ctx, MSG_LLM_DOWN, exc)
        else:
            resp = _error(ctx, MSG_INTERNAL, exc)
            ctx.debug["traceback"] = traceback.format_exc()[-2000:]
        return _finish(ctx, resp, req, keep_state=state)
    return _finish(ctx, resp, req)


def _error(ctx: Ctx, msg: str, exc: BaseException) -> dict:
    ctx.debug["error"] = describe(exc)
    ctx.debug["overload"] = is_overload_signal(exc)  # 時間切れ・429：落ちているのではなく混み合っている可能性（受け口が使う）
    return ctx.response("error", msg)


def _finish(ctx: Ctx, resp: dict, req: dict, keep_state: dict | None = None) -> tuple[dict, dict]:
    if resp.get("text_md"):
        resp["text_md"] = MT.tidy(resp["text_md"])  # 数式の中の日本語を \text{} に
        resp["text_md"] = MT.textbook_terms(resp["text_md"])  # ランク→階数、\det A → |A| など
        fixed: list = []
        vk = ctx.verified_keys
        keep = (lambda body: WE._mat_key(body) in vk) if vk else None  # 防火壁を通った確かめ済みの行列は書きかえない
        resp["text_md"] = MT.fix_products(resp["text_md"], fixed, keep)  # モデルが自分で計算した行列の積の誤りを直す
        resp["text_md"] = MT.fix_named(resp["text_md"], fixed, keep)  # 名前を付けた行列の BA・|A|・A⁻¹ の値も確かめる
        if fixed:
            ctx.debug["fixed_products"] = fixed
        # 教科書の原文の引用は、数式の整形・積の直しの後に入れる（整形が原文の値を書きかえないように：codex_safety_proposal の指摘）
        resp["text_md"] = SA.render(resp["text_md"], ctx.quotes)
        lead = resp.pop("_lead", None)
        if lead:  # 前の発言につないだときの受け取り方の 1 行（数式の直しの対象にしない）
            resp["text_md"] = lead + "\n\n" + resp["text_md"]
        try:
            from . import units as UN
            refs = UN.refs_in(resp["text_md"])
        except Exception:  # noqa: BLE001  教科書の塊が読めなくても回答は返す
            refs = []
        if refs:
            resp["refs"] = refs
    ctx.debug["timings_ms"]["total"] = int((time.monotonic() - ctx.t0) * 1000)
    if not ctx.debug.get("char_count"):
        ctx.debug["char_count"] = char_count(resp.get("text_md", ""))
    ctx.debug["llm_calls"] = list(ctx.llm.calls)
    ctx.debug["pending_after"] = (ctx.state.get("pending") or {}).get("type")
    resp.pop("_lead", None)
    if keep_state is not None:      # 失敗したターンは状態を変えない
        st = new_state()
        st.update(copy.deepcopy(keep_state or {}))
        return resp, st
    st = ctx.state
    if resp.get("steps"):
        if not ctx.debug.get("step_view_set"):
            SH.record(st, resp["steps"], None, resp.get("echo"))  # 手順を出した：次の「ここが分からない」が指す段
    elif not str(ctx.debug.get("route") or "").startswith("step_") and ctx.debug.get("route") != "check_answer" \
            and ctx.debug.get("short_reason") not in ("empty", "too_long"):
        # 新しい質問に答えた：前の手順の段は指さない。確認問題の答え・空の入力では残す（「一緒に一手」の欄に数を入れたあと、
        # 確認問題の経路に回ったターンで段が消え、「言葉で説明して」が「どの段か分かりません」になった：2026-12-21 の 18 会話）
        st.pop("step_view", None)
        st["step_q"] = None
    if ctx.debug.get("route") == "check_answer":
        # 確認問題の答えに移った：「やってみよう」の問いは閉じる（確認問題をやり直して打った数が、見えない「やってみよう」の
        # 問いで「惜しいです」になった：2026-12-21 astra6.3 の再レビュー）。段の指し先（step_view）は残す
        st["step_q"] = None
    # 「一緒に一手」のやりとりの中か（次のターンの数をどこに回すかに使う）。外に出たら「次の 1 つもやる」は受けない
    st["step_mode"] = str(ctx.debug.get("route") or "").startswith("step_")
    if not st["step_mode"]:
        st["step_offer"] = None
    if not ctx.debug.get("qa_base_set"):  # 注文（別の例・やさしく…）が指せるのは、直前の教科書の説明だけ
        st.pop("qa_base", None)
    st["turn"] = int(st.get("turn", 0)) + 1
    st["last_kind"] = resp["kind"]
    if (str(ctx.debug.get("route") or "").startswith("step_") and resp.get("kind") == "answer" and not resp.get("check_question")
            and _check_active(st)):
        # 「この段を教えて」の応答にも、答えていない確認問題の欄を付け直す（欄は最新の発言にしか出ないので、押すと確認問題に
        # 答えられなくなった：2026-12-21 の画面の確認）
        resp["check_question"] = CQ.public_view(st["check_q"])
    st["last_cq"] = str((resp.get("check_question") or {}).get("id") or "")  # このターンで出した答えの欄（次の答えの行き先）
    user_txt = (getattr(ctx, "chip_text", None) or req.get("text") or req.get("answer") or req.get("choice_id")
                or (_grid_text(req.get("matrix")) if req.get("matrix") else ""))
    hist = list(st.get("history") or [])
    user_row = {"role": "user", "text": str(user_txt)[:300]}
    tj = ctx.debug.get("type_json") or {}
    if resp["kind"] == "answer" and tj.get("is_linear_algebra") and tj.get("search_query"):
        # 次の続きの発言が話題の語を持たないときに使う（_prev_topic）。前の話題を足した検索語は、足した話題だけを残す（重ねない）
        user_row["topic"] = str(ctx.debug.get("followup_prev_topic") or tj["search_query"])[:80]
    if ctx.debug.get("redo"):  # 注文（別の例・やさしく…）の発言は、次の続きのつなぎ先にしない（話題の語が無い：会話 48）
        user_row["redo"] = True
    if resp.get("followup_question"):  # 書き直した質問も残す（次の書き直しが、前の問題の数をここから拾える）
        user_row["asked"] = str(resp["followup_question"])[:FU.MAX_OUT]
    hist.append(user_row)
    hist.append({"role": "assistant", "kind": resp["kind"], "text": FU.strip_lead(resp.get("text_md", ""))[:300]})
    st["history"] = hist[-HISTORY_KEEP:]
    return resp, st


def _grid_text(m) -> str:
    """入力欄から送った行列を、会話の記録に残す形（[[1,2],[3,4]]）。学生が入れた行列なので、あとで続きの質問につないでよい。"""
    if isinstance(m, dict):  # 画面の入力欄は {"name", "rows", "operation"} で送る（r22）
        m = m.get("rows")
    try:
        rows = [[str(x).strip() for x in r] for r in m]
        if rows and all(rows) and all(len(r) == len(rows[0]) for r in rows):
            return "[[" + "],[".join(",".join(r) for r in rows) + "]]"
    except (TypeError, AttributeError):
        pass
    return "[matrix]"


def _check_active(st: dict) -> bool:
    cq = st.get("check_q")
    return bool(cq) and not cq.get("solved") and not cq.get("revealed")  # 解き方を見せた後は答えとして受けない


def _dispatch(ctx: Ctx, req: dict) -> dict:
    st = ctx.state
    text = (req.get("text") or "").strip()
    choice = req.get("choice_id")
    matrix = req.get("matrix")
    answer = req.get("answer")
    if text and len(text) > MAX_INPUT_CHARS:
        return ctx.short(MSG_TOO_LONG, "too_long")
    if choice:
        return _handle_choice(ctx, str(choice), text)
    if answer is not None and str(answer).strip():
        # 欄の答えは、その欄を出した問い（answer_to：画面が送る問いの id）に回す。id が無い古い画面は、待っている問いに
        # 今の画面は id を送らないので、直前のターンで出した欄の id（last_cq）で決める（欄が出るのは最新のターンだけ）
        to = str(req.get("answer_to") or st.get("last_cq") or "")
        if to.startswith("step") and to != SH.open_box_id(st):  # 前の欄・終わった欄の答え
            return SH.stale_response(ctx, buttons=_step_buttons(st))
        cqs = st.get("check_q") or {}
        if to and not to.startswith("step") and _check_active(st) and to != cqs.get("id"):
            # 前の問題の確認問題の欄（画面が id を送るとき）：今の確認問題として採点しない
            ctx.debug["route"] = "check_stale"
            return ctx.response("answer", "その欄は前の確認問題のものなので、採点していません。いまの確認問題は下の欄です。",
                                check_question=CQ.public_view(cqs))
        if st.get("step_q") and (not to or to.startswith("step")):
            return SH.grade_response(ctx, str(answer), buttons=_step_buttons(st))
        return CF.grade_answer(ctx, str(answer))
    if matrix:
        merged = CF.grid_into_text(matrix, text, st.get("pending"))
        if merged is None:
            return CF.from_grid(ctx, matrix, text)
        # 入力欄の行列を文に書き込んだ質問として、ふつうの経路で答える
        ctx.debug["grid_into_text"] = merged[:300]
        text = merged
        req["text"], req["matrix"] = merged, None
    if not text:
        return ctx.short(MSG_EMPTY, "empty")

    pend = st.get("pending") or {}
    ptype = pend.get("type")
    if ptype == "reveal_choice" and (_REVEAL_HINT.fullmatch(_choice_text(text)) or _REVEAL_ANSWER.fullmatch(_choice_text(text))):
        return _reveal_choice(ctx, "reveal_hint" if _REVEAL_HINT.fullmatch(_choice_text(text)) else "reveal_answer")
    if ptype == "outside_consent" and len(text) <= 16 and (_CONSENT_NO.match(normalize(text)) or _CONSENT_YES.match(normalize(text))):
        return _consent_choice(ctx, not _CONSENT_NO.match(normalize(text)))
    if ptype == "confirm_matrix" and YES_RE.match(normalize(text)) and len(text) <= 12:
        return CF.confirm(ctx, True)
    if ptype == "confirm_matrix":
        # 入力欄で直した行列だけを送ってきた（画面は行列を「A = [[…]]、」の文で送る）：求める操作はそのまま、行列だけ直す
        # 直すのは行列 1 つだけの問題のときに限る（A と b、A と B などに分かれた問題を 1 つの行列で作り直すと右辺などが消える）
        # 1 次独立などのベクトルの組（matrices の "vectors"、行がベクトル）も外す（行列にすると列をベクトルと読む）
        prob = pend.get("problem") or {}
        mats = prob.get("matrices") or {}
        single = len(mats) == 1 and "vectors" not in mats and not prob.get("vectors") and not prob.get("params")
        only = CF.only_matrix(text) if single else None
        if only:
            return CF.from_grid(ctx, only, "")
    if ptype in ("request_input", "choose_operation"):
        r = CF.from_pending_text(ctx, text)
        if r is not None:
            return r
    if SH.parse_number(text) is not None:
        last = str(st.get("last_cq") or "")
        if st.get("step_q") and (not last or last.startswith("step")):
            return SH.grade_response(ctx, text, buttons=_step_buttons(st))  # 「一緒に一手」の数を欄でなく文で送った
        offer = st.get("step_offer")
        if st.get("step_mode") and offer:
            # 「一緒に一手」が済んだ直後に数だけ：次の成分のつもりか、確認問題の答えか分からない（次の成分のつもりの数が、
            # 別の問いの「値が違います」になった：2026-12-21 astra6.3 のレビュー）。採点せず、出せるものだけを示す。
            # 確認問題の欄は前のターンの欄が使えなくなるので、ここでもう一度出す（欄の無い案内をしていた：再レビュー）
            ctx.debug["route"] = "step_help"
            opts = [{"id": f"{SH.NEXT}{offer[0]}:{offer[1]}", "label": "次の 1 つもやる"}] + _step_buttons(st)
            if _check_active(st):
                return ctx.response("answer", "どちらの答えか分からなかったので、採点していません。確認問題の答えなら、下の欄に入れてください。"
                                    "「やってみよう」の続きなら「次の 1 つもやる」を押してください。", options=opts,
                                    check_question=CQ.public_view(st["check_q"]))
            return ctx.response("answer", "いまは「やってみよう」の問いが出ていません。次の 1 つをやるなら「次の 1 つもやる」を押してください。",
                                options=opts)
    stuck = SH.stuck_step(st, text)
    if stuck is not None:
        return SH.help_response(ctx, stuck, buttons=_step_buttons(st))
    if _check_active(st) and CQ.looks_like_answer(st["check_q"], text):
        last = str(st.get("last_cq") or "")
        if st.get("step_q") and (not last or last.startswith("step")):
            # 前のターンで出したのは「やってみよう」の欄：確認問題の答えか分からないので採点せず、今の問いを出し直す
            # （「0です」が前の確認問題の「値が違います」になり、やってみようも閉じた：2026-12-21 astra6.3 のレビュー）
            return SH.which_answer_response(ctx, buttons=_step_buttons(st))
        return CF.grade_answer(ctx, text)
    # 待ちへの返事ではない → 新しい質問（前の聞き返し・確認は捨てる）
    if ptype:
        ctx.debug["dropped_pending"] = ptype
    st["pending"] = None
    asked = _followup_question(ctx, text)
    to_check = bool(asked) and (ctx.debug.get("followup") or {}).get("use") == [0]
    redo = None if to_check else _redo_request(ctx, text)
    if redo:
        return _answer_redo(ctx, redo)
    if to_check:
        # 確かめの問題につないだ：ふつうの答えとして値が出るので、その確かめの問題は「答えを見せた」にする（採点で「正解」に
        # しない：r21）
        st["check_q"]["revealed"] = True
    if asked:
        # 学生の答え・途中を読むコードは、今の発言そのものだけを読む。前の発言をつなぐと、前の発言の値・状態で今の判定が
        # 黙ったり、学生がもう済ませた手順を次の一手と言ったりする（r19・r20）。値が前の発言にしかなければ何も言わない
        ctx.said = text
    resp = _route_text(ctx, asked or text)
    if asked and resp.get("text_md") and resp.get("kind") in ("answer", "short"):
        # 先頭の 1 行は _finish の数式の直し（fix_named・fix_products）のあとで付ける。前に付けると、この行に写した前の発言の
        # 行列（同じ名前の古い A）を名前の定義として拾い、本文の正しい値を書きかえる（r22）
        resp["_lead"] = FU.lead_line(asked, check=to_check)
        resp["followup_question"] = asked
    return resp


# ---------------------------------------------------------------------------
# 直前の説明への注文（別の例で・もっとやさしく・もう一回・もっと詳しく）
# 2026-12-18：「教科書の例以外で説明して」「もっとわかりやすく解説して」を新しい質問として検索し直し、「教科書に無い」と同意を
# 求めたり、つなぎ先の発言に話題の語が無くて話題が飛んだりした（会話 48）。注文は検索し直さず、前の説明の材料のまま出し方を変える
# （Codex の意見：注文が指せるのは直前の教科書の説明 1 件だけ。新しい数・式・理由・正誤・別の話題があれば新しい質問）
# ---------------------------------------------------------------------------

REDO_LEAD = {"example": "教科書にない数で計算した例を出します", "simpler": "やさしく書き直します",
             "again": "別の言い方で書き直します", "detail": "詳しく書き直します"}
QA_BASE_SENT_CHARS = 6000  # 前の説明の材料として残す教科書の文の字数の上限（状態は会話ごとに DB に保存される）
# 注文の言葉（これを除いて残った内容の語が、前の説明・前の質問にすべてあるときだけ注文とみなす。2026-12-18 の確かめ：
# 「もっと丁寧に、転置との違いも」をモデルが「詳しく」の注文とし、転置との違いを落とした。新しい内容の語があれば新しい質問）
_REDO_WORDS = re.compile(
    r"教科書|例題|具体例|具体的|例|別|他|数値|数字|数|本|載|以外|一回|一度|一組|一つ|一段|一歩|段階|順番|言い換|言いかえ|言い方|"
    r"説明|解説|教|見|出|書|丁寧|詳|簡単|易|優|分|理解|難|噛|砕|少|回|組|度|段|歩|今|前|先|続|残|足|全部|全然|意味不明|"
    r"ステップ|パターン|サンプル|もう|もっと")
_CONTENT_RUN = re.compile(r"[一-龥々〆ァ-ヶーA-Za-zＡ-Ｚａ-ｚ0-9０-９]+")


def _redo_words_ok(text: str, base: dict) -> bool:
    """注文の言葉を除いて残る内容の語（漢字・カタカナ・英数字のまとまり）が、前の質問・前の説明にすべて出ているか。"""
    rest = _CONTENT_RUN.findall(_REDO_WORDS.sub(" ", text or ""))
    seen = "\n".join([str(base.get("question") or ""), str(base.get("said") or ""), str(base.get("expl") or "")])
    return all(w in seen for w in rest)


_NOT_BOOK = re.compile(r"教科書(?:の例)?(?:以外|じゃな|では?な|に(?:な|載って(?:な|い?な)))|教科書にない数|別の例|他の例|ほかの例")


def _redo_request(ctx: Ctx, text: str) -> str | None:
    """直前の説明への注文なら、その種類。書き直しのモデルが redo と答え、直前のターンが教科書の説明で、
    発言に新しい数・行列が無いときだけ（迷う発言は新しい質問として今までどおり答える）。"""
    fu = ctx.debug.get("followup") or {}
    kind = fu.get("redo_kind")
    if fu.get("act") != "redo" or kind not in REDO_LEAD:
        return None
    base = ctx.state.get("qa_base")
    if not isinstance(base, dict) or CTL.has_data(text):
        return None
    if not _redo_words_ok(text, base):
        fu["redo_rejected"] = "new_words"
        return None
    if base.get("calc") and kind != "example" and not base.get("calc_md"):
        fu["redo_rejected"] = "has_calc"
        return None
    return kind


def _example_plan(ctx: Ctx, ex: dict | None) -> dict | None:
    """この回答で作った（出さなかったものも含む）計算の例の操作と入力。次の「別の例で」に使う。"""
    if ex is not None:
        p = ex["problem"]
        return {"operation": p.operation, "matrices": p.matrices, "vectors": p.vectors}
    plan = ((ctx.debug.get("worked_example") or {}).get("worked_example") or {}).get("plan") or {}
    if plan.get("use_example") and plan.get("operation") not in (None, "none"):
        return {"operation": plan["operation"]}
    return None


def _qa_base(question: str, route: str, answers: list[dict], sents: list, cites: list, ex_plan: dict | None,
             said: str = "", expl: str = "") -> dict:
    """注文（別の例・やさしく…）に答えるために残す、教科書の説明の材料。教科書から答えた小問と、その小問が拠った塊の文だけ。"""
    ans = [{k: a.get(k) for k in ("ask", "q", "answer", "cite", "silent", "calc", "reason_stated", "kind")}
           for a in answers if not a.get("silent")]
    units = {c.rsplit("-", 1)[0] for a in ans for c in a.get("cite") or []}
    kept, n = [], 0
    for sid, s, _r in sents:
        if sid.rsplit("-", 1)[0] in units and n + len(s) <= QA_BASE_SENT_CHARS:
            kept.append([sid, s])
            n += len(s)
    return {"question": question[:FU.MAX_OUT], "said": (said or question)[:300], "expl": expl[:2000], "route": route,
            "answers": ans, "sents": kept, "cites": cites, "ex_plan": ex_plan}


def _redo_material(base: dict) -> tuple[list, list[dict]]:
    """残した材料から、説明を書くときの教科書の文（塊は教科書のデータから引き直す）と小問の答え。"""
    from . import units as UN

    sents = []
    for sid, s in base.get("sents") or []:
        try:
            r = UN.result(sid.rsplit("-", 1)[0])
        except Exception:  # noqa: BLE001 - 塊が引けなければ、その文は使わない
            continue
        if r:
            sents.append((sid, s, r))
    return sents, [dict(a) for a in base.get("answers") or []]


_TOOL_OP = {"linear_system": "solve"}


def _calc_op(plan: dict | None) -> str:
    """この回答でした計算の種類（計算の例を作れる種類だけ）。前の回答に例の案が無いときの「別の例で」に使う。"""
    for d in (plan or {}).get("done") or []:
        op = (d.get("args") or {}).get("operation") if d.get("tool") == "matrix_op" else _TOOL_OP.get(d.get("tool") or "")
        if op and op in WE.available_ops():
            return op
    return ""


_SWEEP = re.compile(r"掃き出し|行基本変形|A\s*&?\s*\|\s*&?\s*E|A\s*\\mid\s*E")


def book_method(op: str, size: int, src: str) -> str | None:
    """説明に使った教科書の例が、どのやり方で解いているか（ヒントの手順をそのやり方にそろえる）。読み取れなければ None
    （教科書の外の説明や、やり方が混ざった例は、計算の仕組みのいつものやり方のまま：2026-12-18 利用者）。"""
    if not src:
        return None
    if op == "inverse" and size == 2 and re.search(r"ad\s*[-−]\s*bc", src) and not _SWEEP.search(src):
        return "formula"
    if op == "inverse" and re.search(r"余因子", src) and not _SWEEP.search(src):
        return "cofactor"
    if op == "det" and size == 3 and re.search(r"サラス", src):
        return "sarrus"
    return None


def _book_method_tool(plan: dict | None, tool, src: str) -> tuple:
    """預ける計算を、教科書の例のやり方で計算し直したものと、そのやり方。そろえる必要が無い・できなければ (元の計算, None)。"""
    d = next((d for d in (plan or {}).get("done") or [] if d.get("result") is tool), None)
    if not d or d.get("tool") != "matrix_op":
        return tool, None
    args = dict(d.get("args") or {})
    A = args.get("A")
    m = book_method(str(args.get("operation") or ""), len(A) if isinstance(A, list) else 0, src)
    if not m or args.get("method") == m:
        return tool, None
    try:
        return CTL.matrix_op(**{**args, "method": m}), m
    except Exception:  # noqa: BLE001 - 計算し直せなければ元のやり方のまま
        return tool, None


def _same_input(p, tools: list) -> bool:
    """例の入力（行列・ベクトル）が、学生の問題の計算の入力と同じか（式で書いた連立方程式は、文の数の並びでは見分けられない）。"""
    key = lambda q: (json.dumps(q.matrices or {}, sort_keys=True), json.dumps(q.vectors or {}, sort_keys=True))  # noqa: E731
    for t in tools:
        q = (getattr(t, "extra", None) or {}).get("problem")
        if q is not None and (q.matrices or q.vectors) and key(q) == key(p):
            return True
    return False


def _hold_example(ctx: Ctx, plan: dict | None, question: str) -> dict | None:
    """答えを預けたときの、やり方を見せる例：学生の問題と同じ計算を、学生の問題に無い数で（数はすべて計算エンジン）。"""
    op = _calc_op(plan)
    if not op:
        return None
    mats = next(({k: v for k, v in (d.get("args") or {}).items() if k in ("A", "B") and isinstance(v, list)}
                 for d in (plan or {}).get("done") or [] if d.get("tool") == "matrix_op"), {})
    shown = set(ctx.state.get("shown_figs") or [])
    try:  # first は大きさをそろえるためだけ（学生の行列そのものは not_in で外れる）
        # 式で書いた連立方程式は、文の数の並びに行列の成分の並びが出ない：学生の行列の成分も not_in に入れて外す
        own = " ; ".join(" ".join(str(x) for r in M for x in r) for M in mats.values())
        held = tuple(a for d in (plan or {}).get("done") or []
                     for a in [getattr((getattr(d.get("result"), "extra", None) or {}).get("result"), "answer", "")] if a)
        # 式で書いた連立方程式は plan の行列にも出ないので、文から係数行列・拡大係数行列を作って外す（Opus のレビュー：
        # 見せた例を除いた残りの候補が、学生の連立方程式そのものだった）
        return WE.variant(ctx, op, avoid=shown, first={"matrices": mats, "vectors": {}} if mats else None,
                          not_in=question + "\n" + own + _system_numbers(question), avoid_answers=held)
    except Exception as exc:  # noqa: BLE001 - 例が作れなくても回答は返す
        ctx.debug.setdefault("warnings", []).append(f"hold example failed: {type(exc).__name__}"[:120])
        return None


def _variant_example(ctx: Ctx, base: dict) -> dict | None:
    """前の説明に合う計算の例を、この会話でまだ見せていない数で作る（数はすべて計算エンジン）。"""
    plan = base.get("ex_plan") or ({"operation": base["calc_op"]} if base.get("calc_op") else {})
    op = plan.get("operation")
    if not op:  # 前の回答で例を作らず計算もしていなければ、前の質問から操作と例を決める（約 2〜3 秒）
        side = _ExampleCtx(ctx)
        try:
            ex = WE.build(side, base["question"])
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001
            ctx.debug.setdefault("warnings", []).append(f"redo example plan failed: {type(exc).__name__}"[:120])
            ex = None
        ctx.debug["redo_example_plan"] = side.debug
        if ex is None:
            return None
        p = ex["problem"]
        plan = {"operation": p.operation, "matrices": p.matrices, "vectors": p.vectors}
        base["ex_plan"] = plan
        op = p.operation
    shown = set(ctx.state.get("shown_figs") or [])
    first = {"matrices": plan.get("matrices") or {}, "vectors": plan.get("vectors") or {}} if plan.get("matrices") else None
    said = "\n".join([str(base.get("question") or ""), str(base.get("said") or "")])
    talk = said + "\n" + str(base.get("expl") or "")
    prefer = ("no_solution" if re.search(r"解(?:なし|が(?:ない|無い|存在しない))|0\s*=\s*1|矛盾", talk)
              else "infinite_solutions" if re.search(r"無数|任意の(?:定数|数)|自由(?:変数|な未知数)", talk) else "none")
    # 学生の問題の数（演習の行列）は例に使わない：例で演習の答えが見え、「教科書にない数の例」とも言えない（セット A の会話 a1）
    # 答えを預けている問題があれば、その答えと同じ答えの例は使わない（「別の例で」から階数の同じ例が出て、例の答えから学生の
    # 答えが読めた：Opus の再レビュー 2026-12-21、会話 h4 と同じ漏れ）
    held = tuple(((ctx.state.get("reveal_hold") or {}).get("resp") or {}).get("answers") or ())
    return WE.variant(ctx, op, avoid=shown, first=first, not_in=said + _system_numbers(said), prefer=prefer,
                      avoid_answers=held)


def _calc_answers(ctx: Ctx) -> list[str]:
    """この回の計算の答え（計算エンジンの答えの文字列）。読み取った問題と、計算の道具の選択から計算し直す（どちらも速い）。"""
    from calc.schema import ExtractedProblem

    out: set[str] = set()
    prob = (ctx.debug.get("extraction") or {}).get("problem")
    if isinstance(prob, dict):
        try:
            out.add(str(ctx.deps.compute(ExtractedProblem(**prob)).answer or ""))
        except Exception:  # noqa: BLE001
            pass
    for c in (ctx.debug.get("calc_tool") or {}).get("choice") or []:
        try:
            out.add(str(getattr((CTL.run(c).extra or {}).get("result"), "answer", "") or ""))
        except Exception:  # noqa: BLE001
            pass
    return sorted(out - {""})


def _student_matrices(tools: list, text: str) -> list[list]:
    """学生の問題の行列（計算の入力の行列、行列と右辺のベクトルを並べた拡大係数行列、式で書いた連立方程式の係数行列・
    拡大係数行列）。"""
    out = []
    for t in tools:
        q = (getattr(t, "extra", None) or {}).get("problem")
        mm = getattr(q, "matrices", None)
        mats = [M for M in mm.values() if M] if isinstance(mm, dict) else []
        vv = getattr(q, "vectors", None)
        vecs = [v for v in vv.values() if v] if isinstance(vv, dict) else []
        out += mats + [[list(r) + [v[i]] for i, r in enumerate(M)] for M in mats for v in vecs
                       if isinstance(v, list) and len(v) == len(M) and all(isinstance(r, list) for r in M)]
    eqs = CI._question_equations(text or "")
    if len(eqs) >= 2:
        try:
            A, b, _xs, _params = CTL._system_parts(eqs)
            out += [[[str(x) for x in A.row(i)] for i in range(A.rows)],
                    [[str(x) for x in A.row_join(b).row(i)] for i in range(A.rows)]]
        except Exception:  # noqa: BLE001
            pass
    return out


def _system_numbers(text: str) -> str:
    """文の中の連立方程式の係数行列・拡大係数行列を、成分を並べた文にする。式の形の問題は係数 1 が文に書かれないので、
    文の数の並びだけでは学生の係数行列と見分けられず、「教科書以外の例」に学生の問題の係数行列を使った（2026-12-19 の会話 a3）。"""
    eqs = CI._question_equations(text)
    if len(eqs) < 2:
        return ""
    try:
        A, b, _xs, _params = CTL._system_parts(eqs)
    except Exception:  # noqa: BLE001
        return ""
    return "".join("\n" + " ".join(str(x) for x in M) for M in (A, A.row_join(b)))


def _answer_redo(ctx: Ctx, kind: str) -> dict:
    """直前の教科書の説明への注文に答える。検索し直さず、同意も求めない。"""
    base = ctx.state["qa_base"]
    ctx.debug["redo"] = {"kind": kind, "base": base["question"][:80]}
    ctx.debug["route"] = "redo"
    ctx.debug["qa_base_set"] = True
    ctx.debug["type_json"] = {"is_linear_algebra": True, "search_query": base.get("topic") or base["question"][:80]}
    lead = f"（前の「{FU._one(base.get('said') or base['question'])[:60]}」の説明を、{REDO_LEAD[kind]}）"
    if kind == "example":
        # 例を作り、前の説明の手順がこの例のどこに当たるかをたどる段を付ける（2026-12-18 利用者：教科書以外の例でも説明してほしい）。
        # 例が説明に合わなければ（自明・別のことを計算している）、別の候補を 1 つだけ試す。だめなら例を出さずにそう伝える
        ex, walk, wdrop, tried = None, "", [], []
        for _ in range(2):
            cand = _variant_example(ctx, base)
            if cand is None:
                break
            src = WE.calc_text(cand)
            try:
                with ctx.timer("qa_example_walk"):
                    fits, raw = QA.walk_example(ctx.llm, base["question"], base.get("answers") or [], src, kind="calc")
            except LLMDownAbort:
                raise
            except Exception as exc:  # noqa: BLE001
                ctx.debug.setdefault("warnings", []).append(f"redo example walk failed: {type(exc).__name__}"[:120])
                fits, raw = False, ""
            tried.append({"operation": cand["problem"].operation, "matrices": cand["problem"].matrices, "fits": fits})
            _remember_example(ctx, cand)  # 合わなかった候補も、次に同じものを試さない
            if fits:
                ex = cand
                walk, wdrop = QA.check_walk(_cut_imitation(raw), src, base["question"])
                break
        ctx.debug["redo"]["tried"] = tried
        if ex is None:
            ctx.debug["redo"]["example"] = "none"
            lead = f"（前の「{FU._one(base.get('said') or base['question'])[:60]}」の説明への、別の例の注文として答えます）"
            resp = ctx.short("前の説明に合う計算の例を、ここでは作れませんでした（システムが計算できる例の中に、この説明の手順が"
                             "そのまま見える例がありませんでした）。見たい計算と、使いたい行列を書いて送ってください。", "redo_no_example")
            resp["_lead"] = lead
            return resp
        ctx.debug["redo"]["example"] = {"operation": ex["problem"].operation, "matrices": ex["problem"].matrices}
        ctx.debug["redo"]["walk"] = {"chars": len(walk), "dropped": wdrop}
        steps_md = WE.qa_block(ex, head=WE.HEAD_STEPS if walk else WE.HEAD_EXAMPLE)
        walk_md = QA.layout(QA.WALK_HEAD_CALC + "\n\n" + walk) if walk else ""
        md = "\n\n".join(x for x in [walk_md, steps_md] if x)
        blocks = ([{"kind": "explanation", "md": walk_md, "verified": False, "source": "example_walk"}] if walk_md else [])
        blocks.append({"kind": "worked_example", "md": steps_md, "verified": True, "source": "code"})
        resp = ctx.response("answer", md, citations=list(base.get("cites") or []), grounding="textbook")
        resp.update(tier="computed", flow="qa", blocks=blocks)
        resp["_lead"] = lead
        return resp
    ex = None
    if kind == "simpler":  # やさしく：言葉だけでなく、手順を数でたどれる例を付ける（まだ見せていない数）
        ex = _variant_example(ctx, base)
        if ex is not None:
            _remember_example(ctx, ex)
    resp = _answer_qa(ctx, base.get("route") or "procedure", base["question"], None, None, "full", {}, [], [], [],
                      redo={"kind": kind, "base": base, "ex": ex})
    resp["_lead"] = lead
    return resp


_WALK_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tutor-walk")


def _walk_call(ctx: Ctx, question: str, answers: list[dict], example_src: str,
               kind: str = "textbook") -> tuple[tuple[bool, str], Exception | None]:
    try:
        return QA.walk_example(ctx.llm, question, answers, example_src, kind=kind), None
    except Exception as exc:  # noqa: BLE001 - たどる段が書けなくても回答は返す
        return (False, ""), exc


def _walk_take(ctx: Ctx, fut) -> tuple[bool, str]:
    """(例が説明に合うか, たどる段の本文)。書けなかったときは合わない扱い（合うか分からない例は出さない）。"""
    with ctx.timer("qa_example_walk"):
        try:
            res, exc = fut.result(timeout=180)
        except Exception as e:  # noqa: BLE001 - 待ちきれない（混んで順番待ちが長い）ときも、例をたどる段を付けないだけ
            res, exc = (False, ""), e
    if isinstance(exc, LLMDownAbort):
        raise exc
    if exc is not None:
        ctx.debug.setdefault("warnings", []).append(f"example walk failed: {type(exc).__name__}"[:120])
    return res


def _remember_example(ctx: Ctx, ex: dict) -> None:
    p = ex["problem"]
    key = WE.example_key(p.operation, p.matrices, p.vectors)
    ctx.state["shown_figs"] = (list(ctx.state.get("shown_figs") or []) + [key])[-20:]


# ---------------------------------------------------------------------------
# 答えを出す前の確認（2026-12-18 利用者：問題を入力したら答えを出してよいか聞けるか。会話の最初だけ聞き、あとは学生が選んだ
# 進め方を続けて使う。学生の傾向は一貫しているはず）。登録した演習の問題は今までどおりヒントだけ（exercise_hint）
# ---------------------------------------------------------------------------

REVEAL_OPTIONS = [{"id": "reveal_answer", "label": "答えと解き方を見る"}, {"id": "reveal_hint", "label": "ヒントから（1 段ずつ）"}]
# ヒントのあとの「答えを見る」ボタン。前は「答えと解き方を見る」だったが、「どうやって解くの？」に解き方を説明した直後にも
# 同じ名前で出て、もう説明した解き方をもう一度見せるように読めた（2026-12-18 利用者）。押して出るのは、この問題の答えと計算の手順
SHOW_ANSWER_LABEL = "この問題の答えを見る"
MSG_REVEAL_ASK = ("この問題はシステムが解けます。どう進めますか？\n\n"
                  "ここで選んだ進め方を、このあとの問題でも続けて使います（ヒントのときも、いつでも答えを見られます）。")
# 文で打った進め方は、ボタンと同じ意味の短い言い方とぴったり同じときだけ選択にする。語が入っているかで読むと、
# 「答えは-2ですか？」（Opus のレビュー）や「答えは不要」「答えはいらない」（astra6.3）を「答えを見る」と読み、全部の手順を出した
_REVEAL_HINT = re.compile(r"(?:ヒント|自分で|1段ずつ|一段ずつ|少しずつ)(?:で|から|からで|を|が)?"
                          r"(?:解く|解きたい|やる|やりたい|進める|見る|見たい|見せて|ほしい|欲しい)?"
                          r"(?:です|ください|お願いします|おねがいします)?")
_REVEAL_ANSWER = re.compile(r"(?:答え|こたえ|解き方|答えと解き方|全部)(?:を|が)?(?:見る|見たい|見せて|教えて|ほしい|欲しい)?"
                            r"(?:です|ください|お願いします|おねがいします)?")


def _choice_text(text: str) -> str:
    """進め方の選択として比べる形（空白・句読点・！を除く）。"""
    return re.sub(r"[\s、。，．,.!！]+", "", text or "")


def reveal_enabled() -> bool:
    """答えを出す前に進め方を聞くか（TUTOR_ASK_REVEAL、既定は聞く。0 で止める：評価の流し・テストは前と比べるため止める）。"""
    return os.environ.get("TUTOR_ASK_REVEAL", "1").strip() != "0"


def _reveal_gate(ctx: Ctx, resp: dict) -> dict:
    """学生が入力した問題の計算の答え（手順つき）を、進め方の選択に合わせて出す。まだ選んでいなければ聞く。"""
    st = ctx.state
    if ctx.debug.get("reveal"):
        return resp  # 預けた問題のヒント・答えの表示（_hint_view・_reveal_choice）は、預け直さない
    # 計算が 2 つ以上の答え（分解の計算を並べた回答）は手順の欄が無いが、答えの値が並ぶので預ける（ヒントの段は無く、
    # 答えのボタンだけ。astra6.3 の見直し：手順が無い答えが素通りし、ヒント派に AB・BA の値が見えた）
    multi = len((ctx.debug.get("calc_tool") or {}).get("choice") or []) > 1
    if not reveal_enabled() or (resp.get("kind") != "answer" or not (resp.get("steps") or multi)
            or ctx.debug.get("route") != "calc" or ctx.debug.get("exercise_hint")):
        return resp
    if st.get("hint"):
        # 教科書の演習のヒントのあとに、別の問題と分かる計算の答えを出す：演習のヒントは終わり（残すと、このあとの問題が
        # すべて関所を素通りし、「次のヒント」が前の演習に戻った。astra6.3 の見直し）。別の問題と分からなければ前のまま
        prob = (ctx.debug.get("extraction") or {}).get("problem")
        if not (multi or (prob and prob != st["hint"].get("problem"))):
            return resp
        st["hint"] = None
    pref = st.get("reveal_pref")
    if pref == "answer":
        st["reveal_hold"] = None  # 新しい問題の答えを出した：前に預けた問題のボタンは出さない
        return resp
    if _resp_seen(st, resp):
        return resp  # 答えを見せた問題をもう一度聞いた：伏せ直さない（説明の流れと同じ。Opus のレビュー）
    hold = _set_hold(st, resp, ctx.debug.pop("progress_spec", None))
    if not hold["resp"].get("answers"):
        # 預けた答えの値（「別の例で」が同じ答えの例を避けるのに使う。画面には送らない）。計算だけの経路の回答には無かった
        # （Opus の再レビュー 2026-12-21：計算だけで預けた階数の問題に、「別の例で」が同じ階数の例を出した）
        hold["resp"]["answers"] = _calc_answers(ctx)
    ctx.debug["reveal"] = {"pref": pref}
    if pref == "hint":
        return _hint_view(ctx, max(1, int(hold.get("shown") or 0)))
    st["pending"] = {"type": "reveal_choice"}
    return ctx.response("answer", MSG_REVEAL_ASK, echo=resp.get("echo"), options=list(REVEAL_OPTIONS))


def _reveal_choice(ctx: Ctx, choice: str) -> dict:
    st = ctx.state
    hold = st.get("reveal_hold")
    if not hold:
        return ctx.short("いまは答えを待っている問題がありません。問題を送ってください。", "reveal_none")
    if (st.get("pending") or {}).get("type") == "reveal_choice":
        st["pending"] = None
        st["reveal_pref"] = "hint" if choice == "reveal_hint" else "answer"  # 最初の選択を、このあとの問題でも使う
    else:
        if st.get("reveal_pref") is None and choice == "show_answer" and hold.get("ask_pref"):
            st["reveal_pref"] = "answer"  # 進め方を選ぶ前の「どうやって？」に出した 2 択：押したほうを進め方にする
        st["pending"] = None  # 問題に戻った：別の質問の待ち（AI の知識で答えるかの確認など）は捨てる
    ctx.debug["route"] = "calc"
    ctx.debug["reveal"] = {"choice": choice, "pref": st.get("reveal_pref")}
    if choice == "reveal_hint":
        return _hint_view(ctx, 1)
    st["reveal_hold"] = None
    # 答えを見せた問題を覚えておく。このあと同じ問題の答え合わせを聞かれても、値を伏せず「答えはまだ出していません」とも
    # 書かない（答えを見たあとの P⁻¹Q の確かめで、見せた答えを伏せ直した：2026-12-19 の会話 a7）
    st["answer_seen"] = {"parts": hold["resp"].get("parts")
                         or [{"steps": hold["resp"].get("steps") or [], "echo": hold["resp"].get("echo")}]}
    resp = dict(hold["resp"])
    resp.pop("answers", None)  # 預けた答えの値（例を選ぶときに使う）は画面には送らない
    if resp.get("check_question"):
        st["check_q"] = hold.get("check_q")  # 確認問題を見せたので、答えを受ける
    resp["debug"] = ctx.debug
    return resp


def _hold_key(resp: dict) -> str:
    """預けた問題の見分け（答えの段。手順が無ければ本文）。同じ問題を預け直したかを見る。"""
    steps = resp.get("steps") or []
    last = (steps[-1].get("after_latex") or "") if steps else ""
    return "s:" + last if last else "t:" + re.sub(r"\s+", "", resp.get("text_md") or "")[:400]


def _tool_part(t) -> dict:
    """説明の流れの計算 1 つを、預けた問題の見分けに使う形（手順と読み取った問題）にする。"""
    return {"steps": list(t.steps or []), "echo": {"latex": t.echo} if getattr(t, "echo", "") else None}


def _progress_spec(tools: list) -> dict | None:
    """掃き出しの計算の段（前後の行列つき）を、あとで学生の途中の行と照らし合わせられる形で残す（JSON にできる形）。"""
    for t in tools:
        res = (getattr(t, "extra", None) or {}).get("result")
        if getattr(res, "operation", None) in PG._OPS_OK and getattr(res, "steps", None):
            return {"operation": res.operation,
                    "steps": [{"label": s.label, "ops": list(s.ops or []), "before": s.before, "after": s.after} for s in res.steps]}
    return None


def _progress_tool(spec: dict | None):
    """_progress_spec で残した段を、progress.next_step_note が読める形に戻す。"""
    if not spec or not spec.get("steps"):
        return None
    steps = [SimpleNamespace(**s) for s in spec["steps"]]
    return SimpleNamespace(extra={"result": SimpleNamespace(operation=spec.get("operation"), steps=steps)})


def _echo_key(r: dict) -> str:
    e = r.get("echo")
    e = e.get("latex") if isinstance(e, dict) else e
    return re.sub(r"\\[,;!: ]|\s+", "", str(e or ""))


def _same_one(a: dict, b: dict) -> bool:
    ea, eb = _echo_key(a), _echo_key(b)
    sa, sb = a.get("steps") or [], b.get("steps") or []
    if not (ea and eb and ea == eb and sa and sb):
        return False  # 読み取った問題が分からない・違う：同じとは言わない
    if _hold_key(a) == _hold_key(b):
        return True
    aa, ab = _answer_of(sa)[0], _answer_of(sb)[0]
    return _ends_with(_latex_rows(sb[-1].get("after_latex")), aa) or _ends_with(_latex_rows(sa[-1].get("after_latex")), ab)


def _same_problem(a: dict, b: dict) -> bool:
    """2 つの預けた計算が同じ問題か。読み取った問題（echo）が同じで、答えも合う（答えの段が同じか、片方の答え（解の組・行列）が
    もう片方の最後の段の行の終わりに出る）ときだけ同じ。答えだけで比べると、答えがたまたま同じ別の問題を同じと見なした
    （astra6.3 の見直し、2026-12-18）。連立方程式は、計算だけの流れでは解の組で終わり、説明の流れでは簡約化した行列で終わる。"""
    return any(_same_one(x, y) for x in (a.get("parts") or [a]) for y in (b.get("parts") or [b]))


def _seen_answer(seen: dict, part: dict) -> bool:
    """この計算の答えを、学生はもう見たか：見せた問題と同じ問題（読み取った問題が同じで、答えも合う）のときだけ。
    答えの値・数の組・つないだ前の発言では見分けない：簡約化はどの正則行列も単位行列、転置も数の組は同じ、続けての質問で
    名前を変えた別の行列もつながる（Opus・astra6.3 のレビュー 2026-12-19〜21：別の行列の手順が全部見えた）。同じ問題を別の
    書き方で聞き直したとき（2026-12-19 の会話 a7）は伏せ直すが、ボタンでもう一度見られる（見えてはいけないものは見せない側に倒す）。"""
    return _same_problem(seen, part)


def _resp_seen(st: dict, resp: dict) -> bool:
    """この答え（計算の部分すべて）を、学生はもう見たか。"""
    seen = st.get("answer_seen")
    parts = resp.get("parts") or [{"steps": resp.get("steps") or [], "echo": resp.get("echo")}]
    return bool(seen and parts and all(_seen_answer(seen, p) for p in parts))


def _kept_shown(old: dict, new: dict) -> int:
    """同じ問題を預け直したときに引き継ぐヒントの段数：見せた段のうち、新しい手順と同じ段が続くところまで（やり方が変わった
    （掃き出し → 2 次の公式）なら引き継がない）。"""
    k = int(old.get("shown") or 0)
    so, sn = (old.get("resp") or {}).get("steps") or [], new.get("steps") or []
    n = 0
    while n < min(k, len(so), len(sn)) and so[n].get("label") == sn[n].get("label"):
        n += 1
    return n


def _set_hold(st: dict, resp: dict, progress: dict | None = None) -> dict:
    """解き途中の問題を預ける。同じ問題を預け直すときは、もう見せたヒントの段数を引き継ぐ（途中の質問・書き直しのあとに
    ヒントが 1 段目に戻った：2026-12-18 の会話 h1・h2）。確認問題も一緒に預ける（答えを見せるまで、学生が打った答えを、
    見えていない確認問題の答えとして採点しない：astra6.3 の見直し）。掃き出しの段（progress）も預け、あとの「次は？」で
    学生の途中の行と照らし合わせる（その回の計算が粗い段しか無く照らし合わせられなかった：2026-12-18 の会話 h2）。"""
    old = st.get("reveal_hold") or {}
    new = {k: v for k, v in resp.items() if k != "debug"}
    same = bool(old) and _same_problem(old.get("resp") or {}, new)
    if same and not new.get("check_question") and (old.get("resp") or {}).get("check_question"):
        # 説明の流れで同じ問題を預け直した（その回答には確認問題が無い）：前の確認問題を答えと一緒に出せるように残す（astra6.3）
        new["check_question"] = old["resp"]["check_question"]
    cq = st.get("check_q") or (old.get("check_q") if same else None)
    st["check_q"] = None
    st["reveal_hold"] = {"resp": new, "shown": _kept_shown(old, new) if same else 0, "check_q": cq,
                         "progress": progress or (old.get("progress") if same else None)}
    return st["reveal_hold"]


def _hold_buttons(st: dict, back: bool = False) -> list[dict]:
    """預けた問題のボタン（ヒントの続き・答え）。back：別の質問に答えたあとに出す「問題に戻る」の形。"""
    hold = st.get("reveal_hold")
    if not hold:
        return []
    steps = hold["resp"].get("steps") or []
    shown = int(hold.get("shown") or 0)
    pre = "問題に戻る：" if back else ""
    out = []
    if steps and shown < hint_count(steps):
        out.append({"id": "next_hint", "label": pre + ("次のヒント" if shown else ("ヒント" if back else "この問題のヒント"))})
    out.append({"id": "show_answer", "label": pre + ("答えを見る" if back else SHOW_ANSWER_LABEL)})
    return out


def _step_buttons(st: dict) -> list[dict]:
    """「ここが分からない」の応答に付けるボタン：預けた問題のボタン、または教科書の演習のヒントの続き（演習のヒントの途中で
    「ここが分からない」を押すと「次のヒント」が消えていた：2026-12-21 astra6.3 のレビュー）。"""
    if st.get("reveal_hold"):
        return _hold_buttons(st, back=True)
    h = st.get("hint") or {}
    if h.get("result"):
        from calc.schema import CalcResult

        if int(h.get("shown") or 0) < hint_count(CF._steps_view(CalcResult.model_validate(h["result"]))):
            return [{"id": "next_hint", "label": "次のヒント"}]
    return []


def _with_hold_buttons(ctx: Ctx, resp: dict) -> dict:
    """解き途中の問題があるあいだは、別の質問への回答にも「問題に戻る」のボタンを付ける（前の回答のボタンは押せなくなるので、
    付けないと問題に戻れなかった：2026-12-18 の会話 a3・a5・h2・h7）。"""
    st = ctx.state
    if not reveal_enabled() or not isinstance(resp, dict) or not st.get("reveal_hold") or st.get("hint"):
        return resp
    ids = {o.get("id") for o in (resp.get("options") or []) + (resp.get("chips") or [])}
    if ids & {"next_hint", "show_answer", "reveal_answer", "reveal_hint"}:
        return resp
    st["reveal_hold"]["ask_pref"] = False  # 「問題に戻る」は進め方の 2 択ではない（押しても進め方を決めない）
    resp["options"] = list(resp.get("options") or []) + _hold_buttons(st, back=True)
    return resp


_MATRIX_ENV = re.compile(r"\\(?:begin|end)\{[pbvBV]?matrix\}|\\left\(|\\right\)|\\begin\{array\}\{[^}]*\}|\\end\{array\}")


def _latex_rows(latex: str | None) -> list[list[str]]:
    """手順の行列（LaTeX）を行と成分に分ける。行列でなければ 1 行 1 成分（行列式・階数の値など）。"""
    body = _MATRIX_ENV.sub("", latex or "").strip()
    if not body:
        return []
    return [[_cell(c) for c in row.split("&")] for row in re.split(r"\\\\", body) if row.strip()]


def _cell(c: str) -> str:
    """成分の書き方をそろえる（\\frac{4}{5} と 4/5、空白・マイナスの字）。"""
    def frac(m):  # 分子・分母が式なら括弧で囲む（\\frac{a - 2}{a^{2} - 1} と答えの文の (a − 2)/(a² − 1) をそろえる）
        x, y = (f"({t})" if re.search(r"[+\-−]", t.strip()[1:]) else t for t in (m.group(1), m.group(2)))
        return f"{x}/{y}"

    c = re.sub(r"\\frac\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}", frac, c)
    c = re.sub(r"\^\{?(\d)\}?", lambda m: "⁰¹²³⁴⁵⁶⁷⁸⁹"[int(m.group(1))], c)
    return re.sub(r"\s+", "", c).replace("−", "-").replace("{", "").replace("}", "")


def _answer_of(steps: list[dict]) -> tuple[list[list[str]], list[tuple[str, str]]]:
    """答えの段の行列の行と、連立方程式の解の組（x, 1）。解は 1 列の行に直す（簡約化した拡大係数行列の最後の列と比べる）。
    答えが 1 つの数（行列式・階数）なら、どちらも空（途中の段の数・本文の数とたまたま同じになる：サラスの右下がりの和 4 と答え 4）。"""
    if not steps:
        return [], []
    raw = steps[-1].get("after_latex") or ""
    ans = _latex_rows(raw)
    if not (len(ans) == 1 and len(ans[0]) == 1):
        return ans, []
    pairs = [(v, _cell(x)) for v, x in re.findall(r"([a-zA-Z]\w*)\s*=\s*([^,，=]+?)\s*(?=,|，|$)",
                                                   re.sub(r"\\text\{([^}]*)\}", r"\1", raw))]
    return ([[x] for _v, x in pairs], pairs) if len(pairs) >= 2 else ([], [])


def _ends_with(rows: list[list[str]], ans: list[list[str]]) -> bool:
    return bool(ans) and len(rows) == len(ans) and all(len(r) >= len(a) and r[len(r) - len(a):] == a for r, a in zip(rows, ans))


def hint_limit(steps: list[dict]) -> int:
    """ヒントで見せてよい段の数。最後の段（答えの出る段）を除き、さらに、答えがもう見えている段の手前で止める。
    2 次の逆行列は手順の最後に「公式でも求める」段があり、最後の段だけを隠すと、その前の「右半分が逆行列」の段で答えが
    見えた。掃き出しの最後の行列（右半分が逆行列・最後の列が解）も、各行の終わりが答えの行と同じなので答えが見える（2026-12-18）。"""
    from . import exercise_hint as EH

    limit = EH.max_steps(len(steps))
    # 答えの段：印の付いた最初の段（無ければ最後の段）。その答えが前の段の行列に出ていれば、そこで止める（文字を含む連立方程式は
    # 解の段のあとに「|A| = 0 になる値」の段が続き、最後の段と照らし合わせると、解の列が見える掃き出しの段まで出した）
    at = next((i for i, st in enumerate(steps) if st.get("answer")), len(steps) - 1)
    ans, _pairs = _answer_of(steps[:at + 1])
    # 最後の段と、印の付いたどの段の答え（連立方程式の x = …, y = …）とも照らす。掃き出しの簡約な形の段に印を付けると、
    # 最初の印の段の答えは行列になり、その手前の 0 1 | y の段を見逃した（2026-12-21 の再レビューの直しで、自分の確認で見つけた）
    cands = [ans, _answer_of(steps)[0]] + [_answer_of(steps[:j + 1])[0] for j, st in enumerate(steps) if st.get("answer")]
    for i, st in enumerate(steps[:limit]):
        # 計算の道具が「答えの段」と印を付けた段（AB と BA を両方聞かれたときの AB の段：最後の段と照らし合わせるだけでは、
        # ヒントの 1 段目で AB が見えた。2026-12-21 の手元の確認、astra6.3 の指摘）
        rows = _latex_rows(st.get("after_latex"))
        if st.get("answer") or any(_ends_with(rows, a) or _solves_part(rows, a) for a in cands):
            return i
    return limit


def _solves_part(rows: list[list[str]], ans: list[list[str]]) -> bool:
    """掃き出しの途中の行列に、解けた行（係数が単位ベクトルで、右端がその未知数の答え）があるか。最後の変数の値が先に
    出る段（(2,2) 成分を 1 にした段の 0 1 | y）を、ヒントで見せていた（2026-12-21 の手順の直しのテスト）。"""
    if not ans or any(len(a) != 1 for a in ans):
        return False
    for r in rows:
        if len(r) != len(ans) + 1:
            continue
        coef = r[:-1]
        if coef.count("1") == 1 and all(c in ("0", "1") for c in coef) and r[-1] == ans[coef.index("1")][0]:
            return True
    return False


def _formula_only(st: dict) -> dict:
    """答えの段を、値を伏せて式だけにする（ヒントの最後の 1 段）。画面に送るのは見出しと小さな段の text・expr だけ
    （結果の行列・ops・値・成分ごとの cells は送らない。cells に値が残っていた：2026-12-21 astra6.3 のレビュー）。
    result の付いた小段は、式そのものが前の小段の値から作られる（逆行列の公式の 1/|A| と、入れかえた行列）ので式も伏せ、
    hint_text があれば値を含まない見出しにする（行列式が ±1 なら入れかえた行列がそのまま答え）。"""
    return {"id": st.get("id", ""), "label": st.get("label", ""), "ops": [], "after_latex": None, "hidden": True,
            "detail": [{"text": d.get("hint_text", d.get("text", "")), "expr": "" if d.get("result") else d.get("expr", ""), "value": ""}
                       for d in st.get("detail") or []]}


def _formula_steps(steps: list[dict]) -> list[int]:
    """式だけを見せてよい、答えの段（hint_limit から先）の番号。見せた段のすぐ次の段（式は見せた段の結果から作る）と、
    与えられた行列だけから作る段（independent：AB と BA の BA）。それより後の段の式は、伏せた段の値を使う
    （掃き出しの次の段の式に解が入り、|AB| の式に AB の成分が入った：2026-12-21 の 18 会話・astra6.3 のレビュー）。"""
    limit = hint_limit(steps)
    return [i for i in range(limit, len(steps)) if steps[i].get("detail") and (i == limit or steps[i].get("independent"))]


def hint_view_pair(steps: list[dict], shown: int) -> tuple[list[dict], list[dict]]:
    """ヒントで shown 段目まで見せるときの手順（画面に出す形と、値を伏せる前の形。並びは同じ）。hint_limit までは
    段をそのまま、その次は答えの段の式だけ（値は伏せる）。積だけの問題は答えの段しか無く、ヒントが 1 つも出なかった
    （2026-12-21 の手元の確認、問 1）。"""
    limit = hint_limit(steps)
    full = steps[:min(shown, limit)]
    view = list(full)
    if shown > limit:
        idx = _formula_steps(steps)
        full = full + [steps[i] for i in idx]
        view = view + [_formula_only(steps[i]) for i in idx]
    return view, full


def hint_view_steps(steps: list[dict], shown: int) -> list[dict]:
    return hint_view_pair(steps, shown)[0]


def hint_count(steps: list[dict]) -> int:
    """ヒントの段の数：そのまま見せる段と、答えの段の式だけを見せる 1 段（式を見せられる段があるとき）。"""
    return hint_limit(steps) + (1 if _formula_steps(steps) else 0)


_PMAT = re.compile(r"\\begin\{([pbvBV]?matrix)\}.*?\\end\{\1\}", re.S)


def drop_answer_sentences(text: str, steps: list[dict]) -> tuple[str, list[str]]:
    """預けた答え（行列・連立方程式の解）を書いた文を消す。説明の LLM に計算の値を渡さなくても、学生の数を公式に代入して
    答えまで書いた（2026-12-18 の会話で、2 次の行列の逆行列の求め方を聞かれ、本文に逆行列が出た）。"""
    # 最後の段と、答えの印の付いたどの段の答えも照らす（|AB|, A*B では最後の段が行列式で、AB を書いた文が残った：再レビュー）
    cands = [a for a in [_answer_of(steps)] + [_answer_of(steps[:j + 1]) for j, s in enumerate(steps) if s.get("answer")] if a[0]]
    if not cands:
        return text, []
    drop = []
    for _ln, sents in QA._sentence_split(text):
        for sent in sents:
            hit = any(_ends_with(_latex_rows(m.group(0)), ans) for m in _PMAT.finditer(sent) for ans, _p in cands)
            flat = _cell(re.sub(r"\\[,;!]|\\text|\$", "", sent)).replace("，", ",").replace("、", ",")
            hit = hit or any(pairs and all(f"{v}={x}" in flat for v, x in pairs) for _a, pairs in cands)
            if hit:
                drop.append(sent)
    return QA.drop_sentences(text, drop), drop


def _hint_view(ctx: Ctx, shown: int) -> dict:
    """預けた計算の答えの手順を、答えが見える段の手前まで 1 段ずつ出す（hint_limit）。答えの文・図・確認問題は出さない。"""
    hold = ctx.state["reveal_hold"]
    full = hold["resp"]
    steps = full.get("steps") or []
    limit = hint_count(steps)
    shown = max(0, min(shown, limit))
    hold["shown"] = shown
    ctx.debug["route"] = "calc"
    ctx.debug["reveal"] = {**(ctx.debug.get("reveal") or {}), "hint_shown": shown, "limit": limit}
    view, view_full = hint_view_pair(steps, shown)
    if shown == 0:
        msg = "ヒントから進めます。この問題は手順が短いので、まず自分で解いてみてください。"
    elif any(st.get("hidden") for st in view):
        msg = "答えの段の式までを示します。値は伏せてあるので、式を計算して自分で仕上げてみてください。"
    elif shown < limit:
        msg = f"ヒントから進めます。下に {shown} 段目までの手順を示します。続きは自分で解いてみてください。"
    else:
        msg = f"下に {shown} 段目までの手順を示します。ここから先は答えが出る段なので、自分で仕上げてみてください。"
    # 「次のヒント」「この問題の答えを見る」は、回答の下の小さなリンク（chips）ではなく枠のあるボタン（options）で出す
    # （2026-12-18 利用者：次のヒントのボタンが欲しい。リンクは目立たなかった）
    buttons = ([{"id": "next_hint", "label": "次のヒント"}] if shown < limit else []) + [{"id": "show_answer", "label": SHOW_ANSWER_LABEL}]
    SH.record(ctx.state, view, view_full, full.get("echo"))
    ctx.debug["step_view_set"] = True
    return ctx.response("answer", msg, echo=full.get("echo"), steps=view, options=buttons,
                        citations=full.get("citations") or [])


_ASK_TAIL = re.compile(r"(?:(?:で|って)?(?:合って|あって)(?:る|ます|います)(?:か)?|ですか|でしょうか|かな|でいい|でOK)?\s*[?？]+\s*$")


def _answers_check_q(st: dict, text: str) -> bool:
    """確かめの問題が答えを待っていて、発言が「？」を外せばその答えに見えるか（CQ.looks_like_answer は「？」があると答えとしない）。"""
    if not _check_active(st):
        return False
    t = _ASK_TAIL.sub("", (text or "").strip())
    if not t or t == (text or "").strip():
        return False
    try:
        return bool(CQ.looks_like_answer(st["check_q"], t))
    except Exception:  # noqa: BLE001 - 読めなければ、ふつうの発言として書き直しにかける
        return False


def _followup_question(ctx: Ctx, text: str) -> str | None:
    """会話の途中の発言を、続きにあたる前の学生の発言（そのまま）につないだ質問にする（followup.py）。つながなければ None。"""
    hist = ctx.state.get("history") or []
    # 確かめの問題への「？」付きの答え（「-2 ですか？」）は、前の決め方（短く前を指す発言だけ）。確かめの問題を知らない書き直しが、
    # 前の問題への問いにしてしまう（r17）。確かめの問題は計算の答えのたびに出て残るので、待っているあいだ全部をこうすると、
    # 計算のあとの続きの質問がほとんど書き直されなくなる（r18）
    if not FU.enabled() or not FU.needs(text, hist, short_only=_answers_check_q(ctx.state, text)):
        return None
    info: dict = {}
    cq_text = str((ctx.state.get("check_q") or {}).get("text_md") or "") if _check_active(ctx.state) else ""
    if not re.search(r"\d", cq_text):  # 数の無い確かめの問題（演習の「解けたら下の欄に」など）はつながない（r22）
        cq_text = ""
    try:
        with ctx.timer("followup"):
            q = FU.rewrite(ctx.llm, text, hist, info, check_q=cq_text)
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 書き直せなくても（応答が遅い・混んでいるときも）、発言のままで答える
        ctx.debug.setdefault("warnings", []).append(f"followup failed: {type(exc).__name__}"[:120])
        return None
    if info:
        ctx.debug["followup"] = {"from": text, **info}
    if not q or normalize(q) == normalize(text):
        return None
    ctx.debug["followup"] = {"from": text, **info, "to": q}
    return q


_CONSENT_YES = re.compile(r"^(?:答えて|教えて|お願い|はい|いいよ|いいです|ok|OK|うん)")
_CONSENT_NO = re.compile(r"^(?:答えなくて|いらない|いいえ|不要|やめ|大丈夫です|結構)")


def _consent_choice(ctx: Ctx, yes: bool) -> dict:
    """教科書に無い内容を AI の知識で答えるかの、学生の選択（この会話のあいだ覚える）。待っていた質問に答え直す。"""
    st = ctx.state
    st["outside_consent"] = "yes" if yes else "no"
    q = (st.get("pending") or {}).get("question")
    ctx.said = (st.get("pending") or {}).get("said")  # 待っていた質問が前の発言につないだものなら、学生の発言そのもの
    st["pending"] = None
    if not q:
        return ctx.short("わかりました。質問を送ってください。", "consent_set")
    return _route_text(ctx, q)


def _handle_choice(ctx: Ctx, choice: str, text: str) -> dict:
    st = ctx.state
    pend = st.get("pending") or {}
    ptype = pend.get("type")
    # 手順の段ごとの「ここが分からない」（一緒に一手・言葉で説明）。問題を預けていればそのボタンも付ける
    r = SH.choice_response(ctx, choice, buttons=_step_buttons(st))
    if r is not None:
        return r
    if ptype == "clarify":
        opt = CL.pick(pend, choice)
        if opt is not None:
            return _clarify_choice(ctx, pend, opt, omakase=(choice == "omakase"))
    if ptype == "confirm_matrix" and choice in ("confirm_ok", "confirm_fix"):
        return CF.confirm(ctx, choice == "confirm_ok")
    if ptype == "choose_operation" and choice.startswith("op:"):
        from calc.schema import ExtractedProblem
        p = ExtractedProblem(operation=choice[3:], matrices={pend.get("name") or "A": pend["matrix"]})
        st["pending"] = None
        ctx.debug["extraction"] = {"source": "choose_operation", "problem": p.model_dump()}
        return CF.from_problem(ctx, p, None)
    if choice.startswith("alt:"):
        lc = st.get("last_clarify") or {}
        opt = CL.pick(lc, choice[4:])
        if opt is not None:
            return _clarify_choice(ctx, lc, opt, omakase=False)
    if choice in ("outside_yes", "outside_no"):
        return _consent_choice(ctx, choice == "outside_yes")
    if choice.startswith("ask:"):  # qa の回答の「前の項目／次の項目」：書かれた質問として同じ流れで答える
        q = (st.get("qa_next") or {}).get(choice)
        if q:
            st["pending"] = None
            ctx.chip_text = q
            return _route_text(ctx, q)
    if choice in ("more_detail", "shorter"):
        return _regenerate(ctx, "detail" if choice == "more_detail" else "shorter")
    if choice == "figure":
        return _show_figures(ctx)
    if choice in ("reveal_answer", "reveal_hint", "show_answer"):
        return _reveal_choice(ctx, choice)
    if choice == "next_hint" and st.get("reveal_hold") and not st.get("hint"):
        if st.get("reveal_pref") is None and st["reveal_hold"].get("ask_pref"):
            st["reveal_pref"] = "hint"  # 進め方を選ぶ前の「どうやって？」に出した 2 択：押したほうを進め方にする
        if (st.get("pending") or {}).get("type") != "reveal_choice":
            st["pending"] = None  # 問題に戻った：別の質問の待ちは捨てる
        return _hint_view(ctx, int(st["reveal_hold"].get("shown", 0)) + 1)
    if choice == "show_solution":
        return CF.show_solution(ctx)
    if choice == "next_problem":
        return CF.next_problem(ctx)
    if choice == "next_hint":
        return CF.next_hint(ctx)
    return ctx.short("その選択肢はいまは使えません。質問を書いて送ってください。", f"unknown_choice:{choice}")


# ---------------------------------------------------------------------------
# 自由入力の振り分け
# ---------------------------------------------------------------------------

def _route_text(ctx: Ctx, text: str) -> dict:
    st = ctx.state
    rr = rule_route(text)
    ctx.debug["rule"] = rr
    if rr is not None and rr["route"] == "short":
        return ctx.short(MSG_EMPTY if rr["reason"] == "empty" else MSG_GREETING, rr["reason"])
    # 問いの分解（問いの一覧と、質問の数でできる計算）を、分類・検索と同時に始める。
    # 「[[1,2],[3,4]] の行列式」のような計算だけの短い依頼は、前の速い経路（規則で読み取る）に任せる
    plain = rr is not None and rr["route"] in ("calc", "choose_operation", "request_input") and (
        _plain_request(text) or rr["reason"] in ("bar_determinant", "bar_determinant_symbolic"))
    plan_job = PL.start(ctx.llm, text, _tool_uses_exercise) if PL.enabled() and not plain else None
    plan = None
    if plan_job is not None and (rr is not None or CTL.has_data(text) or CTL.looks_like(text)):
        # 計算になりうる質問は、分解の結果で振り分ける（計算だけ → 計算の回答、説明・はい・いいえの問いもある → 説明に計算を付ける）
        with ctx.timer("m1"):
            plan, exc = PL.take(plan_job)
        _remark_claims(ctx, plan)
        ctx.debug["plan"] = PL.public(plan)
        if exc is not None:
            ctx.debug.setdefault("warnings", []).append(f"plan failed: {type(exc).__name__}: {exc}"[:200])
        # 途中まで解いて「次は？」と聞く発言は、分解が計算の問いだけと読んでも、計算の答えにしない（次の一手の説明へ。
        # 2026-12-18 の会話 a3：同じ発言が回によって計算の流れに入り、ヒントの 1 段目を出し直して「次は？」に答えなかった）
        next_ask = bool(_NEXT_STEP_ASK.search(ctx.said or text))
        if next_ask:
            ctx.debug["next_ask"] = True  # 説明の流れで、計算を預ける（照らし合わせられなくても答えを出さない）
        resp = None if next_ask else _from_plan(ctx, text, plan)
        if resp is not None:
            return resp
        if next_ask:
            rr = None
        if PL.talk_asks(plan) and not (plan or {}).get("exercise"):
            rr = None  # 説明の回答へ（下の分類から）。計算の結果は回答の最後に付ける
        if PL.strict() and PL.uncovered(plan):
            # 計算の問いに答える計算が無い：行列の計算エンジンの別の操作・別の道具に落とさない（落とした 3 問は 3 問とも、
            # 別の量を「答え」にしたか確認の聞き返しで止まった：5 つ目の 60 問 g002・g013・g017）。説明の回答で手順を示す
            rr = None
            ctx.debug["calc_unverified"] = [plan["asks"][i]["text"] for i in PL.uncovered(plan)]
    if rr is not None:
        r = rr["route"]
        if r == "calc" and plan is not None:
            # 分解で計算が作れなかった：行列の計算エンジンの書き出しに任せる（計算の道具は分解で選び済み）
            return CF.from_text(ctx, text, rr.get("operations"))
        if r == "calc":
            letters = re.search(r"[(（,，]\s*[−-]?\s*[a-zA-Z]\s*[,，)）]", text)
            matvec = rr.get("operations") == ["product"] and re.search(r"[(（]\s*[−-]?\d+\s*[,，]", text)
            form = re.search(r"行列で(?:書|表)|係数行列[^。]{0,10}(?:どれ|何|って)|(?:x|y|z)\s*=\s*[-−]?\d*\s*[+\-−]?\s*\d*\s*t", text)
            cross = "×" in text and rr.get("operations") == ["independence"]  # 「a, b と a×b の3つって1次独立？」
            if (letters or matvec or form or cross) and CTL.looks_like(text):
                # 「(1,2) と (3,k) が 1 次従属になる k は？」：文字を含むベクトルは行列の計算エンジンでは扱えない
                tool = _try_tools(ctx, text)
                if tool:
                    return tool
            return CF.from_text(ctx, text, rr.get("operations"))
        if r == "request_input":
            if not _wants_input(text):
                # 「余因子で逆行列を出したあと、どう確かめる？」のような質問に「行列を教えてください」と返していた
                rr = None
            else:
                return CF.request_input(ctx, rr["operations"][0])
        if rr is not None and r == "choose_operation" and rr.get("matrix"):
            # |[[a,b],[c,d]]| は行列式と決まっているので、道具をモデルに選ばせない
            fixed = {"tool": "matrix_expr", "args": {"matrices": {"A": rr["matrix"]}, "expr": "|A|"}} \
                if rr["reason"] == "bar_determinant_symbolic" else None
            tool = _try_tools(ctx, text, fixed) if plan is None else None  # 行列の余因子 1 つ・行列で与えた 1 次変換の像 など
            if tool:
                return tool
            if _wants_input(text):
                return CF.choose_operation(ctx, rr["matrix"])
            # 行列が書いてあっても、何をするか文から読める（「2A − 3B」「向きが変わらないベクトル」）なら、聞き返さずに説明する
    elif CTL.looks_like(text) and plan is None and plan_job is None:
        # 行列の計算エンジンが扱わない計算（ベクトルの式・なす角・平面・1 次変換・複素数・2 次曲線 など）はコードで解く
        tool = _try_tools(ctx, text)
        if tool:
            return tool

    with ctx.timer("m1"):
        tj = classify(ctx.llm, text, (st.get("pending") or {}).get("type"))
    ctx.debug["type_json"] = tj
    if tj.get("social"):
        return ctx.short(MSG_GREETING, "social")
    if not tj.get("is_linear_algebra", True):
        # 「a + b = b + a ってなんで？」を線形代数ではないと断っていた（新しい 60 問）。教科書に近い塊があれば答える
        # 質問そのままより、判定が作った検索語（「ベクトルの和 交換法則」など）のほうが教科書と結びつく
        # 例題と解答は組で返る（先頭が例題、次が解答）。組のどちらかが高ければよい（先頭だけ見ると、点の低い例題で救済を外した）。
        # そのため 2 塊まで取る（組でなければ 2 番目は先頭より低いので、先頭だけ見るのと変わらない）
        top = ctx.retrieve(tj.get("search_query") or text, top_k=2)["results"]
        best = max((float(r.get("rerank_score") or 0) for r in top), default=0.0)
        prev = _prev_topic(ctx) if best < OFFTOPIC_RESCUE_SCORE else ""
        if prev:
            # 前の質問の続きとしてつないだ発言（計算の途中を見せてほしい、など）は、つないだ前の発言も話題の語を持たない
            # ことがある（具体的な例を求める発言）。2026-12-17 の実験で、掃き出し法の会話の途中のこの発言を「線形代数の
            # 質問に答えています」と断った。前の回答の話題（検索語）を足して探し直す。足すのは検索語だけ（数は足さない）
            q2 = f"{prev} {tj.get('search_query') or text}"
            top = ctx.retrieve(q2, top_k=2)["results"]
            best2 = max((float(r.get("rerank_score") or 0) for r in top), default=0.0)
            ctx.debug["offtopic_prev_topic"] = {"topic": prev, "score": round(best2, 3)}
            if best2 >= OFFTOPIC_RESCUE_SCORE:
                best = best2
                tj["search_query"] = q2
                ctx.debug["followup_prev_topic"] = prev  # 話題の記録は足した話題だけにする（_finish。重ねない）
        if best < OFFTOPIC_RESCUE_SCORE:
            return ctx.short(MSG_OFFTOPIC, "off_topic")
        ctx.debug["offtopic_rescued"] = round(best, 3)
        tj["is_linear_algebra"] = True
    elif not str(tj.get("topic") or "").strip():
        # 線形代数の質問と判定されても、話題の語が無い続きの発言（計算の途中を求める発言を、具体的な例を求める前の発言に
        # つないだもの）は、検索語が「線形代数 解答 書き方 過程」になり教科書に無いと答えた（2026-12-17 の再現）。
        # 前の回答の話題を検索語に足す
        prev = _prev_topic(ctx)
        if prev:
            tj["search_query"] = f"{prev} {tj.get('search_query') or text}"
            ctx.debug["followup_prev_topic"] = prev
    if tj.get("goal") == "check_work":
        ctx.debug["check_like"] = True  # 学生が自分の考え・結果を確かめる発言（説明のあとに例・図を付けない：_no_example_reason）
    if tj.get("goal") == "check_work" and not tj.get("has_concrete_object"):
        if re.search(r"答え|途中|解いた|計算した|やってみた|出た|になった|合ってる|あってる", text) and not (
                (SA.on() or QA.enabled()) and re.search(r"なぜ|なんで|どうして|どこ|見落と|理由|違い", text)):
            # strict では「どこを見落とした？」のような考え方の問いは、データを求めずに一般の判断のしかたで答える
            # （学生の結果の正誤は言わない：drop_unfounded）。PoC の i285 は「元の行列を送って」で止まり不足だった
            return ctx.short(MSG_CHECK_WORK, "check_work_without_object")
        # 「サラスの方法って、斜めの線は全部プラスで足せばいいんだよね？」は、やり方の理解を確かめる質問（理由の回答にする）
        tj["goal"] = "reason"

    ok, why = CL.gate(st, tj, text)
    if ok and tj.get("term_only"):
        # 用語の意味だけを聞く質問は、聞き返さずに答える（一行の定義と選択肢だけだと、普段の生成AIと比べて
        # 一度で答えが得られず、速さ・分かりやすさで負ける）。続きの方向は回答の後の「もっと詳しく」で深められる
        ok, why = False, "term_only_answer_directly"
    if ok:  # 教科書に一度も出てこない用語なら、教科書の節を選択肢にした聞き返しはしない（判定で「教科書外」になる）
        from . import units as UN

        topic = CL.topic_key(tj, text)
        if UN.term_in_textbook(topic) is False:
            ok, why = False, f"term_not_in_textbook:{topic}"
    ctx.debug["ambiguity"] = {"considered": ok, "gate": why}
    if ok:
        amb = CL.decide(ctx, text, tj)
        ctx.debug["ambiguity"].update(amb)
        if amb["split"]:
            return _clarify_response(ctx, text, tj, amb)
    route = GOAL_TO_ROUTE.get(tj.get("goal", "image"), "concept")
    if route == "check_work":
        route = "procedure"
    if tj.get("term_only"):
        route = "concept"
    return _answer(ctx, route, text, tj.get("search_query") or text, plan_job=plan_job)


AUGMENTED_NOTE = "書いてくれた行列の最後の列を右辺とみて（拡大係数行列として）解きます。"


_EXAMPLE_ASK = re.compile(r"例|具体|過程|書き方|やり方|手順|求め方|解き方|計算のしかた|どうやって|どうやれば")
# 解が 1 つではない・自由変数の話。計算の例（解が 1 つの例しか作らない：worked_example.build）は、回答と食い違う
_EXAMPLE_NO = re.compile(r"自由変数|任意|パラメータ|一般解|無数|無限|解(なし|が?ない|が無い)|不定|不能|とお(く|いて)|と置|"
                         r"に(して|おいて|置いて)(も)?(いい|よい|良い|大丈夫)")


# 学生が自分の式を書いて確かめる発言（「x=B^{-1}c で合ってる?」のような）。例は付けない（2026-12-17 の再現：自分の式の確認に、関係の薄い
# 行列の積の例・2 元の連立方程式の例が付いた）。「Ax=b の解き方」のように例・やり方を求めていれば付ける
_OWN_FORMULA = re.compile(r"[A-Za-z0-9)）^]\s*[=＝]\s*[^\s=＝]")  # 右辺は文字でもよい（「Ax=答え」）


# 式について意味・理由を聞く問い（「Ax=b ってどういう意味？」「det(AB)=det(A)det(B) はなぜ？」）は、自分の式の確かめではない
_ASK_ABOUT = re.compile(r"意味|なぜ|なんで|どうして|とは|って(?:何|なに|なん)|理由|証明")


def _own_formula_check(said: str) -> bool:
    s = said or ""
    return bool(_OWN_FORMULA.search(s)) and not _EXAMPLE_ASK.search(s) and not _ASK_ABOUT.search(s)


def _no_example_reason(ctx: Ctx, question: str, plan: dict | None) -> str:
    """説明のあとに例（教科書の例・計算の例）と既定の行列の図を付けない理由。付けてよければ空。
    学生が自分の考え・式を確かめる発言（分類が check_work、問いの分解に「はい・いいえ」の問いがある、自分の式を書いている）には
    付けない。例は確かめの答えにならず、別の行列の例・図が学生の式と並ぶと混ざる（2026-12-17 の再現と Codex の意見）。"""
    if ctx.debug.get("check_like"):
        return "check_work"
    if any(a.get("kind") == "yesno" for a in (plan or {}).get("asks") or []):
        return "yesno"
    if _own_formula_check(ctx.said or question):
        return "own_formula"
    return ""


def _wants_example(route: str, question: str) -> bool:
    """説明のあとに計算の例を付けるか：やり方を聞く質問か、例・具体・過程を求める質問だけ（Codex の意見：既定でどの説明にも
    付けると長くなり、合わない例も付く。まず手順・例を求める質問から）。解が 1 つではない話には付けない。"""
    if route not in ("concept", "procedure", "reason") or _EXAMPLE_NO.search(question or ""):
        return False
    return route == "procedure" or bool(_EXAMPLE_ASK.search(question or ""))


def _wants_book_example(route: str, question: str) -> bool:
    """説明のあとに教科書の例を付けるか：定義・やり方の質問（理由の質問は例・具体を求めたときだけ）。学生の数がある質問、
    解が 1 つではない・自由変数の話には付けない（教科書の例は解が 1 つのことが多く、回答と食い違う）。"""
    q = question or ""
    if _EXAMPLE_NO.search(q) or CTL.has_data(q):
        return False
    return route in ("concept", "procedure") or (route == "reason" and bool(_EXAMPLE_ASK.search(q)))


def _prev_topic(ctx: Ctx) -> str:
    """前の質問の続きとしてつないだ発言のとき、直前に答えた線形代数の質問の検索語（話題）。つないでいなければ空。"""
    if not (ctx.debug.get("followup") or {}).get("to"):
        return ""
    for h in reversed(ctx.state.get("history") or []):
        if h.get("role") == "user" and h.get("topic"):
            return str(h["topic"])
    return ""


MSG_NEXT_UNREAD = ("どこまで進んだかが分かりませんでした。いまの行列（拡大係数行列など）を書いて送ってもらえれば、"
                   "次の一手を確かめます。")
# 途中の行列と照らし合わせられるのは、掃き出しの計算（連立方程式・逆行列・階数・簡約化）だけ。ほかの計算で「行列を送れば
# 確かめます」と約束していた（2026-12-21 の定型文の洗い出し）
MSG_NEXT_NONE = ("この計算では、途中まで進んだところを照らし合わせることはできません。分からない段があれば、"
                 "その段の式や言葉を質問してください。")
# 答えの手順を出すボタン・書き直し・図：預ける関所（_reveal_gate）を通さない。ほかのボタン（読み取りの確認・操作の選択・聞き返しの
# 選択肢・前後の項目）から出た計算の答えは通す
NO_GATE_CHOICES = {"reveal_answer", "reveal_hint", "show_answer", "next_hint", "more_detail", "shorter", "figure",
                   "show_solution", "next_problem"}
_NEXT_STEP_ASK = re.compile(r"次は\s*(?:[？?]|何|どう|$)|次に(?:何|どう)|(?:この|その)(?:あと|後)(?:は|どう)|次の(?:一手|手順|ステップ)")


def _from_plan(ctx: Ctx, text: str, plan: dict | None) -> dict | None:
    """計算だけの質問で、分解の計算がすべて答えていれば、その計算の回答。そうでなければ None。"""
    if not plan or plan.get("exercise") or PL.talk_asks(plan):
        return None
    done = plan.get("done") or []
    # 計算の問いの数と計算の数は比べない（1 つの計算が 2 つの問いに答えることがある：h116 の固有値とその極形式。
    # 比べると前の経路に落ちて極形式が消えた）。答えていない計算の問いは PL.uncovered で見る
    if not done or PL.uncovered(plan):
        return None
    if len(done) == 1 and done[0]["tool"] == "matrix_op":
        # 行列の計算エンジン：いつもの計算の回答（手順・確認問題・出典・図）。書き出しの数が質問と合うかを確かめる
        from calc.extract_check import validate_extraction

        tool = done[0]["result"]
        p, res = tool.extra["problem"], tool.extra["result"]
        chk = validate_extraction(p, text)
        ctx.debug["extraction"] = {"source": "plan", "problem": p.model_dump(), "check": chk.model_dump()}
        if chk.needs_confirmation:
            return None
        resp = CF.from_problem(ctx, p, text, res=res)
        ctx.debug["progress_spec"] = _progress_spec([tool])  # 預けるとき、掃き出しの段も一緒に預ける（_reveal_gate）
        if done[0].get("augmented_as_system") and resp.get("text_md"):
            # 学生が拡大係数行列を A と書いた：画面の A（係数の部分）と学生の A が違って見えるので、読み方を先に書く
            resp["text_md"] = AUGMENTED_NOTE + "\n\n" + resp["text_md"]
        return resp
    ctx.debug["route"] = "calc"
    ctx.debug["calc_tool"] = {"choice": [{"tool": d["tool"], "args": d["args"]} for d in done], "source": "plan"}
    ctx.state["last_problem"] = None
    ctx.state["last_answer"] = None
    if len(done) == 1:
        tool = done[0]["result"]
        echo = {"latex": tool.echo, "operation_ja": ""} if tool.echo else None
        ctx.debug["progress_spec"] = _progress_spec([tool])
        return ctx.response("answer", tool.text(), echo=echo, steps=tool.steps)
    return ctx.response("answer", PL.blocks(plan).replace("（数はシステムが計算）", ""))


_DATA = re.compile(r"\[\[.*?\]\]|\[[^\[\]]*\]|[(（][^()（）]*[)）]|\|[^|]*\||[0-9０-９.,，\-−+/ 　]+|[A-Za-z]\s*[=＝]")
_MORE = re.compile(r"なんで|なぜ|どう|いい|よね|同じ|違|だけ|順番|戻|そろえ|意味|見せ|方法|使|って|組み合わ|くくり|とき|なら|場合|[、。？?].+")
_PLAIN_OPS = re.compile(r"^(?:の|を)?(?:行列式|逆行列|固有値|固有ベクトル|固有値と固有ベクトル|階数|ランク|転置|対角化|積|簡約化|"
                        r"連立方程式|連立1次方程式|解|1次独立|累乗|[0-9]*乗)?(?:を|は|が)?\s*(?:求めて|計算して|出して|教えて|解いて|調べて|"
                        r"求めよ|を求めて|して)?(?:ください|下さい)?\s*[？?。]?$")


def _plain_request(text: str) -> bool:
    """行列・数を除くと「の行列式」「逆行列を求めて」だけの依頼か（問いの分解をしない）。"""
    # 「A = [[…]]、逆行列」：チャット欄に行列を入れたときの「、」は区切りなので外す。「拡大係数行列として」は行列の読み方の
    # 指定（読むのは try_parse）なので、依頼の長さに数えない（外さないと分解に回り、右辺が無いと説明した：2026-12-16）
    rest = _DATA.sub("", text or "").strip().lstrip("、，,").strip()
    rest = re.sub(r"^(?:を|は)?拡大係数行列(?:として|と見て|とみて|で)?", "", rest)
    return len(rest) <= 16 and not _MORE.search(rest) and bool(_PLAIN_OPS.match(rest))


def _wants_input(text: str) -> bool:
    """聞き返してよい短い依頼か（「行列式を求めて」「この行列」だけ など）。文が長く、ほかの問いがあるなら聞き返さない。"""
    t = re.sub(r"\[\[.*?\]\]|\(.*?\)", "", text or "")
    return len(t.strip()) <= 18 and not re.search(r"なんで|なぜ|どう|ってなに|って何|とは|確かめ|関係|違い|意味", t)


def _try_tools(ctx: Ctx, text: str, choice: dict | None = None) -> dict | None:
    """計算の道具（calc_tools）で答えられれば計算の回答、無理なら None（いつもの経路に戻る）。
    choice を渡せば、モデルに道具を選ばせずにそれを使う。"""
    with ctx.timer("extract"):
        try:
            choice = choice or CTL.pick(ctx.llm, text)
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001
            if is_llm_unavailable(exc):
                raise
            ctx.debug.setdefault("warnings", []).append(f"calc tool pick failed: {type(exc).__name__}"[:120])
            return None
    ctx.debug["calc_tool"] = {"choice": choice}
    if not choice:
        return None
    bad = CTL.numbers_from_question(choice["args"], text)
    if bad:  # 質問に無い数を入れた（自分で計算した数）：信用しない
        ctx.debug["calc_tool"]["rejected"] = {"numbers_not_in_question": bad}
        return None
    if _tool_uses_exercise(choice):
        ctx.debug["calc_tool"]["rejected"] = "exercise"
        return None
    with ctx.timer("sympy"):
        try:
            tool = CTL.run(choice)
        except Exception as exc:  # noqa: BLE001 - 入力が足りない・形が合わない：いつもの経路へ
            ctx.debug["calc_tool"]["error"] = f"{type(exc).__name__}: {exc}"[:200]
            return None
    ctx.debug["calc_tool"].update(ok=tool.ok)
    if not tool.ok:  # 検算に通らない計算は出さない
        return None
    ctx.debug["route"] = "calc"
    # 「もっと詳しく」の書き直しはモデルが数を変えうるので出さない。前の計算が「作り直し」に使われないよう消す
    ctx.state["last_problem"] = None
    ctx.state["last_answer"] = None
    echo = {"latex": tool.echo, "operation_ja": ""} if tool.echo else None
    return ctx.response("answer", tool.text(), echo=echo, steps=tool.steps)


def _tool_uses_exercise(choice: dict) -> bool:
    from calc.schema import ExtractedProblem

    from . import exercise_hint as EH

    args = choice.get("args") or {}
    for M in [args.get("A"), args.get("matrix")]:
        if isinstance(M, list) and M and isinstance(M[0], list):
            try:
                if EH.match(ExtractedProblem(operation="det", matrices={"A": [[str(c) for c in r] for r in M]})):
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def _clarify_response(ctx: Ctx, text: str, tj: dict, amb: dict) -> dict:
    st = ctx.state
    with ctx.timer("generate"):
        body, opts = CL.build(ctx, text, tj, amb)
    topic = CL.topic_key(tj, text)
    used = list(st.get("clarify_used") or [])
    if topic not in used:
        used.append(topic)
    st["clarify_used"] = used
    st["pending"] = {"type": "clarify", "question": text, "topic": topic, "options": opts, "said": ctx.said}
    st["last_clarify"] = {"question": text, "topic": topic, "options": opts, "said": ctx.said}
    ctx.debug["route"] = "clarify"
    ctx.debug["char_count"] = char_count(body)
    options = [{"id": o["id"], "label": o["label"]} for o in opts] + [dict(CL.OMAKASE)]
    return ctx.response("clarify", body, options=options, allow_free_text=True)


def _clarify_choice(ctx: Ctx, pend: dict, opt: dict, *, omakase: bool) -> dict:
    st = ctx.state
    st["pending"] = None
    question = pend.get("question", "")
    ctx.said = pend.get("said")  # 待っていた質問が前の発言につないだものなら、学生の発言そのもの
    route = GOAL_TO_ROUTE.get(opt.get("goal", "image"), "concept")
    if route == "check_work":
        route = "procedure"
    query = f"{opt.get('query', '')} {opt['label']}".strip()
    q2 = f"{question}（知りたいこと: {opt['label']}）"
    ctx.debug["ambiguity"] = {"kind": "purpose", "choice": opt["id"], "omakase": omakase, "label": opt["label"],
                              "rewritten_query": query, "template": route}
    resp = _answer(ctx, route, q2, query)
    # 読んだ切り口を覚えて、「次：…」には未読の切り口だけを出す
    lc = ctx.state.get("last_clarify") or {}
    seen = list(dict.fromkeys((lc.get("seen") or []) + [opt["id"]]))
    if lc:
        lc["seen"] = seen
        ctx.state["last_clarify"] = lc
    rest = [o for o in (pend.get("options") or []) if o["id"] not in seen]
    chips = [{"id": "more_detail", "label": "もっと詳しく"}]
    if rest:
        chips.append({"id": f"alt:{rest[0]['id']}", "label": f"次：{rest[0]['label']}"})
    resp["chips"] = chips[:2]
    return resp


class _ExampleCtx:
    """説明用の例を別スレッドで作るときの入れ物。回答の記録（ctx.debug）を同時に書き換えないように分ける。"""

    def __init__(self, ctx: Ctx):
        self.llm = ctx.llm
        self.deps = ctx.deps
        self.debug: dict = {}


_EXAMPLE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tutor-example")


def _start_example(ctx: Ctx, question: str):
    """説明用の例の計算（LLM で例を決めて sympy で計算、約 2〜3 秒）を、教科書の検索・判定と同時に始める。
    教科書に答えがあれば（full）結果は使わずに捨てる。教科書外・一部だけのときは、書き始めるまでの待ちが縮む。"""
    side = _ExampleCtx(ctx)
    t0 = time.monotonic()

    def run():
        try:
            return WE.build(side, question), None
        except (LLMDownAbort, Exception) as exc:  # noqa: BLE001 - 例が作れなくても回答は返す
            return None, exc

    return {"future": _EXAMPLE_POOL.submit(run), "side": side, "t0": t0}


def _take_example(ctx: Ctx, job: dict):
    fut = job["future"]
    t_wait = time.monotonic()
    if fut.done():
        ex, exc = fut.result()
    else:
        with ctx.timer("example"):
            ex, exc = fut.result(timeout=120)
    ctx.debug["worked_example"] = {**job["side"].debug, "parallel": True,
                                   "wait_ms": int((time.monotonic() - t_wait) * 1000),
                                   "total_ms": int((time.monotonic() - job["t0"]) * 1000)}
    if exc is not None:
        ctx.debug.setdefault("warnings", []).append(f"worked example failed: {type(exc).__name__}: {exc}"[:200])
    return ex


def _start_tool(ctx: Ctx, question: str):
    """質問に具体的なデータがあれば、その問題そのものを calc_tools で解く（教科書の検索・判定と同時に）。"""
    if not CTL.has_data(question):
        return None
    side = _ExampleCtx(ctx)

    def run():
        try:
            choice = CTL.pick(side.llm, question, part=True)
            if not choice or CTL.numbers_from_question(choice["args"], question) or _tool_uses_exercise(choice):
                return choice, None
            tool = CTL.run(choice)
            return choice, (tool if tool.ok else None)
        except Exception:  # noqa: BLE001 - 解けなければ付けない
            return None, None

    return _EXAMPLE_POOL.submit(run)


def _take_tool(ctx: Ctx, fut):
    if fut is None:
        return None
    try:
        choice, tool = fut.result(timeout=60)
    except Exception:  # noqa: BLE001
        return None
    ctx.debug["problem_calc"] = {"choice": choice, "used": tool is not None}
    return tool


def _answer(ctx: Ctx, route: str, question: str, search_query: str, plan_job=None) -> dict:
    sparts = SA.parts()  # 聞かれたことだけに答える回答（TUTOR_STRICT_ANSWER、既定は空＝従来どおり）
    qa = QA.enabled()  # 小問に分けて教科書だけで答え、その答えから説明を組み立てる流れ（TUTOR_FLOW=qa）
    if qa:
        # 名指しの塊・概念の名前での検索、定理の証明、正誤表は qa でも使う（説明は小問の答えから組み立てるので、書く決まりは使わない）
        sparts = frozenset(sparts) | {"search"}
    # 説明用の計算の例は、strict では例を求められたときだけ作る（PoC g1c の h062：ブロック行列の「なぜ」に、関係の無い
    # 3 次の行列の転置の「計算の例」が付いた）。従来どおりなら判定を待たずに始める（教科書に答えがあれば捨てる）
    want_example = not qa and not ("asks" in sparts and not SA.asks_example(question))
    if (qa and QA.example_enabled() and _wants_example(route, question) and not CTL.has_data(question)
            and not _own_formula_check(ctx.said or question)):
        # qa の説明にも、計算エンジンで作った小さな数の例を付ける（2026-12-17 の実験：やり方を聞く質問に、手順を言葉で
        # 繰り返すだけで数の例が無く、具体的な例や計算の途中を見せてほしいと聞き直させた）。
        # 例の数はすべてコードが作る。モデルが本文で例の数を書くことはさせない（qa の説明は小問の答えだけが材料）
        want_example = True
    example_job = _start_example(ctx, question) if want_example else None
    # 答えに使う概念の名前（余因子展開 など）を、検索と同時に挙げさせる（strict の search）
    terms_job = _EXAMPLE_POOL.submit(SA.concept_terms, ctx.llm, question) if "search" in sparts else None
    # 「〜だよね？」の主張の取り出しは、教科書の検索・判定と同時に始める（判定は抜粋が決まってから）
    verdict_job = _start_verdict(ctx, question)
    # 質問の数そのものの計算（あれば、説明用の例の代わりに付ける）。問いの分解があれば、その計算を使う
    tool_job = _start_tool(ctx, question) if plan_job is None else None
    # 検索語と質問そのものの両方で探す（片方だけだと、別々の質問で外れた）
    hit = ctx.retrieve(search_query, top_k=5, decompose=True,
                       extra_queries=[question] if question.strip() != search_query.strip() else None)
    results = hit["results"]
    ctx.first_ranking = list(hit.get("ranking") or [])
    if "search" in sparts:
        results = _strict_expand(ctx, question, results, terms_job)
    if sparts:
        # 定理の証明も判定・引用に渡す（h062）。証明の見出しを直し、承認済みの正誤表を当てる
        results = SA.prepare(SA.with_proofs(results))
    # 教科書に答えがあるか（full / partial / none）。答えがあれば根拠の塊を先頭に並べ、教科書の内容を解説させる
    with ctx.timer("judge"):
        aj = AJ.judge(ctx.llm, question, results, strict=bool(sparts))
    if aj["verdict"] == "partial" and aj.get("missing"):
        # 「一部ある」なら、書かれていない部分で検索し直して、もう一度判定する（上位5件に入らなかっただけのことがある：
        # 対角化の手順で、4.2 の固有値の求め方が入らず「教科書に無い」と誤って知らせた）
        results, aj = _research_missing(ctx, question, results, aj, strict=bool(sparts))
    if aj["verdict"] == "none":
        # 「教科書にない」と決める前に、判定の言う足りない内容（無ければ質問）で探し直す。言い換えれば見つかる質問を
        # 「教科書にない」として一般知識で答え、誤りが多かった（3 つ目の 60 問：上三角行列の行列式）
        results, aj = _research_missing(ctx, question, results, {**aj, "missing": aj.get("missing") or question},
                                        strict=bool(sparts))
    plan = None
    if plan_job is not None:
        plan, pexc = PL.take(plan_job)
        _remark_claims(ctx, plan)
        ctx.debug["plan"] = PL.public(plan)
        if pexc is not None:
            ctx.debug.setdefault("warnings", []).append(f"plan failed: {type(pexc).__name__}: {pexc}"[:200])
        if plan and plan.get("exercise"):
            plan = {**plan, "done": []}  # 演習の行列は解かない
    if sparts and plan and PL.uncovered(plan) and not plan.get("exercise"):
        plan = _strict_code_calcs(ctx, question, plan)
    if sparts and aj["verdict"] in ("none", "partial"):
        # 教科書に無い・一部だけの判定は、回答の拒否・省略になる。問いごとの検索語で探し直す（PoC の h086・h053）
        results, aj = _strict_research(ctx, question, results, aj, plan)
    if sparts:
        results = SA.prepare(results)  # 探し直しで足した塊にも
    mode = aj["verdict"]
    if mode == "partial" and _partial_is_only_numbers(aj.get("missing", ""), plan):
        # 教科書に無いのが「この問題の数の答え」だけで、それをコードが計算した：教科書にある回答として書く（補足の段落・
        # 考えさせる設定を使わない）。5 つ目の 60 問の partial 26 問のうち 12 問がこれで、補足に書いた数の誤りが重大の多くだった
        mode = "full"
        aj = {**aj, "partial_as_full": aj.get("missing", "")}
    ctx.debug["answerable"] = {**aj, "support_uids": [results[i].get("uid") or results[i].get("entity_id")
                                                       for i in aj["support"] if i < len(results)]}
    sinfo: dict = {"parts": sorted(sparts)}
    if sparts:
        ctx.debug["strict"] = sinfo
    if qa and mode == "none":
        # 教科書に無いと決める前に、小問ごとの検索語で 1 回だけ探し直す（hv の i050・i037：質問全体の 1 回の検索で決めていた）
        results, aj, mode = _qa_rescue(ctx, question, plan, results, aj)
    results0 = results  # 近い教科書の箇所（教科書外の回答に添える）
    if qa and mode == "none":
        return _qa_outside(ctx, route, question, results0, plan, plan_job, tool_job, verdict_job)
    if "outside" in sparts and mode == "none" and "tiers" not in sparts:
        # 教科書に答えが無い質問は、モデルの知識で説明しない（教科書にない質問への回答・付け足しが重大 38 件中 15 件：origin_out.json）
        return _outside(ctx, route, question, search_query, results, plan, plan_job, tool_job, sinfo, verdict_job)
    if mode == "none":
        results = []
        context = ""
    else:
        results = AJ.reorder(results, aj["support"])
        results, added = _with_examples(results, len(aj["support"]))
        ctx.debug["answerable"]["examples_added"] = added
        context = build_context({"results": results})
        for i in range(len(aj["support"])):
            context = context.replace(f"[{i + 1}] 場所:", f"[{i + 1}]（主な根拠） 場所:", 1)
    sections = sections_for_prompt(results)
    all_cands = FG.candidates(results, ctx.hidden_figures())
    cands = all_cands if ctx.inline_figures() else []
    # 数値の例は計算エンジンで作ったものだけを使う（教科書にある回答でも、モデルに例題の数を書き写させると計算を誤った：
    # 修正に使っていない 60 問の重大な誤り 8 問のうち 5 問が本文中の数の誤り）。例題そのものは番号で触れ、学生は画面で開ける
    ex = _take_example(ctx, example_job) if example_job is not None else None
    # テンプレートの図（使うかどうかはコードが決める。教科書外の回答には出さない）
    fplan = None
    # 教科書外の回答でも出す：図の数は計算エンジンの結果なので確かめ済み。教科書に幾何の説明が無い質問ほど図が効く。
    # 質問の数の計算を付けるときは出さない（平行四辺形の頂点の質問に、連立方程式の解なしの図と文が付いた：4 つ目の 60 問）
    if ctx.inline_figures() and route in ("concept", "procedure", "reason") and not PL.tools(plan):
        try:
            fplan = FP.select(question, results, ex, ctx.hidden_figures())
        except Exception as exc:  # noqa: BLE001 - 図が作れなくても回答は返す
            ctx.debug.setdefault("warnings", []).append(f"figure plan failed: {type(exc).__name__}: {exc}"[:200])
    if fplan:
        cands = cands + [{"id": fplan["id"], "caption": fplan["caption"], "template": True}]
    ctx.debug["figure_plan"] = {"template": fplan["template"], "topic": fplan.get("topic"), "look": fplan["look"]} if fplan else None
    # 本文には数を書かせない。数の例は、計算エンジンの例・対比の例・図として、すべてコードが本文の外に付ける
    # （モデルに例を本文へ織り込ませると、図の行列の計算に別の例の答えを書くなど、2 つの例を混ぜた：新しい 60 問 2 回目）
    no_numbers = True
    # よく出る対比（重解でも対角化できる／できない など）は、計算エンジンで計算した例をコードが最後に付ける
    ctr = None
    if route in ("concept", "procedure", "reason") and os.environ.get("TUTOR_CONTRAST", "1") != "0":
        try:
            ctr = CTR.pick(question)
        except Exception as exc:  # noqa: BLE001 - 対比が作れなくても回答は返す
            ctx.debug.setdefault("warnings", []).append(f"contrast failed: {type(exc).__name__}: {exc}"[:200])
    ptools = PL.tools(plan) if plan_job is not None else [t for t in [_take_tool(ctx, tool_job)] if t]
    ptool = ptools[0] if ptools else None
    vrows = _take_verdict(ctx, verdict_job, question, plan, context)
    if qa:
        return _answer_qa(ctx, route, question, plan, plan_job, mode, aj, results, ptools, vrows, example_job)
    # 対比の例・この問題の計算があれば、説明用の例は付けない。質問に具体的な数があるのに、その問題の計算が無いときも付けない
    # （質問の数を借りて別の問題を作り、その答えが質問の答えに見えた：4 つ目の 60 問の垂線の足）
    show_ex = ex if (ex and not ctr and not ptool and not CTL.has_data(question)) else None
    base_extra = "\n\n".join(x for x in [FG.context_lines([c for c in cands if not c.get("template")]),
                                          FP.prompt_block(fplan) if fplan else "",
                                          WE.NO_NUMBERS_INSTRUCTION,
                                          WE.EXAMPLE_NOTE.format(op=G.OP_JA.get(show_ex["problem"].operation, "計算")) if show_ex else "",
                                          PL.prompt_block(plan) if plan else (PROBLEM_CALC_NOTE if ptool else ""),
                                          CTR.PROMPT_NOTE.format(topic=ctr["topic"]) if ctr else "",
                                          SUPPLEMENT_NOTE if mode == "partial" and _narrow_partial() and "outside" not in sparts else "",
                                          V.prompt_block(vrows)] if x)
    concrete = CTL.has_data(question) or any(a["kind"] == "compute" for a in (plan or {}).get("asks") or [])
    if sparts:
        base_extra = "\n\n".join(x for x in [base_extra, *_strict_blocks(sparts, plan, results, concrete, question)] if x)
    asked = "\n".join([question] + [a.get("text", "") for a in (plan or {}).get("asks") or []])

    def strict_text(t: str) -> str:
        """聞かれたことだけに答える回答の、コードの後処理（引用の印の確かめ・付け足しの節を消す・確かめていない当てはめを消す）。"""
        if not sparts:
            return t
        if "check_general" in sparts or "cite_all" in sparts:
            # 行の和・列の和と足す向きの取り違えを、コードの反例で消す（i215。条件の言い方が「〜場合は」でも拾う）
            t, ori = SA.orientation_check(t)
            if ori:
                sinfo.setdefault("orientation_dropped", []).extend(ori)
        if "cite_all" in sparts:
            # すべての文に根拠：根拠の印の無い文を消す（印はあとの確かめ entail のために残す）。h113
            t, cinfo = SA.cite_filter(t, results, bool(ptools), keep_first=bool(vrows))
            if cinfo["dropped"]:  # 書き直しごとに足す（最後の本文の確かめで上書きしない）
                sinfo.setdefault("cite_dropped", []).extend(cinfo["dropped"])
        else:
            # 教科書に一部だけのとき：抜粋と計算をつなぐ文（根拠つき）だけを残す。根拠の無い文は、一般知識の補足として出さない
            t, binfo = SA.bridge(t, results, bool(ptools))
            if binfo["kept"] or binfo["dropped"]:
                sinfo["bridge"] = binfo
        if "quote" in sparts:
            t, dropped = SA.bind(t, results, ctx.quotes)
            if dropped:
                sinfo.setdefault("quote_dropped", []).extend(dropped)
        if "asks" in sparts:
            t, rem = SA.strip_addons(t, asked)
            if rem:
                sinfo.setdefault("addons_removed", []).extend(rem)
        if "apply" in sparts:
            # 質問に無い例題の番号・学生の結果の正誤の言い切りを消す（数の無い質問・判定の無い質問では学生の結果は分からない：i285）
            t, unf = SA.drop_unfounded(t, question, judge_ok=concrete or any(r.get("verdict") for r in vrows or []))
            if unf:
                sinfo.setdefault("unfounded", []).extend(unf)
        if "apply" in sparts and concrete:
            # はい・いいえの判定（V）かコードの計算がある質問は、最初の文の結論を残す（判定・計算の結果に合わせて書かせている。
            # 判定と逆なら書き直し・差し替え済み）。2 文目からの、この問題についての言い切りは計算を指していなければ消す（h086・h120）
            t, wh = SA.withhold(t, keep_first=any(r.get("verdict") for r in vrows or []) or bool(ptools))
            if wh:
                sinfo.setdefault("withheld", []).extend(wh)
        return t
    ctx.thinking = G._think_for(mode)
    ctx.debug["thinking"] = ctx.thinking
    # 質問の行列と、コードが計算した行列（積・逆行列など）は、本文に書いても確かめ済み
    allowed = WE.matrix_keys("\n".join(f"{t.echo}\n{t.answer}\n" + "\n".join(st.get("after_latex") or "" for st in t.steps)
                                       for t in ptools)) if ptools else None
    # 説明を書く・確かめる呼び出しに渡す質問は、左肩の転置（ᵗA・{}^tA）を後ろに付く形（Aᵀ）に直す。教科書の書き方は
    # 後ろの文字の転置だが、モデルは前の文字の転置と読んだ（6 つ目の 120 問 h026・h025：「a を転置する」と書いた）
    wq = CI.normalize_transpose(question)

    def write(more: str = ""):
        """説明を書く（確かめの指摘 more があれば、それも指示に足して回答全体を書き直す）。結論の判定と最初の文が逆なら 1 回書き直す。"""
        extra = "\n\n".join(x for x in [base_extra, more] if x)
        out = _generate_checked(ctx, route, wq, context, sections, extra, mode, aj.get("missing", ""), cands, None,
                                no_numbers=no_numbers, fplan=fplan, allowed=allowed, strict=sparts)
        t = _cut_imitation(out[0])
        if vrows and V.contradicts(t, vrows):
            # 判定を渡しても、学生の言い方に引きずられて逆の結論を書いた：判定を言い直して全体を書き直す
            ctx.debug.setdefault("verdict_check", []).append({"contradicted": V.first_sentence(t)[:120]})
            out = _generate_checked(ctx, route, wq, context, sections, extra + "\n\n" + V.fix_instruction(vrows), mode,
                                    aj.get("missing", ""), cands, None, no_numbers=no_numbers, fplan=fplan, allowed=allowed,
                                    strict=sparts)
            t = _cut_imitation(out[0])
            if V.contradicts(t, vrows):  # 2 回とも逆：最初の文を判定どおりの定型の文にする（逆の結論は画面に出さない）
                t = V.force_first(t, vrows)
                ctx.debug["verdict_check"].append({"forced": True})
        if mode == "partial" and _narrow_partial():
            t = _trim_supplement(t)
        t = strict_text(t)
        return (t, *out[1:])

    text, ginfo, used, finfo, qc = write()
    calc_md = (PL.blocks(plan) if plan_job is not None else CTL.block(ptool)) if ptool else ""
    # 教科書の抜粋・コードの計算結果と照らし合わせる（問いの確かめと同時に動かす）。挙げられた文だけ書き直す
    gjob = None
    if GR.enabled() and text.strip():
        facts = "\n".join(f"- {PL._plain(t.answer)}" for t in ptools)
        ctx.progress("ground")
        gjob = (_EXAMPLE_POOL.submit(GR.check_and_fix, ctx.llm, question, context, text, facts), time.monotonic())
    # 数の防火壁（質問に具体的な数があるとき）。モデルに値の主張を書き出させる網は、確かめ・書き足しと同時に動かす
    fw = WE.enabled_firewall() and text.strip() and (CTL.has_data(question) or any(
        a["kind"] == "compute" for a in (plan or {}).get("asks") or []))
    cjob = _EXAMPLE_POOL.submit(WE.claims_llm, ctx.llm, question, text) if fw and _claim_net() else None
    if plan and PL.needs_cover(plan):
        text = _cover(ctx, question, plan, text, calc_md, context, vrows)
    if gjob is not None:
        text = _apply_ground(ctx, gjob, text)
    if fw:
        text = _firewall(ctx, question, text, ptools, cjob, allowed)
    if VC.enabled() and text.strip():
        # 確かめには、このあと付く計算・例も渡す（本文の「下の計算の例で〜が分かる」を、例の実際の数と照らせるように）
        appendix = "\n\n".join(x for x in [calc_md, WE.fallback_block(show_ex) if show_ex else "", ctr["md"] if ctr else ""] if x)
        if sparts:
            # strict：指摘された文を書き直さずに消す。書き直しは誤った指摘を回答に持ち込んだ（PoC g1h の i285：確かめが
            # 抜粋の例題の答えを学生の問題の答えと取り違えて指摘し、書き直しが「あなたの判定（楕円）は正しく」と書いた。i182 も同じ形）
            text = _verify_delete(ctx, wq, context, ptools, vrows, text, appendix)
        else:
            rewritten = _verify(ctx, wq, context, ptools, vrows, text, write,
                                (lambda t: _firewall(ctx, question, t, ptools, _EXAMPLE_POOL.submit(WE.claims_llm, ctx.llm, question, t)
                                                     if _claim_net() else None, allowed)) if fw else None, appendix)
            if rewritten is not None:
                text, ginfo, used, finfo, qc = rewritten
    if sparts:
        # 問いの書き足し（_cover）・確かめの後の本文にも、もう一度かける。消したものは最後の本文の分だけ記録する
        for k in ("addons_removed", "withheld", "unfounded"):
            sinfo.pop(k, None)
        text = strict_text(text)
        if "cite_all" in sparts and text.strip():
            # 根拠の印のある文が根拠から言えるかを、まとめて 1 回確かめる（言えない・分からない文は消す）
            talk = [a.get("text", "") for a in (plan or {}).get("asks") or []]
            with ctx.timer("entail"):
                text, einfo = SA.entail(ctx.llm, wq, results, _tool_facts(ptools), text, effort=VC.effort(), asks=talk or None)
            sinfo["entail"] = einfo
            # 「もっと詳しく・短く」の書き直しも同じ確かめを通すために、根拠の印のついた本文と抜粋・計算を残す
            sinfo["_tagged"] = text
            text = SA.finalize_tags(text, results, ctx.quotes)
            if "quote" in sparts:
                text, _dropped = SA.bind(text, results, ctx.quotes)
        elif "check_general" in sparts and text.strip():
            # 一般化・条件の言い切りの文だけを確かめる（PoC g1d の h113。すべての文を確かめる cite_all は正しい文まで消した：g1f）
            talk = [a.get("text", "") for a in (plan or {}).get("asks") or []]
            with ctx.timer("entail"):
                text, einfo = SA.check_general(ctx.llm, wq, context, _tool_facts(ptools), text, effort=VC.effort(),
                                               asks=talk or None)
            sinfo["entail"] = einfo
            sinfo["_general_ctx"] = True
        sinfo["quotes"] = [{k: ctx.quotes[q][k] for k in ("uid", "part", "kind", "where")} for q in SA.used(text, ctx.quotes)]
        sinfo["expl_chars"] = char_count(SA.strip_tokens(text))
    tiers = None
    if "tiers" in sparts:
        # 信頼の段：確かめた部分（引用・計算・コードの判定）と、モデルの説明（AIによる説明）を分ける。モデルの説明は消さない
        tiers = _assemble_tiers(ctx, question, plan, mode, aj, results, results0, text, calc_md, show_ex, ctr, vrows,
                                verdict_job, from_plan=plan_job is not None)
        sinfo["tier"] = tiers["tier"]
        text = tiers["text"]
        if ctr:
            ctx.debug["contrast"] = ctr["topic"]
        calc_md, show_ex, ctr = "", None, None  # 確かめた段に入れた
    if calc_md:
        text = text.rstrip() + "\n\n" + calc_md
    if show_ex:
        # 説明の書き手は例の中身を見ていない：例について言い切った文は、例を指すだけの文にする（i074）
        text, changed = WE.neutralize_example_claims(text)
        if changed:
            ctx.debug.setdefault("worked_example", {})["neutralized"] = changed
        text = text.rstrip() + "\n\n" + WE.fallback_block(show_ex)
        ctx.debug.setdefault("worked_example", {})["appended"] = True
    # 説明の文を 1 文ずつ確かめ、誤りの文だけ直す（直せなければ消す）。コードが足す対比の例はこのあと
    claim_notice = None
    if CC.enabled():
        try:
            with ctx.timer("claim_check"):
                text, cinfo = CC.check_and_fix(ctx.llm, question, text, on_stage=lambda: ctx.progress("claim_fix"))
            ctx.debug["claim_check"] = cinfo
            if cinfo.get("removed"):
                claim_notice = "確かめきれなかった文を省いています。"
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001 - 確かめに失敗しても回答は返す（注意書きを出す）
            if is_llm_unavailable(exc):
                raise
            ctx.debug.setdefault("warnings", []).append(f"claim check failed: {type(exc).__name__}: {exc}"[:200])
            claim_notice = "回答の文を確かめきれていません。教科書でも確かめてください。"
    if (ctx.debug.get("verify_claims") or {}).get("removed"):  # 書き直しても誤りとされた文を消した
        claim_notice = "確かめきれなかった文を省いています。"
    if ctr:
        text = text.rstrip() + "\n\n" + ctr["md"]
        ctx.debug["contrast"] = ctr["topic"]
    figs = FG.public([u for u in used if not u.get("template")], results)
    if fplan and f"[[fig:{fplan['id']}]]" in text:
        figs = figs + [FP.public(fplan)]
    ctx.debug["figures"] = {**finfo, "inline_figures": ctx.inline_figures(), "hidden": sorted(ctx.hidden_figures())}
    ctx.debug["route"] = route
    ctx.debug["char_count"] = ginfo["char_count"]
    notice = None
    if qc.get("rules_left"):
        notice = "一部の記述を教科書の用語で確かめきれていません。教科書でも確かめてください。"
    if qc.get("unchecked_numeric_left"):
        notice = ((notice + " ") if notice else "") + "数値の例は確かめていません。"
    if claim_notice:
        notice = ((notice + " ") if notice else "") + claim_notice
    if PL.strict() and PL.uncovered(plan):
        notice = ((notice + " ") if notice else "") + MSG_CALC_UNVERIFIED
    if sinfo.get("withheld"):
        notice = ((notice + " ") if notice else "") + SA.MSG_WITHHELD
    for a in (sinfo.get("entail") or {}).get("empty_asks") or []:
        # 根拠から言えない文を消して、問いに答える文が残らなかった（書き直して埋めない。確かめた部分だけを出す）
        notice = ((notice + " ") if notice else "") + SA.MSG_EMPTY_ASK.format(ask=a)
    if mode == "none":
        notice = (SA.MSG_OUTSIDE_NOTICE if tiers else MSG_NOT_IN_TEXTBOOK) + (" " + notice if notice else "")
    elif mode == "partial":
        miss = _notice_missing(aj.get("missing") or "", question, ptools)
        notice = (f"教科書を探しましたが、「{miss}」についての説明は見つかりませんでした。" if miss else MSG_PARTIAL_GENERIC) \
            + (SA.MSG_PARTIAL_TAIL if "outside" in sparts else "「補足」以降は一般的な説明です。") + (" " + notice if notice else "")
    if mode != "full":  # 教科書に足りなかった質問を記録する（先生が教科書の不足を知る材料、KG の不完全さの分析）
        gaps = list(ctx.state.get("gaps") or [])
        gaps.append({"question": question, "verdict": mode, "missing": aj.get("missing", "")})
        ctx.state["gaps"] = gaps[-50:]
    # 出典は判定の根拠の塊を優先し、足りなければモデルが挙げた番号
    support_refs = list(range(1, len(aj["support"]) + 1))
    used_refs = support_refs + [n for n in (ginfo.get("refs") or []) if n not in support_refs]
    cites = citations(results, text, used=used_refs, max_items=2) if results else []
    ctx.debug["citations"] = {"refs": ginfo.get("refs"), "support": support_refs, "chosen": cites}
    unused = [f for f in all_cands if f["id"] not in {u["id"] for u in used}]
    ctx.state["last_answer"] = {"route": route, "question": question, "text_md": text, "context": context[:3000],
                                "grounding": mode,
                                "citations": cites, "search_query": search_query, "figures": figs,
                                "figure_pool": FG.public(unused, results),
                                "quotes": {q: ctx.quotes[q] for q in SA.used(text, ctx.quotes)}}
    if sinfo.pop("_general_ctx", None):
        ctx.state["last_answer"]["strict_general"] = {"facts": _tool_facts(ptools)[:3000], "question": wq}
    if "_tagged" in sinfo:
        ctx.state["last_answer"]["strict_cite"] = {"tagged": sinfo.pop("_tagged"), "results": SA.compact(results),
                                                   "facts": _tool_facts(ptools)[:3000], "question": wq}
    chips = [{"id": "more_detail", "label": "もっと詳しく"}, {"id": "shorter", "label": "もっと短く"}]
    if unused and not used:  # 図が候補にあるのに本文に入れなかった（入れない設定を含む）ときは「図で見る」を出す
        chips = [{"id": "figure", "label": "図で見る"}, {"id": "more_detail", "label": "もっと詳しく"}]
    if tiers:
        # 書き直し（もっと詳しく・短く）はモデルの説明だけを書き直し、確かめた段はそのまま組み直す
        ctx.state["last_answer"].update(text_md=tiers["model_md"], tiers=tiers["state"])
        if tiers["hidden"]:
            chips = []  # 教科書外の説明は「それでも説明を見る」で見せる。書き直しの入り口は出さない
    resp = ctx.response("answer", text, chips=chips, citations=cites, notice=notice, figures=figs,
                        grounding={"full": "textbook", "partial": "partial", "none": "none"}[mode])
    if tiers:
        resp.update(tier=tiers["tier"], blocks=tiers["blocks"],
                    unverified_explanation=tiers["model_md"] if tiers["hidden"] else None,
                    unverified_hidden=tiers["hidden"])
    return resp


def _qa_rescue(ctx: Ctx, question: str, plan: dict | None, results: list[dict], aj: dict):
    """qa の流れで判定が none のとき：小問に分け、小問ごとに探し直し、組み合わせの判定をもう一度（1 回まで）。"""
    t0 = time.monotonic()
    asks = (plan or {}).get("asks") or [{"text": question, "kind": "explain"}]
    info: dict = {}
    try:
        subs = QA.sub_questions(ctx.llm, CI.normalize_transpose(question), asks,
                                uncovered=[i for i, a in enumerate(asks) if a.get("kind") == "compute"])
        have = {r.get("uid") or r.get("entity_id") for r in results}
        extra: list[dict] = []
        for hit in ctx.retrieve_many([sq["q"] for sq in subs], top_k=4, decompose=False):
            if isinstance(hit, Exception):
                raise hit
            for r in SA.prepare(SA.with_proofs(hit["results"])):
                k = r.get("uid") or r.get("entity_id")
                if k and k not in have:
                    have.add(k)
                    extra.append(r)
        info = {"subs": [x["q"] for x in subs], "added": [r.get("uid") for r in extra]}
        if extra:
            merged = (results + extra)[:12]
            with ctx.timer("judge"):
                aj2 = AJ.judge(ctx.llm, question, merged, strict=True)
            info["second"] = aj2["verdict"]
            if aj2["verdict"] != "none":
                results, aj = merged, {**aj2, "qa_rescue": True}
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 探し直せなくても、前の判定で続ける
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"qa rescue failed: {type(exc).__name__}"[:120])
    info["ms"] = int((time.monotonic() - t0) * 1000)
    ctx.debug["qa_rescue"] = info
    mode = aj["verdict"]
    if mode != "none":
        results = SA.prepare(AJ.reorder(results, aj["support"]))
    return results, aj, mode


# 学生の式をなぞっただけの計算の見出しと、答えのモデルに渡す断り書き（PL.restates_claim）
CLAIM_TITLE = "あなたの式の計算（値だけを確かめました。この式で求めてよいかは確かめていません）"
CLAIM_NOTE = ("（次の計算は、学生が質問に書いた式の値を計算し直しただけです。値が合っているかしか確かめておらず、"
              "その式が問いの答えを求める正しい方法かは確かめていません。方法が正しいかは、教科書の内容とほかの計算で判断してください）")


def _remark_claims(ctx: Ctx, plan: dict | None) -> None:
    """発言を書き直したときは、「学生の式をなぞっただけの計算」の印（PL.restates_claim）を学生の発言そのものでも付ける。
    計画は書き直した文で印を付けるが、言い回しが変わると印が外れる（r17）。書き直した文で付いた印は外さない（r18：「なんで？」の
    ように学生の式が前の発言にあるとき、学生の発言だけで付け直すと外れる）。"""
    if not ctx.said or not plan:
        return
    said = CI.normalize_transpose(ctx.said)
    for d in plan.get("done") or []:
        try:
            d["student_claim"] = bool(d.get("student_claim")) or PL.restates_claim(d, said)
        except Exception:  # noqa: BLE001 - 読めなければ、計画の印のまま
            continue


def _claim_results(plan: dict | None, plan_job, support: list) -> list:
    """説明の根拠に残した計算のうち、学生の式をなぞって学生の結果を出し直しただけのもの（PL.restates_claim の印）。"""
    if plan_job is None:
        return []
    marked = [d["result"] for d in (plan or {}).get("done") or [] if d.get("student_claim")]
    return [t for t in support if any(t is m for m in marked)]


def _qa_calcs(plan: dict | None, plan_job, ptools: list) -> list:
    """確かめた計算（計算の問いの答えと照合済みの計算・コードで作った計算）。分解が無いときは質問の数の計算。"""
    if plan_job is None:
        return list(ptools or [])
    return [d["result"] for d in (plan or {}).get("done") or [] if d.get("matched") or d.get("tool") == "strict_code"]


def _answer_qa(ctx: Ctx, route: str, question: str, plan: dict | None, plan_job, mode: str, aj: dict,
               results: list[dict], ptools: list, vrows: list[dict], example_job=None, redo: dict | None = None) -> dict:
    """小問に分けて教科書の文と計算だけで答え、その答えから説明を組み立てる（qa_flow.py）。
    redo を渡すと（直前の説明への注文：_answer_redo）、検索・小問の答えはせず、前の回答の小問の答えと教科書の文で
    説明だけを書き直す（書いたあとの確かめは同じものを通す）。"""
    wq = CI.normalize_transpose(question)
    asks = (plan or {}).get("asks") or [{"text": question, "kind": "explain"}]
    tools = _qa_calcs(plan, plan_job, ptools)
    # 分解が残したほかの計算（説明・はい/いいえの根拠として確かめに通ったもの）も、答えと説明の材料にする（画面の ✓ 欄は照合した計算だけ。
    # hv の i013・i221：照合が「一部」の計算を材料から外して、値が出なかった）
    kept = [d["result"] for d in (plan or {}).get("done") or []] if plan_job is not None else list(tools)
    support = [t for t in kept if not any(t is m for m in tools)]
    # 学生が書いた式をなぞって学生の結果を出し直しただけの計算（PL.restates_claim）は、確かめた欄に置かない。値しか確かめていないので、
    # 答えのモデルにもそう書いて渡す（セット A の 7 の答え合わせ：P⁻¹Q だけが確かめた欄に出て「はい」と答えた）
    claims = _claim_results(plan, plan_job, support)
    support = [t for t in support if not any(t is c for c in claims)]
    kept = [t for t in kept if not any(t is c for c in claims)]
    # 説明の材料にする計算と、画面に出す計算を同じにする（hv の qa2：根拠の計算を材料にしながら画面に出さず、「下の計算を見ると」と
    # 書いた回答が 60 中 15）。問いと照合した計算のあとに、説明の根拠として残した計算を出す
    facts = _tool_facts(tools + support) + (("\n" + CLAIM_NOTE + "\n" + _tool_facts(claims)) if claims else "")
    # 掃き出しの途中で次の一手を聞く問いは、学生がどこまで済ませたかを手順と照らし合わせて、材料の先頭に置く（progress.py。
    # セット A の確かめで、同じ列の残りの一手を飛ばして次の列を案内した）
    said = CI.normalize_transpose(ctx.said) if ctx.said else wq  # 学生の発言そのもの（前の発言をつないでいれば、今の発言だけ）
    try:
        next_note = PG.next_step_note(said, tools + support)
    except Exception as exc:  # noqa: BLE001 - 照らし合わせられなくても答えは続ける
        next_note = ""
        ctx.debug.setdefault("warnings", []).append(f"next_step failed: {type(exc).__name__}"[:200])
    old_prog = _progress_tool((ctx.state.get("reveal_hold") or {}).get("progress"))
    next_from_hold = False
    if not next_note and old_prog is not None:
        # この回の計算と照らし合わせられなかった（分解が粗い段の計算を選んだ・別の形で解いた）：前に預けた問題の掃き出しの段と
        # 照らし合わせる（2026-12-18 の会話 h2。同じ問いで、回によって「読み取れませんでした」になった）。学生が行を書いて
        # いれば行で確かめられる。操作だけのときは、この回に照らし合わせられる計算が無い続きの発言のときだけ使う
        # （別の問題の操作を、前の問題の段に当てない）
        # この回に、預けた問題と違う問題の掃き出しがあれば使わない（学生の行が 1 行だけ、別の問題の段に偶然合うことがある：astra6.3）
        hold_resp = ctx.state["reveal_hold"]["resp"]
        other = any(PG._row_steps(t)[0] and not _same_problem(hold_resp, _tool_part(t)) for t in tools + support)
        if not other and (PG.student_rows(said) or ctx.said):
            try:
                next_note = PG.next_step_note(said, [old_prog])
            except Exception as exc:  # noqa: BLE001
                ctx.debug.setdefault("warnings", []).append(f"next_step(hold) failed: {type(exc).__name__}"[:200])
            next_from_hold = bool(next_note)
    if next_note:
        facts = next_note + "\n" + facts
    # 解が無数にある連立方程式に、学生が解の 1 つだけを答えとして見せたときは、そう書いて材料の先頭に置く（student_answer.py。
    # セット A の確かめで「はい、解の一つとしては正しいです」と始め、一般解を任意のように書いた）
    try:
        partial_note = SAN.partial_solution_note(said, tools + support)
    except Exception as exc:  # noqa: BLE001 - 照らし合わせられなくても答えは続ける
        partial_note = ""
        ctx.debug.setdefault("warnings", []).append(f"partial_solution failed: {type(exc).__name__}"[:200])
    if partial_note:
        facts = partial_note + "\n" + facts
    calc_md = "\n\n".join([CTL.block(t, title="この問題の計算" if len(tools) == 1 else f"この問題の計算（{i + 1}）")
                            for i, t in enumerate(tools)]
                           + [CTL.block(t, title="計算（説明の根拠）") for t in support])
    if calc_md and any(d.get("augmented_as_system") and any(d["result"] is t for t in tools)
                       for d in (plan or {}).get("done") or []):
        # 最後の列を右辺とみて解いたことは、説明つきの回答でも計算の欄の先頭に書く（Opus のレビュー：注記は計算だけの回答に
        # しか付かず、読み方が学生の意図と違っても気づけなかった）
        calc_md = AUGMENTED_NOTE + "\n\n" + calc_md
    claim_md = "\n\n".join(CTL.block(t, title=CLAIM_TITLE) for t in claims)
    if redo is not None and redo["base"].get("calc"):
        # 計算の付いた答えへの書き直しの注文：前の答えの計算をそのまま材料と画面に使う（検索・計算はし直さない）
        facts, calc_md = redo["base"].get("facts") or "", redo["base"].get("calc_md") or ""
    # 進め方がヒントか未選択の学生の、自分の数の問題の計算（答えまである）は、回答には出さずに預けてボタンで出す。
    #  next_step：途中まで解いて次の一手を聞いた（材料は次の一手だけ。どこまで済んだか読めなければ説明を書かず、行列を送ってもらう）
    #  method：やり方を聞いた（材料から計算の値を外す）
    #  check：自分の答え・式・はい／いいえを確かめた（正誤を決めるのに値は材料に残し、正しい答えは書かせない）
    # 2026-12-18 開発者の方針：答え合わせは正誤・違う所・次の一手だけ、正しい答えはボタンで。前の問題を預けたまま続けての質問で
    # 別の計算をした（AB を預けたまま「BA も同じやり方？」）ときは、その値も出さず、前の預けをそのまま残す（hold_side）
    held_calc, hold_kind, hold_side = "", "", False
    pref = ctx.state.get("reveal_pref")
    seen = ctx.state.get("answer_seen")
    # 答えを見せた問題の続き。根拠の計算（support）も、すべて見せた問題の計算に限る（新しい数の計算が伏せずに出た：Opus の
    # レビュー。見せた問題の数の寄せ集めも通った：astra6.3）
    seen_all = bool(seen and tools and all(_seen_answer(seen, _tool_part(t)) for t in tools + support))
    gate_on = bool(redo is None and calc_md and reveal_enabled() and pref in ("hint", None) and not seen_all)
    if not calc_md and next_from_hold and redo is None and reveal_enabled() and pref in ("hint", None):
        # この回に計算は無いが、預けた問題の段と照らし合わせた次の一手：次の一手だけを書かせる（astra6.3：書き方の制限が外れていた）
        hold_kind, facts = "next_step", next_note
    elif gate_on and (next_note or ctx.debug.get("next_ask")):
        hold_kind = "next_step"
        held_calc, calc_md, facts = calc_md, "", next_note
    elif gate_on and (tools or support):
        yesno = any(a.get("kind") == "yesno" for a in asks)
        hold_kind = "check" if (claims or partial_note or yesno) else "method"
        held_calc, calc_md = calc_md, ""
        if hold_kind == "method":
            facts = ""
        else:
            # 答え合わせ：計算の全文は渡さず、確かめた正誤・違う箇所・やり方の段の名前だけ（_check_facts）。学生の式を計算し直した
            # 欄（claim_md）も、正しい式なら答えそのものなので出さない
            safe = SAN.partial_solution_note(said, tools + support, general=False) if partial_note else ""
            facts, claim_md = _check_facts(said, tools + support, vrows, safe), ""
    if held_calc:
        old = ctx.state.get("reveal_hold")
        if old and ctx.said and not any(_same_problem(old["resp"], _tool_part(t)) for t in tools + support):
            # 前の問題を預けたままの続けての質問で、同じ問題と確かめられない計算：前の預けを上書きしない（次の一手の質問で、
            # 分解が別の粗い解き方（2 段）を選び、1 段ずつの手順の預けを置きかえた：2026-12-18 の会話 h2）
            hold_side = True
    method_hold = hold_kind in ("method", "check")
    code_md = SA.verdict_md(vrows)
    # 最初の検索の上位 8 塊を、判定・探し直しが集めた塊のあとに必ず足す（bench_v2 dev 576 問：判定の根拠を先頭に並べ替えると、
    # 最初の並びにあった答えの塊が材料から外れた。集めた塊だけ 0.951 → 最初の上位 8 を足すと 0.977。bench_agentic_dev.md）
    if redo is not None:
        sents, answers = _redo_material(redo["base"])
        premise_md = ""
        info = {"redo": redo["kind"]}
        ctx.debug["qa"] = info
    else:
        if QA.first_top_enabled():
            results = QA.with_first_top(results, ctx.first_ranking)
            sents_all = QA.sentences(results, max_units=QA.MAX_EVIDENCE_UNITS)
        else:
            sents_all = QA.sentences(results)
        bad = QA.unit_premise_failures(sents_all, question)  # 前提が成り立たない定理の文は答えに使わない
        sents = [x for x in sents_all if x[0].rsplit("-", 1)[0] not in bad]
        premise_md = "\n\n".join(dict.fromkeys(bad.values()))
        info: dict = {"premise_excluded": sorted(bad)}
        if next_note:
            info["next_step"] = next_note
        if next_from_hold:
            info["next_from_hold"] = True
        if partial_note:
            info["partial_solution"] = partial_note
        if hold_kind == "check":
            info["check_facts"] = facts[:1500]
        if seen_all:
            info["answer_seen"] = True
        ctx.debug["qa"] = info
        with ctx.timer("qa_subs"):
            subs = QA.sub_questions(ctx.llm, wq, asks, uncovered=PL.uncovered(plan) if plan_job is not None else None)
        with ctx.timer("qa_answer"):
            answers = QA.answer_subs(ctx.llm, wq, subs, sents, facts)
        # 「教科書には書かれていない」の小問は、その小問の文で検索し直し（例題・注・付録も対象）、その小問だけもう一度答える（1 回まで）。
        # hv の 60 問の不足：検索が質問全体で 1 回だけで、教科書にある内容を「書かれていない」とした（i037・i050・i084・i172 …）
        silent_idx = [i for i, a in enumerate(answers) if a["silent"]]
        if silent_idx:
            t0 = time.monotonic()
            have = {r.get("uid") or r.get("entity_id") for r in results}
            extra: list[dict] = []
            for hit in ctx.retrieve_many([answers[i]["q"] for i in silent_idx], top_k=4, decompose=False):
                if isinstance(hit, Exception):  # 探し直せなくても、前の答えで続ける
                    ctx.debug.setdefault("warnings", []).append(f"qa research failed: {type(hit).__name__}")
                    continue
                for r in SA.prepare(SA.with_proofs(hit["results"])):
                    k = r.get("uid") or r.get("entity_id")
                    if k and k not in have:
                        have.add(k)
                        extra.append(r)
            new_sents = [x for x in QA.sentences(extra, max_units=len(extra)) if x[0].rsplit("-", 1)[0] not in bad]
            retry_info = {"silent": len(silent_idx), "added_units": [r.get("uid") for r in extra]}
            if new_sents:
                sents = sents + new_sents
                with ctx.timer("qa_answer"):
                    again = QA.answer_subs(ctx.llm, wq, [answers[i] for i in silent_idx], sents, facts)
                for i, a in zip(silent_idx, again):
                    answers[i] = {**answers[i], **{k: a[k] for k in ("answer", "silent", "cite", "calc")}}
                retry_info["resolved"] = sum(1 for i in silent_idx if not answers[i]["silent"])
            retry_info["ms"] = int((time.monotonic() - t0) * 1000)
            info["retry"] = retry_info
        info["answers"] = [{k: a.get(k) for k in ("ask", "q", "answer", "cite", "silent")} for a in answers]
        if all(a["silent"] for a in answers) and not facts.strip() and not calc_md and not premise_md and not held_calc:
            # 探し直しても小問がすべて教科書に無く、計算も無い：教科書外の質問と同じに出す（「一部は教科書にない」の表示、関係の無い出典、
            # 材料の無い説明を出さない。LMS の確認の「ジョルダン標準形を教えて」「det(A+B)=det A+det B でいいよね？」）
            resp = _qa_outside(ctx, route, question, results, plan, plan_job, None, None, code_md=code_md)
            ctx.debug["qa"] = {**info, **ctx.debug.get("qa", {}), "all_silent": True}
            return resp
    # 教科書の図：使った文（と前後 1 文）が参照している図を、その引用の直後に添える（コードが選ぶ。学生の「図を入れない」設定に従う）
    book_figs: list[dict] = []
    ref_md, ref_blocks = QA.reference_md(answers, sents, figures=ctx.inline_figures(), hidden=ctx.hidden_figures(),
                                         fig_out=book_figs)
    # 補足の図（事前に作って点検した図。TUTOR_AUX_FIGS=1）：答えに使った塊から対応表でコードが 1 枚選び、モデルの判定
    # （質問の中心と合うか）を、説明の組み立てと並行に走らせる。両方が通ったときだけ、回答の下の閉じた 1 行として出す
    aux_fig, aux_future = None, None
    if AX.enabled() and ctx.inline_figures() and redo is None:
        aux_fig = AX.pick([b["uid"] for b in ref_blocks], hidden=ctx.hidden_figures(),
                          shown=[k[4:] for k in ctx.state.get("shown_figs") or [] if k.startswith("aux|")])
        if aux_fig:
            aux_future = _AUX_POOL.submit(_aux_gate_call, ctx, wq, aux_fig)
    tail = _qa_tail(calc_md, code_md, premise_md, ref_md)
    if ctx.on_progress and (tail or claim_md):  # 計算と教科書の該当箇所を先に見せる（説明はこのあと）
        try:
            ctx.on_progress({"type": "partial", "text_md": "\n\n".join(x for x in [claim_md, tail] if x), "figures": book_figs,
                             "has_calc": bool(calc_md or code_md or claim_md),
                             "elapsed_ms": int((time.monotonic() - ctx.t0) * 1000)})
        except Exception:  # noqa: BLE001
            pass
    # 教科書の例（例・例題と解答）：答えに使った塊のすぐあとに例があれば、説明を書く前に選んで説明の材料にする
    # （2026-12-17 の実験：言葉だけの説明で、具体的な例を聞き直させた。2026-12-18 利用者：例が説明の下に別に出て説明と
    # つながっていない。例を説明に盛り込んでほしい）
    no_ex = _no_example_reason(ctx, question, plan)
    book_grp = None
    # 答えを預けたときは、学生の問題の代わりに例でやり方を見せる（学生の数がある質問でも、教科書の例・別の数の計算の例を付ける）
    book_ok = (_wants_book_example(route, question) and not (tools or support or claims)) or (
        method_hold and route in ("concept", "procedure") and not _EXAMPLE_NO.search(question))
    if (QA.example_enabled() and book_ok
            and not no_ex and redo is None and not _NOT_BOOK.search(ctx.said or question)):
        shown_book = [k[5:] for k in ctx.state.get("shown_figs") or [] if k.startswith("book|")]
        main = {c.rsplit("-", 1)[0] for c in (answers[0].get("cite") or [])} if answers else set()
        book_grp = BX.pick([b["uid"] for b in ref_blocks], shown_book, ranking=ctx.first_ranking, main=main,
                           figures=ctx.inline_figures(), hidden=ctx.hidden_figures(), fig_out=book_figs)
    book_src = BX.source(book_grp) if book_grp else ""
    if book_src and method_hold and any(WE._in_text(M, book_src) for M in _student_matrices(tools + support, question)
                                        + _student_matrices([], ctx.said or "")):
        # 答えを預けたのに、教科書の例が学生の問題そのもの（例題の行列を写した問題）：例の解答が学生の答えになる（Opus の再レビュー
        # 2026-12-21）。教科書の例は出さず、別の数の計算の例にする
        info["book_example_skipped"] = "student_numbers"
        book_grp, book_src = None, ""
    # システムが計算した例（教科書の例が無いときだけ）。例をたどる段の材料にするので、説明を書く前に受け取る
    ex = _take_example(ctx, example_job) if example_job is not None else None
    ex_plan = _example_plan(ctx, ex)  # 次の「別の例で」に使う操作（出さなかった例でも）
    if redo is not None:
        ex = redo.get("ex")  # 注文のときは _answer_redo が前と違う数で作った例（無ければ付けない）
    if ex is not None and (tools or support or claims) and not method_hold:
        info["example_skipped"] = "has_calc"
        ex = None
    held_answers = {getattr((getattr(t, "extra", None) or {}).get("result"), "answer", "") for t in tools + support} - {""}
    if ex is not None and held_calc and (_same_input(ex["problem"], tools + support) or any(
            WE._in_text(M, "\n".join([question, ctx.said or ""])) for M in (ex["problem"].matrices or {}).values())
            or WE.answer_key(getattr(ex.get("result"), "answer", "")) in {WE.answer_key(x) for x in held_answers}):
        # 答えを預けたのに、例を作る呼び出しが学生の行列そのものを例に選んだ：例の答えが学生の問題の答えになる
        # （2026-12-18 の会話 h4：ランクの求め方の例に学生の行列が出て「答え rank A = 2」）。学生の数を使わない例に替える
        info["example_skipped"] = "student_numbers"
        ex = None
        ex_plan = {"operation": ex_plan["operation"]} if ex_plan and ex_plan.get("operation") else None  # 学生の数は「別の例で」にも使わない
    if method_hold and ex is None and QA.example_enabled():
        ex = _hold_example(ctx, plan, question)  # 学生の問題と同じ計算を、学生の数と違う数で（呼び出しなし、計算エンジンだけ）
        info["hold_example"] = bool(ex)
        if ex is not None:
            ex_plan = _example_plan(ctx, ex)
    if no_ex:
        info["example_off"] = no_ex
        ex = None
    ex_alt = ex  # 教科書の例が説明に合わなかったときに試す計算の例
    if ex is not None and book_grp:
        info["example_skipped"] = "book"
        ex = None
    ex_key = WE.example_key(ex["problem"].operation, ex["problem"].matrices, ex["problem"].vectors) if ex else ""
    if ex is not None and redo is None and ex_key in (ctx.state.get("shown_figs") or []):
        info["example_skipped"] = "repeat"  # 同じ会話でもう出した例は出さない（続きの質問で同じ例が並ぶ）
        ex = None
    # 例をたどる段（教科書の例か、システムが計算した例）は、説明を書く呼び出しと同時に書かせる（待ちを増やさない）
    walk_src, walk_kind = (book_src, "textbook") if book_src else ((WE.calc_text(ex), "calc") if ex is not None else ("", ""))
    walk_future = (_WALK_POOL.submit(_walk_call, ctx, wq, answers, walk_src, walk_kind)
                   if walk_src and not all(a["silent"] for a in answers) else None)
    if hold_kind == "next_step" and not next_note:
        # どこまで済んだかを手順と照らし合わせられなかった：推しはかって次の一手を書かせない（教科書の答えが無い回でも、
        # 行列を送ってもらう案内を先に出す。astra6.3：空の回答になる順だった）
        rows_ok = any(PG._row_steps(t)[0] for t in tools + support) or (old_prog is not None and PG._row_steps(old_prog)[0])
        expl = MSG_NEXT_UNREAD if rows_ok else MSG_NEXT_NONE
        listed = []
        info["next_unread"] = expl
    elif all(a["silent"] for a in answers) and not facts.strip():
        # 教科書の答えも計算も無い：説明を書かせない（材料の無い説明は「別途ご案内があります」のような中身の無い文になった。
        # LMS の確認の「det(A+B)=det A+det B でいいよね？」）。見つからなかったことと、AI の知識で答えるかの確認だけを出す
        expl, listed = "", []
        info["compose_skipped"] = True
    else:
        style = (redo or {}).get("kind") or {"method": "hint", "check": "check", "next_step": "next"}.get(hold_kind)
        with ctx.timer("qa_compose"):
            expl, listed = QA.split_impl(QA.compose(ctx.llm, wq, answers, facts, sents=sents, style=style))
        if not QA.strip_sentence_ids(expl).strip() and hold_kind:
            # 答えを預けた回で説明が空だった：預けた知らせと教科書の引用だけの回答になる（2026-12-18 の会話 h2 の「次は？」）。1 度だけ書き直す
            info["compose_retry"] = True
            with ctx.timer("qa_compose_retry"):
                expl, listed = QA.split_impl(QA.compose(ctx.llm, wq, answers, facts, sents=sents, style=style))
    expl = QA.strip_sentence_ids(expl)
    impls = [x for x in listed if not x.get("attrib") and not x.get("causal")]
    attribs = [x for x in listed if x.get("attrib")]
    # 理由の問いで教科書が理由をはっきり書いていない部分は、AI の推測として分けて出す（TUTOR_QA_WHY=1）。
    # 説明の中の理由・原因の文は、出どころの小問が理由を述べているときだけ残し、ほかは推測へ移す（i172_r1・i275_r2）
    infer = ""
    if QA.why_enabled():
        expl, infer = QA.split_infer(expl)
        if any(a.get("reason_stated") for a in answers):
            expl, moved, cdel = QA.route_causal(expl, listed, answers)
            if moved:
                infer = "".join([infer] + moved).strip()
            info["causal_moved"], info["causal_deleted"] = moved, cdel
    expl = _cut_imitation(expl)
    sent_text = {sid: s for sid, s, _r in sents}
    # 含意の向き：説明の「P ならば Q」と、拠った教科書の文の含意（教科書の文だけを見て取り出す、1 回）をコードで比べ、逆・裏の文を消す（i184）。
    # 呼び出しは後の確かめ（verify_claims）と同時に走らせる（どちらも文を消すだけ。消す順番と結果は従来と同じになるよう、
    # 下の _checks と最後の消し方で組み立てる）。以前は含意の確かめ（約 5 秒）を待ってから確かめを始めていた
    impl_future = _IMPL_POOL.submit(_qa_impl_call, ctx, impls, sent_text) if impls else None
    history = "\n".join(f"{h.get('text', '')}\n{h.get('asked', '')}" for h in ctx.state.get("history") or [])
    concrete = CTL.has_data(question) or any(a.get("kind") == "compute" for a in asks)
    shown_ids = {c for a in answers for c in a.get("cite") or []}

    def _checks(expl: str, infer: str) -> tuple[str, str, bool]:
        """コードだけの確かめ（呼び出しなし）。含意の確かめで消した後の本文にかける（従来の順番）。"""
        # 値の置き換え：学生の問題を指す文が、質問・会話・計算に無い値を使っていれば消す。教科書は値の出どころにしない（i285：
        # 説明の塊に埋め込まれた例の値を「この問題の答えは楕円」と書いた。例題の種類の塊だけを除く前の決め方では通った）
        expl, vdrop = QA.check_values(expl, "\n".join([question, history, facts]), question)
        info["value_dropped"] = vdrop
        if infer:  # 推測の部分にも同じ消すだけの確かめをかける
            infer, vdrop2 = QA.check_values(infer, "\n".join([question, history, facts]), question)
            infer, _ori2 = SA.orientation_check(infer)
            vdrop = vdrop + vdrop2
        ask_data = bool(vdrop) and not CTL.has_data(question)  # 学生の数が分からない：実際の式・行列を聞く
        # 教科書について述べた文（書かれている・いない、教科書が示す根拠）は消す。見つからなかった小問はコードが定型の文で知らせる
        # （final_qa の j040・j153、前の i173・i157）
        mtrim: list[str] = []
        expl, mdrop = QA.drop_meta(expl, attribs, shown_ids, trimmed=mtrim)
        if infer:
            infer, mdrop2 = QA.drop_meta(infer, attribs, shown_ids, trimmed=mtrim)
            mdrop += mdrop2
        info["meta_dropped"], info["meta_trimmed"] = mdrop, mtrim
        # 既存のコードの確かめ：行の和・列の和と足す向き、学生の結果の正誤
        expl, ori = SA.orientation_check(expl)
        expl, unf = SA.drop_unfounded(expl, question, judge_ok=concrete or any(r.get("verdict") for r in vrows or []))
        info.update(orientation_dropped=ori, unfounded=unf)
        return expl, infer, ask_data

    def _impl_drop() -> list[str]:
        if impl_future is None:
            return []
        drop, iinfo = impl_future.result()  # 呼び出しが落ちたときは従来どおり（LLM が止まっていれば上げる。他は警告だけ）
        if iinfo is not None:
            info["implications"] = iinfo
        return drop

    # 書いたあとの確かめ（指摘された文は消すだけ）。含意の確かめの結果を待たずに、それで消える前の本文で始める。
    # 指摘は最後に、従来の順番で作った本文（含意で消す → コードの確かめ）から消す
    if VC.enabled():
        pre, _pre_infer, _ = _checks(expl, infer)
        if pre.strip():
            ctx_text = "\n".join(f"[{sid}] {s}" for sid, s, _r in sents)
            flags = _verify_flags(ctx, wq, ctx_text, tools, vrows, pre,
                                  "\n\n".join(x for x in [calc_md, (CLAIM_NOTE + "\n" + claim_md) if claim_md else ""] if x))
            expl, infer, ask_data = _checks(QA.drop_sentences(expl, _impl_drop()), infer)
            if flags and expl.strip():
                expl, removed = VC.remove_flagged(expl, flags)
                ctx.debug["verify_claims"]["removed"] = removed
        else:
            expl, infer, ask_data = _checks(QA.drop_sentences(expl, _impl_drop()), infer)
    else:
        expl, infer, ask_data = _checks(QA.drop_sentences(expl, _impl_drop()), infer)
    # 聞かれた値が本文にも計算の欄にも無ければ、コードの計算の答えを 1 行足す
    if held_calc:  # 預けた答えを本文が書いていれば、その文を消す（説明の LLM が学生の数を公式に代入して答えまで書いた）
        hold_steps = [st for t in tools + support for st in [t.steps] if st]
        adrop: list[str] = []
        for st in hold_steps:
            expl, d1 = drop_answer_sentences(expl, st)
            infer, d2 = drop_answer_sentences(infer, st) if infer else (infer, [])
            adrop += d1 + d2
        info["answer_dropped"] = adrop
    # 計算を預けたときは足さない（足すと預けた答えが本文の下に出た）
    req = [] if held_calc else QA.requested_lines(asks, tools, kept, "\n".join([expl, calc_md]))
    if req:
        info["requested_added"] = len(req)
        calc_md = "\n\n".join(x for x in [calc_md, "\n\n".join(req)] if x)
        tail = _qa_tail(calc_md, code_md, premise_md, ref_md)
    if not calc_md and not claim_md:  # 画面に計算が無いのに計算を指す文は消す（学生の式の欄があれば、それを指す文は残す）
        expl, crem = QA.drop_calc_refs(expl)
        info["calc_ref_dropped"] = crem
    if ask_data:
        expl = (expl.rstrip() + "\n\n" + QA.MSG_ASK_DATA).strip()
        info["asked_for_data"] = True
    walk = ""
    if walk_future is not None:
        fits, raw = _walk_take(ctx, walk_future)
        if not fits and walk_kind == "textbook" and ex_alt is not None and expl.strip():
            # 教科書の例が説明に合わない（2026-12-18 セット A：2 点から表現行列の質問に「1 点の像」の例）：出さずに計算の例を試す
            info["book_example_unfit"] = book_grp
            book_grp, book_src = None, ""
            walk_src, walk_kind, ex = WE.calc_text(ex_alt), "calc", ex_alt
            ex_key = WE.example_key(ex.get("problem").operation, ex["problem"].matrices, ex["problem"].vectors)
            fits, raw = _walk_take(ctx, _WALK_POOL.submit(_walk_call, ctx, wq, answers, walk_src, walk_kind))
        if not fits:
            info["example_unfit"] = walk_kind
            if walk_kind == "textbook":
                book_grp, book_src = None, ""
            else:
                ex = None
        walk, wdrop = QA.check_walk(_cut_imitation(raw), walk_src, question) if fits else ("", [])
        if held_calc and walk:  # 例をたどる段にも、預けた答えを書かせない
            for st in [t.steps for t in tools + support if t.steps]:
                walk, d = drop_answer_sentences(walk, st)
                wdrop = wdrop + d
        info["example_walk"] = {"kind": walk_kind, "fits": fits, "chars": len(walk), "dropped": wdrop}
        if walk and expl.strip():
            if walk_kind == "textbook":
                where = BX.place(book_grp)
                head = QA.WALK_HEAD + (f"（{where}）" if where else "")
            else:
                head = QA.WALK_HEAD_CALC
            expl = expl.rstrip() + "\n\n" + head + "\n\n" + walk
        else:
            walk = ""
    expl = QA.layout(expl)  # 改行だけ整える（長い数式は行を分け、手順は手順ごとに段落を分ける。確かめのあと）
    # システムが描く図（固有ベクトル・1次変換・連立方程式）：使うかどうか、行列、前後の文はすべてコードが決める（モデルの文は使わない）。
    # 学生の問題の計算を付けるときは出さない（前の流れと同じ：別の例の図と計算が並ぶと混ざる）
    fplan = None
    # 計算の例（説明の材料ではなく、説明のあとにコードが付ける）。学生の問題の計算を付けるときは付けない（別の数の例と並ぶと混ざる）
    # 教科書の例の原文：説明が例を使っていれば（「教科書の例」と書いたか、例の行列を書いた）、確かめ用に閉じた欄で出す。
    # 使っていなければ、前と同じく説明の下に開いて出す。システムの計算の例より先に使う
    book_md = ""
    if book_grp:
        used = bool(walk)  # 例をたどる段を説明に入れたら、原文は確かめ用に閉じて出す
        book_md = BX.render(book_grp, figures=ctx.inline_figures(), hidden=ctx.hidden_figures(), fig_out=book_figs,
                            head=BX.HEAD_SRC if used else BX.HEAD)
        ctx.state["shown_figs"] = (list(ctx.state.get("shown_figs") or []) + [f"book|{book_grp[0]}"])[-20:]
        info["book_example"] = book_grp
        info["book_example_woven"] = used
    if ex is not None and redo is None:
        ctx.state["shown_figs"] = (list(ctx.state.get("shown_figs") or []) + [ex_key])[-20:]
    if (ctx.inline_figures() and route in ("concept", "procedure", "reason") and not (tools or support or claims)
            and not book_md and not no_ex and redo is None):
        # 教科書の例を出すとき・確かめの発言には、既定の行列で描く図を出さない（教科書の例と別の行列の図が並ぶと混ざる。
        # 2026-12-17 の再現：1 次変換の合成の教科書の例の横に、別の行列の図が出た。Codex の意見）
        try:
            # 計算の例があれば、図もその例の行列で描く（別の例の図と計算が並ぶと混ざる）
            fplan = FP.select(question, results, ex, ctx.hidden_figures())
        except Exception as exc:  # noqa: BLE001 - 図が作れなくても回答は返す
            ctx.debug.setdefault("warnings", []).append(f"figure plan failed: {type(exc).__name__}: {exc}"[:200])
    if fplan:
        # 同じ会話でもう出した図（同じ種類・同じ行列）は出さない（LMS の確認：「固有値ってなに？」→「もっと簡単に」→「例を1つ」で
        # 例題4.1 の同じ図が 3 回出た）
        fkey = f"{fplan.get('template')}|{fplan.get('caption')}"
        shown = list(ctx.state.get("shown_figs") or [])
        if fkey in shown:
            info["figure_repeat_skipped"] = fplan.get("template")
            fplan = None
        else:
            ctx.state["shown_figs"] = (shown + [fkey])[-20:]
    fig_md = QA.figure_md(fplan) if fplan else ""
    info["figures"] = {"book": [f["id"] for f in book_figs], "template": fplan["template"] if fplan else None}
    # 補足の図：システムが描く図を出すときは出さない（別の例の図が 2 つ並ぶと混ざる）。判定が yes のときだけ出す
    aux_pub = None
    if aux_future is not None:
        ok, ginfo = _aux_gate_take(ctx, aux_future)
        shown_aux = ok and not fplan
        info["aux_figure"] = {"id": aux_fig["id"], "uid": aux_fig["uid"], "gate": ginfo, "shown": shown_aux}
        if shown_aux:
            aux_pub = AX.public(aux_fig)
            ctx.state["shown_figs"] = (list(ctx.state.get("shown_figs") or []) + [f"aux|{aux_fig['id']}"])[-20:]
    # 計算の例の手順：例をたどる段を説明に入れたら、確かめ用に閉じた欄（「計算の例の手順」）で出す
    ex_md = (WE.qa_block(ex, head=WE.HEAD_STEPS if walk else WE.HEAD_EXAMPLE) if ex is not None else "")
    if ex is not None:
        info["example"] = {"operation": ex["problem"].operation}
    blocks = [{"kind": "explanation", "md": expl, "verified": False, "source": "textbook_subanswers"}]
    if fig_md:
        blocks.append({"kind": "figure", "md": fig_md, "verified": True, "source": "code"})
    if ex_md:
        blocks.append({"kind": "worked_example", "md": ex_md, "verified": True, "source": "code"})
    if book_md:
        blocks.append({"kind": "book_example", "md": book_md, "uid": info["book_example"][0], "verified": True,
                       "source": "textbook"})
    if infer:
        blocks.append({"kind": "inferred", "md": infer, "verified": False})
        info["inferred"] = True
    if claim_md:  # 本文と同じ順（学生の式の計算 → 確かめた欄）
        blocks.append({"kind": "calc_student", "md": claim_md, "verified": False})
    if calc_md:
        blocks.append({"kind": "calc", "md": calc_md, "verified": True})
    if code_md:
        blocks.append({"kind": "verdict_code", "md": code_md, "verified": True})
    if premise_md:
        blocks.append({"kind": "premise", "md": premise_md, "verified": True})
    options, notice = [], None
    silent = [a for a in answers if a["silent"]]
    outside_md = ""
    if silent:
        consent = ctx.state.get("outside_consent")
        notice = QA.missing_line([a["q"] for a in silent])  # 見つからなかったことは、コードが定型の文で知らせる
        if consent == "yes":
            outside_md, _m = QA.drop_meta(_qa_outside_answer(ctx, route, wq, [a["q"] for a in silent]))
            outside_md = QA.layout(_cut_imitation(outside_md))
            if outside_md:
                blocks.append({"kind": "outside_ai", "md": outside_md, "verified": False})
        elif consent != "no" and not method_hold:
            # 答えを預けたときは聞かない（聞くとヒントのボタンが下のリンクに押し出された：2026-12-18 の連立方程式の「どうやって解くの？」。
            # 見つからなかった小問は、分けるときに足された学生の聞いていない問いだった）。見つからなかったことは知らせる
            options = list(QA.CONSENT_OPTIONS)
            notice = notice + " " + QA.MSG_CONSENT_PART
            ctx.state["pending"] = {"type": "outside_consent", "question": question, "said": ctx.said}
    blocks += ref_blocks
    if aux_pub:  # 本文（text）には入れない。画面は figures の kind="aux" を、回答の下の閉じた 1 行として出す
        blocks.append({"kind": "aux_figure", "md": "", "fig": aux_pub["id"], "verified": False, "source": "pregen"})
    held, hold_note, hold_btns = None, "", []
    if info.get("next_unread"):
        expl, infer = (info["next_unread"] if isinstance(info["next_unread"], str) else MSG_NEXT_UNREAD), ""
    if held_calc and hold_side and hold_kind != "next_step":
        # 前の問題を預けたままの、続けての質問の別の計算：値は出さず、新しく預けもしない（「問題に戻る」は前の問題のまま）
        info["side_hidden"] = True
        hold_note = "（この計算の値は、自分で計算して確かめられるように、ここでは出していません）"
    elif held_calc and hold_side:
        # 途中の一手の質問：前に預けた問題（1 段ずつの手順）のまま、そのボタンを出す
        info["hold_kept"] = True
        held = ctx.state["reveal_hold"]["resp"]
        hold_btns = _hold_buttons(ctx.state)
        hint_label = next((b["label"] for b in hold_btns if b["id"] == "next_hint"), "")
        how = (f"手順を 1 段ずつ見るには「{hint_label}」、" if hint_label else "") + f"答えまで見るには「{SHOW_ANSWER_LABEL}」を押してください"
        # 預けた知らせは「まだ」と書かない：同じ問題を別の書き方で聞き直すと、答えを見せたあとでも伏せることがある（同じ問題と
        # 見分けられないとき。見せてはいけない別の問題を見せないほうを選んだ：2026-12-21）
        hold_note = "（この問題の答えまでの計算は、ここでは出していません。" + how + "）"
    elif held_calc:
        held = {"kind": "answer", "text_md": held_calc, "steps": [], "options": [], "chips": [], "citations": [], "figures": [],
                "parts": [_tool_part(t) for t in tools + support], "answers": sorted(held_answers)}
        if len(tools + support) == 1 and (tools + support)[0].steps:
            # 計算が 1 つなら、計算だけの問題と同じ形で預ける（ヒントで手順を 1 段ずつ出せる。手順が 1 段でも、同じ問題かを
            # 見分けられるように手順を付ける：2026-12-18 の会話 h6、行列の積）
            t = (tools + support)[0]
            # ヒントの手順は、説明に使った教科書の例と同じやり方にする（例が 2 次の公式なら、掃き出しではなく公式の段）
            if method_hold and book_grp:
                t, info["hold_method"] = _book_method_tool(plan, t, book_src)
            body = t.text()
            if held_calc.startswith(AUGMENTED_NOTE):
                body = AUGMENTED_NOTE + "\n\n" + body  # 最後の列を右辺とみた断りは、答えを見せるときにも残す
            held.update(text_md=body, steps=t.steps, echo={"latex": t.echo, "operation_ja": ""} if t.echo else None,
                        parts=[_tool_part(t)])
        _set_hold(ctx.state, held, _progress_spec(tools + support))  # 同じ問題なら、もう見せたヒントの段数を引き継ぐ
        hold_btns = _hold_buttons(ctx.state)
        hint_label = next((b["label"] for b in hold_btns if b["id"] == "next_hint"), "")
        how = (f"手順を 1 段ずつ見るには「{hint_label}」、" if hint_label else "") + f"答えまで見るには「{SHOW_ANSWER_LABEL}」を押してください"
        if pref is None and hint_label:
            hold_note = ("（この問題の答えをすぐ見るか、ヒントから進めるかを選んでください。" + how
                         + "。選んだ進め方を、このあとの問題でも使います）")
            ctx.state["reveal_hold"]["ask_pref"] = True  # この 2 つのボタンを押したときだけ、押したほうを進め方にする
        elif pref is None:
            # 手順が短くヒントを出せない：進め方は聞かず、答えのボタンだけを案内する（押しても進め方は決めない）
            hold_note = f"（この問題の答えは、自分で計算してから「{SHOW_ANSWER_LABEL}」で確かめられます）"
        elif hold_kind == "next_step":
            hold_note = "（ヒントの進め方なので、この問題の答えまでの計算は出していません。" + how + "）"
        else:
            hold_note = "（ヒントから進める設定なので、この問題の答えはここでは出していません。" + how + "）"
    if held_calc and not expl.strip():
        info["expl_empty"] = True  # 説明が消えた回の記録（どの段で消えたかは answer_dropped・calc_ref_dropped などで見る）
    # 預けた知らせは説明のすぐあと（閉じた欄の見出しのあとに置くと、その欄の中に入って見えなかった）
    text = "\n\n".join(x for x in [expl, (QA.INFER_HEAD + "\n\n" + infer) if infer else "",
                                   (QA.LABEL_OUTSIDE + "\n\n" + outside_md) if outside_md else "", hold_note,
                                   book_md, ex_md, fig_md, claim_md, tail] if x)
    tier = "textbook" if any(a.get("cite") for a in answers) else ("computed" if calc_md or code_md else "unverified")
    used_uids = list(dict.fromkeys(b["uid"] for b in ref_blocks))
    used_refs = [i + 1 for i, r in enumerate(results) if (r.get("uid") or r.get("entity_id")) in used_uids]
    cites = citations(results, text, used=used_refs or [1], max_items=2) if results else []
    if redo is not None:
        cites = list(redo["base"].get("cites") or [])
        ctx.debug["qa_base_set"] = True  # 注文が続いても、元の説明の根拠のまま
    elif not (premise_md or outside_md) and mode in ("full", "partial") and expl.strip():
        # 一部の小問が教科書に無く同意を聞いた回も残す（材料は教科書から答えた小問だけ：_qa_base が silent を外す）。
        # 残さないと「もっとわかりやすく」が新しい質問になり、教科書の例の解を学生の問題の解のように書いた（2026-12-18 h5）。
        # AI の知識の答え（outside_md）を足した回は残さない（書き直しでその部分が黙って消える）
        # 計算の付いた答えにも「別の例で」は受ける（2026-12-18 セット A：行列の積の反例が付いた答えに「教科書の例以外で」と言うと、
        # 新しい質問として答え直し「数値例は用意できない」と書いた）。書き直し（やさしく・詳しく）は計算の扱いが要るので受けない
        ctx.state["qa_base"] = {**_qa_base(question, route, answers, sents, cites, ex_plan, said=ctx.said or question,
                                           expl=expl), "calc": bool(tools or support or claims),
                                "calc_op": _calc_op(plan),
                                "facts": facts[:4000] if (tools or support or claims) else "",
                                "calc_md": calc_md[:6000] if (tools or support or claims) else "",
                                "topic": str(ctx.debug.get("followup_prev_topic")
                                             or (ctx.debug.get("type_json") or {}).get("search_query") or "")[:80]}
        ctx.debug["qa_base_set"] = True
    ctx.debug["route"] = route
    ctx.debug["char_count"] = char_count(expl)
    if mode == "partial" and not notice:
        notice = MSG_PARTIAL_GENERIC
    ctx.state["last_answer"] = None  # 書き直し（もっと詳しく）は、小問の答えの外に出るので使わない
    # 次の質問の候補：答えに使った教科書の項目の前後（押すと、その文を新しい質問として同じ流れで答える）
    steps = QA.next_steps(used_uids) if not options else []
    ctx.state["qa_next"] = {c["id"]: c["text"] for c in steps}
    figs = book_figs + ([FP.public(fplan)] if fplan else []) + ([aux_pub] if aux_pub else [])
    resp = ctx.response("answer", text, citations=cites, notice=notice, options=options,
                        chips=[{"id": c["id"], "label": c["label"]} for c in steps], figures=figs,
                        grounding={"full": "textbook", "partial": "partial", "none": "none"}[mode])
    resp.update(tier=tier, blocks=blocks, flow="qa")
    old_hold = ctx.state.get("reveal_hold")
    if held is None and calc_md and not redo and old_hold and any(
            _same_problem(old_hold["resp"], _tool_part(t)) for t in tools + support):
        # 預けた問題の答えを計算で見せた：その問題のボタンは出さない。同じ問題か分からなければ預けたまま（「問題に戻る」が残る）
        ctx.state["reveal_hold"] = None
    if held is not None:
        buttons = hold_btns
        if not resp.get("options"):
            resp["options"] = buttons
        else:
            resp["chips"] = (buttons + list(resp.get("chips") or []))[:3]
        info["calc_held"] = hold_kind
    return resp


def _qa_tail(calc_md: str, code_md: str, premise_md: str, ref_md: str) -> str:
    """説明のあとに置く部分：システムが確かめたもの（計算・はい/いいえの反例・前提の確かめ）を 1 つの見出しの下に、次に教科書の該当箇所。
    反例・前提の確かめも見出しの下に置く（見出しが無いと、画面では AI の説明の続きに見えた）。"""
    checked = "\n\n".join(x for x in [calc_md, code_md, premise_md] if x)
    return "\n\n".join(x for x in [(QA.HEAD_CALC + "\n\n" + checked) if checked else "",
                                   (QA.HEAD_REF + "\n\n" + ref_md) if ref_md else ""] if x)


OUTSIDE_SYSTEM = ("あなたは線形代数のチューターです。次の問いは教科書の範囲外です。学生が了承したので、一般的な知識で短く答えます。"
                  "確かでないことは断定しない。問いごとに 1〜3 文。見出しは使わない。です・ます調。"
                  "線形代数の授業での質問として読む。問いの言葉が線形代数の用語の打ち間違い・聞き間違いに見えるとき（「階層」→「階数」など）は、"
                  "その用語として答え、最初に「〇〇（△△のことだと思います）」のように読み方を書く。")


def _qa_outside_answer(ctx: Ctx, route: str, question: str, qs: list[str]) -> str:
    """教科書に無い小問・質問に、学生の了承のもとで AI の知識で答える（ラベルを付けて出す）。"""
    from . import thinkcall as TC

    user = f"学生の質問: {question}\n\n答える問い:\n" + "\n".join(f"- {q}" for q in qs)
    try:
        with ctx.timer("generate"):
            return (TC.text(ctx.llm, "qa_outside", OUTSIDE_SYSTEM, user, effort="low", max_tokens=8000) or "").strip()
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"qa outside failed: {type(exc).__name__}"[:120])
        return ""


def _qa_outside(ctx: Ctx, route: str, question: str, results0: list[dict], plan: dict | None, plan_job, tool_job,
                verdict_job, code_md: str | None = None) -> dict:
    """教科書に無い質問（判定 none）：この会話で学生が決めたこと（outside_consent）に従う。未定なら聞く。
    code_md：呼び出し側がもう確かめたはい・いいえの反例（小問がすべて教科書に無かった _answer_qa から）。"""
    ptools = PL.tools(plan) if plan_job is not None else [t for t in [_take_tool(ctx, tool_job)] if t]
    tools = _qa_calcs(plan, plan_job, ptools)
    calc_md = "\n\n".join(CTL.block(t) for t in tools)
    if code_md is None:
        code_md = SA.counter_md(_outside_counter(ctx, question, plan, verdict_job))
    near = SA.nearest(results0)
    near_md = ("近い内容は、教科書の次の箇所にあります：" + "、".join(near) + "。") if near else ""
    # システムが確かめた「いいえ」（反例）は先頭に置く（後ろに置くと、教科書に無い・AI で答えるかの確認のあとに埋もれた：
    # LMS の確認の「det(A+B)=det A+det B でいいよね？」）。計算は後ろ
    head = code_md
    verified = (QA.HEAD_CALC + "\n\n" + calc_md) if calc_md else ""
    consent = ctx.state.get("outside_consent")
    options, blocks = [], []
    if consent == "yes":
        body, _m = QA.drop_meta(_qa_outside_answer(ctx, route, question, [question]))
        body = QA.layout(_cut_imitation(body))
        text = "\n\n".join(x for x in [head, QA.LABEL_OUTSIDE, body, verified, near_md] if x)
        blocks.append({"kind": "outside_ai", "md": body, "verified": False})
        tier = "outside_ai"
    elif consent == "no":
        text = "\n\n".join(x for x in [head, QA.MSG_NO, near_md, verified] if x)
        tier = "outside"
    else:
        text = "\n\n".join(x for x in [head, QA.MSG_CONSENT, near_md, verified] if x)
        options = list(QA.CONSENT_OPTIONS)
        ctx.state["pending"] = {"type": "outside_consent", "question": question, "said": ctx.said}
        tier = "outside"
    if calc_md:
        blocks.append({"kind": "calc", "md": calc_md, "verified": True})
    if code_md:
        blocks.append({"kind": "verdict_code", "md": code_md, "verified": True})
    ctx.debug["route"] = route
    ctx.debug["qa"] = {"outside": True, "consent": consent}
    ctx.state["last_answer"] = None
    cites = citations(results0, "", used=[1, 2, 3], max_items=2) if results0 else []
    resp = ctx.response("answer", text, options=options, chips=[], citations=cites, grounding="none",
                        notice=None if consent == "yes" else QA.MSG_CONSENT.split("。")[0] + "。")
    resp.update(tier=tier, blocks=blocks, flow="qa")
    return resp


def _assemble_tiers(ctx: Ctx, question: str, plan: dict | None, mode: str, aj: dict, results: list[dict],
                    results0: list[dict], text: str, calc_md: str, show_ex, ctr, vrows: list[dict], verdict_job,
                    from_plan: bool = True) -> dict:
    """信頼の段に分けた本文と部品。確かめた段に置く引用は、問いと重なる定義・定理だけ（当てはまらない定理は「関連する教科書の箇所」へ）。
    モデルが引用を使わなかったときは、判定が選んだ根拠の塊を引用する。教科書外（判定 none）はモデルの説明を本文に入れず、
    unverified_explanation で返す（画面は「それでも説明を見る」で見せる）。"""
    # 引用の重なりは、分解した問いの文と見る（質問全体ではない。問いが無ければ質問）
    asks = [a.get("text", "") for a in (plan or {}).get("asks") or []]
    ask_text = "\n".join(asks) or question
    relevant = {q for q in SA.used(text, ctx.quotes) if SA.quote_relevant(ctx.quotes[q], ask_text, question)}
    auto: list[str] = []
    if mode != "none" and not relevant and results:
        for n in range(1, len(aj.get("support") or []) + 1):  # 根拠の塊は先頭に並べてある（AJ.reorder）
            tok, _ = SA.bind(f"[[quote:{n}]]", results, ctx.quotes)
            auto += [q for q in SA.used(tok, ctx.quotes) if SA.quote_relevant(ctx.quotes[q], ask_text, question) and q not in auto]
    # つなぎの文も、モデルが書いた文は確かめた段に入れない（hv の 60 問：i064「交換法則が…」の名前の誤り、i231 の切れた文）
    verified, model_md, reference = SA.split_model(text, ctx.quotes, relevant, keep_connective=False)
    # 計算：計算の問いの答えと確かめた計算（matched）だけを確かめた段に。説明の根拠に残した計算・対比の例は「関連する計算」へ
    # （hv の i059：「点は直線上にある？」に t = 1 の点、i222：対角化の質問に関係の無い A の計算）
    if from_plan:
        done = (plan or {}).get("done") or []
        good = [d for d in done if d.get("matched") or d.get("tool") == "strict_code"]
        aux = [d for d in done if d not in good]
        title = (lambda i, n: "この問題の計算" if n == 1 else f"この問題の計算（{i + 1}）")
        calc_md = "\n\n".join(CTL.block(d["result"], title=title(i, len(good))) for i, d in enumerate(good))
        aux_md = "\n\n".join(CTL.block(d["result"], title=CLAIM_TITLE if d.get("student_claim") else "計算") for d in aux)
    else:
        aux_md = ""
    verified = [{"kind": "quote", "qid": q} for q in auto] + verified
    # 引用の前提（対角化できる・正則・異なる固有値 …）を、質問の行列でコードが確かめる。成り立たない定理（とその証明）は
    # 確かめた段に置かず、関連する教科書の箇所へ（hv の i076：対角化できない A に、対角化できるときの Aⁿ の定理を答えとして引用した）
    ref_notes: dict[str, str] = {}
    M = SA.question_matrix(question)
    if M is not None:
        fails = SA.premise_failures(ctx.quotes, [v["qid"] for v in verified if v["kind"] == "quote"], M)
        if fails:
            notes_md = list(dict.fromkeys(fails.values()))
            verified = [{"kind": "premise", "md": n} for n in notes_md] + [
                v for v in verified if not (v["kind"] == "quote" and v["qid"] in fails)]
            reference = [q for q in fails if q not in reference] + reference
            ref_notes = {q: "上の計算のとおり" for q in fails}
    code_md = SA.verdict_md(vrows)
    if mode == "none":
        code_md = "\n\n".join(x for x in [code_md, SA.counter_md(_outside_counter(ctx, question, plan, verdict_job))] if x)
    extra_md = "\n\n".join(x for x in [aux_md, WE.fallback_block(show_ex) if show_ex else "", ctr["md"] if ctr else ""] if x)
    if M is not None:  # AI の説明が「対角化できるかどうか確かめて」と学生に任せた前提は、コードが決めて確かめた段に置く
        verified = [{"kind": "premise", "md": w} for w in SA.premise_asks(model_md, M)
                    if w not in [v.get("md") for v in verified]] + verified
    tier = SA.tier_of(mode, verified, has_code=bool((calc_md or "").strip() or code_md))
    hidden = mode == "none"
    lead = SA.outside_text(results0, False) if tier == "outside" else ""
    note = SA.MSG_COMPUTED if (tier == "computed" and mode == "none") else ""
    kw = dict(calc_md=calc_md, code_md=code_md, extra_md=extra_md, reference=reference, hide_model=hidden, note=note, lead=lead,
              reference_notes=ref_notes)
    text_md, blocks = SA.assemble(verified, ctx.quotes, model_md=model_md, **kw)
    ctx.debug.setdefault("strict", {})["tiers"] = {"tier": tier, "auto_quotes": auto, "reference": reference,
                                                   "kinds": [b["kind"] for b in blocks]}
    return {"text": text_md, "tier": tier, "blocks": blocks, "model_md": model_md, "hidden": hidden,
            "state": {"verified": verified, "tier": tier, "hidden": hidden, **kw}}


def _strict_blocks(sparts, plan: dict | None, results: list[dict], concrete: bool, question: str = "") -> list[str]:
    """聞かれたことだけに答える回答で、説明を書く呼び出しに足す指示（問いの一覧・引用の決まり・当てはめの決まり）。"""
    out = []
    asks = (plan or {}).get("asks") or []
    if "asks" in sparts and asks and not PL.prompt_block(plan):
        # 問いが 1 つの説明だけのときは、分解の指示（PL.prompt_block）が出ない。答える範囲を示すために問いを渡す
        out.append("この質問の問い（これだけに答える）：" + "／".join(a["text"] for a in asks))
    if "quote" in sparts and results:
        out.append(SA.quote_block(results))
    if "apply" in sparts and concrete:
        out.append(SA.APPLY_RULE)
    if "cite_all" in sparts and results:
        out.append(P.STRICT_CITE_ALL)
    why = "\n".join([question] + [a.get("text", "") for a in asks if a.get("kind") != "compute"])
    if "quote" in sparts and "cite_all" not in sparts and results and re.search(r"なぜ|なんで|どうして|理由|のはなぜ", why):
        out.append(P.STRICT_WHY_BRIDGE)
    return [x for x in out if x]


def _outside(ctx: Ctx, route: str, question: str, search_query: str, results: list[dict], plan: dict | None, plan_job,
             tool_job, sinfo: dict, verdict_job=None) -> dict:
    """教科書に答えが無い質問（判定 none、探し直しの後）：モデルの知識では説明せず、確かめられるもの（コードの計算）と、
    近い教科書の箇所だけを返す。説明を書く・確かめる呼び出しをしないので速い。"""
    ptools = PL.tools(plan) if plan_job is not None else [t for t in [_take_tool(ctx, tool_job)] if t]
    calc_md = ((PL.blocks(plan) if plan_job is not None else CTL.block(ptools[0])) if ptools else "").strip()
    # はい・いいえの一般の主張：コードが反例を見つけたときだけ「いいえ」と言う（反例が無いことを「はい」とはしない）。h016
    counter = _outside_counter(ctx, question, plan, verdict_job)
    cmd = SA.counter_md(counter)
    if counter:
        sinfo["counterexample"] = [{"claim": r["claim"], "counter": r["counter"]} for r in counter]
    text = SA.outside_text(results, bool(calc_md), answered=bool(cmd))
    if cmd:
        text = cmd + "\n\n" + text
    if calc_md:
        text = text.rstrip() + "\n\n" + calc_md
    sinfo["outside"] = True
    sinfo["expl_chars"] = 0
    notice = SA.MSG_OUTSIDE_NOTICE
    if PL.strict() and PL.uncovered(plan):
        notice += " " + MSG_CALC_UNVERIFIED
    gaps = list(ctx.state.get("gaps") or [])
    gaps.append({"question": question, "verdict": "none", "missing": (ctx.debug.get("answerable") or {}).get("missing", "")})
    ctx.state["gaps"] = gaps[-50:]
    cites = citations(results, "", used=[1, 2, 3], max_items=2) if results else []
    ctx.debug["citations"] = {"refs": None, "support": [], "chosen": cites}
    ctx.debug["route"] = route
    ctx.debug["char_count"] = char_count(text)
    # 「もっと詳しく」はモデルが知識で書き足すので出さない（作り直しの元も残さない）
    ctx.state["last_answer"] = None
    return ctx.response("answer", text, chips=[], citations=cites, notice=notice, grounding="none")


def _outside_counter(ctx: Ctx, question: str, plan: dict | None, verdict_job) -> list[dict]:
    if not V.enabled():
        return []
    job = verdict_job
    if job is None:
        if not V.looks_like(question, plan):
            return []
        job = _EXAMPLE_POOL.submit(V.extract, ctx.llm, CI.normalize_transpose(question))
    try:
        with ctx.timer("verdict"):
            claims = job.result(timeout=120)
            return SA.counterexamples(ctx.llm, question, claims) if claims else []
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 反例を探せなくても回答は返す
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"counterexample failed: {type(exc).__name__}: {exc}"[:200])
        return []


def _narrow_partial() -> bool:
    return os.environ.get("TUTOR_PARTIAL_NARROW", "1") != "0"


def _claim_net() -> bool:
    return os.environ.get("TUTOR_CLAIM_NET", "1") != "0"


# 判定の「教科書に無い部分」が、この問題の数の答えだけか（理由・方法・手順の説明が足りないのではない）。
# 5 つ目の 60 問の partial 26 問の注意書きで分けると、数の答えだけ 12（「a=(−1,√3) の具体的な r, θ の値」「…の判定結果」）、
# 数の答えと方法・理由 4（「…を特定する手順」「…符号の誤りの指摘」）、教科書に無い理由・方法 10（「結合法則が成り立つ理由」）
_MISSING_NUM = re.compile(r"具体的|数値|の値|計算結果|計算過程|計算例|判定結果|適用|最終的|答え|行列成分|座標")
_MISSING_TALK = re.compile(r"理由|なぜ|証明|順序|方法|工夫|説明|指摘|意味|やり方|手順|仕組み|違い|関係")


def _partial_is_only_numbers(missing: str, plan: dict | None) -> bool:
    if not _narrow_partial() or not PL.tools(plan) or PL.uncovered(plan):
        return False
    m = re.sub(r"計算(?:する|の)?(?:手順|過程)", "計算過程", missing or "")
    return bool(_MISSING_NUM.search(m)) and not _MISSING_TALK.search(m)


SUPPLEMENT_NOTE = ("「ここからは、教科書で見つからなかった部分の補足です。」の後の補足は 2 文までにし、数・数の入った式・行列は書かない"
                   "（質問の数での答えはシステムが計算して付ける）。")
_SUPPLEMENT = re.compile(r"^\s*\**\s*ここからは、教科書で見つからなかった部分の補足です。?\s*\**\s*$", re.M)


def _trim_supplement(text: str) -> str:
    """補足の段落を 2 文までにし、別行の数式を落とす。教科書という手すりの無い補足ほど誤りが多かった
    （5 つ目の 60 問：partial の 26 問に重大 8 問。補足に書いた「元の点は (2, 1)」「a·b = 4」など）。"""
    m = _SUPPLEMENT.search(text or "")
    if not m:
        return text
    rest = re.sub(r"\$\$.*?\$\$", "", text[m.end():], flags=re.S)
    lines = [ln.strip() for ln in rest.split("\n") if ln.strip() and not ln.strip().startswith(("**", "[[fig:", "$$"))]
    sents = [s for s in re.split(r"(?<=。)", "".join(lines)) if s.strip()][:2]
    body = "".join(sents).strip()
    return (text[:m.end()] + "\n" + body).strip() if body else text[:m.start()].rstrip()


MSG_PARTIAL_GENERIC = "教科書を探しましたが、この質問の一部についての説明は見つかりませんでした。"
# 判定の「足りない内容」の中の、日本語の語に付けた括弧書きは、判定のモデルが自分で書いた答えの中身（「張る集合（直線）」
# 「計算結果（5）」「展開式(ABAB)」）。数学の主張なので注意書きには出さない。座標・ベクトルの括弧 (−2, 5)、
# 式の一部の括弧（(AB)²、arg(−1)）は残す
_PAREN = re.compile(r"(?<=[ぁ-んァ-ヶー一-龯々])[（(]([^（）()]*)[）)](?![²³⁻¹^])")
_TUPLE_ONLY = re.compile(r"\s*[-−±]?[\w√./]+(?:\s*[,，]\s*[-−±]?[\w√./]+)+\s*")
# 文字・式が数を「は・が・=」で言い切る（「k は 4」「準線 x=-2」「|A²| = |A|²」）。質問に同じ等式があれば（「k=0 だと」）よい
_VALUE_OP = re.compile(r"(は|が|=|≠|<|>|≤|≥)([-±]?[0-9√|][0-9./√]*)")


def _says_value(missing: str, question: str) -> bool:
    c, q = WE.canon(missing), WE.canon(question)
    for m in _VALUE_OP.finditer(c):
        j = m.start()
        while j > 0 and c[j - 1] in WE._MATCH:
            j -= 1
        lhs = c[j:m.start()]
        if not lhs:
            continue  # 「次元が2であるため」の「2」は文字の値の主張ではない（数は質問の数と照らす）
        if m.group(1) in ("は", "が", "=") and f"{lhs}={m.group(2)}" in q:
            continue
        return True
    return False


def _notice_missing(missing: str, question: str, tools: list) -> str:
    """注意書きに引く「教科書に無かった内容」。判定のモデルの文には誤った数学が入ることがある（平面を「直線」、
    「k は 4」）ので、括弧書きを除き、値の主張・質問に無い数・数の防火壁が消すものが残れば空（定型の文にする）。
    gaps の記録には元の文をそのまま残す（先生が教科書の不足を見る材料）。"""
    m = (missing or "").replace("位数", "階数")  # 判定の文言は規則の書き直しを通らない
    m = _PAREN.sub(lambda k: k.group(0) if _TUPLE_ONLY.fullmatch(k.group(1)) else "", m)
    m = re.sub(r"\s+", " ", m).strip(" 、,，")
    if not m or len(m) > 80:
        return ""
    import unicodedata

    t = unicodedata.normalize("NFKC", m).replace("−", "-")
    if _says_value(m, question) or CTL.numbers_from_question({"m": t}, question):
        return ""
    if WE.numeric_claims(m) or WE.numeric_structures(m):
        return ""
    keys = WE.matrix_keys(question) | WE.matrix_keys("\n".join(x.answer for x in tools or []))
    if WE.firewall(m, question, _tool_facts(tools or []), None, keys)[1]:
        return ""
    return m


def _tool_facts(tools: list) -> str:
    """コードの計算結果の全文（答え・読み取った条件・手順・検算）。本文の値の主張を照らし合わせる相手。"""
    out = []
    for t in tools:
        out += [t.answer, t.echo, t.method, t.why, t.check]
        for st in t.steps:
            out += [st.get("label") or "", *(st.get("ops") or []), st.get("after_latex") or ""]
    return "\n".join(x for x in out if x)


# 答えを預けた学生の答え合わせ（hold_kind "check"）でモデルに渡す材料。計算の全文（正しい答え・途中の値）は渡さない。
# 2026-12-18：全文を渡して「書かないで」と指示するだけでは、2 回に 1 回「|A| = −1 です」と書いた（符号を変えるだけで答えになる）。
# 小問に分ける呼び出しも「行列式の値は何か」の小問を作り、全文から値を答えた。astra6.3 の案：確かめた正誤・違う箇所・やり方だけを渡す
CHECK_HEAD = ("（答え合わせの材料。この学生にはまだ正しい答えを見せていない。正しい答え・途中の値（行列式・途中の行・答えの成分）は"
              "システムが預けている。学生の問題の数を代入した値は、小問の答えにも説明にも書かない。値を聞く小問には、値を書かずに"
              "求め方だけを答える）")
CHECK_UNKNOWN = "システムは学生の答えと照らし合わせられなかった。正誤は断定せず、確かめ方を書く。"


def _verdict_lines(vrows: list[dict]) -> list[str]:
    """コードで確かめた学生の主張の「成り立たない」だけ（画面の ✓ 欄と同じ）。「成り立つ」は使わない：確かめの式はモデルが
    書くので、主張と別のことを確かめることがある（セット A の a7：「P⁻¹Q が表現行列」に、P⁻¹Q の値だけを確かめて「成り立つ」）。
    合っていることは、コードが学生の行列と答えを比べたとき（_matrix_diff_note）だけ言う"""
    out = []
    for r in vrows or []:
        res = (r.get("code") or {}).get("result")
        if res is False or (r.get("by") == "code_table" and r.get("verdict") == "false"):
            out.append(f"学生の主張「{r['claim']}」は成り立たない（システムが計算して確かめた）。")
    return out


def _matrix_diff_note(said: str, tools: list) -> str:
    """学生が書いた行列と、計算の答えの行列の違う成分の位置（値は書かない）。学生の行列が 1 つに決まらなければ ""。"""
    try:
        mats, _v = CI.literals(said)
    except Exception:  # noqa: BLE001 - 読めなければ比べない
        return ""
    for t in tools:
        res, prob = (t.extra or {}).get("result"), (t.extra or {}).get("problem")
        M = (t.extra or {}).get("answer_matrix") or (
            (getattr(res, "structured", None) or {}).get(getattr(res, "operation", "")) if res is not None else None)
        if not (isinstance(M, list) and M and isinstance(M[0], list)):
            continue
        R = CI._mat(M)
        inputs = [CI._mat(v) for v in (getattr(prob, "matrices", None) or {}).values()]
        cands = [(n, S) for n, S in mats if R is not None and S.shape == R.shape
                 and not any(I is not None and CI._same_matrix(S, I) for I in inputs)]
        # 名前を付けて書いた行列（P = …、Q = …）は問題の入力。学生の答えは名前の無い行列（「[[…]] になった」）を先に見る
        if len([1 for n, _S in cands if not n]) == 1:
            cands = [(n, S) for n, S in cands if not n]
        if len(cands) != 1:
            continue
        S = cands[0][1]
        diff = [(i, j) for i in range(R.rows) for j in range(R.cols) if not CI._eq(S[i, j], R[i, j])]
        if not diff:
            return "学生が書いた行列は、システムが計算した答えと一致する。"
        if len(diff) < R.rows * R.cols:
            pos = "、".join(f"({i + 1},{j + 1})" for i, j in diff)
            return f"学生が書いた行列は、システムが計算した答えと {pos} 成分が違う（ほかの成分は合っている）。"
        note = "学生が書いた行列は、システムが計算した答えとすべての成分が違う。"
        nz = [(i, j) for i in range(R.rows) for j in range(R.cols) if not CI._eq(R[i, j], 0)]
        if nz:
            k = S[nz[0]] / R[nz[0]]
            if all(CI._eq(S[i, j], k * R[i, j]) for i in range(R.rows) for j in range(R.cols)):
                note += "ただし、正しい答えのすべての成分を同じ数倍したものになっている（何倍かは書かない）。"
        return note
    return ""


def _check_facts(said: str, tools: list, vrows: list[dict], partial_safe: str) -> str:
    """答え合わせの材料：コードで確かめた正誤・違う箇所と、システムのやり方の段の名前（学生の質問に無い数を含む段は外す）。"""
    lines = _verdict_lines(vrows)
    diff = _matrix_diff_note(said, tools)
    if diff:
        lines.append(diff)
    if partial_safe:
        lines.append(partial_safe)
    if not lines:
        lines.append(CHECK_UNKNOWN)
    # 段の名前の位置の番号（(2,1) 成分）は、行列の大きさまでの数として許す。それ以外の新しい数（1/2 を掛ける など）を含む段は渡さない
    size = max([max(len(v), len(v[0]) if v and isinstance(v[0], list) else 0)
                for t in tools for v in (getattr((t.extra or {}).get("problem"), "matrices", None) or {}).values()
                if isinstance(v, list)] or [0])
    ok_nums = QA.numbers(said) | {str(k) for k in range(size + 1)} | {"1"}
    how = []
    for t in tools:
        names = [x for x in [t.method] + [s.get("label") or "" for s in t.steps] if x and QA.numbers(x) <= ok_nums]
        if names:
            how.append("・" + " → ".join(names))
    if how:
        lines.append("システムのやり方の段の名前（値は伏せてある）：\n" + "\n".join(how))
    return CHECK_HEAD + "\n" + "\n".join(lines)


def _firewall(ctx: Ctx, question: str, text: str, tools: list, cjob, allowed: set | None) -> str:
    claims = None
    if cjob is not None:
        try:
            with ctx.timer("verify"):
                claims = cjob.result(timeout=120)
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001 - 書き出せなくても正規表現の網はかける
            if is_llm_unavailable(exc):
                raise
            ctx.debug.setdefault("warnings", []).append(f"claims failed: {type(exc).__name__}: {exc}"[:200])
    keys = set(allowed or set()) | WE.matrix_keys(question)
    ctx.verified_keys = keys
    text, removed = WE.firewall(text, question, _tool_facts(tools), claims, keys)
    ctx.debug["firewall"] = {"removed": removed, "claims": [c.get("value") for c in claims or []]}
    return text


# 画面はこれらの見出しの行で段を分け、「教科書の文のまま」「システムが計算して確かめた」の札を付ける。モデルが書いた見出しは
# 札が付かないよう、そこから後ろを切る（Codex の意見：説明の中の「**教科書の例**」の行から下が教科書の例に見える）。
# モデルが「この問題の計算」「計算の例」の見出しを自分で書き、自分で計算した数（誤り）を続けた（4 つ目の 60 問：k = −1/4）。
# 見出しだけの行から後ろは、モデルの書いた計算なので捨てる。考えた過程への言及（「先ほどの思考で」）も消す
_IMITATION = re.compile(r"^[ \t]*\**[ \t]*(?:この問題の計算|計算の例の手順|計算の例|教科書の例の原文|教科書の例|教科書の該当箇所|システムが描いた図|✓ システムが計算して確かめた結果)[ \t]*\**[ \t]*(?:[（(][^）)\n]*[）)])?[ \t]*\**[ \t]*$", re.M)
_THINK_LEAK = re.compile(r"[^\n。]*(?:先ほどの思考|思考過程|思考の中で|考えていた途中)[^\n。]*。?")


def _cut_imitation(text: str) -> str:
    m = _IMITATION.search(text or "")
    if m:
        text = text[:m.start()].rstrip()
    return _THINK_LEAK.sub("", text or "").strip()


def _apply_ground(ctx: Ctx, gjob, text: str) -> str:
    fut, t0 = gjob
    try:
        _fixed, info = fut.result(timeout=120)
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 確かめられなくても回答は返す
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"ground check failed: {type(exc).__name__}: {exc}"[:200])
        return text
    finally:
        ctx.add_time("ground", (time.monotonic() - t0) * 1000)
    for f in info.get("fixed") or []:  # 問いの確かめで書き足した段落はそのまま、直した文だけ差し替える
        text = text.replace(f["before"], f["after"], 1)
    ctx.debug["ground"] = info
    return text


def _start_verdict(ctx: Ctx, question: str):
    """「〜だよね？」の形の質問なら、主張の取り出し（考えさせない JSON）を始める。"""
    if not V.enabled() or not V.looks_like(question):
        return None
    return _EXAMPLE_POOL.submit(V.extract, ctx.llm, CI.normalize_transpose(question))


def _take_verdict(ctx: Ctx, job, question: str, plan: dict | None, context: str) -> list[dict]:
    """主張ごとの判定（コードで確かめた判定を優先、無ければ考えさせた判定）。判定できなければ []（いつもどおり書く）。"""
    if not V.enabled():
        return []
    if job is None:
        # 言い方からは分からなかったが、問いの分解がはい・いいえの問いを挙げた
        if not V.looks_like(question, plan):
            return []
        job = _EXAMPLE_POOL.submit(V.extract, ctx.llm, CI.normalize_transpose(question))
    try:
        with ctx.timer("verdict"):
            claims = job.result(timeout=120)
            # strict では、コードの判定は反例が見つかったときだけ使う（有限回の試行の成功を「はい」にしない）
            rows = V.decide(ctx.llm, question, claims, context, falsify_only=SA.on()) if claims else []
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 判定できなくても回答は返す（いつもどおり書く）
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"verdict failed: {type(exc).__name__}: {exc}"[:200])
        return []
    if SA.on() and rows:
        rows = _strict_verdicts(ctx, question, plan, rows)
    ctx.debug["verdict"] = [{k: r.get(k) for k in ("claim", "lead", "verdict", "by", "model_verdict", "reason", "code")}
                            for r in rows]
    return rows


def _strict_verdicts(ctx: Ctx, question: str, plan: dict | None, rows: list[dict]) -> list[dict]:
    """strict の判定：(a) 2 次曲線の分類の考えは、符号の表（_kind2）で反例があれば「正しくない」（コード）。
    (b) 質問に具体的な数が無いとき、学生の結果（答え・判定）が合っている・誤っているという判定は、コードの判定だけを使う
    （PoC g1h の i285：学生の問題の式が分からないのに「あなたの判定（楕円）は正しく」と書いた）。"""
    out = []
    concrete = CTL.has_data(question) or any(a["kind"] == "compute" for a in (plan or {}).get("asks") or [])
    for r in rows:
        r = dict(r)
        if SA.CONIC_WORDS.search(r.get("claim") or ""):
            try:
                c = SA.conic_claim(ctx.llm, r["claim"])
            except LLMDownAbort:
                raise
            except Exception as exc:  # noqa: BLE001
                if is_llm_unavailable(exc):
                    raise
                c = None
            if SA.conic_check(c) is False:
                r.update(verdict="false", by="code_table", reason="2 次曲線の符号の表で、成り立たない符号の組がある。")
        if not concrete and r.get("by") not in ("code", "code_table") and SA.about_result(r.get("claim") or ""):
            r.update(verdict=None, by=None, dropped_by_strict="result_without_data")
        out.append(r)
    return out


def _verify(ctx: Ctx, question: str, context: str, tools: list, vrows: list[dict], text: str, write, firewall,
            appendix: str = ""):
    """書いた回答を考えさせて確かめる。誤りが挙がれば、指摘つきで回答全体を書き直し、もう一度確かめる（前の指摘が
    直ったかも確かめさせる）。まだ挙がる文は消す。書き直したときは write() の戻り値（text, ginfo, used, finfo, qc）、
    書き直さなければ None。appendix：回答の最後にコードが付ける計算・例（本文の「下の計算の例で〜」を照らす相手）。"""
    facts = "\n\n".join(x for x in [_tool_facts(tools), appendix] if x.strip())
    known = [r for r in vrows or [] if r.get("by") == "code"]
    if known:  # コードで確かめた判定は正しいものとして渡す（正しい結論を誤りとして挙げさせない）
        facts = "\n".join([facts] + [f"- 主張「{r['claim']}」は{V.KIND_JA[r['verdict']]}（具体的な行列で確かめた）" for r in known]).strip()
    info: dict = {"effort": VC.effort(), "passes": VC.passes(), "confirm": VC.confirm_enabled()}
    ctx.debug["verify_claims"] = info

    def run(t, prior=None):
        try:
            with ctx.timer("verify_claims"):
                flags, detail = VC.check_all(ctx.llm, question, context, facts, SA.for_check(t, ctx.quotes), prior=prior)
            if detail.get("rejected") or detail.get("each") or detail.get("errors"):
                info.setdefault("detail", []).append({k: detail[k] for k in ("each", "rejected", "errors") if k in detail})
            return flags
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001 - 確かめられなくても回答は返す
            if is_llm_unavailable(exc):
                raise
            ctx.debug.setdefault("warnings", []).append(f"verify failed: {type(exc).__name__}: {exc}"[:200])
            return None

    flags = run(text)
    info["first"] = flags
    if not flags:
        return None
    out = write(VC.fix_instruction(flags))
    new = out[0]
    if firewall is not None:
        new = firewall(new)
    flags2 = run(new, prior=flags)
    info["second"] = flags2
    if flags2:
        new, removed = VC.remove_flagged(new, flags2)
        info["removed"] = removed
    return (new, *out[1:])


_IMPL_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tutor-impl")


def _qa_impl_call(ctx: Ctx, impls: list[dict], sent_text: dict) -> tuple[list[str], dict | None]:
    """含意の向きの確かめ（別スレッドで、書いたあとの確かめと同時に走らせる）。失敗は従来どおり警告だけ。"""
    try:
        with ctx.timer("qa_impl"):
            return QA.check_implications(ctx.llm, impls, sent_text)
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 確かめられなくても説明は返す
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"qa implication check failed: {type(exc).__name__}"[:120])
        return [], None


_AUX_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tutor-auxfig")
AUX_GATE_WAIT_S = 8.0  # 説明の組み立てより先に終わる（中央値 4 秒台）。説明を書かない回答でも、これ以上は待たない


def _aux_gate_call(ctx: Ctx, question: str, fig: dict) -> tuple[bool, dict]:
    """補足の図を出してよいかの判定（別スレッド）。失敗したら出さない（回答は止めない）。"""
    try:
        with ctx.timer("aux_fig"):
            return AX.gate(ctx.llm, question, fig)
    except Exception as exc:  # noqa: BLE001 - 図の判定ができなくても回答は返す
        return False, {"error": type(exc).__name__}


def _aux_gate_take(ctx: Ctx, future) -> tuple[bool, dict]:
    try:
        return future.result(timeout=AUX_GATE_WAIT_S)
    except Exception as exc:  # noqa: BLE001 - 間に合わない・落ちたときは出さない
        return False, {"error": type(exc).__name__}


def _verify_delete(ctx: Ctx, question: str, context: str, tools: list, vrows: list[dict], text: str,
                   appendix: str = "") -> str:
    """書いた回答を確かめ（2 回の確かめ・考える呼び出し、従来と同じ）、挙げられた文を消す（書き直さない）。"""
    flags = _verify_flags(ctx, question, context, tools, vrows, text, appendix)
    if not flags:
        return text
    new, removed = VC.remove_flagged(text, flags)
    ctx.debug["verify_claims"]["removed"] = removed
    return new


def _verify_flags(ctx: Ctx, question: str, context: str, tools: list, vrows: list[dict], text: str,
                  appendix: str = "") -> list[dict]:
    """書いた回答を確かめ、消す文の指摘を返す（消すのは呼び出し側）。確かめられなければ空。"""
    facts = "\n\n".join(x for x in [_tool_facts(tools), appendix] if x.strip())
    known = [r for r in vrows or [] if r.get("by") in ("code", "code_table")]
    if known:
        facts = "\n".join([facts] + [f"- 主張「{r['claim']}」は{V.KIND_JA[r['verdict']]}（コードで確かめた）" for r in known]).strip()
    info: dict = {"effort": VC.effort(), "passes": VC.passes(), "confirm": VC.confirm_enabled(), "mode": "delete"}
    ctx.debug["verify_claims"] = info
    try:
        with ctx.timer("verify_claims"):
            flags, detail = VC.check_all(ctx.llm, question, context, facts, SA.for_check(text, ctx.quotes))
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 確かめられなくても回答は返す
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"verify failed: {type(exc).__name__}: {exc}"[:200])
        return []
    if detail.get("rejected") or detail.get("each") or detail.get("errors"):
        info["detail"] = [{k: detail[k] for k in ("each", "rejected", "errors") if k in detail}]
    info["first"] = flags
    return list(flags or [])


def _cover(ctx: Ctx, question: str, plan: dict, text: str, calc_md: str, context: str, vrows: list | None = None) -> str:
    """問いごとに答えたかを確かめ、答えていない説明・はい・いいえの問いだけ短く書き足す。"""
    asks = plan.get("asks") or []
    shown = SA.render(text, ctx.quotes)  # 教科書の原文の引用も答えの一部として見せる（印だけだと「答えていない」とされる）
    try:
        with ctx.timer("cover"):
            got = PL.cover(ctx.llm, question, asks, shown + ("\n\n" + calc_md if calc_md else ""))
    except LLMDownAbort:
        raise
    except Exception as exc:  # noqa: BLE001 - 確かめられなくても回答は返す
        if is_llm_unavailable(exc):
            raise
        ctx.debug.setdefault("warnings", []).append(f"cover failed: {type(exc).__name__}: {exc}"[:200])
        return text
    missing = [i for i, (a, ok) in enumerate(zip(asks, got)) if not ok and a["kind"] != "compute"]
    info = {"answered": got, "filled": []}
    ctx.debug["cover"] = info
    if not missing:
        return text
    results = "\n".join(f"- {PL._plain(t.answer)}" for t in PL.tools(plan))
    # 書き足す段落も、はい・いいえの結論は確かめた判定に合わせる（書き足しが学生の言い方に引きずられないように）
    results = "\n".join([results] + [f"- 主張「{r['claim']}」は{V.KIND_JA[r['verdict']]}（確かめた判定。結論はこれに合わせる）"
                                      for r in vrows or [] if r.get("verdict")]).strip()
    head, tail = [], []
    for i in missing:
        try:
            with ctx.timer("fill"):
                para = PL.fill(ctx.llm, question, asks[i], context, shown, results)
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001
            if is_llm_unavailable(exc):
                raise
            ctx.debug.setdefault("warnings", []).append(f"fill failed: {type(exc).__name__}"[:120])
            continue
        para = _cut_imitation(para)
        allowed = WE.matrix_keys("\n".join(f"{t.echo}\n{t.answer}\n" + "\n".join(st.get("after_latex") or "" for st in t.steps)
                                           for t in PL.tools(plan)))
        if WE.numeric_structures(para, allowed) or WE.numeric_claims(para):
            para, _removed = WE.strip_unchecked(para, allowed)
        if not para.strip():
            continue
        info["filled"].append({"ask": asks[i]["text"], "text": para[:300]})
        # はい・いいえの問いが最初の問いなら、回答の最初に置く（結論を先に）
        (head if (i == 0 and asks[i]["kind"] == "yesno") else tail).append(para.strip())
    return "\n\n".join([*head, text.strip(), *tail]).strip()


def _strict_code_calcs(ctx: Ctx, question: str, plan: dict) -> dict:
    """答えていない計算の問いを、質問の式だけからコードで作った計算で埋める（行列の相等の成分の式・直線の式の 2 平面）。
    PoC g1e：i062 は x+1=4 が「質問に無い式」として捨てられ、i042 は直線の式を並べ替えた式で同じく捨てられ、どちらも答えの値が出なかった。"""
    try:
        found = SA.code_calcs(question, plan)
    except Exception as exc:  # noqa: BLE001 - 作れなければ前のまま
        ctx.debug.setdefault("warnings", []).append(f"strict code calc failed: {type(exc).__name__}: {exc}"[:200])
        return plan
    if not found:
        return plan
    done = list(plan.get("done") or []) + [{"tool": "strict_code", "args": {"ask": plan["asks"][i]["text"]}, "result": t}
                                           for i, t in found]
    unc = [i for i in plan.get("uncovered") or [] if i not in {i for i, _ in found}]
    ctx.debug["strict_code_calcs"] = [{"ask": plan["asks"][i]["text"], "answer": t.answer} for i, t in found]
    return {**plan, "done": done, "uncovered": unc}


def _strict_expand(ctx: Ctx, question: str, results: list[dict], terms_job) -> list[dict]:
    """名指しされた定理・例題・式の塊を先頭に置き、答えに使う概念の名前で探した塊（点が TERM_MIN_SCORE 以上）を足す。
    g1_diag_retrieval.json：h062 は定理3.4・3.1 を名指ししても塊が入らず、h086 は「楽に固有値を出すコツ」の検索で
    3.2 の余因子展開（定理3.8）が入らなかった。"""
    info: dict = {}
    named = SA.lookup(question)
    info["named"] = [r["uid"] for r in named]
    terms: list[str] = []
    if terms_job is not None:
        try:
            terms = terms_job.result(timeout=60)
        except LLMDownAbort:
            raise
        except Exception as exc:  # noqa: BLE001 - 概念の名前が出せなくても、検索した塊で答える
            if is_llm_unavailable(exc):
                raise
            ctx.debug.setdefault("warnings", []).append(f"concept terms failed: {type(exc).__name__}"[:120])
    info["terms"] = terms
    extra: list[dict] = []
    for hit in ctx.retrieve_many(terms, top_k=3, decompose=False):
        if isinstance(hit, Exception):
            ctx.debug.setdefault("warnings", []).append(f"term search failed: {type(hit).__name__}")
            continue
        extra += [r for r in hit["results"] if float(r.get("rerank_score") or 0) >= SA.TERM_MIN_SCORE][:SA.TERM_KEEP]
    info["term_units"] = [(r.get("uid"), round(float(r.get("rerank_score") or 0), 3)) for r in extra]
    out = SA.merge(named, results, extra)
    info["final"] = [r.get("uid") for r in out]
    ctx.debug["strict_search"] = info
    return out


def _strict_research(ctx: Ctx, question: str, results: list[dict], aj: dict, plan: dict | None,
                     add_k: int = 3, max_total: int = 9):
    """聞かれたことだけに答える回答：問いごとの検索語（説明・はい・いいえの問いの文と、判定の「書かれていない部分」）で探し直し、
    定理の証明も足して、組み合わせで答えられるかを判定し直す。良くなった（none → partial・full、partial → full）ときだけ採用。
    PoC の 43 問（audit_poc_g1strict_out）：h086 は 3.2 の余因子展開（定理3.8）が検索に入らず、4.2 の塊だけで「教科書に無い」になった。"""
    first = {"verdict": aj["verdict"], "missing": aj.get("missing", "")}
    have = {r.get("uid") or r.get("entity_id") for r in results}
    extra: list[dict] = []
    for hit in ctx.retrieve_many(SA.research_queries(question, plan, aj.get("missing", "")), top_k=add_k, decompose=False):
        if isinstance(hit, Exception):  # 探し直せなくても、前の判定で答える
            ctx.debug.setdefault("warnings", []).append(f"strict research failed: {type(hit).__name__}")
            continue
        for r in SA.with_proofs(hit["results"]):
            k = r.get("uid") or r.get("entity_id")
            # 点の低い塊は足さない（探し直しで関係の無い塊が入った：g1_diag_retrieval の h062 に V0049・V0173・V0333）
            if k not in have and float(r.get("rerank_score") or 0) >= SA.TERM_MIN_SCORE:
                have.add(k)
                extra.append(r)
    info = {"first": first, "added": [r.get("uid") or r.get("entity_id") for r in extra]}
    if not extra:
        return results, {**aj, "strict_research": info}
    merged = (results + extra)[:max_total]
    with ctx.timer("judge"):
        aj2 = AJ.judge(ctx.llm, question, merged, strict=True)
    rank = {"none": 0, "partial": 1, "full": 2}
    info.update(second=aj2["verdict"], adopted=rank[aj2["verdict"]] > rank[aj["verdict"]])
    if info["adopted"]:
        return merged, {**aj2, "strict_research": info}
    return results, {**aj, "strict_research": info}


def _research_missing(ctx: Ctx, question: str, results: list[dict], aj: dict, add_k: int = 3, max_total: int = 9,
                      strict: bool = False):
    """書かれていない部分（missing）で検索し直し、新しい塊を足して判定し直す。良くなったときだけ採用する。"""
    first = {"verdict": aj["verdict"], "missing": aj.get("missing", "")}
    try:
        hit = ctx.retrieve(aj["missing"], top_k=add_k, decompose=False)
    except Exception as exc:  # noqa: BLE001 - 検索し直しに失敗しても、最初の判定で答える
        ctx.debug.setdefault("warnings", []).append(f"research failed: {type(exc).__name__}")
        return results, aj
    have = {r.get("uid") or r.get("entity_id") for r in results}
    extra = []
    # 根拠の塊と同じ小見出しの例題・解答（定義だけが上位に入り、例題が入らないことがある：対角化の例題4.3）
    if results and results[0].get("source") == "units_v2":
        from . import units as UN

        for i in aj.get("support") or []:
            for u in UN.examples_for(results[i].get("uid")) if i < len(results) else []:
                if u not in have and u not in [x.get("uid") for x in extra]:
                    extra.append(UN.result(u))
    extra += [r for r in hit["results"] if (r.get("uid") or r.get("entity_id")) not in have
              and (r.get("uid") or r.get("entity_id")) not in [x.get("uid") for x in extra]]
    if not extra:
        return results, {**aj, "research": {"first": first, "added": []}}
    merged = (results + extra)[:max_total]
    with ctx.timer("judge"):
        aj2 = AJ.judge(ctx.llm, question, merged, strict=strict)
    better = aj2["verdict"] == "full" or (aj2["verdict"] == "partial" and aj2.get("missing") != aj.get("missing"))
    info = {"first": first, "added": [r.get("uid") or r.get("entity_id") for r in extra], "second": aj2["verdict"],
            "adopted": better}
    if better:
        return merged, {**aj2, "research": info}
    return results, {**aj, "research": info}


def _generate_checked(ctx: Ctx, route, question, context, sections, base_extra, mode, missing, cands, ex,
                      no_numbers: bool = False, fplan: dict | None = None, allowed: set | None = None, strict=None):
    """生成 → 検査（計算済みの例の数・用語表の規則）→ 問題があれば1回だけ書き直す。
    例の数が2回とも合わなければ、例を書かない説明に、定型の例（計算エンジンの手順）を付ける。"""
    qc: dict = {"attempts": []}
    fixes: list[str] = []
    text = ""
    ginfo: dict = {}
    used: list = []
    finfo: dict = {}
    for attempt in range(2):
        extra = "\n\n".join(x for x in [base_extra, *fixes] if x)
        # 考えて書いた下書きは、書き直しで考え直させず、指摘の所だけ直させる（考え直すと 1 回答 2〜3 分かかった）
        previous = text if (attempt and ginfo.get("thinking") and not ginfo.get("think_timeout")) else None
        # 1 回目に考えるのが時間切れだったら、書き直しでは考えさせない（もう一度 90 秒待って、また時間切れになっていた）
        no_think = bool(attempt and ginfo.get("think_timeout"))
        with ctx.timer("generate"):
            text, ginfo = G.answer_text(ctx.llm, route, question, context, sections, extra=extra, mode=mode,
                                        missing=missing, previous=previous, no_think=no_think, strict=strict,
                                        on_delta=(lambda t, a=attempt: ctx.draft(t, a)) if ctx.on_progress else None)
        if previous:
            ginfo["revised_from_thinking"] = True
        if strict and "asks" in strict:
            # 付け足しの節は確かめ（用語の規則・数）の前に消す（消す節の書き方の指摘で、回答全体を書き直させない）
            text, rem = SA.strip_addons(text, question)
            if rem and isinstance(ctx.debug.get("strict"), dict):
                ctx.debug["strict"].setdefault("addons_removed_draft", []).extend(rem)
        text, used, finfo = FG.place(text, cands)
        with ctx.timer("verify"):
            if ex:
                num = WE.check(text, ex)
            elif no_numbers:
                unchecked = WE.numeric_structures(text, allowed) + WE.numeric_claims(FG.strip_tokens(text))
                num = {"ok": not unchecked, "unchecked_numeric": unchecked, "not_allowed": []}
            else:
                num = {"ok": True}
            viol = RL.check(text)
            figp = FP.check(text, fplan, question) if fplan else []
        qc["attempts"].append({"numbers": num, "rules": viol, "figure": figp})
        if num["ok"] and not viol and not figp:
            break
        fixes = []
        if figp:
            fixes.append("図の使い方を直してください：" + "／".join(figp) + "。")
        if not num["ok"] and num.get("unchecked_numeric"):
            fixes.append("数を成分に持つ行列を書いていた。" + WE.NO_NUMBERS_INSTRUCTION)
        elif not num["ok"]:
            bad = num.get("not_allowed", []) + [f"{{{{{u}}}}}" for u in num.get("unknown", [])]
            fixes.append(P.FIX_NUMBERS_INSTRUCTION.format(bad="、".join(bad) or "（なし）"))
        if viol:
            fixes.append(RL.feedback(viol))
        qc["regenerated"] = True
    last = qc["attempts"][-1]
    if ex and not last["numbers"]["ok"]:
        # 例の数が合わないまま：例を書かせずに作り直し、計算エンジンの定型の例を最後に付ける
        with ctx.timer("generate"):
            text, ginfo = G.answer_text(ctx.llm, route, question, context, sections,
                                        extra="\n\n".join(x for x in [FG.context_lines(cands),
                                                                        "数値の例は書かない（システムが最後に計算の例を付ける）。"] if x),
                                        mode=mode, missing=missing, strict=strict)
        text, used, finfo = FG.place(text, cands)
        text = text.rstrip() + "\n\n" + WE.fallback_block(ex)
        qc["fallback_example"] = True
    elif ex:
        text = WE.render(text, ex)
    if fplan and FP.check(text, fplan, question):
        # 前後の文が2回とも確かめに通らなかった：図のまわりをコードの定型文に差し替える
        text = FP.ensure(text, fplan)
        qc["figure_fallback"] = True
        # 定型文を足して上限を超えたら、図より後ろの段落を後ろから落として収める
        tok = f"[[fig:{fplan['id']}]]"
        paras = [x for x in text.split("\n\n") if x.strip()]
        k = next((i for i, x in enumerate(paras) if tok in x), len(paras))
        while char_count("\n\n".join(paras)) > G.CHAR_LIMIT and len(paras) > k + 2:
            paras.pop()
        text = "\n\n".join(paras)
    qc["rules_left"] = RL.check(text)
    if no_numbers and (WE.numeric_structures(text, allowed) or WE.numeric_claims(FG.strip_tokens(text))):
        # 書き直しても確かめていない数の計算が残った：その文と数式を消す（注意書きで済ませず、出さない）
        text, removed = WE.strip_unchecked(text, allowed)
        qc["numeric_removed"] = removed
    qc["unchecked_numeric_left"] = (WE.numeric_structures(text, allowed) + WE.numeric_claims(FG.strip_tokens(text))) if no_numbers else []
    ctx.debug["verify"] = {"numbers_checked": bool(ex), "quality": qc,
                           "numbers_logged": ginfo.get("numbers_logged"), "forbidden_removed": ginfo.get("forbidden_removed"),
                           "length": ginfo.get("length")}
    return text, ginfo, used, finfo, qc


def _with_examples(results: list[dict], n_support: int, max_total: int = 7) -> tuple[list[dict], list[str]]:
    """根拠の塊が手順・定理の説明なら、同じ小見出しの例題と解答を根拠のすぐ後ろに足す（例を教科書の例題から取るため）。"""
    from . import units as UN

    if not results or results[0].get("source") != "units_v2":
        return results, []
    have = {r.get("uid") for r in results}
    add: list[str] = []
    for r in results[:n_support]:
        for u in UN.examples_for(r.get("uid")):
            if u not in have and u not in add:
                add.append(u)
    if not add:
        return results, []
    extra = [UN.result(u) for u in add]
    out = results[:n_support] + extra + results[n_support:]
    return out[:max_total], add


def _show_figures(ctx: Ctx) -> dict:
    """「図で見る」：直前の回答の根拠の塊に付いている図を出す（隠した図は出さない）。"""
    ctx.debug["route"] = "figure"
    la = ctx.state.get("last_answer") or {}
    hidden = ctx.hidden_figures()
    pool = [f for f in (la.get("figure_pool") or []) + (la.get("figures") or []) if f["id"] not in hidden]
    seen, figs = set(), []
    for f in pool:
        if f["id"] not in seen:
            seen.add(f["id"])
            figs.append(f)
    figs = figs[:FG.MAX_INLINE]
    ctx.debug["figures"] = {"shown": [f["id"] for f in figs]}
    if not figs:
        return ctx.short(MSG_FIGURE, "no_figure")
    body = "\n\n".join(f"[[fig:{f['id']}]]" for f in figs)
    return ctx.response("answer", "教科書の図です。\n\n" + body, figures=figs, citations=la.get("citations") or [])


def _regenerate(ctx: Ctx, mode: str) -> dict:
    la = ctx.state.get("last_answer")
    if not la:
        return ctx.short("作り直す元の回答がありません。質問を送ってください。", "no_previous_answer")
    if la.get("route") == "calc" and ctx.state.get("last_problem"):
        resp = CF.regenerate(ctx, mode)
        ctx.debug["regenerate"] = mode
        return resp
    extra_rule = ""
    ctx.quotes = dict(la.get("quotes") or {})
    if SA.on("asks"):
        extra_rule = ("聞かれていない節（よくある誤解・補足・確かめ方・うまくいかない場合・一般化）を足さない。"
                      + ("[[quote:…]] の行は教科書の原文の印なので、そのまま残す。" if ctx.quotes else ""))
    if la.get("grounding") == "none":  # 教科書外の回答は、詳しくするときも話を広げない
        extra_rule = ("この回答は教科書外の内容。詳しくするときも、取り違え・ほかの概念との比較・応用の話は足さず、"
                      "定義と要点の言い換えを丁寧にするだけにする。新しい数値の例や数の入った行列を書かない。") + extra_rule
    sc = la.get("strict_cite")
    source = la["text_md"]
    if SA.on("cite_all") and sc:
        source = sc.get("tagged") or source
        extra_rule += ("各文の文末の〔根拠: …〕はそのまま残し、新しく書く文にも同じ形で根拠（抜粋n・計算）を付ける。"
                       "根拠の無い文はシステムが消す。")
    with ctx.timer("generate"):
        text, ginfo = G.rewrite_text(ctx.llm, source, mode, la.get("context", ""), extra=extra_rule)
    if SA.on("asks"):
        text, _rem = SA.strip_addons(text, la.get("question", ""))
    if SA.on("cite_all") and sc:
        # 書き直しも、根拠の印のない文を消し、根拠から言えるかを確かめる（Codex の案：書き直しの経路で確かめを素通りしない）
        res = sc.get("results") or []
        text, cinfo = SA.cite_filter(text, res, bool(sc.get("facts")))
        with ctx.timer("entail"):
            text, einfo = SA.entail(ctx.llm, sc.get("question") or la.get("question", ""), res, sc.get("facts") or "", text,
                                    effort=VC.effort())
        ctx.debug["strict"] = {"regenerate": True, "cite_dropped": cinfo["dropped"], "entail": einfo}
        tagged = text
        text = SA.finalize_tags(text, res, ctx.quotes)
        text, _d = SA.bind(text, res, ctx.quotes)
    tmpl_figs = [f for f in (la.get("figures") or []) if f.get("kind") == "template"]
    prev_figs = [f for f in (la.get("figures") or []) if f.get("kind") != "template" and f["id"] not in ctx.hidden_figures()]
    text, used, _finfo = FG.place(text, [{**f, "path": f["src"]} for f in prev_figs] if ctx.inline_figures() else [])
    figs = [f for f in prev_figs if f["id"] in {u["id"] for u in used}]
    if ctx.inline_figures():  # 書き直しで図の行が消えたら、元の図を最後に添える
        for f in prev_figs:
            if f["id"] not in {x["id"] for x in figs}:
                text += f"\n\n[[fig:{f['id']}]]"
                figs.append(f)
    ctx.debug["route"] = la.get("route", "concept")
    ctx.debug["regenerate"] = mode
    ctx.debug["verify"] = {"numbers_checked": False, "numbers_logged": ginfo["numbers_logged"],
                           "length": ginfo["length"]}
    ctx.debug["char_count"] = ginfo["char_count"]
    for f in tmpl_figs:  # テンプレートの図は書き直しの後も残す（図の行が消えたら、定型の前後の文とともに戻す）
        tok = f"[[fig:{f['id']}]]"
        if tok not in text:
            text += f"\n\n下の図で、{f['look']}を見てください。\n\n{tok}\n\n{f['learn']}です。"
        figs.append(f)
    tst = la.get("tiers")
    sg = la.get("strict_general")
    if SA.on("check_general") and sg and not (SA.on("cite_all") and sc):
        # 書き直しも、一般化の文を確かめる（書き直しの経路で確かめを素通りしない）
        with ctx.timer("entail"):
            text, einfo = SA.check_general(ctx.llm, sg.get("question") or la.get("question", ""), la.get("context", ""),
                                           sg.get("facts") or "", text, effort=VC.effort())
        ctx.debug["strict"] = {"regenerate": True, "entail": einfo}
    model_text = text
    if tst:
        # 信頼の段：書き直したのはモデルの説明だけ。確かめた段と組み直す
        kw = {k: tst.get(k) for k in ("calc_md", "code_md", "extra_md", "reference", "hide_model", "note", "lead",
                                      "reference_notes")}
        text, blocks = SA.assemble(tst.get("verified") or [], ctx.quotes, model_md=text, **kw)
    ctx.state["last_answer"] = {**la, "text_md": model_text if tst else text, "figures": figs}
    if SA.on("cite_all") and sc:
        ctx.state["last_answer"]["strict_cite"] = {**sc, "tagged": tagged}
        ctx.state["last_answer"]["quotes"] = dict(ctx.quotes)
    other = "shorter" if mode == "detail" else "more_detail"
    chips = [{"id": other, "label": "もっと短く" if other == "shorter" else "もっと詳しく"},
             {"id": "figure", "label": "図で見る"}]
    resp = ctx.response("answer", text, chips=chips, citations=la.get("citations") or [], figures=figs)
    if tst:
        resp.update(tier=tst.get("tier"), blocks=blocks, unverified_explanation=None, unverified_hidden=False)
    return resp
