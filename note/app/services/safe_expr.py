"""入力の文字列から、SymPy の式や行列の計算を、安全に作る部品。

背景: SymPy の parse_expr / sympify は、文字列を Python のコードとして実行して式を作る。
そのため、学生が編集画面で式の代わりに Python のコードを書くと、コンテナの中で実行できてしまう。
(`{"__builtins__": {}}` を指定しても、`().__class__` などをたどって抜けられる)

ここでは、次の3段で防ぐ。
  1. 文字を許可リストで制限する(`_` `"` `'` `[` `{` `\\` `.`(小数点以外)などは、その時点で拒否)
  2. 実行できる名前を、決まった数式の関数・定数だけにする(Python の組み込み関数は渡さない)
  3. 計算に入る前に、数の大きさ(9^{9^{9^9}} のような巨大な累乗)を見積もって、大きすぎれば拒否する

使う側は、UnsafeExpression(ValueError)を、読めない式と同じ扱い(=判定不能)にすればよい。
"""
from __future__ import annotations

import ast
from contextlib import contextmanager
import logging
import os
import resource
import math
import multiprocessing
import re
import tempfile
import threading
import time

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    parse_expr,
    standard_transformations,
    stringify_expr,
)

MAX_LEN = 300          # 式の長さの上限(文字数)
MAX_PAREN_DEPTH = 30   # 括弧の入れ子の上限
MAX_EXPONENT = 200     # 累乗の指数の大きさの上限
MAX_MAGNITUDE = 1e300  # 途中に出てくる数の大きさの上限
MAX_DEGREE = 400       # 多項式にしたときの次数の見積もりの上限((x+1)^100 の100乗のような、展開で固まる式を防ぐ)


class UnsafeExpression(ValueError):
    """式が危険、または大きすぎるため、読まなかった。"""


# ---------- 1. 文字の許可リスト ----------
_ALLOWED = re.compile(r"[A-Za-z0-9+\-*/^(), .]*")
_DECIMAL = re.compile(r"\d+\.\d+|(?<![\w.)])\.\d+")


def _check_text(text: str) -> None:
    if not isinstance(text, str):
        raise UnsafeExpression("文字列ではない")
    if len(text) > MAX_LEN:
        raise UnsafeExpression("式が長すぎる")
    if not _ALLOWED.fullmatch(text):
        raise UnsafeExpression("使えない文字が含まれている")
    if "." in _DECIMAL.sub("0", text):    # 小数点以外の「.」(属性の参照など)
        raise UnsafeExpression("使えない文字が含まれている")
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
            if depth > MAX_PAREN_DEPTH:
                raise UnsafeExpression("括弧の入れ子が深すぎる")
        elif ch == ")":
            depth -= 1


# ---------- 2. 実行できる名前 ----------
_NAMES = {
    # 式を作る部品(parse_expr が、数や文字を作るときに使う)
    "Integer": sp.Integer, "Float": sp.Float, "Rational": sp.Rational,
    "Symbol": sp.Symbol, "Function": sp.Function,
    # 定数
    "pi": sp.pi, "E": sp.E, "I": sp.I, "oo": sp.oo,
    # 関数(重い計算になる factorial・gamma・summation・integrate などは入れない)
    "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "cot": sp.cot, "sec": sp.sec, "csc": sp.csc,
    "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "acot": sp.acot,
    "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
    "asinh": sp.asinh, "acosh": sp.acosh, "atanh": sp.atanh,
    "exp": sp.exp, "log": sp.log, "sqrt": sp.sqrt, "Abs": sp.Abs, "sign": sp.sign,
    "Max": sp.Max, "Min": sp.Min, "floor": sp.floor, "ceiling": sp.ceiling,
}


def _global_dict() -> dict:
    g = dict(_NAMES)
    g["__builtins__"] = {}      # Python の組み込み関数は、一切渡さない
    return g


# ---------- 3. 数の大きさの見積もり ----------
_GROWTH_FUNCS = {"exp"}
# 定数は、実際の大きさで見積もる(1 とみなすと、E**E**E**E のような式を見逃す)
# 小文字の e も含める(math_check は LaTeX の e を sp.E にするが、式の中の名前は e のまま)
_CONST_MAG = {"E": math.e, "e": math.e, "pi": math.pi, "I": 1.0, "oo": 1.0, "zoo": 1.0, "nan": 1.0}


