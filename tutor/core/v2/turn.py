"""1ターンの処理（tutor_v2 v0）。契約: scratchpad/orca/contract_turn.md

    handle_turn(state, request) -> (response, new_state)

state は呼び出し側がセッションごとに持つ JSON の dict（会話の中だけの状態、設計書 2章）。
"""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import os
import re
import time
import traceback
from contextlib import contextmanager

from llm_errors import LLMDownAbort, describe, is_llm_unavailable, is_timeout

from . import calc_tools as CTL
from . import claim_check as CC
from . import contrast as CTR
from . import answerable as AJ
from . import figplan as FP
from . import figures as FG
from . import rules as RL
from . import worked_example as WE
from . import prompts_v2 as P
from . import calc_flow as CF
from . import check_question as CQ
from . import clarify as CL
from . import generate as G
from . import mathtext as MT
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

    def inline_figures(self) -> bool:
        return bool(self.prefs.get("inline_figures", True))

    def hidden_figures(self) -> set[str]:
        return {str(x) for x in (self.prefs.get("hidden_figures") or [])}

    def add_time(self, key: str, ms: int) -> None:
        t = self.debug["timings_ms"]
        t[key] = t.get(key, 0) + int(ms)

    def progress(self, key: str) -> None:
        """段階が始まったことを知らせる。知らせる先の失敗で回答を止めない。"""
        if key == "generate" and self.thinking:
            key = "generate_think"
        if key == "generate":
            self._n_generate += 1
            if self._n_generate >= 2:  # 2回目からは書き直し（確かめで直す所が見つかった）
                key = "regenerate"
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
        t = re.sub(r"\[\[\s*fig\s*:[^\]]*\]\]", "", text or "")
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
        self.debug["retrieval"].append({"query": query, "top_k": top_k,
                                        "sections": [r.get("section", "") for r in hit["results"]],
                                        "scores": [round(float(r.get("rerank_score") or 0), 3) for r in hit["results"]]})
        return hit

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
    req = request or {}
    ctx.prefs = dict(req.get("prefs") or {})
    try:
        resp = _dispatch(ctx, req)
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
    return ctx.response("error", msg)


def _finish(ctx: Ctx, resp: dict, req: dict, keep_state: dict | None = None) -> tuple[dict, dict]:
    if resp.get("text_md"):
        resp["text_md"] = MT.tidy(resp["text_md"])  # 数式の中の日本語を \text{} に
        resp["text_md"] = MT.textbook_terms(resp["text_md"])  # ランク→階数、\det A → |A| など
        fixed: list = []
        resp["text_md"] = MT.fix_products(resp["text_md"], fixed)  # モデルが自分で計算した行列の積の誤りを直す
        resp["text_md"] = MT.fix_named(resp["text_md"], fixed)  # 名前を付けた行列の BA・|A|・A⁻¹ の値も確かめる
        if fixed:
            ctx.debug["fixed_products"] = fixed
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
    if keep_state is not None:      # 失敗したターンは状態を変えない
        st = new_state()
        st.update(copy.deepcopy(keep_state or {}))
        return resp, st
    st = ctx.state
    st["turn"] = int(st.get("turn", 0)) + 1
    st["last_kind"] = resp["kind"]
    user_txt = req.get("text") or req.get("answer") or req.get("choice_id") or ("[matrix]" if req.get("matrix") else "")
    hist = list(st.get("history") or [])
    hist.append({"role": "user", "text": str(user_txt)[:300]})
    hist.append({"role": "assistant", "kind": resp["kind"], "text": resp.get("text_md", "")[:300]})
    st["history"] = hist[-HISTORY_KEEP:]
    return resp, st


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
        return CF.grade_answer(ctx, str(answer))
    if matrix:
        return CF.from_grid(ctx, matrix, text)
    if not text:
        return ctx.short(MSG_EMPTY, "empty")

    pend = st.get("pending") or {}
    ptype = pend.get("type")
    if ptype == "confirm_matrix" and YES_RE.match(normalize(text)) and len(text) <= 12:
        return CF.confirm(ctx, True)
    if ptype in ("request_input", "choose_operation"):
        r = CF.from_pending_text(ctx, text)
        if r is not None:
            return r
    if _check_active(st) and CQ.looks_like_answer(st["check_q"], text):
        return CF.grade_answer(ctx, text)
    # 待ちへの返事ではない → 新しい質問（前の聞き返し・確認は捨てる）
    if ptype:
        ctx.debug["dropped_pending"] = ptype
    st["pending"] = None
    return _route_text(ctx, text)


