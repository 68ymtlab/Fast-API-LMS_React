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
from sympy.matrices.exceptions import NonInvertibleMatrixError

from .calc_text import STEPS_MARK

I = sp.I


# ---------------------------------------------------------------------------
# 表示
# ---------------------------------------------------------------------------

def _exact(x: float):
    """小数で書かれた入力を厳密な数に（0.5 → 1/2、1.4142135… → √2、4.2426406… → 3√2）。決まらなければ None。
    √2 を小数で書いた計算を、近い分数（1393/985）にして「質問に無い数」として捨てていた（5 つ目の 60 問：45° 回転の元の点）。
    桁の少ない小数（1.414）は √2 と決めない（分数 707/500 のまま。質問に無い数として使われない）。"""
    f = Fraction(x).limit_denominator(1000)
    if abs(float(f) - x) < 1e-12:
        return sp.Rational(f.numerator, f.denominator)
    for n in (2, 3, 5, 6, 7):
        r = Fraction(x / float(sp.sqrt(n))).limit_denominator(100)
        if abs(float(r) * float(sp.sqrt(n)) - x) < 1e-9:
            return sp.Rational(r.numerator, r.denominator) * sp.sqrt(n)
    return None


def _q(x) -> sp.Expr:
    """入力の数（"3/4"、"-2"、"√2"、"3√2" など）を sympy の数に。"""
    if isinstance(x, (int, float)):
        if isinstance(x, float) and not x.is_integer():
            v = _exact(x)
            if v is None:
                raise ValueError(f"inexact number {x}")
            return v
        return sp.nsimplify(x, rational=True)
    s = str(x).strip().replace("−", "-").replace("ー", "-").replace("√", "sqrt").replace("π", "pi")
    s = re.sub(r"sqrt\s*(\d+)", r"sqrt(\1)", s)
    s = re.sub(r"(?<=[\d)])\s*(?=sqrt|pi)", "*", s)  # 3√2 は 3×√2
    # 虚数単位 i（固有値 2+2i）。文字の i として読み「2i + 2 >= 0」の比較で失敗していた（7 つ目の 300 問 i202）
    s = re.sub(r"(?<=[\d)])\s*(?=i(?![A-Za-z]))", "*", s)
    s = re.sub(r"(?<![A-Za-z])i(?![A-Za-z])", "I", s)
    v = sp.sympify(s, locals={"sqrt": sp.sqrt, "pi": sp.pi, "I": sp.I})
    return sp.nsimplify(v, rational=True) if not v.has(sp.I) else sp.expand(v)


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
        if not c.is_number:  # 文字の係数（ax、(a+1)y）：符号は決められないので + でつなぐ
            out.append(("+", f"{_l(c)}{n}" if c.is_Symbol else f"({_l(c)}){n}"))
            continue
        mag = "" if abs(c) == 1 else (f"\\left({_l(abs(c))}\\right)" if sp.nsimplify(abs(c)).is_Add else _l(abs(c)))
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


def _a_minus_lam(lv, name: str = "A") -> str:
    """A − λE を、λ の符号に合わせて書く（λ = −1 → A + E、λ = 2 → A − 2E、λ = 0 → A）。"""
    lv = sp.sympify(lv)
    if lv == 0:
        return name
    neg = lv.could_extract_minus_sign()
    a = -lv if neg else lv
    return f"{name} {'+' if neg else '−'} {'' if a == 1 else _p(a)}E"


def _nonlinear_example(F, n: int, fname: str, tup) -> list:
    """線形でない写像の、数の反例の段（スカラー倍 → 和の順に、値が本当に違う組を探す）。無ければ []。"""
    def differs(a, b):
        # 定義されない点（0 で割る）は反例にしない（zoo − zoo が nan になり「等しくない」と出した：Opus のレビュー）
        if any(sp.sympify(x).has(sp.zoo, sp.oo, -sp.oo, sp.nan) for x in list(a) + list(b)):
            return False
        return any(sp.simplify(x - y) != 0 for x, y in zip(a, b))
    basis = [[1 if i == j else 0 for i in range(n)] for j in range(n)]
    vecs = basis + [[1] * n, [i + 1 for i in range(n)]]
    for v in vecs:
        for c in (2, -1, 3):
            a, b = F([c * x for x in v]), [sp.expand(c * x) for x in F(v)]
            if differs(a, b):
                return [_step(f"数で確かめる：v = {tup(v)}、c = {c} のとき、{fname}(cv) と c{fname}(v)",
                              [f"{fname}(cv) = {tup(a)}", f"c{fname}(v) = {tup(b)}", "等しくない"])]
    for u in vecs:
        for v in vecs:
            a, b = F([x + y for x, y in zip(u, v)]), [sp.expand(x + y) for x, y in zip(F(u), F(v))]
            if differs(a, b):
                return [_step(f"数で確かめる：u = {tup(u)}、v = {tup(v)} のとき、{fname}(u + v) と {fname}(u) + {fname}(v)",
                              [f"{fname}(u + v) = {tup(a)}", f"{fname}(u) + {fname}(v) = {tup(b)}", "等しくない"])]
    return []


def _step(label, ops=(), after=None, detail=None, answer=False, independent=False) -> dict:
    """手順の 1 段。detail は段の中の小さな段 [{text, expr, value}]（成分ごとの式など。画面で「細かく見る」で開く。ヒントでは
    value を伏せて式だけ見せられる）。answer は、この段の結果が答え（の一部）であること（AB と BA を両方聞かれたときの AB の段：
    最後の段だけを答えとして伏せると、ヒントの 1 段目で AB が見えた。2026-12-21 の手元の確認）。independent は、小さな段の式が
    与えられた行列だけから作られていること（ヒントで、前の段の値を伏せたままでも式を見せてよい：AB と BA の BA）。"""
    st = {"id": "", "label": label, "ops": list(ops), "after_latex": after}
    if detail:
        st["detail"] = list(detail)
        if independent:
            st["independent"] = True
    if answer:
        st["answer"] = True
    return st


def _detail_ok(detail: list[dict], R) -> list[dict]:
    """成分ごとの小さな段の値が、段の結果の行列と同じ並びで一致するときだけ使う（一致しなければ出さない）。
    「2*3*A」の * を消して 23A と読み、69 の式を出していた（2026-12-21 astra6.3 のレビュー）。"""
    try:
        R = sp.Matrix(R)
        want = [_l(sp.simplify(R[i, j])) for i in range(R.rows) for j in range(R.cols)]
    except Exception:  # noqa: BLE001
        return []
    return detail if detail and [d.get("value") for d in detail] == want else []


def _pl(x) -> str:
    """積の式に入れる数（負の数・分数・式はかっこで囲む）。"""
    t = _l(x)
    return f"\\left({t}\\right)" if (t.startswith("-") or "frac" in t or re.search(r"[+\\-]", t[1:])) else t


def _row_tex(M, i) -> str:
    return "(" + ",\\ ".join(_l(M[i, k]) for k in range(M.cols)) + ")"


def _col_tex(M, j) -> str:
    return "(" + ",\\ ".join(_l(M[k, j]) for k in range(M.rows)) + ")"


def _prod_detail(L, R, ln: str = "左の行列", rn: str = "右の行列", limit: int = 36) -> list[dict]:
    """積 LR の成分ごとの計算：(i, j) 成分 = L の i 行目と R の j 列目の、同じ順番の数どうしを掛けて足す。
    2026-12-21 の手元の確認（問 1・問 4）：積の段が結果の行列だけで、できない学生には 1 マスも再現できなかった。"""
    if L.cols != R.rows or L.rows * R.cols > limit:
        return []
    out = []
    for i in range(L.rows):
        for j in range(R.cols):
            expr = " + ".join(f"{_pl(L[i, k])} \\times {_pl(R[k, j])}" for k in range(L.cols))
            val = sp.simplify(sum(L[i, k] * R[k, j] for k in range(L.cols)))
            where = f"{i + 1} 番目の成分" if R.cols == 1 else f"({i + 1}, {j + 1}) 成分"
            right = f"{rn} の {j + 1} 列目 ${_col_tex(R, j)}$" if R.cols > 1 else f"{rn} ${_col_tex(R, j)}$"
            out.append({"text": f"{where}：{ln} の {i + 1} 行目 ${_row_tex(L, i)}$ と {right} の、同じ順番の数どうしを掛けて足す",
                        "expr": expr, "value": _l(val)})
    return out


_LC_TERM = re.compile(r"([+-]?)(\d+(?:/\d+)?)?([A-Z])")


def _lincomb_detail(t: str, M: dict, limit: int = 36) -> list[dict]:
    """和・差・スカラー倍（2A − 3B、A + B）の成分ごとの式：同じ位置の成分どうしで計算する。"""
    if not t or not re.fullmatch(r"[+-]?(?:\d+(?:/\d+)?)?[A-Z](?:[+-](?:\d+(?:/\d+)?)?[A-Z])+|[+-]?\d+(?:/\d+)?[A-Z]", t):
        return []
    terms = []
    for sg, k, nm in _LC_TERM.findall(t):
        if nm not in M:
            return []
        c = sp.Rational(k) if k else sp.Integer(1)
        terms.append((-c if sg == "-" else c, M[nm]))
    shape = terms[0][1].shape
    if any(X.shape != shape for _c, X in terms) or shape[0] * shape[1] > limit:
        return []
    out = []
    for i in range(shape[0]):
        for j in range(shape[1]):
            parts = []
            for n, (c, X) in enumerate(terms):
                mag = -c if c < 0 else c
                body = _pl(X[i, j]) if mag == 1 else f"{_l(mag)} \\times {_pl(X[i, j])}"
                parts.append(("- " if c < 0 else ("" if n == 0 else "+ ")) + body)
            val = sum(c * X[i, j] for c, X in terms)
            out.append({"text": f"({i + 1}, {j + 1}) 成分：それぞれの行列の ({i + 1}, {j + 1}) 成分で計算する", "expr": " ".join(parts), "value": _l(val)})
    return out


def _det2_detail(R, name: str = "A") -> list[dict]:
    """2 次の行列式 ad − bc の当てはめ。"""
    if R.shape != (2, 2):
        return []
    a, b, c, d = R[0, 0], R[0, 1], R[1, 0], R[1, 1]
    return [{"text": f"$|{name}| = ad - bc$（左上×右下 − 右上×左下）", "expr": f"{_pl(a)} \\times {_pl(d)} - {_pl(b)} \\times {_pl(c)}",
             "value": _l(sp.expand(a * d - b * c))}]


def _inv2_detail(M, name: str = "A") -> list[dict]:
    """2 次の逆行列の公式の当てはめ：行列式 ad − bc → 左上と右下を入れかえ、右上と左下の符号を変える → 行列式で割る。
    2026-12-21 の手元の確認（問 4）：逆行列の段が「|C| = 2」と結果だけで、公式の当てはめが書かれていなかった。"""
    if M.shape != (2, 2):
        return []
    a, b, c, d = M[0, 0], M[0, 1], M[1, 0], M[1, 1]
    det = sp.simplify(a * d - b * c)
    if det == 0:
        return []
    adj = sp.Matrix([[d, -b], [-c, a]])
    return [
        {"text": f"行列式 $|{name}| = ad - bc$（左上×右下 − 右上×左下）", "expr": f"{_pl(a)} \\times {_pl(d)} - {_pl(b)} \\times {_pl(c)}", "value": _l(det)},
        {"text": "左上と右下を入れかえ、右上と左下は符号を変える", "expr": _ml(adj), "value": "", "result": True},
        {"text": f"全体を行列式 ${_l(det)}$ で割る（${_l(1 / det)}$ 倍する）", "hint_text": "全体を行列式で割る",
         "expr": f"\\frac{{1}}{{{_l(det)}}}{_ml(adj)}", "value": _ml(M.inv()), "result": True},
    ]


# ---------------------------------------------------------------------------
# ベクトル
# ---------------------------------------------------------------------------

_TERM = re.compile(r"([+-]?)\s*(\(?\s*-?\d+(?:/\d+)?\s*\)?)?\s*\*?\s*([a-zA-Z])(?:_?(\d))?")