def _inv_mag(n: ast.AST) -> float:
    """1/|式| の大きさの上限の見積もり(割り算の分母に使う)。小さな数で割ると、大きな数になるため。
    文字は 1 とみなす(_mag と同じ)。見積もれない形は 1(足し算・関数など。値が 0 になる形は、SymPy が zoo にする)"""
    inf = math.inf
    try:
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool) or not isinstance(n.value, (int, float)) or n.value == 0:
                return 1.0
            return 1.0 / abs(float(n.value))
        if isinstance(n, ast.Name):
            v = _CONST_MAG.get(n.id, 1.0)
            return 1.0 / v if v else 1.0
        if isinstance(n, ast.UnaryOp):
            return _inv_mag(n.operand)
        if isinstance(n, ast.BinOp):
            if isinstance(n.op, ast.Mult):
                v = _inv_mag(n.left) * _inv_mag(n.right)
            elif isinstance(n.op, ast.Div):
                v = _inv_mag(n.left) * _mag(n.right)
            elif isinstance(n.op, ast.Pow):
                e = _mag(n.right)
                if e > MAX_EXPONENT:
                    return inf
                # 1/(a**b): b が正なら (1/a)**b、負なら a**|b| の大きさになりうる。大きい方を取る
                v = max(1.0, _inv_mag(n.left), _mag(n.left)) ** e
            elif isinstance(n.op, (ast.Add, ast.Sub)):
                v = max(_inv_mag(n.left), _inv_mag(n.right))
            else:
                return inf
            return v if v <= MAX_MAGNITUDE else inf
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name) and n.func.id in ("Integer", "Float", "Rational"):
                vals = []
                for a in n.args:
                    if isinstance(a, ast.Constant) and isinstance(a.value, (int, float, str)):
                        vals.append(abs(float(a.value)))
                    else:
                        return inf
                if n.func.id == "Rational" and len(vals) == 2:
                    return (vals[1] / vals[0]) if vals[0] else 1.0
                return (1.0 / vals[0]) if vals and vals[0] else 1.0
            if isinstance(n.func, ast.Name) and n.func.id == "Symbol":
                v = _CONST_MAG.get(n.args[0].value, 1.0) if n.args and isinstance(n.args[0], ast.Constant) else 1.0
                return 1.0 / v
            if isinstance(n.func, ast.Name) and n.func.id in _GROWTH_FUNCS:
                m = max([_mag(a) for a in n.args] or [1.0])     # exp(-x) の逆数は exp(x)
                return inf if m > 700 else math.exp(m)
            return 1.0
    except (OverflowError, ValueError, ZeroDivisionError):
        return inf
    return 1.0


