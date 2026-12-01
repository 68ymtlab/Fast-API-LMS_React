"""行列の計算エンジン（calc.engine）が扱わない、教科書の計算をコードで解く。

教科書全体の 116 問の監査で、計算エンジンが扱えずモデルが自分で計算した問題（14 問）に、重大な誤りが 6 問、
答えていない問題が 5 問あった（(1+i)⁶ を −8 と答える、なす角を 45° と 60° で食い違える、合成の順番を逆にする など）。
モデルには「どの計算か」と「入力の数」だけを JSON で選ばせ、計算・手順・検算・本文はすべてコード（sympy）が作る。

計算：ベクトルの式（2a − 3b、|b − a|）、なす角、平面の方程式（点と法線・3 点）、直線と平面の交点、
1 次変換（回転・対称移動・拡大の合成、点の像）、余因子 1 つ、複素数の計算、2 次曲線の標準形と種類、
焦点からの 2 次曲線の式、部分空間の基底。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from fractions import Fraction

import sympy as sp

from .calc_text import STEPS_MARK

I = sp.I


# ---------------------------------------------------------------------------
# 表示
# ---------------------------------------------------------------------------

def _q(x) -> sp.Expr:
    """入力の数（"3/4"、"-2"、"√2" など）を sympy の数に。"""
    if isinstance(x, (int, float)):
        return sp.nsimplify(x, rational=True)
    s = str(x).strip().replace("−", "-").replace("ー", "-").replace("√", "sqrt").replace("π", "pi")
    s = re.sub(r"sqrt\s*(\d+)", r"sqrt(\1)", s)
    return sp.nsimplify(sp.sympify(s, locals={"sqrt": sp.sqrt, "pi": sp.pi}), rational=True)


def _t(x) -> str:
    """数を文の中の表記に（−2、3/4、2√3）。"""
    x = sp.nsimplify(sp.simplify(x))
    s = str(x).replace("sqrt", "√").replace("**", "^").replace("*", "").replace("I", "i").replace("-", "−").replace("pi", "π")
    s = re.sub(r"√\((\d+)\)", r"√\1", s)
    return s


def _p(x) -> str:
    """積や 2 乗の中の数：負なら括弧（2×(−1)、(−2)²）。"""
    s = _t(x)
    return f"({s})" if s.startswith("−") else s


def _l(x) -> str:
    return sp.latex(sp.nsimplify(sp.simplify(x)))


def _vt(v) -> str:
    return "(" + ", ".join(_t(c) for c in v) + ")"


def _vl(v) -> str:
    return "\\begin{pmatrix}" + " \\\\ ".join(_l(c) for c in v) + "\\end{pmatrix}"


def _ml(M) -> str:
    M = sp.Matrix(M)
    return "\\begin{pmatrix}" + " \\\\ ".join(" & ".join(_l(M[i, j]) for j in range(M.cols)) for i in range(M.rows)) + "\\end{pmatrix}"


def _lin(coefs, names) -> str:
    """係数と変数名から「2x + y − z」の形（LaTeX）。"""
    out = []
    for c, n in zip(coefs, names):
        c = sp.nsimplify(c)
        if c == 0:
            continue
        mag = "" if abs(c) == 1 else _l(abs(c))
        sign = "-" if c < 0 else "+"
        out.append((sign, f"{mag}{n}"))
    if not out:
        return "0"
    s = ("-" if out[0][0] == "-" else "") + out[0][1]
    for sign, term in out[1:]:
        s += f" {sign} {term}"
    return s


@dataclass
class Tool:
    answer: str                    # 冒頭の答え（Markdown・LaTeX）
    method: str                    # 方針の 1 文
    steps: list[dict]              # 画面の手順 [{label, ops, after_latex}]
    why: str = ""                  # なぜこの手順か
    check: str = ""                # 検算の文（確かめに通ったものだけ）
    ok: bool = True                # 検算に通ったか
    echo: str = ""                 # 読み取った条件（LaTeX、画面の上に出す）
    extra: dict = field(default_factory=dict)

    def text(self) -> str:
        parts = [self.answer, self.method, STEPS_MARK, self.why, f"（検算：{self.check}）" if self.check else ""]
        return "\n\n".join(p for p in parts if p)


def _step(label, ops=(), after=None) -> dict:
    return {"id": "", "label": label, "ops": list(ops), "after_latex": after}


# ---------------------------------------------------------------------------
# ベクトル
# ---------------------------------------------------------------------------

_TERM = re.compile(r"([+-]?)\s*(\(?\s*-?\d+(?:/\d+)?\s*\)?)?\s*\*?\s*([a-zA-Z])(?:_?(\d))?")


_VEXPR_OK = re.compile(r"^[A-Za-z0-9+\-*/^()., ]+$")


def _veval(expr: str, V: dict):
    """ベクトルの式（2a − 3b、(3b − a)/2、A + (C − B) など）を成分の列で計算する。名前は 1 文字（数字の添字可）。"""
    e = expr.replace(" ", "").replace("−", "-").replace("×", "*")
    if not _VEXPR_OK.match(e):
        raise ValueError(f"cannot parse {expr!r}")
    names = sorted(V, key=len, reverse=True)
    env = {}
    for k, n in enumerate(names):
        tok = f"_v{k}"
        e = re.sub(rf"(?<![A-Za-z_]){re.escape(n)}(?![A-Za-z0-9_])", tok, e)
        env[tok] = sp.Matrix(V[n])
    e = re.sub(r"(?<=[0-9)])(?=_v|\()", "*", e)  # 2a、2(…) は掛け算
    if re.search(r"[A-Za-z](?<!_v)", re.sub(r"_v\d+", "", e)):
        raise ValueError("unknown name")
    return eval(e, {"__builtins__": {}}, env)  # noqa: S307 - 記号を上で限っている


def vector_expr(vectors: dict, expr: str, norm: bool = False) -> Tool:
    V = {k: [_q(c) for c in v] for k, v in vectors.items()}
    if len({len(v) for v in V.values()}) != 1:
        raise ValueError("vectors of different sizes")
    res = list(_veval(expr, V))
    shown = expr.replace(" ", "")
    # 成分ごとの計算を見せる（同じ式に各成分を入れたもの）
    n = len(res)
    ops = []
    for i in range(n):
        comp = {k: [v[i]] for k, v in V.items()}
        ops.append(f"{i + 1} 番目の成分：{_t(list(_veval(expr, comp))[0])}")
    steps = [_step(f"成分ごとに計算する（{shown}）", ops, _vl(res))]
    echo = ", ".join(f"{k} = {_vl(v)}" for k, v in V.items())
    lhs = re.sub(r"(?<![A-Za-z])([a-z])(?![A-Za-z])", r"\\boldsymbol{\1}", shown)
    if not norm:
        return Tool(answer=f"$${lhs} = {_vl(res)}$$", method="ベクトルの和・差・スカラー倍は、成分ごとに計算します。", steps=steps,
                    check="もう一度成分ごとに計算し直しても同じ", echo=echo)
    sq = sum(c * c for c in res)
    val = sp.sqrt(sq)
    steps.append(_step("大きさ（長さ）は成分の 2 乗の和の平方根", [" + ".join(f"{_p(c)}²" for c in res) + f" = {_t(sq)}", f"√{_t(sq)} = {_t(val)}"]))
    return Tool(answer=f"$$|{lhs}| = {_l(val)}$$", method=f"まず {shown} を成分で求め、その大きさ（成分の 2 乗の和の平方根）を計算します。",
                steps=steps, why="ベクトルの大きさは、成分を $(x_1, x_2, \\dots)$ とすると $\\sqrt{x_1^2 + x_2^2 + \\cdots}$ です（三平方の定理）。",
                check=f"{_vt(res)} の成分の 2 乗の和は {_t(sq)} になる", echo=echo)


def angle(a, b) -> Tool:
    a, b = [_q(c) for c in a], [_q(c) for c in b]
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = sp.sqrt(sum(x * x for x in a)), sp.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        raise ValueError("zero vector")
    cos = sp.nsimplify(sp.simplify(dot / (na * nb)))
    th = sp.acos(cos)
    deg = sp.nsimplify(th * 180 / sp.pi)
    exact = deg.is_Rational
    steps = [_step("内積を計算する", [" + ".join(f"{_p(x)}×{_p(y)}" for x, y in zip(a, b)) + f" = {_t(dot)}"]),
             _step("それぞれの大きさを計算する", [f"|a| = {_t(na)}", f"|b| = {_t(nb)}"]),
             _step("cos θ = (a·b) / (|a||b|)", [f"cos θ = {_t(dot)} / ({_t(na)} × {_t(nb)}) = {_t(cos)}"])]
    if exact:
        steps.append(_step("0° ≦ θ ≦ 180° で cos θ がこの値になる θ", [f"θ = {_t(deg)}°（{_t(th)} ラジアン）"]))
        ans = f"なす角は $\\theta = {_l(deg)}^\\circ$（$= {_l(th)}$）です。"
    else:
        ans = f"$\\cos\\theta = {_l(cos)}$ です（θ はきれいな角度にならないので、$\\theta = \\cos^{{-1}}\\left({_l(cos)}\\right)$）。"
    ok = sp.simplify(dot - na * nb * cos) == 0
    return Tool(answer=ans, method="内積の式 $\\boldsymbol{a}\\cdot\\boldsymbol{b} = |\\boldsymbol{a}||\\boldsymbol{b}|\\cos\\theta$ から $\\cos\\theta$ を求めます。",
                steps=steps, why="なす角 θ は 0° 以上 180° 以下で考えるので、cos θ の値から θ がただ 1 つに決まります。",
                check=f"|a||b|cos θ = {_t(na)}×{_t(nb)}×{_t(cos)} = {_t(dot)} で内積と一致する" if ok else "", ok=ok,
                echo=f"\\boldsymbol{{a}} = {_vl(a)},\\ \\boldsymbol{{b}} = {_vl(b)}")


_XYZ = ["x", "y", "z"]


def plane_point_normal(point, normal) -> Tool:
    p, nv = [_q(c) for c in point], [_q(c) for c in normal]
    if len(p) != 3 or len(nv) != 3 or all(c == 0 for c in nv):
        raise ValueError("need 3D point and nonzero normal")
    d = sum(a * b for a, b in zip(nv, p))
    eq = f"{_lin(nv, _XYZ)} = {_l(d)}"
    steps = [_step("法線ベクトル n と平面上の点 P(x₀, y₀, z₀) で、n·(x − x₀, y − y₀, z − z₀) = 0",
                   [" + ".join(f"{_p(nv[i])}({_XYZ[i]} − {_p(p[i])})" for i in range(3)) + " = 0"]),
             _step("展開して整理する", [f"定数項：{' + '.join(f'{_p(nv[i])}×{_p(p[i])}' for i in range(3))} = {_t(d)}"], None)]
    ok = sum(nv[i] * p[i] for i in range(3)) == d
    return Tool(answer=f"平面の方程式は $${eq}$$ です。", method="点を通り法線ベクトルに垂直な平面は、$\\boldsymbol{n}\\cdot(\\boldsymbol{x} - \\boldsymbol{p}) = 0$ で表せます。",
                steps=steps, why="平面上のどの点 X についても、ベクトル PX は法線ベクトル n と垂直なので、内積が 0 になります。",
                check=f"点 {_vt(p)} を代入すると左辺は {_t(d)} になり成り立つ" if ok else "", ok=ok,
                echo=f"P = {_vl(p)},\\ \\boldsymbol{{n}} = {_vl(nv)}")


def plane_three_points(p1, p2, p3) -> Tool:
    P = [[_q(c) for c in v] for v in (p1, p2, p3)]
    u = [P[1][i] - P[0][i] for i in range(3)]
    w = [P[2][i] - P[0][i] for i in range(3)]
    nv = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]]
    if all(c == 0 for c in nv):
        raise ValueError("points are collinear")
    g = sp.gcd_list([c for c in nv if c != 0]) if all(c.is_Integer for c in nv) else 1
    nv = [c / g for c in nv]
    t = plane_point_normal(P[0], nv)
    d = sum(nv[i] * P[0][i] for i in range(3))
    ok = all(sum(nv[i] * Q[i] for i in range(3)) == d for Q in P)
    steps = [_step("2 つの辺のベクトルをつくる", [f"P₁P₂ = {_vt(u)}", f"P₁P₃ = {_vt(w)}"]),
             _step("外積で法線ベクトルを求める（共通の数でくくってよい）", [f"n = {_vt(nv)}"])] + t.steps
    return Tool(answer=t.answer, method="平面上の 2 つのベクトルの外積が法線ベクトルになるので、それと 1 点から平面の方程式をつくります。",
                steps=steps, why="外積 P₁P₂ × P₁P₃ は、平面上の 2 つのベクトルの両方に垂直なので、平面の法線ベクトルです。",
                check="3 点を代入すると、どれも成り立つ" if ok else "", ok=ok,
                echo=", ".join(f"P_{i + 1} = {_vl(v)}" for i, v in enumerate(P)))


def line_plane_intersection(point, direction, plane) -> Tool:
    p, dv = [_q(c) for c in point], [_q(c) for c in direction]
    a = [_q(c) for c in plane]  # ax + by + cz = d
    nv, d = a[:3], a[3]
    t = sp.Symbol("t")
    denom = sum(nv[i] * dv[i] for i in range(3))
    num = d - sum(nv[i] * p[i] for i in range(3))
    xs = [f"{_XYZ[i]} = {_t(p[i])} + {'' if dv[i] == 1 else ('−' if dv[i] == -1 else _t(dv[i]))}t".replace("+ −", "− ") for i in range(3)]
    steps = [_step("直線をパラメータ t で表す", xs),
             _step("平面の式に代入して t を求める", [f"{_t(denom)}t = {_t(num)}" + ("" if denom == 0 else f"、t = {_t(num / denom)}")])]
    if denom == 0:
        msg = "直線は平面に含まれます（交点は無数）。" if num == 0 else "直線は平面と平行で、交わりません（交点なし）。"
        return Tool(answer=msg, method="直線をパラメータで表して平面の式に代入し、t を求めます。", steps=steps,
                    why="代入すると t が消えてしまうのは、直線の方向ベクトルが平面の法線ベクトルと垂直（直線が平面と平行）なときです。",
                    echo=f"\\text{{点}} {_vl(p)},\\ \\text{{方向}} {_vl(dv)},\\ {_lin(nv, _XYZ)} = {_l(d)}")
    tv = num / denom
    X = [p[i] + dv[i] * tv for i in range(3)]
    steps.append(_step("t を直線の式に戻す", [f"({', '.join(_t(c) for c in X)})"]))
    ok = sum(nv[i] * X[i] for i in range(3)) == d
    return Tool(answer=f"交点は $({', '.join(_l(c) for c in X)})$ です。", method="直線をパラメータ $t$ で表して平面の式に代入し、$t$ を求めます。",
                steps=steps, why="交点は直線上にも平面上にもある点なので、直線の式で表した点が平面の式を満たす t を探します。",
                check=f"交点を平面の式に代入すると {_t(d)} になり成り立つ" if ok else "", ok=ok,
                echo=f"\\text{{点}} {_vl(p)},\\ \\text{{方向}} {_vl(dv)},\\ {_lin(nv, _XYZ)} = {_l(d)}")


# ---------------------------------------------------------------------------
# 1 次変換
# ---------------------------------------------------------------------------

def _rot2(deg):
    th = sp.pi * _q(deg) / 180
    return sp.Matrix([[sp.cos(th), -sp.sin(th)], [sp.sin(th), sp.cos(th)]])


def _rot3(axis, deg):
    c, s = sp.cos(sp.pi * _q(deg) / 180), sp.sin(sp.pi * _q(deg) / 180)
    return {"x": sp.Matrix([[1, 0, 0], [0, c, -s], [0, s, c]]),
            "y": sp.Matrix([[c, 0, s], [0, 1, 0], [-s, 0, c]]),
            "z": sp.Matrix([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[axis]


TRANSFORMS = {  # 名前 → (日本語, 行列を作る関数（引数：数）)
    "rot": ("原点のまわりに {a}° 回転", lambda a: _rot2(a)),
    "refl_x": ("x 軸に関して対称移動", lambda a: sp.Matrix([[1, 0], [0, -1]])),
    "refl_y": ("y 軸に関して対称移動", lambda a: sp.Matrix([[-1, 0], [0, 1]])),
    "refl_origin": ("原点に関して対称移動", lambda a: -sp.eye(2)),
    "refl_yx": ("直線 y = x に関して対称移動", lambda a: sp.Matrix([[0, 1], [1, 0]])),
    "refl_y-x": ("直線 y = −x に関して対称移動", lambda a: sp.Matrix([[0, -1], [-1, 0]])),
    "scale": ("原点を中心に {a} 倍に拡大", lambda a: _q(a) * sp.eye(2)),
    "refl_xy": ("xy 平面に関して対称移動", lambda a: sp.diag(1, 1, -1)),
    "refl_yz": ("yz 平面に関して対称移動", lambda a: sp.diag(-1, 1, 1)),
    "refl_zx": ("zx 平面に関して対称移動", lambda a: sp.diag(1, -1, 1)),
    "refl_origin3": ("原点に関して対称移動", lambda a: -sp.eye(3)),
    "rot_x": ("x 軸のまわりに {a}° 回転", lambda a: _rot3("x", a)),
    "rot_y": ("y 軸のまわりに {a}° 回転", lambda a: _rot3("y", a)),
    "rot_z": ("z 軸のまわりに {a}° 回転", lambda a: _rot3("z", a)),
}


def transform(sequence: list[str], point=None, matrix=None, preimage=None) -> Tool:
    """sequence は行う順（先にする変換が先頭）。matrix を渡すとその行列の 1 次変換。
    preimage を渡すと、像が preimage になる元の点（A⁻¹ を掛ける）を求める（像を求めて答えていた：3 つ目の 60 問）。"""
    if preimage is not None:
        return _preimage(sequence, matrix, preimage)
    mats, names = [], []
    for item in sequence or []:
        key, _, arg = str(item).partition(":")
        key = key.strip()
        if key not in TRANSFORMS:
            raise ValueError(f"unknown transform {item}")
        ja, fn = TRANSFORMS[key]
        mats.append(sp.Matrix(fn(arg or "0")))
        names.append(ja.format(a=_t(_q(arg)) if arg else ""))
    if matrix is not None:
        mats.append(sp.Matrix([[_q(c) for c in r] for r in matrix]))
        names.append("与えられた行列の 1 次変換")
    if not mats:
        raise ValueError("no transform")
    steps = [_step(f"{'①②③④⑤'[i] if i < 5 else i + 1} {names[i]} の表現行列", [], _ml(M)) for i, M in enumerate(mats)]
    total = sp.eye(mats[0].rows)
    for M in mats:
        total = M * total  # 後にする変換を左から掛ける
    order = "".join(f"A_{{{i + 1}}}" for i in reversed(range(len(mats))))  # 後にする変換が左
    if len(mats) > 1:
        steps.append(_step("合成の表現行列は、後にする変換の行列を左から掛ける", [f"{order.replace('A_{', 'A').replace('}', '')}"], _ml(total)))
    ans_parts, check, ok = [], "", True
    if len(mats) > 1 and point is None:
        e1 = sp.Matrix([1] + [0] * (mats[0].rows - 1))
        seq = e1
        for M in mats:
            seq = M * seq
        ok = list(seq) == list(total * e1)
        check = f"単位ベクトル {_vt(list(e1))} に変換を 1 つずつ順に行うと {_vt(list(seq))} になり、合成の行列の 1 列目と一致する" if ok else ""
    if len(mats) > 1:
        ans_parts.append(f"合成変換の表現行列は $${order} = {_ml(total)}$$ です。")
    elif matrix is None:
        ans_parts.append(f"表現行列は $${_ml(total)}$$ です。")
    if point is not None:
        x = sp.Matrix([_q(c) for c in point])
        y = total * x
        steps.append(_step("点の位置ベクトルに表現行列を掛ける", [], f"{_ml(total)}{_vl(list(x))} = {_vl(list(y))}"))
        seq = x
        for M in mats:
            seq = M * seq
        ok = list(seq) == list(y)
        ans_parts.append(f"点 $({', '.join(_l(c) for c in x)})$ は点 $({', '.join(_l(c) for c in y)})$ に移ります。")
        check = "変換を 1 つずつ順に点に行っても、同じ点になる" if ok else ""
    method = ("1 次変換を続けて行うとき、合成の表現行列は、後にする変換の行列を左から掛けた積です。" if len(mats) > 1
              else "1 次変換の像は、表現行列に点の位置ベクトル（列ベクトル）を掛けて求めます。")
    why = ("$\\boldsymbol{x}$ に先に $A_1$、次に $A_2$ を行うと $A_2(A_1\\boldsymbol{x}) = (A_2A_1)\\boldsymbol{x}$ になるので、"
           "表現行列は $A_2A_1$（後の変換が左）です。" if len(mats) > 1 else "")
    return Tool(answer="".join(ans_parts), method=method, steps=steps, why=why, check=check, ok=ok)


def _preimage(sequence, matrix, target) -> Tool:
    mats = [sp.Matrix(TRANSFORMS[str(x).partition(":")[0]][1](str(x).partition(":")[2] or "0")) for x in (sequence or [])]
    if matrix is not None:
        mats.append(sp.Matrix([[_q(c) for c in r] for r in matrix]))
    A = sp.eye(mats[0].rows)
    for M in mats:
        A = M * A
    q = sp.Matrix([_q(c) for c in target])
    d = A.det()
    if d == 0:
        return Tool(answer=f"表現行列の行列式が 0 なので逆変換がなく、像が $({', '.join(_l(c) for c in q)})$ になる点は 1 つに決まりません（無いか、無数にあります）。",
                    method="像から元の点を求めるには、表現行列の逆行列を掛けます。", steps=[_step("表現行列の行列式", [f"|A| = 0"], _ml(A))])
    Ainv = A.inv()
    P = Ainv * q
    ok = list(A * P) == list(q)
    steps = [_step("表現行列 A の逆行列を求める", [f"|A| = {_t(d)}"], _ml(Ainv)),
             _step("像の点に A⁻¹ を掛ける", [], f"{_ml(Ainv)}{_vl(list(q))} = {_vl(list(P))}")]
    return Tool(answer=f"元の点は $({', '.join(_l(c) for c in P)})$ です。",
                method="$A\\boldsymbol{p} = \\boldsymbol{q}$ の両辺に左から $A^{-1}$ を掛けて、$\\boldsymbol{p} = A^{-1}\\boldsymbol{q}$ で求めます。",
                steps=steps, why="1 次変換で点 p が q に移るとは Ap = q のことなので、A が正則なら p = A⁻¹q とただ 1 つに決まります。",
                check=f"求めた点に A を掛けると {_vt(list(q))} に移る" if ok else "", ok=ok, echo=f"A = {_ml(A)}")


_MEXPR_OK = re.compile(r"^[A-Z0-9+\-*/^()., ]+$")


def _meval(expr: str, M: dict):
    """行列の式を計算する（使える記号：大文字 1 文字の行列名、数、+ − ×、^ 整数、括弧。AB は積）。"""
    e = expr.replace(" ", "").replace("−", "-").replace("×", "*").replace("²", "^2").replace("³", "^3")
    if not _MEXPR_OK.match(e):
        raise ValueError(f"cannot parse {expr!r}")
    e = re.sub(r"(?<=[A-Z0-9)])(?=[A-Z(])", "*", e)   # 2A, AB, A(…) は積
    e = re.sub(r"\^(\d+)", r"**\1", e)
    names = set(re.findall(r"[A-Z]", e))
    if not names <= set(M):
        raise ValueError("unknown matrix")
    env = {n: M[n] for n in names}
    return eval(e, {"__builtins__": {}}, env)  # noqa: S307 - 記号を上で限っている


def matrix_expr(matrices: dict, expr: str) -> Tool:
    """行列の式（2A − 3B、AB − BA、A²、(A+B)² など）。「AB, BA」のようにカンマで区切ると両方を計算する。"""
    M = {k: sp.Matrix([[_q(c) for c in r] for r in v]) for k, v in matrices.items()}
    exprs = [x.strip() for x in re.split(r"[,、，]", expr) if x.strip()]
    steps, answers, ok = [], [], True
    for ex in exprs:
        try:
            R = _meval(ex, M)
        except (sp.ShapeError, TypeError) as exc:
            answers.append(f"${ex}$ は、行列の大きさが合わないので計算できません。")
            steps.append(_step(f"{ex}：大きさが合わない", [str(exc)[:60]]))
            continue
        R = sp.Matrix(R) if not isinstance(R, sp.Matrix) else R
        # 積の項は先に計算して見せる（AB、BA など）
        for term in sorted(set(re.findall(r"(?<![A-Z])[A-Z]{2,}(?![A-Z])", ex.replace(" ", "")))):
            try:
                steps.append(_step(f"{term} を計算する（i 行目 × j 列目）", [], _ml(_meval(term, M))))
            except Exception:  # noqa: BLE001
                pass
        steps.append(_step(f"{ex} を計算する", [], _ml(R)))
        answers.append(f"$${ex.replace('-', ' - ').replace('+', ' + ')} = {_ml(R)}$$")
        # 検算：(1,1) 成分を別の順で計算（積は sympy の行列の積と一致を確かめる）
        ok = ok and sp.simplify(R - sp.Matrix(_meval(ex, M))).is_zero_matrix
    return Tool(answer="\n\n".join(answers),
                method="和・スカラー倍は同じ位置の成分どうしで、積は「左の行列の i 行目 × 右の行列の j 列目」で計算します（積は順番を入れ替えられません）。",
                steps=steps, check="同じ式をもう一度計算し直して一致する" if ok else "", ok=ok,
                echo=",\\ ".join(f"{k} = {_ml(m)}" for k, m in M.items()))


def matrix_from_images(images) -> Tool:
    """基本ベクトル e1, e2, … の像から表現行列（像を列に並べる）。"""
    cols = [[_q(c) for c in v] for v in images]
    A = sp.Matrix(cols).T
    steps = [_step(f"e{j + 1} の像を {j + 1} 列目に置く", [_vt(c)]) for j, c in enumerate(cols)] + [_step("表現行列", [], _ml(A))]
    E = sp.eye(A.cols)
    ok = all(list(A * E.col(j)) == cols[j] for j in range(A.cols))
    return Tool(answer=f"表現行列は $${_ml(A)}$$ です。",
                method="基本ベクトル $\\boldsymbol{e}_1, \\boldsymbol{e}_2, \\dots$ の像を、順に列として並べます。", steps=steps,
                why="A に e_j を掛けると A の j 列目が取り出されるので、e_j の像がそのまま j 列目になります。",
                check="A に e1, e2, … を掛けると、与えられた像になる" if ok else "", ok=ok)


def triple_product(a, b, c) -> Tool:
    """スカラー三重積 (a × b)·c と、a, b, c を並べた行列式（平行六面体の体積）。"""
    a, b, c = ([_q(x) for x in v] for v in (a, b, c))
    ab = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    t = sum(x * y for x, y in zip(ab, c))
    d = sp.Matrix([a, b, c]).det()
    steps = [_step("a × b を計算する", [f"a × b = {_vt(ab)}"]), _step("c との内積", [f"(a × b)·c = {_t(t)}"]),
             _step("a, b, c を行に並べた行列式", [f"= {_t(d)}"], _ml(sp.Matrix([a, b, c])))]
    ok = sp.simplify(t - d) == 0
    return Tool(answer=f"$(\\boldsymbol{{a}} \\times \\boldsymbol{{b}})\\cdot\\boldsymbol{{c}} = {_l(t)}$ で、a, b, c を並べた行列式と等しくなります（体積は ${_l(abs(t))}$）。",
                method="外積 $\\boldsymbol{a} \\times \\boldsymbol{b}$ を求めて $\\boldsymbol{c}$ との内積をとります。", steps=steps,
                why="(a × b)·c は a, b, c を並べた 3 次の行列式に等しく、その絶対値は a, b, c が作る平行六面体の体積です。",
                check=f"行列式 {_t(d)} と一致する" if ok else "", ok=ok)


def cofactor(A, i: int, j: int) -> Tool:
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    i, j = int(i), int(j)
    minor = M.minor_submatrix(i - 1, j - 1)
    m = minor.det()
    sign = (-1) ** (i + j)
    val = sign * m
    steps = [_step(f"{i} 行と {j} 列を取り除く", [], _ml(minor)),
             _step("小行列式を計算する", [f"= {_t(m)}"]),
             _step(f"符号 (−1)^({i}+{j}) = {_t(sign)} を付ける", [f"ã_{i}{j} = {_t(sign)} × {_t(m)} = {_t(val)}"])]
    full = sum(M[i - 1, k] * (-1) ** (i + k + 1) * M.minor_submatrix(i - 1, k).det() for k in range(M.cols))
    ok = sp.simplify(full - M.det()) == 0
    return Tool(answer=f"$({i},{j})$ 成分の余因子は $\\tilde{{a}}_{{{i}{j}}} = {_l(val)}$ です。",
                method=f"{i} 行と {j} 列を取り除いた小行列式に、符号 $(-1)^{{{i}+{j}}}$ を付けます。", steps=steps,
                why="符号は (1,1) 成分を + として、+ と − が市松模様に並びます。",
                check=f"{i} 行目の余因子で展開すると |A| = {_t(M.det())} になり、直接計算した値と一致する" if ok else "", ok=ok,
                echo=f"A = {_ml(M)}")


# ---------------------------------------------------------------------------
# 複素数
# ---------------------------------------------------------------------------

def _cparse(expr: str, evaluate: bool = True) -> sp.Expr:
    s = expr.replace("−", "-").replace("^", "**").replace("×", "*").replace("÷", "/")
    s = re.sub(r"(cos|sin)\s*\(\s*(-?\d+(?:\.\d+)?)\s*°\s*\)", r"\1(\2*pi/180)", s)  # cos(70°) → cos(70π/180)
    s = re.sub(r"(cos|sin)\s*(-?\d+(?:\.\d+)?)\s*°", r"\1(\2*pi/180)", s)  # cos70° → cos(70π/180)
    s = re.sub(r"√\s*\(", "sqrt(", s)
    s = re.sub(r"√\s*(\d+)", r"sqrt(\1)", s)
    s = re.sub(r"(?<=[\d)])\s*(?=[(i]|sqrt)", "*", s)   # 2(…)、2i、2sqrt(3) は掛け算
    s = re.sub(r"(?<![a-z])i(?![a-z])", "I", s)
    s = re.sub(r"(?<=[\d)I])\s*(?=cos|sin)", "*", s)  # 4cos…、i sin… は掛け算
    return sp.sympify(s, locals={"I": sp.I, "sqrt": sp.sqrt, "cos": sp.cos, "sin": sp.sin, "pi": sp.pi}, evaluate=evaluate)


def _polar_txt(z) -> str:
    r, th = sp.simplify(sp.Abs(z)), sp.simplify(sp.arg(z))
    return f"{_t(r)}(cos {_t(th)} + i sin {_t(th)})"


def complex_calc(expr: str, polar: bool = False) -> Tool:
    e = _cparse(expr)
    val = sp.simplify(sp.expand(e))
    re_, im = sp.re(val), sp.im(val)
    steps = []
    if polar and isinstance(e, sp.Mul) and len(e.args) >= 2 and not re.fullmatch(r"\s*\((.+)\)\s*(?:\^|\*\*)\s*(\d+)\s*", expr):
        # 積を極形式で：大きさを掛け、偏角を足す
        facs = list(e.args)
        rs = [sp.simplify(sp.Abs(f)) for f in facs]
        ths = [sp.simplify(sp.arg(f)) for f in facs]
        for f, r_, th in zip(facs, rs, ths):
            steps.append(_step(f"{_t(f)} を極形式にする", [f"r = {_t(r_)}", f"θ = {_t(th)}", _polar_txt(f)]))
        R, TH = sp.simplify(sp.Mul(*rs)), sp.simplify(sp.Add(*ths))
        steps.append(_step("大きさを掛け、偏角を足す", [f"r = {' × '.join(_t(x) for x in rs)} = {_t(R)}", f"θ = {' + '.join(_t(x) for x in ths)} = {_t(TH)}"]))
        ok = sp.simplify(R * (sp.cos(TH) + sp.I * sp.sin(TH)) - val) == 0
        return Tool(answer=f"$${sp.latex(e)} = {_l(R)}\\left(\\cos {_l(TH)} + i \\sin {_l(TH)}\\right)$$",
                    method="それぞれを極形式 $r(\\cos\\theta + i\\sin\\theta)$ に直し、大きさを掛けて偏角を足します。", steps=steps,
                    why="極形式どうしの積は、加法定理により大きさの積と偏角の和になります。",
                    check=f"a + bi の形で掛けても {_t(val)} になり、同じ値" if ok else "", ok=ok)
    m = re.fullmatch(r"\s*\((.+)\)\s*(?:\^|\*\*)\s*(\d+)\s*", expr.replace("−", "-"))
    if m:
        z, n = _cparse(m.group(1)), int(m.group(2))
        r, th = sp.Abs(z), sp.arg(z)
        steps.append(_step("極形式にする（大きさ r と偏角 θ）", [f"r = {_t(r)}", f"θ = {_t(th)}"]))
        steps.append(_step("ド・モアブルの定理で n 乗する", [f"r^{n} = {_t(r ** n)}", f"{n}θ = {_t(n * th)}"]))
        polar = sp.simplify(r ** n * (sp.cos(n * th) + sp.I * sp.sin(n * th)))
        steps.append(_step("a + bi の形に戻す", [f"{_t(r ** n)}(cos {_t(n * th)} + i sin {_t(n * th)}) = {_t(polar)}"]))
        ok = sp.simplify(polar - val) == 0
        check = "そのまま展開して計算しても同じ値になる" if ok else ""
        method = "極形式に直し、ド・モアブルの定理 $(r(\\cos\\theta + i\\sin\\theta))^n = r^n(\\cos n\\theta + i\\sin n\\theta)$ を使います。"
        why = "掛け算は、大きさを掛けて偏角を足すことなので、n 乗は大きさを n 乗、偏角を n 倍すればよいからです。"
    else:
        steps.append(_step("i² = −1 を使って展開し、実部と虚部に分ける", [f"= {_t(val)}"]))
        ok = abs(complex(sp.N(e)) - complex(sp.N(val))) < 1e-9
        check = "小数で計算しても同じ値になる" if ok else ""
        method = "$i^2 = -1$ を使って計算し、$a + bi$ の形に整理します。"
        why = ""
    shown = re.sub(r"^1\s+(?=\\frac)", "", sp.latex(_cparse(expr, evaluate=False)))  # 左辺は学生が書いた形のまま
    return Tool(answer=f"$${shown} = {_l(re_ + im * sp.I)}$$", method=method, steps=steps, why=why, check=check, ok=ok)


# ---------------------------------------------------------------------------
# 2 次曲線
# ---------------------------------------------------------------------------

def conic(x2=0, xy=0, y2=0, x=0, y=0, c=0) -> Tool:
    """x2·x² + xy·xy + y2·y² + x·x + y·y + c = 0 の種類と標準形。"""
    a, b, cc, d, e, f = (_q(v) for v in (x2, xy, y2, x, y, c))
    X, Y = sp.symbols("x y")
    orig = a * X ** 2 + b * X * Y + cc * Y ** 2 + d * X + e * Y + f
    echo = f"{sp.latex(orig)} = 0"
    if b != 0:
        if d != 0 or e != 0:
            raise ValueError("xy term with linear terms not supported")
        A = sp.Matrix([[a, b / 2], [b / 2, cc]])
        ev = sorted(A.eigenvals(multiple=True))
        l1, l2 = ev
        rhs = -f
        steps = [_step("係数を対称行列にする（xy の係数の半分を非対角に置く）", [], _ml(A)),
                 _step("固有値を求める（直交行列で回転すると xy の項が消える）", [f"λ = {_t(l1)}, {_t(l2)}"]),
                 _step("回転したあとの座標 X, Y で書く", [f"{_lin([l1, l2], ['X²', 'Y²'])} = {_t(rhs)}".replace("-", "−")])]
        kind = _kind2(l1, l2, rhs)
        std = f"{_lin([l1, l2], ['X^2', 'Y^2'])} = {_l(rhs)}"
        return Tool(answer=f"{kind}です。座標軸を回転すると $${std}$$ になります。",
                    method="$ax^2 + 2bxy + cy^2$ の部分を対称行列で表し、固有値を求めて直交行列で対角化（座標軸の回転）します。",
                    steps=steps, why="対称行列は直交行列で対角化できるので、うまく回転した座標では xy の項がなくなり、固有値が X²・Y² の係数になります。",
                    check=f"固有値の積 {_t(l1 * l2)} は行列式 {_t(A.det())} と、和 {_t(l1 + l2)} は対角成分の和 {_t(a + cc)} と一致する"
                    if sp.simplify(l1 * l2 - A.det()) == 0 else "", echo=echo)
    steps, std_lhs = [], []
    X0 = Y0 = 0
    rhs = -f
    if a != 0 and cc != 0:
        X0, Y0 = -d / (2 * a), -e / (2 * cc)
        rhs = -f + d ** 2 / (4 * a) + e ** 2 / (4 * cc)
        sq = lambda w, z0: w if z0 == 0 else (f"({w} − {_t(z0)})" if z0 > 0 else f"({w} + {_t(-z0)})")
        steps.append(_step("x と y それぞれ平方完成する",
                           [f"{_lin([a, cc], [sq('x', X0) + '²', sq('y', Y0) + '²'])} = {_t(rhs)}".replace("-", "−")]))
        kind = _kind2(a, cc, rhs)
        if rhs != 0 and "楕円" in kind or "双曲線" in kind or kind == "円":
            A2, B2 = rhs / a, rhs / cc
            frac = lambda w, den: f"{w}^2" if den == 1 else f"\\frac{{{w}^2}}{{{_l(den)}}}"
            u = f"(x {'-' if X0 >= 0 else '+'} {_l(abs(X0))})" if X0 != 0 else "x"
            v = f"(y {'-' if Y0 >= 0 else '+'} {_l(abs(Y0))})" if Y0 != 0 else "y"
            if A2 > 0 and B2 > 0:
                std = f"{frac(u, A2)} + {frac(v, B2)} = 1"
            elif A2 > 0:
                std = f"{frac(u, A2)} - {frac(v, -B2)} = 1"
            else:
                std = f"{frac(v, B2)} - {frac(u, -A2)} = 1"
            steps.append(_step("右辺で割って標準形にする", [], std))
            ans = f"{kind}です。標準形は $${std}$$ （中心 $({_l(X0)}, {_l(Y0)})$）です。"
        else:
            ans = f"{kind}です。"
        expanded = sp.expand(a * (X - X0) ** 2 + cc * (Y - Y0) ** 2 - rhs)
        ok = sp.simplify(expanded - orig) == 0
        return Tool(answer=ans, method="x の項と y の項をそれぞれ平方完成して、中心と標準形を求めます。", steps=steps,
                    why="平方完成すると、中心を原点に平行移動した形になり、x²・y² の係数の符号と右辺から種類が分かります。",
                    check="標準形を展開すると、もとの式に戻る" if ok else "", ok=ok, echo=echo)
    if (a != 0) ^ (cc != 0):
        # 放物線（片方の 2 乗だけ）
        if a != 0:
            X0 = -d / (2 * a)
            k = f - d ** 2 / (4 * a)
            if e == 0:
                raise ValueError("degenerate")
            steps.append(_step("x について平方完成する", [f"{_t(a)}(x − {_t(X0)})² = {_t(-e)}y {'+' if -k >= 0 else '−'} {_t(abs(k))}".replace("− −", "+ ")]))
            ans = "放物線です（軸は y 軸に平行）。"
        else:
            Y0 = -e / (2 * cc)
            k = f - e ** 2 / (4 * cc)
            if d == 0:
                raise ValueError("degenerate")
            steps.append(_step("y について平方完成する", [f"{_t(cc)}(y − {_t(Y0)})² = {_t(-d)}x {'+' if -k >= 0 else '−'} {_t(abs(k))}".replace("− −", "+ ")]))
            ans = "放物線です（軸は x 軸に平行）。"
        return Tool(answer=ans, method="2 乗の項がある変数について平方完成します。", steps=steps,
                    why="2 乗の項が 1 つの変数にしかないとき、曲線は放物線になります。", echo=echo)
    raise ValueError("not a conic")


def _kind2(p, q, rhs) -> str:
    if p * q > 0:
        if rhs == 0:
            return "1 点だけの図形（楕円がつぶれた形）"
        if rhs * p < 0:
            return "表す点のない式（実数の範囲では図形にならない）"
        return "円" if p == q else "楕円"
    if p * q < 0:
        return "交わる 2 直線" if rhs == 0 else "双曲線"
    return "放物線または直線（2 乗の係数の一方が 0）"


def conic_from_foci(kind: str, c, value=None, axis: str = "x") -> Tool:
    """kind: ellipse（焦点 (±c, 0)、距離の和 value）／ hyperbola（距離の差 value）／ parabola（焦点 (c, 0)、準線 x = −c）。"""
    cv = _q(c)
    u, v = ("x", "y") if axis == "x" else ("y", "x")
    if kind == "parabola":
        std = f"{v}^2 = {_l(4 * cv)}{u}"
        steps = [_step("焦点 F までの距離と準線までの距離が等しい点の集まり", [f"√(({u} − {_t(cv)})² + {v}²) = |{u} + {_t(cv)}|"]),
                 _step("両辺を 2 乗して整理する", [f"{v}² = {_t(4 * cv)}{u}"])]
        return Tool(answer=f"放物線の式は $${std}$$ です。", method="焦点までの距離と準線までの距離が等しい、という条件を式にします。",
                    steps=steps, why=f"焦点が ({_t(cv)}, 0)、準線が {u} = {_t(-cv)} の放物線は {v}² = 4p{u}（p = {_t(cv)}）の形になります。",
                    check=f"曲線上の点 ({_t(cv)}, {_t(2 * cv)}) は、焦点までも準線までも距離 {_t(2 * abs(cv))} で等しい")
    av = _q(value) / 2
    if kind == "ellipse":
        b2 = av ** 2 - cv ** 2
        if b2 <= 0:
            raise ValueError("no ellipse")
        std = f"\\frac{{{u}^2}}{{{_l(av ** 2)}}} + \\frac{{{v}^2}}{{{_l(b2)}}} = 1"
        steps = [_step("距離の和が 2a", [f"2a = {_t(_q(value))} なので a = {_t(av)}"]),
                 _step("b² = a² − c²", [f"b² = {_t(av ** 2)} − {_t(cv ** 2)} = {_t(b2)}"])]
        why = "楕円 x²/a² + y²/b² = 1（a > b）の焦点は (±c, 0)、c² = a² − b² です。"
        name = "楕円"
    else:
        b2 = cv ** 2 - av ** 2
        if b2 <= 0:
            raise ValueError("no hyperbola")
        std = f"\\frac{{{u}^2}}{{{_l(av ** 2)}}} - \\frac{{{v}^2}}{{{_l(b2)}}} = 1"
        steps = [_step("距離の差が 2a", [f"2a = {_t(_q(value))} なので a = {_t(av)}"]),
                 _step("b² = c² − a²", [f"b² = {_t(cv ** 2)} − {_t(av ** 2)} = {_t(b2)}"])]
        why = "双曲線 x²/a² − y²/b² = 1 の焦点は (±c, 0)、c² = a² + b² です。"
        name = "双曲線"
    chk = (f"頂点 ({_t(av)}, 0) から 2 つの焦点までの距離は {_t(av - cv if kind == 'ellipse' else cv - av)} と {_t(av + cv)} で、"
           + (f"和は {_t(2 * av)}" if kind == "ellipse" else f"差は {_t(2 * av)}"))
    return Tool(answer=f"{name}の式は $${std}$$ です。", method=f"焦点からの距離の{'和' if kind == 'ellipse' else '差'}が $2a$ であることから $a$ を決め、$b^2$ を求めます。",
                steps=steps, why=why, check=chk)


# ---------------------------------------------------------------------------
# 部分空間の基底
# ---------------------------------------------------------------------------

def subspace_basis(equations, n: int) -> Tool:
    M = sp.Matrix([[_q(c) for c in row] for row in equations])
    if M.cols != int(n):
        raise ValueError("size mismatch")
    ns = M.nullspace()
    ns = [v * sp.lcm([sp.fraction(c)[1] for c in v]) for v in ns]
    names = [f"x_{i + 1}" for i in range(int(n))]
    eqs = [f"{_lin(list(M.row(r)), names)} = 0" for r in range(M.rows)]
    free = [k for k in range(int(n)) if k not in M.rref()[1]]
    steps = [_step("条件を連立 1 次方程式として掃き出す", eqs, _ml(M.rref()[0])),
             _step("自由に選べる未知数を文字でおき、解をベクトルで表す",
                   [f"自由に選べる未知数：{', '.join(f'x{k + 1}' for k in free)}"]),
             _step("文字の係数のベクトルが基底", [", ".join(_vt(list(v)) for v in ns)])]
    ok = all((M * v).is_zero_matrix for v in ns)
    basis = ",\\ ".join(_vl(list(v)) for v in ns)
    return Tool(answer=f"基底の 1 つは $${basis}$$ で、次元は {len(ns)} です。",
                method="条件の式を連立 1 次方程式として解き、解をパラメータのベクトルで表します。", steps=steps,
                why="解の全体は、自由に選べる未知数の数だけのベクトルの 1 次結合で表され、それらのベクトルは 1 次独立なので基底になります（基底の取り方は 1 通りではありません）。",
                check="どの基底のベクトルも条件の式を満たす" if ok else "", ok=ok, echo=",\\ ".join(eqs))


def unit_vector(a) -> Tool:
    v = [_q(c) for c in a]
    n = sp.sqrt(sum(c * c for c in v))
    if n == 0:
        raise ValueError("zero vector")
    u = [sp.nsimplify(c / n) for c in v]
    steps = [_step("大きさを求める", [" + ".join(f"{_p(c)}²" for c in v) + f" = {_t(n ** 2)}", f"|a| = {_t(n)}"]),
             _step("各成分を大きさで割る", [f"{_vt(v)} / {_t(n)} = {_vt(u)}"])]
    ok = sp.simplify(sum(c * c for c in u) - 1) == 0
    return Tool(answer=f"$${_vl(u)}$$ です（$\\frac{{\\boldsymbol{{a}}}}{{|\\boldsymbol{{a}}|}}$）。",
                method="同じ向きで大きさ 1 のベクトル（単位ベクトル）は、$\\boldsymbol{a}$ をその大きさ $|\\boldsymbol{a}|$ で割って求めます。",
                steps=steps, why="正の数で割っても向きは変わらず、大きさだけが 1 になります。",
                check=f"求めたベクトルの成分の 2 乗の和は 1 になる" if ok else "", ok=ok, echo=f"\\boldsymbol{{a}} = {_vl(v)}")


def solve_param(condition: str, vectors, param: str = "k") -> Tool:
    """文字を含むベクトルの条件：dependent（1 次従属）／ perpendicular（垂直）／ parallel（平行）になる文字の値。"""
    sym = sp.Symbol(param)
    V = [[sp.sympify(str(c).replace("−", "-"), locals={param: sym}) for c in v] for v in vectors]
    steps = []
    if condition == "perpendicular":
        if len(V) != 2:
            raise ValueError("need 2 vectors")
        expr = sp.expand(sum(x * y for x, y in zip(*V)))
        steps.append(_step("垂直 ⇔ 内積が 0（どちらも 0 ベクトルでない）", [" + ".join(f"{_p(x)}×{_p(y)}" for x, y in zip(*V)) + f" = {_t(expr)}"]))
        what, why = "垂直", "0 でない 2 つのベクトルが垂直になるのは、内積が 0 のときです。"
    elif condition in ("dependent", "parallel") and len(V) < len(V[0]):
        # ベクトルの本数が次元より少ない（空間の 2 本など）：1 次従属 ⇔ 並べた行列の、本数 × 本数 の小行列式がすべて 0
        M = sp.Matrix(V).T
        k = M.cols
        from itertools import combinations
        minors = [sp.expand(M.extract(list(rows), list(range(k))).det()) for rows in combinations(range(M.rows), k)]
        eqs = [m for m in minors if m != 0]
        sols = sp.solve(eqs, sym, dict=True) if eqs else []
        vals = sorted({sp.nsimplify(d[sym]) for d in sols if sym in d}, key=lambda x: float(x))
        steps.append(_step(f"ベクトルを列に並べ、{k} 次の小行列式を全部 0 にする", [f"{_t(m)} = 0" for m in minors], _ml(M)))
        if not vals:
            return Tool(answer=f"どんな ${param}$ でも 1 次独立です（小行列式がすべて 0 になる ${param}$ はありません）。",
                        method="ベクトルを列に並べた行列の小行列式がすべて 0 になるかを、文字の式で調べます。", steps=steps,
                        why="本数が次元より少ないときは行列式が使えないので、階数が本数より小さくなる条件（小行列式がすべて 0）で判定します。", ok=True)
        ok = all(all(sp.simplify(m.subs(sym, x)) == 0 for m in minors) for x in vals)
        vt = ",\\ ".join(_l(x) for x in vals)
        return Tool(answer=f"${param} = {vt}$ のとき 1 次従属、それ以外のとき 1 次独立です。",
                    method="ベクトルを列に並べた行列の小行列式がすべて 0 になる文字の値を求めます（その値のときだけ 1 次従属）。", steps=steps,
                    why="2 本のベクトルなら、1 次従属は「一方が他方のスカラー倍（平行）」と同じで、成分の比がそろう条件になります。",
                    check=f"{param} = " + ", ".join(_t(x) for x in vals) + " を代入すると、小行列式がすべて 0 になる" if ok else "", ok=ok)
    elif condition in ("dependent", "parallel"):
        M = sp.Matrix(V).T
        if M.rows != M.cols:
            raise ValueError("square only")
        expr = sp.expand(M.det())
        steps.append(_step("ベクトルを列に並べた行列の行列式", [f"= {_t(expr)}"], _ml(M)))
        what = "1 次従属" if condition == "dependent" else "平行（1 次従属）"
        why = "ベクトルを並べた正方行列の行列式が 0 になるのは、ベクトルが 1 次従属のときです（定理4.2）。"
    else:
        raise ValueError(condition)
    sols = sp.solve(sp.Eq(expr, 0), sym)
    if not sols:
        raise ValueError("no solution")
    steps.append(_step(f"{_t(expr)} = 0 を解く", [f"{param} = " + ", ".join(_t(x) for x in sols)]))
    ok = all(sp.simplify(expr.subs(sym, x)) == 0 for x in sols)
    vals = ",\\ ".join(_l(x) for x in sols)
    return Tool(answer=f"${param} = {vals}$ のとき{what}になります" + ("（並べた行列の行列式が 0）。" if condition != "perpendicular" else "。"),
                method=("内積を文字の式で計算して、0 になる値を求めます。" if condition == "perpendicular"
                        else "ベクトルを列に並べた行列の行列式を文字の式で計算し、0 になる値を求めます。"),
                steps=steps, why=why, check=f"{param} = " + ", ".join(_t(x) for x in sols) + " を代入すると 0 になる" if ok else "", ok=ok)


def norm_from_angle(norm_a, norm_b, angle_deg, expr: str = "a+b") -> Tool:
    """|a|, |b|, なす角から |αa + βb|（|αa+βb|² = α²|a|² + 2αβ a·b + β²|b|²）。"""
    na, nb, th = _q(norm_a), _q(norm_b), sp.pi * _q(angle_deg) / 180
    m = re.fullmatch(r"\s*([+-]?\s*\d*)\s*a\s*([+-])\s*(\d*)\s*b\s*", expr.replace("−", "-").replace(" ", ""))
    if not m:
        raise ValueError(f"cannot parse {expr}")
    al = _q((m.group(1) or "1").replace("+", "") if m.group(1) not in ("-", "+-") else "-1")
    be = _q(m.group(3) or "1") * (-1 if m.group(2) == "-" else 1)
    dot = sp.simplify(na * nb * sp.cos(th))
    sq = sp.simplify(al ** 2 * na ** 2 + 2 * al * be * dot + be ** 2 * nb ** 2)
    val = sp.sqrt(sq)
    steps = [_step("内積を求める：a·b = |a||b|cos θ", [f"a·b = {_t(na)} × {_t(nb)} × cos {_t(_q(angle_deg))}° = {_t(dot)}"]),
             _step("大きさの 2 乗を展開する", [f"|{expr}|² = {_t(al ** 2)}|a|² + {_t(2 * al * be)}(a·b) + {_t(be ** 2)}|b|²".replace("+ −", "− "),
                                              f"= {_t(al ** 2 * na ** 2)} + {_t(2 * al * be * dot)} + {_t(be ** 2 * nb ** 2)} = {_t(sq)}".replace("+ −", "− ")]),
             _step("平方根をとる", [f"|{expr}| = √{_t(sq)} = {_t(val)}"])]
    # 検算：具体的なベクトルで確かめる（a = (|a|, 0)、b = |b|(cos θ, sin θ)）
    a = sp.Matrix([na, 0]); b = sp.Matrix([nb * sp.cos(th), nb * sp.sin(th)])
    v = al * a + be * b
    ok = sp.simplify(sp.sqrt(v.dot(v)) - val) == 0
    shown = re.sub(r"(?<![a-zA-Z\\])([ab])(?![a-zA-Z])", r"\\boldsymbol{\1}", expr.replace(" ", ""))
    return Tool(answer=f"$$|{shown}| = {_l(val)}$$",
                method="大きさの 2 乗を内積で展開し、$\\boldsymbol{a}\\cdot\\boldsymbol{b} = |\\boldsymbol{a}||\\boldsymbol{b}|\\cos\\theta$ を代入します。",
                steps=steps, why="$|\\boldsymbol{v}|^2 = \\boldsymbol{v}\\cdot\\boldsymbol{v}$ なので、成分が分からなくても、大きさとなす角から計算できます。",
                check="a = (|a|, 0)、b = |b|(cos θ, sin θ) と成分を決めて計算しても同じ値になる" if ok else "", ok=ok)


def line_symmetric(point, direction) -> Tool:
    """点と方向ベクトル（x = p + t d）から (x − p₁)/d₁ = (y − p₂)/d₂ = (z − p₃)/d₃。"""
    p, d = [_q(c) for c in point], [_q(c) for c in direction]
    if len(p) != 3 or len(d) != 3 or any(c == 0 for c in d):
        raise ValueError("need 3D with nonzero direction components")
    def part(name, p0, d0):
        num = name if p0 == 0 else (f"{name} - {_l(p0)}" if p0 > 0 else f"{name} + {_l(-p0)}")
        return f"\\frac{{{num}}}{{{_l(d0)}}}"
    eq = " = ".join(part(n, p0, d0) for n, p0, d0 in zip(_XYZ, p, d))
    steps = [_step("それぞれの式を t について解く", [f"t = ({n} − {_p(p0)}) / {_p(d0)}" for n, p0, d0 in zip(_XYZ, p, d)]),
             _step("3 つとも同じ t なので等号でつなぐ", [])]
    ok = True
    return Tool(answer=f"$${eq}$$", method="パラメータ表示 $x = p_1 + td_1,\\ y = p_2 + td_2,\\ z = p_3 + td_3$ の各式を $t$ について解き、等号でつなぎます。",
                steps=steps, why="どの式から求めた t も同じ値なので、3 つの式は等しくなります（方向ベクトルの成分が 0 のときは、その座標は一定になるので別に書きます）。",
                check=f"t = 0 の点 {_vt(p)} を代入すると、どの分数も 0 になる", ok=ok)


def system_matrix_form(coefficients, rhs) -> Tool:
    """連立 1 次方程式を Ax = b の形にし、係数行列と拡大係数行列を示す。"""
    A = sp.Matrix([[_q(c) for c in row] for row in coefficients])
    b = sp.Matrix([_q(c) for c in rhs])
    if A.rows != b.rows:
        raise ValueError("size")
    names = _XYZ[:A.cols] if A.cols <= 3 else [f"x_{i + 1}" for i in range(A.cols)]
    x = "\\begin{pmatrix}" + " \\\\ ".join(names) + "\\end{pmatrix}"
    Ab = A.row_join(b)
    eqs = [f"{_lin(list(A.row(i)), names)} = {_l(b[i])}" for i in range(A.rows)]
    steps = [_step("係数を行列に、未知数を列ベクトルに、右辺を列ベクトルにする", eqs),
             _step("係数行列 A（左辺の係数だけ）", [], _ml(A)), _step("拡大係数行列 (A | b)（右に右辺の列を付ける）", [], _ml(Ab))]
    return Tool(answer=f"$${_ml(A)}{x} = {_vl(list(b))}$$ と書けます。係数行列は $A = {_ml(A)}$、拡大係数行列は $(A \\mid \\boldsymbol{{b}}) = {_ml(Ab)}$ です。",
                method="連立 1 次方程式は $A\\boldsymbol{x} = \\boldsymbol{b}$（$A$ は係数行列）と書けます。",
                steps=steps, why="行列とベクトルの積の各成分が、それぞれの式の左辺になります。掃き出し法では拡大係数行列を変形します。",
                check="行列とベクトルの積を計算すると、もとの各式の左辺に戻る", ok=True)


def cross_independence(a, b) -> Tool:
    """a, b と a × b の 3 本が 1 次独立か（行列式 = |a × b|² なので、a, b が平行でなければ独立）。"""
    a, b = [_q(c) for c in a], [_q(c) for c in b]
    c = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    M = sp.Matrix([a, b, c]).T
    d = sp.simplify(M.det())
    steps = [_step("外積 a × b を計算する", [f"a × b = {_vt(c)}"]),
             _step("3 本を列に並べた行列の行列式を計算する", [f"= {_t(d)}"], _ml(M))]
    ok = sp.simplify(d - sum(x * x for x in c)) == 0
    res = "1 次独立" if d != 0 else "1 次従属"
    return Tool(answer=f"$\\boldsymbol{{a}} \\times \\boldsymbol{{b}} = {_vl(c)}$ で、3 本を並べた行列の行列式は ${_l(d)}$ なので、{res}です。",
                method="外積を求め、3 本を列に並べた行列の行列式が 0 かどうかで判定します（定理4.2）。", steps=steps,
                why="行列式は |a × b|² と等しく、a, b が平行でなければ 0 になりません。外積は a, b の両方に垂直なので、a, b の平面から飛び出す向きになります。",
                check=f"行列式 {_t(d)} は |a × b|² = {_t(sum(x * x for x in c))} と一致する" if ok else "", ok=ok)


def span_basis(vectors) -> Tool:
    """⟨a1, …, ar⟩ の基底と次元：列に並べて掃き出し、先頭の 1 がある列のもとのベクトルを選ぶ。"""
    V = [[_q(c) for c in v] for v in vectors]
    M = sp.Matrix(V).T
    R, piv = M.rref()
    basis = [V[j] for j in piv]
    steps = [_step("ベクトルを列に並べて掃き出す", [], _ml(R)),
             _step("先頭の 1 がある列を選ぶ", [f"{', '.join(f'{j + 1} 番目' for j in piv)}（階数 {len(piv)}）"]),
             _step("その列のもとのベクトルが基底", [", ".join(_vt(v) for v in basis)])]
    rest = [j for j in range(len(V)) if j not in piv]
    ok = sp.Matrix(basis).T.rank() == len(piv) == M.rank()
    return Tool(answer=f"基底の 1 つは $${',\\ '.join(_vl(v) for v in basis)}$$ で、次元は {len(piv)} です。",
                method="ベクトルを列に並べた行列を掃き出し、先頭の 1 がある列に対応するもとのベクトルを選びます（階数が次元）。",
                steps=steps, why=("先頭の 1 がない列のベクトルは、選んだベクトルの 1 次結合で表せるので、張る空間を変えずに取り除けます。"
                                  + (f"ここでは {', '.join(f'{j + 1} 番目' for j in rest)} のベクトルが取り除けます。" if rest else "")),
                check=f"選んだ {len(piv)} 本を並べた行列の階数も {len(piv)}（1 次独立）" if ok else "", ok=ok)


def kernel_image(A) -> Tool:
    """f(x) = Ax の核 ker f と像 Im f（次元と基底）。"""
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    R, piv = M.rref()
    r = len(piv)
    ker = [v * sp.lcm([sp.fraction(c)[1] for c in v]) for v in M.nullspace()]
    im = [M.col(j) for j in piv]
    steps = [_step("掃き出して階段形にし、階数を求める", [f"階数 = {r}（0 でない行の数）"], _ml(R)),
             _step("dim Im f = 階数、dim ker f = 列の数 − 階数", [f"dim Im f = {r}", f"dim ker f = {M.cols} − {r} = {M.cols - r}"]),
             _step("ker f の基底：Ax = 0 の解をパラメータのベクトルで表す", [", ".join(_vt(list(v)) for v in ker) or "（0 だけ）"]),
             _step("Im f の基底：階段形で先頭の 1 がある列を、もとの行列から取る", [", ".join(_vt(list(v)) for v in im)])]
    ok = all((M * v).is_zero_matrix for v in ker) and r + len(ker) == M.cols
    kb = ",\\ ".join(_vl(list(v)) for v in ker) or "\\boldsymbol{0}"
    ib = ",\\ ".join(_vl(list(v)) for v in im)
    return Tool(answer=f"$\\dim \\mathrm{{Ker}}\\, f = {M.cols - r}$、$\\dim \\mathrm{{Im}}\\, f = {r}$ です。基底の 1 つは、Ker f が $${kb}$$ Im f が $${ib}$$ です。",
                method="行列を掃き出して階数を求め、核（$A\\boldsymbol{x} = \\boldsymbol{0}$ の解）と像（列ベクトルの 1 次結合）の基底を読み取ります。",
                steps=steps, why="Im f は A の列ベクトルで張られるので、その次元は階数です。Ker f は Ax = 0 の解の全体で、自由に選べる未知数の数（列の数 − 階数）が次元になります（次元定理）。",
                check=f"Ker f の基底を A に掛けると 0 になり、{r} + {len(ker)} = {M.cols}（列の数）が成り立つ" if ok else "", ok=ok,
                echo=f"A = {_ml(M)}")


# ---------------------------------------------------------------------------
# モデルに選ばせる（どの計算か・入力の数だけ）
# ---------------------------------------------------------------------------

TOOLS = {
    "vector_expr": (vector_expr, "ベクトルの式の計算（2a − 3b、a + b、|b − a| など）。args: {\"vectors\": {\"a\": [2,-1,3], \"b\": [1,4,-2]}, \"expr\": \"2a-3b\", \"norm\": false}（大きさを聞かれたら norm: true）"),
    "angle": (angle, "2 つのベクトルのなす角。args: {\"a\": [1,0,1], \"b\": [0,1,1]}"),
    "plane_point_normal": (plane_point_normal, "点と法線ベクトルから平面の方程式。args: {\"point\": [1,-2,3], \"normal\": [2,1,-1]}"),
    "plane_three_points": (plane_three_points, "3 点を通る平面の方程式。args: {\"p1\": [..], \"p2\": [..], \"p3\": [..]}"),
    "line_plane_intersection": (line_plane_intersection, "直線（点と方向ベクトル）と平面 ax+by+cz=d の交点。args: {\"point\": [1,0,2], \"direction\": [2,-1,3], \"plane\": [a,b,c,d]}"),
    "transform": (transform, "1 次変換の表現行列・合成・点の像。args: {\"sequence\": [\"rot:90\", \"refl_x\"]（行う順。先にする変換が先頭）, \"point\": [1,2] または null, \"matrix\": [[2,1],[1,3]] または null（行列で与えられた変換）, \"preimage\": null（「像が (4,1) になる元の点」を聞かれたら [4,1]。このとき point は null）}。"
                  "使える変換：rot:角度（原点のまわりの回転、度）、refl_x（x 軸に関して対称）、refl_y、refl_origin、refl_yx（直線 y=x）、refl_y-x、scale:k、"
                  "空間：refl_xy（xy 平面に関して対称）、refl_yz、refl_zx、refl_origin3、rot_x:角度、rot_y:角度、rot_z:角度"),
    "matrix_expr": (matrix_expr, "行列の式（2A−3B、AB−BA、A^2、(A+B)^2、行ベクトル×列ベクトル など）。args: {\"matrices\": {\"A\": [[1,0,2],[-1,3,1]], \"B\": [[0,1,1],[2,0,-1]]}, \"expr\": \"2A-3B\"}（複数なら \"AB, BA\"。1 行の行列も 1 列の行列も [[…]] で書く）"),
    "matrix_from_images": (matrix_from_images, "基本ベクトルの像から表現行列（(1,0)→(2,1)、(0,1)→(−1,3) など）。args: {\"images\": [[2,1],[-1,3]]}（e1 の像、e2 の像の順）"),
    "triple_product": (triple_product, "スカラー三重積 (a×b)·c と行列式・体積。args: {\"a\": [..], \"b\": [..], \"c\": [..]}"),
    "cofactor": (cofactor, "行列の (i, j) 余因子 1 つ。args: {\"A\": [[1,2,3],[4,5,6],[7,8,10]], \"i\": 1, \"j\": 2}"),
    "complex_calc": (complex_calc, "複素数の計算（(1+i)^6、(2+3i)(1-i)、1/(1+i) など）。args: {\"expr\": \"(1+i)^6\", \"polar\": false}（極形式で答えるよう聞かれたら polar: true。z, w が与えられたら式に代入して書く）"),
    "conic": (conic, "2 次曲線の式 a x^2 + (xy の係数) xy + c y^2 + d x + e y + f = 0 の種類と標準形。args: {\"x2\": 1, \"xy\": 0, \"y2\": 4, \"x\": -2, \"y\": 8, \"c\": 1}（右辺を 0 にした形の係数）"),
    "conic_from_foci": (conic_from_foci, "焦点から 2 次曲線の式。args: {\"kind\": \"ellipse\"|\"hyperbola\"|\"parabola\", \"c\": 3（焦点 (±c, 0)。放物線は焦点 (c, 0)、準線 x = −c）, \"value\": 10（楕円は距離の和、双曲線は距離の差。放物線は null）, \"axis\": \"x\"}"),
    "unit_vector": (unit_vector, "同じ向きで大きさ 1 のベクトル（単位ベクトル）。args: {\"a\": [3,-4]}"),
    "solve_param": (solve_param, "文字を含むベクトルが 1 次従属・垂直・平行になる文字の値。文字を含む行列の行列式が 0 になる値も、行をベクトルとして dependent で渡す。args: {\"condition\": \"dependent\"|\"perpendicular\"|\"parallel\", \"vectors\": [[1,2],[3,\"k\"]], \"param\": \"k\"}"),
    "norm_from_angle": (norm_from_angle, "大きさとなす角が分かっている 2 つのベクトルの式の大きさ（|a+2b| など）。args: {\"norm_a\": 1, \"norm_b\": 2, \"angle_deg\": 60, \"expr\": \"a+2b\"}"),
    "line_symmetric": (line_symmetric, "空間の直線のパラメータ表示（点と方向ベクトル）から (x−p)/a = (y−q)/b = (z−r)/c の形。args: {\"point\": [1,0,3], \"direction\": [2,-1,1]}（x=1+2t, y=−t, z=3+t なら point は t=0 の点、direction は t の係数）"),
    "system_matrix_form": (system_matrix_form, "連立 1 次方程式を行列で書く（Ax=b、係数行列、拡大係数行列）。args: {\"coefficients\": [[1,2],[3,-1]], \"rhs\": [5,1]}"),
    "cross_independence": (cross_independence, "a, b と a×b の 3 本が 1 次独立か。args: {\"a\": [1,2,0], \"b\": [0,1,1]}"),
    "span_basis": (span_basis, "ベクトルで張られる部分空間 ⟨a1, …, ar⟩ の基底と次元。args: {\"vectors\": [[1,2,1],[2,4,2],[0,1,1]]}"),
    "kernel_image": (kernel_image, "行列 A で表される線形写像 f(x) = Ax の核 Ker f と像 Im f の次元・基底。args: {\"A\": [[1,2,3],[2,4,6]]}"),
    "subspace_basis": (subspace_basis, "条件の式で表された部分空間の基底と次元。args: {\"equations\": [[1,-1,2]]（各式の係数。右辺は 0）, \"n\": 3}"),
}

SYSTEM = """あなたは、線形代数の質問を読んで「コードが計算できる計算か」を判定し、計算に必要な数を書き出す係です。計算はしません。
次の計算のどれかにぴったり当てはまるときだけ、その名前と入力（args）を書きます。当てはまらない、理由や意味を聞く質問、
行列式・逆行列・固有値・連立方程式・階数・行列の積などの行列の計算（別の係が扱う）は "none" にします。
入力の数は質問に書かれた数だけを使い、自分で計算した数を入れません（ただし 0 や、式を右辺 0 に移したときの符号の反転はよい）。

