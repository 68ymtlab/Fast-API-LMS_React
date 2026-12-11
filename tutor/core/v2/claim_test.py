"""学生の「〜だよね？」の主張のうち、式で書けるもの（行列の恒等式・展開の符号・Aⁿ の式・点の代入・転置と積の順）を、
乱数の行列（または質問の数）で sympy に計算させて真偽を決める。

6 つ目の 120 問と考える量の測定（effort_*）で、学生の誤解をそのまま肯定する誤りは、考える量を増やしても残った
（h056「a11ã11 − a12ã12 + a13ã13 でいいよね？」→ 4 回とも「はい」、h096「Aⁿ=P⁻¹DⁿP だよね？」→「はい」）。
式の真偽はモデルに決めさせず、コードで確かめた結果を使う。

主張はモデルが小さな式の言葉（setup / given / check）で書き、ここで ast を読んで許した節点・関数だけを評価する
（eval は使わない）。実行は別プロセスで時間を区切る（calc_program と同じ理由：sympy は入力しだいで止まらないことがある）。

- setup：上から順の代入 "名前 = 式"。rand(m, n) などの乱数の行列を使える。
- given：前提（成り立たない組は数えない）。モデルが前提から作った行列（A = P D P⁻¹）が前提を満たすかの確かめにも使う。
- check：主張そのものの真偽の式（== は行列・数・並びの数学的な等しさ）。
乱数を使うときは 8 組で試し、すべての組で成り立てば「正しい」、1 組でも成り立たなければ「誤り」。
前提を満たす組が 4 組に満たない・式が読めない・時間切れなら「確かめられない」（モデルの判定を使う）。
"""
from __future__ import annotations

import ast
import json
import random
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

import sympy as sp

try:
    from sympy.matrices.exceptions import NonInvertibleMatrixError
except ImportError:  # 古い sympy
    NonInvertibleMatrixError = ValueError

MAX_DIM = 4
MAX_POW = 12
MAX_EXPR = 300
MAX_LINES = 8
TRIALS = 8
MIN_TRIALS = 4
TIMEOUT_S = 12.0

# 乱数で作るもの（引数は次数・型なので、質問に無い数でもよい）
RAND_FUNCS = {"rand", "rand_inv", "rand_diag", "rand_sym", "rand_vec", "randint"}
# 引数が次数・行・列の番号の関数（その数は質問に無くてよい）
INDEX_FUNCS = RAND_FUNCS | {"E", "O", "cof", "minor", "sub"}
FUNCS = INDEX_FUNCS | {"det", "inv", "T", "tr", "rank", "adj", "dot", "cross", "norm", "sqrt", "abs", "conj", "re", "im",
                       "exp", "cos", "sin", "tan", "rot", "eigenvals", "vec", "row"}
# 決めずに使ってよい文字（試すたびに乱数の整数を入れる）。n・m は指数・回数なので 2〜5
FREE = {"n", "m", "k", "l", "p", "q", "r", "s", "t", "x", "y", "z", "a", "b", "c", "d", "theta", "phi", "alpha", "beta"}
POSITIVE = {"n", "m"}
CONSTS = {"pi": sp.pi, "I": sp.I}
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,11}$")


class ClaimError(Exception):
    pass


# ---------------------------------------------------------------------------
# 読み取りと確かめ（親プロセスでも行う：子プロセスを起こす前に、読めない式を捨てる）
# ---------------------------------------------------------------------------

def _norm_src(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).replace("−", "-").replace("×", "*").replace("^", "**")
    return s.strip()


def _parse(src: str) -> ast.AST:
    src = _norm_src(src)
    if not src or len(src) > MAX_EXPR:
        raise ClaimError("empty or too long")
    try:
        return ast.parse(src, mode="eval").body
    except SyntaxError as exc:
        raise ClaimError(f"syntax: {exc.msg}") from exc


_BIN = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.MatMult)
_CMP = (ast.Eq, ast.NotEq, ast.Lt, ast.Gt, ast.LtE, ast.GtE)