def _handle_choice(ctx: Ctx, choice: str, text: str) -> dict:
    st = ctx.state
    pend = st.get("pending") or {}
    ptype = pend.get("type")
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
    if choice in ("more_detail", "shorter"):
        return _regenerate(ctx, "detail" if choice == "more_detail" else "shorter")
    if choice == "figure":
        return _show_figures(ctx)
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
    if rr is not None:
        r = rr["route"]
        if r == "short":
            return ctx.short(MSG_EMPTY if rr["reason"] == "empty" else MSG_GREETING, rr["reason"])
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
            tool = _try_tools(ctx, text)  # 行列の余因子 1 つ・行列で与えた 1 次変換の像 など
            if tool:
                return tool
            if _wants_input(text):
                return CF.choose_operation(ctx, rr["matrix"])
            # 行列が書いてあっても、何をするか文から読める（「2A − 3B」「向きが変わらないベクトル」）なら、聞き返さずに説明する
    elif CTL.looks_like(text):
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
        top = ctx.retrieve(tj.get("search_query") or text, top_k=1)["results"]
        if not top or float(top[0].get("rerank_score") or 0) < OFFTOPIC_RESCUE_SCORE:
            return ctx.short(MSG_OFFTOPIC, "off_topic")
        ctx.debug["offtopic_rescued"] = round(float(top[0].get("rerank_score") or 0), 3)
        tj["is_linear_algebra"] = True
    if tj.get("goal") == "check_work" and not tj.get("has_concrete_object"):
        if re.search(r"答え|途中|解いた|計算した|やってみた|出た|になった|合ってる|あってる", text):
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
    return _answer(ctx, route, text, tj.get("search_query") or text)


def _wants_input(text: str) -> bool:
    """聞き返してよい短い依頼か（「行列式を求めて」「この行列」だけ など）。文が長く、ほかの問いがあるなら聞き返さない。"""
    t = re.sub(r"\[\[.*?\]\]|\(.*?\)", "", text or "")
    return len(t.strip()) <= 18 and not re.search(r"なんで|なぜ|どう|ってなに|って何|とは|確かめ|関係|違い|意味", t)


def _try_tools(ctx: Ctx, text: str) -> dict | None:
    """計算の道具（calc_tools）で答えられれば計算の回答、無理なら None（いつもの経路に戻る）。"""
    with ctx.timer("extract"):
        try:
            choice = CTL.pick(ctx.llm, text)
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
    st["pending"] = {"type": "clarify", "question": text, "topic": topic, "options": opts}
    st["last_clarify"] = {"question": text, "topic": topic, "options": opts}
    ctx.debug["route"] = "clarify"
    ctx.debug["char_count"] = char_count(body)
    options = [{"id": o["id"], "label": o["label"]} for o in opts] + [dict(CL.OMAKASE)]
    return ctx.response("clarify", body, options=options, allow_free_text=True)


def _clarify_choice(ctx: Ctx, pend: dict, opt: dict, *, omakase: bool) -> dict:
    st = ctx.state
    st["pending"] = None
    question = pend.get("question", "")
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


def _answer(ctx: Ctx, route: str, question: str, search_query: str) -> dict:
    example_job = _start_example(ctx, question)  # 判定を待たずに始める（教科書に答えがあれば捨てる）
    tool_job = _start_tool(ctx, question)  # 質問の数そのものの計算（あれば、説明用の例の代わりに付ける）
    # 検索語と質問そのものの両方で探す（片方だけだと、別々の質問で外れた）
    hit = ctx.retrieve(search_query, top_k=5, decompose=True,
                       extra_queries=[question] if question.strip() != search_query.strip() else None)
    results = hit["results"]
    # 教科書に答えがあるか（full / partial / none）。答えがあれば根拠の塊を先頭に並べ、教科書の内容を解説させる
    with ctx.timer("judge"):
        aj = AJ.judge(ctx.llm, question, results)
    if aj["verdict"] == "partial" and aj.get("missing"):
        # 「一部ある」なら、書かれていない部分で検索し直して、もう一度判定する（上位5件に入らなかっただけのことがある：
        # 対角化の手順で、4.2 の固有値の求め方が入らず「教科書に無い」と誤って知らせた）
        results, aj = _research_missing(ctx, question, results, aj)
    if aj["verdict"] == "none":
        # 「教科書にない」と決める前に、判定の言う足りない内容（無ければ質問）で探し直す。言い換えれば見つかる質問を
        # 「教科書にない」として一般知識で答え、誤りが多かった（3 つ目の 60 問：上三角行列の行列式）
        results, aj = _research_missing(ctx, question, results, {**aj, "missing": aj.get("missing") or question})
    mode = aj["verdict"]
    ctx.debug["answerable"] = {**aj, "support_uids": [results[i].get("uid") or results[i].get("entity_id")
                                                       for i in aj["support"] if i < len(results)]}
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
    ex = _take_example(ctx, example_job)
    # テンプレートの図（使うかどうかはコードが決める。教科書外の回答には出さない）
    fplan = None
    # 教科書外の回答でも出す：図の数は計算エンジンの結果なので確かめ済み。教科書に幾何の説明が無い質問ほど図が効く
    if ctx.inline_figures() and route in ("concept", "procedure", "reason"):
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
    ptool = _take_tool(ctx, tool_job)
    show_ex = ex if (ex and not ctr and not ptool) else None  # 対比の例・この問題の計算があれば、説明用の例は付けない
    base_extra = "\n\n".join(x for x in [FG.context_lines([c for c in cands if not c.get("template")]),
                                          FP.prompt_block(fplan) if fplan else "",
                                          WE.NO_NUMBERS_INSTRUCTION,
                                          WE.EXAMPLE_NOTE.format(op=G.OP_JA.get(show_ex["problem"].operation, "計算")) if show_ex else "",
                                          PROBLEM_CALC_NOTE if ptool else "",
                                          CTR.PROMPT_NOTE.format(topic=ctr["topic"]) if ctr else ""] if x)
    ctx.thinking = G._think_for(mode)
    ctx.debug["thinking"] = ctx.thinking
    text, ginfo, used, finfo, qc = _generate_checked(ctx, route, question, context, sections, base_extra, mode,
                                                     aj.get("missing", ""), cands, None, no_numbers=no_numbers,
                                                     fplan=fplan)
    if ptool:
        text = text.rstrip() + "\n\n" + CTL.block(ptool)
    if show_ex:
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
    if mode == "none":
        notice = MSG_NOT_IN_TEXTBOOK + (" " + notice if notice else "")
    elif mode == "partial":
        miss = (aj.get("missing") or "質問の一部").replace("位数", "階数")  # 判定の文言は規則の書き直しを通らない
        notice = f"教科書を探しましたが、「{miss}」についての説明は見つかりませんでした。「補足」以降は一般的な説明です。" + (" " + notice if notice else "")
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
                                "figure_pool": FG.public(unused, results)}
    chips = [{"id": "more_detail", "label": "もっと詳しく"}, {"id": "shorter", "label": "もっと短く"}]
    if unused and not used:  # 図が候補にあるのに本文に入れなかった（入れない設定を含む）ときは「図で見る」を出す
        chips = [{"id": "figure", "label": "図で見る"}, {"id": "more_detail", "label": "もっと詳しく"}]
    return ctx.response("answer", text, chips=chips, citations=cites, notice=notice, figures=figs,
                        grounding={"full": "textbook", "partial": "partial", "none": "none"}[mode])


