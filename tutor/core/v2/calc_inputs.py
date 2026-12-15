"""計算の道具に渡す入力が「質問に書かれたものの写し」かを確かめる（E1：計算の欄の誤りを 0 にする）。

6 つ目の 120 問と考える量の測定（effort_*_full）で、計算の欄の重大な誤りは、どれもコードの計算ではなく、
分解（plan）のモデルが道具に渡す前に頭の中で 1 段の計算・書き写しをしたものだった：
- h065 「3 行 2 列を除いた行列式」に、3 行 3 列を除いた [[4,−1],[0,3]] を自分で作って渡した（xhigh でも直らない）
- h071 ax+y=1, x+ay=2 の係数行列を [[1,1],[1,a]] と書き写した
- h102 f(x,y,z)=(x+y, y−z) の f(e2) を (0,1) と暗算した
- h079 c1a1+c2a2+c3a3=0 のベクトルを列でなく行に並べた
- h114 5x²+4xy+2y²=6 の行列を [[5,2],[2,1]] と書き写した
- h116 √3 を 1.7320508… の小数で渡した
「入力の数が質問にあるか」（calc_tools.numbers_from_question）は、数が同じなら通る（[[1,1],[1,a]] の数はすべて質問にある）。
そこで、行列・ベクトルの並び・式の文字列は、質問に書かれたものとそのまま一致するときだけ使う。
小行列・係数行列・像・2 次曲線の行列などは、行・列の番号や式の文字列を受け取ってコード（calc_tools）が作る。

もう 1 つ：教科書の書き方「A ᵗA」（左肩の t は後ろの文字の転置）を、分解が "A^T A"（前の文字の転置）と言い直していた
（h026, h028）。モデルに見せる前に、後ろに付く書き方（A Aᵀ）に直す。
"""
from __future__ import annotations

import re
import unicodedata

import sympy as sp
from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                        standard_transformations)

# ---------------------------------------------------------------------------
# 転置の書き方
# ---------------------------------------------------------------------------

# 後ろの文字（または括弧のまとまり）の転置を表す左肩の t。{}^t A、{}^{t}\!A、ᵗA、ᵗ(x y 1)
_PRE_T = r"(?:ᵗ|\{\}\s*\^\s*\{?\s*(?:\\mathrm\{t\}|t)\s*\}?|(?<![A-Za-z0-9)\]}])\^\s*\{?\s*t\s*\}?)\s*(?:\\!|\\,)?\s*"
_OPERAND = r"([A-Za-z](?:_\{?\w+\}?)?|\((?:[^()]|\([^()]*\))*\)|\\boldsymbol\{[A-Za-z]\})"
_PRE_T_RE = re.compile(_PRE_T + _OPERAND)


def normalize_transpose(text: str) -> str:
    """「A ᵗA」「{}^tA」を「A Aᵀ」の形（後ろに付く転置）に直す。ほかは変えない。"""
    if not text:
        return text
    return _PRE_T_RE.sub(lambda m: f"{m.group(1)}ᵀ", text)


# ---------------------------------------------------------------------------
# 数・式の読み取り（安全に：使える記号を限ってから sympy で読む）
# ---------------------------------------------------------------------------

_MAP = {"²": "^2", "³": "^3", "⁴": "^4", "⁻¹": "^(-1)", "−": "-", "ー": "-", "－": "-", "‐": "-", "–": "-", "—": "-",
        "×": "*", "·": "*", "・": "*", "÷": "/", "π": "pi", "＝": "=", "，": ",", "（": "(", "）": ")"}
_FUNCS = ("sqrt", "atan", "arctan", "acos", "arccos", "asin", "arcsin", "sin", "cos", "tan", "pi")
_ALLOWED = re.compile(r"^[0-9A-Za-zλθαβγμ+\-*/^().,= ]*$")
_TRANS = standard_transformations + (implicit_multiplication_application, convert_xor)


