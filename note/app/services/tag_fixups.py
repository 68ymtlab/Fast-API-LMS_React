"""ブロック分類(LLM)の結果を、決まった規則で直す。

LLM は、「λ = 1, 3」のような、直前の問題の結論の行を、穴埋めの1問(qa_pair)にしてしまうことがある。
qa_pair は、画面では1つの問題として採点・集計されるので、問題数と正誤が崩れる。
ここでは、「=」の左側が、すでに前のブロックに出てきたもの(新しい問題ではないもの)であれば、
qa_pair を solution(解答の行)に直す。
"""
from __future__ import annotations

import logging
import re
from typing import Iterable

logger = logging.getLogger(__name__)

_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
_GREEK_RE = re.compile(r"\\(" + "|".join(sorted(_GREEK, key=len, reverse=True)) + r")(?![A-Za-z])")
# 見た目だけを変える LaTeX の命令(中身の比較では、無いものとして扱う)
_STYLE_RE = re.compile(r"\\(?:left|right|displaystyle|mathbf|boldsymbol|bm|vec|mathrm|text|quad|qquad)(?![A-Za-z])|\\[,!;:]")
_JUNK_RE = re.compile(r"[\s$\{\}]")

_SYM = r"[A-Za-zΑ-Ωα-ω](?:_[A-Za-z0-9]+)?"
_BARE_SYMBOLS_RE = re.compile(rf"^{_SYM}(?:[,、]{_SYM})*$")

_PROBLEM_TAGS = {"question", "sub_question", "main_question"}
_FLOW_TAGS = _PROBLEM_TAGS | {"solution"}
_SKIP_TAGS = {"memo", "scratchpad", "self_correction", "visuals"}

# 穴埋め(qa_pair)は、「同じ形の短い問題が何問も並ぶ」問題集の形。ページに、これより少ないときは、
# 公式・定義を書いた行(メモ)とみなす。
MIN_QA_PAIR_ITEMS = 3


def _norm(s: str) -> str:
    s = s.replace("＝", "=")
    s = _GREEK_RE.sub(lambda m: _GREEK[m.group(1)], s)
    s = _STYLE_RE.sub("", s)
    return _JUNK_RE.sub("", s)


def _split_last_eq(text: str) -> tuple[str, str] | None:
    t = text.replace("＝", "=")
    i = t.rfind("=")
    if i < 0:
        return None
    return t[:i], t[i + 1:]


def fix_answer_lines(raw_blocks: Iterable[dict], classified: list[dict]) -> list[dict]:
    """qa_pair のうち、直前までの問題の結論の行を、solution に直す。

    直す条件(どちらか):
      A. 「=」の左が、文字1つ(λ, x, v, x_1 など)だけで、前に問題のブロックがある。
         文字だけの左辺は、新しい問題にはならず、前の問題の答えの行である。
      B. 「=」の左(2文字以上)が、前の問題・解答のブロックの中に、すでに出ている。
         新しい式ではなく、前の続きである。
    前に問題のブロックが1つもないとき(穴埋めの問題集の最初など)は、何も変えない。
    """
    if not classified:
        return classified

    text_by_index = {b["index"]: str(b.get("text", "")) for b in raw_blocks}
    ordered = sorted(classified, key=lambda c: c.get("index", 0))
    tag_by_index = {c.get("index"): c.get("tag") for c in ordered}

    fixed: dict[int, str] = {}
    seen_problem = False
    earlier: list[tuple[str, str]] = []  # (タグ, 正規化した本文) 前のブロック

    for c in ordered:
        idx = c.get("index")
        tag = tag_by_index.get(idx)
        text = text_by_index.get(idx, "")

        if tag == "qa_pair" and seen_problem:
            parts = _split_last_eq(text)
            lhs = _norm(parts[0]) if parts else ""
            if lhs:
                reason = None
                if _BARE_SYMBOLS_RE.match(lhs):
                    reason = "A:左辺が文字だけ"
                elif len(lhs) >= 2 and any(t in _FLOW_TAGS and lhs in body for t, body in earlier):
                    reason = "B:左辺が前のブロックに既出"
                if reason:
                    fixed[idx] = "solution"
                    logger.warning("タグ補正 qa_pair→solution (%s): index=%s", reason, idx)
                    tag = "solution"

        if tag in _PROBLEM_TAGS:
            seen_problem = True
        earlier.append((tag or "", _norm(text)))

    if not fixed:
        return classified
    return [({**c, "tag": fixed[c.get("index")]} if c.get("index") in fixed else c) for c in classified]


_LATEX_ENV_RE = re.compile(r"\\(?:begin|end)\s*\{[^}]*\}")
_LATEX_MACRO_RE = re.compile(r"\\[A-Za-z]+")
_HAS_VARIABLE_RE = re.compile(r"[A-Za-zΑ-Ωα-ω]")


