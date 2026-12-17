"""積分の式を、SymPy で確かめる。

  ・不定積分  ∫ f dx = F + C   : 両辺を微分して比べる(積分そのものは計算しない。速く、失敗しにくい)
  ・定積分    ∫_a^b f dx        : 数値で計算して比べる(時間制限つき)
  ・[F]_a^b                     : F(b) − F(a) を計算する

確かめられたときだけ True / False を返す。読めない・計算できない・時間切れは、必ず None(判定不能)。
どんな場合も、確かめられないものを False にはしない。
"""
from __future__ import annotations

import re

import sympy as sp

from .math_check import latex_to_expr, same_value, split_top
from .safe_expr import run_limited, simplify_limited

_KEEP_WORDS = {"sin", "cos", "tan", "log", "ln", "exp", "sqrt", "arcsin", "arccos", "arctan", "Abs", "pi"}
_NUM_SECONDS = 4.0     # 数値の積分に使う最長の時間(秒)


# ---------- 下ごしらえ ----------
def _normalize(text: str) -> str:
    s = text.replace("＝", "=").replace("\\mathrm{d}", "d").replace("\\,", " ").replace("\\!", "")
    s = re.sub(r"\\(?:Big|big|Bigg|bigg)[lr]?(?![A-Za-z])", "", s)
    s = s.replace("\\left", "").replace("\\right", "").replace("\\displaystyle", "")
    return s.strip().strip("$").strip()


def _split_letters(s: str) -> str:
    """「xe^x」を「x e^x」のように、文字の並びを1文字ずつに分ける(1つの名前と読まれないように)。関数名は残す"""
    def fix(m: re.Match) -> str:
        w = m.group(0)
        return w if w in _KEEP_WORDS else " ".join(w)
    return re.sub(r"(?<![\\A-Za-z])[A-Za-z]{2,}(?![A-Za-z])", fix, s)


def _prep(s: str) -> str:
    """SymPy に読ませる前の整え: 「\\ln|x|」→「\\ln(|x|)」、「x\\sqrt」の前に空白、文字の並びを分ける"""
    def wrap_abs(m: re.Match) -> str:
        inner = re.sub(r"\\(sin|cos|tan|ln|log|exp)\s+([A-Za-z0-9]+)(?![A-Za-z0-9(])", r"\\\1(\2)", m.group(2))
        return "\\" + m.group(1) + "(|" + inner + "|)"
    s = re.sub(r"\\(ln|log|sin|cos|tan|exp|arcsin|arccos|arctan)\s*\|([^|]+)\|", wrap_abs, s)
    s = re.sub(r"(?<=[A-Za-z0-9)}])\s*\\(sqrt|frac|dfrac)", r" \\\1", s)
    return _split_letters(s).replace("B L K", "BLK")     # BLK は、積分などを置き換えた印(分けない)


def to_expr(text: str):
    """1つの式を SymPy にする。読めなければ None"""
    t = _normalize(text)
    if not t or "\\int" in t:
        return None
    return latex_to_expr(_prep(t))


def _run_with_timeout(fn, seconds: float = _NUM_SECONDS):
    """fn() を別のプロセスで動かし、時間内に終わらなければ強制終了して None(判定不能)。例外も None。
    (スレッドは外から止められず、時間切れのあとも CPU を使い続けるので、プロセスで動かす)"""
    return run_limited(fn, seconds, default=None)


# ---------- 「\int …dx」と「[F]_a^b」を見つける ----------
def _arg(s: str, i: int):
    """s[i:] の先頭の、_ や ^ の引数({…} か 1文字か \\命令)。(中身, 次の位置) を返す。無ければ None"""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return None
    if s[i] == "{":
        d = 0
        for k in range(i, len(s)):
            if s[k] == "{":
                d += 1
            elif s[k] == "}":
                d -= 1
                if d == 0:
                    return s[i + 1:k], k + 1
        return None
    m = re.match(r"\\[A-Za-z]+", s[i:])
    if m:
        return m.group(0), i + m.end()
    return s[i], i + 1