def _research_missing(ctx: Ctx, question: str, results: list[dict], aj: dict, add_k: int = 3, max_total: int = 9):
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
        aj2 = AJ.judge(ctx.llm, question, merged)
    better = aj2["verdict"] == "full" or (aj2["verdict"] == "partial" and aj2.get("missing") != aj.get("missing"))
    info = {"first": first, "added": [r.get("uid") or r.get("entity_id") for r in extra], "second": aj2["verdict"],
            "adopted": better}
    if better:
        return merged, {**aj2, "research": info}
    return results, {**aj, "research": info}


def _generate_checked(ctx: Ctx, route, question, context, sections, base_extra, mode, missing, cands, ex,
                      no_numbers: bool = False, fplan: dict | None = None):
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
        with ctx.timer("generate"):
            text, ginfo = G.answer_text(ctx.llm, route, question, context, sections, extra=extra, mode=mode,
                                        missing=missing,
                                        on_delta=(lambda t, a=attempt: ctx.draft(t, a)) if ctx.on_progress else None)
        text, used, finfo = FG.place(text, cands)
        with ctx.timer("verify"):
            if ex:
                num = WE.check(text, ex)
            elif no_numbers:
                unchecked = WE.numeric_structures(text) + WE.numeric_claims(FG.strip_tokens(text))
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
                                        mode=mode, missing=missing)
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
    if no_numbers and (WE.numeric_structures(text) or WE.numeric_claims(FG.strip_tokens(text))):
        # 書き直しても確かめていない数の計算が残った：その文と数式を消す（注意書きで済ませず、出さない）
        text, removed = WE.strip_unchecked(text)
        qc["numeric_removed"] = removed
    qc["unchecked_numeric_left"] = (WE.numeric_structures(text) + WE.numeric_claims(FG.strip_tokens(text))) if no_numbers else []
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
    if la.get("grounding") == "none":  # 教科書外の回答は、詳しくするときも話を広げない
        extra_rule = ("この回答は教科書外の内容。詳しくするときも、取り違え・ほかの概念との比較・応用の話は足さず、"
                      "定義と要点の言い換えを丁寧にするだけにする。新しい数値の例や数の入った行列を書かない。")
    with ctx.timer("generate"):
        text, ginfo = G.rewrite_text(ctx.llm, la["text_md"], mode, la.get("context", ""), extra=extra_rule)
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
    ctx.state["last_answer"] = {**la, "text_md": text, "figures": figs}
    other = "shorter" if mode == "detail" else "more_detail"
    chips = [{"id": other, "label": "もっと短く" if other == "shorter" else "もっと詳しく"},
             {"id": "figure", "label": "図で見る"}]
    return ctx.response("answer", text, chips=chips, citations=la.get("citations") or [], figures=figs)