def _has_variable(lhs_raw: str) -> bool:
    """「=」の左に、文字(変数)があるか。数だけの計算(3+4 =)は、公式ではない。"""
    t = _LATEX_ENV_RE.sub("", lhs_raw.replace("＝", "="))
    t = _GREEK_RE.sub(lambda m: _GREEK[m.group(1)], t)  # \lambda は、文字(λ)として数える
    t = _LATEX_MACRO_RE.sub("", t)
    return bool(_HAS_VARIABLE_RE.search(t))


# (?<!\d): 数字の並びの途中からは探し始めない(長い数字の並びで、時間が数字の数の2乗に増えないように)
_SIZE_RE = re.compile(r"(?<!\d)\d+(?:\s|\\[,;:!])*(?:×|✕|✖|\\times)(?:\s|\\[,;:!])*\d+")       # 「2×2」(行列の大きさ)
_EXPONENT_RE = re.compile(r"\^\s*(?:\{[^{}]*\}|[^\s{}])")             # ^2, ^{-1}, ^{n-1}
_SUBSCRIPT_RE = re.compile(r"_\s*(?:\{[^{}]*\}|[^\s{}])")              # _1, _{12}


def _has_concrete_number(lhs_raw: str) -> bool:
    """「=」の左に、具体的な数値があるか。指数(^2, ^{-1})・添字(_1)・行列の大きさ(2×2)の数は、数えない。
    a, b, c, d だけで書いた式は、公式・定義の可能性が高く、具体的な数値が入っていれば、問題の可能性が高い。"""
    t = _LATEX_ENV_RE.sub("", lhs_raw.replace("＝", "="))
    t = _SIZE_RE.sub("", t)
    t = _EXPONENT_RE.sub("", t)
    t = _SUBSCRIPT_RE.sub("", t)
    return bool(re.search(r"\d", t))


def fix_formula_notes(raw_blocks: Iterable[dict], classified: list[dict]) -> list[dict]:
    """ページに1〜2行だけの qa_pair(式の形の公式・定義)を、memo に直す。

    例: 「2×2の逆行列 (a b; c d)^-1 = 1/(ad-bc)(d -b; -c a)」。ノートの中の公式の書き留めで、問題ではない。
    直す条件: 「=」の左に、文字(変数)があり、具体的な数値がない(a, b, c, d だけの式)。
    直さない場合:
      - ページに qa_pair が MIN_QA_PAIR_ITEMS 個以上ある(穴埋めの問題集)
      - 直前のブロックが問題(その問題の答えの行かもしれない)
      - 「=」の左に文字がない(3+4 = 7 のような計算)
      - 「=」の左に具体的な数値がある(f'(2) =、[[1,2],[3,4]]^-1 = のような、数値の問題)
    """
    if not classified:
        return classified
    text_by_index = {b["index"]: str(b.get("text", "")) for b in raw_blocks}
    ordered = sorted(classified, key=lambda c: c.get("index", 0))

    qa_indexes = [c.get("index") for c in ordered if c.get("tag") == "qa_pair"]
    if not qa_indexes or len(qa_indexes) >= MIN_QA_PAIR_ITEMS:
        return classified

    fixed: set[int] = set()
    prev_tag = None  # 直前の(メモ・下書きなどを除いた)ブロックのタグ
    n_qa = len(qa_indexes)
    for c in ordered:
        idx, tag = c.get("index"), c.get("tag")
        if tag == "qa_pair":
            parts = _split_last_eq(text_by_index.get(idx, ""))
            lhs_raw = parts[0] if parts else ""
            has_var = bool(parts) and _has_variable(lhs_raw)
            has_num = bool(parts) and _has_concrete_number(lhs_raw)
            to_memo = prev_tag not in _PROBLEM_TAGS and bool(parts) and has_var and not has_num
            # 診断用(補正が働かなかった理由が分かるように、qa_pair ごとに出す)
            logger.warning(
                "タグ補正の判定 index=%s qa_pair数=%d 直前=%s 左辺に文字=%s 左辺に数値=%s → %s | 左辺=%r",
                idx, n_qa, prev_tag, has_var, has_num, "memo" if to_memo else "そのまま", lhs_raw.strip()[:60],
            )
            if to_memo:
                fixed.add(idx)
                tag = "memo"
        if tag not in _SKIP_TAGS:
            prev_tag = tag

    if not fixed:
        return classified
    return [({**c, "tag": "memo"} if c.get("index") in fixed else c) for c in classified]


def apply_tag_fixups(raw_blocks: Iterable[dict], classified: list[dict]) -> list[dict]:
    """分類結果に、決まった規則の補正を、順に当てる。"""
    raw = list(raw_blocks)
    classified = fix_answer_lines(raw, classified)
    classified = fix_formula_notes(raw, classified)
    return classified