def _bounds(s: str, i: int):
    """i から「_下 ^上」を読む。(下, 上, 次の位置)。無ければ (None, None, i)"""
    j = i
    while j < len(s) and s[j] == " ":
        j += 1
    if j < len(s) and s[j] == "_":
        lo = _arg(s, j + 1)
        if lo is None:
            return None
        k = lo[1]
        while k < len(s) and s[k] == " ":
            k += 1
        if k < len(s) and s[k] == "^":
            up = _arg(s, k + 1)
            if up is None:
                return None
            return lo[0], up[0], up[1]
        return None          # 下限だけ → 読まない
    return None, None, i


def _find_differential(s: str, start: int):
    """start 以降で、最初の「d + 1文字の変数」を探す。(位置, 変数)。「\\cdot」の d は除く"""
    for m in re.finditer(r"d([A-Za-z])(?![A-Za-z])", s[start:]):
        i = start + m.start()
        k = i
        while k > 0 and s[k - 1].isalpha():     # 直前の文字の並び
            k -= 1
        if k > 0 and s[k - 1] == "\\":
            continue                             # \cdot などの命令の一部
        return i, m.group(1)
    return None


def find_integrals(s: str) -> list[dict]:
    """文字列の中の「\\int…dx」を、左から順に全部見つける。{start,end,lower,upper,body,var}"""
    out, pos = [], 0
    while True:
        i = s.find("\\int", pos)
        if i < 0:
            return out
        j = i + 4
        b = _bounds(s, j)
        if b is None:
            return [{"bad": True}]
        lo, up, j = b
        d = _find_differential(s, j)
        if d is None:
            return [{"bad": True}]
        di, var = d
        body = s[j:di]
        if "\\int" in body:
            return [{"bad": True}]          # 重積分・入れ子は扱わない
        out.append({"start": i, "end": di + 2, "lower": lo, "upper": up, "body": body.strip(), "var": var})
        pos = di + 2


def find_brackets(s: str) -> list[dict]:
    """「[F]_a^b」を見つける。{start,end,lower,upper,body}"""
    out = []
    for m in re.finditer(r"\]", s):
        b = _bounds(s, m.end())
        if b is None or b[0] is None:
            continue
        # 対応する「[」を探す
        d, k = 0, m.start()
        while k >= 0:
            if s[k] == "]":
                d += 1
            elif s[k] == "[":
                d -= 1
                if d == 0:
                    break
            k -= 1
        if k < 0:
            continue
        out.append({"start": k, "end": b[2], "lower": b[0], "upper": b[1], "body": s[k + 1:m.start()]})
    return out


# ---------- 値の計算 ----------
def _numeric_integral(body: str, var: str, lower: str, upper: str):
    f, lo, up = to_expr(body), to_expr(lower), to_expr(upper)
    if f is None or lo is None or up is None or lo.free_symbols or up.free_symbols:
        return None
    x = sp.Symbol(var)
    if f.free_symbols - {x}:
        return None
    if any(sp.oo in (v, -v) or v is sp.zoo for v in (lo, up)):
        return None
    try:
        r = _run_with_timeout(lambda: complex(sp.Integral(f, (x, lo, up)).evalf(15)))
    except Exception:
        return None
    return r


def _bracket_value(body: str, lower: str, upper: str):
    F, lo, up = to_expr(body), to_expr(lower), to_expr(upper)
    if F is None or lo is None or up is None or lo.free_symbols or up.free_symbols:
        return None
    syms = list(F.free_symbols)
    if len(syms) > 1:
        return None
    try:
        if syms:
            return complex((F.subs(syms[0], up) - F.subs(syms[0], lo)).evalf(15))
        return 0j
    except Exception:
        return None