def _mag(n: ast.AST) -> float:
    """式の値の大きさの上限を、見積もる(文字は 1 とみなす)。大きすぎれば inf。"""
    inf = math.inf
    try:
        if isinstance(n, ast.Constant):
            if isinstance(n.value, bool) or not isinstance(n.value, (int, float)):
                return 1.0
            return float(abs(n.value))
        if isinstance(n, ast.Name):
            return _CONST_MAG.get(n.id, 1.0)
        if isinstance(n, ast.UnaryOp):
            return _mag(n.operand)
        if isinstance(n, ast.BinOp):
            a, b = _mag(n.left), _mag(n.right)
            if isinstance(n.op, (ast.Add, ast.Sub)):
                v = a + b
            elif isinstance(n.op, ast.Mult):
                v = a * b
            elif isinstance(n.op, ast.Div):
                v = a * _inv_mag(n.right)          # 小さな数で割ると大きくなる(1/10**-200 など)
            elif isinstance(n.op, (ast.FloorDiv, ast.Mod)):
                v = a
            elif isinstance(n.op, ast.Pow):
                if b > MAX_EXPONENT:
                    return inf
                # 指数が負なら、底の逆数の大きさになる(0.5**-200 など)。指数の符号は分からないので、大きい方を取る
                v = max(1.0, a, _inv_mag(n.left)) ** b
            else:
                return inf
            return v if v <= MAX_MAGNITUDE else inf
        if isinstance(n, ast.Call):
            # 式を作る部品: Integer(9) / Float('0.5') / Rational(1, 2) / Symbol('x')
            if isinstance(n.func, ast.Name) and n.func.id in ("Integer", "Float", "Rational", "Symbol"):
                if n.func.id == "Symbol":
                    return _CONST_MAG.get(n.args[0].value, 1.0) if n.args and isinstance(n.args[0], ast.Constant) else 1.0
                vals = []
                for a in n.args:
                    if isinstance(a, ast.Constant) and isinstance(a.value, (int, float, str)):
                        vals.append(abs(float(a.value)))
                    else:
                        return inf
                v = vals[0] if vals else 1.0
                return v if v <= MAX_MAGNITUDE else inf
            args = [_mag(a) for a in n.args]
            if isinstance(n.func, ast.Call):          # Function('f')(x)
                args.append(_mag(n.func))
            m = max(args) if args else 1.0
            if isinstance(n.func, ast.Name) and n.func.id in _GROWTH_FUNCS:
                if m > 700:
                    return inf
                return math.exp(m)
            return max(1.0, m)
        if isinstance(n, (ast.Tuple, ast.List)):
            return max([_mag(e) for e in n.elts] or [1.0])
    except (OverflowError, ValueError):
        return inf
    return inf


def _deg(n: ast.AST) -> float:
    """多項式にしたときの次数の見積もりの上限(文字は1次)。累乗の入れ子で、掛け算のように大きくなる。"""
    if isinstance(n, ast.UnaryOp):
        return _deg(n.operand)
    if isinstance(n, ast.Name):
        return 1.0
    if isinstance(n, ast.BinOp):
        a, b = _deg(n.left), _deg(n.right)
        if isinstance(n.op, (ast.Add, ast.Sub)):
            return max(a, b)
        if isinstance(n.op, (ast.Mult, ast.Div)):
            return a + b
        if isinstance(n.op, ast.Pow):
            e = _mag(n.right)
            return a * max(1.0, e if e != math.inf else 1e9)
        return math.inf
    if isinstance(n, ast.Call):
        if isinstance(n.func, ast.Name) and n.func.id == "Symbol":
            return 1.0
        if isinstance(n.func, ast.Name) and n.func.id in ("Integer", "Float", "Rational"):
            return 0.0
        args = [_deg(a) for a in n.args]
        if isinstance(n.func, ast.Call):
            args.append(_deg(n.func))
        return max(args or [0.0])
    if isinstance(n, (ast.Tuple, ast.List)):
        return max([_deg(e) for e in n.elts] or [0.0])
    return 0.0