def _walk(node, known: set[str], nums: list[str], index: bool = False) -> None:
    """許した形だけか。data の数（行列の成分・比べる値）は nums に集める（質問にある数かを確かめる）。"""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ClaimError("constant")
        if abs(node.value) > 10 ** 6:
            raise ClaimError("big number")
        if not index:
            nums.append(str(node.value))
        return
    if isinstance(node, ast.Name):
        if node.id not in known and node.id not in FREE and node.id not in CONSTS and node.id not in ("True", "False"):
            raise ClaimError(f"unknown name {node.id}")
        return
    if isinstance(node, ast.BinOp) and isinstance(node.op, _BIN):
        if isinstance(node.op, ast.Pow) and isinstance(node.right, ast.Constant) and abs(node.right.value) > MAX_POW:
            raise ClaimError("power too large")
        _walk(node.left, known, nums, index)
        _walk(node.right, known, nums, index or isinstance(node.op, ast.Pow))
        return
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
        _walk(node.operand, known, nums, index)
        return
    if isinstance(node, ast.BoolOp):
        for v in node.values:
            _walk(v, known, nums, index)
        return
    if isinstance(node, ast.Compare) and all(isinstance(o, _CMP) for o in node.ops):
        for v in [node.left, *node.comparators]:
            _walk(v, known, nums, index)
        return
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS or node.keywords:
            raise ClaimError(f"function {getattr(node.func, 'id', '?')}")
        for a in node.args:
            _walk(a, known, nums, index or node.func.id in INDEX_FUNCS)
        return
    if isinstance(node, (ast.List, ast.Tuple)):
        if len(node.elts) > 16:
            raise ClaimError("list too long")
        for e in node.elts:
            _walk(e, known, nums, index)
        return
    if isinstance(node, ast.Subscript):
        _walk(node.value, known, nums, index)
        sl = node.slice
        for e in (sl.elts if isinstance(sl, ast.Tuple) else [sl]):
            _walk(e, known, nums, True)
        return
    raise ClaimError(f"node {type(node).__name__}")


def parse_spec(spec: dict) -> dict:
    """{"setup": [(name, ast)], "given": [ast], "check": ast, "nums": [...], "random": bool}。形が違えば ClaimError。"""
    if not isinstance(spec, dict):
        raise ClaimError("spec")
    setup, known, nums = [], set(), []
    for line in (spec.get("setup") or [])[:MAX_LINES]:
        name, eq, rhs = str(line).partition("=")
        name = name.strip()
        if not eq or not _NAME.match(name) or name in FUNCS or name in CONSTS or rhs.strip().startswith("="):
            raise ClaimError(f"setup line {line!r}")
        node = _parse(rhs)
        _walk(node, known, nums)
        setup.append((name, node))
        known.add(name)
    given = []
    for g in (spec.get("given") or [])[:4]:
        node = _parse(g)
        _walk(node, known, nums)
        given.append(node)
    if not str(spec.get("check") or "").strip():
        raise ClaimError("no check")
    check = _parse(spec["check"])
    _walk(check, known, nums)
    src = " ".join([str(x) for x in spec.get("setup") or []] + [str(spec.get("check"))])
    rnd = bool(re.search(r"\b(?:" + "|".join(RAND_FUNCS) + r")\s*\(", _norm_src(src))) or _uses_free(setup, given, check, known)
    return {"setup": setup, "given": given, "check": check, "nums": nums, "random": rnd}


def _uses_free(setup, given, check, known) -> bool:
    for node in [n for _, n in setup] + given + [check]:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and sub.id in FREE and sub.id not in known:
                return True
    return False


def numbers_not_in_question(nums: list[str], question: str) -> list[str]:
    """主張の式の数（行列の成分・比べる値）のうち、質問に無いもの（0・1・2 と符号違いは許す）。
    モデルが自分で計算した数を主張に入れると、確かめているのがモデルの計算になるため。"""
    q = unicodedata.normalize("NFKC", question or "").replace("−", "-")
    have = set(re.findall(r"\d+(?:\.\d+)?", q))
    bad = []
    for n in nums:
        n = n.lstrip("-")
        if n.endswith(".0"):
            n = n[:-2]
        if n in have or n in ("0", "1", "2"):
            continue
        bad.append(n)
    return bad


# ---------------------------------------------------------------------------
# 評価（子プロセスの中）
# ---------------------------------------------------------------------------

def _dim(v) -> int:
    v = int(v)
    if not 1 <= v <= MAX_DIM:
        raise ClaimError("dimension")
    return v


def _ri(rng: random.Random, lo: int = -5, hi: int = 5) -> int:
    while True:
        v = rng.randint(lo, hi)
        if v != 0:
            return v