def prep(s) -> str:
    t = str(s)
    for k, v in _MAP.items():
        t = t.replace(k, v)
    t = unicodedata.normalize("NFKC", t)
    t = t.replace("−", "-")
    t = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"((\1)/(\2))", t)
    t = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", t)
    t = re.sub(r"\\(?:left|right|,|;|!|quad)", "", t)
    t = t.replace("\\cdot", "*").replace("\\times", "*").replace("{", "(").replace("}", ")")
    t = re.sub(r"√\s*\(", "sqrt(", t)
    t = re.sub(r"√\s*(\d+|[A-Za-z])", r"sqrt(\1)", t)  # √3i は √3 × i（√(3i) ではない）
    return t.strip()


def _split_words(t: str) -> str:
    """2 文字以上の英字の並び（ax、xy）は文字ごとの積に分ける（関数名は残す）。"""
    def one(m):
        w = m.group(0)
        if w in _FUNCS:
            return w
        for f in _FUNCS:  # 「2sqrt」「asqrt」のように関数名の前に文字が付いたもの
            if w.endswith(f) and len(w) > len(f):
                return "*".join(w[:-len(f)]) + "*" + f
        return "*".join(w)
    return re.sub(r"[A-Za-z]+", one, t)


def parse_math(s) -> sp.Expr:
    """数・文字の式（"−√3"、"3/4"、"a-λ"、"2x+y"、"atan(2)"）を sympy の式に。読めなければ ValueError。"""
    if isinstance(s, bool):
        raise ValueError("bool")
    if isinstance(s, int):
        return sp.Integer(s)
    if isinstance(s, float):
        if s.is_integer():
            return sp.Integer(int(s))
        raise ValueError(f"inexact number {s}")
    t = prep(s)
    if not t or not _ALLOWED.match(t) or "__" in t or re.search(r"\.(?!\d)|(?<!\d)\.", t) or "=" in t:
        raise ValueError(f"cannot read {s!r}")
    t = re.sub(r"(?<![A-Za-z0-9])([a-z])_\(?(\d)\)?", r"\1\2", t)  # x_1、x_{1} → x1
    t = _split_words(t).replace("arctan", "atan").replace("arccos", "acos").replace("arcsin", "asin")
    loc = {c: sp.Symbol(c) for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    for w in set(re.findall(r"(?<![A-Za-z])[a-z]\d+", t)):  # 添字つきの変数 x1, x2（文字と数の積にしない）
        loc[w] = sp.Symbol(w)
    loc.update({g: sp.Symbol(g) for g in "λθαβγμ"})
    loc.update({"sqrt": sp.sqrt, "pi": sp.pi, "atan": sp.atan, "acos": sp.acos, "asin": sp.asin,
                "sin": sp.sin, "cos": sp.cos, "tan": sp.tan})
    try:
        e = parse_expr(t, local_dict=loc, global_dict={"Integer": sp.Integer, "Float": sp.Float, "Rational": sp.Rational,
                                                       "Symbol": sp.Symbol, "Function": sp.Function},
                       transformations=_TRANS, evaluate=True)
    except Exception as exc:  # noqa: BLE001 - 読めない式は使わない
        raise ValueError(f"cannot read {s!r}: {type(exc).__name__}") from exc
    if not isinstance(e, sp.Expr):
        raise ValueError(f"cannot read {s!r}")
    if any(isinstance(a, sp.Float) and not a.is_Integer for a in e.atoms(sp.Float)):
        raise ValueError(f"inexact number in {s!r}")
    return sp.nsimplify(e, rational=True) if not e.free_symbols else e


def parse_equation(s: str) -> sp.Expr:
    """"ax+y=1" → a*x + y − 1（左辺 − 右辺）。等号がちょうど 1 つの式だけ。"""
    t = prep(s)
    parts = t.split("=")
    if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
        raise ValueError(f"not an equation {s!r}")
    return sp.expand(parse_math(parts[0]) - parse_math(parts[1]))


_MAP_RE = re.compile(r"^\s*(?:([A-Za-z])\s*(?:_\w+)?\s*)?\(\s*([^()]*)\s*\)\s*(?:=|->|→|↦|\\mapsto|\\to)\s*\((.*)\)\s*$")


def parse_map(s: str) -> tuple[list[sp.Symbol], list[sp.Expr]]:
    """"f(x,y,z)=(x+y, y−z)"、"(x, y) ↦ (x+y, 2x)" → ([x, y, z], [x + y, y − z])。"""
    t = str(s).replace("−", "-").replace("，", ",").replace("（", "(").replace("）", ")")
    t = re.sub(r"\\begin\{pmatrix\}(.*?)\\end\{pmatrix\}", lambda m: "(" + m.group(1).replace("\\\\", ",") + ")", t)
    m = _MAP_RE.match(t)
    if not m:
        raise ValueError(f"not a map {s!r}")
    names = [v.strip() for v in m.group(2).split(",") if v.strip()]
    if not names or not all(re.fullmatch(r"[a-z](?:_?\d)?", v) for v in names) or len(set(names)) != len(names):
        raise ValueError(f"bad variables {s!r}")
    xs = [sp.Symbol(v.replace("_", "")) for v in names]
    comps = _split_top(m.group(3))
    if not comps:
        raise ValueError("no components")
    out = []
    for c in comps:
        c2 = c
        for v in names:  # x_1 → x1（parse_math は 1 文字ずつの名前で読むので、添字つきは先にまとめる）
            if "_" in v:
                c2 = c2.replace(v, v.replace("_", ""))
        e = _parse_with(c2, xs)
        out.append(sp.expand(e))
    return xs, out


def _parse_with(s: str, xs: list[sp.Symbol]) -> sp.Expr:
    """変数名に x1 のような添字つきがあるときも読めるように、先に置きかえてから読む。"""
    t = s
    rep = {}
    for k, x in enumerate(sorted(xs, key=lambda v: -len(v.name))):
        if len(x.name) > 1:
            tok = "QWERTYUIOPASDFGHJKLZXCVBNM"[k]
            t = re.sub(rf"(?<![A-Za-z]){re.escape(x.name)}", f"({tok})", t)
            rep[sp.Symbol(tok)] = x
    return parse_math(t).subs(rep)


def _split_top(s: str) -> list[str]:
    out, cur, depth = [], "", 0
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


# ---------------------------------------------------------------------------
# 質問に書かれた行列・ベクトル・式
# ---------------------------------------------------------------------------

def _mat(rows) -> sp.Matrix | None:
    try:
        M = sp.Matrix([[parse_math(c) for c in r] for r in rows])
    except Exception:  # noqa: BLE001
        return None
    return M if M.rows and M.cols else None


_TUPLE = re.compile(r"[(\[]((?:[^()\[\]]|\([^()]*\))*,(?:[^()\[\]]|\([^()]*\))*)[)\]]")
_NAME = re.compile(r"(?:([A-Za-z])(?:_?\{?(\d)\}?)?|\\boldsymbol\{([a-z])\}(?:_\{?(\d)\}?)?)\s*[=＝]\s*$")


def literals(text: str) -> tuple[list[tuple[str | None, sp.Matrix]], list[tuple[str | None, list]]]:
    """質問に書かれた行列（名前つき）とベクトル（成分の列、名前つき）。"""
    from calc.parse_text import scan

    sc = scan(text or "")
    mats = []
    work = sc.text
    for f in sc.matrices:
        M = _mat(f.matrix)
        if M is not None:
            mats.append((f.name, M))
        work = work[:f.start] + " " * (f.end - f.start) + work[f.end:]
    vecs = []
    for m in _TUPLE.finditer(work):
        parts = _split_top(m.group(1))
        if len(parts) < 2:
            continue
        try:
            v = [parse_math(p) for p in parts]
        except Exception:  # noqa: BLE001 - 文字の並び（x, y）や読めない組はベクトルにしない
            continue
        nm = _NAME.search(work[max(0, m.start() - 24):m.start()])
        vecs.append(((nm.group(1) or nm.group(3)) + (nm.group(2) or nm.group(4) or "") if nm else None, v))
    # 空白で区切った組「(3 −1 2)」「(1 0 2 | 3)」（行ベクトル・掃き出した拡大係数行列の行。f014・h025・h026・h033 で
    # 質問のとおりに写した行列を「質問に無い」としていた）
    rows = []
    for m in _SPACE_TUPLE.finditer(work):
        body = m.group(1)
        parts = [p for p in re.split(r"\s+", body.replace("|", " | ").strip()) if p]
        try:
            vals = [parse_math(p) for p in parts if p != "|"]
        except Exception:  # noqa: BLE001
            continue
        bar = parts.index("|") if "|" in parts else None
        nm = _NAME.search(work[max(0, m.start() - 24):m.start()])
        if bar is None:
            vecs.append(((nm.group(1) or nm.group(3)) if nm else None, vals))
        rows.append((m.start(), m.end(), vals, bar))
    # 続けて書かれた「(… | …)」の行は 1 つの拡大係数行列（係数の部分と右辺の列も、質問に書かれたものとみなす）
    groups, cur = [], []
    for r in rows:
        start, end, vals, bar = r
        joined = cur and bar is not None and bar == cur[-1][3] and len(vals) == len(cur[-1][2]) \
            and re.fullmatch(r"[\s,、，]*", work[cur[-1][1]:start])
        if joined:
            cur.append(r)
            continue
        if cur:
            groups.append(cur)
        cur = [r] if bar is not None else []
    if cur:
        groups.append(cur)
    for g in groups:
        k = g[0][3]
        full = sp.Matrix([r[2] for r in g])
        nz = sp.Matrix([r[2] for r in g if any(not _eq(x, 0) for x in r[2])] or [g[0][2]])
        for Ab in ([full, nz] if nz.shape != full.shape else [full]):  # 0 だけの行を省いて写したもの（h033）も
            mats += [(None, Ab), (None, Ab[:, :k])]
            vecs.append(("b", list(Ab[:, k])))
    for name, M in list(mats):  # 1 行・1 列の行列もベクトル
        if M.rows == 1 or M.cols == 1:
            vecs.append((name, list(M)))
    return mats, vecs


_SPACE_TUPLE = re.compile(r"[(（]\s*([-−+]?[\d√./]+(?:\s*\|?\s+[-−+]?[\d√./]+)+)\s*[)）]")


def _eq(a, b) -> bool:
    try:
        return sp.simplify(sp.sympify(a) - sp.sympify(b)) == 0
    except Exception:  # noqa: BLE001
        return False


def _same_matrix(M: sp.Matrix, Q: sp.Matrix) -> bool:
    if M.shape != Q.shape and M.cols == Q.cols and M.rows < Q.rows:
        # 掃き出したあとの 0 だけの行を省いて写したもの（h033）は同じとみなす
        Q = sp.Matrix([list(Q.row(i)) for i in range(Q.rows) if not all(_eq(x, 0) for x in Q.row(i))]) if Q.rows else Q
    return M.shape == Q.shape and all(_eq(x, y) for x, y in zip(M, Q))


def _same_vec(v, w) -> bool:
    return len(v) == len(w) and all(_eq(x, y) for x, y in zip(v, w))


def _known_vector(v) -> bool:
    """0 ベクトルと基本ベクトル（どの質問でも書き写しではない）。"""
    nz = [x for x in v if not _eq(x, 0)]
    return not nz or (len(nz) == 1 and _eq(nz[0], 1))


def _known_matrix(M: sp.Matrix) -> bool:
    """単位行列・零行列（A² − 5A + 7E の E など）。"""
    return M.is_zero_matrix or (M.rows == M.cols and M == sp.eye(M.rows))


def norm_eq(s: str) -> str:
    t = prep(s)
    t = re.sub(r"\\begin\{\w+\}|\\end\{\w+\}|\\\\|&|\$", " ", t)
    t = t.replace("**", "^").replace("*", "").replace("^(2)", "^2")
    return re.sub(r"\s+", "", t)


_MATH_RUN = re.compile(r"[0-9A-Za-zλ+\-*/^()., =√²³−ー|]+")


def _question_equations(text: str) -> list[sp.Expr]:
    """質問の中の「… = …」の式（左辺 − 右辺）。カンマや「、」で区切られた連立の式は 1 本ずつ。"""
    out = []
    t = prep(text or "")
    for run in _MATH_RUN.findall(t):
        if "=" not in run:
            continue
        for seg in re.split(r"[,;]", run) if run.count("=") > 1 else [run]:
            try:
                out.append(parse_equation(seg))
            except Exception:  # noqa: BLE001
                continue
    return out


def _contains(ns: str, nt: str) -> bool:
    """前後が文字・数字でない所に含まれるか（"x+y=1" を "ax+y=1" の一部とみなさない：h071 の書き写しの誤り）。"""
    if not ns:
        return False
    for m in re.finditer(re.escape(ns), nt):
        before = nt[m.start() - 1] if m.start() else ""
        after = nt[m.end()] if m.end() < len(nt) else ""
        if not re.match(r"[0-9A-Za-zλ^.]", before) and not re.match(r"[0-9A-Za-zλ^(.]", after):
            return True
    return False


def equation_in_question(s: str, text: str) -> bool:
    """式の文字列が質問にあるか（空白・* の違い、² と ^2 の違いは同じとみなす。式として同じでもよい）。"""
    if _contains(norm_eq(s), norm_eq(text)):
        return True
    try:
        e = parse_equation(s)
    except Exception:  # noqa: BLE001
        return False
    return any(sp.expand(e - q) == 0 or sp.expand(e + q) == 0 for q in _question_equations(text))


def map_in_question(s: str, text: str) -> bool:
    if _contains(norm_eq(s), norm_eq(text)):
        return True
    try:
        xs, comps = parse_map(s)
    except Exception:  # noqa: BLE001
        return False
    nt = prep(text or "")
    for m in re.finditer(r"(?:[A-Za-z]\s*)?\([^()]*\)\s*(?:=|->|→|↦)\s*\((?:[^()]|\([^()]*\))*\)", nt):
        try:
            ys, cs = parse_map(m.group(0))
        except Exception:  # noqa: BLE001
            continue
        if len(ys) == len(xs) and len(cs) == len(comps):
            sub = dict(zip(ys, xs))
            if all(sp.expand(c.subs(sub) - d) == 0 for c, d in zip(cs, comps)):
                return True
    return False


# ---------------------------------------------------------------------------
# 道具ごとの入力の確かめ
# ---------------------------------------------------------------------------

# 引数の種類：M 行列（質問の行列そのもの）、MD 名前 → 行列、VL ベクトルの並び（どれも質問のベクトルか、質問の行列の行・列）、
# VLT ベクトルの並び（質問に組として書かれたものだけ：像の書き写し h102 を通さない）、V ベクトル 1 本、
# EQ 式の文字列、EQL 式の文字列の並び、MAP 写像の式
SPEC: dict[str, dict[str, str]] = {
    "matrix_op": {"A": "M", "B": "M", "vectors": "VL", "b": "V"},
    "cofactor": {"A": "M"}, "minor": {"A": "M"}, "eigenspace": {"A": "M"}, "inverse_entry": {"A": "M"}, "kernel_image": {"A": "M"},
    "transform": {"matrix": "ML"}, "line_image": {"matrix": "M"},
    "reconstruct": {"P": "M", "D": "M"},
    "eigen_param": {"matrix": "M", "vector": "V"},
    "matrix_expr": {"matrices": "MD"},
    "span_basis": {"vectors": "VL"}, "linear_relation": {"vectors": "VL"},
    "linear_combination": {"vectors": "VL", "target": "V"},
    "matrix_from_images": {"images": "VLT"}, "matrix_from_point_images": {"points": "VLT", "images": "VLT"},
    "solve_param": {"vectors": "VL"},
    "linear_system": {"equations": "EQL"}, "conic_equation": {"equation": "EQ"}, "line_reflection": {"line": "EQ"},
    "linear_map": {"formula": "MAP"}, "subspace_basis": {"equations": "EQL"},
    "system_matrix_form": {"coefficients": "DERIVED"},
    "line_plane_intersection": {"plane": "EQ"},
    "complex_calc": {"expr": "CPLX"},
}


_COMPLEX = re.compile(r"[-+]?(?:\d+(?:/\d+)?|sqrt\(\d+\))[-+](?:\d*(?:sqrt\(\d+\))?)i(?![a-z])")


def _floats(obj, path="") -> list[str]:
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += _floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out += _floats(v, path)
    elif isinstance(obj, float) and not obj.is_integer():
        out.append(repr(obj))
    elif isinstance(obj, str):
        out += re.findall(r"\d+\.\d+", obj)
    return out


def _is_matrix(x) -> bool:
    return isinstance(x, list) and x and all(isinstance(r, list) for r in x)


def check(tool: str, args: dict, text: str) -> list[str]:
    """質問に書かれていない（モデルが作った・書き写しを変えた）入力の一覧。空なら使ってよい。"""
    bad = []
    nt = unicodedata.normalize("NFKC", text or "")
    for f in _floats(args):  # √3 を 1.7320508… と書いた入力は使わない（h116）。質問に小数があればそのまま
        if f not in nt:
            bad.append(f"inexact:{f[:12]}")
    spec = SPEC.get(tool) or {}
    mats = vecs = None

    def lit():
        nonlocal mats, vecs
        if mats is None:
            mats, vecs = literals(text)
        return mats, vecs

    if tool == "vector_expr":
        bad += _invented_vectors(args.get("vectors"), text, lit)
    if not spec:
        return bad

    def matrix_ok(x, stacked: bool = False) -> bool:
        M = _mat(x) if _is_matrix(x) else None
        if M is None:
            return False
        ms, vs = lit()
        if _known_matrix(M) or any(_same_matrix(M, Q) for _, Q in ms):
            return True
        if M.rows == 1 or M.cols == 1:  # 1 行・1 列の行列は質問のベクトルの写しでよい
            return any(_same_vec(list(M), v) for _, v in vs)
        # 質問の「k=1 のとき」の値を文字に入れた行列（7 つ目の 300 問 i290：A=[[2,k],[3,4]] の k=1 の A⁻¹ を捨てていた）
        vals = _given_values(text)
        if vals and any(Q.free_symbols and _same_matrix(M, Q.subs(vals)) for _, Q in ms):
            return True
        # 行列式・階数：質問のベクトルを質問の順に行（または列）に並べた行列（i190：4 本を並べた行列式を捨てていた）。
        # 行と列のどちらに並べても行列式・階数は同じ。成分を読む問い（a_32 など）には使わない（i182 は行と列で値が変わる）
        if stacked:
            plain = [v for _, v in vs]
            for rows in (list(M.tolist()), [list(M.col(j)) for j in range(M.cols)]):
                for k in range(len(plain) - len(rows) + 1):
                    if all(_same_vec(r, plain[k + i]) for i, r in enumerate(rows)):
                        return True
        return False

    def vector_ok(v, rows_cols: bool, known: bool = True) -> bool:
        try:
            w = [parse_math(c) for c in v]
        except Exception:  # noqa: BLE001
            return False
        if known and _known_vector(w):
            return True
        ms, vs = lit()
        if any(_same_vec(w, u) for _, u in vs):
            return True
        if rows_cols:
            for _, Q in ms:
                if any(_same_vec(w, list(Q.row(i))) for i in range(Q.rows)) or any(_same_vec(w, list(Q.col(j))) for j in range(Q.cols)):
                    return True
        return False

    kind_of = dict(spec)
    if tool == "solve_param" and str(args.get("condition")) == "det_zero":
        kind_of["vectors"] = "M"  # 行列の行をそのまま並べたもの
    stacked = tool == "matrix_op" and str(args.get("operation")) in ("det", "rank")
    if tool == "matrix_expr":
        # 式の中に直接書いた行列（A * [[1],[-2],[4]]）も、質問に書かれたものかを確かめる
        from .calc_tools import inline_matrices

        _, inl = inline_matrices(str(args.get("expr") or ""), set(args.get("matrices") or {}))
        for nm, Mx in inl.items():
            if not matrix_ok(Mx):
                bad.append(f"matrix_not_in_question:expr.{nm}")
        # 大きさが合わず「計算できません」になる式に、括弧で書かれたベクトル（(1,2,3)）を 1 行・1 列の行列にしたものが入っている：
        # 縦か横かは質問の言葉（列ベクトル・行ベクトル）で決まり、行列にしたのはモデルなので、その結論は信用しない
        # （2026-12-15 の確かめ直しの j069：「列ベクトル (−1,5,2) に行ベクトル (1 4) を右から掛けると？」の列ベクトルを 1×3 と書き、
        # 「AB は計算できません」と答えた。正しくは 3×2 の行列）
        guessed = []
        for nm, Mx in (args.get("matrices") or {}).items():
            Mm = _mat(Mx) if _is_matrix(Mx) else None
            if Mm is not None and (Mm.rows == 1 or Mm.cols == 1) and not any(
                    Mm.shape == Q.shape and _same_matrix(Mm, Q) for _, Q in lit()[0]):
                guessed.append(nm)
        if guessed:
            from .calc_tools import run as _run

            try:
                if (_run({"tool": tool, "args": args}).extra or {}).get("size_mismatch"):
                    bad.append("vector_orientation_guessed:" + ",".join(guessed))
            except Exception:  # noqa: BLE001 - 実行できない式は、いままでどおり実行する側が扱う
                pass
    if tool == "linear_system" and _system_from_rows(args.get("equations"), text, lit):
        kind_of.pop("equations", None)  # 掃き出した拡大係数行列の行 (1 0 3 | 2) をそのまま式に書いたもの（i081）
    for key, kind in kind_of.items():
        x = args.get(key)
        if x in (None, "", [], {}):
            continue
        if kind == "M":
            if not matrix_ok(x, stacked=stacked):
                bad.append(f"matrix_not_in_question:{key}")
        elif kind == "ML":
            # 1 つの行列か、行う順に並べた複数の行列（transform の合成：「A で表される f のあと B で表される g」）
            many = isinstance(x, list) and x and isinstance(x[0], list) and x[0] and isinstance(x[0][0], list)
            for i, M in enumerate(x if many else [x]):
                if not matrix_ok(M):
                    bad.append(f"matrix_not_in_question:{key}" + (f"[{i}]" if many else ""))
        elif kind == "MD":
            for nm, M in (x.items() if isinstance(x, dict) else []):
                if not matrix_ok(M):
                    bad.append(f"matrix_not_in_question:{key}.{nm}")
        elif kind in ("VL", "VLT"):
            if not isinstance(x, list) or not all(isinstance(v, list) for v in x):
                bad.append(f"bad_vectors:{key}")
            elif not all(vector_ok(v, kind == "VL", known=kind == "VL") for v in x):
                bad.append(f"vector_not_in_question:{key}")
        elif kind == "V":
            if not isinstance(x, list) or not vector_ok(x, False):
                bad.append(f"vector_not_in_question:{key}")
        elif kind == "EQ":
            if isinstance(x, str) and not equation_in_question(x, text):
                bad.append(f"equation_not_in_question:{key}")
        elif kind == "EQL":
            for s in (x if isinstance(x, list) else [x]):
                if isinstance(s, str) and not equation_in_question(s, text):
                    bad.append(f"equation_not_in_question:{key}")
                    break
        elif kind == "MAP":
            if not isinstance(x, str) or not map_in_question(x, text):
                bad.append(f"map_not_in_question:{key}")
        elif kind == "CPLX":
            # 式の中の複素数 a + bi は質問に書かれたもの（h116：固有値 1 ± √3 i を自分で求めて極形式の計算に渡していた）
            nq = norm_eq(text)
            for z in _COMPLEX.findall(norm_eq(str(x))):
                if z not in nq and z.lstrip("+") not in nq:
                    bad.append(f"complex_not_in_question:{z}")
                    break
        elif kind == "DERIVED":
            # 式から係数を書き写した入力（h071 の [[1,1],[1,a]]）。式の文字列で渡す linear_system を使う
            if _question_equations(text):
                bad.append(f"derived_from_equations:{key}")
    return bad


_GIVEN = re.compile(r"(?<![A-Za-z])([a-zA-Zλ])\s*[=＝]\s*([-−]?\d+(?:/\d+)?)(?![\d.,(（\[/])")


def _given_values(text: str) -> dict:
    """質問に「k=1」「t = −2」の形で書かれた文字の値（行列・ベクトルの中の文字に入れてよい値）。"""
    out = {}
    for name, v in _GIVEN.findall(unicodedata.normalize("NFKC", text or "")):
        try:
            out[sp.Symbol(name)] = parse_math(v)
        except Exception:  # noqa: BLE001
            continue
    return out


_NORM_GIVEN = re.compile(r"\|\s*(?:\\boldsymbol\{|\\vec\{)?([a-z])\}?\s*\|\s*[=＝]|(?<![A-Za-z])([a-z])\s*[·・⋅]\s*([a-z])\s*[=＝]")


def _invented_vectors(vectors, text: str, lit) -> list[str]:
    """ベクトルの式に渡した成分のうち、質問に無いもの。
    - 質問に |a| = 3、a·b = −6 のように大きさ・内積しか書かれていない文字に、成分を作って渡したもの（7 つ目の 300 問 i030：
      a=(3,0), b=(−6,0) を作って |2a−b| = 12 と誤った。数はどれも質問にあるので、数の確かめを通っていた）
    - 質問で a = (…) と成分が書かれているのに、違う成分を渡したもの（書き写しの誤り）
    名前の付いていないベクトル（i, j, k の形・式の係数を読んだもの）はここでは止めない（数の確かめに任せる）。"""
    if not isinstance(vectors, dict):
        return []
    nt = unicodedata.normalize("NFKC", text or "")
    normed = set()
    for m in _NORM_GIVEN.finditer(nt):
        normed.update(g for g in m.groups() if g)
    _, vs = lit()
    named = {}
    for nm, v in vs:
        if nm:
            named.setdefault(nm, []).append(v)
    bad = []
    for nm, v in vectors.items():
        try:
            w = [parse_math(c) for c in v]
        except Exception:  # noqa: BLE001
            bad.append(f"bad_vector:{nm}")
            continue
        if nm in named:
            if not any(_same_vec(w, u) for u in named[nm]):
                bad.append(f"vector_not_in_question:vectors.{nm}")
        elif nm in normed and not re.search(rf"(?<![A-Za-z]){re.escape(nm)}\s*[=＝]\s*(?:[(（\[]|[-−]?\s*\d*\s*[ijk](?![a-z]))", nt):
            bad.append(f"vector_invented:vectors.{nm}")
    return bad


def _system_from_rows(equations, text: str, lit) -> bool:
    """式の並びが、質問に書かれた拡大係数行列（(1 0 3 | 2), (0 1 −1 | 4) の行）をそのまま式にしたものか。"""
    if not isinstance(equations, list) or not equations:
        return False
    try:
        from .calc_tools import _system_parts

        A, b, _xs, params = _system_parts(equations)
    except Exception:  # noqa: BLE001
        return False
    if params:
        return False
    Ab = A.row_join(b)
    ms, _ = lit()
    return any(_same_matrix(Ab, Q) for _, Q in ms)


def matrix_name(M, text: str) -> str | None:
    """質問でその行列に付いている名前（「B = [[…]]」の B）。名前が無ければ None。"""
    Mm = _mat(M) if _is_matrix(M) else None
    if Mm is None:
        return None
    for name, Q in literals(text)[0]:
        if name and _same_matrix(Mm, Q):
            return name
    return None