def _check_size(code: str) -> None:
    try:
        tree = ast.parse(code.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise UnsafeExpression("式を読めない") from exc
    if _mag(tree.body) == math.inf:
        raise UnsafeExpression("数が大きすぎる(指数・累乗)")
    if _deg(tree.body) > MAX_DEGREE:
        raise UnsafeExpression("式が複雑すぎる(累乗の入れ子)")


# ---------- 入口 ----------
_DEFAULT_TRANS = standard_transformations + (convert_xor,)    # sympify と同じ


def parse_safe(text: str, local_dict: dict | None = None, transformations=None):
    """文字列から SymPy の式を作る。危険・巨大・読めない式は UnsafeExpression(ValueError)。
    parse_expr(..., evaluate=True) の代わりに使う。"""
    _check_text(text)
    trans = transformations if transformations is not None else _DEFAULT_TRANS
    ld = dict(local_dict or {})
    try:
        code = stringify_expr(text, ld, _global_dict(), trans)
    except UnsafeExpression:
        raise
    except Exception as exc:
        raise UnsafeExpression("式を読めない") from exc
    _check_size(code)
    if any(isinstance(v, sp.MatrixBase) for v in ld.values()):
        # 行列を含む式(A**3・A*B など)は、読むときに計算まで行われる。文字の行列の累乗などは
        # 数 GB を使うことがあるので、別プロセスで、時間とメモリを区切って読む
        def compute():
            try:
                return ("ok", parse_expr(text, local_dict=ld, global_dict=_global_dict(),
                                         transformations=trans, evaluate=True))
            except Exception as exc:
                return ("err", repr(exc))
        out = run_limited(compute, MATRIX_SECONDS, default=None)
        if out is None or out[0] != "ok":
            raise UnsafeExpression("式を計算できない(時間切れ・メモリ不足・読めない)")
        return out[1]
    return parse_expr(text, local_dict=ld, global_dict=_global_dict(), transformations=trans, evaluate=True)


def safe_sympify(text: str):
    """sp.sympify(文字列) の代わり。"""
    return parse_safe(text)


# ---------- 行列の式(AI が書いた "A*B" のような式を、eval せずに計算する) ----------
_MATRIX_FUNCS = {
    "sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "exp": sp.exp, "log": sp.log,
}
_MATRIX_CONSTS = {"oo": sp.oo, "pi": sp.pi}
_MATRIX_METHODS = {"inv", "det", "transpose", "trace"}
_MATRIX_ATTRS = {"T"}
_MAX_NODES = 200
MAX_MATRIX_POWER = 20            # 行列の累乗の指数の上限
MAX_SYMBOLIC_MATRIX_POWER = 4    # 文字の入った行列の累乗の指数の上限
MATRIX_SECONDS = 5.0             # 行列の式の計算に使ってよい時間(秒)


def safe_eval_matrix_expr(expr: str, names: dict):
    """"A*B" "2*A - B" "A**2" "A.inv()" "Matrix([[1,2],[3,4]])*A" のような式を計算する。
    Python の eval は使わず、構文木をたどって、許した操作だけを実行する。
    使えない書き方(未定義の名前・属性・関数の呼び出しなど)は UnsafeExpression。"""
    if not isinstance(expr, str) or len(expr) > MAX_LEN:
        raise UnsafeExpression("式が長すぎる、または文字列ではない")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise UnsafeExpression("式を読めない") from exc
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
        raise UnsafeExpression("式が複雑すぎる")

    def num(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise UnsafeExpression("数以外の定数は使えない")
        return sp.Integer(v) if isinstance(v, int) else sp.Float(v)

    def magnitude(v):
        """累乗の前に、数の大きさを見積もる(行列は、成分の最大値)"""
        try:
            if isinstance(v, sp.MatrixBase):
                return max([abs(float(x)) for x in v if x.is_number and x.is_finite] or [1.0])
            if getattr(v, "is_number", False) and v.is_finite:
                return abs(float(v))
        except (TypeError, OverflowError, ValueError):
            return math.inf
        return 1.0

    def ev(n):
        if isinstance(n, ast.Constant):
            return num(n.value)
        if isinstance(n, ast.Name):
            if n.id in names:
                return names[n.id]
            if n.id in _MATRIX_CONSTS:
                return _MATRIX_CONSTS[n.id]
            raise UnsafeExpression(f"未定義の名前: {n.id}")
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.USub):
                return -v
            if isinstance(n.op, ast.UAdd):
                return v
            raise UnsafeExpression("使えない演算")
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, (ast.Mult, ast.MatMult)):
                return a * b
            if isinstance(n.op, ast.Div):
                return a / b
            if isinstance(n.op, ast.Pow):
                if isinstance(b, (sp.MatrixBase, list)):
                    raise UnsafeExpression("使えない累乗")
                if isinstance(a, sp.MatrixBase):
                    # 行列の累乗は、整数で小さい指数だけ(文字の入った行列は、さらに小さく)
                    if not (getattr(b, "is_Integer", False) and abs(int(b)) <= MAX_MATRIX_POWER):
                        raise UnsafeExpression("行列の累乗の指数が大きすぎる")
                    if a.free_symbols and abs(int(b)) > MAX_SYMBOLIC_MATRIX_POWER:
                        raise UnsafeExpression("文字の行列の累乗の指数が大きすぎる")
                mb = magnitude(b)
                if mb > MAX_EXPONENT:
                    raise UnsafeExpression("指数が大きすぎる")
                try:
                    too_big = magnitude(a) > 1 and magnitude(a) ** max(mb, 1.0) > MAX_MAGNITUDE
                except OverflowError:
                    too_big = True
                if too_big:
                    raise UnsafeExpression("数が大きすぎる")
                return a ** b
            raise UnsafeExpression("使えない演算")
        if isinstance(n, (ast.List, ast.Tuple)):
            return [ev(e) for e in n.elts]
        if isinstance(n, ast.Attribute):
            if n.attr in _MATRIX_ATTRS:
                v = ev(n.value)
                if isinstance(v, sp.MatrixBase):
                    return v.T
            raise UnsafeExpression(f"使えない属性: {n.attr}")
        if isinstance(n, ast.Call):
            if n.keywords:
                raise UnsafeExpression("キーワード引数は使えない")
            f = n.func
            if isinstance(f, ast.Name):
                args = [ev(a) for a in n.args]
                if f.id == "Matrix":
                    if len(args) != 1 or not isinstance(args[0], list):
                        raise UnsafeExpression("Matrix の引数が違う")
                    return sp.Matrix(args[0])
                if f.id in _MATRIX_FUNCS:
                    return _MATRIX_FUNCS[f.id](*args)
                raise UnsafeExpression(f"使えない関数: {f.id}")
            if isinstance(f, ast.Attribute) and f.attr in _MATRIX_METHODS and not n.args:
                v = ev(f.value)
                if isinstance(v, sp.MatrixBase):
                    return getattr(v, f.attr)()
            raise UnsafeExpression("使えない呼び出し")
        raise UnsafeExpression("使えない書き方")

    # 計算は別プロセスで、時間とメモリを区切って行う(文字の行列の累乗・逆行列は、数 GB 使うことがある)
    def compute():
        try:
            return ("ok", ev(tree.body))
        except UnsafeExpression as exc:
            return ("unsafe", str(exc))
    out = run_limited(compute, MATRIX_SECONDS, default=None)
    if out is None:
        raise UnsafeExpression("計算に時間がかかりすぎる、またはメモリが足りない")
    kind, result = out
    if kind != "ok":
        raise UnsafeExpression(result)
    if not isinstance(result, (sp.Basic, sp.MatrixBase)):
        raise UnsafeExpression("式の結果が数や行列ではない")
    return result


