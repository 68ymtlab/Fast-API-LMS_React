"""1ターンの処理（tutor_v2 v0）。契約: scratchpad/orca/contract_turn.md

    handle_turn(state, request) -> (response, new_state)

state は呼び出し側がセッションごとに持つ JSON の dict（会話の中だけの状態、設計書 2章）。
"""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import os
import re
import threading
import time
import traceback
from contextlib import contextmanager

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
    st["turn"] = int(st.get("turn", 0)) + 1
    st["last_kind"] = resp["kind"]
    user_txt = (getattr(ctx, "chip_text", None) or req.get("text") or req.get("answer") or req.get("choice_id")
                or (_grid_text(req.get("matrix")) if req.get("matrix") else ""))
    hist = list(st.get("history") or [])
    user_row = {"role": "user", "text": str(user_txt)[:300]}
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
    if _check_active(st) and CQ.looks_like_answer(st["check_q"], text):
        return CF.grade_answer(ctx, text)
    # 待ちへの返事ではない → 新しい質問（前の聞き返し・確認は捨てる）
    if ptype:
        ctx.debug["dropped_pending"] = ptype
    st["pending"] = None
    asked = _followup_question(ctx, text)
    to_check = bool(asked) and (ctx.debug.get("followup") or {}).get("use") == [0]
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
        resp = _from_plan(ctx, text, plan)
        if resp is not None:
            return resp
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
        if best < OFFTOPIC_RESCUE_SCORE:
            return ctx.short(MSG_OFFTOPIC, "off_topic")
        ctx.debug["offtopic_rescued"] = round(best, 3)
        tj["is_linear_algebra"] = True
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
        return CF.from_problem(ctx, p, text, res=res)
    ctx.debug["route"] = "calc"
    ctx.debug["calc_tool"] = {"choice": [{"tool": d["tool"], "args": d["args"]} for d in done], "source": "plan"}
    ctx.state["last_problem"] = None
    ctx.state["last_answer"] = None
    if len(done) == 1:
        tool = done[0]["result"]
        echo = {"latex": tool.echo, "operation_ja": ""} if tool.echo else None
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
        return _answer_qa(ctx, route, question, plan, plan_job, mode, aj, results, ptools, vrows)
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
               results: list[dict], ptools: list, vrows: list[dict]) -> dict:
    """小問に分けて教科書の文と計算だけで答え、その答えから説明を組み立てる（qa_flow.py）。"""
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
    claim_md = "\n\n".join(CTL.block(t, title=CLAIM_TITLE) for t in claims)
    code_md = SA.verdict_md(vrows)
    # 最初の検索の上位 8 塊を、判定・探し直しが集めた塊のあとに必ず足す（bench_v2 dev 576 問：判定の根拠を先頭に並べ替えると、
    # 最初の並びにあった答えの塊が材料から外れた。集めた塊だけ 0.951 → 最初の上位 8 を足すと 0.977。bench_agentic_dev.md）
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
    if partial_note:
        info["partial_solution"] = partial_note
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
    if all(a["silent"] for a in answers) and not facts.strip() and not calc_md and not premise_md:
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
    if AX.enabled() and ctx.inline_figures():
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
    if all(a["silent"] for a in answers) and not facts.strip():
        # 教科書の答えも計算も無い：説明を書かせない（材料の無い説明は「別途ご案内があります」のような中身の無い文になった。
        # LMS の確認の「det(A+B)=det A+det B でいいよね？」）。見つからなかったことと、AI の知識で答えるかの確認だけを出す
        expl, listed = "", []
        info["compose_skipped"] = True
    else:
        with ctx.timer("qa_compose"):
            expl, listed = QA.split_impl(QA.compose(ctx.llm, wq, answers, facts, sents=sents))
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
    req = QA.requested_lines(asks, tools, kept, "\n".join([expl, calc_md]))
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
    # システムが描く図（固有ベクトル・1次変換・連立方程式）：使うかどうか、行列、前後の文はすべてコードが決める（モデルの文は使わない）。
    # 学生の問題の計算を付けるときは出さない（前の流れと同じ：別の例の図と計算が並ぶと混ざる）
    fplan = None
    if ctx.inline_figures() and route in ("concept", "procedure", "reason") and not (tools or support or claims):
        try:
            fplan = FP.select(question, results, None, ctx.hidden_figures())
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
    blocks = [{"kind": "explanation", "md": expl, "verified": False, "source": "textbook_subanswers"}]
    if fig_md:
        blocks.append({"kind": "figure", "md": fig_md, "verified": True, "source": "code"})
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
            if outside_md:
                blocks.append({"kind": "outside_ai", "md": outside_md, "verified": False})
        elif consent != "no":
            options = list(QA.CONSENT_OPTIONS)
            notice = notice + " " + QA.MSG_CONSENT_PART
            ctx.state["pending"] = {"type": "outside_consent", "question": question, "said": ctx.said}
    blocks += ref_blocks
    if aux_pub:  # 本文（text）には入れない。画面は figures の kind="aux" を、回答の下の閉じた 1 行として出す
        blocks.append({"kind": "aux_figure", "md": "", "fig": aux_pub["id"], "verified": False, "source": "pregen"})
    text = "\n\n".join(x for x in [expl, (QA.INFER_HEAD + "\n\n" + infer) if infer else "",
                                   (QA.LABEL_OUTSIDE + "\n\n" + outside_md) if outside_md else "", fig_md, claim_md, tail] if x)
    tier = "textbook" if any(a.get("cite") for a in answers) else ("computed" if calc_md or code_md else "unverified")
    used_uids = list(dict.fromkeys(b["uid"] for b in ref_blocks))
    used_refs = [i + 1 for i, r in enumerate(results) if (r.get("uid") or r.get("entity_id")) in used_uids]
    cites = citations(results, text, used=used_refs or [1], max_items=2) if results else []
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
    return resp


def _qa_tail(calc_md: str, code_md: str, premise_md: str, ref_md: str) -> str:
    """説明のあとに置く部分：システムが確かめたもの（計算・はい/いいえの反例・前提の確かめ）を 1 つの見出しの下に、次に教科書の該当箇所。
    反例・前提の確かめも見出しの下に置く（見出しが無いと、画面では AI の説明の続きに見えた）。"""
    checked = "\n\n".join(x for x in [calc_md, code_md, premise_md] if x)
    return "\n\n".join(x for x in [(QA.HEAD_CALC + "\n\n" + checked) if checked else "",
                                   (QA.HEAD_REF + "\n\n" + ref_md) if ref_md else ""] if x)


OUTSIDE_SYSTEM = ("あなたは線形代数のチューターです。次の問いは教科書の範囲外です。学生が了承したので、一般的な知識で短く答えます。"
                  "確かでないことは断定しない。問いごとに 1〜3 文。見出しは使わない。です・ます調。")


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


# モデルが「この問題の計算」「計算の例」の見出しを自分で書き、自分で計算した数（誤り）を続けた（4 つ目の 60 問：k = −1/4）。
# 見出しだけの行から後ろは、モデルの書いた計算なので捨てる。考えた過程への言及（「先ほどの思考で」）も消す
_IMITATION = re.compile(r"^[ \t]*\**[ \t]*(?:この問題の計算|計算の例)[ \t]*\**[ \t]*(?:[（(][^）)\n]*[）)])?[ \t]*\**[ \t]*$", re.M)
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
