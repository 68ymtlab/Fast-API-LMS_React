"""M0/M1 振り分け（設計書 3.1・3.2）：規則を先に、決まらなければ LLM の JSON 判定。"""
from __future__ import annotations

import re
import unicodedata

from calc.parse_text import bar_determinant, detect_operations, parse_equations, scan

from . import prompts_v2 as P

GREETING_RE = re.compile(
    r"^(?:こんにちは|こんばんは|おはよう(?:ございます)?|はじめまして|よろしく(?:お願いします)?|ありがとう(?:ございます|ございました)?|"
    r"どうも|おつかれ(?:さま)?(?:です)?|お疲れ(?:様)?(?:です)?|hi|hello|thanks?|thank you|やあ|ども|了解|りょうかい|ok|おけ)"
    r"[\s!！。、.〜ー~☺️😊]*$",
    re.I,
)
COMPUTE_VERB_RE = re.compile(r"求め|計算し|計算を|計算して|解いて|解け|解きなさい|出して|算出|やって")
PROCEDURE_MARK_RE = re.compile(r"どうやって|どうやる|どうすれば|どうする|どのように|どうやったら|求め方|計算方法|方法|手順|やり方|仕方|とは|って何|ってなに|意味|なぜ|どうして|理由|違い|定義|どういう|なんで")
CONCEPT_MARK_RE = re.compile(r"なんで|なぜ|どうして|理由|どういう(?:こと|意味)|意味|って何|ってなに|とは|どっち|どちら|決まる|正解|違い|"
                             r"だめ[？?]|ダメ[？?]|しないと(?:いけない|だめ|ダメ)|必要(?:ある|が?ありますか)|いいの[？?]|でいい[？?]|べき")
NO_CLARIFY_RE = re.compile(r"答えだけ|おまかせ|お任せ|早く|はやく|結論だけ")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


# 「z = 1 + i」のように複素数を与えたときだけ（連立方程式の「+ z = 6」を複素数と取り違えない）
COMPLEX_RE = re.compile(r"複素数|極形式|偏角|ド・?モアブル|\d\s*[+\-−]\s*\d*\s*√?\d*\s*i(?![a-zA-Z])|"
                        r"(?<![a-zA-Z+\-−])[zw]\s*=\s*[-−]?\s*\d*\s*[+\-−]?\s*√?\d*\s*i(?![a-zA-Z])")