_VEXPR_OK = re.compile(r"^[A-Za-z0-9+\-*/^()., @%]+$")
# 単位ベクトル unit(…) と大きさ norm(…)・|…|（「A から AB→ の向きに長さ 6 進んだ点」= a + 6 unit(b − a)。
# 式の中で使えず「unknown name」で捨て、別の量 |OA| を答えにしていた：5 つ目の 60 問）
_VFUNC = re.compile(r"(unit|norm)\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
# 外積 × と内積 ·（7 つ目の 300 問：「a × b」を * と読んで 3×1 どうしの積にし ShapeError で捨てた 4 問（i022・i026・i038・i295）、
# 「a·b」が読めず捨てた 1 問（i027）。どれも「確かめられなかった」になっていた）。× は @、· は % に置きかえて、
# * と同じ強さの左結合の演算として読む（2a × b は (2a) × b）
_CROSS = re.compile(r"×|\\times|⨯")
_DOT = re.compile(r"·|・|⋅|∙|\\cdot")


def _vprep(expr: str) -> str:
    e = str(expr).replace(" ", "").replace("　", "").replace("−", "-").replace("→", "")
    e = re.sub(r"\\(?:overrightarrow|vec|boldsymbol|mathbf)\{([A-Za-z0-9]+)\}", r"\1", e)
    e = _CROSS.sub("@", e)
    e = _DOT.sub("%", e)
    e = re.sub(r"\|([^|]+)\|", r"norm(\1)", e)
    return e


class _VCalc:
    """ベクトルの式を ast で読んで計算する（eval は使わない）。外積・内積・大きさ・単位ベクトルの計算は events に残し、手順に出す。"""

    FUNCS = ("unit", "norm", "cross", "dot")

    def __init__(self, V: dict, names: dict):
        self.V, self.names, self.events = V, names, []

    def src(self, node) -> str:
        import ast

        t = ast.unparse(node)
        for tok, n in self.names.items():
            t = re.sub(rf"\b{tok}\b", n, t)
        return t.replace(" @ ", " × ").replace(" % ", "·").replace("**", "^")

    def psrc(self, node) -> str:
        """手順の文での名前（b − a のような式は括弧でくくる：(b − a) × (c − a)）。"""
        import ast

        t = self.src(node)
        return f"({t})" if isinstance(node, ast.BinOp) else t

    def tex(self, node) -> str:
        """表示用の LaTeX（a × b → \\boldsymbol{a} \\times \\boldsymbol{b}、norm(…) → |…|）。"""
        import ast

        def wrap(n):
            t = self.tex(n)
            return f"({t})" if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)) else t

        if isinstance(node, ast.Expression):
            return self.tex(node.body)
        if isinstance(node, ast.Constant):
            return str(node.value)
        if isinstance(node, ast.Name):
            n = self.names.get(node.id, node.id)
            m = re.fullmatch(r"([a-z])(\d*)", n)
            if m:
                return f"\\boldsymbol{{{m.group(1)}}}" + (f"_{{{m.group(2)}}}" if m.group(2) else "")
            return f"\\overrightarrow{{{n}}}" if len(n) > 1 and n.isupper() else n
        if isinstance(node, ast.UnaryOp):
            return ("-" if isinstance(node.op, ast.USub) else "") + wrap(node.operand)
        if isinstance(node, ast.BinOp):
            op = type(node.op)
            if op is ast.Add:
                return f"{self.tex(node.left)} + {self.tex(node.right)}"
            if op is ast.Sub:
                return f"{self.tex(node.left)} - {wrap(node.right)}"
            if op is ast.Div:
                return f"\\frac{{{self.tex(node.left)}}}{{{self.tex(node.right)}}}"
            if op is ast.Pow:
                return f"{wrap(node.left)}^{{{self.tex(node.right)}}}"
            sym = {ast.Mult: " ", ast.MatMult: " \\times ", ast.Mod: " \\cdot "}.get(op, " ")
            return f"{wrap(node.left)}{sym}{wrap(node.right)}"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            a = [self.tex(x) for x in node.args]
            fn = node.func.id
            if fn == "norm" and len(a) == 1:
                return f"\\left|{a[0]}\\right|"
            if fn == "unit" and len(a) == 1:
                return f"\\frac{{{a[0]}}}{{\\left|{a[0]}\\right|}}"
            if fn in ("cross", "dot") and len(a) == 2:
                w = [wrap(x) for x in node.args]
                return f"{w[0]} {'\\times' if fn == 'cross' else '\\cdot'} {w[1]}"
        return self.src(node)

    def ev(self, node):
        import ast

        if isinstance(node, ast.Expression):
            return self.ev(node.body)
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return sp.Integer(node.value)
        if isinstance(node, ast.Name):
            if node.id not in self.V:
                raise ValueError("unknown name")
            return self.V[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = self.ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            a, b = self.ev(node.left), self.ev(node.right)
            ma, mb = isinstance(a, sp.MatrixBase), isinstance(b, sp.MatrixBase)
            op = type(node.op)
            if op in (ast.Add, ast.Sub):
                if ma != mb or (ma and a.shape != b.shape):
                    raise ValueError("vector plus number")
                return a + b if op is ast.Add else a - b
            if op is ast.Mult:
                if ma and mb:
                    raise ValueError("product of two vectors (use × or ·)")
                return a * b
            if op is ast.Div:
                if mb or b == 0:
                    raise ValueError("division by a vector")
                return a / b
            if op is ast.Pow and not ma and not mb:
                return a ** b
            if op is ast.MatMult:
                return self.call("cross", [a, b], [node.left, node.right])
            if op is ast.Mod:
                return self.call("dot", [a, b], [node.left, node.right])
            raise ValueError("operator")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.FUNCS and not node.keywords:
            return self.call(node.func.id, [self.ev(x) for x in node.args], node.args)
        raise ValueError(f"cannot parse ({type(node).__name__})")

    def call(self, fn: str, args: list, nodes: list):
        if fn in ("unit", "norm"):
            if len(args) != 1 or not isinstance(args[0], sp.MatrixBase):
                raise ValueError(f"{fn} needs a vector")
            v = args[0]
            n = sp.sqrt(v.dot(v))
            if n == 0:
                raise ValueError("zero vector")
            self.events.append(("norm", self.src(nodes[0]), v, n))
            return v / n if fn == "unit" else n
        if len(args) != 2 or not all(isinstance(a, sp.MatrixBase) for a in args) or args[0].shape != args[1].shape:
            raise ValueError(f"{fn} needs two vectors of the same size")
        u, w = args
        if fn == "cross":
            if len(u) != 3:
                raise ValueError("cross product needs 3D vectors")
            r = u.cross(w)
        else:
            r = u.dot(w)
        self.events.append((fn, tuple(self.psrc(n) for n in nodes[:2]), (u, w), r))
        return r


def _vcalc(expr: str, V: dict, want_tex: bool = False):
    """(値, events)。名前は 1 文字（数字の添字可）か、質問の名前（AB など）。want_tex なら (値, events, 左辺の LaTeX)。"""
    import ast

    e = _vprep(expr)
    if not _VEXPR_OK.match(e):
        raise ValueError(f"cannot parse {expr!r}")
    names = sorted(V, key=len, reverse=True)
    env, back = {}, {}
    for k, n in enumerate(names):
        tok = f"v{k}_"
        e = re.sub(rf"(?<![A-Za-z_]){re.escape(n)}(?![A-Za-z0-9_])", tok, e)
        env[tok] = sp.Matrix(V[n])
        back[tok] = n
    e = re.sub(r"(?<=[0-9)])(?=v\d+_|unit\(|norm\(|cross\(|dot\(|\()", "*", e)  # 2a、2(…)、6 unit(…) は掛け算
    e = re.sub(r"(?<=_)(?=v\d+_|\()", "*", e)  # 続け書き ab・a(…) は積として読む（ベクトルどうしの積は ev でエラー）
    rest = re.sub(r"v\d+_|(?:unit|norm|cross|dot)(?=\()", "", e)
    if re.search(r"[A-Za-z]", rest):
        raise ValueError("unknown name")
    try:
        tree = ast.parse(e.replace("^", "**"), mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"cannot parse {expr!r}") from exc
    c = _VCalc(env, back)
    v = c.ev(tree)
    return (v, c.events, c.tex(tree), _bars(c.src(tree))) if want_tex else (v, c.events)


def _bars(t: str) -> str:
    """手順の文では norm(…) を |…| と書く（括弧の対応を見て置きかえる）。"""
    while "norm(" in t:
        i = t.index("norm(")
        depth, j = 0, i + 4
        for j in range(i + 4, len(t)):
            depth += 1 if t[j] == "(" else -1 if t[j] == ")" else 0
            if depth == 0:
                break
        t = t[:i] + "|" + t[i + 5:j] + "|" + t[j + 1:]
    return t


def _veval(expr: str, V: dict):
    """ベクトルの式（2a − 3b、(3b − a)/2、A + (C − B)、a + 6 unit(b − a)、|b − a|、a × b、a·b など）を計算する。"""
    return _vcalc(expr, V)[0]


def _event_step(ev) -> dict:
    kind, src, vals, r = ev
    if kind == "norm":
        v = vals
        return _step(f"{src} の大きさを求める", [f"{src} = {_vt(list(v))}", " + ".join(f"{_p(c)}²" for c in v) + f" = {_t(v.dot(v))}",
                                               f"|{src}| = {_t(r)}"])
    (su, sw), (u, w) = src, vals
    if kind == "dot":
        return _step(f"内積 {su}·{sw} は、同じ番号の成分の積の和",
                     [f"{su} = {_vt(list(u))}、{sw} = {_vt(list(w))}",
                      " + ".join(f"{_p(x)}×{_p(y)}" for x, y in zip(u, w)) + f" = {_t(r)}"])
    ops = [f"{su} = {_vt(list(u))}、{sw} = {_vt(list(w))}"]
    for k, (i, j) in enumerate(((1, 2), (2, 0), (0, 1))):
        ops.append(f"{'xyz'[k]} 成分：{_p(u[i])}×{_p(w[j])} − {_p(u[j])}×{_p(w[i])} = {_t(r[k])}")
    return _step(f"外積 {su} × {sw} = (a₂b₃ − a₃b₂, a₃b₁ − a₁b₃, a₁b₂ − a₂b₁)", ops, _vl(list(r)))


def _vector_expr_events(vectors: dict, V: dict, expr: str, norm: bool, r, events) -> Tool:
    """外積・内積を含む式（a × b、a·b、|(b − a) × (c − a)|/2 など）。計算した外積・内積・大きさを順に手順に出す。"""
    steps = [_event_step(ev) for ev in events]
    _, _, lhs, shown = _vcalc(expr, V, want_tex=True)
    echo = ", ".join(f"{k} = {_vl(v)}" for k, v in V.items())
    crosses = [ev for ev in events if ev[0] == "cross"]
    # 検算：外積は元の 2 本と垂直（内積 0）、内積は順番を入れかえても同じ
    ok = all(sp.simplify(ev[3].dot(ev[2][0])) == 0 and sp.simplify(ev[3].dot(ev[2][1])) == 0 for ev in crosses)
    ok = ok and all(sp.simplify(ev[2][0].dot(ev[2][1]) - ev[2][1].dot(ev[2][0])) == 0 for ev in events if ev[0] == "dot")
    check = ("外積は元の 2 本のベクトルのどちらとも内積が 0（垂直）になる" if crosses else "順番を入れかえて計算しても同じ値になる") if ok else ""
    why = ("外積 a × b は a にも b にも垂直なベクトルで、大きさは a, b の作る平行四辺形の面積です。" if crosses
           else "内積は、同じ番号の成分どうしの積を足したものです。")
    if isinstance(r, sp.MatrixBase):
        if len(events) > 1 or not (crosses and events[-1][3] == r):
            steps.append(_step(f"式に入れて計算する（{shown}）", [], _vl(list(r))))
        if norm:
            sq = r.dot(r)
            steps.append(_step("大きさ（長さ）は成分の 2 乗の和の平方根", [" + ".join(f"{_p(c)}²" for c in r) + f" = {_t(sq)}", f"√{_t(sq)} = {_t(sp.sqrt(sq))}"]))
            return Tool(answer=f"$$|{lhs}| = {_l(sp.sqrt(sq))}$$", method="外積を成分の公式で計算してから、その大きさを求めます。",
                        steps=steps, why=why, check=check, ok=ok, echo=echo)
        return Tool(answer=f"$${lhs} = {_vl(list(r))}$$", method="外積は成分の公式 $(a_2b_3 - a_3b_2,\\ a_3b_1 - a_1b_3,\\ a_1b_2 - a_2b_1)$ で計算します。",
                    steps=steps, why=why, check=check, ok=ok, echo=echo)
    r = sp.nsimplify(sp.simplify(r))
    if len(events) > 1 or events[-1][3] != r:
        steps.append(_step(f"式に入れて計算する（{shown}）", [f"= {_t(r)}"]))
    method = ("内積は同じ番号の成分の積の和で計算します。" if not crosses else
              "外積を成分の公式で計算し、その大きさ・内積を求めます。")
    return Tool(answer=f"$${lhs} = {_l(r)}$$", method=method, steps=steps, why=why, check=check, ok=ok, echo=echo)


def vector_expr(vectors: dict, expr: str, norm: bool = False) -> Tool:
    V = {k: [_q(c) for c in v] for k, v in vectors.items()}
    if len({len(v) for v in V.values()}) != 1:
        raise ValueError("vectors of different sizes")
    r, events = _vcalc(expr, V)
    if any(ev[0] in ("cross", "dot") for ev in events):
        return _vector_expr_events(vectors, V, expr, norm, r, events)
    if not isinstance(r, sp.MatrixBase):  # |b − a| だけの式：大きさとして計算する（norm: true と一緒に書かれても同じ）
        m = re.fullmatch(r"\s*(?:\|(.+)\||norm\((.+)\))\s*", expr.replace("−", "-"))
        if not m:
            raise ValueError("scalar expression")
        return vector_expr(vectors, m.group(1) or m.group(2), norm=True)
    res = list(r)
    shown = re.sub(r"\|([^|]+)\|", r"norm(\1)", expr.replace(" ", "").replace("−", "-"))
    n = len(res)
    if _VFUNC.search(shown):
        # 大きさ・単位ベクトルを含む式：成分ごとには分けられないので、先に大きさを求めてから式を計算する
        steps = []
        for _f, inner in dict.fromkeys(_VFUNC.findall(shown)):
            v = sp.Matrix(_veval(inner, V))
            sq = sum(c * c for c in v)
            steps.append(_step(f"{inner} の大きさを求める", [f"{inner} = {_vt(list(v))}",
                                                         " + ".join(f"{_p(c)}²" for c in v) + f" = {_t(sq)}",
                                                         f"|{inner}| = {_t(sp.sqrt(sq))}"]))
        steps.append(_step(f"式に入れて成分を計算する（{shown}）", [f"{i + 1} 番目の成分：{_t(c)}" for i, c in enumerate(res)], _vl(res)))
    else:
        # 成分ごとの計算を見せる（同じ式に各成分を入れたもの）
        ops = []
        for i in range(n):
            comp = {k: [v[i]] for k, v in V.items()}
            ops.append(f"{i + 1} 番目の成分：{_t(list(_veval(expr, comp))[0])}")
        steps = [_step(f"成分ごとに計算する（{shown}）", ops, _vl(res))]
    echo = ", ".join(f"{k} = {_vl(v)}" for k, v in V.items())
    lhs = re.sub(r"unit\(([^()]*)\)", r"\\frac{\1}{|\1|}", shown)
    lhs = re.sub(r"norm\(([^()]*)\)", r"|\1|", lhs)
    lhs = re.sub(r"(?<![A-Za-z\\])([a-z])(?![A-Za-z])", r"\\boldsymbol{\1}", lhs).replace("*", " ")
    if not norm:
        if _VFUNC.search(shown):
            return Tool(answer=f"$${lhs} = {_vl(res)}$$",
                        method="まず大きさを求め、ベクトルを大きさで割って同じ向きで長さ 1 のベクトル（単位ベクトル）にしてから、式を成分で計算します。",
                        steps=steps, why="長さ 1 のベクトルを k 倍すると、長さは |k| になり、k が負なら逆向きになります。",
                        check="式をもう一度計算し直しても同じ", echo=echo)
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


def _int_coeffs(cs: list) -> list:
    """係数を整数の最小の組に（3x + 2y = 5 の形。先頭の 0 でない係数を正に）。"""
    cs = [sp.nsimplify(c) for c in cs]
    if all(c.is_Rational for c in cs):
        den = sp.ilcm(*[sp.fraction(c)[1] for c in cs]) if cs else 1
        cs = [c * den for c in cs]
        g = sp.igcd(*[int(c) for c in cs if c != 0]) if any(c != 0 for c in cs) else 1
        cs = [c / g for c in cs]
    lead = next((c for c in cs[:-1] if c != 0), 1)
    return [-c for c in cs] if lead < 0 else cs


def line2d(point, direction=None, normal=None, through=None) -> Tool:
    """座標平面の直線 ax + by = c を、点と方向ベクトル（direction）・法線ベクトル（normal）・もう 1 点（through）から。
    7 つ目の 300 問で、平面（3 次元）の道具に 2 成分の点を渡して失敗した 3 問（i043 平行な直線、i049 方向ベクトル、
    i056 垂直な直線）があった。"""
    p = [_q(c) for c in point]
    if len(p) != 2:
        raise ValueError("need a 2D point")
    if through is not None:
        q = [_q(c) for c in through]
        d = [q[0] - p[0], q[1] - p[1]]
        how = _step("2 点を結ぶ方向ベクトル", [f"{_vt(q)} − {_vt(p)} = {_vt(d)}"])
        n = [d[1], -d[0]]
    elif direction is not None:
        d = [_q(c) for c in direction]
        n = [d[1], -d[0]]
        how = None
    elif normal is not None:
        n = [_q(c) for c in normal]
        d = [-n[1], n[0]]
        how = None
    else:
        raise ValueError("need direction, normal or through")
    if len(n) != 2 or all(c == 0 for c in n):
        raise ValueError("zero vector")
    c = n[0] * p[0] + n[1] * p[1]
    a, b, c2 = _int_coeffs([n[0], n[1], c])
    eq = f"{_lin([a, b], ['x', 'y'])} = {_l(c2)}"
    steps = ([how] if how else [])
    if normal is None:
        steps.append(_step("方向ベクトル (d₁, d₂) に垂直なベクトル (d₂, −d₁) が法線ベクトル", [f"d = {_vt(d)} → n = {_vt(n)}"]))
    steps += [_step("法線ベクトル n と点 P(x₀, y₀) で n·(x − x₀, y − y₀) = 0",
                    [f"{_p(n[0])}(x − {_p(p[0])}) + {_p(n[1])}(y − {_p(p[1])}) = 0"]),
              _step("展開して整理する", [eq.replace("-", "−")])]
    ok = a * p[0] + b * p[1] == c2 and a * d[0] + b * d[1] == 0
    return Tool(answer=f"直線の式は $${eq}$$ です（ベクトルで書くと $(x, y) = {_vt(p)} + t{_vt(d)}$）。".replace("−", "-"),
                method="座標平面の直線は、法線ベクトル $\\boldsymbol{n} = (a, b)$ と通る点から $a(x - x_0) + b(y - y_0) = 0$ で表せます。",
                steps=steps, why="直線上のどの点 X についても、ベクトル PX は方向ベクトルに平行で、法線ベクトルとは垂直（内積 0）になります。",
                check=f"点 {_vt(p)} を代入すると成り立ち、方向ベクトルと法線ベクトルの内積は 0" if ok else "", ok=ok,
                echo=f"P = {_vl(p)}", extra={"what": "座標平面の直線の方程式（ax + by = c）"})


def plane_point_normal(point, normal) -> Tool:
    p, nv = [_q(c) for c in point], [_q(c) for c in normal]
    if len(p) == 2 and len(nv) == 2:  # 座標平面の直線 ax + by = c（i043：2 成分の点を渡して失敗した）
        return line2d(point, normal=normal)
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


def _plane_coeffs(plane) -> list:
    """平面 [a, b, c, d]（ax + by + cz = d）か、式の文字列 "x+y+z+1=0"（符号の読み替えをコードがする）。
    係数の並びで渡すと「x+y+z+1=0」の d を 1 と −1 のどちらにするかをモデルが決めることになる（右辺へ移す符号の誤りを防ぐ）。"""
    if isinstance(plane, str):
        from .calc_inputs import parse_equation

        e = parse_equation(plane)
        x, y, z = sp.symbols("x y z")
        if e.free_symbols - {x, y, z}:
            raise ValueError("letters other than x, y, z")
        poly = sp.Poly(e, x, y, z)
        if poly.total_degree() != 1:
            raise ValueError("not a plane")
        return [poly.coeff_monomial(x), poly.coeff_monomial(y), poly.coeff_monomial(z), -poly.coeff_monomial(1)]
    return [_q(c) for c in plane]


def line_plane_intersection(point, direction, plane) -> Tool:
    p, dv = [_q(c) for c in point], [_q(c) for c in direction]
    a = _plane_coeffs(plane)  # ax + by + cz = d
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

def _angle(a) -> tuple[sp.Expr, str]:
    """角度の入力 → (ラジアンの値, 表示)。数だけ（"90"、"-45"、"30°"）は度、π を含む式（"π/3"）と
    逆三角関数（"atan(2)"）はラジアン。考える量の測定（effort_xhigh）の h119 で、y = 2x に関する折り返しを
    "rot:-atan(2)" で組み立てたのに、atan(2)（ラジアンの値）を度として 180 で割り、別の行列を出していた。
    度とラジアンのどちらとも決まらない式（"30°" に π が付く など）は使わない。"""
    s = str(a).strip()
    deg_mark = bool(re.search(r"°|度|\\circ", s))
    s = re.sub(r"°|度|\^?\{?\\circ\}?", "", s).strip() or "0"
    from .calc_inputs import parse_math

    v = sp.Rational(s) if re.fullmatch(r"-?\d+\.\d+", s) else parse_math(s)  # 22.5° は小数のまま度
    if v.free_symbols:
        raise ValueError(f"angle with letters {a!r}")
    radian_like = v.has(sp.pi) or bool(v.atoms(sp.Function))
    if deg_mark and radian_like:
        raise ValueError(f"ambiguous angle {a!r}")
    if not radian_like:  # 度
        if not v.is_Rational:
            raise ValueError(f"angle must be exact {a!r}")
        return sp.pi * v / 180, f"{_t(v)}°"
    d = sp.nsimplify(v * 180 / sp.pi)
    if d.is_Rational:
        return v, f"{_t(d)}°"
    shown = _t(v).replace("atan", "arctan ").replace("acos", "arccos ").replace("asin", "arcsin ")
    shown = re.sub(r"(arc\w+ )\((\d+)\)", r"\1\2", shown)
    return v, f"{shown}（ラジアン、約 {float(d):.2f}°）"


def _rot2(deg):
    th, _ = _angle(deg)
    return sp.Matrix([[sp.cos(th), -sp.sin(th)], [sp.sin(th), sp.cos(th)]]).applyfunc(sp.simplify)


def _rot3(axis, deg):
    th, _ = _angle(deg)
    c, s = sp.simplify(sp.cos(th)), sp.simplify(sp.sin(th))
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


def _given_mats(matrix) -> list:
    """行列で与えた 1 次変換。1 つの行列 [[..]] か、行う順に並べた複数の行列 [[[..]], [[..]]]。
    2 つの行列の合成（「A で表される f のあと B で表される g」）を 1 つの行列しか渡せず、g の行列 B だけで逆算した
    （2026-12-15 の実験問題 4：「P を f で移し g で移すと Q」に P = B⁻¹Q と答えた。正しくは (BA)⁻¹Q）。"""
    if matrix is None:
        return []
    many = isinstance(matrix, list) and matrix and isinstance(matrix[0], list) and matrix[0] and isinstance(matrix[0][0], list)
    return [sp.Matrix([[_q(c) for c in r] for r in M]) for M in (matrix if many else [matrix])]


def transform(sequence: list[str] | None = None, point=None, matrix=None, preimage=None, points=None, names=None,
              names_new=False) -> Tool:
    """sequence は行う順（先にする変換が先頭）。matrix を渡すとその行列の 1 次変換。
    preimage を渡すと、像が preimage になる元の点（A⁻¹ を掛ける）を求める（像を求めて答えていた：3 つ目の 60 問）。
    points は複数の点の像（正方形の 4 頂点など）。7 つ目の 300 問で、行列だけの変換に sequence を書かずに失敗した（i113）、
    4 頂点を 1 点ずつ 3 個の計算に分けて 4 つ目が入らなかった（i118）。"""
    if points:
        return _transform_points(sequence, matrix, points)
    if preimage is not None:
        return _preimage(sequence, matrix, preimage, names, names_new)
    mats, names = [], []
    for item in sequence or []:
        key, _, arg = str(item).partition(":")
        key = key.strip()
        if key not in TRANSFORMS:
            raise ValueError(f"unknown transform {item}")
        ja, fn = TRANSFORMS[key]
        mats.append(sp.Matrix(fn(arg or "0")))
        if key.startswith("rot"):  # 角度は度の数か、ラジアンの式（atan(2) を度として扱わない）
            names.append(ja.replace("{a}°", "{a}").format(a=_angle(arg or "0")[1]))
        else:
            names.append(ja.format(a=_t(_q(arg)) if arg else ""))
    given = _given_mats(matrix)
    for k, M in enumerate(given):
        mats.append(M)
        names.append("与えられた行列の 1 次変換" if len(given) == 1 else f"{k + 1} つ目に行う、与えられた行列の 1 次変換")
    if not mats:
        raise ValueError("no transform")
    steps = [_step(f"{'①②③④⑤'[i] if i < 5 else i + 1} {names[i]} の表現行列", [], _ml(M)) for i, M in enumerate(mats)]
    # 合成の最初は、1 つ目の変換が受け取るベクトルの大きさの単位行列（正方でない A: ℝ²→ℝ³、B: ℝ³→ℝ² の合成で、
    # 行の数の単位行列を置いて大きさが合わず道具が落ち、g∘f の表現行列 BA が回答に載らなかった：2026-12-15 の確かめ直しの j298）
    total = sp.eye(mats[0].cols)
    for M in mats:
        total = M * total  # 後にする変換を左から掛ける
    order = "".join(f"A_{{{i + 1}}}" for i in reversed(range(len(mats))))  # 後にする変換が左
    if len(mats) > 1:
        # 合成の表現行列は答え（の一部：回答に「合成変換の表現行列は…です」と書く）。点の像も答え。ヒントはこの手前で止め、
        # 式だけを見せる（点の像まで見えていた：2026-12-21 のヒントの漏れの洗い出し）
        steps.append(_step("合成の表現行列は、後にする変換の行列を左から掛ける", [f"{order.replace('A_{', 'A').replace('}', '')}"], _ml(total),
                           detail=_prod_detail(mats[1], mats[0], "A2", "A1") if len(mats) == 2 else None, answer=True,
                           independent=True))
    ans_parts, check, ok = [], "", True
    if len(mats) > 1 and point is None:
        e1 = sp.Matrix([1] + [0] * (mats[0].cols - 1))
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
        steps.append(_step("点の位置ベクトルに表現行列を掛ける", [], f"{_ml(total)}{_vl(list(x))} = {_vl(list(y))}",
                           detail=_prod_detail(total, x, "表現行列", "点"), answer=True, independent=len(mats) == 1))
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


def _transform_points(sequence, matrix, points) -> Tool:
    """複数の点の像（図形の頂点を移す）。表現行列は transform と同じ作り方で、点ごとに掛ける。"""
    base = transform(sequence, matrix=matrix)
    mats = [sp.Matrix(TRANSFORMS[str(x).partition(":")[0].strip()][1](str(x).partition(":")[2] or "0")) for x in (sequence or [])]
    mats += _given_mats(matrix)
    A = sp.eye(mats[0].cols)
    for M in mats:
        A = M * A
    xs = [sp.Matrix([_q(c) for c in p]) for p in points]
    if any(x.rows != A.cols for x in xs):
        raise ValueError("point size")
    ys = [A * x for x in xs]
    steps = base.steps + [_step(f"点 {_vt(list(x))} に表現行列を掛ける", [], f"{_ml(A)}{_vl(list(x))} = {_vl(list(y))}",
                                detail=_prod_detail(A, x, "表現行列", "点"), answer=True, independent=len(mats) == 1)
                          for x, y in zip(xs, ys)]
    ok = all(list(A * x) == list(y) for x, y in zip(xs, ys))
    pairs = "、".join(f"$({', '.join(_l(c) for c in x)}) \\to ({', '.join(_l(c) for c in y)})$" for x, y in zip(xs, ys))
    head = "" if matrix is not None and not sequence else base.answer
    # 「線分を線分に移す」「頂点の像が移った図形の頂点」は、表現行列が正則のときだけ（|A| = 0 なら図形はつぶれる：hv の i113 の監査）
    # 文字を含む行列式は「≠ 0」と言い切れない（A.det() != 0 は文字の式でも True になり、正則と書いていた：2026-12-21 の洗い出し）
    d_ = A.det() if A.rows == A.cols else None
    regular = d_ is not None and d_.is_number and d_ != 0
    method = "1 次変換の像は、表現行列に点の位置ベクトル（列ベクトル）を掛けて求めます。" + (
        "この変換は |A| ≠ 0（正則）なので、図形の頂点を移すと、移った図形の頂点になります。" if regular else "")
    why = ("|A| ≠ 0 の 1 次変換は線分を線分に移すので、多角形は頂点の像を順に結んだ多角形に移ります。" if regular else
           ("この変換は |A| = 0 なので、図形がつぶれることがあり、頂点の像を結んでも移った図形の形になるとは限りません。"
            if d_ is not None and d_.is_number and d_ == 0 else ""))  # 文字を含む |A| は言い切らない（astra6.3）
    return Tool(answer=(head + " " if head else "") + f"各点は {pairs} に移ります。",
                method=method, steps=steps, why=why,
                check="点ごとにもう一度計算し直しても同じ点になる" if ok else "", ok=ok,
                extra={"what": "1 次変換による各点の像" + ("と表現行列" if head else "")})


def _given_names(names, n: int) -> list[str] | None:
    """与えられた行列の、質問での名前（with_names が付ける）。全部そろって、重ならないときだけ使う。"""
    if not isinstance(names, list) or len(names) != n:
        return None
    nm = [str(x) for x in names]
    if not all(re.fullmatch(r"[A-Z]", x) for x in nm) or len(set(nm)) != n:
        return None
    return nm


def _preimage(sequence, matrix, target, names=None, names_new=False) -> Tool:
    seq_mats = [sp.Matrix(TRANSFORMS[str(x).partition(":")[0]][1](str(x).partition(":")[2] or "0")) for x in (sequence or [])]
    given = _given_mats(matrix)
    mats = seq_mats + given
    A = sp.eye(mats[0].cols)
    for M in mats:
        A = M * A
    q = sp.Matrix([_q(c) for c in target])
    gnames = None if seq_mats else _given_names(names, len(given))
    comp = []
    if len(mats) > 1 and gnames:
        # 質問の名前（A・B）のまま、移す順を式にしてから合成の行列を成分ごとに計算する。M1・M2・C の新しい名前を出さない
        # （2026-12-21 の手元の確認、問 4：問題では A・B なのに手順は M1・M2・C で、つながりが見えなかった。
        # 1・2 段目は与えられた行列の言い直しだけだった）
        N = "".join(reversed(gnames))
        Np = N if len(N) == 1 else f"({N})"
        inner = "\\boldsymbol{p}"
        for nm in gnames:
            inner = f"{nm}{inner}" if inner == "\\boldsymbol{p}" else f"{nm}({inner})"
        if names_new:
            comp.append(_step("与えられた行列に名前を付ける（行う順に " + "、".join(gnames) + "）",
                              [f"${n} = {_ml(M)}$" for n, M in zip(gnames, given)]))
        comp.append(_step("移す順に式にする（後に行う変換の行列を左に書く）",
                          [f"${inner} = {Np}\\boldsymbol{{p}} = \\boldsymbol{{q}}$"]))
        if len(gnames) == 2:
            comp.append(_step(f"{N} を計算する（i 行目 × j 列目）", [], _ml(A),
                              detail=_prod_detail(given[1], given[0], gnames[1], gnames[0])))
        else:
            comp.append(_step(f"{N} を計算する", [], _ml(A)))
        echo = ",\\ ".join(f"{n} = {_ml(M)}" for n, M in zip(gnames, given)) + f",\\ \\boldsymbol{{q}} = {_vl(list(q))}"
    elif len(mats) > 1:
        # 回転・対称移動など、名前の無い変換を含む合成：変換ごとの行列を出し、後にする変換の行列を左から掛ける
        # 合成の行列は C と呼ぶ（質問では A・B が f・g それぞれの行列のことが多い。合成を A と呼ぶと取り違える：2026-12-15 の問題 4）
        N = Np = "C"
        order = "".join(f"M{i + 1}" for i in reversed(range(len(mats))))
        comp = [_step(f"{'①②③④⑤'[i] if i < 5 else i + 1} {i + 1} つ目に行う変換の表現行列 M{i + 1}", [], _ml(M)) for i, M in enumerate(mats)]
        comp.append(_step("合成の表現行列は、後にする変換の行列を左から掛ける", [f"C = {order}"], _ml(A),
                          detail=_prod_detail(mats[1], mats[0], "M2", "M1") if len(mats) == 2 else None))
        # 読み取った条件（echo）には、問題に書かれたものだけを出す。計算した合成の行列 C を出すと、ヒントの画面の上に
        # 途中の値が見えた（2026-12-21 の手元の確認、問 4。astra6.3 の指摘）
        echo = f"\\boldsymbol{{q}} = {_vl(list(q))}"
    else:
        N = Np = (gnames[0] if gnames else "A")
        echo = f"{N} = {_ml(A)},\\ \\boldsymbol{{q}} = {_vl(list(q))}" if given else f"\\boldsymbol{{q}} = {_vl(list(q))}"
    if A.rows != A.cols:
        # 正方でない（ℝ² → ℝ³ など）：逆行列も行列式も無い。A p = q を連立方程式として解く（det() は例外になっていた）
        return _preimage_rect(A, q, N, comp, echo)
    d = A.det()
    if d == 0:
        return Tool(answer=f"表現行列の行列式が 0 なので逆変換がなく、像が $({', '.join(_l(c) for c in q)})$ になる点は 1 つに決まりません（無いか、無数にあります）。",
                    method="像から元の点を求めるには、表現行列の逆行列を掛けます。",
                    steps=comp + [_step("表現行列の行列式", [f"|{N}| = 0"], _ml(A), answer=True)], echo=echo)
    Ainv = A.inv()
    P = Ainv * q
    ok = list(A * P) == list(q)
    inv2 = _inv2_detail(A, N)
    steps = comp + [_step(f"表現行列 {N} の逆行列を求める" + ("（2 次の公式）" if inv2 else ""), [f"|{N}| = {_t(d)}"], _ml(Ainv), detail=inv2),
                    _step(f"q に {Np}⁻¹ を左から掛ける", [], f"{_ml(Ainv)}{_vl(list(q))} = {_vl(list(P))}",
                          detail=_prod_detail(Ainv, q, f"{Np}⁻¹", "q"), answer=True)]
    return Tool(answer=f"元の点は $({', '.join(_l(c) for c in P)})$ です。",
                method=f"${N}\\boldsymbol{{p}} = \\boldsymbol{{q}}$ の両辺に左から ${Np}^{{-1}}$ を掛けて、$\\boldsymbol{{p}} = {Np}^{{-1}}\\boldsymbol{{q}}$ で求めます。",
                steps=steps, why=f"1 次変換で点 p が q に移るとは {N}p = q のことなので、{N} が正則なら p = {Np}⁻¹q とただ 1 つに決まります。",
                check=f"求めた点に {N} を掛けると {_vt(list(q))} に移る" if ok else "", ok=ok, echo=echo)


def _preimage_rect(A, q, N, comp, echo=None) -> Tool:
    """正方でない表現行列 A で、像が q になる点 p（A p = q の解）。解が 1 つ・無い・無数、を分けて答える。"""
    if len(q) != A.rows:
        raise ValueError(f"像の点の成分の数（{len(q)}）が、表現行列の行の数（{A.rows}）と合いません")
    if A.free_symbols or any(getattr(c, "free_symbols", None) for c in q):
        # 文字の値で、点があるか・無いかが変わる（a=1 なら有る、など）。文字を定数として解くと「無い」と言い切った
        raise ValueError("文字を含む正方でない表現行列の逆像は、文字の値で場合が分かれるので計算しません")
    xs = sp.symbols(f"x1:{A.cols + 1}")
    sol = sp.linsolve((A, q), *xs)
    eq = _step(f"{N}p = q を連立 1 次方程式として解く（{N} は {A.rows}×{A.cols} で正方でないので、逆行列は使えない）",
               [], f"{_ml(A)}{_vl(list(xs))} = {_vl(list(q))}")
    method = f"表現行列 {N} が正方でないので逆行列は無く、${N}\\boldsymbol{{p}} = \\boldsymbol{{q}}$ を連立 1 次方程式として解きます。"
    if not sol:
        return Tool(answer=f"像が $({', '.join(_l(c) for c in q)})$ になる点はありません（この点は像の中にありません）。",
                    method=method, steps=comp + [eq], ok=True, echo=echo or f"{N} = {_ml(A)}")
    (p,) = list(sol)
    if any(e.free_symbols for e in p):
        return Tool(answer=f"像が $({', '.join(_l(c) for c in q)})$ になる点は無数にあります："
                           f"$({', '.join(_l(c) for c in p)})$（文字は任意の数）。", method=method, steps=comp + [eq],
                    ok=True, echo=echo or f"{N} = {_ml(A)}")
    P = sp.Matrix(p)
    ok = list(A * P) == list(q)
    return Tool(answer=f"元の点は $({', '.join(_l(c) for c in P)})$ です。", method=method,
                steps=comp + [eq, _step("解", [], _vl(list(P)))],
                check=f"求めた点に {N} を掛けると {_vt(list(q))} に移る" if ok else "", ok=ok, echo=echo or f"{N} = {_ml(A)}")


_MEXPR_OK = re.compile(r"^(?:[A-Z0-9+\-*/^()., ᵀ]|_l)+$")
_LAMBDA = sp.Symbol("λ")


def _mnorm(expr: str) -> str:
    """行列の式の書き方をそろえる：転置は後ろに付く ᵀ（ᵗA・{}^tA・A^T・A^t・A'・transpose(A) → Aᵀ）、逆行列は ^(-1)。
    6 つ目の 120 問の h028「A ᵗA」を、分解が "A^T A"・"A^t A"・"A * transpose(A)" と書き、どれも「読めない式」で捨てていた
    （"A^T A" は ᵗA A の意味で、A ᵗA とは別の行列でもある）。教科書の左肩の t は、先に後ろに付く形に直す。"""
    from .calc_inputs import normalize_transpose

    e = normalize_transpose(expr or "")
    e = e.replace(" ", "").replace("−", "-").replace("×", "*").replace("·", "*").replace("²", "^2").replace("³", "^3")
    e = e.replace("⁻¹", "^(-1)")
    e = re.sub(r"transpose\(([A-Z])\)", r"\1ᵀ", e)
    e = re.sub(r"\^\{?(?:T|t|\\top|\\mathrm\{T\}|\\mathsf\{T\})\}?", "ᵀ", e)
    e = e.replace("'", "ᵀ")
    e = re.sub(r"\^\{?\(?-1\)?\}?", "^(-1)", e)
    e = re.sub(r"\^\{(\d+)\}", r"^\1", e)
    return e


def _wrap_transpose(e: str) -> str:
    """後ろに付く ᵀ を _T(…) にする（Aᵀ → _T(A)、(AB)ᵀ → _T((AB))）。"""
    while "ᵀ" in e:
        k = e.index("ᵀ")
        if k == 0:
            raise ValueError("transpose without operand")
        if e[k - 1] == ")":
            depth, j = 0, k - 1
            while j >= 0:
                depth += 1 if e[j] == ")" else -1 if e[j] == "(" else 0
                if depth == 0:
                    break
                j -= 1
            if j < 0:
                raise ValueError("unbalanced")
        elif e[k - 1].isalpha():
            j = k - 1
        else:
            raise ValueError("transpose of a number")
        e = e[:j] + "_T(" + e[j:k] + ")" + e[k + 1:]
    return e


def _meval(expr: str, M: dict):
    """行列の式を計算する（使える記号：大文字 1 文字の行列名、数、+ − ×、^ 整数、^(-1)、転置 ᵀ、括弧。AB は積）。"""
    e = _mnorm(expr).replace("λ", "(_l)")  # 固有多項式の λ（A − λE。7 つ目の 300 問 i204 で読めずに捨てた）は数の文字
    if not _MEXPR_OK.match(e):
        raise ValueError(f"cannot parse {expr!r}")
    e = re.sub(r"(?<=[A-Z0-9)ᵀ])(?=[A-Z(])", "*", e)   # 2A, AB, A(…), AᵀA は積
    e = re.sub(r"\^\(-1\)", "**(-1)", e)
    e = re.sub(r"\^(\d+)", r"**\1", e)
    if "^" in e:
        raise ValueError(f"cannot parse {expr!r}")
    names = set(re.findall(r"[A-Z]", e))
    if "E" in names and "E" not in M and M:
        # 単位行列 E（A² − 5A + 7E）。E を知らず「unknown matrix」で捨て、A² だけを答えにしていた（5 つ目の 60 問）
        first = next(iter(M.values()))
        M = {**M, "E": sp.eye(first.rows)}
    if not names <= set(M):
        raise ValueError("unknown matrix")
    env = {n: M[n] for n in names}
    env["_T"] = lambda X: X.T
    env["_l"] = _LAMBDA
    return eval(_wrap_transpose(e), {"__builtins__": {}}, env)  # noqa: S307 - 記号を上で限っている


def _mshow(ex: str) -> str:
    """式の表示（LaTeX）：転置は教科書の左肩の t、逆行列は ^{-1}。"""
    e = _mnorm(ex)
    while "ᵀ" in e:
        k = e.index("ᵀ")
        if e[k - 1] == ")":
            depth, j = 0, k - 1
            while j > 0:
                depth += 1 if e[j] == ")" else -1 if e[j] == "(" else 0
                if depth == 0:
                    break
                j -= 1
        else:
            j = k - 1
        e = e[:j] + "{}^{t}\\!" + e[j:k] + e[k + 1:]
    e = re.sub(r"(?<=\d)\s*\*\s*(?=\d)", lambda _m: " \\times ", e)  # 数どうしの積は × を書く（2*3*A を「2 3 A」と出していた）
    e = e.replace("^(-1)", "^{-1}").replace("-", " - ").replace("+", " + ").replace("λ", "\\lambda ").replace("*", " ")
    return re.sub(r"\^(\d+)", r"^{\1}", e)


_INLINE = re.compile(r"\[\s*\[[^\[\]]*\](?:\s*,\s*\[[^\[\]]*\])*\s*\]")


def inline_matrices(expr: str, taken) -> tuple[str, dict]:
    """式の中に直接書かれた行列 [[1],[-2],[4]] に名前を付けて取り出す：(名前に置きかえた式, {名前: 行列})。
    7 つ目の 300 問 i069 で「A * [[1],[-2],[4]]」（Ax の x）が読めずに捨てていた。取り出した行列も、ほかの行列と同じく
    質問に書かれたものかを確かめる（calc_inputs）。"""
    import json as _json

    out, mats = str(expr or ""), {}
    for m in list(_INLINE.finditer(out)):
        try:
            rows = _json.loads(m.group(0).replace("−", "-"))
        except Exception:  # noqa: BLE001 - 数でない成分（文字）は読まない
            continue
        nm = next(c for c in "XYZWUVQRSTPKLMNGHJ" if c not in taken and c not in mats and c not in out)
        mats[nm] = rows
        out = out.replace(m.group(0), nm, 1)
    return out, mats


def _mtext(ex: str) -> str:
    """手順の文での式（転置は教科書の ᵗA の形）。"""
    e = _mnorm(ex)
    e = re.sub(r"([A-Za-z])ᵀ", r"ᵗ\1", e)
    e = re.sub(r"(?<=[A-Za-z0-9)])(?=ᵗ)", " ", e)
    return e.replace("^(-1)", "⁻¹")


def matrix_expr(matrices: dict, expr: str) -> Tool:
    """行列の式（2A − 3B、AB − BA、A²、(A+B)²、A ᵗA、A⁻¹B、|A − λE|、|AB| など）。「AB, BA」のようにカンマで区切ると両方を計算する。"""
    expr, extra = inline_matrices(expr, set(matrices or {}))
    matrices = {**(matrices or {}), **extra}
    M = {k: sp.Matrix([[_q(c) for c in r] for r in v]) for k, v in matrices.items()}
    # 小文字 1 文字の名前（行ベクトル a, b）は、計算のときだけ使っていない大文字に置きかえる（h026「a ᵗb」が読めなかった）
    ren = {}
    for k in list(M):
        if re.fullmatch(r"[a-z]", k):
            ren[k] = next(c for c in "PQRSUVWXYZKLMNGHJ" if c not in M and c not in ren.values() and c not in expr)
    Mu = {ren.get(k, k): v for k, v in M.items()}

    def up(ex):
        for k, c in ren.items():
            ex = re.sub(rf"(?<![A-Za-z]){k}(?![A-Za-z])", c, ex)
        return ex

    def lit(shown: str) -> str:  # 式に直接書かれた行列は、名前ではなく行列そのものを見せる
        for k in extra:
            shown = re.sub(rf"(?<![A-Za-z\\]){k}(?![A-Za-z])", lambda _m, k=k: _ml(M[k]), shown)
        return shown

    def prod_detail(term: str) -> list[dict]:
        """2 つの行列の積（AB、A²）なら成分ごとの式。2A − 3B のような和・スカラー倍も成分ごと。
        式に直接書かれた行列は「左の行列」「右の行列」と呼ぶ。"""
        # 文字の隣の * だけを外す（2*A → 2A）。数どうしの * まで外すと 2*3*A を 23A と読んだ（2026-12-21 astra6.3 のレビュー）
        t = re.sub(r"(?<=[A-Za-z^\d])\*(?=[A-Za-z])|(?<=[A-Za-z])\*(?=[\d(])", "", re.sub(r"\s", "", term))
        if "*" in t:
            return []
        try:  # 読み直した式が、もとの式と同じ行列になるか（でたらめな行列で確かめる。値がたまたま一致するのを避ける）
            rnd = {k: sp.Matrix(v.rows, v.cols, lambda i, j, k=k: (hash((k, i, j)) % 7) + 2) for k, v in Mu.items()}
            if sp.simplify(sp.Matrix(_meval(up(term), rnd)) - sp.Matrix(_meval(up(t), rnd))) != sp.zeros(*sp.Matrix(_meval(up(term), rnd)).shape):
                return []
        except Exception:  # noqa: BLE001
            return []
        sq = re.fullmatch(r"([A-Za-z])\^2", t)
        if sq:
            t = sq.group(1) * 2
        if re.fullmatch(r"[A-Za-z]{2}", t) and t[0] in M and t[1] in M:
            # 名前は位置で決める（X² の X を辞書で引くと、左も右も「右の行列」になった：astra6.3 のレビュー）
            ln = "左の行列" if t[0] in extra else t[0]
            rn = "右の行列" if t[1] in extra else t[1]
            return _prod_detail(M[t[0]], M[t[1]], ln, rn)
        return _lincomb_detail(t, M)

    exprs = list(dict.fromkeys(x.strip() for x in re.split(r"[,、，]", expr) if x.strip()))  # 同じ式を 2 度聞かれても 1 度
    steps, answers, ok = [], [], True
    asked_vals: set[str] = set()  # 聞かれた行列の値（書き方の違う A*B・(AB)・AA と A²・転置の段も、値で答えの段と分かる）
    # 聞かれた式（|…| でないもの）。途中の段（|AB| の AB、AB + BA の AB）でも、聞かれた式なら答えの段にする
    # （|AB|, AB で、ヒントの 1 段目に AB がそのまま出た：astra6.3 のレビュー）。同じ式の段は 2 度出さない
    key = lambda e: re.sub(r"\s", "", _mnorm(e))  # noqa: E731
    asked = {key(x) for x in exprs if not re.fullmatch(r"\s*(?:\|(.+)\||det\s*\((.+)\))\s*", x)}
    made: dict[str, int] = {}

    def add_expr_step(k: str, st: dict) -> None:
        if k in made:
            if k in asked:
                steps[made[k]]["answer"] = True
            return
        if k in asked:
            st["answer"] = True
        made[k] = len(steps)
        steps.append(st)
    size_mismatch = False  # 大きさが合わず「計算できません」と答えたか（入力の確かめ calc_inputs.check が見る）
    for ex0 in exprs:
        dm = re.fullmatch(r"\s*(?:\|(.+)\||det\s*\((.+)\))\s*", ex0)
        if dm:
            # 行列の式の行列式（|AB|、|A − λE|、det(A²)）。7 つ目の 300 問 i149 は AB・BA だけを計算して |AB| を答えず、
            # i204 は |A − λE| が読めずに |A| を計算した
            inner = dm.group(1) or dm.group(2)
            R = sp.Matrix(_meval(up(inner), Mu))
            if R.rows != R.cols:
                raise ValueError("determinant of a non-square matrix")
            d = sp.expand(R.det())
            fac = sp.factor(d)
            if inner.strip() not in M:  # AB, |AB| の AB を 2 度出さない（add_expr_step）
                add_expr_step(key(inner), _step(f"{_mtext(inner)} を計算する", [], _ml(R),
                                                detail=_detail_ok(prod_detail(_mnorm(inner)), R), independent=True))
            ops = [f"= {_t(d)}"] + ([f"= {_t(fac)}"] if fac != d else [])
            steps.append(_step(f"|{_mtext(inner)}| を計算する" + ("（2 次の行列式は ad − bc）" if R.rows == 2 else ""), ops, answer=True,
                               detail=_det2_detail(R, _mtext(inner).strip())))
            val = _l(d) if fac == d else f"{_l(d)} = {_l(fac)}"
            answers.append(f"$$\\left|{lit(_mshow(inner))}\\right| = {val}$$".replace("λ", "\\lambda "))
            ok = ok and sp.expand(d - R.det(method="berkowitz")) == 0
            continue
        ex = up(ex0)
        try:
            R = _meval(ex, Mu)
        except (sp.ShapeError, TypeError, NonInvertibleMatrixError) as exc:
            # 学生に英語のエラー文を見せない。逆行列が無いのか、大きさが合わないのかを分けて、大きさは行列ごとに書く（LMS の確認：
            # 2×3 と 2×2 の積に「Matrix size mismatch: (2, 3) * (2, 2).」と「（または逆行列が無い）」が出た）
            if isinstance(exc, NonInvertibleMatrixError):
                answers.append(f"${_mshow(ex0)}$ は、逆行列が無い（行列式が 0）ので計算できません。")
                steps.append(_step(f"{_mtext(ex0)}：計算できない", ["逆行列が無い（行列式が 0）"]))
                continue
            used = [k for k in M if re.search(rf"(?<![a-z]){re.escape(k)}(?![a-z])", _mnorm(ex0))]
            sizes = "、".join(f"{k} は {M[k].rows}×{M[k].cols}" for k in used)
            why = "行列の大きさが合わない"
            pm = re.fullmatch(r"\s*([A-Z])\s*\*?\s*([A-Z])\s*", _mnorm(ex0))
            if pm and pm.group(1) in M and pm.group(2) in M:
                L_, R_ = M[pm.group(1)], M[pm.group(2)]
                if L_.cols != R_.rows:
                    why = (f"積 {pm.group(1)}{pm.group(2)} は {pm.group(1)} の列の数と {pm.group(2)} の行の数が同じときだけ計算できますが、"
                           f"{pm.group(1)} の列は {L_.cols}、{pm.group(2)} の行は {R_.rows} で合わない")
            answers.append(f"${_mshow(ex0)}$ は計算できません（{sizes}。{why}）。" if sizes
                           else f"${_mshow(ex0)}$ は、{why}ので計算できません。")
            size_mismatch = True
            steps.append(_step(f"{_mtext(ex0)}：計算できない", [sizes] if sizes else []))
            continue
        R = sp.Matrix(R) if not isinstance(R, sp.Matrix) else R
        asked_vals.add(_ml(R))
        norm_ex = _mnorm(ex0)
        # 転置は先に見せる（A ᵗA の ᵗA）
        for nm in sorted(set(re.findall(r"([A-Za-z])ᵀ", norm_ex))):
            if nm in M:
                steps.append(_step(f"{nm} の転置 ᵗ{nm}（行と列を入れかえる）", [], _ml(M[nm].T)))
        # 積の項は先に計算して見せる（AB、BA など）
        for term in sorted(set(re.findall(r"(?<![A-Z])[A-Z]{2,}(?![A-Zᵀ^])", norm_ex))):
            if term == norm_ex:
                continue  # 式が積そのもの（AB）なら、下の段と同じなので出さない
            try:
                T = _meval(up(term), Mu)
                add_expr_step(key(term), _step(f"{term} を計算する（i 行目 × j 列目）", [], _ml(T),
                                               detail=_detail_ok(prod_detail(term), T), independent=True))
            except Exception:  # noqa: BLE001
                pass
        shown = lit(_mshow(ex0))
        pd = _detail_ok(prod_detail(norm_ex), R)
        how = ("（同じ位置の成分どうし）" if pd and "同じ順番" not in pd[0]["text"] else "（i 行目 × j 列目）") if pd else ""
        add_expr_step(key(ex0), _step(f"{_mtext(ex0)} を計算する" + how, [], _ml(R), detail=pd, answer=True, independent=True))
        answers.append(f"$${shown} = {_ml(R)}$$".replace("λ", "\\lambda "))
        # 検算：(1,1) 成分を別の順で計算（積は sympy の行列の積と一致を確かめる）
        ok = ok and sp.simplify(R - sp.Matrix(_meval(ex, Mu))).is_zero_matrix
    # 聞かれた行列と同じ値を出す段は、どの書き方で作った段でも答えの段（|AB|, A*B の AB・A^T B, A^T の転置の段が、
    # ヒントの 1 段目に出た：2026-12-21 astra6.3 の再レビュー）。同じ見出し・同じ結果の段は 1 つにする
    # 値が同じでも別の計算（対角行列の AB と BA、(A+B) と A+B）は消さない：消すのは見出し・結果・操作が同じ段だけ
    # （値で消すと BA の段や成分ごとの式が消えた：再レビュー）
    seen, uniq = set(), []
    for st_ in steps:
        k_ = (st_["label"], st_.get("after_latex"), tuple(st_.get("ops") or []))
        if st_.get("after_latex") in asked_vals:
            st_["answer"] = True
        if k_ in seen:
            continue
        seen.add(k_)
        uniq.append(st_)
    steps = uniq
    done_any = any("計算できません" not in a for a in answers)  # 1 つも計算していなければ検算の行は出さない
    return Tool(answer="\n\n".join(answers),
                method="和・スカラー倍は同じ位置の成分どうしで、積は「左の行列の i 行目 × 右の行列の j 列目」で計算します（積は順番を入れ替えられません）。",
                steps=steps, check="同じ式をもう一度計算し直して一致する" if ok and done_any else "", ok=ok,
                echo=",\\ ".join(f"{k} = {_ml(m)}" for k, m in M.items()),
                extra={"size_mismatch": True} if size_mismatch else {})


def matrix_from_images(images, point=None) -> Tool:
    """基本ベクトル e1, e2, … の像から表現行列（像を列に並べる）。point があれば、その点の像 f(point) = A·point も求める
    （表現行列のあとの f(3,1,−1) を計算できず、答えていなかった：5 つ目の 60 問）。"""
    cols = [[_q(c) for c in v] for v in images]
    A = sp.Matrix(cols).T
    steps = [_step(f"e{j + 1} の像を {j + 1} 列目に置く", [_vt(c)]) for j, c in enumerate(cols)] + [_step("表現行列", [], _ml(A), answer=True)]
    E = sp.eye(A.cols)
    ok = all(list(A * E.col(j)) == cols[j] for j in range(A.cols))
    answer = f"表現行列は $${_ml(A)}$$ です。"
    check = "A に e1, e2, … を掛けると、与えられた像になる"
    if point is not None:
        x = [_q(c) for c in point]
        if len(x) != A.cols:
            raise ValueError("point size")
        y = list(A * sp.Matrix(x))
        steps.append(_step("点の位置ベクトルに表現行列を掛ける", [], f"{_ml(A)}{_vl(x)} = {_vl(y)}"))
        # 検算：線形性 f(x) = x₁f(e₁) + x₂f(e₂) + … で計算し直す
        lin = [sum(x[j] * cols[j][i] for j in range(A.cols)) for i in range(A.rows)]
        ok = ok and lin == y
        answer += f" $f({', '.join(_l(c) for c in x)}) = {_vl(y)}$ です。"
        check += f"。{' + '.join(f'{_p(x[j])}f(e{j + 1})' for j in range(A.cols))} を計算しても {_vt(y)}"
    return Tool(answer=answer,
                method="基本ベクトル $\\boldsymbol{e}_1, \\boldsymbol{e}_2, \\dots$ の像を、順に列として並べます。", steps=steps,
                why="A に e_j を掛けると A の j 列目が取り出されるので、e_j の像がそのまま j 列目になります。",
                check=check if ok else "", ok=ok,
                extra={"answer_matrix": [[str(x) for x in A.row(i)] for i in range(A.rows)]})


def matrix_from_point_images(points, images, point=None) -> Tool:
    """基本ベクトルでない点とその行き先（(1,3)→(0,7)、(2,1)→(5,4)）から表現行列：A(p₁ p₂) = (q₁ q₂) なので A = (q₁ q₂)(p₁ p₂)⁻¹。
    この道具が無く、元の点を並べた行列の逆行列を「答え」のように出していた（5 つ目の 60 問）。"""
    P = sp.Matrix([[_q(c) for c in v] for v in points]).T
    Q = sp.Matrix([[_q(c) for c in v] for v in images]).T
    if P.rows != P.cols or Q.shape != P.shape:
        raise ValueError("need n points of size n and their images")
    d = P.det()
    if d == 0:
        raise ValueError("points are dependent")
    A = Q * P.inv()
    steps = [_step("行き先の式 Ap = q を列に並べて AP = Q にする（P：元の点、Q：行き先）", [], f"A{_ml(P)} = {_ml(Q)}"),
             _step("P の逆行列を求める", [f"|P| = {_t(d)}"], _ml(P.inv())),
             _step("右から P⁻¹ を掛けて A = QP⁻¹", [], _ml(A), answer=True)]
    ok = all(A * P.col(j) == Q.col(j) for j in range(P.cols))
    answer = f"表現行列は $$A = {_ml(A)}$$ です。"
    what = "点とその行き先から作った表現行列"
    if point is not None:
        # 「f で (5,3) はどこに移る？」：表現行列のあとに点の像まで求める（point を受け取れず TypeError で捨てた：
        # 7 つ目の 300 問 i109・i248）
        x = sp.Matrix([_q(c) for c in point])
        if x.rows != A.cols:
            raise ValueError("point size")
        y = A * x
        steps.append(_step("求めたい点の位置ベクトルに A を掛ける", [], f"{_ml(A)}{_vl(list(x))} = {_vl(list(y))}", answer=True))
        # 検算：点を元の点の 1 次結合 x = c₁p₁ + c₂p₂ + … で表し、像 c₁q₁ + c₂q₂ + … でも同じになる
        c = P.LUsolve(x)
        ok = ok and (Q * c - y).is_zero_matrix
        answer += f" 点 $({', '.join(_l(v) for v in x)})$ は $({', '.join(_l(v) for v in y)})$ に移ります。"
        what += f"と、点 {list(point)} の像"
    # answer_matrix：答え合わせで学生の行列と成分ごとに比べる相手（turn._matrix_diff_note）
    return Tool(answer=answer, extra={"what": what, "answer_matrix": [[str(x) for x in A.row(i)] for i in range(A.rows)]},
                method="元の点を列に並べた行列 $P$ と行き先を並べた行列 $Q$ で $AP = Q$ と書き、右から $P^{-1}$ を掛けて $A = QP^{-1}$ を求めます。",
                steps=steps, why="1 次変換は Ap₁ = q₁、Ap₂ = q₂ を満たすので、まとめて A(p₁ p₂) = (q₁ q₂) と書けます。元の点が 1 次独立なら P は逆行列をもちます。",
                check=("A に " + "、".join(f"{_vt(list(P.col(j)))} を掛けると {_vt(list(Q.col(j)))}" for j in range(P.cols)) + " になる") if ok else "",
                ok=ok, echo=", ".join(f"{_vt(list(P.col(j)))} \\to {_vt(list(Q.col(j)))}" for j in range(P.cols)))


def triple_product(a, b, c) -> Tool:
    """スカラー三重積 (a × b)·c と、a, b, c を並べた行列式（平行六面体の体積）。"""
    a, b, c = ([_q(x) for x in v] for v in (a, b, c))
    ab = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    t = sum(x * y for x, y in zip(ab, c))
    d = sp.Matrix([a, b, c]).det()
    steps = [_step("a × b を計算する", [f"a × b = {_vt(ab)}"]), _step("c との内積", [f"(a × b)·c = {_t(t)}"], answer=True),
             _step("a, b, c を行に並べた行列式", [f"= {_t(d)}"], _ml(sp.Matrix([a, b, c])))]
    ok = sp.simplify(t - d) == 0
    return Tool(answer=f"$(\\boldsymbol{{a}} \\times \\boldsymbol{{b}})\\cdot\\boldsymbol{{c}} = {_l(t)}$ で、a, b, c を並べた行列式と等しくなります（体積は ${_l(abs(t))}$）。",
                method="外積 $\\boldsymbol{a} \\times \\boldsymbol{b}$ を求めて $\\boldsymbol{c}$ との内積をとります。", steps=steps,
                why="(a × b)·c は a, b, c を並べた 3 次の行列式に等しく、その絶対値は a, b, c が作る平行六面体の体積です。",
                check=f"行列式 {_t(d)} と一致する" if ok else "", ok=ok)


def _det_view(M: sp.Matrix, name: str) -> tuple[sp.Expr, list[dict]]:
    """行列式の値と手順（2 次は ad − bc の 1 行、3 次以上は行列の計算エンジンの手順を、その行列の名前で）。"""
    if M.rows == 2:
        a, b, c, d = M[0, 0], M[0, 1], M[1, 0], M[1, 1]
        v = sp.simplify(a * d - b * c)
        return v, [_step(f"|{name}| を ad − bc で計算する", [f"{_p(a)}×{_p(d)} − {_p(b)}×{_p(c)} = {_t(v)}"])]
    if M.rows == 1:
        return M[0, 0], [_step(f"|{name}| は成分そのもの", [f"= {_t(M[0, 0])}"])]
    from calc.engine import compute
    from calc.schema import ExtractedProblem

    from . import calc_flow as CF

    p = ExtractedProblem(operation="det", matrices={name: [[str(c) for c in M.row(r)] for r in range(M.rows)]})
    res = compute(p, timeout_s=3.0)
    if res.special_case in ("unsupported", "timeout", "too_large"):
        raise ValueError(f"engine: {res.special_case}")
    v = M.det()
    if not all(c.ok for c in res.checks):
        raise ValueError("engine check failed")
    return v, CF._steps_view(res)


def cofactor(A, i: int, j: int, name: str = "A", focus: str = "cofactor") -> Tool:
    """(i, j) 余因子と、i 行と j 列を取り除いた行列式（小行列式）。小行列はコードが作る（行・列の番号だけを受け取る）。
    6 つ目の 120 問の h065「3 行 2 列を除いた行列式」で、分解のモデルが小行列を自分で作って [[4,−1],[0,3]]（3 行 3 列を除いた行列）を
    行列式の計算に渡し、「答えは |A| = 12」と出していた（xhigh で考えさせても直らない）。小行列は M_ij と名前を付けて見せ、
    問題の行列 A の行列式と取り違えないようにする。"""
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    i, j = int(i), int(j)
    if not (M.rows == M.cols >= 2 and 1 <= i <= M.rows and 1 <= j <= M.cols):
        raise ValueError("bad size or index")
    minor_m = M.minor_submatrix(i - 1, j - 1)
    mname = f"M{i}{j}".translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉"))
    m, det_steps = _det_view(minor_m, mname)
    if det_steps:
        det_steps[-1] = dict(det_steps[-1], answer=True)  # 小行列式は答え（余因子なら符号だけ違う答え）
    sign = (-1) ** (i + j)
    val = sign * m
    steps = [_step(f"{name} から {i} 行目と {j} 列目を取り除いた行列 {mname} をつくる", [], _ml(minor_m))] + det_steps + \
            [_step(f"符号 (−1)^({i}+{j}) = {_t(sign)} を付ける", [f"ã_{i}{j} = {_t(sign)} × {_p(m)} = {_t(val)}"], answer=True)]
    full = sum(M[i - 1, k] * (-1) ** (i + k + 1) * M.minor_submatrix(i - 1, k).det() for k in range(M.cols))
    ok = sp.simplify(full - M.det()) == 0 and sp.simplify(m - minor_m.det()) == 0
    mtex = f"|M_{{{i}{j}}}| = {_l(m)}"
    ctex = f"\\tilde{{a}}_{{{i}{j}}} = {_l(val)}"
    how = f"$(-1)^{{{i}+{j}}} \\times {_l(m) if not (m.is_number and m < 0) else '(' + _l(m) + ')'}$"
    if focus == "minor":
        answer = (f"{i} 行目と {j} 列目を取り除いた行列 $M_{{{i}{j}}}$ の行列式（小行列式）は $${mtex}$$ です"
                  f"（これに符号を付けた $({i},{j})$ 余因子は ${ctex}$、{how}）。")
    else:
        answer = (f"$({i},{j})$ 余因子は $${ctex}$$ です（{i} 行目と {j} 列目を取り除いた行列 $M_{{{i}{j}}}$ の行列式は"
                  f" ${mtex}$ で、余因子はこれに符号を付けた {how}）。")
    return Tool(answer=answer,
                method=f"{name} から {i} 行目と {j} 列目を取り除いた行列の行列式（小行列式）を求め、余因子はそれに符号 $(-1)^{{{i}+{j}}}$ を付けます。",
                steps=steps, why="符号は (1,1) 成分を + として、+ と − が市松模様に並びます。",
                check=f"{i} 行目の余因子で展開すると |{name}| = {_t(M.det())} になり、直接計算した値と一致する" if ok else "", ok=ok,
                echo=f"{name} = {_ml(M)}", extra={"what": f"{name} の ({i},{j}) 余因子と、{i} 行目と {j} 列目を取り除いた小行列式"})


def cofactors(A, name: str = "A") -> Tool:
    """すべての余因子 ã_ij と余因子行列（ã_ij を (j, i) 成分に置いた行列。A⁻¹ = 余因子行列 / |A|）。
    7 つ目の 300 問で、余因子行列を聞かれて逆行列を計算した（i162）、4 つの余因子を 3 個の計算に分けて問いに足りなかった（i165）。"""
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    n = M.rows
    if not (M.rows == M.cols and 2 <= n <= 4):
        raise ValueError("square 2x2 to 4x4 only")
    C = sp.zeros(n, n)
    steps = []
    for i in range(n):
        ops, det_ = [], []
        for j in range(n):
            sub = M.minor_submatrix(i, j)
            m = sp.simplify(sub.det())
            C[i, j] = sp.simplify((-1) ** (i + j) * m)
            ops.append(f"ã{i + 1}{j + 1} = ({'+' if (i + j) % 2 == 0 else '−'}1)×{_p(m)} = {_t(C[i, j])}")
            subt = _pl(sub[0, 0]) if sub.rows == 1 else _ml(sub).replace("pmatrix", "vmatrix")
            det_.append({"text": f"$\\tilde{{a}}_{{{i + 1}{j + 1}}}$：{i + 1} 行目と {j + 1} 列目を取り除いた行列式に、符号 $(-1)^{{{i + 1}+{j + 1}}}$ を付ける",
                         "expr": f"(-1)^{{{i + 1}+{j + 1}}} \\times {subt}", "value": _l(C[i, j])})
        steps.append(_step(f"{i + 1} 行目の余因子（{i + 1} 行目と j 列目を除いた行列式に符号 (−1)^(i+j) を付ける）", ops,
                           detail=det_, answer=True, independent=True))
    adj = C.T
    steps.append(_step("余因子行列：ã_ij を (j, i) 成分に置く（余因子を並べて転置する）", [], _ml(adj), answer=True))
    d = sp.simplify(M.det())
    ok = (M * adj - d * sp.eye(n)).applyfunc(sp.simplify).is_zero_matrix
    entries = "、".join(f"$\\tilde{{a}}_{{{i + 1}{j + 1}}} = {_l(C[i, j])}$" for i in range(n) for j in range(n))
    return Tool(answer=f"余因子は {entries} です。余因子行列（$\\tilde{{a}}_{{ij}}$ を $(j, i)$ 成分に置いた行列）は $$\\tilde{{{name}}} = {_ml(adj)}$$ です。",
                method="各成分の行と列を取り除いた行列式に、符号 $(-1)^{i+j}$ を付けて余因子を求め、転置して並べます。",
                steps=steps, why=f"余因子行列は {name}·Ã = |{name}|E を満たすので、|{name}| ≠ 0 なら {name}⁻¹ = Ã / |{name}| です。",
                check=f"{name} と余因子行列の積が |{name}|E = {_t(d)}E になる" if ok else "", ok=ok, echo=f"{name} = {_ml(M)}",
                extra={"what": f"{name} のすべての余因子と余因子行列"})


def minor(A, i: int, j: int, name: str = "A") -> Tool:
    """i 行と j 列を取り除いた行列式（小行列式）。余因子との違いを聞く質問のために、符号を付けた値も添える。"""
    return cofactor(A, i, j, name=name, focus="minor")


# ---------------------------------------------------------------------------
# 複素数
# ---------------------------------------------------------------------------

def _cparse(expr: str, evaluate: bool = True) -> sp.Expr:
    # 指数の形 e^{iπ/3}・e^(2πi)（7 つ目の 300 問 i258・i266 で読めずに捨てていた）：{ } は括弧、e はネイピア数、π は pi
    s = expr.replace("{", "(").replace("}", ")")
    s = re.sub(r"(?<![A-Za-z])e(?![A-Za-z])", "E", s)
    s = s.replace("−", "-").replace("^", "**").replace("×", "*").replace("÷", "/")
    s = re.sub(r"(cos|sin)\s*\(\s*(-?\d+(?:\.\d+)?)\s*°\s*\)", r"\1(\2*pi/180)", s)  # cos(70°) → cos(70π/180)
    s = re.sub(r"(cos|sin)\s*(-?\d+(?:\.\d+)?)\s*°", r"\1(\2*pi/180)", s)  # cos70° → cos(70π/180)
    s = re.sub(r"√\s*\(", "sqrt(", s)
    s = re.sub(r"√\s*(\d+)", r"sqrt(\1)", s)
    s = re.sub(r"(?<=[\d)])\s*(?=[(i]|sqrt)", "*", s)   # 2(…)、2i、2sqrt(3) は掛け算
    s = re.sub(r"(?<![a-z])i(?![a-z])", "I", s)
    s = re.sub(r"(?<=[\d)I])\s*(?=cos|sin)", "*", s)  # 4cos…、i sin… は掛け算
    s = s.replace("π", "pi")  # i の置きかえのあとで（iπ を「ipi」という名前に読まない）
    s = re.sub(r"(?<=[\dI)])\s*(?=pi|E(?![A-Za-z]))", "*", s)  # 2π、iπ、2e は掛け算
    s = re.sub(r"(?<=pi)\s*(?=I|\d|\()", "*", s)  # πi は掛け算
    # 共役 conj(…)：モデルに共役を自分で求めさせない（h106 で z=4−3i の共役 4+3i をモデルが書いて渡していた）
    return sp.sympify(s, locals={"I": sp.I, "E": sp.E, "sqrt": sp.sqrt, "cos": sp.cos, "sin": sp.sin, "pi": sp.pi,
                                   "conj": sp.conjugate if evaluate else (lambda z: sp.conjugate(z, evaluate=False))},
                      evaluate=evaluate)


def _polar_txt(z) -> str:
    r, th = sp.simplify(sp.Abs(z)), sp.simplify(sp.arg(z))
    return f"{_t(r)}(cos {_t(th)} + i sin {_t(th)})"


def _split_terms(expr: str) -> list[tuple[str, str]]:
    """学生が書いた積・商を、書いた形のまま項に分ける：[("*", "2(cos30°+i sin30°)"), ("/", "(…)")]。"""
    s = expr.replace("−", "-").strip()
    out, cur, depth, op = [], "", 0, "*"
    i = 0
    while i < len(s):
        ch = s[i]
        if ch in "(（":
            if depth == 0 and cur.strip().endswith((")", "）")):  # )( の並びは掛け算
                out.append((op, cur.strip()))
                cur, op = "", "*"
            depth += 1
        elif ch in ")）":
            depth -= 1
        if depth == 0 and ch in "×*/÷":
            if cur.strip():
                out.append((op, cur.strip()))
            cur, op = "", ("/" if ch in "/÷" else "*")
            i += 1
            continue
        cur += ch
        i += 1
    if cur.strip():
        out.append((op, cur.strip()))
    return out


def _strip_paren(t: str) -> str:
    t = t.strip()
    while t.startswith("(") and t.endswith(")"):
        depth = 0
        for k, ch in enumerate(t):
            depth += 1 if ch == "(" else -1 if ch == ")" else 0
            if depth == 0 and k < len(t) - 1:
                return t
        t = t[1:-1].strip()
    return t


def _ctex(expr: str) -> str:
    """学生が書いた複素数の式を、書いた形のまま LaTeX に（cos70° → \\cos 70^\\circ）。"""
    t = expr.replace("−", "-")
    t = re.sub(r"(cos|sin)\s*\(\s*(-?\d+(?:\.\d+)?)\s*°\s*\)", r"\\\1 \2^\\circ", t)
    t = re.sub(r"(cos|sin)\s*(-?\d+(?:\.\d+)?)\s*°", r"\\\1 \2^\\circ", t)
    t = re.sub(r"√\s*(\d+)", r"\\sqrt{\1}", t)
    t = t.replace("×", " \\times ").replace("*", " \\times ").replace("÷", " \\div ").replace("/", " \\div ")
    return re.sub(r"\s+", " ", t).strip()


def _arg_txt(z) -> tuple[str, str]:
    """偏角の表示（ラジアンと、きれいな角なら度も）：(文の表記, LaTeX)。"""
    th = sp.simplify(sp.arg(z))
    deg = sp.nsimplify(th * 180 / sp.pi)
    if deg.is_Rational:
        return f"{_t(th)}（{_t(deg)}°）", f"{_l(th)}\\ ({_l(deg)}^\\circ)"
    return _t(th), _l(th)


def _abs_sq(expr: str, polar: bool = False) -> Tool | None:
    """|z|² と |z|（|3 − i|²）。|z|² を z² と取り違える質問に、(3 − i)² だけを計算して |z|² の値を出していなかった（5 つ目の 60 問）。"""
    m = re.fullmatch(r"\s*\|(.+)\|\s*(\^\s*2|\*\*\s*2|²)?\s*", expr.replace("−", "-"))
    if not m:
        return None
    z = sp.expand(_cparse(m.group(1)))
    a, b = sp.re(z), sp.im(z)
    sq = sp.simplify(a ** 2 + b ** 2)
    val = sq if m.group(2) else sp.sqrt(sq)
    zc = sp.conjugate(z)
    steps = [_step("実部と虚部に分ける", [f"z = {_t(z)}：実部 {_t(a)}、虚部 {_t(b)}"]),
             _step("|z|² = (実部)² + (虚部)²", [f"{_p(a)}² + {_p(b)}² = {_t(sq)}"] + ([] if m.group(2) else [f"|z| = √{_t(sq)} = {_t(val)}"]))]
    ok = sp.simplify(sp.expand(z * zc) - sq) == 0
    lhs = f"\\left|{sp.latex(_cparse(m.group(1), evaluate=False))}\\right|" + ("^2" if m.group(2) else "")
    answer = f"$${lhs} = {_l(val)}$$"
    if polar and not m.group(2) and z != 0:
        # 「|z| と arg z は？」に大きさだけを出していた（7 つ目の 300 問 i256）。偏角も求める
        at, al = _arg_txt(z)
        steps.append(_step("偏角 θ：cos θ = (実部)/|z|、sin θ = (虚部)/|z| を満たす角", [f"cos θ = {_t(a / val)}、sin θ = {_t(b / val)}", f"θ = {at}"]))
        answer += f" 偏角は $\\arg z = {al}$ です（$z = {_l(val)}\\left(\\cos\\theta + i\\sin\\theta\\right)$）。"
        ok = ok and abs(complex(sp.N(val * sp.exp(sp.I * sp.arg(z)))) - complex(sp.N(z))) < 1e-9
    return Tool(answer=answer, method="$z = a + bi$ のとき $|z|^2 = a^2 + b^2 = z\\bar{z}$ です（$z^2$ とは違います）。",
                steps=steps, why="|z| は複素数平面で原点から z までの距離なので、三平方の定理で a² + b² の平方根になります。",
                check=f"z と共役 {_t(zc)} の積を計算しても {_t(sq)}" if ok else "", ok=ok)


def complex_calc(expr: str, polar: bool = False) -> Tool:
    # cos・sin の中の ° の無い整数（cos 30）は、度かラジアンか決まらない（sympy はラジアンとして計算する）。使わない
    if re.search(r"(?:cos|sin)\s*\(?\s*-?\d{2,}\s*\)?(?!\s*°|\d|\s*\*?\s*(?:π|pi))", expr):
        raise ValueError("angle without unit")
    t = _abs_sq(expr, polar)
    if t is not None:
        return t
    e = _cparse(expr)
    val = sp.simplify(sp.expand(e))
    re_, im = sp.re(val), sp.im(val)
    steps = []
    if polar and isinstance(e, sp.Mul) and len(e.args) >= 2 and not re.fullmatch(r"\s*\((.+)\)\s*(?:\^|\*\*)\s*(\d+)\s*", expr):
        # 積・商を極形式で：大きさを掛け（割り）、偏角を足す（引く）。° で書かれた質問は ° で答える
        deg = "°" in expr

        def ang(th):
            return f"{_t(sp.nsimplify(th * 180 / sp.pi))}°" if deg else _t(th)

        def ang_l(th):
            return f"{_l(sp.nsimplify(th * 180 / sp.pi))}^\\circ" if deg else _l(th)

        terms = _split_terms(expr)
        if len(terms) >= 2:
            nums = [_cparse(_strip_paren(t)) for op, t in terms if op == "*"]
            dens = [_cparse(_strip_paren(t)) for op, t in terms if op == "/"]
            names = {id(x): _strip_paren(t) for x, (op, t) in zip(nums + dens, [x for x in terms if x[0] == "*"] + [x for x in terms if x[0] == "/"])}
        else:
            facs = list(e.args)
            nums = [f for f in facs if not (isinstance(f, sp.Pow) and f.exp == -1)]
            dens = [f.base for f in facs if isinstance(f, sp.Pow) and f.exp == -1]
            names = {}
        rn = [sp.simplify(sp.Abs(f)) for f in nums]
        tn = [sp.simplify(sp.arg(f)) for f in nums]
        rd = [sp.simplify(sp.Abs(f)) for f in dens]
        td = [sp.simplify(sp.arg(f)) for f in dens]
        for f, r_, th in list(zip(nums, rn, tn)) + list(zip(dens, rd, td)):
            if r_.is_number and r_ == 1 and th == 0:
                continue  # 数の 1 は書かない
            steps.append(_step(f"{names.get(id(f)) or _t(f)} の大きさと偏角", [f"r = {_t(r_)}", f"θ = {ang(th)}"]))
        R = sp.simplify(sp.Mul(*rn) / sp.Mul(*rd))
        TH = sp.simplify(sp.Add(*tn) - sp.Add(*td))
        if dens:
            label = "大きさを割り、偏角を引く"
            def grp(xs, f):
                return f(xs[0]) if len(xs) == 1 else "(" + " + ".join(f(x) for x in xs) + ")"

            def neg(x):
                a = ang(x)
                return f"({a})" if a.startswith("−") else a

            ops = [f"r = {grp(rn, _t)} ÷ {grp(rd, _t)} = {_t(R)}", f"θ = {grp(tn, ang)} − {grp(td, neg)} = {ang(TH)}"]
        else:
            label = "大きさを掛け、偏角を足す"
            ops = [f"r = {' × '.join(_t(x) for x in rn)} = {_t(R)}", f"θ = {' + '.join(ang(x) for x in tn)} = {ang(TH)}"]
        steps.append(_step(label, ops))
        ok = abs(complex(sp.N(R * (sp.cos(TH) + sp.I * sp.sin(TH)))) - complex(sp.N(val))) < 1e-9
        form = ("" if R == 1 else _l(R)) + f"\\left(\\cos {ang_l(TH)} + i \\sin {ang_l(TH)}\\right)"
        ab = sp.nsimplify(sp.simplify(R * sp.cos(TH))) + sp.I * sp.nsimplify(sp.simplify(R * sp.sin(TH)))
        left = _ctex(expr) if deg else sp.latex(_cparse(expr, evaluate=False))
        return Tool(answer=f"$${left} = {form} = {_l(ab)}$$",
                    method=("それぞれを極形式 $r(\\cos\\theta + i\\sin\\theta)$ に直し、" +
                            ("大きさを割って偏角を引きます。" if dens else "大きさを掛けて偏角を足します。")),
                    steps=steps,
                    why=("極形式どうしの商は、大きさの商と偏角の差になります（積が大きさの積と偏角の和になることの逆）。" if dens
                         else "極形式どうしの積は、加法定理により大きさの積と偏角の和になります。"),
                    check=f"小数で計算しても {_t(ab)} になり、同じ値" if ok else "", ok=ok)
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
        if re.search(r"(?<![A-Za-z])e(?![A-Za-z])|exp", expr):  # e^{2πi} は sympy がすぐ 1 にするので、式の文字で見る
            steps.append(_step("オイラーの公式 e^{iθ} = cos θ + i sin θ で a + bi の形に直す", [f"= {_t(val)}"]))
            method = "オイラーの公式 $e^{i\\theta} = \\cos\\theta + i\\sin\\theta$ を使って $a + bi$ の形に直します。"
        else:
            steps.append(_step("i² = −1 を使って展開し、実部と虚部に分ける", [f"= {_t(val)}"]))
            method = "$i^2 = -1$ を使って計算し、$a + bi$ の形に整理します。"
        ok = abs(complex(sp.N(e)) - complex(sp.N(val))) < 1e-9
        check = "小数で計算しても同じ値になる" if ok else ""
        why = ""
        if polar and val != 0:
            # 極形式を聞かれたのに a + bi の形だけを出していた（7 つ目の 300 問 i263：√3 − i、1/z）。大きさと偏角も求める
            r_ = sp.simplify(sp.Abs(val))
            at, al = _arg_txt(val)
            steps.append(_step("大きさ r と偏角 θ を求める", [f"r = √(({_t(re_)})² + ({_t(im)})²) = {_t(r_)}", f"θ = {at}"]))
            ok = ok and abs(complex(sp.N(r_ * sp.exp(sp.I * sp.arg(val)))) - complex(sp.N(val))) < 1e-9
            th = sp.simplify(sp.arg(val))
            shown = re.sub(r"^1\s+(?=\\frac)", "", sp.latex(_cparse(expr, evaluate=False)))
            pf = ("" if r_ == 1 else _l(r_)) + f"\\left(\\cos\\left({_l(th)}\\right) + i \\sin\\left({_l(th)}\\right)\\right)"
            return Tool(answer=f"$${shown} = {_l(re_ + im * sp.I)} = {pf}$$（大きさ ${_l(r_)}$、偏角 ${al}$）",
                        method=method + " そのあと大きさ $r$ と偏角 $\\theta$ を求めて極形式 $r(\\cos\\theta + i\\sin\\theta)$ にします。",
                        steps=steps, why="極形式は、複素数平面で原点からの距離 r と、実軸の正の向きからの角 θ で表した形です。",
                        check="極形式を a + bi に戻すと同じ値になる" if ok else "", ok=ok)
    shown = re.sub(r"^1\s+(?=\\frac)", "", sp.latex(_cparse(expr, evaluate=False)))  # 左辺は学生が書いた形のまま
    if "°" in expr:  # 度で書かれた式は度のまま見せる（cos(30π/180) と書かない）
        shown = _ctex(expr)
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
                    # 一般の言い方（「2 乗の項が 1 つの変数にしかないとき放物線」）は、もう一方の 1 次の項が無いと誤り（x² = 1 は 2 直線）
                    why="2 乗の項が 1 つの変数にしかなく、もう一方の変数の 1 次の項があるので、曲線は放物線になります。", echo=echo)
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