# ---------- 時間の上限(重い計算を、本当に止める) ----------
logger = logging.getLogger(__name__)

# 1回の採点(evaluate_blocks)で、計算に使ってよい時間の合計(秒)。
# 細工した式を何行も並べても、全体で上限を超えて計算しないようにする。
# 数えるのは計算(別プロセスの計算と、その場で行う小さい計算)にかかった時間で、LLM を待つ時間は含めない
# (含めると、AI の応答が遅い日に、後半の問題が SymPy で採点されなくなる)。
# 採点のスレッドに置き、ヒントを作るスレッドなどにも inherit_budget で同じものを渡す(合計で数える)
_budget = threading.local()


class _Budget:
    def __init__(self, seconds: float, wall_seconds: float | None = None) -> None:
        self.left = seconds
        # 採点全体の期限(実時間)。仕様書・評価・ヒントなどの LLM の呼び出しで共有する
        self.deadline = time.monotonic() + wall_seconds if wall_seconds is not None else None
        self._lock = threading.Lock()

    def spend(self, seconds: float) -> None:
        with self._lock:
            self.left -= max(0.0, seconds)


def start_budget(seconds: float, wall_seconds: float | None = None) -> None:
    """seconds: 計算に使ってよい時間の合計。wall_seconds: 採点全体の期限(始めてからの実時間。LLM の待ち時間を含む)"""
    _budget.obj = _Budget(seconds, wall_seconds)


def time_left() -> float | None:
    """採点全体の期限までの残り秒数(期限が無ければ None)。LLM の呼び出しの待ち時間の上限に使う"""
    b = current_budget()
    if b is None or b.deadline is None:
        return None
    return b.deadline - time.monotonic()


def deadline_passed() -> bool:
    left = time_left()
    return left is not None and left <= 0


def clear_budget() -> None:
    _budget.obj = None


def current_budget():
    """このスレッドの予算。別のスレッドに渡すときに使う(threading.local は新しいスレッドに引き継がれない)"""
    return getattr(_budget, "obj", None)