使える計算:
""" + "\n".join(f"- {k}: {v[1]}" for k, v in TOOLS.items())

SCHEMA = {"type": "object", "properties": {"tool": {"type": "string", "enum": ["none", *TOOLS]}, "args": {"type": "object"}},
          "required": ["tool", "args"]}

# 計算になりそうな質問（数があって、求める言い方）。理由・意味の質問はモデルに選ばせない
_NUMS = re.compile(r"\d|[(（]\s*[-−]?\d")
_ASK = re.compile(r"求め|計算|は？|は\?|いくつ|出したい|求めたい|知りたい|どうなる|かけると|掛けると|行列で書|行列で表|1次独立[？?]|独立[？?]|の形に|ker|Ker|Im|核|像|なに[？?]|何[？?]|になる\s*[a-zA-Z]|ってなに|って何|どこ|どんな曲線|どんな図形|基底|次元|なす角|角度|方程式|式は|交点|移る|移され|像|余因子|表現行列|を出して|教えて")
_CONCEPT = re.compile(r"なんで|なぜ|どうして|理由|どういう(?:こと|意味)|意味|って何|とは|どうやって|どうすれば|方法|手順|やり方|求め方")


_HOW = re.compile(r"どうやって|どうすれば|どうする|方法|手順|やり方|求め方|出し方")
# 具体的なデータ（ベクトル・行列・数の入った式・パラメータ表示）がある
_CONCRETE = re.compile(r"[(（\[⟨]\s*[-−]?\d+\s*[,，]|[=＝]\s*[-−]?\d|\d\s*[a-z]\s*[+\-−=]|[a-z]\s*=\s*[-−]?\d")


def looks_like(text: str) -> bool:
    t = unicodedata.normalize("NFKC", text or "")
    if not _NUMS.search(t) or re.search(r"なんで|なぜ|どうして|理由|どういう(?:こと|意味)|意味|って何|とは", t):
        return False
    if _HOW.search(t):
        # 「どうやって出すの？」でも、具体的な数のデータがあれば、その問題を手順つきで解いて見せる
        return bool(_CONCRETE.search(t))
    return bool(_ASK.search(t))


def _numbers(obj) -> list[str]:
    out = []
    if isinstance(obj, dict):
        for v in obj.values():
            out += _numbers(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += _numbers(v)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.append(str(Fraction(obj).limit_denominator(1000)))
    elif isinstance(obj, str):
        out += re.findall(r"\d+(?:/\d+)?", obj)
    return out


def numbers_from_question(args: dict, text: str) -> list[str]:
    """入力の数のうち、質問に無いもの（0・1・2 と、その符号違いは許す）。"""
    have = set(re.findall(r"\d+(?:/\d+)?", unicodedata.normalize("NFKC", text or "").replace("−", "-")))  # ⁶ → 6
    bad = []
    for n in _numbers(args):
        n = n.lstrip("-")
        if n in have or n in ("0", "1", "2"):
            continue
        bad.append(n)
    return bad


SYSTEM_PART = SYSTEM.replace(
    "次の計算のどれかにぴったり当てはまるときだけ、その名前と入力（args）を書きます。当てはまらない、理由や意味を聞く質問、\n"
    "行列式・逆行列・固有値・連立方程式・階数・行列の積などの行列の計算（別の係が扱う）は \"none\" にします。",
    "質問の中に、質問に書かれた具体的な数で計算できる部分があれば、意味や理由を聞く質問でも、その計算部分を次の中から 1 つ選んで入力（args）を書きます\n"
    "（例：「逆ベクトルってなに？ a=(4,−1) だと −a は？」→ vector_expr で −a）。数が書かれていない・どれにも当てはまらないときは \"none\"。")


def pick(llm, text: str, part: bool = False) -> dict | None:
    """{tool, args} か None。part=True なら、意味・理由の質問の中の計算部分も選ぶ（説明に付ける「この問題の計算」用）。"""
    data = llm.json("calc_tool", SYSTEM_PART if part else SYSTEM, f"質問: {text}", schema_name="calc_tool", schema=SCHEMA, max_tokens=400)
    tool = (data or {}).get("tool")
    if tool not in TOOLS:
        return None
    return {"tool": tool, "args": data.get("args") or {}}


def run(choice: dict) -> Tool:
    fn = TOOLS[choice["tool"]][0]
    return fn(**choice["args"])



# ---------------------------------------------------------------------------
# 説明の回答に付ける「この問題の計算」
# 説明文には数を書かせないので、質問に具体的な数があると、一般の式で止まって質問の数に当てはめていなかった
# （4 つ目の 60 問：「a=(4,−1) だと −a は？」「z=1+2i のとき z²−2z+5 は？」に一般形だけ）。
# 質問のデータで計算できるものは、この道具で解いてコードが付ける
# ---------------------------------------------------------------------------

def has_data(text: str) -> bool:
    t = unicodedata.normalize("NFKC", text or "")
    return bool(_CONCRETE.search(t) or "[[" in t or re.search(r"\d\s*[+\-−]\s*\d*\s*i(?![a-zA-Z])", t))


def block(tool: Tool) -> str:
    """道具の結果を本文の下に付ける形（答え・方針・手順・理由・検算）。"""
    marks = "①②③④⑤⑥⑦⑧⑨⑩"
    lines = ["**この問題の計算**（数はシステムが計算）", "", tool.answer, "", tool.method]
    for i, st in enumerate(tool.steps):
        label = re.sub(r"^[①-⑩]\s*", "", st["label"])
        lines.append("")
        lines.append(f"{marks[i] if i < len(marks) else str(i + 1) + '.'} {label}" + (f"：{'、'.join(st['ops'])}" if st["ops"] else ""))
        if st.get("after_latex"):
            lines += ["", f"$${st['after_latex']}$$"]
    if tool.why:
        lines += ["", tool.why]
    if tool.check:
        lines += ["", f"（検算：{tool.check}）"]
    return "\n".join(lines).strip()
