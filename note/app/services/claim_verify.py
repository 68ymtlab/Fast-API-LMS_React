"""「主張」の行(直前の行と「=」でつながらない行)を、問題に当てはめて確かめる。

解答の行には、「直前の行と同じ値になる計算の流れ」ではないものがある。
  ・結論の行            よって λ=1,3
  ・場合分け・列挙      λ=3 のとき … より v=(1,1)、 x=2、 x=-2
  ・方程式の変形        2x+4=10 → 2x=6
これらを、直前の行の値と比べると、正しい行にも×が付く。ここでは、問題文に当てはめて確かめる。
確かめられたときだけ True / False を返し、確かめられないときは None(判定不能)を返す。
どんな場合も、確かめられないものを False にはしない。
"""
from __future__ import annotations

import re

import sympy as sp

from .math_check import latex_to_expr, matrix_definitions, parse_matrix, split_top
from .safe_expr import run_limited, simplify_limited, solveset_limited

_STYLE_RE = re.compile(r"\\(?:boldsymbol|mathbf|bm|vec|mathrm)\s*\{([^{}]*)\}")
_LAMBDA = r"(?:\\lambda|λ)"


def _clean(text: str) -> str:
    """\\boldsymbol{\\lambda} → \\lambda、\\mathbf{v} → v のように、見た目だけの命令を外す"""
    s = text.replace("＝", "=")
    s = _STYLE_RE.sub(r"\1", s)
    return s


def _numbers(tokens: str) -> list | None:
    """「1,3」「1, 3」のような並びを、数(文字を含まない値)の一覧にする。読めなければ None"""
    out = []
    for t in split_top(tokens, seps=",，"):
        v = latex_to_expr(t.strip())
        if v is None or v.free_symbols:
            return None
        out.append(v)
    return out or None


def _eigen_claim(text: str, question: str) -> bool | None:
    """固有値の問題で、「λ=1,3」や「λ=3 のとき … v=(1,1)」を、行列 A から確かめる"""
    if "固有" not in question:
        return None
    mats = [m for m in matrix_definitions(question).values() if m.is_square]
    if len(mats) != 1:
        return None
    A = mats[0]
    s = _clean(text).strip().strip("$").strip()
    m = re.search(_LAMBDA + r"\s*=\s*([^\s のよ$]+(?:\s*[,，]\s*[^\s のよ$]+)*)", s)
    if not m:
        return None
    vals = _numbers(m.group(1))
    if vals is None:
        return None

    vm = re.search(r"(?<![A-Za-z\\])v\s*=\s*(\\begin\{pmatrix\}.*?\\end\{pmatrix\})", s, re.S)
    if vm:
        # 固有ベクトル: A v = λ v で、v が零ベクトルでないこと
        v = parse_matrix(vm.group(1))
        if v is None or len(vals) != 1 or v.shape != (A.rows, 1):
            return None
        if v.is_zero_matrix:
            return False
        diff = simplify_limited(A * v - vals[0] * v)   # 時間を区切って計算(終わらなければ None=確かめられない)
        return None if diff is None else bool(diff.is_zero_matrix)
    if "のとき" in s or "とき" in s:
        return None  # 「λ=3 のとき …」の続きが、確かめられる形でない
    # 固有値: λ が A の固有値であること
    eig = run_limited(lambda: list(A.eigenvals().keys()), 5.0)
    if eig is None:
        return None
    for lam in vals:
        matched = False
        for e in eig:
            d = simplify_limited(lam - e)
            if d is None:
                return None
            if d == 0:
                matched = True
                break
        if not matched:
            return False
    return True


def _solution_claim(text: str, question: str) -> bool | None:
    """「解け」の問題で、「x=2」「x=2,3」を、元の方程式に代入して確かめる"""
    if not re.search(r"解け|解を求め|解きなさい|の解", question):
        return None
    s = _clean(text).strip().strip("$").strip()
    segs = split_top(s, seps="=")
    if len(segs) != 2:
        return None
    var = segs[0].strip()
    if not re.fullmatch(r"[A-Za-z]", var):
        return None
    equation = None
    for mm in re.finditer(r"\$([^$]+)\$", question):
        parts = split_top(mm.group(1), seps="=")
        if len(parts) == 2 and re.search(rf"(?<![A-Za-z]){var}(?![A-Za-z])", mm.group(1)):
            equation = parts
            break
    if equation is None:
        return None
    left, right = latex_to_expr(equation[0]), latex_to_expr(equation[1])
    vals = _numbers(segs[1])
    if left is None or right is None or vals is None:
        return None
    x = sp.Symbol(var)
    for v in vals:
        d = simplify_limited((left - right).subs(x, v))
        if d is None:
            return None
        if d != 0:
            return False
    return True


def _single_equation(text: str):
    """「左 = 右」の1つの等式なら (左の式, 右の式)。そうでなければ None"""
    s = _clean(text).strip().strip("$").strip()
    segs = split_top(s, seps="=")
    if len(segs) != 2:
        return None
    a, b = latex_to_expr(segs[0]), latex_to_expr(segs[1])
    return None if a is None or b is None else (a, b)


def _equivalent_equation(prev_text: str, text: str) -> bool | None:
    """直前の方程式と、この方程式が、同じ解を持てば True。違うとき・読めないときは None(×にはしない)"""
    p, c = _single_equation(prev_text), _single_equation(text)
    if p is None or c is None:
        return None
    syms = (p[0] - p[1]).free_symbols | (c[0] - c[1]).free_symbols
    if len(syms) != 1:
        return None
    x = next(iter(syms))
    try:
        # solveset は、式によっては終わらない。時間を区切って計算する(終わらなければ確かめられない)
        s1 = solveset_limited(p[0] - p[1], x, sp.S.Reals)
        s2 = solveset_limited(c[0] - c[1], x, sp.S.Reals)
        if s1 is None or s2 is None:
            return None
        return True if s1 == s2 and s1 not in (sp.S.Reals, sp.S.EmptySet) else None
    except Exception:
        return None


def verify_claim(text: str, question_text: str, prev_steps: list[str] | None = None) -> bool | None:
    """主張の行を確かめる。True / False / None(確かめられない)"""
    for check in (
        lambda: _eigen_claim(text, question_text),
        lambda: _solution_claim(text, question_text),
        lambda: _equivalent_equation(prev_steps[-1], text) if prev_steps else None,
    ):
        try:
            r = check()
        except Exception:
            r = None
        if r is not None:
            return r
    return None