def budget_exhausted() -> bool:
    b = current_budget()
    return b is not None and b.left <= 0


def _spend(seconds: float) -> None:
    b = current_budget()
    if b is not None:
        b.spend(seconds)


# 予算から引く(ほかのモジュールから使う公開の名前)
spend = _spend

# このスレッドで、別プロセスを使わずにこの場で計算して(小さい式の簡約など)予算から引いた時間の合計。
# 呼び出し元が、この場の CPU 時間をまとめて予算から引くときに、同じ時間を2回数えないために使う
_inline = threading.local()


def inline_spent() -> float:
    return getattr(_inline, "spent", 0.0)


@contextmanager
def inherit_budget(budget):
    """別のスレッドで、呼び出し元と同じ予算を使う(使った時間は、呼び出し元の予算から引かれる)"""
    prev = current_budget()
    _budget.obj = budget
    try:
        yield
    finally:
        _budget.obj = prev


def _clip_to_budget(seconds: float) -> float:
    b = current_budget()
    if b is None:
        return seconds
    return min(seconds, b.left)


_IN_CHILD = False   # run_limited の別プロセスの中なら True

# 別プロセスの計算に使ってよいメモリ(MB)。親から引き継いだ分に、これだけ足したところで打ち切る
CHILD_MEMORY_MB = int(os.environ.get("NOTEVLM_CALC_MEMORY_MB", "512"))
# 別プロセスの計算を、note 全体(再評価・ノートの変換のすべての採点)で、同時にいくつまで動かすか。
# 採点ごとに数えると、採点の数 × CHILD_MEMORY_MB になり、note の mem_limit を超えうるため、全体で数える。
# 数え方はファイルロック(計算のプロセスが終われば、強制終了でも、OS が必ず外す)。
# メモリの合計の見積もりは、documents.py の EVAL_MEMORY_MB のところを参照
MAX_CALC_PROCESSES = int(os.environ.get("NOTEVLM_CALC_PROCESSES", "2"))
CALC_SLOT_WAIT_SECONDS = 60.0   # 枠が空くのを待つ最長の時間(秒)。採点全体の期限が先なら、そこまで
_CALC_LOCK_DIR = os.environ.get("NOTEVLM_LOCK_DIR") or tempfile.gettempdir()


def _take_calc_slot(until: float):
    """計算の枠を1つ取る(取れたら、そのファイルを開いたまま返す。プロセスが終われば外れる)。
    until(time.monotonic の時刻)までに取れなければ None"""
    import fcntl
    files = []
    try:
        for i in range(max(1, MAX_CALC_PROCESSES)):
            files.append(open(os.path.join(_CALC_LOCK_DIR, f"notevlm-calc-{i}.lock"), "a"))
    except OSError as exc:
        # ロックのファイルが作れない(読み取り専用など)。数えられないので、計算はしない(判定不能)
        logger.warning("計算の枠のファイルを開けません(%s): %s", _CALC_LOCK_DIR, exc)
        for f in files:
            f.close()
        return None
    while True:
        for f in files:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue
            for other in files:
                if other is not f:
                    other.close()
            return f
        if time.monotonic() >= until:
            for f in files:
                f.close()
            return None
        time.sleep(0.05)


def _limit_child_memory() -> None:
    """別プロセスで、使えるメモリ(アドレス空間)に上限を付ける。超えると MemoryError になり、計算は失敗する。
    (3×3 の文字の行列の累乗などで、数 GB を使い切って、コンテナごと落ちるのを防ぐ)
    fork した子は、親のアドレス空間を引き継いでいるので、今の大きさ + CHILD_MEMORY_MB を上限にする"""
    try:
        with open("/proc/self/statm") as f:
            pages = int(f.read().split()[0])
        current = pages * os.sysconf("SC_PAGE_SIZE")
        limit = current + CHILD_MEMORY_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except Exception:
        pass