def numeric_value(text: str):
    """定積分・[F]_a^b・数を含む式の値を、数(complex)で返す。文字が残る・読めないときは None"""
    s = _normalize(text)
    if not s:
        return None
    repl: dict[str, complex] = {}
    pieces: list[tuple[int, int, str]] = []
    blocks = find_integrals(s)
    if blocks and blocks[0].get("bad"):
        return None
    for k, b in enumerate(blocks):
        if b["lower"] is None:
            return None                              # 不定積分は、数にならない
        v = _numeric_integral(b["body"], b["var"], b["lower"], b["upper"])
        if v is None:
            return None
        pieces.append((b["start"], b["end"], f"BLK{k}"))
        repl[f"BLK{k}"] = v
    for k, b in enumerate(find_brackets(s), start=len(blocks)):
        v = _bracket_value(b["body"], b["lower"], b["upper"])
        if v is None:
            return None
        pieces.append((b["start"], b["end"], f"BLK{k}"))
        repl[f"BLK{k}"] = v
    for st, en, name in sorted(pieces, reverse=True):
        s = s[:st] + f" {name} " + s[en:]
    e = latex_to_expr(_prep(s))
    if e is None:
        return None
    sub = {}
    for sym in e.free_symbols:
        if str(sym) in repl:
            sub[sym] = sp.Float(repl[str(sym)].real) + sp.I * sp.Float(repl[str(sym)].imag)
        else:
            return None                              # 文字が残っている → 数ではない
    try:
        return complex(e.subs(sub).evalf(15))
    except Exception:
        return None


def _close(a: complex, b: complex) -> bool | None:
    """数値が近いか。どちらかが無限大・NaN なら None(判定不能。inf どうしは比べられない)"""
    import cmath
    if not (cmath.isfinite(a) and cmath.isfinite(b)):
        return None
    return abs(a - b) <= 1e-7 * max(1.0, abs(a), abs(b))


# ---------- 不定積分: 微分して比べる ----------
def _simplify_abs_log(e):
    """log(|u|) を log(u) にそろえる(微分は同じ)。絶対値の有無で×にしないため"""
    try:
        return e.replace(lambda x: x.func == sp.log and x.args and x.args[0].func == sp.Abs,
                         lambda x: sp.log(x.args[0].args[0]))
    except Exception:
        return e


def derivative_of(text: str, var: str):
    """式 text を var で微分する。式の中の不定積分 ∫g dv は、(微分すると g になるもの)として扱う。
    読めない・var 以外の変数が混ざる・積分の変数が違うときは None。"""
    s = _normalize(text)
    blocks = find_integrals(s)
    if blocks and blocks[0].get("bad"):
        return None
    pieces, g_of = [], {}
    for k, b in enumerate(blocks):
        if b["lower"] is not None or b["var"] != var:
            return None                              # 定積分・別の変数の積分が混ざる
        g = to_expr(b["body"])
        if g is None:
            return None
        pieces.append((b["start"], b["end"], f"BLK{k}"))
        g_of[sp.Symbol(f"BLK{k}")] = g
    for st, en, name in sorted(pieces, reverse=True):
        s = s[:st] + f" {name} " + s[en:]
    e = latex_to_expr(_prep(s))
    if e is None:
        return None
    x, C = sp.Symbol(var), sp.Symbol("C")
    if e.free_symbols - {x, C} - set(g_of):
        return None                                  # var と定数 C 以外の文字が残る
    for g in g_of.values():
        if g.free_symbols - {x, C}:
            return None
    try:
        e = _simplify_abs_log(e)                     # 微分の前に、log|u| を log u にそろえる
        d = sp.diff(e, x)
        for sym, g in g_of.items():
            d = d + sp.diff(e, sym) * g
        return _simplify_abs_log(d)
    except Exception:
        return None


def _decide(a, b) -> bool | None:
    if a is None or b is None:
        return None
    return same_value(_simplify_abs_log(a), _simplify_abs_log(b))


def _equation_var(parts: list[str]) -> str | None:
    """この等式の微分の変数。不定積分の変数があればそれ、無ければ None"""
    vars_ = set()
    for p in parts:
        bl = find_integrals(_normalize(p))
        if bl and bl[0].get("bad"):
            return None
        for b in bl:
            if b["lower"] is None:
                vars_.add(b["var"])
    return vars_.pop() if len(vars_) == 1 else None


def check_pair(a: str, b: str) -> bool | None:
    """2つの式が同じ値か(積分を含んでよい)。True / False / None"""
    # 定積分・数どうし: 数値で比べる
    va, vb = numeric_value(a), numeric_value(b)
    if va is not None and vb is not None:
        return _close(va, vb)
    # 不定積分: 両辺を微分して比べる
    var = _equation_var([a, b])
    if var is not None:
        return _decide(derivative_of(a, var), derivative_of(b, var))
    return None


