"""決まった道具に当てはまらない計算を、モデルが書いた sympy の短いプログラム（代入の列）で計算する。

道具を 1 つずつ手で足すやり方は、新しい質問のたびに漏れた（5 つ目の 60 問でも 10 件以上）。一方、コードが計算した値の
誤りはこれまで 0 件。そこで、モデルには「何をどの順に計算するか」だけを sympy の式の並びで書かせ、計算はコードが行う。
モデルの誤りの半分は回ごとに再現しない（同じ質問に 2 回答えさせた測定）ので、独立に 2 回書かせ、最後の答えが
数学的に一致したときだけ使う。一致しない・どこかで失敗したときは ok=False（誤った答えより、答えないほうがよい）。

安全のため、式は ast で読み、許した節点・関数・メソッドだけを、自前の小さな評価器で評価する（eval は使わない）。
文字列は Symbol の名前にしか使えない（sympify は文字列を eval するため）。実行は別プロセスで、時間を過ぎたら止める
（sympy の簡約・固有値は入力しだいで止まらないことがある）。

組み込む前の測定（reports/tutor_eval/exp_program_*）：銀行 2〜5 の値で確かめられる 141 問で、最初の版は一致 77 問・うち誤り 4 問（5.2%）。
誤りは 2 回とも同じ読み違い（回転の向き、adjugate の意味、確かめの差 0 を答えにした、簡約化の行列を「解」にした）で、
一致では防げない。書き方の失敗（タプル・比較・sympy の戻り値の形）を直した版は、同じ 141 問で一致 87・誤り 1（調整に使った問題なので甘い）、
調整に使っていない bank116 の計算 30 問で一致 23・誤り 0。
"""
from __future__ import annotations

import ast
import json
import operator
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sympy as sp

from . import calc_tools as CTL

MAX_STEPS = 20
MAX_EXPR = 400
MAX_INT = 10 ** 6          # 質問の数はこれより小さい。巨大な数での計算の爆発を防ぐ
MAX_POW = 200              # A**n の n（定数）の上限
TIMEOUT_S = 15.0

# ---------------------------------------------------------------------------
# 使える名前
# ---------------------------------------------------------------------------

# 最初から使える文字。x, y, z などは実数（複素数の実部・虚部を求める問題で、文字が複素数だと解が決まらない）。
# λ は複素数の固有値（回転の行列）を落とさないよう仮定なし。n は Aⁿ の指数
_REAL = "x y z t s k a b c p q r u v w"
SYMS: dict[str, sp.Symbol] = {n: sp.Symbol(n, real=True) for n in _REAL.split()}
SYMS.update({"lam": sp.Symbol("lam"), "n": sp.Symbol("n", integer=True, nonnegative=True), "theta": sp.Symbol("theta", real=True)})
CONSTS = {"pi": sp.pi, "I": sp.I}
_SYMNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,11}$")


def _symbol(name):
    if not isinstance(name, str) or not _SYMNAME.match(name):
        raise ProgramError("bad symbol name")
    return SYMS.get(name) or sp.Symbol(name)


def _symbols(names):
    if not isinstance(names, str):
        raise ProgramError("bad symbol names")
    out = tuple(_symbol(n) for n in re.split(r"[\s,]+", names.strip()) if n)
    return out[0] if len(out) == 1 else out


def _mat(v):
    """タプル・リストのベクトルも Matrix に（dot(u, v) を (1,2) でも Matrix でも書けるように）。"""
    return v if isinstance(v, sp.MatrixBase) else sp.Matrix(v)


def _stack(fn):
    """hstack(a, b) も hstack([a, b]) も、ベクトルをタプルで渡しても受ける（1 回目の測定で list の hstack が 5 件失敗）。"""
    def g(*ms):
        if len(ms) == 1 and isinstance(ms[0], (list, tuple)) and ms[0] and not _scalar(ms[0][0]):
            ms = tuple(ms[0])
        return fn(*[_mat(m) for m in ms])
    return g


def _linsolve(*args):
    """linsolve(A, b) と書かれたら、sympy の形 linsolve((A, b), x, y, …) に直す。"""
    if len(args) == 2 and isinstance(args[0], sp.MatrixBase) and isinstance(args[1], sp.MatrixBase):
        A, b = args
        names = "x y z w".split()[:A.cols] if A.cols <= 4 else []
        if not names:
            raise ProgramError("linsolve needs symbols")
        return sp.linsolve((A, b), [SYMS[n] if n in SYMS else sp.Symbol(n, real=True) for n in names])
    return sp.linsolve(*args)


def _small(fn):
    """eye(10**6) のような巨大な行列でメモリを使い果たさないように（教科書の行列は 4 次まで）。"""
    def g(*args):
        if any(isinstance(a, (int, sp.Integer)) and abs(int(a)) > 12 for a in args):
            raise ProgramError("matrix too large")
        return fn(*args)
    return g