def run_limited(fn, seconds: float, default=None):
    """fn() を別のプロセスで動かし、seconds 秒で終わらなければ、そのプロセスを強制終了して default を返す。
    fn が例外を出したときも default。

    スレッドは外から止められないため、「待つのをやめる」だけでは、時間切れのあとも CPU を使い続け、
    サーバー全体が遅くなる。ここでは、プロセスごと終わらせる。
    使うときの決まり:
      - 戻り値は、pickle できるもの(数・文字列・SymPy の式・辞書・リストなど)
      - fn の中で、DB やファイルに書き込まない(中断されても困らない、計算だけの処理にする)
    """
    if _IN_CHILD:
        # すでに別プロセスの中(その外側で、時間とメモリを区切ってある)。daemon のプロセスは子を作れないので、そのまま計算する
        try:
            return fn()
        except Exception:
            return default
    seconds = _clip_to_budget(seconds)
    if seconds <= 0:
        logger.warning("計算に使える時間(1回の採点あたり)を使い切ったため、計算をしません")
        return default
    left = time_left()
    wait = CALC_SLOT_WAIT_SECONDS if left is None else max(0.0, min(CALC_SLOT_WAIT_SECONDS, left))
    ctx = multiprocessing.get_context("fork")
    recv, send = ctx.Pipe(duplex=False)

    def target():
        global _IN_CHILD
        _IN_CHILD = True
        try:
            recv.close()
            # note 全体の計算の枠を取ってから計算する(取れなければ、何も送らずに終わる → 判定不能)。
            # 枠は、このプロセスが持つので、強制終了されても、OS が外す
            slot = _take_calc_slot(time.monotonic() + wait)
            if slot is None:
                return
            _limit_child_memory()
            send.send(("start", None))
            try:
                send.send(("ok", fn()))
            except BaseException as exc:                      # 計算の失敗・pickle できない戻り値など
                try:
                    send.send(("err", repr(exc)))
                except Exception:
                    pass
        finally:
            send.close()

    proc = ctx.Process(target=target, daemon=True)
    started = None
    try:
        proc.start()
        send.close()
        # 計算の枠が空くまで待つ(この時間は、計算の時間の合計には数えない)
        try:
            got = recv.poll(wait + 1.0) and recv.recv()[0] == "start"
        except Exception:
            got = False
        if not got:
            logger.warning("計算の枠(note 全体で %d)が空かなかったため、計算をしません", MAX_CALC_PROCESSES)
            return default
        started = time.monotonic()
        if not recv.poll(seconds):
            logger.warning("計算が %.1f 秒で終わらなかったため、強制終了しました", seconds)
            return default
        try:
            kind, value = recv.recv()
        except Exception:
            return default
        if kind != "ok":
            logger.info("別プロセスの計算が失敗しました: %s", value)
            return default
        return value
    finally:
        if proc.is_alive():
            proc.kill()
        proc.join(2)
        if started is not None:
            _spend(time.monotonic() - started)
        try:
            recv.close()
        except Exception:
            pass


SIMPLIFY_SECONDS = 5.0   # simplify に使ってよい最長の時間(秒)
SOLVE_SECONDS = 5.0      # solveset に使ってよい最長の時間(秒)
_SMALL_OPS = 20          # これ以下で、かつ展開しても小さい式だけ、その場で計算する
_SMALL_TERMS = 50        # 展開したときの項の数の見積もりが、これ以下なら小さい式
_SMALL_POWER = 6         # 指数の大きさが、これ以下なら小さい式(x**200 は、約分などで重くなる)
# その場で計算する(スレッドの中で、止められない)のは、ここまで小さい式だけ。ほかは別プロセスで、時間を区切る


def _terms(e, cap: float = 1e12) -> float:
    """展開したときの項の数の見積もり(多めに見積もる)。
    count_ops は (a+b+c+d+e+f+g+h)**40 のような式を「10」と数えるが、展開すると数千万項になる。"""
    try:
        if e.is_Atom:
            return 1
        if e.is_Add:
            return min(cap, sum(_terms(a, cap) for a in e.args))
        if e.is_Mul:
            p = 1.0
            for a in e.args:
                p *= _terms(a, cap)
                if p >= cap:
                    return cap
            return p
        if e.is_Pow:
            base, ex = e.args
            # 負の指数(1/(…)^n)や分数の指数も、展開・約分のときは、同じくらい大きくなる
            if ex.is_Rational and ex != 0:
                n, m = int(math.ceil(abs(float(ex)))), _terms(base, cap)
                if m <= 1:
                    return 1 if n <= _SMALL_POWER else n      # x**200 は1項でも、約分などで重い
                if n > 1000 or m > 1e4:
                    return cap
                return min(cap, math.comb(n + int(m) - 1, n))
            return _terms(base, cap)
        return max([_terms(a, cap) for a in e.args] or [1])
    except Exception:
        return cap


