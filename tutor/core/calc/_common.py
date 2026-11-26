"""計算エンジン（M5）の共通部品：成分の読み取り、値の正規化、表示用の文字列、問題からの行列の取り出し。

engine.py と extract_check.py の両方が使う。成分の文字列 → sympy の値 の変換はここだけで行う。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication,
    parse_expr,
    rationalize,
    standard_transformations,
)

from .schema import ExtractedProblem

# ---------------------------------------------------------------------------
# 文字の正規化
# ---------------------------------------------------------------------------

# マイナスの異体字（NFKC で "-" にならないもの）。カタカナの長音「ー」は数字の前だけマイナスとみなす
_MINUS_CHARS = "−‐‑‒–—―﹣－"
_MINUS_TABLE = {ord(c): "-" for c in _MINUS_CHARS}
_MINUS_TABLE.update({ord("×"): "*", ord("⁄"): "/", ord("÷"): "/"})


def normalize_text(s: str) -> str:
    """全角→半角（NFKC）、マイナスの異体字→"-"、×→*、分数の斜線→/。"""
    s = unicodedata.normalize("NFKC", s or "")
    s = s.translate(_MINUS_TABLE)
    # 「ー1」のような長音記号のマイナス（直前が数字・文字でないとき）
    s = re.sub(r"(?:(?<=^)|(?<=[\s(,\[{&|;、，:=]))[ーー](?=\s*[\d.])", "-", s)
    return s


# ---------------------------------------------------------------------------
# 成分の読み取り
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:/([+-]?(?:\d+(?:\.\d*)?|\.\d+)))?$")
_EXPR_CHARS_RE = re.compile(r"^[0-9A-Za-z+\-*/^().\s]+$")
_LETTERS = {c: sp.Symbol(c) for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"}
_TRANSFORMS = standard_transformations + (implicit_multiplication, convert_xor, rationalize)


def parse_entry(s: str) -> sp.Expr:
    """成分の文字列を sympy の値にする。数は厳密な Rational（"0.5" → 1/2）。

    文字は1文字の名前（a, b, x …）だけ許す。sqrt(…) / √ は許す。読めなければ ValueError。
    """
    if not isinstance(s, str):
        s = str(s)
    t = normalize_text(s).strip().replace(" ", "")
    if not t:
        raise ValueError("空の成分")
    if len(t) > 80:
        raise ValueError(f"成分が長すぎます: {s!r}")
    m = _NUM_RE.match(t)
    if m:
        num = sp.Rational(m.group(1))
        if m.group(2) is not None:
            den = sp.Rational(m.group(2))
            if den == 0:
                raise ValueError(f"分母が0です: {s!r}")
            return num / den
        return num
    t = re.sub(r"√(\d+(?:\.\d+)?|[A-Za-z])", r"sqrt(\1)", t)
    t = t.replace("√(", "sqrt(")
    if not _EXPR_CHARS_RE.match(t):
        raise ValueError(f"数でも文字でもない成分: {s!r}")
    for word in re.findall(r"[A-Za-z]+", t):
        if len(word) > 1 and word != "sqrt":
            raise ValueError(f"使えない名前: {word!r}")
    # 巨大なべき（9^9^9 など）を防ぐ
    if re.search(r"(\^|\*\*)\s*\(?\s*\d{3,}", t) or len(re.findall(r"\^|\*\*", t)) > 2:
        raise ValueError(f"べきが大きすぎます: {s!r}")
    local = dict(_LETTERS)
    local["sqrt"] = sp.sqrt
    try:
        expr = parse_expr(t, local_dict=local, global_dict={"Integer": sp.Integer, "Rational": sp.Rational,
                                                          "Float": sp.Float, "Symbol": sp.Symbol},
                          transformations=_TRANSFORMS, evaluate=True)
    except Exception as exc:  # noqa: BLE001 - 読めない成分はすべて ValueError に
        raise ValueError(f"読めない成分: {s!r} ({exc})") from None
    if not isinstance(expr, sp.Expr):
        raise ValueError(f"読めない成分: {s!r}")
    return sp.nsimplify(expr, rational=True) if expr.has(sp.Float) else expr


def is_symbolic(x: sp.Expr) -> bool:
    return bool(getattr(x, "free_symbols", None))


def fmt(x) -> str:
    """成分・値の正規化した文字列（sympy の str）。"""
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, int):
        return str(x)
    x = sp.sympify(x)
    if x == 0:
        return "0"
    return str(x)


def normalize_value(s: str) -> str:
    """数の文字列を engine と同じ形にそろえる（"0.50" → "1/2"、"−3" → "-3"、"６" → "6"）。

    M7 の数値照合で、説明文側の数もこの関数で正規化してから allowed_values と比べる。
    読めないものは前後の空白を落としてそのまま返す。
    """
    try:
        return fmt(parse_entry(s))
    except ValueError:
        return normalize_text(s).strip()


# ---------------------------------------------------------------------------
# 表示用の文字列（ops・label・answer）
# ---------------------------------------------------------------------------

_SUP = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def disp(x) -> str:
    """人が読む形：U+2212 のマイナス、× の積、λ² などの上付き、i（虚数単位）。"""
    s = x if isinstance(x, str) else fmt(x)
    s = re.sub(r"sqrt\((\d+)\)", r"√\1", s)
    s = s.replace("sqrt", "√")
    s = re.sub(r"\*\*(-?\d+)", lambda m: m.group(1).translate(_SUP), s)
    s = s.replace("**", "^").replace(")*(", ")(")
    s = re.sub(r"(\d)\*(?=[A-Za-zλ(√])", r"\1", s)
    s = re.sub(r"(?<![A-Za-z])I(?![A-Za-z])", "i", s)
    s = s.replace("*", "×").replace("-", "−")
    return s


def paren(x) -> str:
    """積の因子として表示するとき、負や式なら括弧で囲む。"""
    s = disp(x)
    if re.fullmatch(r"\d+(?:\.\d+)?|[A-Za-zλ]|√\d+|i|\d+[A-Za-zλ√i]\w*", s):
        return s
    return f"({s})"


def disp_vec(v: Iterable) -> str:
    return "(" + ", ".join(disp(x) for x in v) + ")"


def disp_mat(M) -> str:
    return "[" + ", ".join(disp_vec(r) for r in M) + "]"


def latex_mat(M) -> str:
    return sp.latex(sp.Matrix(M), mat_str="pmatrix", mat_delim="")


def str_mat(M) -> list[list[str]]:
    return [[fmt(x) for x in row] for row in M]


def var_names(m: int) -> list[str]:
    if m <= 3:
        return ["x", "y", "z"][:m]
    if m == 4:
        return ["x", "y", "z", "w"]
    return [f"x{i + 1}" for i in range(m)]


def param_names(k: int, avoid: Iterable[str] = ()) -> list[str]:
    avoid = set(avoid)
    pool = [c for c in ["t", "s", "u", "v", "p", "q", "r"] if c not in avoid]
    if k <= len(pool):
        return pool[:k]
    return [f"t{i + 1}" for i in range(k)]


# ---------------------------------------------------------------------------
# 問題から行列・ベクトルを取り出す（engine と extract_check で同じ規則）
# ---------------------------------------------------------------------------

_RESERVED = ("b", "Ab", "vectors")


def main_matrix(p: ExtractedProblem) -> tuple[str, list[list[str]]] | None:
    if "A" in p.matrices:
        return "A", p.matrices["A"]
    for k, v in p.matrices.items():
        if k not in _RESERVED:
            return k, v
    return None


def second_matrix(p: ExtractedProblem) -> tuple[str, list[list[str]]] | None:
    first = main_matrix(p)
    if first is None:
        return None
    if "B" in p.matrices and first[0] != "B":
        return "B", p.matrices["B"]
    for k, v in p.matrices.items():
        if k not in _RESERVED and k != first[0]:
            return k, v
    return None


def _flatten_vec(M: list[list[str]]) -> list[str] | None:
    if not M:
        return None
    if len(M) == 1:
        return list(M[0])
    if all(len(r) == 1 for r in M):
        return [r[0] for r in M]
    return None


def rhs_vector(p: ExtractedProblem) -> list[str] | None:
    if "b" in p.vectors:
        return list(p.vectors["b"])
    if "b" in p.matrices:
        return _flatten_vec(p.matrices["b"])
    return None


def system_parts(p: ExtractedProblem) -> tuple[list[list[str]], list[str]] | None:
    """連立方程式の (係数行列, 右辺)。Ab があればそれを分ける。"""
    if "Ab" in p.matrices and p.matrices["Ab"]:
        Ab = p.matrices["Ab"]
        return [list(r[:-1]) for r in Ab], [r[-1] if r else "" for r in Ab]
    mm = main_matrix(p)
    b = rhs_vector(p)
    if mm is None or b is None:
        return None
    return mm[1], b


def vector_list(p: ExtractedProblem) -> list[tuple[str, list[str]]]:
    """内積・外積・大きさ・1次独立に使うベクトルの並び（入力の順）。"""
    out: list[tuple[str, list[str]]] = [(k, list(v)) for k, v in p.vectors.items()]
    for i, row in enumerate(p.matrices.get("vectors", []) or []):
        out.append((f"a{i + 1}", list(row)))
    if out:
        return out
    for k, M in p.matrices.items():
        if k in _RESERVED:
            continue
        v = _flatten_vec(M)
        if v is not None:
            out.append((k, v))
    return out


def independence_vectors(p: ExtractedProblem) -> list[tuple[str, list[str]]]:
    vs = [(k, list(v)) for k, v in p.vectors.items()]
    if p.matrices.get("vectors"):
        vs = [(f"a{i + 1}", list(r)) for i, r in enumerate(p.matrices["vectors"])]
    if vs:
        return vs
    mm = main_matrix(p)
    if mm is None or not mm[1]:
        return []
    M = mm[1]
    ncols = len(M[0])
    return [(f"a{j + 1}", [row[j] for row in M]) for j in range(ncols)]


def all_entry_strings(p: ExtractedProblem) -> list[tuple[str, int, list[str]]]:
    """(名前, 行番号0始まり, 行の成分) をすべて。数字の照合に使う。"""
    out = []
    for k, M in p.matrices.items():
        for i, row in enumerate(M):
            out.append((k, i, list(row)))
    for k, v in p.vectors.items():
        out.append((k, -1, list(v)))
    return out
