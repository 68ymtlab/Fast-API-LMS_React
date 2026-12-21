"""行基本変形の手順を記録しながら計算する部品（教科書の掃き出し法の順）。

基本変形の記号（この実装の約束。label の末尾に付ける）
- Ⅰ：i行 + k×j行（ある行に別の行の定数倍を加える）
- Ⅱ：i行 × k（ある行を0でない数倍する）
- Ⅲ：i行 ↔ j行（2つの行を入れかえる。行列式は符号が変わる）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import reduce
from math import gcd

import sympy as sp

from ._common import disp, fmt, is_symbolic, paren, str_mat
from .schema import Step


# ---------------------------------------------------------------------------
# 値の簡約と0の判定
# ---------------------------------------------------------------------------

def simp(x):
    x = sp.sympify(x)
    if x.is_Rational:
        return x
    if is_symbolic(x):
        return sp.cancel(sp.together(x))
    # 無理数（√）・複素数：分母を有理化して展開する
    return sp.expand(sp.radsimp(sp.expand(x)))


def zero_status(x) -> str:
    """'zero' / 'nonzero' / 'unknown'（文字を含んで0かどうか決まらない）。"""
    x = simp(x)
    if x == 0:
        return "zero"
    if not is_symbolic(x):
        return "nonzero"
    return "unknown"


def is_zero(x) -> bool:
    return zero_status(x) == "zero"


def copy_m(M):
    return [list(r) for r in M]


# ---------------------------------------------------------------------------
# 手順の記録
# ---------------------------------------------------------------------------

@dataclass
class Recorder:
    steps: list[Step] = field(default_factory=list)
    assumptions: list = field(default_factory=list)   # 0 でないと仮定した式（文字を含むとき）

    def add(self, label: str, ops=None, before=None, after=None, value=None, latex=None, detail=None, answer=False) -> Step:
        st = Step(
            id=f"S{len(self.steps) + 1}",
            label=label,
            ops=list(ops or []),
            before=str_mat(before) if before is not None else None,
            after=str_mat(after) if after is not None else None,
            value=value,
            latex=latex,
            detail=detail or None,
            answer=bool(answer),
        )
        self.steps.append(st)
        return st

    def assume_nonzero(self, x) -> None:
        x = simp(x)
        if all(simp(x - a) != 0 for a in self.assumptions):
            self.assumptions.append(x)


def add_op_text(i: int, r: int, coef) -> str:
    """i行 + coef×r行 を教科書の書き方で（0始まりの添字を受け取る）。"""
    coef = simp(coef)
    neg = coef.could_extract_minus_sign()
    mag = simp(-coef) if neg else coef
    sign = "−" if neg else "+"
    if mag == 1:
        return f"{i + 1}行 {sign} {r + 1}行"
    return f"{i + 1}行 {sign} {paren(mag)}×{r + 1}行"


def scale_op_text(r: int, mult) -> str:
    mult = simp(mult)
    return f"{r + 1}行 × {paren(mult)}"


def positions_text(rows, col) -> str:
    return "・".join(f"({i + 1},{col + 1})" for i in rows)


# ---------------------------------------------------------------------------
# 掃き出し法（簡約化まで）：連立方程式・逆行列・rank・rref・固有ベクトル
# ---------------------------------------------------------------------------

def _choose_pivot(M, r, k, rec: Recorder | None):
    candidates = [(i, zero_status(M[i][k])) for i in range(r, len(M))]
    for i, st in candidates:
        if st == "nonzero":
            return i
    for i, st in candidates:
        if st == "unknown":
            if rec is not None:
                rec.assume_nonzero(M[i][k])
            return i
    return None


def gauss_jordan(M, ncols: int, rec: Recorder | None, *, record: bool = True):
    """(k,k) 成分を1 → k列の他を0 を列ごとに。0 のピボットは下の行と入れかえ（Ⅲ）。

    戻り値：(簡約化した行列, ピボットの列の番号のリスト)
    """
    M = copy_m(M)
    n = len(M)
    r = 0
    pivots: list[int] = []
    rec_on = record and rec is not None
    for k in range(ncols):
        if r >= n:
            break
        p = _choose_pivot(M, r, k, rec)
        if p is None:
            continue
        if p != r:
            before = copy_m(M)
            M[r], M[p] = M[p], M[r]
            if rec_on:
                # 文字を含む成分（k など）は 0 とは限らないので「0なので」と書かない（astra6.3 のレビュー）
                why = ("が0なので" if zero_status(before[r][k]) == "zero"
                       else f"は文字を含むので、0 でないと分かっている {p + 1}行の成分を使うため")
                rec.add(f"({r + 1},{k + 1}) 成分{why} {r + 1}行と{p + 1}行を入れかえる（Ⅲ）",
                        [f"{r + 1}行 ↔ {p + 1}行"], before, M)
        piv = simp(M[r][k])
        if simp(piv - 1) != 0:
            before = copy_m(M)
            M[r] = [simp(x / piv) for x in M[r]]
            if rec_on:
                rec.add(f"({r + 1},{k + 1}) 成分を1にする（Ⅱ）", [scale_op_text(r, 1 / piv)], before, M)
        targets = [i for i in range(n) if i != r and not is_zero(M[i][k])]
        if targets:
            before = copy_m(M)
            ops = []
            for i in targets:
                c = M[i][k]
                M[i] = [simp(M[i][j] - c * M[r][j]) for j in range(len(M[i]))]
                ops.append(add_op_text(i, r, -c))
            if rec_on:
                rec.add(f"{k + 1}列目の {positions_text(targets, k)} 成分を0にする（Ⅰ）", ops, before, M)
        pivots.append(k)
        r += 1
    return M, pivots


def nonzero_rows(M) -> int:
    return sum(1 for row in M if any(not is_zero(x) for x in row))


def nullspace_from_rref(R, pivots, ncols):
    """簡約化した行列から (A x = 0 の) 基底。自由な列ごとに1本（自由な成分=1）。"""
    free = [j for j in range(ncols) if j not in pivots]
    basis = []
    for f in free:
        v = [sp.Integer(0)] * ncols
        v[f] = sp.Integer(1)
        for row_i, pc in enumerate(pivots):
            v[pc] = simp(-R[row_i][f])
        basis.append(v)
    return basis, free


def simplest_vector(v):
    """定数倍して最も簡単な形に：有理数なら整数ベクトル（最大公約数で割る）、最初の0でない成分を正に。"""
    v = [simp(x) for x in v]
    nz = [x for x in v if not is_zero(x)]
    if not nz:
        return v
    if all(x.is_Rational for x in v):
        dens = [int(x.q) for x in v]
        l = reduce(lambda a, b: a * b // gcd(a, b), dens, 1)
        ints = [int(x * l) for x in v]
        g = reduce(gcd, [abs(x) for x in ints if x != 0], 0) or 1
        ints = [x // g for x in ints]
        first = next(x for x in ints if x != 0)
        if first < 0:
            ints = [-x for x in ints]
        return [sp.Integer(x) for x in ints]
    # 無理数・複素数を含む：最初の0でない成分で割って 1 にし、有理数の分母を払う
    first = nz[0]
    w = [simp(x / first) for x in v]
    dens = []
    for x in w:
        re_, im_ = sp.re(x), sp.im(x)
        for part in (re_, im_):
            part = simp(part)
            if part.is_Rational:
                dens.append(int(part.q))
            else:
                num, den = sp.fraction(sp.together(part))
                if den.is_Integer:
                    dens.append(int(den))
    l = reduce(lambda a, b: a * b // gcd(a, b), dens, 1) if dens else 1
    return [simp(x * l) for x in w]


# ---------------------------------------------------------------------------
# 行列式：上三角にする（Ⅰ と Ⅲ だけ）／サラス／余因子展開
# ---------------------------------------------------------------------------

def det_row_reduction(M, rec: Recorder):
    M = copy_m(M)
    n = len(M)
    sign = 1
    swaps = 0
    for k in range(n):
        p = _choose_pivot(M, k, k, rec)
        if p is None:
            continue
        if p != k:
            before = copy_m(M)
            M[k], M[p] = M[p], M[k]
            sign = -sign
            swaps += 1
            why = ("が0なので" if zero_status(before[k][k]) == "zero"
                   else f"は文字を含むので、0 でないと分かっている {p + 1}行の成分を使うため")
            rec.add(f"({k + 1},{k + 1}) 成分{why} {k + 1}行と{p + 1}行を入れかえる（Ⅲ）。行列式の符号が変わる",
                    [f"{k + 1}行 ↔ {p + 1}行"], before, M)
        targets = [i for i in range(k + 1, n) if not is_zero(M[i][k])]
        if targets:
            before = copy_m(M)
            ops = []
            for i in targets:
                c = simp(M[i][k] / M[k][k])
                M[i] = [simp(M[i][j] - c * M[k][j]) for j in range(n)]
                ops.append(add_op_text(i, k, -c))
            rec.add(f"{k + 1}列目の {positions_text(targets, k)} 成分を0にする（Ⅰ）", ops, before, M)
    diag = [M[i][i] for i in range(n)]
    value = simp(sign * reduce(lambda a, b: a * b, diag, sp.Integer(1)))
    prod_txt = " × ".join(paren(d) for d in diag)
    if swaps:
        op = f"(−1)^{swaps} × {prod_txt} = {disp(value)}" if swaps > 1 else f"(−1) × {prod_txt} = {disp(value)}"
        label = f"対角成分を掛ける（入れかえを{swaps}回したので符号を{'そのまま' if sign == 1 else '変える'}）"
    else:
        op = f"{prod_txt} = {disp(value)}"
        label = "対角成分を掛ける"
    rec.add(label, [op], before=M, value=fmt(value), latex=sp.latex(value))
    return value


def det2_text(M):
    a, b = M[0]
    c, d = M[1]
    value = simp(a * d - b * c)
    return value, f"{paren(a)}×{paren(d)} − {paren(b)}×{paren(c)} = {disp(value)}"


def det_sarrus(M, rec: Recorder):
    (a, b, c), (d, e, f), (g, h, i) = M
    plus = [(a, e, i), (b, f, g), (c, d, h)]
    minus = [(c, e, g), (a, f, h), (b, d, i)]
    pv = simp(sum(x * y * z for x, y, z in plus))
    mv = simp(sum(x * y * z for x, y, z in minus))
    t = lambda trip: "×".join(paren(x) for x in trip)  # noqa: E731
    rec.add("サラスの方法：右下がりの3つの積を足す", [" + ".join(t(p) for p in plus) + f" = {disp(pv)}"],
            before=M, value=fmt(pv))
    rec.add("サラスの方法：左下がりの3つの積を足す", [" + ".join(t(m) for m in minus) + f" = {disp(mv)}"],
            value=fmt(mv))
    value = simp(pv - mv)
    rec.add("右下がりの和から左下がりの和を引く", [f"{paren(pv)} − {paren(mv)} = {disp(value)}"],
            value=fmt(value), latex=sp.latex(value))
    return value


def minor(M, i, j):
    return [[M[r][c] for c in range(len(M)) if c != j] for r in range(len(M)) if r != i]


def det_cofactor(M, rec: Recorder | None, *, label_prefix: str = "", best: bool = False):
    """余因子展開。best=True なら 0 がいちばん多い行か列で展開する（「余因子展開で楽に出せる？」に、
    0 の多い列を選ぶことを示さず 1 行目で展開していた：修正に使っていない 60 問）。2×2 の小行列式は ad−bc で書く。"""
    n = len(M)
    line, idx = "row", 0
    if best and n >= 3:
        cand = [(sum(1 for x in M[r] if is_zero(x)), "row", r) for r in range(n)]
        cand += [(sum(1 for r in range(n) if is_zero(M[r][c])), "col", c) for c in range(n)]
        z, line, idx = max(cand, key=lambda t: (t[0], t[1] == "row", -t[2]))
        if z == 0:
            line, idx = "row", 0
    terms, ops = [], []
    for k in range(n):
        r, c = (idx, k) if line == "row" else (k, idx)
        a = M[r][c]
        sgn = (-1) ** (r + c)
        if is_zero(a):
            md, mtxt = sp.Integer(0), "（0 なので計算しない）"
        else:
            Mrc = minor(M, r, c)
            if n == 2:
                md = Mrc[0][0]
                mtxt = disp(md)
            elif n == 3:
                md, mtxt = det2_text(Mrc)
                mtxt = f"({mtxt.split(' = ')[0]})"
            else:
                md = simp(sp.Matrix(Mrc).det(method="bareiss"))
                mtxt = f"(小行列式 {disp(md)})"
        term = simp(sgn * a * md)
        terms.append(term)
        sign_txt = "" if not ops else (" + " if sgn > 0 else " − ")
        lead = "−" if (not ops and sgn < 0) else ""
        ops.append(f"{sign_txt}{lead}{paren(a)}×{mtxt}")
    value = simp(sum(terms))
    if rec is not None:
        where = f"{idx + 1}行目" if line == "row" else f"{idx + 1}列目"
        zeros = sum(1 for k in range(n) if is_zero(M[idx][k] if line == "row" else M[k][idx]))
        why = f"（0 が {zeros} 個あるので計算が少ない）" if best and zeros else ""
        rec.add(f"{label_prefix}{where}で余因子展開する{why}", ["".join(ops) + f" = {disp(value)}"], before=M,
                value=fmt(value), latex=sp.latex(value))
    return value


# ---------------------------------------------------------------------------
# 行列式：教科書の計算法（「行列式の計算法」例題3.2 の解き方）
#   (1) 行の共通因子をくくり出す「k ↶ i行」（定理3.6 (2)）
#   (2) (1,1) 成分を1にする：入れかえ「1行 ↔ i行」（符号が変わる、定理3.6 (3)）か「1行 + j行 × k」（定理3.6 (1)）
#   (3) 1列目の (1,1) 以外を0にする「i行 + 1行 × k」（定理3.6 (1)）
#   (4) |A| = a₁₁ã₁₁ で次数を下げる（定理3.4）。2次になったら ad − bc
# ---------------------------------------------------------------------------

_SMALL_K = (1, -1, 2, -2, 3, -3)


def _row_add_text(i: int, j: int, k) -> str:
    """「i行 + j行 × k」（教科書の書き方。0始まりの添字を受け取る）。"""
    k = simp(k)
    return f"{i + 1}行 + {j + 1}行" if k == 1 else f"{i + 1}行 + {j + 1}行 × {paren(k)}"


def _is_int_row(row) -> bool:
    return all(sp.sympify(x).is_Integer for x in row)


def _pick_one(M):
    """(1,1) 成分を1にする方法を選ぶ（整数のまま進める順）。"""
    m = len(M)
    a11 = simp(M[0][0])
    col = [simp(M[i][0]) for i in range(m)]
    for i in range(1, m):                                   # 先頭が1の行と入れかえる
        if col[i] == 1:
            return ("swap", i)
    if a11 == -1:                                           # −1 をくくり出す
        return ("factor", sp.Integer(-1))
    for k in _SMALL_K:                                      # 1行 + j行 × k で1にする
        for j in range(1, m):
            if not is_zero(col[j]) and simp(a11 + k * col[j]) == 1:
                return ("add", j, sp.Integer(k))
    if not is_zero(a11) and a11.is_Integer and all(simp(c / a11).is_Integer for c in col):
        return ("keep",)                                    # a₁₁ が1列目を割り切る：整数のまま掃き出せる
    for k in _SMALL_K:                                      # ほかの行の先頭を1にしてから入れかえる
        for t in range(1, m):
            for s in range(m):
                if s != t and not is_zero(col[s]) and simp(col[t] + k * col[s]) == 1:
                    return ("add_swap", t, s, sp.Integer(k))
    for i in range(1, m):                                   # 先頭が −1 の行と入れかえる（次に −1 をくくり出す）
        if col[i] == -1:
            return ("swap", i)
    if all(c.is_Integer for c in col):
        nz = [i for i in range(m) if col[i] != 0]
        for i in nz:                                        # 1列目を割り切る成分の行と入れかえる
            if i > 0 and all(col[t] % col[i] == 0 for t in range(m)):
                return ("swap", i)
        # ユークリッドの互除法のように、いちばん小さい成分で別の行の成分を小さくする（整数のまま）
        p = min(nz, key=lambda i: (abs(int(col[i])), i))
        t = next(t for t in range(m) if t != p and col[t] % col[p] != 0)
        k = -sp.Integer(round(int(col[t]) / int(col[p])))
        if k == 0:
            k = sp.Integer(-1 if (col[t] > 0) == (col[p] > 0) else 1)
        return ("reduce", t, p, k)
    if is_zero(a11):                                        # 0 なら絶対値の小さい成分の行と入れかえる
        cands = [i for i in range(1, m) if not is_zero(col[i])]
        return ("swap", min(cands, key=lambda i: (abs(complex(sp.N(col[i]))), i)))
    return ("factor", a11)                                  # 最後の手段：a₁₁ をくくり出す（分数になる）


def det_textbook(M, rec: Recorder | None, name: str = "A"):
    """教科書の計算法で行列式を求める。戻り値：(値, [(それまでの係数, 次数を下げた後の行列), ...])。

    係数 F はくくり出した数・入れかえの符号・a₁₁ の積で、|A| = F × |今の行列| が常に成り立つ。
    """
    def add(*a, **k):
        if rec is not None:
            rec.add(*a, **k)

    cur = [[simp(x) for x in row] for row in M]
    F = sp.Integer(1)
    lowered: list = []
    while True:
        m = len(cur)
        if m <= 2:
            if m == 1:
                d = cur[0][0]
                add("1次の行列式は成分そのもの", before=cur, value=fmt(d))
            else:
                d, txt = det2_text(cur)
                # 前に数を出してあるときも、この値に掛けるだけで答えになるので答えの段（ヒントで 2 次の行列式の値が見えて、
                # 最後の掛け算だけを伏せていた：2026-12-21 の手元の確認）
                add("2次の行列式 ad − bc を計算する", [txt], before=cur, value=fmt(d), latex=sp.latex(d), answer=True)
            value = simp(F * d)
            if F != 1:
                add("前に出した数を掛ける", [f"{paren(F)} × {paren(d)} = {disp(value)}"], value=fmt(value),
                    latex=sp.latex(value))
            return value, lowered
        zr = next((i for i, row in enumerate(cur) if all(is_zero(x) for x in row)), None)
        if zr is not None:
            add(f"{zr + 1}行の成分がすべて0なので、行列式は0", before=cur, value="0")
            return sp.Integer(0), lowered
        # (1) 共通因子をくくり出す
        facs = []
        for i, row in enumerate(cur):
            if _is_int_row(row):
                g = reduce(gcd, [abs(int(x)) for x in row], 0)
                if g > 1:
                    facs.append((i, g))
        if facs:
            before = copy_m(cur)
            F_before = F
            for i, g in facs:
                cur[i] = [simp(x / g) for x in cur[i]]
                F = simp(F * g)
            rows_txt = "・".join(f"{i + 1}行" for i, _ in facs)
            ks = {g for _, g in facs}
            label = (f"{rows_txt}から共通因子 {facs[0][1]} をくくり出す" if len(ks) == 1
                     else f"{rows_txt}から共通因子をくくり出す")
            # 教科書の記法「k ↶ i行」に、言葉の説明を添える（記号だけでは学生に読めない）
            ops = [f"{i + 1}行から {g} をくくり出す（{g} ↶ {i + 1}行）" for i, g in facs]
            if F != facs[0][1]:
                parts = ([paren(F_before)] if F_before != 1 else []) + [str(g) for _, g in facs]
                ops.append(f"前に出る数：{' × '.join(parts)} = {disp(F)}")
            else:
                # くくり出した数が行列式の前に残ることを示す（行列そのものが変わったように読めないように）
                ops.append(f"前に出る数：{disp(F)}（もとの行列式 = {disp(F)} × この行列の行列式）")
            add(label, ops, before, cur, value=fmt(F))
        same = next(((i, j) for i in range(m) for j in range(i + 1, m)
                     if all(is_zero(simp(a - b)) for a, b in zip(cur[i], cur[j]))), None)
        if same is not None:
            add(f"{same[0] + 1}行と{same[1] + 1}行が等しいので、行列式は0", before=cur, value="0")
            return sp.Integer(0), lowered
        # (2) (1,1) 成分を1にする
        if all(is_zero(cur[i][0]) for i in range(m)):
            add("1列目の成分がすべて0なので、行列式は0", before=cur, value="0")
            return sp.Integer(0), lowered
        for _ in range(12):
            if simp(cur[0][0]) == 1:
                break
            ch = _pick_one(cur)
            if ch[0] == "keep":
                break
            before = copy_m(cur)
            if ch[0] == "swap":
                i = ch[1]
                cur[0], cur[i] = cur[i], cur[0]
                F = simp(-F)
                head = "(1,1) 成分を1にする（Ⅲ）" if simp(cur[0][0]) == 1 else f"1行と{i + 1}行を入れかえる（Ⅲ）"
                add(f"{head}。行列式の符号が変わる", [f"1行 ↔ {i + 1}行", f"前に出る数：{disp(F)}"], before, cur,
                    value=fmt(F))
            elif ch[0] == "factor":
                k = ch[1]
                cur[0] = [simp(x / k) for x in cur[0]]
                F = simp(F * k)
                add(f"1行から {disp(k)} をくくり出して (1,1) 成分を1にする", [f"1行から {disp(k)} をくくり出す（{disp(k)} ↶ 1行）", f"前に出る数：{disp(F)}"],
                    before, cur, value=fmt(F))
            elif ch[0] == "add":
                j, k = ch[1], ch[2]
                cur[0] = [simp(cur[0][c] + k * cur[j][c]) for c in range(m)]
                add("(1,1) 成分を1にする（Ⅰ）", [_row_add_text(0, j, k)], before, cur, value=fmt(F))
            else:  # add_swap・reduce
                t, s, k = ch[1], ch[2], ch[3]
                cur[t] = [simp(cur[t][c] + k * cur[s][c]) for c in range(m)]
                head = f"({t + 1},1) 成分を1にする（Ⅰ）" if ch[0] == "add_swap" else \
                    f"({t + 1},1) 成分を小さくする（Ⅰ）（1列目に1をつくるため）"
                add(head, [_row_add_text(t, s, k)], before, cur, value=fmt(F))
        a11 = simp(cur[0][0])
        # (3) 1列目の (1,1) 以外を0にする
        targets = [i for i in range(1, m) if not is_zero(cur[i][0])]
        if targets:
            before = copy_m(cur)
            ops = []
            for i in targets:
                k = simp(-cur[i][0] / a11)
                cur[i] = [simp(cur[i][c] + k * cur[0][c]) for c in range(m)]
                ops.append(_row_add_text(i, 0, k))
            add("1列目の (1,1) 以外を0にする（Ⅰ）", ops, before, cur, value=fmt(F))
        # (4) 次数を下げる
        sub = minor(cur, 0, 0)
        F = simp(F * a11)
        lead = ("(1,1) 成分が1なので、1行目と1列目を除いた行列式になる" if a11 == 1
                else f"(1,1) 成分 {disp(a11)} を前に出し、1行目と1列目を除いた行列式にする")
        # ã₁₁ は教科書では (1,1) 余因子（数）。1 行目と 1 列目を除いた行列を ã と書かない（監査で表記の食い違いと指摘）
        # 行列の名前は渡されたものを使う（小行列 M₃₂ や Ã の行列式を「|A| = …」と書くと、問題の行列 A と取り違える：h113）
        add("a₁₁ã₁₁ で次数を下げる（定理3.4）", [lead, f"|{name}| = {paren(F)} ×（1行目と1列目を除いた行列式）"],
            before=cur, after=sub, value=fmt(F))
        lowered.append((F, copy_m(sub)))
        cur = sub