def _max_power(expr) -> float:
    """式の中の累乗の指数の大きさの最大(数の指数だけ。文字の指数は大きいとみなす)"""
    m = 0.0
    for p in expr.atoms(sp.Pow):
        ex = p.exp
        if ex.is_number:
            try:
                m = max(m, abs(float(ex)))
            except (TypeError, OverflowError, ValueError):
                return math.inf
        else:
            return math.inf
    return m


def is_heavy(expr) -> bool:
    """展開・簡約で時間がかかりそうか。そうなら、別プロセスで、時間を区切って計算する"""
    try:
        if isinstance(expr, sp.MatrixBase):
            return expr.rows * expr.cols > 4 or any(is_heavy(x) for x in expr)
        return (sp.count_ops(expr) > _SMALL_OPS or _terms(expr) > _SMALL_TERMS
                or _max_power(expr) > _SMALL_POWER)
    except Exception:
        return True


def simplify_limited(expr, seconds: float = SIMPLIFY_SECONDS):
    """sp.simplify を、時間の上限つきで行う。時間切れ・失敗のときは None。
    小さい式はそのまま計算し、重そうな式は別プロセスで計算して、時間切れなら強制終了する。"""
    if budget_exhausted():
        return None                     # 1回の採点で使える時間を使い切った(小さい式でも、もう計算しない)
    if not is_heavy(expr):
        started = time.monotonic()
        try:
            return sp.simplify(expr)
        except Exception:
            return None
        finally:
            elapsed = time.monotonic() - started
            _spend(elapsed)
            _inline.spent = inline_spent() + elapsed    # この場で計算した分(呼び出し元の二重計上を防ぐ)
    return run_limited(lambda: sp.simplify(expr), seconds, default=None)


def solveset_limited(f, symbol, domain=None, seconds: float = SOLVE_SECONDS):
    """sp.solveset を、時間の上限つきで行う(必ず別プロセス)。時間切れ・失敗のときは None。"""
    dom = domain if domain is not None else sp.S.Complexes
    return run_limited(lambda: sp.solveset(f, symbol, dom), seconds, default=None)


# ---------- 行列の計算(行列式・逆行列・成分の簡約)の、時間の上限つき版 ----------
_SMALL_MATRIX = 36       # 成分が数だけで、この数以下なら、その場で計算する(一瞬で終わる)


def _plain_numbers(M) -> bool:
    try:
        return M.rows * M.cols <= _SMALL_MATRIX and all(x.is_Number for x in M)
    except Exception:
        return False


def det_limited(M, seconds: float = SIMPLIFY_SECONDS, nsimplify: bool = False):
    """行列式。時間切れ・失敗のときは None。nsimplify=True なら、sp.nsimplify をかけた値"""
    def calc():
        d = M.det()
        return sp.nsimplify(d) if nsimplify else d
    if _plain_numbers(M):
        try:
            return calc()
        except Exception:
            return None
    return run_limited(calc, seconds, default=None)


def inv_limited(M, seconds: float = SIMPLIFY_SECONDS):
    """逆行列。時間切れ・失敗のときは None"""
    if _plain_numbers(M):
        try:
            return M.inv()
        except Exception:
            return None
    return run_limited(lambda: M.inv(), seconds, default=None)


def matrix_simplify_limited(M, seconds: float = SIMPLIFY_SECONDS):
    """行列の成分を、それぞれ sp.simplify する。時間切れ・失敗のときは None"""
    if _plain_numbers(M):
        try:
            return M.applyfunc(sp.simplify)
        except Exception:
            return None
    return run_limited(lambda: M.applyfunc(sp.simplify), seconds, default=None)