"""計算エンジン（tutor_v2 の M5、設計書 5.4）。数値と手順はすべてここで sympy が作る。

- `compute(problem)`：別プロセスで計算し、時間（既定 3 秒）を超えたら打ち切る（FastAPI のスレッドから呼んでよい）
- `compute_direct(problem)`：同じ計算を今のプロセスで行う（テスト・別プロセスの中で使う）
- `normalize_value(s)`：数の文字列を allowed_values と同じ形にそろえる（M7 の数値照合で使う）

手順（Step）は教科書の順に作る。基本変形の記号は Ⅰ：i行 + k×j行、Ⅱ：i行 × k、Ⅲ：i行 ↔ j行。
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter

import sympy as sp

from ._common import (
    disp,
    disp_mat,
    disp_vec,
    fmt,
    independence_vectors,
    is_symbolic,
    latex_mat,
    main_matrix,
    normalize_text,
    normalize_value,
    param_names,
    paren,
    parse_entry,
    second_matrix,
    str_mat,
    system_parts,
    var_names,
    vector_list,
)
from ._linalg import (
    Recorder,
    add_op_text,
    copy_m,
    det2_text,
    det_cofactor,
    det_row_reduction,
    det_sarrus,
    det_textbook,
    gauss_jordan,
    is_zero,
    nonzero_rows,
    nullspace_from_rref,
    positions_text,
    simp,
    simplest_vector,
    zero_status,
)
from .schema import CalcResult, Check, ExtractedProblem

__all__ = ["compute", "compute_direct", "normalize_value", "warm_up", "shutdown_workers"]

log = logging.getLogger(__name__)

LAM = sp.Symbol("λ")
OP_NAMES = {
    "det": "行列式", "inverse": "逆行列", "solve": "連立1次方程式", "rank": "階数（rank）",
    "rref": "掃き出し法の結果", "eigen": "固有値・固有ベクトル", "diagonalize": "対角化", "power": "累乗",
    "product": "積", "transpose": "転置", "independence": "1次独立・従属", "inner": "内積",
    "cross": "外積", "norm": "大きさ（ノルム）", "lu": "LU 分解", "gram_schmidt": "シュミットの直交化",
    "cayley_hamilton": "ケーリー・ハミルトンの定理", "jordan": "ジョルダン標準形", "unsupported": "未対応の操作",
}
SYMBOL_OK = {"det", "rank", "solve"}
TEXTBOOK_DET_MAX = 4      # 教科書の計算法（例題3.2）で行列式の手順を出す上限。これより大きいと上三角の方法
SQUARE_OPS = {"det", "inverse", "eigen", "diagonalize", "power", "lu", "cayley_hamilton", "jordan"}


class _Stop(Exception):
    """計算せずに答える（未対応・必要なものがない など）。"""

    def __init__(self, special_case: str, answer: str, structured: dict | None = None):
        super().__init__(answer)
        self.special_case = special_case
        self.answer = answer
        self.structured = structured or {}


# ---------------------------------------------------------------------------
# 入力の読み取り
# ---------------------------------------------------------------------------

def _parse_matrix(rows, name: str):
    if not rows or not all(isinstance(r, list) and r for r in rows):
        raise _Stop("unsupported", f"行列 {name} が空です。", {"error": "schema"})
    if len({len(r) for r in rows}) != 1:
        raise _Stop("unsupported", f"行列 {name} の行の長さがそろっていません。", {"error": "schema"})
    try:
        return [[parse_entry(x) for x in r] for r in rows]
    except ValueError as exc:
        raise _Stop("unsupported", f"行列 {name} の成分を読めません（{exc}）。", {"error": "schema"}) from None


def _parse_vector(v, name: str):
    if not v:
        raise _Stop("unsupported", f"ベクトル {name} が空です。", {"error": "schema"})
    try:
        return [parse_entry(x) for x in v]
    except ValueError as exc:
        raise _Stop("unsupported", f"ベクトル {name} の成分を読めません（{exc}）。", {"error": "schema"}) from None


def _need_main(p: ExtractedProblem):
    mm = main_matrix(p)
    if mm is None:
        raise _Stop("unsupported", f"{OP_NAMES[p.operation]}を求める行列がありません。行列を入力してください。",
                    {"error": "missing_object"})
    name, rows = mm
    return name, _parse_matrix(rows, name)


def _shape(M):
    return len(M), len(M[0]) if M else 0


def _not_square(name, M, what: str):
    n, m = _shape(M)
    return CalcResult(
        operation="det",  # 呼び出し側で上書き
        special_case="not_square",
        answer=f"{name} は {n}×{m} 行列で正方行列ではないので、{what}は定義されません。",
        answer_latex=rf"{name}\ \text{{は}}\ {n}\times{m}\ \text{{行列（正方行列でない）}}",
        structured={"shape": [n, m], "defined": False},
    )


def _mat_eq(X, Y) -> bool:
    D = (sp.Matrix(X) - sp.Matrix(Y)).applyfunc(simp)
    return all(x == 0 for x in D)


def _a_minus(lam0, name="A") -> str:
    """λ0 のときの A − λ0E の書き方（λ=−1 → A + E、λ=3 → A − 3E）。"""
    lam0 = simp(lam0)
    if lam0 == 0:
        return name
    neg = lam0.could_extract_minus_sign()
    mag = simp(-lam0) if neg else lam0
    coef = "" if mag == 1 else paren(mag)
    return f"{name} {'+' if neg else '−'} {coef}E"


def _approx(x, digits: int = 4) -> str:
    v = complex(sp.N(x, 30))
    re_, im_ = round(v.real, digits), round(v.imag, digits)
    if abs(im_) < 10 ** (-digits):
        return f"{re_:.{digits}f}"
    sign = "+" if im_ >= 0 else "-"
    return f"{re_:.{digits}f}{sign}{abs(im_):.{digits}f}i"


def _sort_key(x):
    v = complex(sp.N(x, 30))
    return (round(v.real, 12), round(v.imag, 12))


def _vec_latex(v) -> str:
    return sp.latex(sp.Matrix(v), mat_str="pmatrix", mat_delim="")


def _symbolic_cases(assumptions, solve_numeric, limit: int = 8):
    """『0 でない』と仮定した式が 0 になる値（文字が1種類のとき）で、もう一度数値で調べる。"""
    cases = []
    seen = set()
    for expr in assumptions:
        syms = list(expr.free_symbols)
        if len(syms) != 1:
            continue
        s = syms[0]
        num, _ = sp.fraction(sp.together(expr))
        try:
            roots = sp.roots(sp.Poly(num, s))
        except Exception:  # noqa: BLE001
            continue
        for r in roots:
            if not r.is_real or (s, r) in seen:
                continue
            seen.add((s, r))
            try:
                cases.append((s, r, solve_numeric({s: r})))
            except _Stop:
                continue
            if len(cases) >= limit:
                return cases
    cases.sort(key=lambda c: (str(c[0]), float(c[1])))
    return cases


def _assume_text(assumptions) -> str:
    return "、".join(f"{disp(a)} ≠ 0" for a in assumptions)


# ---------------------------------------------------------------------------
# 行列式
# ---------------------------------------------------------------------------

def _det_steps(A, rec: Recorder, hint: str | None, name: str = "A"):
    """行列式の手順を rec に書き、(値, 使った方法, 付記) を返す。"""
    n = len(A)
    symbolic = any(is_symbolic(x) for r in A for x in r)
    note = ""
    if hint == "sarrus" and n != 3:
        note = "（サラスの方法は3次の行列式だけに使えるので、別の方法で求めました）"
    if n == 1:
        v = A[0][0]
        rec.add("1次の行列式は成分そのもの", before=A, value=fmt(v))
        return simp(v), "direct", note
    if n == 2 and hint not in ("row_reduction", "triangular", "cofactor"):
        v, txt = det2_text(A)
        rec.add("2次の行列式 ad − bc を計算する", [txt], before=A, value=fmt(v), latex=sp.latex(v))
        return v, "formula", note
    if hint == "sarrus" and n == 3:
        return det_sarrus(A, rec), "sarrus", note
    if hint == "cofactor" or (symbolic and n <= 4):
        if symbolic and hint != "cofactor":
            note += "（文字を含むので、行基本変形ではなく余因子展開で求めました）"
        return det_cofactor(A, rec, best=True), "cofactor", note
    if symbolic:
        v = simp(sp.Matrix(A).det(method="berkowitz"))
        rec.add("行列式を展開する", before=A, value=fmt(v), latex=sp.latex(v))
        return v, "expand", note
    if hint in ("row_reduction", "triangular") or n > TEXTBOOK_DET_MAX:
        return det_row_reduction(A, rec), "row_reduction", note
    value, _ = det_textbook(A, rec, name)
    return value, "textbook", note


def _op_det(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    if _shape(A)[0] != _shape(A)[1]:
        return _not_square(name, A, "行列式")
    rec = Recorder()
    value, method, note = _det_steps(A, rec, p.method_hint, name)
    if is_symbolic(value):
        value = sp.factor(value)
    checks = []
    n = len(A)
    if method != "cofactor" and 2 <= n <= 5:
        v2 = det_cofactor(A, None)
        checks.append(Check(method="cofactor_expansion", ok=simp(v2 - value) == 0,
                            detail=f"1行目で余因子展開しても {disp(sp.factor(v2) if is_symbolic(v2) else v2)}"))
    v3 = sp.Matrix(A).det(method="bareiss")
    checks.append(Check(method="sympy_det", ok=simp(v3 - value) == 0, detail=f"Matrix.det() = {disp(simp(v3))}"))
    structured = {"det": fmt(value), "method": method}
    if method == "textbook":
        _, lowered = det_textbook(A, None)
        structured["lowered"] = []
        for F, sub in lowered:
            dsub = simp(sp.Matrix(sub).det(method="bareiss"))
            ok = simp(F * dsub - v3) == 0
            checks.append(Check(method="running_factor", ok=ok,
                                detail=f"{paren(F)} × ({len(sub)}次の行列式 {disp(dsub)}) = {disp(simp(F * dsub))}"
                                       + ("（もとの行列式と一致）" if ok else "（もとの行列式と不一致）")))
            structured["lowered"].append({"factor": fmt(F), "size": len(sub), "det": fmt(dsub)})
    return CalcResult(
        operation="det",
        answer=f"|{name}| = {disp(value)}{note}",
        answer_latex=rf"|{name}| = {sp.latex(value)}",
        steps=rec.steps, checks=checks,
        structured=structured,
    )


# ---------------------------------------------------------------------------
# 逆行列
# ---------------------------------------------------------------------------

def _op_inverse(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    n, m = _shape(A)
    if n != m:
        return _not_square(name, A, "逆行列")
    d = simp(sp.Matrix(A).det(method="bareiss"))
    rec = Recorder()
    if d == 0:
        _det_steps(A, rec, "formula" if n == 2 else None, name)
        return CalcResult(
            operation="inverse", special_case="no_inverse",
            answer=f"|{name}| = 0 なので {name} は正則ではなく、逆行列はありません"
                   f"（正方行列 {name} が逆行列をもつ ⇔ |{name}| ≠ 0）。",
            answer_latex=rf"|{name}| = 0\ \text{{なので}}\ {name}^{{-1}}\ \text{{は存在しない}}",
            steps=rec.steps,
            checks=[Check(method="sympy_det", ok=True, detail="Matrix.det() = 0")],
            structured={"inverse": None, "det": "0"},
        )
    E = sp.eye(n)
    aug = [list(A[i]) + [E[i, j] for j in range(n)] for i in range(n)]

    def formula_step():
        a, b = A[0]
        c, dd = A[1]
        _, txt = det2_text(A)
        inv = [[simp(dd / d), simp(-b / d)], [simp(-c / d), simp(a / d)]]
        rec.add(f"2次の公式 {name}⁻¹ = 1/(ad − bc) × (d, −b ; −c, a) で求める",
                [f"ad − bc = {txt}",
                 f"{name}⁻¹ = 1/{paren(d)} × {disp_mat([[dd, -b], [-c, a]])}"],
                before=A, after=inv, value=fmt(d))
        return inv

    if p.method_hint == "cofactor" and n <= 4:
        Mx = sp.Matrix(A)
        cof = [[simp((-1) ** (i + j) * Mx.minor_submatrix(i, j).det()) for j in range(n)] for i in range(n)]
        rec.add(f"行列式 |{name}| を計算する（" + ("0 でないので逆行列がある）" if not is_symbolic(d) else "0 でないときに逆行列がある）"), before=A, value=fmt(d), ops=[f"|{name}| = {disp(d)}"])
        rec.add("すべての余因子 ã_ij を計算する", ops=[f"ã_{i + 1}{j + 1} = {disp(cof[i][j])}" for i in range(n) for j in range(n)])
        adj = [[cof[j][i] for j in range(n)] for i in range(n)]
        rec.add("余因子を転置の位置に並べる（(i, j) 成分に ã_ji）", after=adj)
        inv = [[simp(x / d) for x in row] for row in adj]
        rec.add(f"|{name}| で割る：{name}⁻¹ = (1/|{name}|)(ã_ji)", after=inv)
        ok = _mat_eq(sp.Matrix(A) * sp.Matrix(inv), sp.eye(n))
        return CalcResult(
            operation="inverse", answer=f"{name}⁻¹ = {disp_mat(inv)}（|{name}| = {disp(d)}）",
            answer_latex=rf"{name}^{{-1}} = {latex_mat(inv)}", steps=rec.steps,
            checks=[Check(method="A·A^{-1}=E", ok=ok, detail="A と求めた逆行列の積が単位行列 E になる" if ok else "積が E にならない")],
            structured={"inverse": str_mat(inv), "det": fmt(d), "method": "cofactor"})
    if n == 2 and p.method_hint == "formula":
        # 公式で、と指定されたとき：公式の手順を段に分けて出し、掃き出しは続けない（前は公式の 1 段で答えまで出したあと、
        # 掃き出しの手順も続けた。ヒントで 1 段ずつ出すと、最初の段で答えが見えた：2026-12-18）
        a, b = A[0]
        c, dd = A[1]
        _, txt = det2_text(A)
        rec.add("ad − bc を計算する（" + ("0 でないので逆行列がある）" if not is_symbolic(d) else "0 でないときに逆行列がある）"), [f"ad − bc = {txt}"], before=A, value=fmt(d))
        rec.add("a と d を入れかえ、b と c の符号を変える：(d, −b ; −c, a)", after=[[dd, -b], [-c, a]])
        inv = [[simp(dd / d), simp(-b / d)], [simp(-c / d), simp(a / d)]]
        rec.add(f"1/(ad − bc) = 1/{paren(d)} を掛ける", after=inv)
        ok = _mat_eq(sp.Matrix(A) * sp.Matrix(inv), sp.eye(n))
        return CalcResult(
            operation="inverse", answer=f"{name}⁻¹ = {disp_mat(inv)}（|{name}| = {disp(d)}）",
            answer_latex=rf"{name}^{{-1}} = {latex_mat(inv)}", steps=rec.steps,
            checks=[Check(method="A·A^{-1}=E", ok=ok, detail="A と求めた逆行列の積が単位行列 E になる" if ok else "積が E にならない")],
            structured={"inverse": str_mat(inv), "det": fmt(d), "method": "formula"})
    rec.add("(A | E) をつくる", before=A, after=aug)
    R, _ = gauss_jordan(aug, n, rec)
    inv = [r[n:] for r in R]
    rec.add("左半分が E になったので、右半分が逆行列", before=R, after=inv)
    if n == 2 and p.method_hint != "formula":
        f_inv = formula_step()
        assert _mat_eq(f_inv, inv)
    ok = _mat_eq(sp.Matrix(A) * sp.Matrix(inv), sp.eye(n))
    return CalcResult(
        operation="inverse",
        answer=f"{name}⁻¹ = {disp_mat(inv)}（|{name}| = {disp(d)}）",
        answer_latex=rf"{name}^{{-1}} = {latex_mat(inv)}",
        steps=rec.steps,
        checks=[Check(method="A·A^{-1}=E", ok=ok, detail="A と求めた逆行列の積が単位行列 E になる" if ok else "積が E にならない")],
        structured={"inverse": str_mat(inv), "det": fmt(d)},
    )


# ---------------------------------------------------------------------------
# 連立1次方程式
# ---------------------------------------------------------------------------

def _mark_solved(steps, R, m: int) -> None:
    """掃き出しで解が読める最初の段に答えの印（ヒントはその手前で止める）。最後の簡約な形になった段と、0 = c（c ≠ 0）の行が
    出た段。1 元の [1 | 5/7]、自由に選べる未知数の残る x − 5z = −6、解の無い 0 = 1 がヒントに出ていた（2026-12-21
    astra6.3 の再レビュー）。"""
    final = str_mat(R)
    # 最後の形で値が決まった未知数（係数が単位ベクトルの行）：途中の段に同じ行が出たら、そこで解が見える
    # （7x = 5, 14x = 10 は、2 行目を消す前の [1 | 5/7] で答えが出ていた：再レビュー）
    unit = lambda r: [c for c in r[:m] if c != "0"] == ["1"]  # noqa: E731
    solved = {tuple(r) for r in final if len(r) == m + 1 and unit(r)}
    for n, st in enumerate(steps):
        rows = st.after
        if rows is None:
            continue
        bad = any(all(c == "0" for c in r[:m]) and r[m] != "0" for r in rows if len(r) == m + 1)
        early = n > 0 and any(tuple(r) in solved for r in rows)  # 最初の段（式そのもの）にある y = 3 は問題に書いてある
        if rows == final or bad or early:
            st.answer = True
            return


def _solve_core(A, b, rec: Recorder | None):
    n, m = _shape(A)
    aug = [list(A[i]) + [b[i]] for i in range(n)]
    if rec is not None:
        rec.add("拡大係数行列 (A | b) をつくる", after=aug)
    k0 = len(rec.steps) - 1 if rec is not None else 0
    R, piv = gauss_jordan(aug, m, rec)
    if rec is not None:
        _mark_solved(rec.steps[k0:], R, m)
    bad = []
    for i, row in enumerate(R):
        if all(is_zero(x) for x in row[:m]):
            st = zero_status(row[m])
            if st == "nonzero":
                bad.append(i)
            elif st == "unknown":
                if rec is not None:
                    rec.assume_nonzero(row[m])
                bad.append(i)
    return R, piv, bad


def _classify(A, b) -> dict:
    R, piv, bad = _solve_core(A, b, None)
    m = len(A[0])
    if bad:
        return {"type": "none"}
    if len(piv) == m:
        return {"type": "unique", "particular": [fmt(R[i][m]) for i in range(m)]}
    return {"type": "infinite", "free": m - len(piv)}


def _solve_by_method(A, b, method: str) -> CalcResult | None:
    """クラメルの公式／逆行列で解く（係数行列が正則なときだけ。正則でなければ None でいつもの掃き出し）。"""
    n = len(A)
    M = sp.Matrix(A)
    d = simp(M.det())
    if d == 0:
        return None
    names = var_names(n)
    rec = Recorder()
    if method == "cramer":
        rec.add("係数行列の行列式 |A| を計算する", before=A, value=fmt(d), ops=[f"|A| = {disp(d)}"])
        sol = []
        for j in range(n):
            Aj = [[b[i] if k == j else A[i][k] for k in range(n)] for i in range(n)]
            dj = simp(sp.Matrix(Aj).det())
            sol.append(simp(dj / d))
            # 分子が式のときは括弧を付ける（「a − 2 / (a² − 1)」は a − 2/(a² − 1) と読める：h071 の確認で見つけた）
            # |A| = ±1 なら |A_j| がそのまま（符号を除いて）解なので答えの段（astra6.3 の指摘・2026-12-21 の手元の確認）
            rec.add(f"{j + 1}列目を右辺に置きかえた行列式 |A_{j + 1}|", before=Aj, value=fmt(dj), ops=[f"|A_{j + 1}| = {disp(dj)}"],
                    answer=simp(d * d - 1) == 0)
        # 解（x = |A_1| / |A| …）は最後の段にまとめる。|A_j| の段に解を書くと、ヒントの途中の段で解が見えた
        # （2026-12-21 の手順の洗い出し）
        rec.add("解を |A_j| / |A| で求める", ops=[f"{names[j]} = |A_{j + 1}| / |A| = {paren(simp(sol[j] * d))} / {paren(d)} = {disp(sol[j])}"
                                                for j in range(n)])
    else:
        inv = (M.inv()).applyfunc(simp)
        rec.add("係数行列の逆行列 A⁻¹ を求める（" + ("|A| ≠ 0 なので逆行列がある）" if not is_symbolic(d) else "|A| ≠ 0 のときに逆行列がある）"), before=A, after=inv.tolist(), ops=[f"|A| = {disp(d)}"])
        x = (inv * sp.Matrix(b)).applyfunc(simp)
        sol = list(x)
        rec.add("x = A⁻¹b を計算する", after=[[c] for c in sol],
                ops=[f"{names[i]} = " + " + ".join(f"{paren(inv[i, k])}×{paren(b[k])}" for k in range(n)) + f" = {disp(sol[i])}"
                     for i in range(n)])
    resid = (M * sp.Matrix(sol) - sp.Matrix(b)).applyfunc(simp)
    ok = all(v == 0 for v in resid)
    sol_txt = ", ".join(f"{v} = {disp(s_)}" for v, s_ in zip(names, sol))
    if is_symbolic(d):
        # |A| が文字の式なら、その値が 0 でないときだけの解（条件を書かずに答えていた：2026-12-21 の定型文の洗い出し）
        sol_txt += f"（|A| = {disp(d)} ≠ 0 のとき）"
    return CalcResult(operation="solve", answer=sol_txt,
                      answer_latex=r",\ ".join(f"{v} = {sp.latex(s_)}" for v, s_ in zip(names, sol)),
                      steps=rec.steps,
                      checks=[Check(method="substitute", ok=ok,
                                    detail="解をもとの方程式に代入すると、すべての式が成り立つ" if ok else "代入すると成り立たない式がある")],
                      structured={"variables": names, "method": method,
                                  "solution": {"type": "unique", "particular": [fmt(v) for v in sol], "basis": []}})


def _op_solve(p: ExtractedProblem) -> CalcResult:
    parts = system_parts(p)
    if parts is None:
        raise _Stop("unsupported", "連立方程式の係数行列 A と右辺 b（または拡大係数行列）がありません。",
                    {"error": "missing_object"})
    A = _parse_matrix(parts[0], "A")
    b = _parse_vector(parts[1], "b")
    n, m = _shape(A)
    if len(b) != n:
        raise _Stop("unsupported", f"係数行列は {n} 行ですが、右辺は {len(b)} 個です。大きさが合いません。",
                    {"error": "size_mismatch"})
    if p.method_hint in ("cramer", "inverse_method") and n == m:
        special = _solve_by_method(A, b, p.method_hint)
        if special is not None:
            return special
    rec = Recorder()
    R, piv, bad = _solve_core(A, b, rec)
    names = var_names(m)
    xs = sp.symbols(names)
    structured: dict = {"variables": names}
    checks = []
    if bad:
        i = bad[0]
        c = R[i][m]
        lhs = " + ".join(f"0{v}" for v in names)
        # 文字を含む右辺は、その値が 0 でないときだけ成り立たない（a = 2 なら 0 = a − 2 は成り立つのに、途中の段で
        # 「成り立たない」と言い切っていた。答えの文には条件が付いていた：2026-12-21 の定型文の洗い出し）
        tail = (f"となり、{disp(c)} ≠ 0 なら成り立たない" if getattr(sp.sympify(c), "free_symbols", None)
                else "となり成り立たない")
        rec.add(f"{i + 1}行目は {lhs} = {disp(c)}、つまり 0 = {disp(c)} {tail}",
                before=R, value=f"0 = {fmt(c)}")
        rA = sp.Matrix(A).rank()
        rAb = sp.Matrix([list(A[k]) + [b[k]] for k in range(n)]).rank()
        checks.append(Check(method="rank", ok=(rA < rAb) or bool(rec.assumptions),
                            detail=f"rank A = {rA}, rank (A|b) = {rAb}"))
        structured["solution"] = {"type": "none", "row": i + 1, "particular": None, "basis": []}
        res = CalcResult(
            operation="solve", special_case="no_solution",
            answer=f"掃き出すと {i + 1}行目が 0 = {disp(c)} となり成り立たないので、解はありません。",
            answer_latex=rf"0 = {sp.latex(c)}\ \text{{となる行があるので解なし}}",
            steps=rec.steps, checks=checks, structured=structured,
        )
    else:
        free = [j for j in range(m) if j not in piv]
        pnames = param_names(len(free), avoid=names)
        params = [sp.Symbol(t) for t in pnames]
        sol = [sp.Integer(0)] * m
        for f, t in zip(free, params):
            sol[f] = t
        for r, pc in enumerate(piv):
            sol[pc] = simp(R[r][m] - sum(R[r][f] * t for f, t in zip(free, params)))
        particular = [simp(s.subs({t: 0 for t in params})) for s in sol]
        basis = [[simp(sp.diff(s, t)) for s in sol] for t in params]
        sol_txt = ", ".join(f"{v} = {_lin_text(s, params)}" for v, s in zip(names, sol))
        resid = (sp.Matrix(A) * sp.Matrix(sol) - sp.Matrix(b)).applyfunc(simp)
        ok = all(x == 0 for x in resid)
        checks.append(Check(method="substitute", ok=ok,
                            detail="解をもとの方程式に代入すると、すべての式が成り立つ" if ok else "代入すると成り立たない式がある"))
        if not free:
            rec.add("簡約化した行列から解を読む", before=R, value=sol_txt)
            structured["solution"] = {"type": "unique", "particular": [fmt(x) for x in particular], "basis": []}
            res = CalcResult(operation="solve", answer=sol_txt,
                             answer_latex=r",\ ".join(f"{v} = {sp.latex(s)}" for v, s in zip(names, sol)),
                             steps=rec.steps, checks=checks, structured=structured)
        else:
            free_txt = "、".join(f"{names[f]} = {t}" for f, t in zip(free, pnames))
            any_txt = "、".join(pnames)
            rec.add(f"自由に選べる未知数を {free_txt} とおき、残りを表す", before=R, value=sol_txt)
            structured["solution"] = {
                "type": "infinite", "particular": [fmt(x) for x in particular],
                "basis": [[fmt(x) for x in v] for v in basis], "params": pnames,
                "expressions": {v: fmt(s) for v, s in zip(names, sol)},
            }
            res = CalcResult(
                operation="solve", special_case="infinite_solutions",
                answer=f"解は無数にあります：{sol_txt}（{any_txt} は任意の数）",
                answer_latex=r",\ ".join(f"{v} = {sp.latex(s)}" for v, s in zip(names, sol))
                + rf"\quad ({','.join(pnames)}\ \text{{は任意}})",
                steps=rec.steps, checks=checks, structured=structured,
            )
    if rec.assumptions:
        _attach_cases(res, rec.assumptions, lambda subs: _classify(
            [[simp(x.subs(subs)) for x in r] for r in A], [simp(x.subs(subs)) for x in b]),
            lambda c: {"none": "解なし", "unique": "解は1つ", "infinite": "解は無数"}[c["type"]])
    return res


def _lin_text(expr, params) -> str:
    """定数 → t → s の順に書く（教科書の書き方：x = 1 − 2t − 3s）。"""
    expr = sp.expand(expr)
    const = simp(expr.subs({t: 0 for t in params}))
    parts = [] if const == 0 else [disp(const)]
    for t in params:
        c = simp(sp.diff(expr, t))
        if c == 0:
            continue
        neg = c.could_extract_minus_sign()
        mag = simp(-c) if neg else c
        body = f"{'' if mag == 1 else paren(mag)}{t}"
        if not parts:
            parts.append(("−" if neg else "") + body)
        else:
            parts.append(("− " if neg else "+ ") + body)
    return " ".join(parts) if parts else "0"


def _attach_cases(res: CalcResult, assumptions, numeric, describe):
    cases = _symbolic_cases(assumptions, numeric)
    res.structured["generic"] = True
    res.structured["assumptions"] = [f"{fmt(a)} != 0" for a in assumptions]
    res.structured["cases"] = {f"{s} = {fmt(v)}": c for s, v, c in cases}
    txt = f"（文字を含むので、{_assume_text(assumptions)} の場合の結果です。"
    if cases:
        txt += "ただし " + "、".join(f"{s} = {disp(v)} のときは{describe(c)}" for s, v, c in cases) + "。"
    res.answer += txt + "）"


# ---------------------------------------------------------------------------
# rank・rref
# ---------------------------------------------------------------------------

def _mark_echelon(steps) -> None:
    """階段形になった最初の段に答えの印（階数は 0 でない行を数えるだけなので、階段形が見えたら答えが見える。最後の
    「0 でない行を数える」段だけを伏せて、ヒントで階段形まで見せていた：2026-12-21 の手元の確認）。"""
    for st in steps:
        rows = st.after
        if not rows:
            continue
        lead, ok, zero_seen = -1, True, False
        for r in rows:
            nz = [j for j, c in enumerate(r) if c != "0"]
            if not nz:
                zero_seen = True
                continue
            if zero_seen or nz[0] <= lead:
                ok = False
                break
            lead = nz[0]
        if ok:
            st.answer = True
            return


def _op_rank(p: ExtractedProblem, rref: bool = False) -> CalcResult:
    name, A = _need_main(p)
    rec = Recorder()
    n, m = _shape(A)
    R, piv = gauss_jordan(A, m, rec)
    r = nonzero_rows(R)
    checks = []
    if rref:
        if not rec.steps:
            rec.add("すでに簡約化された形", before=A, after=R)
        res = CalcResult(operation="rref", answer=f"掃き出した結果：{disp_mat(R)}（rank = {r}）",
                         answer_latex=latex_mat(R), steps=rec.steps,
                         structured={"rref": str_mat(R), "pivots": [c + 1 for c in piv], "rank": r})
        if not rec.assumptions:
            Rs, _ = sp.Matrix(A).rref()
            ok = _mat_eq(Rs, R)
            checks.append(Check(method="sympy_rref", ok=ok, detail="Matrix.rref() と一致" if ok else "Matrix.rref() と不一致"))
    else:
        _mark_echelon(rec.steps)
        rec.add("0でない行の数を数える", before=R, value=str(r), ops=[f"0でない行は {r} 行"], answer=True)
        res = CalcResult(operation="rank", answer=f"rank {name} = {r}", answer_latex=rf"\operatorname{{rank}} {name} = {r}",
                         steps=rec.steps, structured={"rank": r})
    if not rec.assumptions:
        r2 = sp.Matrix(A).rank()
        checks.append(Check(method="sympy_rank", ok=r2 == r, detail=f"Matrix.rank() = {r2}"))
    res.checks = checks
    if rec.assumptions:
        _attach_cases(res, rec.assumptions,
                      lambda subs: int(sp.Matrix([[simp(x.subs(subs)) for x in row] for row in A]).rank()),
                      lambda c: f" rank = {c}")
    return res


# ---------------------------------------------------------------------------
# 固有値・固有ベクトル・対角化
# ---------------------------------------------------------------------------

def _eigen_core(A, rec: Recorder, name: str = "A"):
    n = len(A)
    AL = [[simp(A[i][j] - (LAM if i == j else 0)) for j in range(n)] for i in range(n)]
    rec.add(f"{name} − λE をつくる", before=A, after=AL)
    pol = sp.expand(sp.Matrix(AL).det(method="berkowitz"))
    if n == 2:
        ops = [f"{paren(AL[0][0])}{paren(AL[1][1])} − {paren(AL[0][1])}×{paren(AL[1][0])} = {disp(pol)}"]
    elif n == 3:
        ops = [f"サラスの方法（または余因子展開）で展開すると {disp(pol)}"]
    else:
        ops = [f"展開すると {disp(pol)}"]
    rec.add(f"固有多項式 |{name} − λE| を計算する", ops, value=fmt(pol), latex=sp.latex(pol))

    _, factors = sp.factor_list(pol)
    exact: Counter = Counter()
    numeric: list = []          # (近似値の文字列, 重複度, complex)
    has_complex = has_irr = False
    for f, mult in factors:
        d = sp.degree(f, LAM)
        if d == 1:
            exact[simp(sp.solve(f, LAM)[0])] += mult
        elif d == 2:
            for r in sp.roots(sp.Poly(f, LAM)):
                r = simp(r)
                exact[r] += mult
                if r.is_real is False or simp(sp.im(r)) != 0:
                    has_complex = True
                else:
                    has_irr = True
        else:
            for r in sp.Poly(f, LAM).nroots(n=15):
                c = abs(complex(r).imag) > 1e-12
                has_complex |= c
                has_irr |= not c
                numeric.append((r, mult, c))
    special = "complex_eigen" if has_complex else ("not_factorable" if has_irr else "none")
    roots = sorted(exact, key=_sort_key)
    if special == "complex_eigen" and not numeric:
        # 複素数の範囲で1次式の積に（λ² + 1 = (λ − i)(λ + i)）
        factored = sp.LC(sp.Poly(pol, LAM)) * sp.Mul(*[(LAM - r) ** exact[r] for r in roots])
    else:
        factored = sp.factor(pol)
    vals_txt = ", ".join([*(disp(r) for r in roots), *(f"{_approx(r)}（近似）" for r, _, _ in numeric)])
    if special == "not_factorable":
        lab = "固有方程式 |A − λE| = 0 を解く（有理数の範囲では 1 次式の積に分解できない）"
        ops = [f"{disp(pol)} = 0", f"λ = {vals_txt}"]
    else:
        lab = "因数分解して固有値を求める"
        ops = [f"{disp(factored)} = 0", f"λ = {vals_txt}"]
    # 固有値は答え（の一部）：固有値・対角化（D）・ジョルダン標準形（J）。ヒントはこの段の手前で止める（2026-12-21：
    # ヒントを最後まで押すと固有値・固有ベクトル・P まで見えていた。ヒントの漏れの洗い出し）
    rec.add(lab, ops, value=fmt(factored), latex=sp.latex(factored), answer=True)

    entries = []
    for r in roots:
        M0 = [[simp(A[i][j] - (r if i == j else 0)) for j in range(n)] for i in range(n)]
        sub = Recorder()
        R, piv = gauss_jordan(M0, n, sub)
        basis, _ = nullspace_from_rref(R, piv, n)
        basis = [simplest_vector(v) for v in basis]
        if len(basis) == 1:
            vtxt = f"x = t{disp_vec(basis[0])}（t ≠ 0）"
        else:
            ps = param_names(len(basis))
            vtxt = "x = " + " + ".join(f"{t}{disp_vec(v)}" for t, v in zip(ps, basis)) + f"（{', '.join(ps)} は同時に0でない）"
        # 変形後の行列だけでは固有ベクトルの読み取り方が分からない（比較 4 回目の指摘）：式と読み取った結果も段に残す
        eqs = _rref_equations(R, n)
        read = ([f"式にすると {'、'.join(eqs)}"] if eqs else []) + [f"よって {vtxt}"]
        rec.add(f"λ = {disp(r)} のとき ({_a_minus(r, name)})x = 0 を解く",
                [op for st in sub.steps for op in st.ops] + read, before=M0, after=R, value=vtxt)
        entries.append({"value": r, "mult": int(exact[r]), "basis": basis})
    return {"poly": pol, "factored": factored, "entries": entries, "numeric": numeric, "special": special}


def _rref_equations(R, n: int) -> list[str]:
    """簡約化した行列の 0 でない行を、x₁, x₂, … の式にする（右辺は 0）。"""
    sub = "₁₂₃₄₅₆₇₈₉"
    names = [f"x{sub[j]}" if j < 9 else f"x{j + 1}" for j in range(n)]
    out = []
    for row in R:
        terms = []
        for j, c in enumerate(row[:n]):
            c = simp(c)
            if is_zero(c):
                continue
            # 符号は could_extract_minus_sign で決める（複素数の係数が「x₁ + (−i)x₂」になっていた：2026-12-21 の洗い出し）
            neg = c.could_extract_minus_sign()
            a = -c if neg else c
            mag = "" if a == 1 else paren(a)
            sign = "−" if neg else "+"
            terms.append((sign, f"{mag}{names[j]}"))
        if terms:
            first = ("−" if terms[0][0] == "−" else "") + terms[0][1]
            out.append(first + "".join(f" {sg} {t}" for sg, t in terms[1:]) + " = 0")
    return out


def _eigen_structured(core) -> dict:
    s = {"char_poly": fmt(core["poly"]),
         "eigenvalues": {fmt(e["value"]): e["mult"] for e in core["entries"]},
         "eigenvectors": {fmt(e["value"]): [[fmt(x) for x in v] for v in e["basis"]] for e in core["entries"]},
         "geometric": {fmt(e["value"]): len(e["basis"]) for e in core["entries"]}}
    approx = {fmt(e["value"]): _approx(e["value"]) for e in core["entries"]
              if not (simp(sp.re(e["value"])).is_Rational and simp(sp.im(e["value"])).is_Rational)}
    for r, mult, _ in core["numeric"]:
        key = _approx(r)
        s["eigenvalues"][key] = s["eigenvalues"].get(key, 0) + mult
        approx[key] = key
    if approx:
        s["approx"] = approx
    return s


def _eigen_checks(A, core) -> list[Check]:
    out = []
    MA = sp.Matrix(A)
    for e in core["entries"]:
        for v in e["basis"]:
            ok = _mat_eq(MA * sp.Matrix(v), e["value"] * sp.Matrix(v))
            # 学生が自分で確かめられる形（A をかけると λ 倍になる）にする
            Av = [simp(x) for x in (MA * sp.Matrix(v))]
            out.append(Check(method="Ax=λx", ok=ok,
                             detail=f"A{disp_vec(v)} = {disp_vec(Av)} = {paren(e['value'])} × {disp_vec(v)} が成り立つ"))
    return out


def _value_txt(e) -> str:
    v = e["value"]
    t = disp(v)
    if not v.is_Rational and not (simp(sp.im(v)) != 0 and simp(sp.re(v)).is_Rational and simp(sp.im(v)).is_Rational):
        t += f" ≈ {_approx(v)}"
    if e["mult"] > 1:
        t += f"（重複度 {e['mult']}）"
    return t


def _op_eigen(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    if _shape(A)[0] != _shape(A)[1]:
        return _not_square(name, A, "固有値")
    rec = Recorder()
    core = _eigen_core(A, rec, name)
    parts = []
    for e in core["entries"]:
        vs = " と ".join(disp_vec(v) for v in e["basis"])
        parts.append(f"λ = {_value_txt(e)} のとき固有ベクトルは {vs} の0でない定数倍" if len(e["basis"]) == 1
                     else f"λ = {_value_txt(e)} のとき固有ベクトルは {vs} の1次結合（零ベクトルを除く）")
    head = ""
    if core["special"] == "complex_eigen":
        head = "実数でない（複素数の）固有値を含みます（付録C）。"
    if core["special"] == "not_factorable" or core["numeric"]:
        head += "固有多項式は有理数の範囲では 1 次式の積に分解できません。"
    if core["numeric"]:
        head += "固有値の一部は数値近似で、固有ベクトルは省略します（教科書の範囲ではこの形は出ません）。"
    vals = ", ".join([*(disp(e["value"]) for e in core["entries"]), *(f"{_approx(r)}（近似）" for r, _, _ in core["numeric"])])
    latex_vals = r",\ ".join(sp.latex(e["value"]) for e in core["entries"])
    return CalcResult(
        operation="eigen", special_case=core["special"],
        answer=f"{head}固有値 λ = {vals}。" + "".join(f"{x}。" for x in parts),
        answer_latex=rf"\lambda = {latex_vals}" if latex_vals else "",
        steps=rec.steps, checks=_eigen_checks(A, core), structured=_eigen_structured(core),
    )


def _op_diagonalize(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    n, m = _shape(A)
    if n != m:
        return _not_square(name, A, "対角化")
    rec = Recorder()
    core = _eigen_core(A, rec, name)
    st = _eigen_structured(core)
    if core["numeric"]:
        distinct = len(core["numeric"]) + len(core["entries"]) == n
        ans = ("固有多項式が有理数の範囲で因数分解できないので、固有値は数値近似です"
               f"（λ ≈ {', '.join(_approx(r) for r, _, _ in core['numeric'])}）。"
               + ("固有値がすべて異なるので対角化できますが、P は省略します。" if distinct else ""))
        st["diagonalizable"] = True if distinct else None
        return CalcResult(operation="diagonalize", special_case="not_factorable", answer=ans,
                          steps=rec.steps, checks=_eigen_checks(A, core), structured=st)
    geo_total = sum(len(e["basis"]) for e in core["entries"])
    if geo_total < n:
        bad = [e for e in core["entries"] if len(e["basis"]) < e["mult"]]
        why = "、".join(f"固有値 {disp(e['value'])}（重複度 {e['mult']}）の固有空間の次元は {len(e['basis'])}" for e in bad)
        rec.add("固有空間の次元と重複度を比べる",
                [f"λ = {disp(e['value'])}：重複度 {e['mult']}、固有空間の次元 {len(e['basis'])}" for e in core["entries"]],
                value=f"1次独立な固有ベクトルは {geo_total} 本（{n} 本必要）")
        st.update({"diagonalizable": False,
                   "algebraic": {fmt(e["value"]): e["mult"] for e in core["entries"]}})
        return CalcResult(
            operation="diagonalize", special_case="not_diagonalizable",
            answer=f"{why}で、重複度より小さいので、1次独立な固有ベクトルが {n} 本そろいません。よって {name} は対角化できません。",
            answer_latex=r"\text{対角化できない}",
            steps=rec.steps, checks=_eigen_checks(A, core), structured=st,
        )
    cols = [(e["value"], v) for e in core["entries"] for v in e["basis"]]
    P = [[cols[j][1][i] for j in range(n)] for i in range(n)]
    D = [[cols[i][0] if i == j else sp.Integer(0) for j in range(n)] for i in range(n)]
    rec.add("固有ベクトルを固有値の小さい順に並べて P をつくる", after=P,
            ops=[f"{j + 1}列目：λ = {disp(c[0])} の固有ベクトル {disp_vec(c[1])}" for j, c in enumerate(cols)])
    Pinv = sp.Matrix(P).inv()
    rec.add("P⁻¹AP = D（対角成分は固有値）", after=D,
            ops=["D = " + disp_mat(D)])
    ok = _mat_eq(Pinv * sp.Matrix(A) * sp.Matrix(P), D)
    st.update({"diagonalizable": True, "P": str_mat(P), "D": str_mat(D), "P_inv": str_mat(Pinv.tolist())})
    if core["special"] == "complex_eigen":
        head = "固有値が複素数なので実数の範囲では対角化できませんが、複素数の範囲では次のように対角化できます。"
    elif len(core["entries"]) == n:  # 「対角化できる？」に、可否と理由を先に答える（比較 4 回目の指摘）
        head = "固有値がすべて異なるので対角化できます。"
    else:
        head = f"1次独立な固有ベクトルが {n} 本そろうので対角化できます。"
    return CalcResult(
        operation="diagonalize", special_case=core["special"],
        # P を [(行), (行)] と書くと列が固有ベクトルだと分からない（比較 5 回目）。列として言う
        answer=(f"{head}固有ベクトル {'、'.join(disp_vec(c[1]) for c in cols)} を列に並べた行列を P とすると、"
                f"P⁻¹{name}P は対角成分が {', '.join(disp(c[0]) for c in cols)} の対角行列 D になります。"),
        answer_latex=rf"P = {latex_mat(P)},\quad P^{{-1}}{name}P = {latex_mat(D)}",
        steps=rec.steps,
        checks=[*_eigen_checks(A, core), Check(method="P^{-1}AP=D", ok=ok, detail="P⁻¹AP を計算すると D に一致" if ok else "一致しない")],
        structured=st,
    )


# ---------------------------------------------------------------------------
# 累乗・積・転置
# ---------------------------------------------------------------------------

def latex_free_mat(M) -> str:
    """行列を「行ごと」と分かる形で文に書く（[(1, 1), (−1, 0)] は列が固有ベクトルだと誤解された）。"""
    return "（" + " ／ ".join(" ".join(disp(x) for x in row) for row in M) + "）（行ごと）"


def _op_power(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    n, m = _shape(A)
    if n != m:
        return _not_square(name, A, "累乗")
    raw = p.params.get("n")
    if raw is None:
        raise _Stop("unsupported", "何乗するか（n）がありません。", {"error": "missing_object"})
    try:
        k = parse_entry(raw)
    except ValueError:
        raise _Stop("unsupported", f"n = {raw} を読めません。", {"error": "schema"}) from None
    MA = sp.Matrix(A)
    rec = Recorder()
    if is_symbolic(k):
        nsym = list(k.free_symbols)[0]
        P, D = MA.diagonalize() if MA.is_diagonalizable() else (None, None)
        if P is None or any(not x.is_Rational for x in D.diagonal()):
            raise _Stop("unsupported", f"{name}ⁿ の一般形は、有理数の固有値で対角化できる行列だけ求めます。", {"error": "symbolic_n"})
        order = sorted(range(n), key=lambda i: D[i, i])
        P = sp.Matrix.hstack(*[P[:, i] for i in order])
        P = sp.Matrix.hstack(*[sp.Matrix(simplest_vector(list(P[:, j]))) for j in range(n)])
        D = sp.diag(*[D[i, i] for i in order])
        Dn = sp.diag(*[D[i, i] ** k for i in range(n)])
        res = (P * Dn * P.inv()).applyfunc(lambda x: sp.factor(sp.expand(x)))
        rec.add("対角化する：P⁻¹AP = D（P は固有ベクトルを列に並べた行列）", after=D.tolist(), ops=[f"P = {latex_free_mat(P.tolist())}"])
        rec.add(f"Dⁿ は対角成分を {disp(k)} 乗する", after=Dn.tolist())
        rec.add(f"{name}ⁿ = P Dⁿ P⁻¹ を計算する", after=res.tolist(), ops=[f"P⁻¹ = {disp_mat(P.inv().tolist())}"])
        ok = all(_mat_eq(res.subs(nsym, j), MA ** j) for j in (1, 2, 3))
        return CalcResult(operation="power", answer=f"{name}^{disp(k)} = {disp_mat(res.tolist())}",
                          answer_latex=rf"{name}^{{{sp.latex(k)}}} = {latex_mat(res.tolist())}",
                          steps=rec.steps, checks=[Check(method="direct_small_n", ok=ok, detail="n = 1, 2, 3 で直接計算と一致")],
                          structured={"power": str_mat(res.tolist()), "n": fmt(k), "method": "diagonalize"})
    if not k.is_Integer:
        raise _Stop("unsupported", f"n = {raw} は整数ではないので、{name}ⁿ は求めません。", {"error": "schema"})
    k = int(k)
    base = MA
    if k < 0:
        if MA.det() == 0:
            return CalcResult(operation="power", special_case="no_inverse",
                              answer=f"|{name}| = 0 で逆行列がないので、{name}^{k} は定義されません。",
                              structured={"power": None, "det": "0"})
        base = MA.inv()
        rec.add(f"{name}⁻¹ を求める", before=A, after=base.tolist())
    e = abs(k)
    if e == 0:
        res = sp.eye(n)
        rec.add(f"{name}⁰ = E", after=res.tolist())
    elif e <= 5:
        # 負の累乗は A⁻¹ を掛けていく。見出しも (A⁻¹)^j にする（A⁻² の計算に「A^2 = A^1A」と書いていた：
        # 2026-12-21 の定型文の洗い出し）
        bn = f"({name}⁻¹)" if k < 0 else name
        cur = base
        for j in range(2, e + 1):
            prev = cur
            cur = prev * base
            pn = bn if j == 2 else f"{bn}^{j - 1}"
            rec.add(f"{bn}^{j} = {pn}{bn} を計算する", before=prev.tolist(), after=cur.tolist())
        res = cur
        if e == 1 and k > 0:
            rec.add(f"{name}¹ = {name}", after=res.tolist())
    else:
        res = base ** e
        rec.add(f"{name}^{k} を計算する（大きい n は対角化 P Dⁿ P⁻¹ で求めるのが教科書の方法）", before=base.tolist(), after=res.tolist())
    ok = _mat_eq(res, MA ** k)
    return CalcResult(operation="power", answer=f"{name}^{k} = {disp_mat(res.tolist())}",
                      answer_latex=rf"{name}^{{{k}}} = {latex_mat(res.tolist())}",
                      steps=rec.steps, checks=[Check(method="recompute", ok=ok, detail="sympy の A**n と一致")],
                      structured={"power": str_mat(res.tolist()), "n": str(k)})


def _tex_term(x) -> str:
    t = sp.latex(parse_entry(str(x)))
    return f"\\left({t}\\right)" if (t.startswith("-") or "frac" in t or "+" in t or " - " in t) else t


def _prod_detail_tex(A, B, nA: str, nB: str, limit: int = 36) -> list[dict]:
    """積 AB の成分ごとの式（画面の「細かく見る」）。(i, j) 成分 = A の i 行目と B の j 列目の、同じ順番の数どうしを掛けて足す。"""
    if len(A) * len(B[0]) > limit:
        return []
    out = []
    for i in range(len(A)):
        for j in range(len(B[0])):
            row = "(" + ",\\ ".join(sp.latex(parse_entry(str(x))) for x in A[i]) + ")"
            col = "(" + ",\\ ".join(sp.latex(parse_entry(str(B[k][j]))) for k in range(len(B))) + ")"
            expr = " + ".join(f"{_tex_term(A[i][k])} \\times {_tex_term(B[k][j])}" for k in range(len(B)))
            val = simp(sum(parse_entry(str(A[i][k])) * parse_entry(str(B[k][j])) for k in range(len(B))))
            where = f"{i + 1} 番目の成分" if len(B[0]) == 1 else f"({i + 1}, {j + 1}) 成分"
            right = f"{nB} ${col}$" if len(B[0]) == 1 else f"{nB} の {j + 1} 列目 ${col}$"
            out.append({"text": f"{where}：{nA} の {i + 1} 行目 ${row}$ と {right} の、同じ順番の数どうしを掛けて足す",
                        "expr": expr, "value": sp.latex(val)})
    return out


def _op_product(p: ExtractedProblem) -> CalcResult:
    nA, A = _need_main(p)
    sm = second_matrix(p)
    if sm is None and p.vectors:
        # 行列とベクトルの積（1次変換で点がどこに移るか）。ベクトルは列ベクトルとして掛ける
        vname, v = next(iter(p.vectors.items()))
        if len(v) == _shape(A)[1]:
            return _op_matvec(nA, A, vname, v)
    if sm is None:
        raise _Stop("unsupported", "積を求める2つ目の行列がありません。", {"error": "missing_object"})
    nB, B = sm[0], _parse_matrix(sm[1], sm[0])
    (r1, c1), (r2, c2) = _shape(A), _shape(B)
    if c1 != r2:
        raise _Stop("unsupported", f"{nA} の列数 {c1} と {nB} の行数 {r2} が等しくないので、積 {nA}{nB} は定義されません。",
                    {"error": "size_mismatch", "defined": False})
    C = (sp.Matrix(A) * sp.Matrix(B)).applyfunc(simp).tolist()
    rec = Recorder()
    # 1 段にまとめ、成分ごとの式は小さな段に持たせる。前は 1 段目に (1,1) 成分の値を書いていて、ヒントで答えの成分が
    # 見えた（1×1 の積では答えそのもの：2026-12-21 astra6.3 のレビュー）
    rec.add(f"{nA}{nB} を計算する（i 行目 × j 列目）", before=A, after=C, detail=_prod_detail_tex(A, B, nA, nB))
    ok = _mat_eq(C, sp.Matrix(A) * sp.Matrix(B))
    return CalcResult(operation="product", answer=f"{nA}{nB} = {disp_mat(C)}",
                      answer_latex=rf"{nA}{nB} = {latex_mat(C)}", steps=rec.steps,
                      checks=[Check(method="recompute", ok=ok, detail="sympy の積と一致")],
                      structured={"product": str_mat(C), "shape": [r1, c2]})


def _op_matvec(nA: str, A, vname: str, v) -> CalcResult:
    x = [parse_entry(str(c)) for c in v]
    y = [simp(sum(parse_entry(str(A[i][k])) * x[k] for k in range(len(x)))) for i in range(len(A))]
    rec = Recorder()
    # 1 段にまとめる（成分ごとの段にすると、ヒントの 1 段目で答えの成分が見えた。_op_product と同じ）
    rec.add(f"{nA}{disp_vec(x)} を計算する（i 行目 × ベクトル）", before=A, after=[[c] for c in y],
            detail=_prod_detail_tex(A, [[c] for c in x], nA, "ベクトル"))
    ok = _mat_eq([[c] for c in y], sp.Matrix(A) * sp.Matrix([[c] for c in x]))
    vec = disp_vec(x)
    return CalcResult(operation="product", answer=f"{nA}{vec} = {disp_vec(y)}（点 {vec} は点 {disp_vec(y)} に移ります）",
                      answer_latex=rf"{nA}{latex_mat([[c] for c in x])} = {latex_mat([[c] for c in y])}", steps=rec.steps,
                      checks=[Check(method="recompute", ok=ok, detail="sympy の積と一致")],
                      structured={"product": [[fmt(c)] for c in y], "shape": [len(A), 1], "vector": vname, "method": "matvec"})


def _op_transpose(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    T = [list(r) for r in zip(*A)]
    rec = Recorder()
    rec.add("行と列を入れかえる（(i,j) 成分を (j,i) 成分に）", before=A, after=T)
    ok = _mat_eq(T, sp.Matrix(A).T)
    return CalcResult(operation="transpose", answer=f"ᵗ{name} = {disp_mat(T)}",
                      answer_latex=rf"{{}}^t\!{name} = {latex_mat(T)}", steps=rec.steps,
                      checks=[Check(method="recompute", ok=ok, detail="Matrix.T と一致")],
                      structured={"transpose": str_mat(T)})


# ---------------------------------------------------------------------------
# 1次独立・内積・外積・大きさ
# ---------------------------------------------------------------------------

def _op_independence(p: ExtractedProblem) -> CalcResult:
    vs = independence_vectors(p)
    if not vs:
        raise _Stop("unsupported", "調べるベクトルがありません。", {"error": "missing_object"})
    names = [k for k, _ in vs]
    V = [_parse_vector(v, k) for k, v in vs]
    if len({len(v) for v in V}) != 1:
        raise _Stop("unsupported", "ベクトルの成分の個数がそろっていません。", {"error": "size_mismatch"})
    k, dim = len(V), len(V[0])
    M = [[V[j][i] for j in range(k)] for i in range(dim)]
    rec = Recorder()
    rec.add(f"{', '.join(names)} を列に並べた行列をつくる", after=M)
    R, piv = gauss_jordan(M, k, rec)
    r = nonzero_rows(R)
    _mark_echelon(rec.steps[1:])  # 1 段目は並べただけの行列（もとから階段形でも、それは問題そのもの）
    rec.add("0でない行の数（rank）とベクトルの個数を比べる", before=R, value=str(r),
            ops=[f"rank = {r}、ベクトルは {k} 個"])
    structured = {"independent": r == k, "rank": r, "count": k}
    checks = [Check(method="sympy_rank", ok=sp.Matrix(M).rank() == r, detail=f"Matrix.rank() = {sp.Matrix(M).rank()}")]
    if r == k:
        ans = f"rank = {r} がベクトルの個数 {k} と等しいので、{', '.join(names)} は1次独立です。"
    else:
        basis, _ = nullspace_from_rref(R, piv, k)
        c = simplest_vector(basis[0])
        # 先頭の「+」は、書いた最初の項で決める（a1 の係数が 0 のとき「例えば + 2a2 − a3 = 0」になっていた：
        # 2026-12-21 の定型文の洗い出し）
        nz = [(i, ci) for i, ci in enumerate(c) if ci != 0]
        combo = " ".join(
            (("" if pos == 0 else "+ ") if not ci.could_extract_minus_sign() else "− ")
            + ("" if abs(ci) == 1 else f"{disp(abs(ci))}") + names[i]
            for pos, (i, ci) in enumerate(nz)
        ).strip()
        combo_ok = all(simp(sum(c[j] * V[j][i] for j in range(k))) == 0 for i in range(dim))
        rec.add("0でない組合せを1つ求める（自由な係数を文字でおき、簡単な整数の組を1つ選ぶ）", value=f"{combo} = 0",
                ops=[f"係数 ({', '.join(disp(x) for x in c)})"])
        structured["combination"] = [fmt(x) for x in c]
        checks.append(Check(method="nontrivial_combination", ok=combo_ok, detail=f"{combo} = 0 が成り立つ"))
        ans = f"rank = {r} がベクトルの個数 {k} より小さいので1次従属です。例えば {combo} = 0。"
    return CalcResult(operation="independence", answer=ans, steps=rec.steps, checks=checks, structured=structured)


def _two_vectors(p: ExtractedProblem, what: str):
    vs = vector_list(p)
    if len(vs) < 2:
        raise _Stop("unsupported", f"{what}を求める2つのベクトルがありません。", {"error": "missing_object"})
    (n1, v1), (n2, v2) = vs[0], vs[1]
    a, b = _parse_vector(v1, n1), _parse_vector(v2, n2)
    if len(a) != len(b):
        raise _Stop("unsupported", f"{n1} と {n2} の成分の個数が違うので、{what}は定義されません。", {"error": "size_mismatch"})
    return n1, a, n2, b


def _op_inner(p: ExtractedProblem) -> CalcResult:
    n1, a, n2, b = _two_vectors(p, "内積")
    val = simp(sum(x * y for x, y in zip(a, b)))
    rec = Recorder()
    rec.add("成分どうしを掛けて足す", [" + ".join(f"{paren(x)}×{paren(y)}" for x, y in zip(a, b)) + f" = {disp(val)}"],
            value=fmt(val))
    extra = "（内積が0なので直交しています）" if val == 0 else ""
    return CalcResult(operation="inner", answer=f"{n1}・{n2} = {disp(val)}{extra}",
                      answer_latex=rf"\boldsymbol{{{n1}}}\cdot\boldsymbol{{{n2}}} = {sp.latex(val)}",
                      steps=rec.steps,
                      checks=[Check(method="recompute", ok=simp(sp.Matrix(a).dot(sp.Matrix(b)) - val) == 0, detail="Matrix.dot と一致")],
                      structured={"inner": fmt(val)})


def _op_cross(p: ExtractedProblem) -> CalcResult:
    n1, a, n2, b = _two_vectors(p, "外積")
    if len(a) != 3:
        raise _Stop("unsupported", "外積は3次元のベクトルだけで定義されます。", {"error": "size_mismatch"})
    c = [simp(a[1] * b[2] - a[2] * b[1]), simp(a[2] * b[0] - a[0] * b[2]), simp(a[0] * b[1] - a[1] * b[0])]
    rec = Recorder()
    ops = [f"第1成分 {paren(a[1])}×{paren(b[2])} − {paren(a[2])}×{paren(b[1])} = {disp(c[0])}",
           f"第2成分 {paren(a[2])}×{paren(b[0])} − {paren(a[0])}×{paren(b[2])} = {disp(c[1])}",
           f"第3成分 {paren(a[0])}×{paren(b[1])} − {paren(a[1])}×{paren(b[0])} = {disp(c[2])}"]
    rec.add("成分の式 (a₂b₃ − a₃b₂, a₃b₁ − a₁b₃, a₁b₂ − a₂b₁) で計算する", ops, value=disp_vec(c).replace("−", "-"))
    ok = all(simp(sum(x * y for x, y in zip(v, c))) == 0 for v in (a, b))
    return CalcResult(operation="cross", answer=f"{n1} × {n2} = {disp_vec(c)}",
                      answer_latex=rf"\boldsymbol{{{n1}}}\times\boldsymbol{{{n2}}} = {_vec_latex(c)}",
                      steps=rec.steps,
                      checks=[Check(method="orthogonal", ok=ok, detail="外積は2つのベクトルのどちらとも内積が0")],
                      structured={"cross": [fmt(x) for x in c]})


def _op_norm(p: ExtractedProblem) -> CalcResult:
    vs = vector_list(p)
    if not vs:
        raise _Stop("unsupported", "大きさを求めるベクトルがありません。", {"error": "missing_object"})
    name, v = vs[0]
    a = _parse_vector(v, name)
    sq = simp(sum(x ** 2 for x in a))
    val = sp.sqrt(sq)
    rec = Recorder()
    squares = " + ".join(f"{paren(x)}²" for x in a)
    sq_txt = f"√{paren(sq)}"
    tail = "" if sq_txt == disp(val) else f" = {disp(val)}"
    rec.add("成分の2乗の和の平方根をとる", [f"√({squares}) = {sq_txt}{tail}"], value=fmt(val))
    approx = "" if val.is_Rational else f" ≈ {_approx(val)}"
    return CalcResult(operation="norm", answer=f"|{name}| = {disp(val)}{approx}",
                      answer_latex=rf"|\boldsymbol{{{name}}}| = {sp.latex(val)}", steps=rec.steps,
                      checks=[Check(method="square", ok=simp(val ** 2 - sq) == 0, detail=f"2乗すると {disp(sq)}")],
                      structured={"norm": fmt(val), "norm_squared": fmt(sq), **({"approx": _approx(val)} if approx else {})})


# ---------------------------------------------------------------------------
# LU 分解・シュミットの直交化・ケーリー・ハミルトン・ジョルダン標準形
# ---------------------------------------------------------------------------

LU_MAX = 4                 # LU 分解の手順を出す上限（次数）
CH_MAX = 3                 # ケーリー・ハミルトン
JORDAN_MAX = 3             # ジョルダン標準形
GS_MAX_VECS, GS_MAX_DIM = 3, 4
_POW_SUP = {2: "²", 3: "³", 4: "⁴"}


def _over_limit(op: str, what: str, size_txt: str, limit_txt: str, structured: dict) -> CalcResult:
    return CalcResult(
        operation=op, special_case="too_large",
        answer=f"{size_txt}で大きすぎる（上限は {limit_txt}）ので、{what}の手順は出しません。教科書の範囲ではこの大きさは扱いません。",
        structured=structured,
    )


def _op_lu(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    n, m = _shape(A)
    if n != m:
        return _not_square(name, A, "LU 分解（この計算エンジンでは正方行列だけ扱います）")
    if n > LU_MAX:
        return _over_limit("lu", "LU 分解", f"{name} は {n}×{n} 行列", f"{LU_MAX}×{LU_MAX}", {"shape": [n, n], "limit": LU_MAX})
    rec = Recorder()
    U = [[simp(x) for x in row] for row in A]
    L = [[sp.Integer(1) if i == j else sp.Integer(0) for j in range(n)] for i in range(n)]
    for k in range(n - 1):
        below = [i for i in range(k + 1, n) if not is_zero(U[i][k])]
        if is_zero(U[k][k]):
            if below:
                i0 = below[0]
                rec.add(f"{k + 1}列目：ピボットの ({k + 1},{k + 1}) 成分が0で、その下の ({i0 + 1},{k + 1}) 成分は0でない",
                        [f"({k + 1},{k + 1}) 成分 = 0", f"({i0 + 1},{k + 1}) 成分 = {disp(U[i0][k])}"], before=U, value="0")
                _, _, perm = sp.Matrix(A).LUdecomposition()
                return CalcResult(
                    operation="lu", special_case="needs_pivoting",
                    answer=f"{k + 1}列目を掃き出すとき、ピボットの ({k + 1},{k + 1}) 成分が0で、その下の ({i0 + 1},{k + 1}) 成分が"
                           f"0でないので、行の入れかえ（Ⅲ：{k + 1}行 ↔ {i0 + 1}行）をしないと先へ進めません。"
                           f"行の入れかえなしの LU 分解 {name} = LU はできません"
                           f"（入れかえを表す置換行列 P を使って P{name} = LU の形にすることはできます）。",
                    answer_latex=r"\text{ピボットが0なので行の入れかえが必要（入れかえなしの LU 分解はできない）}",
                    steps=rec.steps,
                    checks=[Check(method="sympy_LU", ok=bool(perm),
                                  detail="Matrix.LUdecomposition() も行の入れかえをする" if perm else "Matrix.LUdecomposition() は入れかえなしで分解した")],
                    structured={"L": None, "U": None, "zero_pivot": [k + 1, k + 1], "swap_with": i0 + 1},
                )
        if not below:
            rec.add(f"{k + 1}列目の {k + 1}行より下の成分はすでに0（倍率は0）", before=U, after=U)
            continue
        before = copy_m(U)
        ops, mults = [], []
        for i in below:
            lk = simp(U[i][k] / U[k][k])
            L[i][k] = lk
            U[i] = [simp(U[i][j] - lk * U[k][j]) for j in range(n)]
            ops.append(add_op_text(i, k, -lk))
            mults.append(f"({i + 1},{k + 1}) 成分 = {disp(lk)}")
        rec.add(f"{k + 1}列目の {positions_text(below, k)} 成分を0にする（Ⅰ）", ops, before, U,
                value="L の " + "、".join(mults))
    rec.add("掃き出した後の上三角行列が U", after=U, answer=True)
    rec.add("倍率を並べて L をつくる",
            ["対角成分は 1、(i,j) 成分（i > j）は j列目を掃き出すときに i行から引いた j行の倍率"], after=L)
    ok = _mat_eq(sp.Matrix(L) * sp.Matrix(U), A)
    checks = [Check(method="LU=A", ok=ok, detail="L と U の積がもとの行列になる" if ok else "LU が A にならない")]
    Ls, Us, perm = sp.Matrix(A).LUdecomposition()
    # 1〜(n−1) 列目のピボットがすべて0でないときだけ LU 分解は一つに決まる（そのときだけ sympy と比べる）
    if not perm and all(not is_zero(U[k][k]) for k in range(n - 1)):
        ok2 = _mat_eq(Ls, L) and _mat_eq(Us, U)
        checks.append(Check(method="sympy_LU", ok=ok2,
                            detail="Matrix.LUdecomposition() と一致" if ok2 else "Matrix.LUdecomposition() と不一致"))
    return CalcResult(
        operation="lu",
        answer=f"{name} = LU、L = {disp_mat(L)}、U = {disp_mat(U)}",
        answer_latex=rf"{name} = LU,\quad L = {latex_mat(L)},\quad U = {latex_mat(U)}",
        steps=rec.steps, checks=checks,
        structured={"L": str_mat(L), "U": str_mat(U)},
    )


def _ip(a, b):
    return simp(sum(x * y for x, y in zip(a, b)))


def _ip_text(na: str, nb: str, a, b) -> str:
    return f"({na}, {nb}) = " + " + ".join(f"{paren(x)}×{paren(y)}" for x, y in zip(a, b)) + f" = {disp(_ip(a, b))}"


def _vec_value(v) -> str:
    return disp_vec(v).replace("−", "-")


def _op_gram_schmidt(p: ExtractedProblem) -> CalcResult:
    vs = independence_vectors(p)
    if len(vs) < 2:
        raise _Stop("unsupported", "直交化するベクトルが2本以上ありません。", {"error": "missing_object"})
    given = [k for k, _ in vs]
    V = [_parse_vector(v, k) for k, v in vs]
    if len({len(v) for v in V}) != 1:
        raise _Stop("unsupported", "ベクトルの成分の個数がそろっていません。", {"error": "size_mismatch"})
    k, dim = len(V), len(V[0])
    if k > GS_MAX_VECS or dim > GS_MAX_DIM:
        return _over_limit("gram_schmidt", "シュミットの直交化", f"{dim}次元のベクトルが {k} 本",
                           f"{GS_MAX_DIM}次元・{GS_MAX_VECS}本", {"count": k, "dim": dim})
    vn = [f"v{i + 1}" for i in range(k)] if all(re.fullmatch(r"a\d+", x) for x in given) else given
    un = [f"u{i + 1}" for i in range(k)]
    normalize = str(p.params.get("normalize", "")).strip().lower() in ("1", "true", "yes")
    rec = Recorder()
    U: list = []
    for i in range(k):
        v = [simp(x) for x in V[i]]
        if i == 0:
            u = v
            rec.add(f"{un[0]} = {vn[0]} とおく", before=[v], after=[u], value=_vec_value(u))
        else:
            ips = [(_ip(v, U[j]), _ip(U[j], U[j])) for j in range(i)]
            ops = []
            for j in range(i):
                ops.append(_ip_text(vn[i], un[j], v, U[j]))
                ops.append(_ip_text(un[j], un[j], U[j], U[j]))
            rec.add(f"{un[i]} をつくるのに使う内積を計算する", ops,
                    value="、".join(f"({vn[i]}, {un[j]}) = {disp(a)}、({un[j]}, {un[j]}) = {disp(b)}" for j, (a, b) in enumerate(ips)))
            coefs = [simp(a / b) for a, b in ips]
            u = [simp(v[t] - sum(c * U[j][t] for j, c in enumerate(coefs))) for t in range(dim)]
            expr = vn[i]
            for j, c in enumerate(coefs):
                if c == 0:
                    continue
                neg = c.could_extract_minus_sign()
                mag = simp(-c) if neg else c
                expr += f" {'+' if neg else '−'} {'' if mag == 1 else paren(mag)}{un[j]}"
            ops = [f"係数 ({vn[i]}, {un[j]})/({un[j]}, {un[j]}) = {disp(c)}" for j, c in enumerate(coefs)]
            ops.append(f"{un[i]} = {expr} = {disp_vec(u)}")
            rec.add(f"{vn[i]} から {'・'.join(un[:i])} の方向の成分を引いて {un[i]} をつくる", ops,
                    before=[v], after=[u], value=_vec_value(u), answer=True)
        if all(is_zero(x) for x in u):
            if i == 0:
                why = f"{vn[0]} が零ベクトルなので、{un[0]} = 0 になります"
            else:
                why = f"{un[i]} が零ベクトルになります。{vn[i]} は {', '.join(vn[:i])} の1次結合（それらが張る空間の中）だからです"
            rM = sp.Matrix(V).rank()
            return CalcResult(
                operation="gram_schmidt", special_case="not_independent",
                answer=f"{why}。{', '.join(vn)} は1次従属なので、シュミットの直交化はここで止まります"
                       f"（零ベクトルは大きさ0で、直交化・正規化に使えません。1次独立なベクトルの組に使う方法です）。",
                answer_latex=rf"\boldsymbol{{{un[i][0]}}}_{{{i + 1}}} = \boldsymbol{{0}}\ \text{{（1次従属）}}",
                steps=rec.steps,
                checks=[Check(method="sympy_rank", ok=rM < k, detail=f"rank = {rM}（ベクトルは {k} 本）")],
                structured={"independent": False, "zero_at": i + 1, "u": [[fmt(x) for x in w] for w in [*U, u]], "rank": int(rM)},
            )
        U.append(u)
    structured: dict = {"independent": True, "u": [[fmt(x) for x in u] for u in U], "normalized": normalize}
    ans = "、".join(f"{un[i]} = {disp_vec(U[i])}" for i in range(k)) + "（互いに直交）"
    latex = r",\ ".join(rf"\boldsymbol{{u}}_{{{i + 1}}} = {_vec_latex(U[i])}" for i in range(k))
    checks = []
    pairs = [(i, j) for i in range(k) for j in range(i + 1, k)]
    orth = all(_ip(U[i], U[j]) == 0 for i, j in pairs)
    checks.append(Check(method="orthogonal", ok=orth,
                        detail="、".join(f"({un[i]}, {un[j]}) = {disp(_ip(U[i], U[j]))}" for i, j in pairs)))
    rv, ru, rb = sp.Matrix(V).rank(), sp.Matrix(U).rank(), sp.Matrix([*V, *U]).rank()
    checks.append(Check(method="span", ok=rv == ru == rb == k,
                        detail=f"rank[{','.join(vn)}] = {rv}、rank[{','.join(un)}] = {ru}、並べると {rb}（同じ空間を張る）"))
    if normalize:
        en = [f"e{i + 1}" for i in range(k)]
        norms = [simp(sp.sqrt(_ip(u, u))) for u in U]
        E = [[simp(x / nu) for x in u] for u, nu in zip(U, norms)]
        ops = []
        for i in range(k):
            ops.append(f"|{un[i]}| = √{paren(_ip(U[i], U[i]))}" + ("" if f"√{paren(_ip(U[i], U[i]))}" == disp(norms[i]) else f" = {disp(norms[i])}"))
            ops.append(f"{en[i]} = {un[i]}/|{un[i]}| = {disp_vec(E[i])}")
        rec.add("それぞれ大きさで割って正規化する（e = u/|u|）", ops, before=U, after=E)
        structured["e"] = [[fmt(x) for x in e] for e in E]
        structured["norms"] = [fmt(x) for x in norms]
        ans += "。正規化すると " + "、".join(f"{en[i]} = {disp_vec(E[i])}" for i in range(k)) + "（正規直交系）"
        latex += r",\quad " + r",\ ".join(rf"\boldsymbol{{e}}_{{{i + 1}}} = {_vec_latex(E[i])}" for i in range(k))
        unit = all(_ip(e, e) == 1 for e in E)
        checks.append(Check(method="unit_length", ok=unit, detail="どの e も大きさ1" if unit else "大きさ1でない e がある"))
    return CalcResult(operation="gram_schmidt", answer=ans, answer_latex=latex, steps=rec.steps, checks=checks,
                      structured=structured)


def _poly_in_matrix(coeffs, name: str) -> tuple[str, str]:
    """[(次数, 係数)]（高い順）→ (「−A³ + 4A² − 3A + 2E」, LaTeX)。"""
    parts, lparts = [], []
    for d, c in coeffs:
        c = simp(c)
        if c == 0:
            continue
        base = "E" if d == 0 else (name if d == 1 else f"{name}{_POW_SUP.get(d, f'^{d}')}")
        lbase = "E" if d == 0 else (name if d == 1 else f"{name}^{{{d}}}")
        neg = c.could_extract_minus_sign()
        mag = simp(-c) if neg else c
        body = f"{'' if mag == 1 else paren(mag)}{base}"
        lbody = f"{'' if mag == 1 else sp.latex(mag)}{lbase}"
        if not parts:
            parts.append(("−" if neg else "") + body)
            lparts.append(("-" if neg else "") + lbody)
        else:
            parts.append(("− " if neg else "+ ") + body)
            lparts.append(("- " if neg else "+ ") + lbody)
    return (" ".join(parts) or "O"), (" ".join(lparts) or "O")


def _op_cayley_hamilton(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    n, m = _shape(A)
    if n != m:
        return _not_square(name, A, "固有多項式（ケーリー・ハミルトンの定理）")
    if n > CH_MAX:
        return _over_limit("cayley_hamilton", "ケーリー・ハミルトンの定理の確かめ", f"{name} は {n}×{n} 行列",
                           f"{CH_MAX}×{CH_MAX}", {"shape": [n, n], "limit": CH_MAX})
    rec = Recorder()
    MA = sp.Matrix(A)
    AL = [[simp(A[i][j] - (LAM if i == j else 0)) for j in range(n)] for i in range(n)]
    rec.add(f"{name} − λE をつくる", before=A, after=AL)
    pol = sp.expand(sp.Matrix(AL).det(method="berkowitz"))
    if n == 1:
        ops = [f"|{name} − λE| = {disp(pol)}"]
    elif n == 2:
        ops = [f"{paren(AL[0][0])}{paren(AL[1][1])} − {paren(AL[0][1])}×{paren(AL[1][0])} = {disp(pol)}"]
    else:
        ops = [f"サラスの方法（または余因子展開）で展開すると {disp(pol)}"]
    rec.add(f"固有多項式 p(λ) = |{name} − λE| を展開する", ops, value=fmt(pol), latex=sp.latex(pol))
    poly = sp.Poly(pol, LAM)
    coeffs = [(d, simp(poly.coeff_monomial(LAM ** d))) for d in range(n, -1, -1)]
    txt, ltxt = _poly_in_matrix(coeffs, name)
    rec.add("λ を A に、定数項 c を cE に置きかえて p(A) をつくる", [f"p({name}) = {txt}"])
    powers = {0: sp.eye(n), 1: MA}
    for d in range(2, n + 1):
        powers[d] = (powers[d - 1] * MA).applyfunc(simp)
        prev = name if d == 2 else f"{name}{_POW_SUP[d - 1]}"
        rec.add(f"{name}{_POW_SUP[d]} = {prev}{name} を計算する", before=powers[d - 1].tolist(), after=powers[d].tolist())
    total = sp.zeros(n, n)
    for d, c in coeffs:
        if c == 0:
            continue
        term = (c * powers[d]).applyfunc(simp)
        total = (total + term).applyfunc(simp)
        t_txt, _ = _poly_in_matrix([(d, c)], name)
        rec.add(f"{t_txt} の項を計算する", [f"{paren(c)} × {'E' if d == 0 else (name if d == 1 else name + _POW_SUP[d])}"],
                after=term.tolist())
    is_o = all(simp(x) == 0 for x in total)
    rec.add("すべての項を足すと零行列 O になる" if is_o else "すべての項を足す",
            [f"p({name}) = {txt} = {'O' if is_o else disp_mat(total.tolist())}"], after=total.tolist())
    cp = MA.charpoly(LAM).as_expr()
    ok_cp = simp(sp.expand((-1) ** n * cp - pol)) == 0
    direct = sp.zeros(n, n)
    for d, c in coeffs:
        direct += c * MA ** d
    ok_zero = is_o and all(simp(x) == 0 for x in direct)
    checks = [
        Check(method="sympy_charpoly", ok=ok_cp,
              detail=f"Matrix.charpoly() は |λE − A| = {disp(sp.expand(cp))}。(−1)^{n} 倍すると |A − λE| に一致"
              if ok_cp else "Matrix.charpoly() と一致しない"),
        Check(method="p(A)=O", ok=ok_zero, detail="sympy の A**k で計算しても p(A) は零行列" if ok_zero else "p(A) が零行列にならない"),
    ]
    return CalcResult(
        operation="cayley_hamilton",
        answer=f"p(λ) = |{name} − λE| = {disp(pol)} なので、p({name}) = {txt} = O となり、"
               "ケーリー・ハミルトンの定理が成り立ちます。",
        answer_latex=rf"p(\lambda) = |{name} - \lambda E| = {sp.latex(pol)},\quad p({name}) = {ltxt} = O",
        steps=rec.steps, checks=checks,
        structured={"char_poly": fmt(pol), "coefficients": [fmt(c) for _, c in coeffs],
                    "powers": [str_mat(powers[d].tolist()) for d in range(2, n + 1)],
                    "p_of_A": str_mat(total.tolist()), "is_zero": bool(ok_zero)},
    )


def _solve_generalized(N, rhs, lam0, rec: Recorder):
    """(A − λE)x = rhs を掃き出して、自由な成分を0とおいた解を1つ返す。"""
    n = len(N)
    aug = [list(N[i]) + [rhs[i]] for i in range(n)]
    sub = Recorder()
    R, piv = gauss_jordan(aug, n, sub)
    for row in R:
        if all(is_zero(x) for x in row[:n]) and not is_zero(row[n]):
            raise RuntimeError("generalized eigenvector equation has no solution")
    w = [sp.Integer(0)] * n
    for r, pc in enumerate(piv):
        w[pc] = simp(R[r][n])
    free = [j for j in range(n) if j not in piv]
    ops = [op for st in sub.steps for op in st.ops]
    if free:
        ops.append("自由な成分（" + "・".join(f"{j + 1}番目" for j in free) + "）は 0 とおく")
    rec.add(f"({_a_minus(lam0)})x = {disp_vec(rhs)} を解いて一般化固有ベクトルを求める", ops,
            before=aug, after=R, value=_vec_value(w))
    return w


def _jordan_blocks(J) -> list[tuple[str, int]]:
    n = J.rows
    out, i = [], 0
    while i < n:
        size = 1
        while i + size < n and J[i + size - 1, i + size] == 1:
            size += 1
        out.append((fmt(simp(J[i, i])), size))
        i += size
    return sorted(out)


def _op_jordan(p: ExtractedProblem) -> CalcResult:
    name, A = _need_main(p)
    n, m = _shape(A)
    if n != m:
        return _not_square(name, A, "ジョルダン標準形")
    if n > JORDAN_MAX:
        return _over_limit("jordan", "ジョルダン標準形", f"{name} は {n}×{n} 行列", f"{JORDAN_MAX}×{JORDAN_MAX}",
                           {"shape": [n, n], "limit": JORDAN_MAX})
    rec = Recorder()
    core = _eigen_core(A, rec, name)
    st = _eigen_structured(core)
    vals = ", ".join([*(disp(e["value"]) for e in core["entries"]), *(f"{_approx(r)}（近似）" for r, _, _ in core["numeric"])])
    if core["special"] == "complex_eigen":
        return CalcResult(operation="jordan", special_case="complex_eigen",
                          answer=f"固有値が複素数（λ = {vals}）になるので、実数の範囲のジョルダン標準形は求めません（教科書の範囲外）。",
                          steps=rec.steps, checks=_eigen_checks(A, core), structured=st)
    if core["numeric"]:
        return CalcResult(operation="jordan", special_case="not_factorable",
                          answer=f"固有多項式が有理数の範囲で因数分解できず、固有値は数値近似（λ ≈ {vals}）なので、"
                                 "厳密な P と J は求めません。",
                          steps=rec.steps, checks=_eigen_checks(A, core), structured=st)
    entries = core["entries"]
    geo_total = sum(len(e["basis"]) for e in entries)
    diag = geo_total == n
    rec.add("重複度と固有空間の次元がすべて等しいので対角化でき、J は対角行列になる" if diag
            else "重複度より固有空間の次元が小さい固有値があるので、一般化固有ベクトルを求める",
            [f"λ = {disp(e['value'])}：重複度 {e['mult']}、固有空間の次元 {len(e['basis'])}" for e in entries],
            value=f"1次独立な固有ベクトルは {geo_total} 本（{n} 本）")
    cols: list = []          # (ベクトル, 説明)
    blocks: list = []        # (固有値, 大きさ)
    for e in entries:
        lam0, mult, basis = e["value"], e["mult"], e["basis"]
        if len(basis) == mult:
            cols += [(v, f"λ = {disp(lam0)} の固有ベクトル") for v in basis]
            blocks += [(lam0, 1)] * mult
            continue
        N = [[simp(A[i][j] - (lam0 if i == j else 0)) for j in range(n)] for i in range(n)]
        if len(basis) == 1:
            chain = [basis[0]]
            for _ in range(mult - 1):
                chain.append(_solve_generalized(N, chain[-1], lam0, rec))
            cols.append((chain[0], f"λ = {disp(lam0)} の固有ベクトル"))
            cols += [(w, f"({_a_minus(lam0)})x = {disp_vec(prev)} の解") for prev, w in zip(chain, chain[1:])]
            blocks.append((lam0, mult))
            continue
        # 重複度 3・固有空間の次元 2（3次）：(A − λE)² = O なので A − λE の列は固有ベクトル。その1本から鎖をつくる
        NM = sp.Matrix(N)
        j0 = next(j for j in range(n) if any(not is_zero(x) for x in NM[:, j]))
        v = simplest_vector(list(NM[:, j0]))
        rec.add(f"λ = {disp(lam0)} の固有ベクトルのうち、({_a_minus(lam0)})x = v が解ける v を選ぶ",
                [f"({_a_minus(lam0)})² = O なので、{_a_minus(lam0)} の列ベクトルは固有ベクトル",
                 f"{j0 + 1}列目から v = {disp_vec(v)}"], before=N, value=_vec_value(v))
        w = _solve_generalized(N, v, lam0, rec)
        other = next(b for b in basis if sp.Matrix([v, w, b]).rank() == 3)
        cols += [(v, f"λ = {disp(lam0)} の固有ベクトル v"), (w, f"({_a_minus(lam0)})x = {disp_vec(v)} の解"),
                 (other, f"λ = {disp(lam0)} の固有ベクトル（v と1次独立なもの）")]
        blocks += [(lam0, 2), (lam0, 1)]
    P = [[cols[j][0][i] for j in range(n)] for i in range(n)]
    J = sp.zeros(n, n)
    pos = 0
    for lam0, size in blocks:
        for t in range(size):
            J[pos + t, pos + t] = lam0
            if t:
                J[pos + t - 1, pos + t] = 1
        pos += size
    Jl = J.tolist()
    rec.add("固有ベクトルを固有値の小さい順に並べて P をつくる" if diag
            else "固有値の小さい順に、固有ベクトルと一般化固有ベクトルを並べて P をつくる", after=P,
            ops=[f"{j + 1}列目：{c[1]} {disp_vec(c[0])}" for j, c in enumerate(cols)])
    block_txt = [f"λ = {disp(lam0)} の{size}次のジョルダン細胞" for lam0, size in blocks if size > 1]
    rec.add("P⁻¹AP = J（ジョルダン標準形）" + ("：対角行列" if diag else ""), after=Jl,
            ops=["J = " + disp_mat(Jl), *block_txt])
    MP = sp.Matrix(P)
    dP = simp(MP.det())
    checks = [*_eigen_checks(A, core),
              Check(method="det_P", ok=dP != 0, detail=f"det P = {disp(dP)}（P は正則）" if dP != 0 else "det P = 0")]
    Pinv = None
    if dP != 0:
        Pinv = MP.inv().applyfunc(simp)
        ok = _mat_eq(Pinv * sp.Matrix(A) * MP, J)
        checks.append(Check(method="P^{-1}AP=J", ok=ok, detail="P⁻¹AP を計算すると J に一致" if ok else "一致しない"))
    try:
        _, Js = sp.Matrix(A).jordan_form()
        ok_s = _jordan_blocks(Js) == _jordan_blocks(J)
        checks.append(Check(method="sympy_jordan_form", ok=ok_s,
                            detail="Matrix.jordan_form() とジョルダン細胞（固有値と大きさ）が一致" if ok_s
                            else "Matrix.jordan_form() とジョルダン細胞が一致しない"))
    except Exception as exc:  # noqa: BLE001 - 検算の失敗だけを記録
        checks.append(Check(method="sympy_jordan_form", ok=False, detail=f"Matrix.jordan_form() が失敗（{type(exc).__name__}）"))
    note = "（対角化できるので J は対角行列）" if diag else "（" + "、".join(block_txt) + "を含む）"
    st.update({"diagonalizable": diag, "P": str_mat(P), "J": str_mat(Jl),
               "P_inv": str_mat(Pinv.tolist()) if Pinv is not None else None,
               "blocks": [{"value": fmt(lam0), "size": int(size)} for lam0, size in blocks]})
    return CalcResult(
        operation="jordan", special_case=core["special"],
        answer=f"P = {disp_mat(P)} とおくと P⁻¹{name}P = J = {disp_mat(Jl)}{note}",
        answer_latex=rf"P = {latex_mat(P)},\quad P^{{-1}}{name}P = J = {latex_mat(Jl)}",
        steps=rec.steps, checks=checks, structured=st,
    )


# ---------------------------------------------------------------------------
# 大きすぎる行列
# ---------------------------------------------------------------------------

def _too_large(p: ExtractedProblem, dims: tuple[int, int], max_size: int) -> CalcResult:
    r, c = dims
    head = f"行列が {r}×{c} で大きすぎる（上限は {max_size}×{max_size}）ので、手順は出しません。教科書の範囲ではこの大きさは扱いません。"
    structured: dict = {"shape": [r, c]}
    extra = ""
    mm = main_matrix(p)
    try:
        A = _parse_matrix(mm[1], mm[0]) if mm else None
    except _Stop:
        A = None
    if A is not None and not any(is_symbolic(x) for row in A for x in row) and max(r, c) <= 12:
        MA = sp.Matrix(A)
        sq = MA.rows == MA.cols
        if p.operation == "det" and sq:
            d = MA.det(method="bareiss")
            extra = f"参考：det = {disp(d)}（sympy で計算。手順は省略）"
            structured["det"] = fmt(d)
        elif p.operation in ("rank", "rref"):
            extra = f"参考：rank = {MA.rank()}（sympy で計算。手順は省略）"
            structured["rank"] = int(MA.rank())
        elif p.operation in ("eigen", "diagonalize") and sq:
            import mpmath
            mpmath.mp.dps = 20
            ev = mpmath.eig(mpmath.matrix([[float(x) for x in row] for row in A]), left=False, right=False)
            vals = sorted((complex(x) for x in ev), key=lambda z: (round(z.real, 10), round(z.imag, 10)))
            txt = [_approx(sp.Float(z.real) + sp.I * sp.Float(z.imag)) for z in vals]
            extra = f"参考（数値近似）：λ ≈ {', '.join(txt)}"
            structured["eigenvalues_approx"] = txt
            structured["approx"] = True
    return CalcResult(operation=p.operation, special_case="too_large", answer=head + extra, structured=structured)


# ---------------------------------------------------------------------------
# 振り分け
# ---------------------------------------------------------------------------

_OPS = {
    "det": _op_det, "inverse": _op_inverse, "solve": _op_solve, "rank": _op_rank,
    "rref": lambda p: _op_rank(p, rref=True), "eigen": _op_eigen, "diagonalize": _op_diagonalize,
    "power": _op_power, "product": _op_product, "transpose": _op_transpose,
    "independence": _op_independence, "inner": _op_inner, "cross": _op_cross, "norm": _op_norm,
    "lu": _op_lu, "gram_schmidt": _op_gram_schmidt, "cayley_hamilton": _op_cayley_hamilton, "jordan": _op_jordan,
}


def _largest_dims(p: ExtractedProblem) -> tuple[int, int]:
    best = (0, 0)
    for M in p.matrices.values():
        d = (len(M), max((len(r) for r in M), default=0))
        if max(d) > max(best):
            best = d
    for v in p.vectors.values():
        if len(v) > max(best):
            best = (len(v), 1)
    return best


def _has_symbols(p: ExtractedProblem) -> bool:
    for M in p.matrices.values():
        for row in M:
            for x in row:
                try:
                    if is_symbolic(parse_entry(x)):
                        return True
                except ValueError:
                    pass
    for v in p.vectors.values():
        for x in v:
            try:
                if is_symbolic(parse_entry(x)):
                    return True
            except ValueError:
                pass
    return False


def _dispatch(p: ExtractedProblem, max_size: int) -> CalcResult:
    op = p.operation
    if op == "unsupported" or op not in _OPS:
        raise _Stop("unsupported", "この操作は計算エンジンでは扱いません（教科書の方針だけ説明します）。")
    dims = _largest_dims(p)
    if max(dims) > max_size:
        return _too_large(p, dims, max_size)
    if op not in SYMBOL_OK and _has_symbols(p):
        raise _Stop("unsupported",
                    f"文字を含む行列の{OP_NAMES[op]}は計算エンジンでは扱いません（文字を使えるのは行列式・rank・連立方程式だけ）。",
                    {"error": "symbolic"})
    res = _OPS[op](p)
    res.operation = op
    return res


# ---------------------------------------------------------------------------
# allowed_values（説明文に出てよい値）
# ---------------------------------------------------------------------------

_NUM_IN_TEXT = re.compile(r"-?\d+(?:\.\d+)?(?:/\d+)?")


_SUPERSCRIPTS = re.compile("[⁰¹²³⁴⁵⁶⁷⁸⁹⁻ᵀ]+")


def _numbers_in(s: str) -> list[str]:
    t = normalize_text(_SUPERSCRIPTS.sub(" ", s.replace("−", "-")))
    t = re.sub(r"\*\*|\^", " ", t)
    out = []
    for m in _NUM_IN_TEXT.finditer(t):
        tok = m.group(0)
        out.append(tok)
        if tok.startswith("-"):
            out.append(tok[1:])
    return out


def _collect_allowed(res: CalcResult) -> list[str]:
    seen: dict[str, None] = {}

    def add(s) -> None:
        if s is None:
            return
        if isinstance(s, bool):
            return
        if isinstance(s, (int, float)):
            s = str(s)
        if not isinstance(s, str) or not s.strip():
            return
        raw = s.strip()
        try:
            seen.setdefault(fmt(parse_entry(raw.replace("−", "-"))), None)
        except ValueError:
            if re.fullmatch(r"[0-9A-Za-zλ\s+\-*/^().√]+", raw):      # λ を含む式（固有多項式など）
                seen.setdefault(raw, None)
        if re.fullmatch(r"-?\d+\.\d+", raw):
            seen.setdefault(raw, None)       # 数値近似はそのままの形も残す
        for tok in _numbers_in(raw):
            seen.setdefault(normalize_value(tok), None)
            if "." in tok:
                seen.setdefault(tok, None)

    def walk(x) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("method", "variables", "params", "error", "type", "defined", "approx_flag"):
                    continue
                add(k) if isinstance(k, str) and k not in ("det", "inverse", "rank") and _NUM_IN_TEXT.search(k) else None
                walk(v)
        elif isinstance(x, (list, tuple)):
            for v in x:
                walk(v)
        else:
            add(x)

    for st in res.steps:
        for M in (st.before, st.after):
            for row in M or []:
                for x in row:
                    add(x)
        add(st.value)
        for op in st.ops:
            for tok in _numbers_in(op):
                add(tok)
    walk(res.structured)
    for tok in _numbers_in(res.answer):
        add(tok)
    return list(seen)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def compute_direct(problem: ExtractedProblem, *, max_size: int = 6) -> CalcResult:
    """今のプロセスで計算する（時間の上限なし）。"""
    t0 = time.perf_counter()
    try:
        res = _dispatch(problem, max_size)
    except _Stop as stop:
        res = CalcResult(operation=problem.operation, special_case=stop.special_case,
                         answer=stop.answer, structured=stop.structured)
    except Exception as exc:  # noqa: BLE001 - 説明文に数を作らせないため、失敗は答えとして返す
        log.exception("calc engine failed")
        res = CalcResult(operation=problem.operation, special_case="unsupported",
                         answer=f"計算エンジンで計算できませんでした（{type(exc).__name__}）。方針だけ説明します。",
                         structured={"error": "internal"})
    res.allowed_values = _collect_allowed(res)
    res.elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return res


def compute(problem: ExtractedProblem, *, timeout_s: float = 3.0, max_size: int = 6) -> CalcResult:
    """別プロセスで計算し、timeout_s 秒を超えたら打ち切って special_case="timeout" を返す。

    FastAPI のスレッドから呼んでよい（signal を使わない）。プロセスは使い回す（_worker.py）。
    """
    from . import _worker

    t0 = time.perf_counter()
    status, payload = _worker.POOL.run(_TASK, {"problem": problem.model_dump(), "max_size": max_size}, timeout_s)
    elapsed = int((time.perf_counter() - t0) * 1000)
    if status == "ok":
        res = CalcResult.model_validate(payload)
        res.elapsed_ms = elapsed
        return res
    if status == "timeout":
        answer = f"この問題は {timeout_s:g} 秒以内に計算が終わらなかったので、手順を全部は出せません。方針だけ説明します。"
    else:
        log.warning("calc worker failed: %s", payload)
        answer = "計算のプロセスが止まったので、手順を出せません。方針だけ説明します。"
    return CalcResult(operation=problem.operation, special_case="timeout", answer=answer,
                      structured={"error": status}, elapsed_ms=elapsed)


# テストで遅い計算に差しかえるための名前（_worker.TASKS のキー）
_TASK = "compute"


def warm_up() -> None:
    """アプリの起動時に呼ぶと、最初の1問の待ち（プロセスの起動と sympy の読み込み）を前倒しできる。"""
    from . import _worker

    _worker.POOL.warm_up()


def shutdown_workers() -> None:
    from . import _worker

    _worker.POOL.shutdown()