FUNCS = {
    "Matrix": sp.Matrix, "eye": _small(sp.eye), "zeros": _small(sp.zeros), "ones": _small(sp.ones), "diag": sp.diag,
    "hstack": _stack(sp.Matrix.hstack), "vstack": _stack(sp.Matrix.vstack),
    "Rational": sp.Rational, "sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan,
    "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "atan2": sp.atan2, "exp": sp.exp, "log": sp.log,
    "rad": lambda d: d * sp.pi / 180, "deg": lambda r: r * 180 / sp.pi,
    "Abs": sp.Abs, "abs": sp.Abs, "conjugate": sp.conjugate, "re": sp.re, "im": sp.im, "arg": sp.arg,
    "expand": sp.expand, "factor": sp.factor, "simplify": sp.simplify, "cancel": sp.cancel,
    "expand_complex": sp.expand_complex, "trigsimp": sp.trigsimp,
    "solve": sp.solve, "linsolve": _linsolve, "Eq": sp.Eq,
    "det": lambda M: _mat(M).det(), "inverse": lambda M: _mat(M).inv(), "transpose": lambda M: _mat(M).T,
    "rank": lambda M: _mat(M).rank(), "rref": lambda M: _mat(M).rref(), "trace": lambda M: _mat(M).trace(),
    # 固有値は異なる値の並び、固有ベクトルは [(λ, [ベクトル…]), …]（1 回目の測定で、sympy の (λ, 重複度, [ベクトル]) の
    # 重複度を固有ベクトルと取り違えた添字の誤りが 4 件、辞書を [0] で引いた誤りが 2 件）
    "eigenvalues": lambda M: sorted(_mat(M).eigenvals(), key=sp.default_sort_key),
    "eigenvectors": lambda M: [(v, vs) for v, _, vs in _mat(M).eigenvects()],
    "diagonalize": lambda M: _mat(M).diagonalize(), "charpoly": lambda M, s: _mat(M).charpoly(s).as_expr(),
    "nullspace": lambda M: _mat(M).nullspace(), "columnspace": lambda M: _mat(M).columnspace(),
    "adjugate": lambda M: _mat(M).adjugate(), "cofactor_matrix": lambda M: _mat(M).cofactor_matrix(),
    "dot": lambda u, v: _mat(u).dot(_mat(v)), "cross": lambda u, v: _mat(u).cross(_mat(v)),
    "norm": lambda v: sp.sqrt(sum(sp.Abs(c) ** 2 for c in _mat(v))),
    "GramSchmidt": lambda vs: sp.GramSchmidt([_mat(v) for v in vs]),
    "Symbol": _symbol, "symbols": _symbols, "sum": sum, "len": len, "tuple": tuple, "list": list, "max": max, "min": min,
}
_STR_ARG = {"Symbol", "symbols"}
_INDEX_METHODS = {"cofactor", "minor", "row", "col"}  # 引数は成分の番号（入力の数ではない）

# オブジェクトのメソッド・属性（行列・式・等式）。ここに無い属性（__class__ など）はすべて拒否する
METHODS = frozenset("""T H det inv transpose rank rref eigenvals eigenvects dot cross norm subs expand factor simplify
nullspace columnspace rowspace adjugate cofactor minor trace conjugate row col normalized diagonalize as_real_imag
lhs rhs rows cols shape solve LUsolve row_join col_join as_expr copy row_swap cofactor_matrix inverse""".split())
# モデルは逆行列を M.inverse() と書くことが多い（sympy の名前は inv）。同じものとして読む
# （2026-12-15 の実験問題 4 の確認で、計算プログラムの失敗 5 件中 5 件が「attribute inverse」）
_ALIAS = {"inverse": "inv"}
_CMP = {ast.Eq: sp.Eq, ast.NotEq: sp.Ne, ast.Lt: sp.Lt, ast.Gt: sp.Gt, ast.LtE: sp.Le, ast.GtE: sp.Ge}
# 名前の無い小文字 1 字（＋数字）は文字として使う（[[a,b],[c,d]] の d、係数 c1 など。1 回目の測定で 2 件）
_AUTO_SYM = re.compile(r"^[a-z][0-9]{0,2}$")

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.BitXor: operator.pow, ast.MatMult: operator.mul}  # ^ は ** と読む（sympy と同じ）
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,23}$")


class ProgramError(ValueError):
    pass


# ---------------------------------------------------------------------------
# 検査（実行の前に、親プロセスで）
# ---------------------------------------------------------------------------

def _int_const(node) -> int | None:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _int_const(node.operand)
        return None if v is None else (-v if isinstance(node.op, ast.USub) else v)
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    return None