def rule_route(text: str) -> dict | None:
    """規則で決まるなら {"route":..., "reason":..., ...}。決まらなければ None（LLM の判定へ）。"""
    t = normalize(text)
    if not t:
        return {"route": "short", "reason": "empty"}
    if len(t) <= 24 and GREETING_RE.match(t):
        return {"route": "short", "reason": "greeting"}
    if re.search(r"単位ベクトル|同じ向きで(?:長さ|大きさ)\s*(?:が|の)?\s*1", t) and not scan(text).matrices:
        return None  # 単位ベクトルは calc_tools（大きさだけの計算にしない）
    if COMPLEX_RE.search(t) and not scan(text).matrices:
        # 複素数の「積」「累乗」は行列の計算ではない（「行列を教えてください」と聞き返していた：修正に使っていない 60 問）
        return None
    sc = scan(text)
    ops = detect_operations(text)
    if not ops and bar_determinant(text, sc):
        return {"route": "calc", "reason": "bar_determinant", "operations": ["det"]}
    if not ops and bar_determinant(text, sc, symbols=True):  # 文字を含む：計算エンジンではなく式の計算の道具で
        return {"route": "choose_operation", "reason": "bar_determinant_symbolic", "matrix": sc.matrices[0].matrix}
    has_matrix = bool(sc.matrices) or (bool(sc.vectors) and bool(ops))
    equations = parse_equations(text) if ("=" in t) else None
    if (has_matrix or (ops and equations)) and CONCEPT_MARK_RE.search(t) and \
            (not COMPUTE_VERB_RE.search(t) or re.search(r"だめ|ダメ|しないと|必要|いいの|でいい|べき", t)):
        # 行列やベクトルが書いてあっても、理由・意味を聞く質問は計算ではない（「回転の行列が […] になるのはなんで？」
        # 「(1,−2) と (2,−4) どっちが正解？」を計算に回して「何を求めますか？」と聞き返していた）
        return None
    if equations and not ops and not has_matrix and \
            (COMPUTE_VERB_RE.search(t) or re.search(r"クラメル|逆行列を(?:使|用)", t)):
        # 「x+y+z=6, … で、クラメルの公式で z だけ出して」：操作の言葉が無くても、式と解き方があれば連立方程式を解く
        return {"route": "calc", "reason": "equations_with_method", "operations": ["solve"]}
    if (has_matrix or equations) and re.search(r"基底|次元", t) and set(ops) <= {"rref", "rank", "solve", "power"}:
        # 解の空間・部分空間の基底と次元は、行列の計算エンジンの 1 つの操作（掃き出し・階数・累乗）では答えにならない。
        # 問いの分解（subspace_basis・kernel_image の道具）と説明の回答に任せる（hv の i296）
        return None
    if has_matrix or (ops and equations):
        if ops:
            return {"route": "calc", "reason": "matrix_and_operation", "operations": ops}
        if equations:
            return {"route": "calc", "reason": "equations", "operations": ["solve"]}
        return {"route": "choose_operation", "reason": "matrix_without_operation",
                "matrix": sc.matrices[0].matrix if sc.matrices else None}
    if ops and COMPUTE_VERB_RE.search(t) and not PROCEDURE_MARK_RE.search(t) and not CONCEPT_MARK_RE.search(t):
        if sc.leftover_numbers:
            return {"route": "calc", "reason": "operation_with_numbers", "operations": ops}
        return {"route": "request_input", "reason": "operation_without_matrix", "operations": ops}
    return None


DEFAULT_TYPE = {"goal": "image", "goal_clear": True, "is_linear_algebra": True, "social": False,
                "has_concrete_object": False, "term_only": False, "topic": "", "search_query": "",
                "interpretations": []}


def classify(llm, text: str, pending: str | None = None) -> dict:
    data = llm.json("classify", P.CLASSIFY_SYSTEM, P.classify_user(text, pending), schema_name="v2_classify",
                    schema=P.CLASSIFY_SCHEMA, max_tokens=500)
    out = dict(DEFAULT_TYPE)
    if "_parse_error" in data:
        out["_parse_error"] = data["_parse_error"]
        out["search_query"] = text
        return out
    for k in DEFAULT_TYPE:
        if k in data:
            out[k] = data[k]
    if out["goal"] not in P.GOALS:
        out["goal"] = "other"
    out["interpretations"] = [i for i in (out.get("interpretations") or [])
                              if isinstance(i, dict) and i.get("label") and i.get("query")][:3]
    if not out.get("search_query"):
        out["search_query"] = text
    # 規則で上書き（3.2）：行列・数値があれば具体物あり
    sc = scan(text)
    if sc.matrices or sc.vectors:
        out["has_concrete_object"] = True
    return out


def default_interpretations(topic: str) -> list[dict]:
    t = topic or "この用語"
    return [
        {"label": f"{t}が何を表すか（イメージと小さな例）", "query": f"{t} 意味 定義", "goal": "image"},
        {"label": f"{t}を求める手順（教科書の例題）", "query": f"{t} 求め方 例題", "goal": "procedure"},
        {"label": f"{t}を何に使うか・なぜ考えるのか", "query": f"{t} 応用 性質", "goal": "reason"},
    ]


GOAL_TO_ROUTE = {"image": "concept", "procedure": "procedure", "reason": "reason", "check_work": "check_work",
                 "other": "concept"}