def conic_from_foci(kind: str, c, value=None, axis: str = "x", slope=None) -> Tool:
    """kind: ellipse（焦点 (±c, 0)、距離の和 value）／ hyperbola（距離の差 value）／ parabola（焦点 (c, 0)、準線 x = −c）。
    双曲線は、距離の差のかわりに漸近線 y = ±(slope)x の傾きでも決められる。"""
    cv = _q(c)
    u, v = ("x", "y") if axis == "x" else ("y", "x")
    if kind == "hyperbola" and value is None and slope is not None:
        return _hyperbola_from_slope(cv, _q(slope), axis)

    def pt(on_axis, off_axis):
        """焦点の軸上の座標 on_axis と、もう一方 off_axis から点の表記（焦点が y 軸上なら (off, on)）。
        焦点が y 軸上の双曲線で、検算の文に頂点 (2, 0) と書いていた（5 つ目の 60 問）。"""
        return f"({_t(on_axis)}, {_t(off_axis)})" if axis == "x" else f"({_t(off_axis)}, {_t(on_axis)})"

    foci = f"(±{_t(cv)}, 0)" if axis == "x" else f"(0, ±{_t(cv)})"
    if kind == "parabola":
        std = f"{v}^2 = {_l(4 * cv)}{u}"
        steps = [_step("焦点 F までの距離と準線までの距離が等しい点の集まり", [f"√(({u} − {_t(cv)})² + {v}²) = |{u} + {_t(cv)}|"]),
                 _step("両辺を 2 乗して整理する", [f"{v}² = {_t(4 * cv)}{u}"])]
        return Tool(answer=f"放物線の式は $${std}$$ です。", method="焦点までの距離と準線までの距離が等しい、という条件を式にします。",
                    steps=steps, why=f"焦点が {pt(cv, 0)}、準線が {u} = {_t(-cv)} の放物線は {v}² = 4p{u}（p = {_t(cv)}）の形になります。",
                    check=f"曲線上の点 {pt(cv, 2 * cv)} は、焦点までも準線までも距離 {_t(2 * abs(cv))} で等しい")
    av = _q(value) / 2
    if kind == "ellipse":
        b2 = av ** 2 - cv ** 2
        if b2 <= 0:
            raise ValueError("no ellipse")
        std = f"\\frac{{{u}^2}}{{{_l(av ** 2)}}} + \\frac{{{v}^2}}{{{_l(b2)}}} = 1"
        steps = [_step("距離の和が 2a", [f"2a = {_t(_q(value))} なので a = {_t(av)}"]),
                 _step("b² = a² − c²", [f"b² = {_t(av ** 2)} − {_t(cv ** 2)} = {_t(b2)}"])]
        why = (f"楕円 {u}²/a² + {v}²/b² = 1（a > b）の焦点は {foci}、c² = a² − b² です。")
        name = "楕円"
    else:
        b2 = cv ** 2 - av ** 2
        if b2 <= 0:
            raise ValueError("no hyperbola")
        std = f"\\frac{{{u}^2}}{{{_l(av ** 2)}}} - \\frac{{{v}^2}}{{{_l(b2)}}} = 1"
        steps = [_step("距離の差が 2a", [f"2a = {_t(_q(value))} なので a = {_t(av)}"]),
                 _step("b² = c² − a²", [f"b² = {_t(cv ** 2)} − {_t(av ** 2)} = {_t(b2)}"])]
        why = f"双曲線 {u}²/a² − {v}²/b² = 1 の焦点は {foci}、c² = a² + b² です。"
        name = "双曲線"
    # 検算：焦点の軸上の頂点から 2 つの焦点までの距離を、座標から計算し直す
    d1, d2 = sp.Abs(av - cv), sp.Abs(av + cv)
    ok = sp.simplify((d1 + d2 if kind == "ellipse" else sp.Abs(d2 - d1)) - 2 * av) == 0
    chk = (f"頂点 {pt(av, 0)} から 2 つの焦点までの距離は {_t(d1)} と {_t(d2)} で、"
           + (f"和は {_t(2 * av)}" if kind == "ellipse" else f"差は {_t(2 * av)}")) if ok else ""
    return Tool(answer=f"{name}の式は $${std}$$ です。", method=f"焦点からの距離の{'和' if kind == 'ellipse' else '差'}が $2a$ であることから $a$ を決め、$b^2$ を求めます。",
                steps=steps, why=why, check=chk, ok=ok)