def _check(node, known: set[str], nums: list[str], in_index: bool = False) -> None:
    """許した節点だけか。入力の数（添字以外の整数、分数は "p/q"）を nums に集める。"""
    rec = lambda n, idx=in_index: _check(n, known, nums, idx)  # noqa: E731
    if isinstance(node, ast.Constant):
        v = node.value
        if type(v) is not int:  # 小数・複素数・文字列・True などは不可（√2 は sqrt(2)、文字列は Symbol の中だけ）
            raise ProgramError(f"constant {type(v).__name__}")
        if abs(v) > MAX_INT:
            raise ProgramError("number too large")
        if not in_index:
            nums.append(str(abs(v)))
    elif isinstance(node, ast.Name):
        if node.id not in known and node.id not in SYMS and node.id not in CONSTS and not _AUTO_SYM.match(node.id):
            raise ProgramError(f"unknown name {node.id}")
    elif isinstance(node, ast.Compare):
        if len(node.ops) != 1 or type(node.ops[0]) not in _CMP:
            raise ProgramError("comparison")
        rec(node.left)
        rec(node.comparators[0])
    elif isinstance(node, ast.BinOp):
        if type(node.op) not in _BIN:
            raise ProgramError(f"operator {type(node.op).__name__}")
        if isinstance(node.op, (ast.Pow, ast.BitXor)):
            e = _int_const(node.right)
            if e is not None and abs(e) > MAX_POW:
                raise ProgramError("exponent too large")
            if any(isinstance(m, ast.BinOp) and isinstance(m.op, (ast.Pow, ast.BitXor)) for m in ast.walk(node.right)):
                raise ProgramError("power tower")  # 2**10**10 のような数の爆発（教科書の計算には要らない）
        p, q = _int_const(node.left), _int_const(node.right)
        if isinstance(node.op, ast.Div) and p is not None and q is not None and not in_index:
            nums.append(f"{abs(p)}/{abs(q)}")  # 1/3 は質問の「1/3」と照らす
            return
        rec(node.left)
        rec(node.right)
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.USub, ast.UAdd)):
            raise ProgramError(f"operator {type(node.op).__name__}")
        rec(node.operand)
    elif isinstance(node, ast.Call):
        if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            raise ProgramError("keyword or starred arguments")
        f = node.func
        if isinstance(f, ast.Name):
            if f.id not in FUNCS:
                raise ProgramError(f"function {f.id}")
            if f.id in _STR_ARG:
                if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str) \
                        or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:[\s,]+[A-Za-z][A-Za-z0-9_]*)*", node.args[0].value.strip()):
                    raise ProgramError("Symbol needs one name string")
                return
            if f.id == "Rational" and len(node.args) == 2:
                p, q = _int_const(node.args[0]), _int_const(node.args[1])
                if p is not None and q is not None:
                    if not in_index:
                        nums.append(f"{abs(p)}/{abs(q)}")
                    return
        elif isinstance(f, ast.Attribute):
            rec(f)
            if f.attr in _INDEX_METHODS:
                for a in node.args:
                    rec(a, True)
                return
        else:
            raise ProgramError("call of an expression")
        for a in node.args:
            rec(a)
    elif isinstance(node, ast.Attribute):
        if node.attr not in METHODS:  # __class__・__globals__ などのたどりはここで止まる
            raise ProgramError(f"attribute {node.attr}")
        rec(node.value)
    elif isinstance(node, ast.Subscript):
        rec(node.value)
        rec(node.slice, True)  # 成分の番号は入力の数ではない
    elif isinstance(node, ast.Slice):
        for part in (node.lower, node.upper, node.step):
            if part is not None:
                rec(part)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for e in node.elts:
            rec(e)
    elif isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is None:
                raise ProgramError("dict unpacking")
            rec(k)
            rec(v)
    else:  # 内包表記・lambda・比較・if 式・f 文字列 など
        raise ProgramError(f"node {type(node).__name__}")


def _with_parts(question: str) -> str:
    """分数の分母・分子も 1 つの数として照らす（「x²/25」は NFKC で「x2/25」になり、25 が単独の数として見つからなかった）。"""
    return question + " " + re.sub(r"/", " ", question)