def _rand(rng, m, n=None):
    m = _dim(m)
    n = _dim(n if n is not None else m)
    return sp.Matrix(m, n, lambda i, j: rng.randint(-5, 5))


def _rand_inv(rng, n):
    for _ in range(50):
        M = _rand(rng, n)
        if M.det() != 0:
            return M
    raise ClaimError("no invertible")


def _rand_diag(rng, n):
    # 対角成分は互いに違う数にする（同じ数だと kE になり、どの行列とも交換して誤った式も成り立ってしまう）
    n = _dim(n)
    vals = [v for v in range(-5, 6) if v != 0]
    rng.shuffle(vals)
    return sp.diag(*vals[:n])


def _rand_sym(rng, n):
    M = _rand(rng, n)
    return M + M.T


def _mat(v):
    if isinstance(v, sp.MatrixBase):
        return v
    if isinstance(v, list):
        if v and all(isinstance(r, list) for r in v):
            if len(v) > MAX_DIM or any(len(r) != len(v[0]) or len(r) > MAX_DIM for r in v):
                raise ClaimError("matrix shape")
            return sp.Matrix(v)
        if len(v) > MAX_DIM:
            raise ClaimError("vector size")
        return sp.Matrix(v)  # 数の並びは列ベクトル
    raise ClaimError("not a matrix")


def _sub(A, i, j):
    A = _mat(A)
    return A.minor_submatrix(int(i) - 1, int(j) - 1)


def _rot(th):
    return sp.Matrix([[sp.cos(th), -sp.sin(th)], [sp.sin(th), sp.cos(th)]])


def _eigen(A):
    vals = []
    for v, k in _mat(A).eigenvals().items():
        vals += [sp.nsimplify(v)] * int(k)
    return sorted(vals, key=lambda z: (float(sp.re(sp.N(z))), float(sp.im(sp.N(z)))))


def _funcs(rng) -> dict:
    return {
        "rand": lambda m, n=None: _rand(rng, m, n), "rand_inv": lambda n: _rand_inv(rng, n),
        "rand_diag": lambda n: _rand_diag(rng, n), "rand_sym": lambda n: _rand_sym(rng, n),
        "rand_vec": lambda n: _rand(rng, n, 1), "randint": lambda lo=-5, hi=5: _ri(rng, int(lo), int(hi)),
        "E": lambda n: sp.eye(_dim(n)), "O": lambda m, n=None: sp.zeros(_dim(m), _dim(n if n is not None else m)),
        "det": lambda A: _mat(A).det(), "inv": lambda A: _mat(A).inv(), "T": lambda A: _mat(A).T,
        "tr": lambda A: _mat(A).trace(), "rank": lambda A: _mat(A).rank(), "adj": lambda A: _mat(A).adjugate(),
        "cof": lambda A, i, j: _mat(A).cofactor(int(i) - 1, int(j) - 1),
        "minor": lambda A, i, j: _mat(A).minor(int(i) - 1, int(j) - 1), "sub": _sub,
        "dot": lambda a, b: (_mat(a).T * _mat(b))[0] if _mat(a).shape[1] == 1 else _mat(a).dot(_mat(b)),
        "cross": lambda a, b: _mat(a).cross(_mat(b)), "norm": lambda a: _mat(a).norm(),
        "sqrt": sp.sqrt, "abs": sp.Abs, "conj": sp.conjugate, "re": sp.re, "im": sp.im, "exp": sp.exp,
        "cos": sp.cos, "sin": sp.sin, "tan": sp.tan, "rot": _rot, "eigenvals": _eigen,
        "vec": lambda *xs: sp.Matrix(list(xs)), "row": lambda *xs: sp.Matrix([list(xs)]),
    }


def _num(v):
    if isinstance(v, bool):
        raise ClaimError("bool in arithmetic")
    if isinstance(v, int):
        return sp.Integer(v)
    if isinstance(v, float):
        return sp.nsimplify(v)
    return v


def _is_zero(e) -> bool:
    e = sp.simplify(e)
    if e == 0:
        return True
    try:
        return abs(complex(sp.N(e, 30))) < 1e-9
    except (TypeError, ValueError):
        return False