def has_integral_markup(text: str) -> bool:
    s = _normalize(text)
    return "\\int" in s or bool(find_brackets(s))


def check_line(text: str, prev_last: str | None) -> bool | None:
    """積分を含む行(またはその直前が積分を含む行)を確かめる。
    「A = B = C」は、隣どうしを比べる。行が「= …」で始まるときは、直前の行の最後の式から比べる。"""
    s = _normalize(text)
    segs = [x for x in split_top(s, seps="=")]
    if segs and not segs[0].strip():
        if prev_last is None:
            return None
        segs = [prev_last] + segs[1:]
    segs = [x.strip() for x in segs if x.strip()]
    if len(segs) < 2:
        return None
    results = [check_pair(a, b) for a, b in zip(segs, segs[1:])]
    if any(r is False for r in results):
        return False
    return True if any(r is True for r in results) else None


# ---------- 問題の積分 ----------
def parse_problem(question_text: str) -> dict | None:
    """問題文の最後の行から、積分を1つ取り出す。{lower, upper, body, var}。1つでなければ None"""
    last = question_text.strip().split("\n")[-1]
    s = _normalize(last)
    bl = find_integrals(s)
    if len(bl) != 1 or bl[0].get("bad"):
        return None
    return {k: bl[0][k] for k in ("lower", "upper", "body", "var")}


_LEAD = re.compile(r"^\s*(?:よって|ゆえに|したがって|従って|∴|\\therefore|答え?[:：]?)\s*")


def final_expression(steps: list[str]) -> str | None:
    """学生の最後の行から、答えの式を取り出す(「答え」などの先頭の語、「F(x) =」「= 」を外す)"""
    if not steps:
        return None
    s = _LEAD.sub("", _normalize(steps[-1]))
    s = _LEAD.sub("", s)
    segs = [x for x in split_top(s, seps="=") if x.strip()]
    return segs[-1].strip() if segs else None


def judge_integral(spec: dict, steps: list[str]):
    """(正誤 True/False/None, コメント, 完結しているか)。答えが読めなければ None(AIへ)"""
    pi = parse_problem(spec["question"])
    ans = final_expression(steps)
    if pi is None or ans is None:
        return None, None, True
    msg = "積分の結果が正しくありません。微分して元の式になるかなどで、確かめてみましょう。"
    if pi["lower"] is not None:                       # 定積分
        ref = _numeric_integral(pi["body"], pi["var"], pi["lower"], pi["upper"])
        got = numeric_value(ans)
        if ref is None or got is None:
            return None, None, True
        ok = _close(ref, got)
        if ok is None:
            return None, None, True
        return ok, (None if ok else "定積分の値が正しくありません。置換や計算の途中を見直してみましょう。"), True
    # 不定積分: 答えを微分して、被積分関数と比べる
    if has_integral_markup(ans):
        return None, None, True                       # まだ積分が残っている
    f = to_expr(pi["body"])
    D = derivative_of(ans, pi["var"])
    if f is None or D is None:
        return None, None, True
    ok = _decide(D, f)
    if ok is None:
        return None, None, True
    return ok, (None if ok else msg), True


def reference_for_hint(spec: dict, steps: list[str]) -> str | None:
    """×のときのヒント作りの手がかり(学生には見せない)。不定積分: 学生の答えを微分した式。定積分: 正しい値"""
    pi = parse_problem(spec["question"])
    if pi is None:
        return None
    try:
        if pi["lower"] is not None:
            x = sp.Symbol(pi["var"])
            f, lo, up = to_expr(pi["body"]), to_expr(pi["lower"]), to_expr(pi["upper"])
            exact = _run_with_timeout(lambda: sp.integrate(f, (x, lo, up)))
            if exact is not None and not exact.has(sp.Integral):
                simp = simplify_limited(exact)
                return sp.latex(exact if simp is None else simp)
            v = _numeric_integral(pi["body"], pi["var"], pi["lower"], pi["upper"])
            return None if v is None else f"{v.real:.6g}"
        ans = final_expression(steps)
        D = derivative_of(ans, pi["var"]) if ans else None
        f = to_expr(pi["body"])
        if D is None or f is None:
            return None
        simpD = simplify_limited(D)
        return ("学生の答えを微分すると " + sp.latex(D if simpD is None else simpD) +
                " になる(被積分関数は " + sp.latex(f) + ")")
    except Exception:
        return None