def check_program(prog: dict, question: str) -> list[dict]:
    """形と安全を確かめ、[{label, name, expr, tree}] を返す。入力の数が質問に無ければ ProgramError。"""
    steps = prog.get("steps") if isinstance(prog, dict) else None
    if not isinstance(steps, list) or not steps:
        raise ProgramError("no steps")
    if len(steps) > MAX_STEPS:
        raise ProgramError("too many steps")
    known: set[str] = set()
    nums: list[str] = []
    out = []
    for st in steps:
        if not isinstance(st, dict):
            raise ProgramError("bad step")
        name, expr = str(st.get("name") or "").strip(), str(st.get("expr") or "").strip()
        names = [m.strip() for m in name.split(",")] if "," in name else [name]  # "P, D" はタプルを分けて受ける
        if not 1 <= len(names) <= 4 or any(not _NAME.match(m) or m in CONSTS for m in names):
            raise ProgramError(f"bad name {name!r}")
        name = ", ".join(names)
        if not expr or len(expr) > MAX_EXPR:
            raise ProgramError("bad expr length")
        try:
            tree = ast.parse(expr.replace("−", "-").replace("×", "*"), mode="eval")
        except SyntaxError as exc:
            raise ProgramError(f"syntax: {exc.msg}") from None
        _check(tree.body, known, nums)
        known.update(names)
        known.add(name)
        out.append({"label": str(st.get("label") or "").strip()[:60], "name": name, "expr": expr})
    if ", ".join(m.strip() for m in str(prog.get("answer") or "").split(",")) not in known:
        raise ProgramError("answer is not a step name")
    # 自分で計算した途中の値を数で書いた行（質問に無い数）は信用しない（plan.execute と同じ確かめ）
    bad = CTL.numbers_from_question({"nums": nums}, _with_parts(question))
    if bad:
        raise ProgramError(f"numbers_not_in_question:{sorted(set(bad))}")
    return out


# ---------------------------------------------------------------------------
# 評価（子プロセスの中で）
# ---------------------------------------------------------------------------

def _ev(node, env: dict):
    if isinstance(node, ast.Constant):
        return sp.Integer(node.value) if type(node.value) is int else node.value  # 1/2 を 0.5 にしない
    if isinstance(node, ast.Name):
        for d in (env, CONSTS, SYMS):
            if node.id in d:
                return d[node.id]
        if _AUTO_SYM.match(node.id):
            return sp.Symbol(node.id, real=True)
        raise ProgramError(f"unknown name {node.id}")
    if isinstance(node, ast.Compare):
        return _CMP[type(node.ops[0])](_ev(node.left, env), _ev(node.comparators[0], env))
    if isinstance(node, ast.BinOp):
        lv, rv = _ev(node.left, env), _ev(node.right, env)
        if isinstance(lv, (list, tuple, str)) or isinstance(rv, (list, tuple, str)):
            raise ProgramError("arithmetic on a list")  # [0]*10**6 のような並びの繰り返し・連結はさせない
        return _BIN[type(node.op)](lv, rv)
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.Call):
        f = FUNCS[node.func.id] if isinstance(node.func, ast.Name) else _ev(node.func, env)
        return f(*[_ev(a, env) for a in node.args])
    if isinstance(node, ast.Attribute):
        if node.attr not in METHODS:
            raise ProgramError(f"attribute {node.attr}")
        return getattr(_ev(node.value, env), _ALIAS.get(node.attr, node.attr))
    if isinstance(node, ast.Subscript):
        return _ev(node.value, env)[_ev(node.slice, env)]
    if isinstance(node, ast.Slice):
        return slice(*[None if p is None else int(_ev(p, env)) for p in (node.lower, node.upper, node.step)])
    if isinstance(node, ast.Tuple):
        return tuple(_ev(e, env) for e in node.elts)
    if isinstance(node, ast.List):
        return [_ev(e, env) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {_ev(k, env): _ev(v, env) for k, v in zip(node.keys, node.values)}
    raise ProgramError(f"node {type(node).__name__}")


def _run_one(prog: dict, question: str) -> dict:
    steps = check_program(prog, question)  # 子でももう一度確かめる
    env: dict = {}
    for st in steps:
        v = _ev(ast.parse(st["expr"].replace("−", "-").replace("×", "*"), mode="eval").body, env)
        env[st["name"]] = v
        if "," in st["name"]:
            parts = st["name"].split(", ")
            if not isinstance(v, (tuple, list, sp.Tuple)) or len(v) != len(parts):
                raise ProgramError("cannot unpack")
            env.update(zip(parts, v))
    return {"steps": steps, "env": env, "final": env[", ".join(m.strip() for m in str(prog["answer"]).split(","))]}


# ---------------------------------------------------------------------------
# 答えの比べ方
# ---------------------------------------------------------------------------

class _Eqn:
    """等式は「左辺 − 右辺」で持ち、0 でない定数倍の違いは同じとみなす（2x−y+z=3 と 4x−2y+2z=6）。"""

    def __init__(self, e):
        self.e = sp.expand(e)


def _norm(v):
    if isinstance(v, int) and not isinstance(v, bool):
        return sp.Integer(v)  # rank() などの int と、展開していない式（(1+2i)² − 2(1+2i) + 5）を比べられるように
    if isinstance(v, sp.MatrixBase) and (v.rows == 1 or v.cols == 1):
        return tuple(v)  # 列ベクトル・行ベクトル・タプルは同じベクトル
    if isinstance(v, sp.MatrixBase):
        return sp.ImmutableMatrix(v)
    if isinstance(v, sp.Equality):
        return _Eqn(v.lhs - v.rhs)
    if isinstance(v, (sp.Tuple, list, tuple)):
        return tuple(v) if not isinstance(v, list) else list(v)
    if isinstance(v, sp.FiniteSet):
        return frozenset(v)
    if v is sp.true or v is sp.false:
        return bool(v)
    return v


def _zero(e) -> bool:
    try:
        if sp.simplify(e) == 0:
            return True
        return sp.simplify(sp.expand_complex(e)) == 0 or e.equals(0) is True
    except Exception:  # noqa: BLE001
        return False


def _scalar(v) -> bool:
    return isinstance(v, sp.Expr) and not isinstance(v, sp.MatrixBase) or isinstance(v, (int,))


def same(a, b) -> bool:
    """2 つの答えが数学的に同じか（行列・ベクトル・タプル・解の集合・等式）。迷ったら False（一致にしない）。"""
    a, b = _norm(a), _norm(b)
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, sp.ImmutableMatrix) or isinstance(b, sp.ImmutableMatrix):
        return (isinstance(a, sp.ImmutableMatrix) and isinstance(b, sp.ImmutableMatrix) and a.shape == b.shape
                and all(_zero(x - y) for x, y in zip(a, b)))
    if isinstance(a, _Eqn) or isinstance(b, _Eqn):
        if not (isinstance(a, _Eqn) and isinstance(b, _Eqn)):
            return False
        if a.e == 0 or b.e == 0:
            return a.e == 0 and b.e == 0
        r = sp.simplify(a.e / b.e)
        return not r.free_symbols and r.is_finite is True and r != 0
    if isinstance(a, dict) or isinstance(b, dict):
        if not (isinstance(a, dict) and isinstance(b, dict)) or len(a) != len(b):
            return False
        return _match(list(a.items()), list(b.items()), lambda p, q: same(p[0], q[0]) and same(p[1], q[1]))
    if isinstance(a, frozenset) or isinstance(b, frozenset):
        return isinstance(a, frozenset) and isinstance(b, frozenset) and len(a) == len(b) and _match(list(a), list(b), same)
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        if not (isinstance(a, (tuple, list)) and isinstance(b, (tuple, list))) or len(a) != len(b):
            return False
        if all(same(x, y) for x, y in zip(a, b)):
            return True
        # 数だけの並び（ベクトル）は順番が意味をもつ。固有ベクトルの組・解の一覧など、数でないものの並びは順不同
        if all(_scalar(x) for x in list(a) + list(b)):
            return False
        return _match(list(a), list(b), same)
    if isinstance(a, sp.Basic) and isinstance(b, sp.Basic):
        if isinstance(a, sp.Expr) and isinstance(b, sp.Expr):
            return _zero(a - b)
        return a == b
    return a == b