def _hyperbola_from_slope(cv, m, axis: str) -> Tool:
    """焦点 (±c, 0)（axis が y なら (0, ±c)）と漸近線 y = ±m x の双曲線。
    この組は道具に無く、モデルが組み立てた式の計算（calc_program）が、焦点が y 軸上のときの a² と b² を取り違えた式を
    2 回とも出して「確かめた計算」に載った（予備の 150 問・2026-12-15 の確かめ直しの j277。どちらの監査でも確かめた段の重大）。"""
    m = sp.Abs(m)
    if m == 0 or cv == 0:
        raise ValueError("no hyperbola")
    # x² の下の数 X と y² の下の数 Y。漸近線は y = ±√(Y/X) x、焦点までの距離は c² = X + Y
    X = cv ** 2 / (1 + m ** 2)
    Y = m ** 2 * X
    if axis == "x":
        std = f"\\frac{{x^2}}{{{_l(X)}}} - \\frac{{y^2}}{{{_l(Y)}}} = 1"
        form, foci = "x²/a² − y²/b² = 1", f"(±{_t(cv)}, 0)"
    else:
        std = f"\\frac{{x^2}}{{{_l(X)}}} - \\frac{{y^2}}{{{_l(Y)}}} = -1"
        form, foci = "x²/a² − y²/b² = −1", f"(0, ±{_t(cv)})"
    k = lambda q: _t(q) if sp.sympify(q).is_Integer else f"({_t(q)})"  # noqa: E731 - 「4/3a」と読めないように (4/3)a
    steps = [_step("漸近線 y = ±(b/a)x の傾きから b を a で表す", [f"b/a = {_t(m)} なので b = {k(m)}a"]),
             _step("焦点から c² = a² + b²", [f"{_t(cv ** 2)} = a² + {k(m ** 2)}a² = {k(1 + m ** 2)}a²"]),
             _step("a² と b² を求める", [f"a² = {_t(X)}", f"b² = {_t(m ** 2)} × {_t(X)} = {_t(Y)}"])]
    # 検算：できた式から、漸近線の傾きと焦点までの距離を計算し直す
    ok = sp.simplify(sp.sqrt(Y / X) - m) == 0 and sp.simplify(X + Y - cv ** 2) == 0
    chk = f"できた式の漸近線の傾きは √({_t(Y)}/{_t(X)}) = {_t(m)}、焦点は c² = {_t(X)} + {_t(Y)} = {_t(cv ** 2)} で、どちらも条件と合う" if ok else ""
    return Tool(answer=f"双曲線の式は $${std}$$ です。",
                method="漸近線の傾きから $b$ を $a$ で表し、焦点の $c^2 = a^2 + b^2$ から $a^2$ と $b^2$ を求めます。",
                steps=steps, why=f"双曲線 {form} の焦点は {foci}（c² = a² + b²）、漸近線は y = ±(b/a)x です。", check=chk, ok=ok)


# ---------------------------------------------------------------------------
# 部分空間の基底
# ---------------------------------------------------------------------------

def subspace_basis(equations, n: int) -> Tool:
    if equations and all(isinstance(e, str) for e in equations):
        # 条件の式を文字列のまま受け取り、係数はコードが読む（係数の書き写しをモデルにさせない）
        names = ["x", "y", "z", "w"][:int(n)] if int(n) <= 4 else [f"x{i + 1}" for i in range(int(n))]
        from .calc_inputs import parse_equation

        syms = set().union(*(parse_equation(e).free_symbols for e in equations))
        if any(re.fullmatch(r"x\d+", v.name) for v in syms):
            names = [f"x{i + 1}" for i in range(int(n))]
        A, b, _xs, params = _system_parts(equations, names)
        if params or any(c != 0 for c in b):
            raise ValueError("subspace conditions must be homogeneous without letters")
        equations = [[str(c) for c in A.row(i)] for i in range(A.rows)]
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


def _det_factor_condition(expr, steps, about_independence: bool, condition: str) -> Tool:
    """文字が 2 つ以上ある行列式の条件（(1,a,a²), (1,b,b²), (1,c,c²) が 1 次独立になる a, b, c）：因数分解して、
    各因数が 0 でない条件として答える（1 つの文字について解こうとして失敗していた：7 つ目の 300 問 i297）。"""
    fac = sp.factor(expr)
    _, parts = sp.factor_list(expr)
    conds = []
    for f_, _m in parts:
        if not f_.free_symbols:
            continue
        lin = sp.Poly(f_, *sorted(f_.free_symbols, key=str))
        if lin.total_degree() == 1 and len(f_.free_symbols) == 2:
            u, w = sorted(f_.free_symbols, key=str)
            sol = sp.solve(f_, w)
            conds.append(f"{u} ≠ {w}" if sol == [u] else f"{_t(f_)} ≠ 0")
        else:
            conds.append(f"{_t(f_)} ≠ 0")
    steps.append(_step("因数分解する", [f"= {_t(fac)}"]))
    ok = sp.expand(fac - expr) == 0
    cond_txt = "、".join(conds) if conds else "なし"
    if about_independence:
        ans = (f"行列式は $${_l(fac)}$$ で、これが 0 でない（{cond_txt}）とき 1 次独立、どれかの因数が 0 のとき 1 次従属です。")
    else:
        ans = f"行列式は $${_l(fac)}$$ で、どれかの因数が 0 のとき $|A| = 0$ になります（0 でないのは {cond_txt} のとき）。"
    return Tool(answer=ans, method="行列式を文字の式で計算して因数分解し、各因数が 0 になるかで判定します。", steps=steps,
                why="正方行列の行列式が 0 でないことは、行（列）が 1 次独立であることと同じです。",
                check="因数分解を展開するともとの行列式に戻る" if ok else "", ok=ok,
                extra={"what": "文字を含む行列式の因数分解と、0 にならない（1 次独立になる）条件"})


def solve_param(condition: str, vectors, param: str = "k") -> Tool:
    """文字を含むベクトルの条件：dependent（1 次従属）／ perpendicular（垂直）／ parallel（平行）になる文字の値。"""
    param = str(param).split(",")[0].strip() or "k"  # "a,b,c" のように複数の文字を書いたもの（i297）は最初の文字で読み、下で全部扱う
    sym = sp.Symbol(param)
    V = [[sp.sympify(str(c).replace("−", "-"), locals={param: sym}) for c in v] for v in vectors]
    steps = []
    ask_indep = condition == "independent"  # 「1 次独立になるのは k がどんなとき？」：従属になる値を求め、それ以外が独立
    if ask_indep:
        condition = "dependent"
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
        vals = sorted({sp.nsimplify(d[sym]) for d in sols if sym in d and d[sym].is_real is not False}, key=lambda x: float(x))
        steps.append(_step(f"ベクトルを列に並べ、{k} 次の小行列式を全部 0 にする", [f"{_t(m)} = 0" for m in minors], _ml(M)))
        if not eqs:
            # 小行列式がどれも恒等的に 0：どんな値でも 1 次従属（「どんな k でも 1 次独立」と逆を答えていた：2026-12-21 の洗い出し）
            return Tool(answer=f"どんな ${param}$ でも 1 次従属です（小行列式がすべて、${param}$ によらず 0 になります）。",
                        method="ベクトルを列に並べた行列の小行列式がすべて 0 になるかを、文字の式で調べます。", steps=steps,
                        why="本数が次元より少ないときは行列式が使えないので、階数が本数より小さくなる条件（小行列式がすべて 0）で判定します。", ok=True)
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
    elif condition == "det_zero":
        # 文字を含む行列の行列式が 0 になる値（vectors は行列の行）
        M = sp.Matrix(V)
        if M.rows != M.cols:
            raise ValueError("square only")
        expr = sp.expand(M.det())
        fac = sp.factor(expr)
        steps.append(_step("行列式を文字の式で計算する", [f"= {_t(expr)}" + ("" if fac == expr else f" = {_t(fac)}")], _ml(M)))
        what, why = "$|A| = 0$ ", "行列式が 0 になる値では、その行列は逆行列を持たず、行（列）が 1 次従属になります。"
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
    if len(expr.free_symbols) > 1 and condition in ("dependent", "det_zero"):
        return _det_factor_condition(expr, steps, ask_indep or condition == "dependent", condition)
    # 文字は実数として扱う。複素数の解（k = ±i）を「このとき 0 になる」と出していた（2026-12-21 の定型文の洗い出し）
    raw = sp.solve(sp.Eq(expr, 0), sym)
    sols = [x for x in raw if x.is_real is not False]
    if raw and not sols and condition in ("dependent", "parallel", "det_zero"):
        # 実数の解が無い：どんな実数でも 0 にならない（以前は k = ±i を答え、実数だけにしたあとは答えが出なくなった：Opus のレビュー）
        steps.append(_step(f"{_t(expr)} = 0 を解く", [f"実数の {param} では解がない"]))
        ans = (f"どんな実数の ${param}$ でも 1 次独立です（並べた行列の行列式 ${_l(expr)}$ は 0 になりません）。"
               if condition in ("dependent", "parallel") else f"どんな実数の ${param}$ でも $|A| = {_l(expr)}$ は 0 になりません。")
        return Tool(answer=ans, method="行列式を文字の式で計算し、0 になる実数の値があるかを調べます。", steps=steps, why=why, ok=True)
    if not sols:
        raise ValueError("no solution")
    steps.append(_step(f"{_t(expr)} = 0 を解く", [f"{param} = " + ", ".join(_t(x) for x in sols)]))
    ok = all(sp.simplify(expr.subs(sym, x)) == 0 for x in sols)
    vals = ",\\ ".join(_l(x) for x in sols)
    tail = "。" if condition in ("perpendicular", "det_zero") else "（並べた行列の行列式が 0）。"
    if condition == "dependent":
        tail = f"（並べた行列の行列式が 0）、それ以外のとき 1 次独立です。"
    return Tool(answer=f"${param} = {vals}$ のとき{what}" + ("になります" if condition != "dependent" else "") + tail,
                method=("内積を文字の式で計算して、0 になる値を求めます。" if condition == "perpendicular"
                        else "行列式を文字の式で計算し、0 になる値を求めます。" if condition == "det_zero"
                        else "ベクトルを列に並べた行列の行列式を文字の式で計算し、0 になる値を求めます。"),
                steps=steps, why=why, check=f"{param} = " + ", ".join(_t(x) for x in sols) + " を代入すると 0 になる" if ok else "", ok=ok)


def _ab_combo(t: str) -> tuple[sp.Expr, sp.Expr]:
    """"2a−b" → (2, −1)（a と b の 1 次結合の係数）。a, b 以外の文字・定数項があれば ValueError。"""
    from .calc_inputs import parse_math

    a, b = sp.Symbol("a"), sp.Symbol("b")
    e = sp.expand(parse_math(t))
    if e.free_symbols - {a, b} or not e.free_symbols:
        raise ValueError(f"not a combination of a and b: {t!r}")
    poly = sp.Poly(e, a, b)
    if poly.total_degree() != 1 or poly.coeff_monomial(1) != 0:
        raise ValueError(f"not linear in a, b: {t!r}")
    return poly.coeff_monomial(a), poly.coeff_monomial(b)


def _combo_txt(al, be) -> str:
    s = _lin([al, be], ["a", "b"])
    return s.replace("-", "−")


def norm_from_dot(norm_a, norm_b, dot, expr: str = "a+b") -> Tool:
    """|a|, |b|, a·b だけが分かっているときの |αa + βb|（expr "2a−b"）、または内積 (αa + βb)·(γa + δb)（expr "(a+b)·(a−2b)"）。
    成分は使わない。7 つ目の 300 問 i030（|a|=3, |b|=5, a·b=−6 → |2a−b|, |a+b|）で、分解のモデルが a=(3,0), b=(−6,0) と
    成分を作って vector_expr に渡し、「|2a−b| = 12」と誤った値を出した（数はどれも質問にあるので数の確かめを通った）。"""
    na, nb, d = _q(norm_a), _q(norm_b), _q(dot)
    if na <= 0 or nb <= 0 or sp.Abs(d) > na * nb:
        raise ValueError("no such vectors (|a·b| > |a||b|)")
    e = str(expr).replace(" ", "").replace("−", "-")
    parts = [x for x in re.split(r"·|・|⋅|\\cdot|\*(?=\()|(?<=\))\*", e) if x]
    if len(parts) == 2:
        (p1, q1), (p2, q2) = _ab_combo(parts[0]), _ab_combo(parts[1])
        is_dot = True
    elif len(parts) == 1:
        m = re.fullmatch(r"\|(.+)\|(\^2|²)?", parts[0])
        (p1, q1) = _ab_combo(m.group(1) if m else parts[0])
        p2, q2 = p1, q1
        is_dot = False
        squared = bool(m and m.group(2))
    else:
        raise ValueError(f"cannot parse {expr!r}")
    # (p1 a + q1 b)·(p2 a + q2 b) = p1p2|a|² + (p1q2 + q1p2) a·b + q1q2|b|²
    c_aa, c_ab, c_bb = p1 * p2, p1 * q2 + q1 * p2, q1 * q2
    val = sp.nsimplify(c_aa * na ** 2 + c_ab * d + c_bb * nb ** 2)
    u, w = _combo_txt(p1, q1), _combo_txt(p2, q2)
    expand = _lin([c_aa, c_ab, c_bb], ["|a|²", "(a·b)", "|b|²"]).replace("-", "−")
    nums = f"{_t(c_aa)}×{_p(na ** 2)} + {_p(c_ab)}×{_p(d)} + {_p(c_bb)}×{_p(nb ** 2)} = {_t(val)}"
    # 検算：条件をみたす具体的なベクトル a = (|a|, 0)、b = (a·b/|a|, √(|b|² − (a·b/|a|)²)) で計算し直す
    av = sp.Matrix([na, 0])
    bx = d / na
    bv = sp.Matrix([bx, sp.sqrt(nb ** 2 - bx ** 2)])
    U, W = p1 * av + q1 * bv, p2 * av + q2 * bv
    if is_dot:
        ok = sp.simplify(U.dot(W) - val) == 0
        steps = [_step(f"({u})·({w}) を展開する（a·b = b·a）", [f"= {expand}"]),
                 _step("|a|² = (|a|)²、|b|² = (|b|)² と a·b の値を代入する", [nums])]
        sw = re.sub(r"(?<![a-zA-Z\\])([ab])(?![a-zA-Z])", r"\\boldsymbol{\1}", f"({u})\\cdot({w})").replace("−", "-")
        return Tool(answer=f"$${sw} = {_l(val)}$$",
                    method="内積を分配法則で展開し、$|\\boldsymbol{a}|^2$、$|\\boldsymbol{b}|^2$、$\\boldsymbol{a}\\cdot\\boldsymbol{b}$ の値を代入します（成分は使いません）。",
                    steps=steps, why="内積は分配法則が成り立ち、a·a = |a|² なので、大きさと内積の値だけで計算できます。",
                    check="条件をみたす具体的なベクトルで計算しても同じ値になる" if ok else "", ok=ok,
                    echo=f"|\\boldsymbol{{a}}| = {_l(na)},\\ |\\boldsymbol{{b}}| = {_l(nb)},\\ \\boldsymbol{{a}}\\cdot\\boldsymbol{{b}} = {_l(d)}",
                    extra={"what": f"内積 ({u})·({w})（|a|, |b|, a·b から）"})
    if val < 0:
        raise ValueError("negative square")
    res = val if squared else sp.sqrt(val)
    ok = sp.simplify(sp.sqrt(U.dot(U)) - sp.sqrt(val)) == 0
    steps = [_step(f"|{u}|² = ({u})·({u}) を展開する", [f"|{u}|² = {expand}"]),
             _step("|a|、|b|、a·b の値を代入する", [nums])]
    if not squared:
        steps.append(_step("平方根をとる（大きさは 0 以上）", [f"|{u}| = √{_t(val)}" + ("" if _t(res) == f"√{_t(val)}" else f" = {_t(res)}")]))
    sw = re.sub(r"(?<![a-zA-Z\\])([ab])(?![a-zA-Z])", r"\\boldsymbol{\1}", u.replace("−", "-"))
    return Tool(answer=f"$$|{sw}|{'^2' if squared else ''} = {_l(res)}$$",
                method="大きさの 2 乗を内積で展開し、$|\\boldsymbol{a}|$、$|\\boldsymbol{b}|$、$\\boldsymbol{a}\\cdot\\boldsymbol{b}$ の値を代入します（成分は使いません）。",
                steps=steps, why="$|\\boldsymbol{v}|^2 = \\boldsymbol{v}\\cdot\\boldsymbol{v}$ なので、成分が分からなくても、大きさと内積の値から計算できます。",
                check="条件をみたす具体的なベクトル a = (|a|, 0) などで計算しても同じ値になる" if ok else "", ok=ok,
                echo=f"|\\boldsymbol{{a}}| = {_l(na)},\\ |\\boldsymbol{{b}}| = {_l(nb)},\\ \\boldsymbol{{a}}\\cdot\\boldsymbol{{b}} = {_l(d)}",
                extra={"what": f"ベクトル {u} の大きさ" + ("の 2 乗" if squared else "") + "（|a|, |b|, a·b から）"})