# ---------- ×の行のヒント作りの手がかり(AIに渡す「計算で分かった事実」) ----------
def first_mismatch(text: str, prev_last: str | None):
    """check_line と同じ比べ方で、最初に食い違った2つの式 (左, 右) を返す。無ければ None"""
    s = _normalize(text)
    segs = [x for x in split_top(s, seps="=")]
    if segs and not segs[0].strip():
        if prev_last is None:
            return None
        segs = [prev_last] + segs[1:]
    segs = [x.strip() for x in segs if x.strip()]
    for a, b in zip(segs, segs[1:]):
        if check_pair(a, b) is False:
            return a, b
    return None


def _ratio_fact(r) -> str | None:
    """右側 / 左側 の比が、簡単な数(2、1/2、-1 など)なら、そのことを文にする"""
    try:
        r = complex(r)
    except Exception:
        return None
    if abs(r.imag) > 1e-9 or abs(r.real) < 1e-12:
        return None
    q = sp.nsimplify(r.real, tolerance=1e-9, rational=True)
    if not isinstance(q, sp.Rational) or q == 1 or q.q > 12 or abs(q.p) > 24:
        return None
    if q == -1:
        return "右側の値は、左側の値と符号が逆になっている"
    return f"右側の値は、左側の値の {sp.latex(q)} 倍になっている"


def _integral_vars(text: str) -> list[str]:
    bl = find_integrals(_normalize(text))
    if bl and bl[0].get("bad"):
        return []
    return [b["var"] for b in bl]


def describe_mismatch(a: str, b: str) -> list[str]:
    """食い違った2つの式について、計算で確かめられた事実を、短い文の一覧で返す(正しい値そのものは書かない)。
    分からなければ空の一覧。例外は出さない。"""
    facts: list[str] = []
    try:
        va, vb = numeric_value(a), numeric_value(b)
        if va is not None and vb is not None and abs(va) > 1e-12:
            f = _ratio_fact(vb / va)
            if f:
                facts.append(f)
        else:
            var = _equation_var([a, b])
            if var is not None:
                da, db = derivative_of(a, var), derivative_of(b, var)
                if da is not None and db is not None and da != 0:
                    r = simplify_limited(db / da)
                    if r is not None and r.is_number:
                        f = _ratio_fact(r)
                        if f:
                            facts.append(f.replace("値", "式") + "(微分して比べた結果)")
            else:
                ea, eb = to_expr(a), to_expr(b)
                if ea is not None and eb is not None and ea != 0:
                    r = simplify_limited(eb / ea)
                    if r is not None and r.is_number:
                        f = _ratio_fact(r)
                        if f:
                            facts.append(f)
        va_, vb_ = _integral_vars(a), _integral_vars(b)
        if va_ and vb_ and va_[0] != vb_[0]:
            facts.append(f"左側は d{va_[0]}、右側は d{vb_[0]} で積分しており、積分の変数を置き換えている(置換積分)")
    except Exception:
        return facts
    return facts


def answer_relation(written: str, reference: str) -> list[str]:
    """書いた答えと正しい答えの関係を、正しい値を書かずに文にする(「書いた答えは、正しい答えの 2 倍」など)。
    分からなければ空の一覧。例外は出さない。"""
    try:
        vw = numeric_value(written)
        ref = to_expr(reference)
        vr = complex(ref.evalf(15)) if ref is not None and not ref.free_symbols else None
        if vw is not None and vr is not None and abs(vr) > 1e-12:
            f = _ratio_fact(vw / vr)
        else:
            ew = to_expr(written)
            if ew is None or ref is None or ref == 0:
                return []
            r = simplify_limited(ew / ref)
            f = _ratio_fact(r) if r is not None and r.is_number else None
        if not f:
            return []
        return [f.replace("右側の値は、左側の値", "書いた答えの値は、正しい答え")]
    except Exception:
        return []