def _match(xs, ys, eq) -> bool:
    used = [False] * len(ys)
    for x in xs:
        for j, y in enumerate(ys):
            if not used[j] and eq(x, y):
                used[j] = True
                break
        else:
            return False
    return True


# ---------------------------------------------------------------------------
# 表示（既存の道具と同じ形：pmatrix・√・分数）
# ---------------------------------------------------------------------------

def _tex(v) -> str:
    try:
        if isinstance(v, sp.MatrixBase):
            return CTL._ml(v)
        if isinstance(v, sp.Equality):
            return f"{sp.latex(v.lhs)} = {sp.latex(v.rhs)}"
        if v is sp.true or v is True:
            return "\\text{成り立つ}"
        if v is sp.false or v is False:
            return "\\text{成り立たない}"
        if isinstance(v, dict):
            if all(isinstance(k, sp.Symbol) for k in v):
                return ",\\ ".join(f"{sp.latex(k)} = {_tex(x)}" for k, x in v.items())
            return ",\\ ".join(f"{_tex(k)}\\ (\\text{{重複度}}\\ {_tex(x)})" for k, x in v.items())  # 固有値の辞書
        if isinstance(v, (list, tuple, sp.Tuple)):
            if len(v) in (2, 3) and isinstance(v[-1], list) and v[-1] and all(isinstance(m, sp.MatrixBase) for m in v[-1]):  # (λ, [ベクトル])
                cs = ["c"] if len(v[-1]) == 1 else [f"c_{{{i + 1}}}" for i in range(len(v[-1]))]
                return f"\\lambda = {_tex(v[0])}:\\ " + " + ".join(f"{c_}{_tex(m)}" for c_, m in zip(cs, v[-1]))  # 0 でない定数倍
            inner = ",\\ ".join(_tex(x) for x in v)
            return f"\\left({inner}\\right)" if isinstance(v, (tuple, sp.Tuple)) else inner
        if isinstance(v, sp.Expr):
            return CTL._l(v) if not v.free_symbols else sp.latex(sp.simplify(v))
        return sp.latex(v)
    except Exception:  # noqa: BLE001
        return sp.latex(v)


def _short_text(v) -> str | None:
    """文字の無い短い数は手順の文の中に（既存の道具の「|a| = √14」と同じ形）。"""
    if isinstance(v, sp.Expr) and not isinstance(v, sp.MatrixBase) and not v.free_symbols:
        s = CTL._t(v)
        return s if len(s) <= 24 else None
    return None