def norm_from_angle(norm_a, norm_b, angle_deg, expr: str = "a+b") -> Tool:
    """|a|, |b|, なす角から |αa + βb|（|αa+βb|² = α²|a|² + 2αβ a·b + β²|b|²）。"""
    na, nb = _q(norm_a), _q(norm_b)
    th, th_txt = _angle(angle_deg)  # "π/3" を度として 180 で割らない
    m = re.fullmatch(r"\s*([+-]?\s*\d*)\s*a\s*([+-])\s*(\d*)\s*b\s*", expr.replace("−", "-").replace(" ", ""))
    if not m:
        raise ValueError(f"cannot parse {expr}")
    al = _q((m.group(1) or "1").replace("+", "") if m.group(1) not in ("-", "+-") else "-1")
    be = _q(m.group(3) or "1") * (-1 if m.group(2) == "-" else 1)
    dot = sp.simplify(na * nb * sp.cos(th))
    sq = sp.simplify(al ** 2 * na ** 2 + 2 * al * be * dot + be ** 2 * nb ** 2)
    val = sp.sqrt(sq)
    steps = [_step("内積を求める：a·b = |a||b|cos θ", [f"a·b = {_t(na)} × {_t(nb)} × cos {th_txt} = {_t(dot)}"]),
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


def angle_from_norms(norm_a, norm_b, norm_expr, expr: str = "a-b") -> Tool:
    """|a|, |b| と |αa + βb| から内積 a·b となす角（|a|=2, |b|=3, |a−b|=√7 → a·b = 3、θ = 60°）。
    道具が無く（なす角を必要とする norm_from_angle を選んで失敗）、本文に誤った a·b = 4 を書いていた（5 つ目の 60 問）。"""
    na, nb, nn = _q(norm_a), _q(norm_b), _q(norm_expr)
    m = re.fullmatch(r"\s*([+-]?\s*\d*)\s*a\s*([+-])\s*(\d*)\s*b\s*", expr.replace("−", "-").replace(" ", ""))
    if not m or na <= 0 or nb <= 0:
        raise ValueError(f"cannot parse {expr}")
    al = _q((m.group(1) or "1").replace("+", "") if m.group(1) not in ("-", "+-") else "-1")
    be = _q(m.group(3) or "1") * (-1 if m.group(2) == "-" else 1)
    dot = sp.simplify((nn ** 2 - al ** 2 * na ** 2 - be ** 2 * nb ** 2) / (2 * al * be))
    cos = sp.simplify(dot / (na * nb))
    if abs(cos) > 1:
        raise ValueError("no such vectors")
    th = sp.acos(cos)
    deg = sp.nsimplify(th * 180 / sp.pi)
    sx = expr.replace(" ", "")
    steps = [_step(f"|{sx}|² を内積で展開する", [f"|{sx}|² = {_t(al ** 2)}|a|² + {_t(2 * al * be)}(a·b) + {_t(be ** 2)}|b|²".replace("+ −", "− "),
                                              f"{_t(nn ** 2)} = {_t(al ** 2 * na ** 2)} + {_t(2 * al * be)}(a·b) + {_t(be ** 2 * nb ** 2)}".replace("+ −", "− ")]),
             _step("a·b について解く", [f"a·b = {_t(dot)}"], answer=True),
             _step("cos θ = (a·b) / (|a||b|)", [f"cos θ = {_t(dot)} / ({_t(na)} × {_t(nb)}) = {_t(cos)}"])]
    if deg.is_Rational:
        steps.append(_step("0° ≦ θ ≦ 180° で cos θ がこの値になる θ", [f"θ = {_t(deg)}°"]))
        ang = f"なす角は $\\theta = {_l(deg)}^\\circ$ です。"
    else:
        ang = f"$\\cos\\theta = {_l(cos)}$ です（θ はきれいな角度にならないので $\\theta = \\cos^{{-1}}\\left({_l(cos)}\\right)$）。"
    # 検算：具体的なベクトル a = (|a|, 0)、b = |b|(cos θ, sin θ) で |αa + βb| を計算し直す
    a = sp.Matrix([na, 0])
    b = sp.Matrix([nb * cos, nb * sp.sqrt(1 - cos ** 2)])
    v = al * a + be * b
    ok = sp.simplify(sp.sqrt(v.dot(v)) - nn) == 0
    shown = re.sub(r"(?<![a-zA-Z\\])([ab])(?![a-zA-Z])", r"\\boldsymbol{\1}", sx)
    return Tool(answer=f"$\\boldsymbol{{a}}\\cdot\\boldsymbol{{b}} = {_l(dot)}$、{ang}",
                method=f"$|{shown}|^2$ を内積で展開して $\\boldsymbol{{a}}\\cdot\\boldsymbol{{b}}$ を求め、$\\cos\\theta = \\dfrac{{\\boldsymbol{{a}}\\cdot\\boldsymbol{{b}}}}{{|\\boldsymbol{{a}}||\\boldsymbol{{b}}|}}$ からなす角を求めます。",
                steps=steps, why="$|\\boldsymbol{v}|^2 = \\boldsymbol{v}\\cdot\\boldsymbol{v}$ なので、成分が分からなくても、大きさだけから内積が決まります。",
                check=f"a = (|a|, 0)、b = |b|(cos θ, sin θ) と成分を決めて |{sx}| を計算すると {_t(nn)} になる" if ok else "", ok=ok)


def conic_matrix(x2=0, xy=0, y2=0, x=0, y=0, c=0) -> Tool:
    """2 次曲線 a x² + 2b xy + c y² + 2d x + 2e y + f = 0 の 3×3 の行列 Ã（係数行列 A を含む）。
    xy の項と 1 次の項が両方ある式は conic が扱えず、Ã の答えが無かった（5 つ目の 60 問）。引数は x²・xy・y²・x・y・定数の係数そのまま。"""
    a, b, cc, d, e, f = (_q(v) for v in (x2, xy, y2, x, y, c))
    if a == 0 and b == 0 and cc == 0:
        raise ValueError("not quadratic")
    At = sp.Matrix([[a, b / 2, d / 2], [b / 2, cc, e / 2], [d / 2, e / 2, f]])
    X, Y = sp.symbols("x y")
    orig = a * X ** 2 + b * X * Y + cc * Y ** 2 + d * X + e * Y + f
    v = sp.Matrix([X, Y, 1])
    ok = sp.expand((v.T * At * v)[0] - orig) == 0
    steps = [_step("係数を読む（xy・x・y の係数は半分にして置く）",
                   [f"x² の係数 {_t(a)}、xy の係数の半分 {_t(b / 2)}、y² の係数 {_t(cc)}、x の係数の半分 {_t(d / 2)}、y の係数の半分 {_t(e / 2)}、定数項 {_t(f)}"]),
             _step("対称行列に並べる", [], _ml(At), answer=True)]
    return Tool(answer=f"$$\\tilde{{A}} = {_ml(At)}$$ です（左上の 2×2 が 2 次の部分の行列 $A = {_ml(At[:2, :2])}$）。",
                method="$ax^2 + 2bxy + cy^2 + 2dx + 2ey + f = 0$ の係数を $\\tilde{A} = \\begin{pmatrix}a & b & d \\\\ b & c & e \\\\ d & e & f\\end{pmatrix}$ に並べます（xy・x・y の係数は半分）。",
                steps=steps, why="(x, y, 1) を左右から掛けると、もとの 2 次式に戻る対称行列です。",
                check="(x y 1) Ã ᵗ(x y 1) を展開すると、もとの式の左辺に戻る" if ok else "", ok=ok, echo=f"{sp.latex(orig)} = 0")


def line_symmetric(point, direction) -> Tool:
    """点と方向ベクトル（x = p + t d）から (x − p₁)/d₁ = (y − p₂)/d₂ = (z − p₃)/d₃。"""
    p, d = [_q(c) for c in point], [_q(c) for c in direction]
    if len(p) == 2 and len(d) == 2:  # 座標平面の直線（i049：2 成分を渡して失敗した）は ax + by = c の形で
        return line2d(point, direction=direction)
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
             _step("係数行列 A（左辺の係数だけ）", [], _ml(A), answer=True), _step("拡大係数行列 (A | b)（右に右辺の列を付ける）", [], _ml(Ab), answer=True)]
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
    cx = [(1, 2), (2, 0), (0, 1)]
    cdet = [{"text": f"{k + 1} 番目の成分：a の {p + 1}・{q + 1} 番目と b の {q + 1}・{p + 1} 番目でたすき掛け",
             "expr": f"{_pl(a[p])} \\times {_pl(b[q])} - {_pl(a[q])} \\times {_pl(b[p])}", "value": _l(c[k])}
            for k, (p, q) in enumerate(cx)]
    steps = [_step("外積 a × b を計算する", [f"a × b = {_vt(c)}"], detail=cdet, answer=True, independent=True),
             _step("3 本を列に並べた行列の行列式を計算する", [f"= {_t(d)}"], _ml(M), answer=True)]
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
             _step("先頭の 1 がある列を選ぶ", [f"{', '.join(f'{j + 1} 番目' for j in piv)}（階数 {len(piv)}）"], answer=True),
             _step("その列のもとのベクトルが基底", [", ".join(_vt(v) for v in basis)])]
    rest = [j for j in range(len(V)) if j not in piv]
    ok = sp.Matrix(basis).T.rank() == len(piv) == M.rank()
    return Tool(answer=f"基底の 1 つは $${',\\ '.join(_vl(v) for v in basis)}$$ で、次元は {len(piv)} です。",
                method="ベクトルを列に並べた行列を掃き出し、先頭の 1 がある列に対応するもとのベクトルを選びます（階数が次元）。",
                steps=steps, why=("先頭の 1 がない列のベクトルは、選んだベクトルの 1 次結合で表せるので、張る空間を変えずに取り除けます。"
                                  + (f"ここでは {', '.join(f'{j + 1} 番目' for j in rest)} のベクトルが取り除けます。" if rest else "")),
                check=f"選んだ {len(piv)} 本を並べた行列の階数も {len(piv)}（1 次独立）" if ok else "", ok=ok)


def kernel_image(A, name: str = "A") -> Tool:
    """f(x) = Ax の核 ker f と像 Im f（次元と基底）。name は質問での行列の名前。"""
    return _rename(_kernel_image(A), name)


def _kernel_image(A) -> Tool:
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    R, piv = M.rref()
    r = len(piv)
    ker = [v * sp.lcm([sp.fraction(c)[1] for c in v]) for v in M.nullspace()]
    im = [M.col(j) for j in piv]
    steps = [_step("掃き出して階段形にし、階数を求める", [f"階数 = {r}（0 でない行の数）"], _ml(R)),
             # 次元も答え（回答に「dim Ker f = …、dim Im f = … です」と書く）。ヒントはここで止める
             _step("dim Im f = 階数、dim ker f = 列の数 − 階数", [f"dim Im f = {r}", f"dim ker f = {M.cols} − {r} = {M.cols - r}"],
                   answer=True),
             _step("ker f の基底：Ax = 0 の解をパラメータのベクトルで表す", [", ".join(_vt(list(v)) for v in ker) or "（0 だけ）"],
                   answer=True),
             _step("Im f の基底：階段形で先頭の 1 がある列を、もとの行列から取る", [", ".join(_vt(list(v)) for v in im)])]
    ok = all((M * v).is_zero_matrix for v in ker) and r + len(ker) == M.cols
    # 部分空間が {0} のときは基底が無い（0 ベクトルは基底にならない）。以前は「Ker f が 0」を基底と書き、階数 0 の
    # Im f は空の $$$$ になっていた（2026-12-21 の定型文の洗い出し）
    kb = (f"Ker f の基底の 1 つは $${',\\ '.join(_vl(list(v)) for v in ker)}$$ です。" if ker
          else "Ker f は零部分空間 $\\{\\boldsymbol{0}\\}$ で、基底に並べるベクトルは 0 本です（次元 0）。")
    ib = (f"Im f の基底の 1 つは $${',\\ '.join(_vl(list(v)) for v in im)}$$ です。" if im
          else "Im f は零部分空間 $\\{\\boldsymbol{0}\\}$ で、基底に並べるベクトルは 0 本です（次元 0）。")
    return Tool(answer=f"$\\dim \\mathrm{{Ker}}\\, f = {M.cols - r}$、$\\dim \\mathrm{{Im}}\\, f = {r}$ です。{kb}{ib}",
                method="行列を掃き出して階数を求め、核（$A\\boldsymbol{x} = \\boldsymbol{0}$ の解）と像（列ベクトルの 1 次結合）の基底を読み取ります。",
                steps=steps, why="Im f は A の列ベクトルで張られるので、その次元は階数です。Ker f は Ax = 0 の解の全体で、自由に選べる未知数の数（列の数 − 階数）が次元になります（次元定理）。",
                check=f"Ker f の基底を A に掛けると 0 になり、{r} + {len(ker)} = {M.cols}（列の数）が成り立つ" if ok else "", ok=ok,
                echo=f"A = {_ml(M)}")


# ---------------------------------------------------------------------------
# 2 段階の計算（問いが求めるところまで計算する）
# 4 つ目の 60 問で、計算が途中で止まっていた：「平面の式」に外積だけ、「A=PDP⁻¹ に戻す」に P⁻¹ だけ、
# 「t=2 の点」に直線の式の変形だけ、「逆行列の (1,3) 成分だけ」に全成分。
# ---------------------------------------------------------------------------

def line_point(point, direction, t) -> Tool:
    """直線 x = p + t d の、t の値での点。"""
    p, d, tv = [_q(c) for c in point], [_q(c) for c in direction], _q(t)
    if len(p) != len(d):
        raise ValueError("size mismatch")
    X = [p[i] + d[i] * tv for i in range(len(p))]
    sums = ", ".join(f"{_t(p[i])} + {_p(tv)}×{_p(d[i])}" for i in range(len(p)))
    steps = [_step(f"t = {_t(tv)} を代入する", [f"{_vt(p)} + {_p(tv)}{_vt(d)} = ({sums}) = {_vt(X)}"])]
    ok = all(sp.simplify(X[i] - p[i] - tv * d[i]) == 0 for i in range(len(p)))
    return Tool(answer=f"$t = {_l(tv)}$ のときの点は $({', '.join(_l(c) for c in X)})$ です。",
                method="直線の式の $t$ に値を代入すると、直線上の点が 1 つ決まります。",
                steps=steps,
                why=f"$t$ は、点 {_vt(p)} から方向ベクトル {_vt(d)} の何倍だけ進むかを表す数（パラメータ）です。$t$ を動かすと、点が直線の上を動きます。",
                check=f"{_vt(X)} − {_vt(p)} = {_vt([X[i] - p[i] for i in range(len(p))])} が方向ベクトルの {_t(tv)} 倍になっている" if ok else "",
                ok=ok, echo=f"\\text{{点}} {_vl(p)},\\ \\text{{方向}} {_vl(d)},\\ t = {_l(tv)}")