def equal(a, b) -> bool:
    """数学的に等しいか。行列は型と全成分、並び（固有値）は順に、数は差が 0。行列と数は等しくない。"""
    if isinstance(a, list) and not isinstance(b, list) and not isinstance(b, sp.MatrixBase):
        return False
    if isinstance(a, list) and isinstance(b, list) and not (a and isinstance(a[0], list)) and not (b and isinstance(b[0], list)):
        if len(a) != len(b):
            return False
        sa = sorted((_num(x) for x in a), key=lambda z: (float(sp.re(sp.N(z))), float(sp.im(sp.N(z)))))
        sb = sorted((_num(x) for x in b), key=lambda z: (float(sp.re(sp.N(z))), float(sp.im(sp.N(z)))))
        return all(_is_zero(x - y) for x, y in zip(sa, sb))
    am, bm = isinstance(a, (sp.MatrixBase, list)), isinstance(b, (sp.MatrixBase, list))
    if am != bm:
        # 1×1 の行列と数（ᵗa b の値）は同じものとして比べる
        m, s = (a, b) if am else (b, a)
        m = _mat(m)
        return m.shape == (1, 1) and _is_zero(m[0] - _num(s))
    if am:
        A, B = _mat(a), _mat(b)
        return A.shape == B.shape and all(_is_zero(x - y) for x, y in zip(A, B))
    return _is_zero(_num(a) - _num(b))


def _ev(node, env: dict, fn: dict):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        if node.id in CONSTS:
            return CONSTS[node.id]
        if node.id in ("True", "False"):
            return node.id == "True"
        raise ClaimError(f"unbound {node.id}")
    if isinstance(node, ast.List) or isinstance(node, ast.Tuple):
        vals = [_ev(e, env, fn) for e in node.elts]
        if isinstance(node, ast.List) and vals and all(isinstance(v, list) for v in vals):
            return _mat(vals)
        return [_num(v) if not isinstance(v, (list, sp.MatrixBase)) else v for v in vals]
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, env, fn)
        if isinstance(node.op, ast.Not):
            return not _truth(v)
        v = _mat(v) if isinstance(v, list) else _num(v)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        a, b = _ev(node.left, env, fn), _ev(node.right, env, fn)
        a = _mat(a) if isinstance(a, list) else _num(a)
        b = _mat(b) if isinstance(b, list) else _num(b)
        op = node.op
        if isinstance(op, ast.Add):
            return a + b
        if isinstance(op, ast.Sub):
            return a - b
        if isinstance(op, (ast.Mult, ast.MatMult)):
            return a * b
        if isinstance(op, ast.Div):
            if isinstance(b, sp.MatrixBase):
                raise ClaimError("divide by matrix")
            return a / b
        if isinstance(op, ast.Pow):
            if isinstance(b, sp.MatrixBase) or not (b.is_integer or not isinstance(a, sp.MatrixBase)):
                raise ClaimError("bad power")
            if b.is_number and abs(int(b) if b.is_integer else 0) > MAX_POW:
                raise ClaimError("power too large")
            return a ** b
    if isinstance(node, ast.BoolOp):
        vals = [_truth(_ev(v, env, fn)) for v in node.values]
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.Compare):
        left = _ev(node.left, env, fn)
        for op, right_node in zip(node.ops, node.comparators):
            right = _ev(right_node, env, fn)
            if isinstance(op, ast.Eq):
                ok = equal(left, right)
            elif isinstance(op, ast.NotEq):
                ok = not equal(left, right)
            else:
                lv, rv = float(sp.N(_num(left))), float(sp.N(_num(right)))
                ok = {ast.Lt: lv < rv, ast.Gt: lv > rv, ast.LtE: lv <= rv + 1e-12, ast.GtE: lv >= rv - 1e-12}[type(op)]
            if not ok:
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        args = [_ev(a, env, fn) for a in node.args]
        return fn[node.func.id](*args)
    if isinstance(node, ast.Subscript):
        M = _mat(_ev(node.value, env, fn))
        sl = node.slice
        idx = [int(_ev(e, env, fn)) for e in (sl.elts if isinstance(sl, ast.Tuple) else [sl])]
        if len(idx) == 1:
            return M[idx[0] - 1] if 1 <= idx[0] <= len(M) else _raise("index")
        i, j = idx
        if not (1 <= i <= M.shape[0] and 1 <= j <= M.shape[1]):
            raise ClaimError("index")
        return M[i - 1, j - 1]
    raise ClaimError(f"node {type(node).__name__}")


def _raise(msg):
    raise ClaimError(msg)