_LITERAL = {"Matrix", "Rational", "sqrt", "I", "pi"}


def _display(run: dict) -> dict:
    """手順は「見出し：値」。質問の行列・ベクトルをそのまま書いた行は、既存の道具と同じく読み取った条件（echo）に回す。"""
    steps, echo = [], []
    for st in run["steps"]:
        v = run["env"][st["name"]]
        tree = ast.parse(st["expr"].replace("−", "-").replace("×", "*"), mode="eval")
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - _LITERAL
        if isinstance(v, sp.MatrixBase) and not used and st is not run["steps"][-1]:
            echo.append(f"{sp.latex(sp.Symbol(st['name']))} = {_tex(v)}")
            continue
        short = _short_text(v)
        steps.append({"label": st["label"], "name": st["name"], "text": short, "tex": None if short else _tex(v)})
    if _mixed(run["final"]):  # 値と行列の組の「まとめ」の段は出さない（何の値かが書けず、条件と読めた）
        steps = [x for x in steps if not (x["tex"] and x["name"] == run["steps"][-1]["name"])] or steps
    return {"steps": steps, "echo": echo, "final_tex": _tex(run["final"]),
            "final_compound": isinstance(run["final"], (list, tuple, sp.Tuple)), "final_mixed": _mixed(run["final"])}


def _mixed(v) -> bool:
    """数と行列が混ざった組（除く値 −1 と逆行列 など）。組のどこが何を表すかはコードに分からない。"""
    if not isinstance(v, (list, tuple, sp.Tuple)):
        return False
    kinds = {"m" if isinstance(x, sp.MatrixBase) else "o" for x in v}  # 解の一覧 [−1] と行列の組もある（画面の確認 i178）
    return kinds == {"m", "o"}


# ---------------------------------------------------------------------------
# 子プロセス
# ---------------------------------------------------------------------------

def _child_job(job: dict) -> dict:
    """2 つ（以上）のプログラムを実行して比べる。返すのは JSON にできる文字列だけ（親で eval・unpickle をしない）。"""
    runs, out = [], {"runs": []}
    for prog in job["programs"]:
        try:
            r = _run_one(prog, job["question"])
            runs.append(r)
            out["runs"].append({"ok": True, "final": sp.srepr(r["final"]) if isinstance(r["final"], sp.Basic) else repr(r["final"])})
        except Exception as exc:  # noqa: BLE001 - 形が合わない・計算できない：そのプログラムは使わない
            runs.append(None)
            out["runs"].append({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]})
    good = [r for r in runs if r is not None]
    out["agree"] = len(good) == len(runs) >= 2 and all(same(good[0]["final"], r["final"]) for r in good[1:])
    if good:
        out["show"] = _display(good[0])
    return out


def _child_main() -> None:
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))  # Linux ではメモリの暴走も止める（macOS では効かない）
    except Exception:  # noqa: BLE001
        pass
    job = json.loads(sys.stdin.read())
    try:
        res = _child_job(job)
    except Exception as exc:  # noqa: BLE001
        res = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    sys.stdout.write("\n@@RESULT@@" + json.dumps(res, ensure_ascii=False))


_CORE = str(Path(__file__).resolve().parents[1])