def plane_two_directions(point, u, v) -> Tool:
    """点を通り、2 つの方向ベクトル u, v を含む平面の方程式（外積で法線 → 平面の式）。"""
    p, a, b = [_q(c) for c in point], [_q(c) for c in u], [_q(c) for c in v]
    if not (len(p) == len(a) == len(b) == 3):
        raise ValueError("need 3D")
    nv = [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    if all(c == 0 for c in nv):
        raise ValueError("directions are parallel")
    raw = list(nv)
    g = sp.gcd_list([c for c in nv if c != 0]) if all(c.is_Integer for c in nv) else 1
    nv = [c / g for c in nv]
    t = plane_point_normal(p, nv)
    cross_ops = [f"u × v = ({_p(a[1])}×{_p(b[2])} − {_p(a[2])}×{_p(b[1])}, {_p(a[2])}×{_p(b[0])} − {_p(a[0])}×{_p(b[2])}, "
                 f"{_p(a[0])}×{_p(b[1])} − {_p(a[1])}×{_p(b[0])}) = {_vt(raw)}"]
    if g != 1:
        cross_ops.append(f"共通の数 {_t(g)} で割って n = {_vt(nv)}（向きが同じなら法線ベクトルに使える）")
    steps = [_step("外積で法線ベクトルを求める", cross_ops)] + t.steps
    d = sum(nv[i] * p[i] for i in range(3))
    ok = (sum(nv[i] * a[i] for i in range(3)) == 0 and sum(nv[i] * b[i] for i in range(3)) == 0
          and sum(nv[i] * p[i] for i in range(3)) == d)
    return Tool(answer=t.answer,
                method="平面に含まれる 2 つのベクトルの外積が法線ベクトルになるので、外積を求めてから、通る点と法線ベクトルで平面の式をつくります。",
                steps=steps, why="外積 u × v は u にも v にも垂直なので、u と v を含む平面に垂直（法線ベクトル）です。",
                check=f"n·u = 0、n·v = 0 で、点 {_vt(p)} も式を満たす" if ok else "", ok=ok,
                echo=f"\\text{{点}} {_vl(p)},\\ \\boldsymbol{{u}} = {_vl(a)},\\ \\boldsymbol{{v}} = {_vl(b)}")


def line_image(matrix, point, direction) -> Tool:
    """直線 x = p + t d を行列 A で移した図形（直線か 1 点）。"""
    A = sp.Matrix([[_q(c) for c in r] for r in matrix])
    p, d = sp.Matrix([_q(c) for c in point]), sp.Matrix([_q(c) for c in direction])
    if A.cols != len(p) or len(p) != len(d) or A.rows != A.cols:
        raise ValueError("size mismatch")
    q, e = A * p, A * d
    steps = [_step("直線上の点を t で表す", [f"x = {_vt(list(p))} + t{_vt(list(d))}"]),
             _step("A を掛ける（1 次変換は和とスカラー倍を保つ）", [f"A(p + td) = Ap + t·Ad = {_vt(list(q))} + t{_vt(list(e))}"])]
    echo = f"A = {_ml(A)},\\ \\text{{点}} {_vl(list(p))},\\ \\text{{方向}} {_vl(list(d))}"
    if e.is_zero_matrix:
        return Tool(answer=f"直線上の点は、すべて 1 点 $({', '.join(_l(c) for c in q)})$ に移ります。",
                    method="直線上の点を $t$ で表して $A$ を掛け、移った点の形を調べます。", steps=steps,
                    why="方向ベクトルの像 Ad が 0 ベクトルなので、t を動かしても像が動きません。", ok=True, echo=echo)
    if A.rows == 2:
        # 移った直線の式 e₂(x − q₁) − e₁(y − q₂) = 0
        a, b = e[1], -e[0]
        c = a * q[0] + b * q[1]
        g = sp.gcd_list([x for x in (a, b, c) if x != 0]) if all(x.is_Integer for x in (a, b, c)) else 1
        a, b, c = a / g, b / g, c / g
        if a < 0 or (a == 0 and b < 0):
            a, b, c = -a, -b, -c
        eq = f"{_lin([a, b], ['x', 'y'])} = {_l(c)}"
        if b != 0:
            eq_y = f"y = {_l(sp.nsimplify(-a / b))}x" + ("" if c == 0 else f" {'+' if c / b > 0 else '-'} {_l(abs(c / b))}")
            eq = f"{eq_y}\\quad({eq})"
        steps.append(_step("t を消して式にする", [f"方向 {_vt(list(e))} で点 {_vt(list(q))} を通る直線"]))
        ok = all(sp.simplify(a * (q[0] + s * e[0]) + b * (q[1] + s * e[1]) - c) == 0 for s in (0, 1, 2))
        return Tool(answer=f"直線は、直線 $${eq}$$ に移ります。",
                    method="直線上の点を $t$ で表して $A$ を掛けると、移った点も $t$ の 1 次式になり、直線を表します。",
                    steps=steps, why="1 次変換は f(p + td) = f(p) + t f(d) なので、直線は「点 f(p) を通り方向 f(d) の直線」に移ります（f(d) が 0 なら 1 点）。",
                    check="t = 0, 1, 2 の点の像が、どれも式を満たす" if ok else "", ok=ok, echo=echo)
    steps.append(_step("移った図形", [f"点 {_vt(list(q))} を通り方向 {_vt(list(e))} の直線"]))
    return Tool(answer=f"直線は、点 $({', '.join(_l(c) for c in q)})$ を通り方向ベクトル $({', '.join(_l(c) for c in e)})$ の直線に移ります。",
                method="直線上の点を $t$ で表して $A$ を掛けると、移った点も $t$ の 1 次式になり、直線を表します。",
                steps=steps, why="1 次変換は f(p + td) = f(p) + t f(d) なので、直線は「点 f(p) を通り方向 f(d) の直線」に移ります。",
                ok=True, echo=echo)


_A_WORD = re.compile(r"(?<![A-Za-z\\{_])A(?![A-Za-z}_])")


def _rename(t: Tool, name: str | None) -> Tool:
    """道具の文の行列名 A を、質問での名前にする（余因子行列 \\tilde{A} も \\tilde{B} に）。"""
    if not name or name == "A" or not re.fullmatch(r"[A-Z]", name):
        return t
    sub = lambda x: _A_WORD.sub(name, x).replace("\\tilde{A}", f"\\tilde{{{name}}}") if isinstance(x, str) else x  # noqa: E731
    t.answer, t.method, t.why, t.check, t.echo = map(sub, (t.answer, t.method, t.why, t.check, t.echo))
    for st in t.steps:
        st["label"] = sub(st["label"])
        st["ops"] = [sub(o) for o in st["ops"]]
    return t


def inverse_entry(A, i: int, j: int, name: str = "A") -> Tool:
    """逆行列の (i, j) 成分だけを余因子で：(A⁻¹)ᵢⱼ = ãⱼᵢ / |A|（添字が逆になる）。name は質問での行列の名前。"""
    return _rename(_inverse_entry(A, i, j), name)


def _inverse_entry(A, i: int, j: int) -> Tool:
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    i, j = int(i), int(j)
    if M.rows != M.cols or not (1 <= i <= M.rows and 1 <= j <= M.cols):
        raise ValueError("bad size or index")
    d = M.det()
    steps = [_step("|A| を求める", [f"|A| = {_t(d)}"])]
    if d == 0:
        return Tool(answer="$|A| = 0$ なので、$A$ は逆行列を持ちません。", method="逆行列は |A| ≠ 0 のときだけあります。",
                    steps=steps, why="A⁻¹ = (1/|A|) Ã なので、|A| = 0 では割れません。", ok=True, echo=f"A = {_ml(M)}")
    minor = M.minor_submatrix(j - 1, i - 1)
    m = minor.det()
    sign = (-1) ** (i + j)
    c = sign * m
    val = c / d
    steps += [_step(f"(A⁻¹) の ({i},{j}) 成分には、余因子 ã_{j}{i}（添字が逆）を使う：{j} 行と {i} 列を取り除く", [], _ml(minor)),
              # 余因子は |A| で割るだけで答えになる（|A| = ±1 なら答えそのもの）ので答えの段（2026-12-21 の手元の確認）
              _step("小行列式に符号を付ける", [f"ã_{j}{i} = (−1)^({j}+{i}) × {_p(m)} = {_t(c)}"], answer=True),
              _step("|A| で割る", [f"ã_{j}{i} / |A| = {_t(c)} / {_p(d)} = {_t(val)}"])]
    ok = sp.simplify(M.inv()[i - 1, j - 1] - val) == 0
    return Tool(answer=f"$A^{{-1}}$ の $({i},{j})$ 成分は $\\dfrac{{\\tilde{{a}}_{{{j}{i}}}}}{{|A|}} = {_l(val)}$ です。",
                method=f"$A^{{-1}} = \\dfrac{{1}}{{|A|}}\\tilde{{A}}$ の 1 つの成分だけを使います。$({i},{j})$ 成分は、余因子 $\\tilde{{a}}_{{{j}{i}}}$ を $|A|$ で割った数です。",
                steps=steps,
                why="余因子行列 Ã は、余因子を並べてから転置した行列なので、(i, j) 成分には ã_ji が入ります（添字が逆になるところが間違えやすい）。",
                check=f"逆行列を全部求めると、({i},{j}) 成分は {_t(val)} で一致する" if ok else "", ok=ok, echo=f"A = {_ml(M)}")


def reconstruct(P, D, form: str = "PinvAP") -> Tool:
    """P⁻¹AP = D（form="PinvAP"）なら A = PDP⁻¹、PAP⁻¹ = D（form="PAPinv"）なら A = P⁻¹DP。"""
    Pm = sp.Matrix([[_q(c) for c in r] for r in P])
    Dm = sp.Matrix([[_q(c) for c in r] for r in D])
    if Pm.rows != Pm.cols or Pm.shape != Dm.shape or Pm.det() == 0:
        raise ValueError("P must be square, invertible, same size as D")
    Pi = Pm.inv()
    if form == "PAPinv":
        A = Pi * Dm * Pm
        steps = [_step("PAP⁻¹ = D の両辺に、左から P⁻¹、右から P を掛ける", ["A = P⁻¹DP"]),
                 _step("P⁻¹ を求める", [], _ml(Pi)),
                 _step("P⁻¹D を計算する", [], _ml(Pi * Dm)),
                 _step("(P⁻¹D)P を計算する", [], _ml(A))]
        ok = (Pm * A * Pi - Dm).is_zero_matrix
        rel, back = "PAP^{-1} = D", "P^{-1}DP"
    else:
        A = Pm * Dm * Pi
        steps = [_step("P⁻¹AP = D の両辺に、左から P、右から P⁻¹ を掛ける", ["PP⁻¹ = E なので A = PDP⁻¹"]),
                 _step("P⁻¹ を求める", [], _ml(Pi)),
                 _step("PD を計算する", [], _ml(Pm * Dm)),
                 _step("(PD)P⁻¹ を計算する", [], _ml(A))]
        ok = (Pi * A * Pm - Dm).is_zero_matrix
        rel, back = "P^{-1}AP = D", "PDP^{-1}"
    return Tool(answer=f"元の行列は $$A = {back} = {_ml(A)}$$ です。",
                method=f"${rel}$ の両辺に、$P$ と $P^{{-1}}$ を外側から掛けて $A$ だけにします。",
                steps=steps, why="P と P⁻¹ を掛けると単位行列 E になって消えるので、A を取り出せます（掛ける向き：左から掛けたものは左に、右から掛けたものは右に付く）。",
                check=f"求めた A で {rel.split(' = ')[0]} を計算すると D に戻る" if ok else "", ok=ok,
                echo=f"P = {_ml(Pm)},\\ D = {_ml(Dm)}")


def _estr(c) -> str:
    """エンジンに渡す成分の文字列。小数（√3 を 1.7320508… と書いたもの）は厳密な数に戻せるときだけ使う
    （6 つ目の 120 問の h116：エンジンは "1.7320508075688772" を有限小数の分数として計算し、固有値を誤った）。"""
    if isinstance(c, float) and not c.is_integer():
        v = _exact(c)
        if v is None:
            raise ValueError(f"inexact number {c}")
        return str(v)
    if isinstance(c, sp.Basic):
        return str(c)
    return str(c).replace("−", "-")


def _polar_of(z) -> tuple[str, str]:
    """複素数 z の極形式（LaTeX, 文）。偏角は −180° < θ ≦ 180° の度と、ラジアン。"""
    r, th = sp.simplify(sp.Abs(z)), sp.simplify(sp.arg(z))
    deg = sp.nsimplify(th * 180 / sp.pi)
    ang_l = f"{_l(deg)}^\\circ" if deg.is_Rational else _l(th)
    head = "" if r == 1 else _l(r)
    tex = f"{head}\\left(\\cos({ang_l}) + i\\sin({ang_l})\\right)"
    return tex, f"r = {_t(r)}、θ = " + (f"{_t(deg)}°（{_t(th)}）" if deg.is_Rational else _t(th))


def _symbolic_inverse(A, nm: str = "A") -> Tool:
    """文字を含む行列の逆行列：A⁻¹ = (1/|A|) × 余因子行列（|A| ≠ 0 のとき）。|A| = 0 になる文字の値も示す。"""
    M = sp.Matrix([[_q(c) for c in r] for r in A])
    if M.rows != M.cols or M.rows > 4:
        raise ValueError("square matrices up to 4x4 only")
    d = sp.factor(M.det())
    if d == 0:
        raise ValueError("singular for every value")
    adj = M.adjugate().applyfunc(sp.factor)
    inv = (adj / d).applyfunc(sp.factor)
    syms = sorted(d.free_symbols, key=str)
    real_zero = []
    if len(syms) == 1:
        real_zero = [v for v in sp.solve(sp.Eq(d, 0), syms[0]) if v.is_real]
    steps = [_step(f"行列式 |{nm}| を文字の式で計算する", [f"|{nm}| = {_t(d)}"]),
             _step("余因子 ã_ij を並べ、転置して余因子行列をつくる", [], _ml(adj)),
             _step(f"|{nm}| で割る：{nm}⁻¹ = (1/|{nm}|) × 余因子行列", [], _ml(inv), answer=True)]
    if len(syms) == 1:
        z = ", ".join(_t(v) for v in real_zero)
        cond = (f"{syms[0]} = {z} のとき |{nm}| = 0 で逆行列はありません" if real_zero
                else f"|{nm}| = {_t(d)} は実数の {syms[0]} では 0 にならないので、どんな {syms[0]} でも逆行列があります")
        steps.append(_step(f"|{nm}| = 0 になる {syms[0]} を調べる", [cond]))
    ok = (M * inv).applyfunc(sp.simplify) == sp.eye(M.rows)
    head = f"$|{nm}| = {_l(d)} \\neq 0$ のとき、" if len(syms) >= 2 else ""  # 文字が 2 つ以上：0 になる値を並べられないので条件をそのまま
    if len(syms) == 1:
        head = (f"${syms[0]} = {',\\ '.join(_l(v) for v in real_zero)}$ のとき $|{nm}| = 0$ で逆行列はなく、それ以外のとき" if real_zero
                else f"$|{nm}| = {_l(d)}$ は 0 にならないので、どんな実数の ${syms[0]}$ でも逆行列があり、")
    return Tool(answer=f"{head}$${nm}^{{-1}} = {_ml(inv)}$$ です。",
                method=f"文字を含むので、余因子を使って ${nm}^{{-1}} = \\dfrac{{1}}{{|{nm}|}}\\tilde{{{nm}}}$（$\\tilde{{{nm}}}$ は余因子行列）で求めます。",
                steps=steps, why="逆行列は |A| ≠ 0 のときだけ存在し、余因子行列を |A| で割ったものになります。",
                check=f"{nm} と求めた行列の積を計算すると単位行列になる" if ok else "", ok=ok, echo=f"{nm} = {_ml(M)}",
                extra={"what": f"文字を含む行列 {nm} の逆行列（と、逆行列をもつ条件）"})


def matrix_op(operation: str, A=None, B=None, b=None, vectors=None, n=None, method=None, name=None, polar=False) -> Tool:
    """行列の計算エンジン（calc.engine）の計算を、ほかの道具と同じ形で返す（問いの分解で、方法の指定も渡す）。
    name：質問でその行列に付いている名前（「B = [[…]]」なら B）。どの行列も A と呼ぶと、別の行列の |A| と取り違える
    （h113：2 次曲線の 3×3 の行列 Ã の行列式を「|A| = −9」と書き、後の処理が A（2×2）の行列式 1 に「直した」）。
    polar：固有値が複素数のとき、極形式も添える（h116「固有値を極形式で」に、モデルが固有値を自分で書き写して計算していた）。"""
    from calc.engine import compute
    from calc.schema import ExtractedProblem

    from . import calc_flow as CF
    from . import calc_text as CT
    from . import generate as G

    def s(M):
        return [[_estr(c) for c in r] for r in M]

    nm = name if isinstance(name, str) and re.fullmatch(r"[A-Z]", name or "") and name not in ("E", "O") else "A"
    mats: dict = {}
    if A:
        mats[nm] = s(A)
    if B:
        mats["B" if nm != "B" else "C"] = s(B)
    if vectors:
        mats["vectors"] = s(vectors)
    vecs = {"b": [_estr(x) for x in b]} if b else {}
    params = {"n": str(n)} if n not in (None, "") else {}
    p = ExtractedProblem(operation=operation, matrices=mats, vectors=vecs, params=params, method_hint=method or None)
    res = compute(p, timeout_s=3.0)
    if res.special_case == "unsupported" and operation == "inverse" and A and any(
            not _q(c).is_number for r in A for c in r if not isinstance(c, (int, float))):
        # 文字を含む行列の逆行列は、計算エンジンが扱わない（7 つ目の 300 問 i137・i178 で捨てていた）。余因子で組み立てる
        return _symbolic_inverse(A, nm)
    if res.special_case in ("unsupported", "timeout", "too_large"):
        raise ValueError(f"engine: {res.special_case}")
    polar_ok = True
    if polar and operation in ("eigen", "diagonalize") and A:
        # 極形式はエンジンの結果（res）そのものに足す。計算だけの質問は res から回答を作り直す（calc_flow.from_problem）ので、
        # Tool の文だけに足すと消えていた（E1 の確認：h116 の 2 回とも極形式が回答に無かった）
        from calc.schema import Step

        Mx = sp.Matrix([[_q(c) for c in r] for r in A])
        cx = sorted({z for z in Mx.eigenvals(multiple=True) if not sp.im(z) == 0}, key=lambda w: -float(sp.im(w)))
        if cx:
            ops, parts = [], []
            for z in cx:
                r_, th = sp.simplify(sp.Abs(z)), sp.simplify(sp.arg(z))
                deg = sp.nsimplify(th * 180 / sp.pi)
                ang = f"{_t(deg)}°" if deg.is_Rational else _t(th)
                ang = f"({ang})" if ang.startswith("−") else ang
                ops.append(f"λ = {_t(z)}：r = {_t(r_)}、θ = {ang.strip('()')}" + (f"（{_t(th)}）" if deg.is_Rational else ""))
                parts.append(f"λ = {_t(z)} = {'' if r_ == 1 else _t(r_)}(cos {ang} + i sin {ang})")
            res.steps.append(Step(id=f"S{len(res.steps) + 1}", label="固有値を極形式 r(cos θ + i sin θ) で書く（r は大きさ、θ は偏角）", ops=ops))
            res.answer = res.answer.rstrip() + " 極形式では " + "、".join(parts) + "。"
            polar_ok = all(abs(complex(sp.N(sp.Abs(z) * sp.exp(sp.I * sp.arg(z)))) - complex(sp.N(z))) < 1e-9 for z in cx)
    ph = G.placeholders(p, res)
    text = CT.compose(p, res, ph) if CT.supported(res) else G.deterministic_calc_text(p, res)
    before, _, after = text.partition(STEPS_MARK)
    ok = all(c.ok for c in res.checks) and polar_ok
    steps = CF._steps_view(res)
    for st in steps:  # 虚数単位をエンジンの行列表示が I と書く（教科書は i）
        if st.get("after_latex"):
            st["after_latex"] = re.sub(r"(?<![A-Za-z\\])I(?![A-Za-z])", "i", st["after_latex"])
    before = before.strip()
    what = {"det": f"行列 {nm} の行列式", "inverse": f"{nm} の逆行列", "solve": "連立 1 次方程式の解", "rank": f"{nm} の階数",
            "rref": f"{nm} を掃き出した簡約な行列", "eigen": f"{nm} の固有値と固有ベクトル",
            "diagonalize": f"{nm} を対角化する P と P⁻¹{nm}P（対角化できないときは、固有空間の次元と 1 次独立な固有ベクトルの本数）",
            "power": f"{nm} の {n} 乗", "transpose": f"{nm} の転置行列 ᵗ{nm}（すべての成分）", "independence": "ベクトルが 1 次独立かどうか（1 次従属なら 1 次関係式の例も）"}.get(operation, operation)
    if operation == "solve" and method:
        what += f"（{method}）"
    if polar and "極形式では" in res.answer:
        what += "と、複素数の固有値の極形式"
    return Tool(answer=before, method="", steps=steps, why=after.strip(), ok=ok,
                echo=G.echo_latex(p), extra={"problem": p, "result": res, "what": what})


# ---------------------------------------------------------------------------
# 式の文字列・番号を受け取って、コードが行列を作る道具（E1）
# モデルに小行列・係数行列・像・2 次曲線の行列を作らせると、書き写しで誤った（h065, h071, h079, h102, h114）。
# モデルは質問の式・行列をそのまま写すだけにし、行列はここで作る。
# ---------------------------------------------------------------------------

def _syms_sorted(syms) -> list:
    return sorted(syms, key=lambda v: str(v))


def _unknowns(syms, unknowns=None) -> list[sp.Symbol]:
    if unknowns:
        return [sp.Symbol(str(u).replace("_", "").replace("{", "").replace("}", "")) for u in unknowns]
    sub = sorted([v for v in syms if re.fullmatch(r"x\d+", v.name)], key=lambda v: int(v.name[1:]))
    if sub:
        return sub
    return [sp.Symbol(c) for c in "xyzw" if sp.Symbol(c) in syms]


def _system_parts(equations, unknowns=None):
    """式の文字列 → (A, b, 未知数, 文字)。1 次式でなければ ValueError。"""
    from .calc_inputs import parse_equation

    if isinstance(equations, str):
        equations = [e for e in re.split(r"[,、，;]", equations) if "=" in e]
    exprs = [e if isinstance(e, sp.Basic) else parse_equation(e) for e in equations]  # 読み取り済みの式（左辺 − 右辺）もそのまま受ける
    syms = set().union(*(e.free_symbols for e in exprs)) if exprs else set()
    xs = _unknowns(syms, unknowns)
    if not exprs or not xs:
        raise ValueError("no unknowns")
    params = _syms_sorted(syms - set(xs))
    A, b = [], []
    for e in exprs:
        poly = sp.Poly(e, *xs)
        if poly.total_degree() > 1:
            raise ValueError("not linear")
        A.append([sp.factor(poly.coeff_monomial(x)) for x in xs])
        b.append(sp.factor(-poly.coeff_monomial(1)))
    return sp.Matrix(A), sp.Matrix(b), xs, params


def linear_system(equations, operation: str = "solve", method=None, unknowns=None) -> Tool:
    """連立 1 次方程式（_linear_system）。未知数が x, y, z の順でないとき（y, z など）は、計算の中では x, y, … と書くので、
    その対応を答えと読む段に書き添える（y + z = 3, y − z = 1 に「x = 2, y = 1」とだけ答え、y の値に見えた：2026-12-21 astra6.3）。"""
    t = _linear_system(equations, operation, method, unknowns)
    try:
        xs = _system_parts(equations, unknowns)[2]
    except Exception:  # noqa: BLE001 - 読めなければ _linear_system がすでに失敗している
        return t
    names = [str(x) for x in xs]
    calc = (["x", "y", "z"][:len(names)] if len(names) <= 3 else ["x", "y", "z", "w"] if len(names) == 4
            else [f"x{i + 1}" for i in range(len(names))])  # 計算エンジンの名前（calc._common.var_names と同じ）
    if names != calc:
        note = f"（計算では、未知数 {', '.join(names)} を順に {', '.join(calc)} と書いています）"
        a = t.answer or ""
        t.answer = a.replace("。", "。" + note, 1) if "。" in a else a + note
        if t.steps:
            t.steps[0] = dict(t.steps[0], ops=list(t.steps[0].get("ops") or []) + [note])
    return t


def _linear_system(equations, operation: str = "solve", method=None, unknowns=None) -> Tool:
    """連立 1 次方程式を式の文字列のまま受け取り、係数行列 A・右辺 b・拡大係数行列をコードが作ってから計算する。
    operation：solve（解く。method：cramer / inverse_method / row_reduction）、matrix_form（Ax = b の形）、
    det_zero（|A| = 0 になる文字の値）、rref（拡大係数行列を掃き出す）、rank。
    h071「ax+y=1, x+ay=2」の係数行列を、分解のモデルが [[1,1],[1,a]] と書き写していた。"""
    A, bv, xs, params = _system_parts(equations, unknowns)
    names = [str(x) for x in xs]
    Ab = A.row_join(bv)
    eqs_tex = ",\\ ".join(f"{_lin(list(A.row(i)), names)} = {_l(bv[i])}" for i in range(A.rows))
    read = _step("式から係数行列 A と右辺 b を読む（各式の未知数の係数を行に並べる）",
                 [f"未知数：{', '.join(names)}"] + ([f"文字：{', '.join(map(str, params))}"] if params else []),
                 f"A = {_ml(A)},\\quad \\boldsymbol{{b}} = {_vl(list(bv))}")
    echo = eqs_tex
    if operation == "matrix_form":
        t = system_matrix_form([[str(c) for c in A.row(i)] for i in range(A.rows)], [str(c) for c in bv])
        # A と b そのものが答えなので、読む段には行列を載せない（ヒントの 1 段目で A が見えた：astra6.3 の洗い出し）
        t.steps = [dict(read, after_latex=None)] + t.steps[1:]
        t.echo = echo
        t.extra["what"] = "連立 1 次方程式の係数行列・拡大係数行列（Ax = b の形）"
        return t
    if operation == "solve" and A.rows != A.cols:
        # 式の数と未知数の数が違う連立方程式（解が無数・解なし）は掃き出しで解く（7 つ目の 300 問 i093 で捨てていた）
        if params:
            raise ValueError("letters in a non-square system")
        t = matrix_op("solve", A=[[str(c) for c in A.row(i)] for i in range(A.rows)], b=[str(c) for c in bv], method="row_reduction")
        t.steps = [read] + t.steps
        t.echo = echo
        t.extra["what"] = "連立 1 次方程式の解（任意定数を含む一般の解）"
        return t
    detA = sp.factor(A.det()) if A.rows == A.cols else None
    bad_vals, dp = [], None
    if detA is not None and detA.free_symbols:
        # 行列式に入っている文字について解く（右辺だけにある文字 b は別。h039 で文字が 2 つあると解かずに
        # 「|A| = a − 4 は 0 になりません」と誤って書いていた：e1_plan_only_cover）
        ds = sorted(detA.free_symbols, key=str)
        if len(ds) != 1:
            raise ValueError("determinant with two or more letters")
        dp = ds[0]
        bad_vals = [sp.nsimplify(v) for v in sp.solve(sp.Eq(detA, 0), dp) if v.is_real is not False]  # 実数の値だけ（同上）
    if operation == "det_zero":
        if detA is None or dp is None:
            raise ValueError("det_zero needs a square system whose determinant has a letter")
        steps = [read, _step("係数行列の行列式を文字の式で計算する", [f"|A| = {_t(detA)}"], _ml(A)),
                 _step("|A| = 0 を解く", [f"{dp} = " + ", ".join(_t(v) for v in bad_vals) if bad_vals else "解なし"], answer=True)]
        ok = all(sp.simplify(detA.subs(dp, v)) == 0 for v in bad_vals)
        if not bad_vals:
            ans = f"$|A| = {_l(detA)}$ が 0 になる ${dp}$ はありません。"
        else:
            ans = (f"係数行列の行列式は $|A| = {_l(detA)}$ で、${dp} = {',\\ '.join(_l(v) for v in bad_vals)}$ のとき $|A| = 0$ になります"
                   "（このときクラメルの公式・逆行列は使えません）。")
            # その値で、解が無数にあるか・解が無いか（係数行列と拡大係数行列の階数を比べる。右辺の文字の条件も求める）
            others = [q for q in params if q != dp]
            for v in bad_vals:
                Av, Abv = A.subs(dp, v), Ab.subs(dp, v)
                r = Av.rank()
                minors = []
                from itertools import combinations
                for rows in combinations(range(Abv.rows), r + 1):
                    for cols in combinations(range(Abv.cols), r + 1):
                        m_ = sp.expand(Abv.extract(list(rows), list(cols)).det())
                        if m_ != 0:
                            minors.append(m_)
                if not minors:
                    txt = f"{dp} = {_t(v)} のとき、係数行列と拡大係数行列の階数はどちらも {r} で、解は無数にあります。"
                    ok = ok and Abv.rank() == r
                elif others and all(m_.free_symbols for m_ in minors):
                    cond = sp.solve(minors, others, dict=True)
                    if cond:
                        cs = "、".join(f"{k} = {_t(w)}" for c_ in cond for k, w in c_.items())
                        txt = (f"{dp} = {_t(v)} のとき、{cs} なら係数行列と拡大係数行列の階数はどちらも {r} で解は無数にあり、"
                               "それ以外では解がありません。")
                        ok = ok and all(Abv.subs(c_).rank() == r for c_ in cond)
                    else:
                        txt = f"{dp} = {_t(v)} のとき、拡大係数行列の階数が係数行列の階数 {r} より大きくなり、解はありません。"
                else:
                    txt = f"{dp} = {_t(v)} のとき、拡大係数行列の階数が係数行列の階数 {r} より大きくなり、解はありません。"
                    ok = ok and Abv.rank() > r
                steps.append(_step(f"{dp} = {_t(v)} のときの階数を比べる", [txt], _ml(Abv)))
                ans += txt.replace(f"{dp} = {_t(v)} のとき、", f"${dp} = {_l(v)}$ のとき、")
        return Tool(answer=ans, method="式から係数行列を作り、その行列式が 0 になる文字の値を求めます。", steps=steps,
                    why="クラメルの公式は |A| で割るので、|A| = 0 のときは使えません（解が無いか、無数にあります）。",
                    check=f"{dp} = " + ", ".join(_t(v) for v in bad_vals) + " を代入すると |A| = 0" if ok and bad_vals else "",
                    ok=ok, echo=echo, extra={"what": "係数行列の行列式が 0 になる文字の値（そのとき解が無数か・無いか）"})
    if operation in ("rref", "rank"):
        t = matrix_op("rref" if operation == "rref" else "rank", A=[[str(c) for c in Ab.row(i)] for i in range(Ab.rows)])
        t.steps = [read, _step("拡大係数行列 (A | b) をつくる", [], _ml(Ab))] + t.steps
        t.echo = echo
        t.extra["what"] = "拡大係数行列の掃き出し" if operation == "rref" else "拡大係数行列の階数"
        return t
    t = matrix_op("solve", A=[[str(c) for c in A.row(i)] for i in range(A.rows)], b=[str(c) for c in bv], method=method)
    t.steps = [read] + t.steps
    t.echo = echo
    if bad_vals and detA is not None:
        # 解の段のあとに「|A| = 0 になる値」の段を足すので、解の段に答えの印を付ける（最後の段だけを答えとして伏せると、
        # ヒントで解そのものが見えた：2026-12-21 の手順の洗い出し）
        if t.steps:
            t.steps[-1]["answer"] = True
        cond = ",\\ ".join(_l(v) for v in bad_vals)
        t.answer += (f"\n\nただし、係数行列の行列式は $|A| = {_l(detA)}$ なので、これは ${dp} \\neq {cond}$ のときです"
                     f"（${dp} = {cond}$ のときは $|A| = 0$ で、" + ("クラメルの公式は使えません）。" if method == "cramer" else "解は 1 つに決まりません）。"))
        t.steps.append(_step("|A| = 0 になる文字の値（このときは使えない）", [f"|A| = {_t(detA)} = 0 ⇔ {dp} = " + ", ".join(_t(v) for v in bad_vals)]))
        t.ok = t.ok and all(sp.simplify(detA.subs(dp, v)) == 0 for v in bad_vals)
    # 検算：もとの式に解を代入する（エンジンの解を使わず、sympy で解いて比べる）
    if A.rows == A.cols and detA is not None and detA != 0:
        sol = A.LUsolve(bv) if not params else A.adjugate() * bv / A.det()
        t.ok = t.ok and all(sp.simplify((A * sol - bv)[i]) == 0 for i in range(A.rows))
    t.extra["what"] = "連立 1 次方程式の解" + ("（クラメルの公式。|A| と、j 列目を右辺に置きかえた行列式 |A_j| の値も手順に表示）" if method == "cramer" else "")
    return t


def linear_map(formula: str, point=None) -> Tool:
    """写像の式 f(x,y,z)=(x+y, y−z) から、線形写像かどうか（定義の 2 条件）と表現行列。像はコードが代入して作る。
    h102 で、分解のモデルが f(e2) を (0,1)（正しくは (1,1)）と暗算して表現行列の道具に渡していた。"""
    from .calc_inputs import parse_map

    xs, comps = parse_map(formula)
    n, m = len(xs), len(comps)
    fname = (re.match(r"\s*([A-Za-z])\s*\(", formula) or [None, "f"])[1]
    us = sp.symbols(f"u1:{n + 1}")
    vs = sp.symbols(f"v1:{n + 1}")
    c = sp.Symbol("c")

    def F(vals):
        return [sp.expand(e.subs(dict(zip(xs, vals)), simultaneous=True)) for e in comps]

    linear = True
    for e in comps:
        try:
            poly = sp.Poly(e, *xs)
        except sp.PolynomialError:
            linear = False
            break
        if poly.total_degree() > 1 or poly.coeff_monomial(1) != 0 or any(co.free_symbols & set(xs) for co in poly.coeffs()):
            linear = False
    f_uv = F([u + v for u, v in zip(us, vs)])
    sum_f = [sp.expand(a + b) for a, b in zip(F(us), F(vs))]
    f_cu = F([c * u for u in us])
    c_fu = [sp.expand(c * a) for a in F(us)]
    cond1 = all(sp.expand(a - b) == 0 for a, b in zip(f_uv, sum_f))
    cond2 = all(sp.expand(a - b) == 0 for a, b in zip(f_cu, c_fu))
    tup = lambda v: "(" + ", ".join(_t(x) for x in v) + ")"
    un, vn = tup(us), tup(vs)
    steps = [_step(f"条件 (1) {fname}(u + v) = {fname}(u) + {fname}(v)：u = {un}、v = {vn} を代入する",
                   [f"{fname}(u + v) = {tup(f_uv)}", f"{fname}(u) + {fname}(v) = {tup(sum_f)}",
                    "どの成分も等しい" if cond1 else "等しくない成分がある"]),
             _step(f"条件 (2) {fname}(cu) = c{fname}(u)：c を数として代入する",
                   [f"{fname}(cu) = {tup(f_cu)}", f"c{fname}(u) = {tup(c_fu)}", "どの成分も等しい" if cond2 else "等しくない成分がある"])]
    echo = f"{fname}({', '.join(map(str, xs))}) = ({', '.join(_l(e) for e in comps)})"
    if not (cond1 and cond2 and linear):
        # 反例を数で示す。実際に値が違う組を探して出す（いつも e₁ と c = 2 にしていて、f(x, y) = (xy, x) では
        # 両辺が同じ値になり、反例になっていなかった：2026-12-21 の定型文の洗い出し）。見つからなければ出さない
        steps += _nonlinear_example(F, n, fname, tup)
        which = "(1)" if not cond1 else "(2)"
        return Tool(answer=f"${fname}$ は線形写像ではありません（条件 {which} が成り立たない）。",
                    method="線形写像の定義の 2 つの条件（和を保つ・スカラー倍を保つ）に、文字のベクトルを代入して確かめます。",
                    steps=steps, why="成分に定数項や 2 次以上の項があると、和やスカラー倍を保ちません。", ok=not (cond1 and cond2),
                    echo=echo, extra={"what": f"{fname} が線形写像かどうか"})
    E = sp.eye(n)
    imgs = [F(list(E.col(j))) for j in range(n)]
    Amat = sp.Matrix(imgs).T
    steps.append(_step("基本ベクトルの像を代入して求める", [f"{fname}(e{j + 1}) = {tup(imgs[j])}" for j in range(n)],
                       answer=True))  # 像が表現行列の列そのもの（ヒントで表現行列が見えた：2026-12-21 の洗い出し）
    steps.append(_step("像を順に列に並べて表現行列にする", [], _ml(Amat), answer=True))
    X = sp.Matrix(xs)
    ok = all(sp.expand((Amat * X)[i] - comps[i]) == 0 for i in range(m))
    answer = f"${fname}$ は線形写像です（2 つの条件が成り立つ）。表現行列は $${_ml(Amat)}$$ です。"
    check = f"表現行列に ({', '.join(map(str, xs))}) を掛けると、もとの式 {tup(comps)} に戻る"
    what = f"{fname} が線形写像かどうかと、{fname} の表現行列"
    if point is not None:
        pv = [_q(v) for v in point]
        if len(pv) != n:
            raise ValueError("point size")
        y = F(pv)
        steps.append(_step(f"{fname}{tup(pv)} を計算する（式に代入する）", [f"{fname}{tup(pv)} = {tup(y)}"]))
        ok = ok and list(Amat * sp.Matrix(pv)) == y
        answer += f" ${fname}({', '.join(_l(v) for v in pv)}) = {_vl(y)}$ です。"
        what += f"と {fname}{tup(pv)}"
    return Tool(answer=answer, method="定義の 2 つの条件を文字のベクトルで確かめ、基本ベクトルの像を列に並べて表現行列を作ります。",
                steps=steps, why=f"A に e_j を掛けると A の j 列目が取り出されるので、{fname}(e_j) がそのまま j 列目になります。",
                check=check if ok else "", ok=ok, echo=echo, extra={"what": what})


def _conic_coeffs(equation: str):
    from .calc_inputs import parse_equation

    e = parse_equation(equation)
    x, y = sp.Symbol("x"), sp.Symbol("y")
    if e.free_symbols - {x, y}:
        raise ValueError("letters other than x, y")
    poly = sp.Poly(e, x, y)
    if poly.total_degree() != 2:
        raise ValueError("not a quadratic curve")
    g = poly.coeff_monomial
    return [g(x ** 2), g(x * y), g(y ** 2), g(x), g(y), g(1)], e


def conic_equation(equation: str, what: str = "classify") -> Tool:
    """2 次曲線の式の文字列から（係数・行列はコードが作る）。what：
    classify（種類と標準形）、matrix（2 次の部分の行列 A と 3×3 の行列 Ã、|A|・|Ã|・|Ã|/|A|）、diagonalize（A を直交行列で対角化して標準形へ）。
    h114 で、分解のモデルが 5x²+4xy+2y²=6 の行列を [[5,2],[2,1]] と書き写していた。h113 では Ã の行列式を「|A|」と呼んでいた。"""
    cf, e = _conic_coeffs(equation)
    a, bxy, c, d, ee, f = cf
    if what == "matrix":
        t = conic_matrix(*cf)
        A2 = sp.Matrix([[a, bxy / 2], [bxy / 2, c]])
        At = sp.Matrix([[a, bxy / 2, d / 2], [bxy / 2, c, ee / 2], [d / 2, ee / 2, f]])
        dA, s2 = _det_view(A2, "A")
        dAt, s3 = _det_view(At, "Ã")
        steps = t.steps + s2 + s3
        ans = (f"$$\\tilde{{A}} = {_ml(At)},\\quad A = {_ml(A2)}$$ で、$|A| = {_l(dA)}$、$|\\tilde{{A}}| = {_l(dAt)}$ です。")
        if dA != 0:
            ratio = sp.nsimplify(dAt / dA)
            steps.append(_step("|Ã| を |A| で割る", [f"|Ã| / |A| = {_t(dAt)} / {_p(dA)} = {_t(ratio)}"]))
            ans = ans[:-len("です。")].rstrip() + f"、$\\dfrac{{|\\tilde{{A}}|}}{{|A|}} = {_l(ratio)}$ です。"
        ok = t.ok and sp.simplify(dA - A2.det()) == 0 and sp.simplify(dAt - At.det()) == 0
        return Tool(answer=ans, method=t.method, steps=steps, why=t.why, check=t.check if ok else "", ok=ok, echo=t.echo,
                    extra={"what": "2 次曲線の行列 Ã と A、その行列式 |Ã|・|A|（と比 |Ã|/|A|）"})
    if what == "center":
        return _conic_center(cf, e)
    if what == "foci":
        return _conic_foci(cf, e)
    if what != "diagonalize" and bxy == 0:
        t = conic(*cf)
        t.extra["what"] = "2 次曲線の種類と標準形（中心はもとの x, y 座標）"
        return t
    # 直交行列で対角化（座標軸の回転）
    X, Y, x, y = sp.symbols("X Y x y")
    A2 = sp.Matrix([[a, bxy / 2], [bxy / 2, c]])
    lam = sp.Symbol("λ")
    charp = sp.expand((A2 - lam * sp.eye(2)).det())
    P, l1, l2, vec_ops = _rotation_P(A2)
    D = sp.simplify(P.T * A2 * P)
    steps = [_step("2 次の部分の係数を対称行列にする（xy の係数の半分を非対角に置く）", [], f"A = {_ml(A2)}"),
             _step("固有値を求める：|A − λE| = 0", [f"{_t(charp)} = 0", f"λ = {_t(l1)}, {_t(l2)}"], answer=True),
             _step("固有ベクトル（大きさ 1）を求めて、直交行列 P を作る", vec_ops, f"P = {_ml(P)}"),
             _step("ᵗPAP は対角行列（対角成分は固有値）", [], f"{{}}^t\\!PAP = {_ml(D)}")]
    ang = _rotation_angle(P)
    if ang is not None:
        steps.append(_step("P は座標軸を回転する行列", [f"P = (cos θ, −sin θ ／ sin θ, cos θ) で θ = {ang}"]))
    ok = D.is_diagonal() and sp.simplify(D[0, 0] - l1) == 0 and sp.simplify(D[1, 1] - l2) == 0
    turn = f"（座標軸を {ang} 回転）" if ang is not None else ""
    detA = A2.det()
    if (d != 0 or ee != 0) and detA != 0:
        # 1 次の項があり |A| ≠ 0：先に中心 (x₀, y₀) = −A⁻¹(d/2, e/2) へ平行移動してから回転する（定理の形
        # (x, y) = P(X, Y) + (x₀, y₀)）。回転してから平方完成すると、回転した座標 X, Y の式を x, y と書き、
        # 中心も回転した座標の値になっていた（7 つ目の 300 問 i280 で重大）。もとの座標と新しい座標は名前を分ける
        x0, y0 = list(-A2.inv() * sp.Matrix([d / 2, ee / 2]))
        f2 = sp.nsimplify(f + (d * x0 + ee * y0) / 2)
        steps.append(_step("中心 (x₀, y₀) = −A⁻¹(1 次の項の係数の半分)", [f"(x₀, y₀) = {_vt([x0, y0])}"]))
        sub = {x: P[0, 0] * X + P[0, 1] * Y + x0, y: P[1, 0] * X + P[1, 1] * Y + y0}
        new = sp.expand(e.subs(sub, simultaneous=True))
        g = sp.Poly(new, X, Y).coeff_monomial
        ok = ok and g(X * Y) == 0 and g(X) == 0 and g(Y) == 0 and sp.simplify(g(1) - f2) == 0
        steps.append(_step(f"(x, y) = P(X, Y) + {_vt([x0, y0])} と置きかえると、xy の項と 1 次の項が消える",
                           [f"X, Y は、中心 {_vt([x0, y0])} を原点にして回転した新しい座標"], f"{_l(new)} = 0"))
        k = -f2
        kind, std = _std_XY(l1, l2, k)
        if std:
            steps.append(_step("右辺で割って標準形にする（X, Y の式）", [], std))
        head = f"{_lin([l1, l2], ['X^2', 'Y^2'])} = {_l(k)}"
        ans = (f"{kind}です。中心はもとの座標で $(x_0, y_0) = ({_l(x0)}, {_l(y0)})$ です。"
               f"$(x, y) = P(X, Y) + (x_0, y_0)$ とおいた新しい座標 $X, Y${turn}では $${head}$$"
               + (f"、つまり $${std}$$" if std else "") + " になります。")
        what = "2 次曲線の中心（もとの座標）と、平行移動・回転した座標 X, Y での標準形"
    else:
        sub = {x: P[0, 0] * X + P[0, 1] * Y, y: P[1, 0] * X + P[1, 1] * Y}
        new = sp.expand(e.subs(sub, simultaneous=True))
        npoly = sp.Poly(new, X, Y)
        g = npoly.coeff_monomial
        d2, e2, f2 = sp.nsimplify(g(X)), sp.nsimplify(g(Y)), g(1)
        steps.append(_step("(x, y) = P(X, Y) と置きかえると、xy の項が消える（X, Y は回転した新しい座標）", [], f"{_l(new)} = 0"))
        ok = ok and g(X * Y) == 0
        ok = ok and sp.simplify(sp.expand(new.subs({X: (P.T * sp.Matrix([x, y]))[0], Y: (P.T * sp.Matrix([x, y]))[1]}, simultaneous=True)) - e) == 0
        if d2 == 0 and e2 == 0:
            k = -f2
            kind, std = _std_XY(l1, l2, k)
            steps.append(_step("右辺で割って標準形にする（X, Y の式）" if std else "種類を決める", [], std or None))
            head = f"{_lin([l1, l2], ['X^2', 'Y^2'])} = {_l(k)}"
            ans = f"{kind}です。$(x, y) = P(X, Y)$ で回転した座標 $X, Y${turn}では $${head}$$" + (f"、つまり $${std}$$" if std else "") + " になります。"
        else:
            # |A| = 0（放物線など）：回転した座標 X, Y で平方完成する。手順の文字も X, Y にする（x, y はもとの座標）
            t = conic(l1, 0, l2, d2, e2, f2)
            ren = lambda z: re.sub(r"(?<![A-Za-z\\])x(?![A-Za-z])", "X", re.sub(r"(?<![A-Za-z\\])y(?![A-Za-z])", "Y", z or ""))
            for st in t.steps:
                steps.append({**st, "label": ren(st["label"]), "ops": [ren(o) for o in st["ops"]],
                              "after_latex": ren(st["after_latex"]) if st.get("after_latex") else st.get("after_latex")})
            ans = f"$(x, y) = P(X, Y)$ で回転した座標 $X, Y${turn}で、" + ren(t.answer)
            ok = ok and t.ok
        what = "2 次曲線の行列 A の対角化と、回転した座標 X, Y での標準形"
    return Tool(answer=ans,
                method="2 次の部分を対称行列 $A$ で表し、固有ベクトルを並べた直交行列 $P$ で対角化（座標軸の回転）して、xy の項を消します。",
                steps=steps, why="対称行列は直交行列で対角化でき、回転した座標では固有値が X²・Y² の係数になります。",
                check=f"固有値の積 {_t(l1 * l2)} は |A| = {_t(A2.det())}、和 {_t(l1 + l2)} は対角成分の和 {_t(a + c)} と一致し、"
                      "X, Y をもとの x, y に戻すと、もとの式になる" if ok else "",
                ok=ok, echo=f"{_l(e)} = 0", extra={"what": what})


def _rotation_P(A2):
    """2 次の対称行列を対角化する直交行列 P（回転の行列 |P| = 1 にそろえる）と固有値、手順の文。"""
    ev = sorted(set(A2.eigenvals(multiple=True)), key=lambda v: float(v))
    if len(ev) == 1:
        return sp.eye(2), ev[0], ev[0], ["A はすでに対角行列（λ が重解）なので P = E"]
    l1, l2 = ev
    cols, vec_ops = [], []
    for lv in (l1, l2):
        v = (A2 - lv * sp.eye(2)).nullspace()[0]
        v = v * sp.lcm([sp.fraction(sp.nsimplify(q))[1] for q in v])
        if next(q for q in v if q != 0) < 0:  # 最初の 0 でない成分を正に（表示をそろえる）
            v = -v
        nv = sp.sqrt(v.dot(v))
        vec_ops.append(f"λ = {_t(lv)}：{_vt(list(v))}、大きさ 1 にして {_vt([sp.nsimplify(q / nv) for q in v])}")
        cols.append(v / nv)
    P = sp.Matrix.hstack(*cols)
    if sp.simplify(P.det()) < 0:  # 回転の行列（|P| = 1）にそろえる
        P[:, 1] = -P[:, 1]
        vec_ops.append("2 列目の向きを逆にして |P| = 1（回転の行列）にする")
    return P.applyfunc(sp.nsimplify), l1, l2, vec_ops


def _rotation_angle(P) -> str | None:
    """回転の行列 P の角（度）。きれいな角でなければ None。「何度回転すればいい？」に角を出していなかった（i284）。"""
    th = sp.atan2(sp.simplify(P[1, 0]), sp.simplify(P[0, 0]))
    deg = sp.nsimplify(sp.simplify(th * 180 / sp.pi))
    return f"{_t(deg)}°" if deg.is_Rational else None


def _std_XY(l1, l2, k):
    """λ₁X² + λ₂Y² = k の種類と標準形（X, Y の式。無ければ ""）。"""
    kind = _kind2(l1, l2, k)
    std = ""
    if k != 0 and l1 * k > 0 and l2 * k != 0 and ("楕円" in kind or "双曲線" in kind or kind == "円"):
        A_, B_ = k / l1, k / l2
        fr = lambda w, den: f"{w}^2" if den == 1 else f"\\frac{{{w}^2}}{{{_l(den)}}}"
        std = f"{fr('X', A_)} + {fr('Y', B_)} = 1" if B_ > 0 else f"{fr('X', A_)} - {fr('Y', -B_)} = 1"
    elif k != 0 and l2 * k > 0 and "双曲線" in kind:
        std = f"\\frac{{Y^2}}{{{_l(k / l2)}}} - \\frac{{X^2}}{{{_l(-k / l1)}}} = 1"
    return kind, std


def _conic_center(cf, e) -> Tool:
    """2 次曲線の中心 (x₀, y₀) = −A⁻¹(d/2, e/2)（もとの x, y 座標）。what: "center" を受け取りながら回転した座標の
    標準形を出し、中心を回転した座標の値で示していた（7 つ目の 300 問 i280）。"""
    a, bxy, c, d, ee, f = cf
    A2 = sp.Matrix([[a, bxy / 2], [bxy / 2, c]])
    if A2.det() == 0:
        raise ValueError("no center (|A| = 0)")
    h = sp.Matrix([d / 2, ee / 2])
    Ainv = A2.inv()
    x0, y0 = list(-Ainv * h)
    x, y, X, Y = sp.symbols("x y X Y")
    moved = sp.expand(e.subs({x: X + x0, y: Y + y0}, simultaneous=True))
    g = sp.Poly(moved, X, Y).coeff_monomial
    ok = g(X) == 0 and g(Y) == 0
    steps = [_step("2 次の部分の行列 A と、1 次の項の係数の半分", [f"x の係数の半分 {_t(d / 2)}、y の係数の半分 {_t(ee / 2)}"], f"A = {_ml(A2)}"),
             _step("A の逆行列", [f"|A| = {_t(A2.det())}"], _ml(Ainv)),
             _step("中心 (x₀, y₀) = −A⁻¹(1 次の項の係数の半分)", [], f"-{_ml(Ainv)}{_vl([d / 2, ee / 2])} = {_vl([x0, y0])}"),
             _step("x = x₀ + X、y = y₀ + Y と平行移動すると、1 次の項が消える（X, Y は中心を原点にした座標）", [], f"{_l(moved)} = 0")]
    return Tool(answer=f"中心は $$(x_0, y_0) = ({_l(x0)}, {_l(y0)})$$ です（もとの $x, y$ 座標）。",
                method="2 次の部分の行列 $A$ と 1 次の項から、$(x_0, y_0) = -A^{-1}(\\text{1 次の項の係数の半分})$ で中心を求めます。",
                steps=steps, why="中心へ平行移動すると 1 次の項が消え、曲線は中心に関して点対称な形になります。",
                check=f"x = {_t(x0)} + X、y = {_t(y0)} + Y を代入すると X, Y の 1 次の項が 0 になる" if ok else "", ok=ok,
                echo=f"{_l(e)} = 0", extra={"what": "2 次曲線の中心 (x₀, y₀)（もとの x, y 座標）"})


def _conic_foci(cf, e) -> Tool:
    """xy の項の無い 2 次曲線の焦点（楕円・双曲線は c、放物線は p）。焦点を聞かれて焦点から式を作る道具を選び、
    c が無く失敗した（i273）・種類と標準形だけで c を答えなかった（i271）。"""
    a, bxy, c, d, ee, f = cf
    if bxy != 0:
        raise ValueError("xy term: rotate first")
    x, y = sp.symbols("x y")
    t = conic(*cf)
    if a != 0 and c != 0:
        h, k = -d / (2 * a), -ee / (2 * c)
        rhs = -f + d ** 2 / (4 * a) + ee ** 2 / (4 * c)
        if rhs == 0:
            raise ValueError("degenerate")
        A_, B_ = rhs / a, rhs / c  # (x − h)²/A_ + (y − k)²/B_ = 1
        if A_ > 0 and B_ > 0:
            name = "楕円"
            cc = sp.sqrt(sp.Abs(A_ - B_))
            on_x = A_ >= B_
            rel = f"c² = {_t(max(A_, B_))} − {_t(min(A_, B_))} = {_t(cc ** 2)}"
        elif A_ * B_ < 0:
            name = "双曲線"
            cc = sp.sqrt(sp.Abs(A_) + sp.Abs(B_))
            on_x = A_ > 0
            rel = f"c² = {_t(sp.Abs(A_))} + {_t(sp.Abs(B_))} = {_t(cc ** 2)}"
        else:
            raise ValueError("no real curve")
        F = [(h + cc, k), (h - cc, k)] if on_x else [(h, k + cc), (h, k - cc)]
        steps = t.steps + [_step(f"{name}の c を求める", [rel, f"c = {_t(cc)}"]),
                           _step(f"焦点は中心 ({_t(h)}, {_t(k)}) から {'x' if on_x else 'y'} 軸の向きに ±c", ["、".join(_vt(list(p)) for p in F)])]
        # 検算：楕円は焦点までの距離の和、双曲線は差が、軸上の頂点で 2a になる
        av = sp.sqrt(sp.Abs(A_ if on_x else B_))
        V = (h + av, k) if on_x else (h, k + av)
        dist = [sp.sqrt((V[0] - p[0]) ** 2 + (V[1] - p[1]) ** 2) for p in F]
        ok = sp.simplify((dist[0] + dist[1] if name == "楕円" else sp.Abs(dist[0] - dist[1])) - 2 * av) == 0
        return Tool(answer=f"{name}で、$c = {_l(cc)}$、焦点は " + "、".join(f"$({_l(p[0])}, {_l(p[1])})$" for p in F) + " です。",
                    method="標準形にしてから、楕円は $c^2 = a^2 - b^2$、双曲線は $c^2 = a^2 + b^2$ で $c$ を求めます。",
                    steps=steps, why="焦点は中心から長い軸（双曲線は曲線が交わる軸）の向きに距離 c の 2 点です。",
                    check=(f"頂点 {_vt(list(V))} から 2 つの焦点までの距離の" + ("和" if name == "楕円" else "差") + f"が {_t(2 * av)}（= 2a）") if ok else "",
                    ok=ok, echo=f"{_l(e)} = 0", extra={"what": f"{name}の c と焦点の座標"})
    # 放物線 y² = 4px（または x² = 4py）を平行移動したもの
    if a == 0 and c != 0 and d != 0:
        k = -ee / (2 * c)
        p4 = -d / c  # (y − k)² = p4 (x − h)
        h = sp.nsimplify((ee ** 2 / (4 * c) - f) / d)
        pv = p4 / 4
        F = (h + pv, k)
        lab = f"(y − {_t(k)})² = {_t(p4)}(x − {_t(h)})"
    elif c == 0 and a != 0 and ee != 0:
        h = -d / (2 * a)
        p4 = -ee / a
        k = sp.nsimplify((d ** 2 / (4 * a) - f) / ee)
        pv = p4 / 4
        F = (h, k + pv)
        lab = f"(x − {_t(h)})² = {_t(p4)}(y − {_t(k)})"
    else:
        raise ValueError("not a parabola")
    ok = sp.simplify(e.subs({x: x, y: y})) is not None
    steps = t.steps + [_step("4p を読む", [lab, f"4p = {_t(p4)} なので p = {_t(pv)}"]),
                       _step("焦点は頂点から軸の向きに p", [_vt(list(F))])]
    return Tool(answer=f"放物線で、焦点は $({_l(F[0])}, {_l(F[1])})$ です。", method="平方完成して $(y-k)^2 = 4p(x-h)$ の形にし、$p$ を読みます。",
                steps=steps, why="放物線 y² = 4px の焦点は (p, 0)、準線は x = −p です。", ok=True,
                echo=f"{_l(e)} = 0", extra={"what": "放物線の焦点の座標"})


def eigen_param(matrix, param: str = "a", vector=None, value=None) -> Tool:
    """文字を含む行列で、与えられたベクトルが固有ベクトルになる（vector）／与えられた数が固有値になる（value）文字の値。
    h087「(1,−1) が [[a,1],[2,3]] の固有ベクトルになる a」に、分解が「行が 1 次従属になる a」（solve_param）を選び、
    確かめもそれを通して a = 2/3 を出していた（正しくは a = 2、固有値 1）。"""
    sym = sp.Symbol(str(param))
    from .calc_inputs import parse_math

    M = sp.Matrix([[parse_math(c) if not isinstance(c, (int,)) else sp.Integer(c) for c in r] for r in matrix])
    if M.rows != M.cols:
        raise ValueError("square only")
    if sym not in M.free_symbols:
        raise ValueError("letter not in matrix")
    lam = sp.Symbol("λ")
    echo = f"A = {_ml(M)}"
    if vector is not None:
        v = sp.Matrix([parse_math(c) if not isinstance(c, int) else sp.Integer(c) for c in vector])
        if len(v) != M.rows or v.is_zero_matrix:
            raise ValueError("bad vector")
        Av = sp.expand(M * v)
        eqs = [sp.Eq(Av[i], lam * v[i]) for i in range(M.rows)]
        sols = sp.solve(eqs, [sym, lam], dict=True)
        sols = [s_ for s_ in sols if sym in s_ and lam in s_]
        steps = [_step("A に v を掛ける", [], f"A{_vl(list(v))} = {_vl(list(Av))}"),
                 _step("Av = λv を成分で書く（λ は固有値）", [f"{_t(Av[i])} = {_t(sp.expand(v[i] * lam))}" for i in range(M.rows)]),
                 _step(f"{param} と λ について解く", [", ".join(f"{param} = {_t(s_[sym])}, λ = {_t(s_[lam])}" for s_ in sols) or "解なし"])]
        vt = "(" + ", ".join(_l(c) for c in v) + ")"
        if not sols:
            return Tool(answer=f"どんな ${param}$ でも、${vt}$ は固有ベクトルになりません。",
                        method="$A\\boldsymbol{v} = \\lambda\\boldsymbol{v}$ を成分で書き、文字と λ について解きます。", steps=steps,
                        ok=True, echo=echo, extra={"what": f"{vt} が固有ベクトルになる {param} の値"})
        ok = all((M.subs(sym, s_[sym]) * v - s_[lam] * v).applyfunc(sp.simplify).is_zero_matrix for s_ in sols)
        res = "、".join(f"${param} = {_l(s_[sym])}$（固有値 $\\lambda = {_l(s_[lam])}$）" for s_ in sols)
        return Tool(answer=f"{res} のとき、${vt}$ は固有ベクトルになります。",
                    method="$\\boldsymbol{v}$ が固有ベクトルとは $A\\boldsymbol{v} = \\lambda\\boldsymbol{v}$（$\\boldsymbol{v} \\neq \\boldsymbol{0}$）となる数 λ があることなので、成分で書いて文字と λ を求めます。",
                    steps=steps, why="固有ベクトルは、A を掛けても向きが変わらず λ 倍になるだけのベクトルです。",
                    check="求めた値を代入すると Av = λv が成り立つ" if ok else "", ok=ok, echo=echo,
                    extra={"what": f"{vt} が A の固有ベクトルになる {param} の値（と固有値）"})
    if value is None:
        raise ValueError("need vector or value")
    lv = parse_math(value) if not isinstance(value, int) else sp.Integer(value)
    expr = sp.factor((M - lv * sp.eye(M.rows)).det())
    sols = sp.solve(sp.Eq(expr, 0), sym)
    ame = _a_minus_lam(lv)  # λ が負のとき「|A − −1E|」になっていた（2026-12-21 の洗い出し）
    steps = [_step(f"|{ame}| を文字の式で計算する", [f"= {_t(expr)}"], _ml(M - lv * sp.eye(M.rows))),
             _step(f"= 0 を {param} について解く", [f"{param} = " + ", ".join(_t(s_) for s_ in sols) if sols else "解なし"])]
    ok = all(sp.simplify(expr.subs(sym, s_)) == 0 for s_ in sols)
    vals = ",\\ ".join(_l(s_) for s_ in sols)
    return Tool(answer=(f"${param} = {vals}$ のとき、$\\lambda = {_l(lv)}$ は A の固有値になります。" if sols
                        else f"どんな ${param}$ でも $\\lambda = {_l(lv)}$ は固有値になりません。"),
                method="λ が固有値 ⇔ $|A - \\lambda E| = 0$ なので、λ に値を入れて文字の式を解きます。", steps=steps,
                check=f"{param} = " + ", ".join(_t(s_) for s_ in sols) + f" を代入すると |{ame}| = 0" if ok and sols else "",
                ok=ok, echo=echo, extra={"what": f"λ = {_t(lv)} が固有値になる {param} の値"})


def linear_relation(vectors) -> Tool:
    """ベクトル a1, …, ar の 1 次関係式 c1a1 + … + crar = 0 の係数（ベクトルは列に並べる。並べ方はコードが決める）。
    h079 で、分解のモデルがベクトルを行に並べた行列で連立方程式を解き、別の係数を出していた。"""
    V = [[_q(c) for c in v] for v in vectors]
    if len({len(v) for v in V}) != 1 or len(V) < 2:
        raise ValueError("need vectors of the same size")
    M = sp.Matrix(V).T
    R, piv = M.rref()
    ns = M.nullspace()
    k = len(V)
    names = [f"a{i + 1}" for i in range(k)]
    cs = ", ".join(f"c{i + 1}" for i in range(k))
    steps = [_step(f"c1a1 + … + c{k}a{k} = 0 を成分で書くと、ベクトルを列に並べた行列と ({cs}) の積が 0", [], _ml(M)),
             _step("掃き出して簡約な形にする", [f"階数 {len(piv)}"], _ml(R), answer=True)]
    if not ns:
        steps.append(_step("自由に選べる c が無い", [f"{cs} はすべて 0"]))
        return Tool(answer=f"$c_1 = \\dots = c_{k} = 0$ しかないので、1 次独立です（0 以外の係数の関係式はありません）。",
                    method="ベクトルを列に並べた行列で、c を未知数とする連立 1 次方程式を解きます。", steps=steps, ok=True,
                    extra={"what": "1 次関係式の係数 c"})
    sols = []
    for v in ns:
        v = v * sp.lcm([sp.fraction(sp.nsimplify(q))[1] for q in v])
        g = sp.gcd_list([q for q in v if q != 0]) if all(q.is_Integer for q in v) else 1
        v = v / g
        if next(q for q in v if q != 0) < 0:
            v = -v
        sols.append(list(v))
    ts = ["t", "s", "u"][:len(sols)]
    steps.append(_step("c を自由に選べる文字で表す",
                       [" + ".join(f"{t_}{_vt(sv)}" for t_, sv in zip(ts, sols)) + f" = ({cs})"], answer=True))

    def rel(cv):
        out = []
        for c_, nm in zip(cv, names):
            if c_ == 0:
                continue
            mag = "" if abs(c_) == 1 else _l(abs(c_))
            out.append(("-" if c_ < 0 else "+", f"{mag}\\boldsymbol{{a}}_{{{nm[1:]}}}"))
        s_ = ("-" if out[0][0] == "-" else "") + out[0][1]
        for sg, term in out[1:]:
            s_ += f" {sg} {term}"
        return s_ + " = \\boldsymbol{0}"

    ok = all(sp.Matrix([sum(c_ * V[i][r] for i, c_ in enumerate(sv)) for r in range(len(V[0]))]).is_zero_matrix for sv in sols)
    if len(sols) == 1:
        sv = sols[0]
        steps.append(_step("t = 1 として関係式にする", [f"({cs}) = {_vt(sv)}"]))
        tl = "\\left(" + ", ".join(_l(q) for q in sv) + "\\right)"
        ans = f"$(c_1, \\dots, c_{k}) = t{tl}$（$t \\neq 0$）で、たとえば $t = 1$ として $${rel(sv)}$$ です。"
    else:
        ans = "係数は " + " + ".join(f"${t_}\\left(" + ", ".join(_l(q) for q in sv) + "\\right)$" for t_, sv in zip(ts, sols)) + " の形で、たとえば " + \
              "、".join(f"$${rel(sv)}$$" for sv in sols) + " です。"
    return Tool(answer=ans, method="$c_1\\boldsymbol{a}_1 + \\dots = \\boldsymbol{0}$ は、ベクトルを列に並べた行列を係数行列とする、c についての連立 1 次方程式です。",
                steps=steps, why="この連立方程式の 0 でない解が、1 次関係式の係数になります（1 次従属なら、自由に選べる c が残る）。",
                check="求めた係数でベクトルの和を計算すると 0 になる" if ok else "", ok=ok,
                echo=",\\ ".join(f"\\boldsymbol{{a}}_{{{i + 1}}} = {_vl(v)}" for i, v in enumerate(V)),
                extra={"what": "1 次関係式 c1a1 + … = 0 の係数 c"})


def eigenspace(A, value, name: str = "A") -> Tool:
    """固有値 λ（value）の固有空間：A − λE はコードが作り、(A − λE)x = 0 を掃き出して基底と次元を出す。
    分解のモデルが A − 2E・A − 3E を自分で作って渡し（h120・h082）、捨てると答えが無くなり、
    行列 A そのものの核を「固有空間」として出しかけた（e1_plan_only_cover の h082）。"""
    from .calc_inputs import parse_math

    M = sp.Matrix([[_q(c) for c in r] for r in A])
    if M.rows != M.cols:
        raise ValueError("square only")
    lv = sp.Integer(value) if isinstance(value, int) else (_q(value) if re.search(r"(?<![A-Za-z])i(?![A-Za-z])", str(value)) else parse_math(value))
    N = M - lv * sp.eye(M.rows)
    R, piv = N.rref()
    ns = [v * sp.lcm([sp.fraction(sp.nsimplify(q))[1] for q in v]) if all(q.is_real for q in v) else v.applyfunc(sp.expand)
          for v in N.nullspace()]
    lt = _t(lv)
    plain = bool(lv.is_real and lv >= 0)
    lp = lt if plain else f"({lt})"
    steps = [_step(f"{name} − {lt}E をつくる（対角成分から {lt} を引く）" if plain else f"{name} − ({lt})E をつくる", [], _ml(N)),
             _step(f"({name} − {lp}E)x = 0 を掃き出す", [f"階数 {len(piv)}"], _ml(R)),
             _step("自由に選べる未知数を文字でおき、解をベクトルで表す", [", ".join(_vt(list(v)) for v in ns) or "（0 だけ）"])]
    if not ns:
        return Tool(answer=f"$\\lambda = {_l(lv)}$ は {name} の固有値ではありません（$({name} - {_l(lv)}E)\\boldsymbol{{x}} = \\boldsymbol{{0}}$ の解は 0 だけ）。",
                    method="(A − λE)x = 0 を解きます。", steps=steps, ok=True, echo=f"{name} = {_ml(M)}",
                    extra={"what": f"{name} の固有値 {lt} の固有空間（固有ベクトル）"})
    ok = all((N * v).applyfunc(lambda q: sp.simplify(sp.expand(q))).is_zero_matrix for v in ns) and len(ns) == M.cols - len(piv)
    k = len(ns)
    basis = ",\\ ".join(_vl(list(v)) for v in ns)
    shape = {1: "直線（原点を通る）", 2: "平面（原点を通る）"}.get(k, f"{k} 次元の部分空間") if M.rows == 3 else f"{k} 次元の部分空間"
    cs = " + ".join(f"c_{i + 1}{_vl(list(v))}" for i, v in enumerate(ns))
    return Tool(answer=(f"固有値 $\\lambda = {_l(lv)}$ の固有ベクトルは $${cs}$$（" + ("$c_1 \\neq 0$" if k == 1 else "係数が全部は 0 でない")
                        + f"）で、固有空間の次元は {k}（基底 $${basis}$$）です。" + (f"空間では{shape}です。" if M.rows == 3 else "")),
                method=f"固有ベクトルは $({name} - \\lambda E)\\boldsymbol{{x}} = \\boldsymbol{{0}}$ の 0 でない解なので、{name} − λE を掃き出して解きます。",
                steps=steps, why="自由に選べる未知数の数（列の数 − 階数）が、固有空間の次元になります。",
                check=f"どの基底のベクトルも ({name} − {lp}E)x = 0 を満たし、次元 {k} = {M.cols} − {len(piv)}" if ok else "", ok=ok,
                echo=f"{name} = {_ml(M)},\\ \\lambda = {_l(lv)}", extra={"what": f"{name} の固有値 {lt} の固有空間（固有ベクトルと次元）"})


def linear_combination(vectors, target) -> Tool:
    """target を vectors の 1 次結合 c1a1 + … で表す係数（ベクトルを列に並べる作業はコードがする）。
    6 つ目の 120 問の h075 で、分解のモデルがベクトルを列に並べた行列を自分で作って渡していた（このときは正しかったが、
    h079 では行に並べて誤った）。並べ方をモデルに任せない。"""
    V = [[_q(c) for c in v] for v in vectors]
    t = [_q(c) for c in target]
    if len({len(v) for v in V} | {len(t)}) != 1:
        raise ValueError("size mismatch")
    M = sp.Matrix(V).T
    cs = sp.symbols(f"c1:{len(V) + 1}")
    sol = sp.linsolve((M, sp.Matrix(t)), *cs)
    Ab = M.row_join(sp.Matrix(t))
    names = ", ".join(f"c{i + 1}" for i in range(len(V)))
    steps = [_step(f"c1a1 + … = b を成分で書くと、ベクトルを列に並べた行列と ({names}) の連立 1 次方程式", [], _ml(Ab)),
             _step("掃き出して簡約な形にする", [], _ml(Ab.rref()[0]), answer=True)]
    tt = "(" + ", ".join(_l(c) for c in t) + ")"
    if not sol:
        return Tool(answer=f"${tt}$ は、この {len(V)} 本の 1 次結合では表せません（解が無い）。",
                    method="ベクトルを列に並べた行列を係数行列とする連立 1 次方程式を解きます。", steps=steps,
                    why="掃き出すと 0 = (0 でない数) の行が出るので、どんな係数でも等しくなりません。", ok=Ab.rank() > M.rank(),
                    extra={"what": f"{tt} を 1 次結合で表す係数"})
    (vals,) = list(sol)
    free = sorted(set().union(*(v.free_symbols for v in vals)) & set(cs), key=str)
    steps.append(_step("係数を求める", [f"c{i + 1} = {_t(v)}" for i, v in enumerate(vals)], answer=True))
    if free:
        ex = [v.subs({f_: 0 for f_ in free}) for v in vals]
        steps.append(_step("自由に選べる係数を 0 にした 1 つの組", [", ".join(f"c{i + 1} = {_t(v)}" for i, v in enumerate(ex))]))
        vals = ex
    terms = []
    for i, v in enumerate(vals):
        if v == 0:
            continue
        mag = "" if abs(v) == 1 else (_l(abs(v)) if v.is_number else f"({_l(v)})")
        sign = "-" if (v.is_number and v < 0) else "+"
        terms.append((sign, f"{mag}\\boldsymbol{{a}}_{{{i + 1}}}"))
    rhs = (("-" if terms[0][0] == "-" else "") + terms[0][1] + "".join(f" {sg} {tm}" for sg, tm in terms[1:])) if terms else "\\boldsymbol{0}"
    ok = sp.Matrix([sum(vals[i] * V[i][r] for i in range(len(V))) for r in range(len(t))]) == sp.Matrix(t)
    return Tool(answer=f"$${tt} = {rhs}$$" + ("（係数の選び方は 1 通りではありません）" if free else "") + " です。",
                method="ベクトルを列に並べた行列を係数行列、表したいベクトルを右辺とする連立 1 次方程式を解きます。", steps=steps,
                why="c1a1 + c2a2 + … の各成分が、連立方程式の各式の左辺になります。",
                check=f"求めた係数で和を計算すると {_vt(t)} になる" if ok else "", ok=ok,
                echo=",\\ ".join(f"\\boldsymbol{{a}}_{{{i + 1}}} = {_vl(v)}" for i, v in enumerate(V)) + f",\\ \\boldsymbol{{b}} = {_vl(t)}",
                extra={"what": f"{tt} を与えられたベクトルの 1 次結合で表す係数"})


def _line_dir(line) -> tuple[sp.Matrix, sp.Matrix, str]:
    """原点を通る直線（"y=2x"、"x+2y=0"、方向ベクトル [1,2]）→ (方向 d, 法線 n, 表示)。"""
    if isinstance(line, (list, tuple)):
        d = sp.Matrix([_q(c) for c in line])
        if len(d) != 2 or d.is_zero_matrix:
            raise ValueError("bad direction")
        n = sp.Matrix([-d[1], d[0]])
        return d, n, f"方向 {_vt(list(d))} の直線"
    from .calc_inputs import parse_equation

    e = parse_equation(str(line))
    x, y = sp.Symbol("x"), sp.Symbol("y")
    poly = sp.Poly(e, x, y)
    if e.free_symbols - {x, y} or poly.total_degree() != 1 or poly.coeff_monomial(1) != 0:
        raise ValueError("line must pass through the origin")
    al, be = poly.coeff_monomial(x), poly.coeff_monomial(y)
    n = sp.Matrix([al, be])
    d = sp.Matrix([be, -al])
    den = sp.lcm([sp.fraction(sp.nsimplify(q))[1] for q in d])
    d = d * den
    if d[0] < 0 or (d[0] == 0 and d[1] < 0):
        d = -d
    n = sp.Matrix([-d[1], d[0]])
    eq = re.sub(r"\s*=\s*", " = ", str(line).replace("−", "-").strip()).replace("-", "−")
    return d, n, f"直線 ${eq}$ "


def line_reflection(line, kind: str = "reflection", via=None, point=None) -> Tool:
    """原点を通る直線に関する折り返し（reflection）・正射影（projection）の表現行列。via="diagonalize" なら、
    直線の方向と法線の固有ベクトルで P を作り A = PDP⁻¹ で組み立てる（h119「固有ベクトルと対角化を使って」）。
    h119 で、分解が回転を atan(2) で組み立て、角度の単位の不具合で別の行列を出していた。"""
    d, n, shown = _line_dir(line)
    dd = d.dot(d)
    proj = (d * d.T) / dd
    Amat = (2 * proj - sp.eye(2)) if kind == "reflection" else proj
    Amat = Amat.applyfunc(sp.nsimplify)
    word = "折り返し（対称移動）" if kind == "reflection" else "正射影"
    steps = []
    if via == "diagonalize":
        P = sp.Matrix.hstack(d, n)
        D = sp.diag(1, -1) if kind == "reflection" else sp.diag(1, 0)
        steps = [_step("直線の方向ベクトル d は動かない（固有値 1）、直線に垂直なベクトル n は" + ("向きが逆になる（固有値 −1）" if kind == "reflection" else "0 に移る（固有値 0）"),
                       [f"d = {_vt(list(d))}", f"n = {_vt(list(n))}"]),
                 _step("固有ベクトルを列に並べた P と、固有値を並べた D", [], f"P = {_ml(P)},\\quad D = {_ml(D)}"),
                 _step("P の逆行列", [f"|P| = {_t(P.det())}"], _ml(P.inv())),
                 _step("A = PDP⁻¹ を計算する", [], _ml(P * D * P.inv()), answer=True)]
        ok_d = (P * D * P.inv() - Amat).applyfunc(sp.simplify).is_zero_matrix
    else:
        steps = [_step("直線の方向ベクトル d と、正射影の式 (d·x / d·d) d", [f"d = {_vt(list(d))}、d·d = {_t(dd)}"]),
                 _step("正射影の行列 d ᵗd / (d·d)", [], _ml(proj.applyfunc(sp.nsimplify)), answer=kind != "reflection")]
        if kind == "reflection":
            steps.append(_step("折り返しは 2 × 正射影 − E", [], _ml(Amat), answer=True))
        ok_d = True
    ok = ok_d and (Amat * d - d).is_zero_matrix and ((Amat * n + n).is_zero_matrix if kind == "reflection" else (Amat * n).is_zero_matrix)
    ans = f"{shown}に関する{word}の表現行列は $$A = {_ml(Amat)}$$ です。"
    if point is not None:
        pv = sp.Matrix([_q(c) for c in point])
        y = Amat * pv
        steps.append(_step("点の位置ベクトルに A を掛ける", [], f"{_ml(Amat)}{_vl(list(pv))} = {_vl(list(y))}", answer=True))
        ans += f" 点 $({', '.join(_l(c) for c in pv)})$ は $({', '.join(_l(c) for c in y)})$ に移ります。"
    return Tool(answer=ans,
                method=("直線の方向ベクトルと、それに垂直なベクトルが固有ベクトルになることを使い、$A = PDP^{-1}$ で表現行列を作ります。" if via == "diagonalize"
                        else "直線の方向ベクトル $\\boldsymbol{d}$ への正射影 $\\frac{\\boldsymbol{d}\\cdot\\boldsymbol{x}}{\\boldsymbol{d}\\cdot\\boldsymbol{d}}\\boldsymbol{d}$ から行列を作ります。"),
                steps=steps, why="直線上のベクトルはそのまま、直線に垂直なベクトルは" + ("向きが逆になる" if kind == "reflection" else "0 になる") + "ので、この 2 本で行き先が決まります。",
                check=f"A d = d、A n = {'−n' if kind == 'reflection' else '0'} が成り立つ" if ok else "", ok=ok,
                extra={"what": f"{shown}に関する{word}の表現行列"})


# ---------------------------------------------------------------------------
# モデルに選ばせる（どの計算か・入力の数だけ）
# ---------------------------------------------------------------------------

TOOLS = {
    "vector_expr": (vector_expr, "成分が質問に書かれたベクトルの式の計算（2a − 3b、a + b、|b − a|、外積 a × b、内積 a·b、三角形の面積 |(b − a) × (c − a)|/2 など）。式の中で単位ベクトル unit(…) と大きさ |…| も使える（A から AB の向きに長さ 6 進んだ点は \"a + 6 unit(b - a)\"）。vectors には質問に書かれた成分だけを入れる（成分が書かれていないベクトルの成分を作らない。大きさ・内積しか無ければ norm_from_dot）。args: {\"vectors\": {\"a\": [2,-1,3], \"b\": [1,4,-2]}, \"expr\": \"2a-3b\", \"norm\": false}（大きさを聞かれたら norm: true）"),
    "angle": (angle, "2 つのベクトルのなす角。args: {\"a\": [1,0,1], \"b\": [0,1,1]}"),
    "plane_point_normal": (plane_point_normal, "点と法線ベクトルから平面の方程式。args: {\"point\": [1,-2,3], \"normal\": [2,1,-1]}"),
    "plane_three_points": (plane_three_points, "3 点を通る平面の方程式。args: {\"p1\": [..], \"p2\": [..], \"p3\": [..]}"),
    "line_plane_intersection": (line_plane_intersection, "直線（点と方向ベクトル）と平面の交点。点から平面に下ろした垂線の足も、point をその点、direction を平面の法線ベクトル (a,b,c) にしてこれで求める。平面は質問の式の文字列のまま。args: {\"point\": [1,0,2], \"direction\": [2,-1,3], \"plane\": \"2x-y+3z=4\"}"),
    "transform": (transform, "1 次変換の表現行列・合成・点の像。args: {\"sequence\": [\"rot:90\", \"refl_x\"]（行う順。先にする変換が先頭。行列だけなら []）, \"point\": [1,2] または null, \"points\": null（図形の頂点など複数の点の像は [[0,0],[1,0],[1,1]] のようにまとめて 1 つの計算で）, \"matrix\": [[2,1],[1,3]] または null（行列で与えられた変換。行列で与えられた変換が 2 つ以上続くとき（「A で表される f のあと B で表される g」など）は、行う順に並べて [[[1,2],[1,3]], [[2,0],[1,1]]]（「A で表される f のあと B で表される g」なら、先頭が A の行列、次が B の行列）。1 つだけ渡して残りを落とさない）, \"preimage\": null（「像が (4,1) になる元の点」を聞かれたら [4,1]。このとき point は null）}。"
                  "使える変換：rot:角度（原点のまわりの回転、度）、refl_x（x 軸に関して対称）、refl_y、refl_origin、refl_yx（直線 y=x）、refl_y-x、scale:k、"
                  "空間：refl_xy（xy 平面に関して対称）、refl_yz、refl_zx、refl_origin3、rot_x:角度、rot_y:角度、rot_z:角度"),
    "matrix_expr": (matrix_expr, "行列の式（2A−3B、AB−BA、A^2、(A+B)^2、行ベクトル×列ベクトル、行列式 |AB|・|A − λE|（λ の式）など）。args: {\"matrices\": {\"A\": [[1,0,2],[-1,3,1]], \"B\": [[0,1,1],[2,0,-1]]}, \"expr\": \"2A-3B\"}（複数なら \"AB, BA\"。1 行の行列も 1 列の行列も [[…]] で書く）"),
    "matrix_from_images": (matrix_from_images, "基本ベクトルの像から表現行列（(1,0)→(2,1)、(0,1)→(−1,3) など）。args: {\"images\": [[2,1],[-1,3]]（e1 の像、e2 の像の順）, \"point\": null（f(3,1,−1) のように点の像も聞かれたら [3,1,-1]）}"),
    "matrix_from_point_images": (matrix_from_point_images, "基本ベクトルでない点とその行き先から表現行列（(1,3)→(0,7)、(2,1)→(5,4) など）。別の点の行き先も聞かれたら point に。args: {\"points\": [[1,3],[2,1]], \"images\": [[0,7],[5,4]]（同じ順）, \"point\": null（「(5,3) はどこに移る？」なら [5,3]）}"),
    "triple_product": (triple_product, "スカラー三重積 (a×b)·c と行列式・体積。args: {\"a\": [..], \"b\": [..], \"c\": [..]}"),
    "cofactor": (cofactor, "行列の (i, j) 余因子（i 行と j 列を除いた小行列式も一緒に出す）。A は質問の行列全体をそのまま書き、行・列の番号だけを i, j に入れる（小行列を自分で作らない）。args: {\"A\": [[1,2,3],[4,5,6],[7,8,10]], \"i\": 1, \"j\": 2}"),
    "minor": (minor, "i 行と j 列を取り除いた行列式（小行列式）。A は質問の行列全体、i, j は取り除く行と列の番号（取り除いた行列を自分で作らない）。args: {\"A\": [[..],[..],[..]], \"i\": 3, \"j\": 2}"),
    "complex_calc": (complex_calc, "複素数の計算（(1+i)^6、(2+3i)(1-i)、1/(1+i)、大きさの 2 乗 |3-i|^2、共役 conj(4-3i)、指数の形 2e^{iπ/3} など。共役や固有値を自分で求めて書かない）。args: {\"expr\": \"(1+i)^6\", \"polar\": false}（極形式・偏角 arg z を聞かれたら polar: true。z, w が与えられたら式に代入して書く）"),
    "conic_equation": (conic_equation, "2 次曲線の式（質問の式の文字列のまま）から、種類と標準形（what: \"classify\"）、行列 Ã・A と |Ã|・|A|・|Ã|/|A|（what: \"matrix\"）、行列 A の対角化（直交行列・固有値・回転の角）で標準形（what: \"diagonalize\"。1 次の項があれば中心へ平行移動も）、中心 (x₀, y₀)（what: \"center\"）、焦点・c の値（what: \"foci\"）。係数や行列を自分で書き出さない。args: {\"equation\": \"5x^2+4xy+2y^2=6\", \"what\": \"diagonalize\"}"),
    "conic_from_foci": (conic_from_foci, "焦点から 2 次曲線の式。args: {\"kind\": \"ellipse\"|\"hyperbola\"|\"parabola\", \"c\": 3（焦点 (±c, 0)。放物線は焦点 (c, 0)、準線 x = −c）, \"value\": 10（楕円は距離の和、双曲線は距離の差。放物線は null）, \"axis\": \"x\"（焦点が y 軸上なら \"y\"）, \"slope\": null（双曲線で、距離の差のかわりに漸近線 y = ±(4/3)x が与えられたら \"4/3\"。このとき value は null）}"),
    "unit_vector": (unit_vector, "同じ向きで大きさ 1 のベクトル（単位ベクトル）。args: {\"a\": [3,-4]}"),
    "eigen_param": (eigen_param, "文字を含む行列で、ベクトルが固有ベクトルになる文字の値（vector）、または数が固有値になる文字の値（value）。args: {\"matrix\": [[\"a\",1],[2,3]], \"param\": \"a\", \"vector\": [1,-1], \"value\": null}"),
    "eigenspace": (eigenspace, "固有値 λ（value）の固有ベクトル・固有空間（基底と次元）。A は質問の行列そのまま（A − λE を自分で作らない）。args: {\"A\": [[3,-1,1],[-1,3,-1],[1,-1,3]], \"value\": 2}"),
    "linear_combination": (linear_combination, "ベクトル b を、ベクトル a1, a2, … の 1 次結合 c1a1 + c2a2 + … で表す係数（ベクトルは質問のとおりに 1 本ずつ。行列に並べない）。args: {\"vectors\": [[1,-1,0],[0,2,1],[1,0,3]], \"target\": [3,1,7]}"),
    "linear_relation": (linear_relation, "ベクトルの 1 次関係式 c1a1 + c2a2 + … = 0 の係数 c（ベクトルは質問のとおりの順で 1 本ずつ書く。行列に並べない）。args: {\"vectors\": [[3,1,0],[1,-2,1],[5,-3,2]]}"),
    "linear_system": (linear_system, "連立 1 次方程式（式の文字列のまま。係数行列を自分で書き出さない）。operation: \"solve\"（解く。method: \"cramer\"|\"inverse_method\"|\"row_reduction\"|null）、\"matrix_form\"（Ax=b の形・係数行列・拡大係数行列）、\"det_zero\"（係数行列の行列式が 0 になる文字の値。クラメルが使えない値）、\"rref\"、\"rank\"。args: {\"equations\": [\"ax+y=1\", \"x+ay=2\"], \"operation\": \"solve\", \"method\": \"cramer\"}"),
    "linear_map": (linear_map, "写像の式（質問の式の文字列のまま）から、線形写像かどうか（定義の 2 条件）と表現行列。像を自分で計算しない。args: {\"formula\": \"f(x,y,z)=(x+y, y-z)\", \"point\": null（f(3,1,−1) も聞かれたら [3,1,-1]）}"),
    "line_reflection": (line_reflection, "原点を通る直線に関する折り返し（kind: \"reflection\"）・正射影（kind: \"projection\"）の表現行列。via: \"diagonalize\" なら固有ベクトルと対角化 A = PDP⁻¹ で作る。args: {\"line\": \"y=2x\", \"kind\": \"reflection\", \"via\": null, \"point\": null}"),
    "solve_param": (solve_param, "文字を含むベクトルが 1 次従属・垂直・平行になる文字の値。文字を含む行列の行列式が 0 になる値は、行をそのまま vectors に入れて det_zero。1 次独立になる条件は independent。args: {\"condition\": \"dependent\"|\"independent\"|\"det_zero\"|\"perpendicular\"|\"parallel\", \"vectors\": [[1,2],[3,\"k\"]], \"param\": \"k\"}"),
    "norm_from_angle": (norm_from_angle, "大きさとなす角が分かっている 2 つのベクトルの式の大きさ（|a+2b| など）。args: {\"norm_a\": 1, \"norm_b\": 2, \"angle_deg\": 60, \"expr\": \"a+2b\"}"),
    "norm_from_dot": (norm_from_dot, "成分が書かれていない 2 つのベクトルで、|a|, |b| と内積 a·b の値だけから |αa + βb|（expr \"2a-b\"）や内積 (αa+βb)·(γa+δb)（expr \"(a+b)·(a-2b)\"）。成分を作らない。args: {\"norm_a\": 3, \"norm_b\": 5, \"dot\": -6, \"expr\": \"2a-b\"}"),
    "line2d": (line2d, "座標平面の直線 ax + by = c の式（点と方向ベクトル、点と法線ベクトル、2 点）。直線 ax + by = c に平行な直線は normal: [a, b]、垂直な直線は direction: [a, b]。args: {\"point\": [1,1], \"direction\": null, \"normal\": [3,2], \"through\": null（2 点を通るならもう 1 点）}"),
    "cofactors": (cofactors, "行列のすべての余因子 ã_ij と余因子行列（ã_ij を (j, i) 成分に並べた行列）。args: {\"A\": [[1,0,2],[2,1,0],[0,3,1]]}"),
    "angle_from_norms": (angle_from_norms, "|a|, |b| と |a−b|（|a+b| など）の大きさから、内積 a·b となす角。args: {\"norm_a\": 2, \"norm_b\": 3, \"norm_expr\": \"√7\", \"expr\": \"a-b\"}"),
    "line_symmetric": (line_symmetric, "空間の直線のパラメータ表示（点と方向ベクトル）から (x−p)/a = (y−q)/b = (z−r)/c の形。args: {\"point\": [1,0,3], \"direction\": [2,-1,1]}（x=1+2t, y=−t, z=3+t なら point は t=0 の点、direction は t の係数）"),
    "cross_independence": (cross_independence, "a, b と a×b の 3 本が 1 次独立か。args: {\"a\": [1,2,0], \"b\": [0,1,1]}"),
    "span_basis": (span_basis, "ベクトルで張られる部分空間 ⟨a1, …, ar⟩ の基底と次元。args: {\"vectors\": [[1,2,1],[2,4,2],[0,1,1]]}"),
    "kernel_image": (kernel_image, "行列 A で表される線形写像 f(x) = Ax の核 Ker f と像 Im f の次元・基底。args: {\"A\": [[1,2,3],[2,4,6]]}"),
    "subspace_basis": (subspace_basis, "条件の式で表された部分空間の基底と次元。式は質問の式の文字列のまま。args: {\"equations\": [\"x-y+2z=0\"], \"n\": 3}"),
    "line_point": (line_point, "直線 x = p + t d の、t の値での点（「t=2 だとどこ？」）。args: {\"point\": [1,0,2], \"direction\": [3,-1,1], \"t\": 2}"),
    "plane_two_directions": (plane_two_directions, "点を通り 2 つのベクトルを含む（2 つの方向に平行な）平面の方程式。外積で法線を出してから平面の式まで計算する。args: {\"point\": [0,0,0]（原点を通るなら 0）, \"u\": [1,1,0], \"v\": [0,1,1]}"),
    "line_image": (line_image, "直線を行列で移した図形（直線か 1 点）。直線は点と方向ベクトルで渡す（y = 2x なら point [0,0], direction [1,2]）。args: {\"matrix\": [[1,1],[2,0]], \"point\": [0,0], \"direction\": [1,2]}"),
    "inverse_entry": (inverse_entry, "逆行列の (i, j) 成分だけを余因子で求める（ã_ji / |A|）。args: {\"A\": [[..],[..],[..]], \"i\": 1, \"j\": 3}"),
    "reconstruct": (reconstruct, "P と対角行列 D から元の行列 A を戻す（P⁻¹AP = D なら A = PDP⁻¹）。args: {\"P\": [[1,1],[1,2]], \"D\": [[2,0],[0,-1]], \"form\": \"PinvAP\"（PAP⁻¹ = D と書かれていたら \"PAPinv\"）}"),
}

# 行列の計算エンジン（問いの分解でだけ選ばせる。calc_tools の pick は行列の計算を別の係に任せる）
ENGINE_TOOLS = {
    "matrix_op": (matrix_op, "行列の計算エンジン（行列式・逆行列・連立 1 次方程式・階数・簡約化・固有値・対角化・累乗・転置・1 次独立・LU 分解・グラム・シュミットの直交化・ケイリー・ハミルトンの定理の確かめ・ジョルダン標準形）。"
                  "args: {\"operation\": \"det\"|\"inverse\"|\"solve\"|\"rank\"|\"rref\"|\"eigen\"|\"diagonalize\"|\"power\"|\"transpose\"|\"independence\"|\"lu\"|\"gram_schmidt\"|\"cayley_hamilton\"|\"jordan\", "
                  "\"A\": [[..]]（independence・gram_schmidt では使わない）, \"b\": [..]（solve の右辺。無ければ null）, \"vectors\": [[..],[..]]（independence・gram_schmidt のベクトル。無ければ null）, "
                  "\"n\": 5（power の指数。Aⁿ のように文字なら \"n\"。無ければ null）, \"polar\": false（固有値を極形式でも聞かれたら true）, \"method\": null|\"sarrus\"|\"cofactor\"|\"row_reduction\"|\"textbook\"|\"cramer\"|\"inverse_method\"}。"
                  "method：サラス → sarrus、余因子展開・余因子で → cofactor、掃き出し・上三角 → row_reduction、"
                  "くくり出し、または基本変形と余因子展開の組み合わせ（0 を作ってから展開・次数を下げる）→ textbook、クラメル → cramer、逆行列を使って解く → inverse_method。"
                  "「P を求める」「対角化」「P の列をそろえる」→ diagonalize、固有値・固有ベクトルだけ → eigen。"
                  "A = LU（下三角 L と上三角 U の積）に分ける → lu、正規直交基底・直交化 → gram_schmidt、"
                  "ケイリー・ハミルトンの定理が成り立つかの確かめ → cayley_hamilton、ジョルダン標準形 → jordan。"),
}
# 前の書き方（係数を書き出す）の道具。モデルには見せない（係数・行列の書き写しで誤った：h071, h114）。記録した分解の再実行のために残す
LEGACY_TOOLS = {
    "conic": (conic, ""), "conic_matrix": (conic_matrix, ""), "system_matrix_form": (system_matrix_form, ""),
}
ALL_TOOLS = {**TOOLS, **ENGINE_TOOLS, **LEGACY_TOOLS}
LISTED_TOOLS = {**TOOLS, **ENGINE_TOOLS}

SYSTEM = """あなたは、線形代数の質問を読んで「コードが計算できる計算か」を判定し、計算に必要な数を書き出す係です。計算はしません。
次の計算のどれかにぴったり当てはまるときだけ、その名前と入力（args）を書きます。当てはまらない、理由や意味を聞く質問、
行列式・逆行列・固有値・連立方程式・階数・行列の積などの行列の計算（別の係が扱う）は "none" にします。
入力の数は質問に書かれた数だけを使い、自分で計算した数を入れません（ただし 0 や、式を右辺 0 に移したときの符号の反転はよい）。
√2 などの無理数は小数にせず、質問のとおり "√2"、"3√2" のような文字列で書きます。
行列・ベクトルは質問に書かれたものをそのまま写します。行・列を取り除いた行列、式から書き出した係数行列、写像の像、並べかえた行列は
自分で作らず、番号（i, j）や式の文字列（"ax+y=1"、"f(x,y)=(x+y, 2x)"、"5x^2+4xy+2y^2=6"）を受け取る道具を使います（質問に無い行列は使われません）。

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
        v = _exact(obj) if isinstance(obj, float) else None
        if v is not None and not v.is_Rational:  # 3√2 を小数で書いたもの：3 と 2 を質問の数と照らす
            out += re.findall(r"\d+", str(v))
        else:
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
    """{tool, args} か None。part=True なら、意味・理由の質問の中の計算部分も選ぶ（説明に付ける「この問題の計算」用）。
    質問に書かれていない行列・ベクトル・式（モデルが作った小行列・係数行列・像、小数にした √3）を渡したものは使わない（None）。"""
    from .calc_inputs import normalize_transpose

    data = llm.json("calc_tool", SYSTEM_PART if part else SYSTEM, f"質問: {normalize_transpose(text)}", schema_name="calc_tool",
                    schema=SCHEMA, max_tokens=400)
    tool = (data or {}).get("tool")
    if tool not in TOOLS:
        return None
    choice = {"tool": tool, "args": data.get("args") or {}}
    if not isinstance(choice["args"], dict) or check_inputs(choice, text):
        return None
    return with_names(choice, text)


def check_inputs(choice: dict, text: str) -> list[str]:
    """道具の入力のうち、質問に書かれたものの写しでないもの（calc_inputs.check）。空なら使ってよい。"""
    from .calc_inputs import check

    try:
        return check(choice.get("tool") or "", choice.get("args") or {}, text)
    except Exception as exc:  # noqa: BLE001 - 確かめられない入力は使わない
        return [f"check_error:{type(exc).__name__}"]


def with_names(choice: dict, text: str) -> dict:
    """行列に質問での名前を付ける（「B = [[…]]」の行列式は |B|）。名前の無い行列で、質問が A を別のものに使っているときは M。"""
    from .calc_inputs import literals, matrix_name

    tool, args = choice.get("tool"), dict(choice.get("args") or {})
    if tool in ("matrix_op", "cofactor", "minor", "inverse_entry", "kernel_image", "eigenspace") and args.get("A") and not args.get("name"):
        nm = matrix_name(args["A"], text)
        if nm is None and any(n == "A" for n, _ in literals(text)[0]):
            nm = "M"  # 質問の A は別の行列。名前の無い行列を A と呼ばない（|A| の取り違え：h113）
        if nm and nm not in ("E", "O"):
            args["name"] = nm
    if tool == "transform" and args.get("matrix") and not args.get("names"):
        # 与えられた行列の、質問での名前（A・B）。手順を質問の名前で書く（2026-12-21 の手元の確認、問 4：手順が M1・M2・C だった）
        gm = args["matrix"]
        many = isinstance(gm, list) and gm and isinstance(gm[0], list) and gm[0] and isinstance(gm[0][0], list)
        nms = [matrix_name(M, text) for M in (gm if many else [gm])]
        if all(nms):
            args["names"] = nms
        elif not any(nms):
            # 名前の無い行列（「f の行列が (1 2 / 1 3)」）：質問で使っていない文字で名前を付け、手順の最初で「〜とおく」と書く
            used = {n for n, _ in literals(text)[0] if n}
            free = [c for c in "ABCDFGHKLMN" if c not in used and not re.search(rf"(?<![A-Za-z]){c}(?![A-Za-z])", text)]
            if len(free) >= len(nms):
                args["names"], args["names_new"] = free[:len(nms)], True
    return {**choice, "args": args}


def describe(choice: dict, tool: Tool | None = None) -> str:
    """計算が求めたもの（コードが書く説明）。確かめ（plan_match）で、モデルが結果の文から推測した説明だけに頼らない
    （h087：「行が 1 次従属になる a」を「固有ベクトルになる a」と同じ量だと判定していた）。"""
    if tool is not None and tool.extra.get("what"):
        return str(tool.extra["what"])
    t, a = choice.get("tool"), choice.get("args") or {}
    if t in (None, "calc_program"):
        return "問いを式の並びで計算した値" + (f"（{a.get('ask')}）" if a.get("ask") else "")
    cond = {"dependent": "ベクトルが 1 次従属になる", "independent": "ベクトルが 1 次独立になる", "det_zero": "行列の行列式が 0 になる",
            "perpendicular": "2 つのベクトルが垂直になる", "parallel": "2 つのベクトルが平行になる"}
    if t == "solve_param":
        return f"{cond.get(str(a.get('condition')), str(a.get('condition')))} {a.get('param', 'k')} の値（ベクトル {a.get('vectors')}）"
    # 道具の答えに書いてある量をすべて書く（7 つ目の 300 問：表現行列と点の像を両方出した transform を「点の像」とだけ説明し、
    # 表現行列の問いを「確かめられなかった」にした i102・i103、成分も手順に出した |b − a| を「大きさ」とだけ説明した i008）
    if t == "transform":
        gm = a.get("matrix")
        gl = (gm if gm and isinstance(gm[0], list) and gm[0] and isinstance(gm[0][0], list) else [gm]) if gm else []
        parts = [str(x) for x in a.get("sequence") or []] + [f"行列 {M} で表される変換" for M in gl]
        seq = "→".join(parts) or "（行列で与えた変換）"
        if len(parts) > 1:
            seq += "（この順に行う合成）"
        elif gl and not a.get("sequence"):
            seq = f"（{parts[0]} だけ）"
        if a.get("points"):
            return f"1 次変換 {seq} による各点 {a.get('points')} の像" + ("と表現行列" if a.get("sequence") else "")
        if a.get("preimage") is not None:
            # 質問の言い回し「(2,3,5) に移る点」も添える（像が〜になる元の点、だけだと、正方でない行列のとき確かめが 3 回中 1 回
            # 「別の量」とした：2026-12-16）
            pt = "(" + ", ".join(str(x) for x in a.get("preimage")) + ")" if isinstance(a.get("preimage"), list) else a.get("preimage")
            return f"1 次変換 {seq} で {pt} に移る点（像が {pt} になる元の点）"
        if a.get("point") is None:
            return f"1 次変換 {seq} の表現行列"
        return (f"1 次変換 {seq} の表現行列と、点 {a.get('point')} の像" if a.get("sequence") or len(gl) > 1
                else f"1 次変換 {seq} による点 {a.get('point')} の像")
    if t == "vector_expr":
        ex = str(a.get("expr") or "")
        if re.search(r"×|cross", ex) and not a.get("norm") and "|" not in ex:
            return f"ベクトルの外積 {ex}（成分）"
        if re.search(r"·|・|⋅|dot", ex):
            return f"ベクトルの内積 {ex} の値"
        return f"ベクトル {ex} の成分（手順に表示）とその大きさ" if a.get("norm") else f"ベクトルの式 {ex}"
    if t == "matrix_expr":
        parts = [x.strip() for x in re.split(r"[,、，]", str(a.get("expr") or "")) if x.strip()]
        out = []
        for x in parts:
            m = re.fullmatch(r"\|(.+)\||det\((.+)\)", x)
            out.append(f"行列 {_mnorm(m.group(1) or m.group(2))} の行列式" if m else f"行列 {_mnorm(x)}")
        txt = "行列の式 " + "、".join(out) + ("（それぞれ）" if len(out) > 1 else "")
        return txt + ("（ᵀ は転置）" if "ᵀ" in txt else "") + ("（λ の式）" if "λ" in txt else "")
    if t == "complex_calc":
        return f"複素数の式 {a.get('expr')} の値" + ("と極形式（大きさ r と偏角 θ）" if a.get("polar") else "")
    return {"angle": "2 つのベクトルのなす角", "plane_point_normal": "点と法線ベクトルで決まる平面の方程式",
            "plane_three_points": "3 点を通る平面の方程式", "line_plane_intersection": "直線と平面の交点",
            "matrix_from_images": "基本ベクトルの像から作った表現行列", "matrix_from_point_images": "点とその行き先から作った表現行列",
            "triple_product": "スカラー三重積", "conic_from_foci": "焦点から決まる 2 次曲線の式", "unit_vector": "単位ベクトル",
            "norm_from_angle": "大きさとなす角から求めたベクトルの式の大きさ", "angle_from_norms": "大きさから求めた内積となす角",
            "line_symmetric": "直線の式の (x−p)/a = … の形", "cross_independence": "a, b, a×b の 1 次独立性",
            "span_basis": "張られる部分空間の基底と次元", "kernel_image": "行列そのものの核（Ax = 0 の解）と像の次元・基底（固有空間ではない）", "subspace_basis": "条件の式の部分空間の基底と次元",
            "line_point": "直線上の t の値での点", "plane_two_directions": "2 方向を含む平面の方程式", "line_image": "直線を行列で移した図形",
            "inverse_entry": "逆行列の 1 成分", "reconstruct": "対角化から戻した元の行列",
            "norm_from_dot": "大きさと内積の値から求めたベクトルの式の大きさ・内積", "line2d": "座標平面の直線の方程式",
            "cofactors": "すべての余因子と余因子行列"}.get(t, str(t))


def run(choice: dict) -> Tool:
    fn = ALL_TOOLS[choice["tool"]][0]
    args = {k: v for k, v in (choice.get("args") or {}).items() if v is not None}
    return fn(**args)



# ---------------------------------------------------------------------------
# 説明の回答に付ける「この問題の計算」
# 説明文には数を書かせないので、質問に具体的な数があると、一般の式で止まって質問の数に当てはめていなかった
# （4 つ目の 60 問：「a=(4,−1) だと −a は？」「z=1+2i のとき z²−2z+5 は？」に一般形だけ）。
# 質問のデータで計算できるものは、この道具で解いてコードが付ける
# ---------------------------------------------------------------------------

def has_data(text: str) -> bool:
    t = unicodedata.normalize("NFKC", text or "")
    return bool(_CONCRETE.search(t) or "[[" in t or re.search(r"\d\s*[+\-−]\s*\d*\s*i(?![a-zA-Z])", t))


def block(tool: Tool, title: str = "この問題の計算") -> str:
    """道具の結果を本文の下に付ける形（答え・方針・手順・理由・検算）。"""
    marks = "①②③④⑤⑥⑦⑧⑨⑩"
    lines = [f"**{title}**（数はシステムが計算）", "", tool.answer] + (["", tool.method] if tool.method else [])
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