def _truth(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, sp.logic.boolalg.BooleanAtom):
        return bool(v)
    raise ClaimError("not a truth value")


def run_spec(spec: dict, seed: int = 0) -> dict:
    """{"result": True/False/None, "trials": 試した組の数, "counter": 反例の組（文字）, "why": 確かめられない理由}。"""
    p = parse_spec(spec)
    rng = random.Random(seed)
    n_try = TRIALS if p["random"] else 1
    ok_trials, attempts, counter, given_fail = 0, 0, None, 0
    while ok_trials < n_try and attempts < n_try * 4:
        attempts += 1
        fn = _funcs(rng)
        env: dict = {}
        for name in FREE:
            env[name] = sp.Integer(rng.randint(2, 5) if name in POSITIVE else _ri(rng))
        try:
            for name, node in p["setup"]:
                env[name] = _ev(node, env, fn)
            if not all(_truth(_ev(g, env, fn)) for g in p["given"]):
                given_fail += 1
                continue
            res = _truth(_ev(p["check"], env, fn))
        except (ZeroDivisionError, ValueError, NonInvertibleMatrixError) as exc:
            if not p["random"]:
                return {"result": None, "trials": 0, "why": f"{type(exc).__name__}"}
            continue  # その組では計算できない（正則でない など）：別の組で試す
        ok_trials += 1
        if not res:
            counter = {k: str(v.tolist() if isinstance(v, sp.MatrixBase) else v) for k, v in env.items()
                       if k in {n for n, _ in p["setup"]}}
            return {"result": False, "trials": ok_trials, "counter": counter}
    # 前提を満たさない組が多い：前提は「作り方の確かめ」なので、作り方（モデルが書いた setup）が誤っている。使わない
    if given_fail > ok_trials:
        return {"result": None, "trials": ok_trials, "why": "given mostly not met (setup does not build the premise)"}
    if ok_trials < (MIN_TRIALS if p["random"] else 1):
        return {"result": None, "trials": ok_trials, "why": "too few trials (given not met)"}
    return {"result": True, "trials": ok_trials}


def _child_main() -> None:
    job = json.loads(sys.stdin.read())
    out = []
    for spec in job["specs"]:
        try:
            out.append(run_spec(spec))
        except Exception as exc:  # noqa: BLE001 - 式が読めない・型が合わない：その主張は確かめられない
            out.append({"result": None, "trials": 0, "why": f"{type(exc).__name__}: {exc}"[:200]})
    sys.stdout.write("\n@@RESULT@@" + json.dumps(out, ensure_ascii=False))


_CORE = str(Path(__file__).resolve().parents[1])


def execute(specs: list[dict], timeout: float = TIMEOUT_S) -> list[dict]:
    """別プロセス（-I）で評価する。時間を過ぎたら、すべて「確かめられない」。"""
    if not specs:
        return []
    code = f"import sys; sys.path.insert(0, {_CORE!r}); from v2 import claim_test as C; C._child_main()"
    try:
        p = subprocess.run([sys.executable, "-I", "-c", code], input=json.dumps({"specs": specs}, ensure_ascii=False),
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return [{"result": None, "trials": 0, "why": "timeout"} for _ in specs]
    _, mark, body = p.stdout.rpartition("@@RESULT@@")
    if not mark:
        return [{"result": None, "trials": 0, "why": f"child failed: {p.stderr.strip()[-200:]}"} for _ in specs]
    return json.loads(body)


def test_claims(specs: list[dict | None], question: str, timeout: float = TIMEOUT_S) -> list[dict]:
    """主張ごとの結果（spec が無い・読めない・質問に無い数を使ったものは result=None）。"""
    out: list[dict | None] = []
    todo, where = [], []
    for i, spec in enumerate(specs):
        if not spec:
            out.append({"result": None, "trials": 0, "why": "no spec"})
            continue
        try:
            p = parse_spec(spec)
        except ClaimError as exc:
            out.append({"result": None, "trials": 0, "why": f"parse: {exc}"[:200]})
            continue
        bad = numbers_not_in_question(p["nums"], question)
        if bad:
            out.append({"result": None, "trials": 0, "why": f"numbers not in question: {bad[:5]}"})
            continue
        out.append(None)
        todo.append({k: spec.get(k) for k in ("setup", "given", "check")})
        where.append(i)
    for i, r in zip(where, execute(todo, timeout=timeout)):
        out[i] = r
    return out