def execute(programs: list[dict], question: str, timeout: float = TIMEOUT_S) -> dict:
    """別プロセス（-I：環境変数・カレントのモジュールを読まない）で実行する。時間を過ぎたらプロセスごと止める。"""
    code = f"import sys; sys.path.insert(0, {_CORE!r}); from v2 import calc_program as C; C._child_main()"
    try:
        p = subprocess.run([sys.executable, "-I", "-c", code], input=json.dumps({"programs": programs, "question": question}),
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    _, mark, body = p.stdout.rpartition("@@RESULT@@")
    if not mark:
        return {"error": f"child failed: {p.stderr.strip()[-200:]}"}
    return json.loads(body)


# ---------------------------------------------------------------------------
# モデルに書かせる
# ---------------------------------------------------------------------------

SYSTEM = """あなたは、線形代数の質問の計算を、sympy の短いプログラム（代入の列）で書く係です。自分では計算しません（値はすべてコードが計算します）。

JSON で次を書きます。
- quantity：質問が求めている量を、言葉で短く（例「A² − 3A」「元の点 P の座標」「平面の方程式」）。数は書かない。
- steps：上から順に実行する代入の列 [{"label": 日本語の短い見出し, "name": 変数名, "expr": sympy の式}]。前の行の name を後の行で使える。
- answer：質問が求めている量の行の name。途中（外積だけ・固有値だけ）で止めず、問いが求めるところまで計算する。
  質問が 2 つ以上の量を求めるなら、最後にそれらを並べたタプル (p, q) の行を作り、その name を answer にする。

書き方の決まり：
- 入力の数は質問に書かれた数だけ。自分で計算した途中の値を数で書かない（必ず前の行の name を使った式で書く）。
- 小数は使わない。√2 は sqrt(2)、3√2 は 3*sqrt(2)、分数は Rational(1, 3)、角度は rad(45)（度を弧度に）。
- ベクトルは Matrix([1, 2, 3])、行列は Matrix([[1, 2], [3, 4]])、単位行列 E は eye(2)、零行列は zeros(2, 2)。
- 積は *、累乗は **、逆行列は inverse(A)、転置は transpose(A)、行列式は det(A)。成分は A[0, 1]（番号は 0 から。(1,2) 成分が A[0, 1]）。
- 文字 x, y, z, t, s, k, a, b, c, p, q, r, u, v, w（実数）、lam（λ）、n（0 以上の整数）、theta は最初から使える。ほかの文字は Symbol("d")。
- 方程式は Eq(左辺, 右辺)。解くのは solve([Eq(...), Eq(...)], [x, y])。平面・直線・曲線の式は Eq で答える。
  空間の直線は、点 + t*方向ベクトル（t を含むベクトル）で答える。
- answer は質問が求める量そのもの。確かめのための差（0 になるもの）や、掃き出しの途中の行列を answer にしない。
  連立方程式は solve か linsolve で解まで求める（解が無ければ空になる）。「〜と同じになる？」は、比べる 2 つの値のタプルを answer にする。
- 1 次独立か・正則か などを判定する問いは、判定に使う値（行列式・階数）を answer にする（quantity に「行列式（0 でなければ 1 次独立）」のように書く）。
- 固有値は eigenvalues(A)（異なる固有値の並び）、固有値と固有ベクトルは eigenvectors(A)（[(λ, [固有ベクトル, …]), …] の並び）、
  対角化は diagonalize(A)（(P, D) が返る。name を "P, D" と書けば分けて受け取れる）。rref(A) は (簡約化した行列, 主成分の列の番号) を返す。
- ベクトル a1, a2, … を並べた行列は、列に並べる（hstack(a1, a2, …)。成分 a_ij は a_j の i 番目の成分）。
  F1 の再実行の i182 で、行に並べて a_32 を a3 の 2 番目の成分と読み、2 回とも同じ誤った値を出した。
- 教科書の「余因子行列」Ã（ã_ij を (j, i) 成分に置いたもの。A⁻¹ = Ã / |A|）は adjugate(A)。余因子 ã_ij をそのまま (i, j) 成分に並べた行列は cofactor_matrix(A)。
- 図形（直線・曲線）を 1 次変換・回転で移した像の式は、元の座標を新しい座標で表して（逆変換で）元の式に代入する。
- 使える関数：Matrix eye zeros ones diag hstack vstack Rational sqrt sin cos tan asin acos atan atan2 exp log rad deg Abs conjugate re im arg
  expand factor simplify cancel expand_complex trigsimp solve linsolve Eq det inverse transpose rank rref trace eigenvalues eigenvectors
  diagonalize charpoly nullspace columnspace adjugate cofactor_matrix dot cross norm GramSchmidt Symbol sum len tuple list max min
  メソッド：.subs(x, 2) .T .det() .inv() .rank() .nullspace() .cofactor(i, j)（番号は 0 から）.minor(i, j) .row(i) .col(j) .lhs .rhs など。
- import・関数の定義・for・if・lambda・キーワード引数・文字列（Symbol の名前以外）は使えない。小数も使えない（複素数の i は I）。
- label は「何を計算するか」だけを書く。数や計算の結果は書かない（結果はコードが表示する）。

例：
質問「A=[[1,2],[3,5]] のとき A² − 3A を計算して」
→ {"quantity": "A² − 3A", "steps": [
    {"label": "行列 A", "name": "A", "expr": "Matrix([[1, 2], [3, 5]])"},
    {"label": "A² を計算する", "name": "A2", "expr": "A**2"},
    {"label": "A² − 3A を計算する", "name": "R", "expr": "A2 - 3*A"}], "answer": "R"}
質問「(1,k) と (2,3) が平行になる k は？」
→ {"quantity": "平行になる k の値", "steps": [
    {"label": "2 つのベクトルを並べた行列", "name": "M", "expr": "Matrix([[1, k], [2, 3]])"},
    {"label": "平行 ⇔ 行列式が 0", "name": "D", "expr": "det(M)"},
    {"label": "行列式 = 0 を k について解く", "name": "ks", "expr": "solve(Eq(D, 0), k)"}], "answer": "ks"}
質問「点 (2,0,1) を通り法線ベクトルが (1,-1,3) の平面の式と、原点からの距離は？」
→ {"quantity": "平面の方程式と原点からの距離", "steps": [
    {"label": "通る点", "name": "P", "expr": "Matrix([2, 0, 1])"},
    {"label": "法線ベクトル", "name": "N", "expr": "Matrix([1, -1, 3])"},
    {"label": "n・(x − p) = 0 を展開した式", "name": "plane", "expr": "Eq(dot(N, Matrix([x, y, z]) - P), 0)"},
    {"label": "原点からの距離 |n・p| / |n|", "name": "dist", "expr": "Abs(dot(N, P)) / norm(N)"},
    {"label": "平面の方程式と距離", "name": "ans", "expr": "(plane, dist)"}], "answer": "ans"}
"""

# 2 回目は別の係として書かせる（同じ読み違いを繰り返さないよう、別の求め方があればそちらを使わせる）
SYSTEM_2 = SYSTEM + """
あなたは 2 人目の係です。1 人目とは独立に書きます。質問の数をもう一度質問文から読み直し、
別の求め方（別の公式・別の順番、たとえば逆行列の代わりに連立方程式を解く）があれば、そちらで書きます。無ければ同じ求め方でよい。
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "quantity": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "object", "properties": {
            "label": {"type": "string"}, "name": {"type": "string"}, "expr": {"type": "string"}},
            "required": ["label", "name", "expr"]}},
        "answer": {"type": "string"},
    },
    "required": ["quantity", "steps", "answer"],
}
VARIANTS = ((SYSTEM, 0.0), (SYSTEM_2, 0.6))


def write(llm, question: str, variant: int = 0, ask: str | None = None) -> dict:
    system, temp = VARIANTS[variant]
    user = f"質問: {question}" + (f"\n\n計算する問い: {ask}" if ask else "")
    return llm.json(f"calc_program_{variant + 1}", system, user, schema_name="calc_program", schema=SCHEMA,
                    max_tokens=1400, temperature=temp) or {}


def _plain_ok(s: str, question: str) -> bool:
    """見出し・量の言葉に、質問に無い数が入っていないか（数を出すのはコードだけ）。"""
    return not CTL.numbers_from_question({"t": [s]}, question)


def _fail(why: str, **extra) -> CTL.Tool:
    return CTL.Tool(answer="", method="", steps=[], ok=False, extra={"why": why, **extra})


def solve_question(llm, question: str, ask: str | None = None, timeout: float = TIMEOUT_S) -> CTL.Tool:
    """独立に 2 回書かせて実行し、最後の答えが一致したときだけ ok の Tool を返す。"""
    t0 = time.monotonic()
    with ThreadPoolExecutor(2) as ex:
        progs = list(ex.map(lambda v: write(llm, question, v, ask), (0, 1)))
    ms_llm = int((time.monotonic() - t0) * 1000)
    info = {"programs": progs, "ms_llm": ms_llm}
    for i, p in enumerate(progs):
        try:
            check_program(p, question)
        except ProgramError as exc:
            return _fail(f"program{i + 1}: {exc}", **info)
    res = execute(progs, question, timeout=timeout)
    info["ms"] = int((time.monotonic() - t0) * 1000)
    info["finals"] = [r.get("final") for r in res.get("runs") or []]
    if res.get("error"):
        return _fail(res["error"], **info)
    for i, r in enumerate(res["runs"]):
        if not r["ok"]:
            return _fail(f"program{i + 1}: {r['error']}", **info)
    if not res["agree"]:
        return _fail("disagree", **info)
    return _tool(progs[0], res["show"], question, info)


def _check_text(show: dict) -> str:
    """検算の一文。答えが組（除く値と行列など）のときは値を書かない：(−1, A⁻¹) と並べると「a=−1 のときの逆行列」と読めた（画面の確認 i178）。"""
    if show.get("final_compound"):
        return "別の組み立ての計算でも同じ答えになる"
    return f"別の組み立ての計算でも同じ答え（${show['final_tex']}$）になる"


def _tool(prog: dict, show: dict, question: str, info: dict) -> CTL.Tool:
    steps = []
    for st in show["steps"]:
        label = st["label"] if st["label"] and _plain_ok(st["label"], question) else f"{st['name']} を計算する"
        steps.append(CTL._step(label, [st["text"]] if st["text"] else [], st["tex"]))
    qty = str(prog.get("quantity") or "").strip()[:60]
    qty = qty if qty and _plain_ok(qty, question) else "求める値"
    sep = " " if re.search(r"[\x21-\x7e²³⁻¹]$", qty) else ""
    answer = (f"{qty}{sep}は、下の手順の計算のとおりです。" if show.get("final_mixed")
              else f"{qty}{sep}は $${show['final_tex']}$$ です。")
    return CTL.Tool(answer=answer,
                    method="質問の数を使い、次の手順で計算します（値はすべてシステムが計算し、別々に組み立てた 2 つの計算で答えが一致しています）。",
                    steps=steps, check=_check_text(show), ok=True,
                    echo=",\\ ".join(show.get("echo") or []), extra={"why": "agree", **info})
