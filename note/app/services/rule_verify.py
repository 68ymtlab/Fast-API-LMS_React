"""ルールと計算による採点(AIを使わない部分)。
 - 問題単位: 微分 / 行列 / 偶関数・奇関数
 - ステップ単位: 前の式と次の式が同じ値か
決められないものは is_correct=None(判定不能) で返し、呼び出し側がAIに回すか「判定不能」と表示する。"""
from __future__ import annotations
import logging
import re
import threading
import time
import sympy as sp
from .claim_verify import verify_claim
from . import integral_check as ic
from .safe_expr import det_limited, inv_limited, matrix_simplify_limited, simplify_limited
from .safe_expr import budget_exhausted, current_budget, inline_spent, spend
from .math_check import (latex_to_expr, same_value, check_matrix, check_parity,
                         matrix_definitions, eval_matrix_expr, bare_matrix, last_number,
                         vector_definitions, eval_vector_expr, eval_step_value, last_vector,
                         split_top, eval_matrix_step, matrix_expected,
                         check_matrix_multi, matrix_multi_reference, matrix_targets,
                         check_matrix_targets)

# 正規表現は、量指定子(\s* と .+? など)が同じ文字を取り合わない形にする。取り合う形だと、空白の多い行で
# 入力の長さの2乗・3乗の時間がかかり、照合中は GIL を離さないので、ほかの処理(health など)も止まる。
# 「(.+?)\s*\$」は「([^$\s](?:[^$]*[^$\s])?)\s*\$」(空白で始まらず、空白で終わらない、$ を含まない)と同じ意味
_DEF = re.compile(r"\$\s*[A-Za-z]\w*(?:\(([A-Za-z])\))?\s*=\s*([^$\s](?:[^$]*[^$\s])?)\s*\$")
_DET = re.compile(r"^\s*(?:(?:[（(]\d*[）)]?|\d+[）)]?|[）)])\s*)?\$\s*\|\s*([A-Z0-9+\-*()](?:[A-Z0-9+\-*() ]*[A-Z0-9+\-*()])?)\s*\|\s*\$\s*(?:を求め.*)?$")
# 行の途中にある「$|B|$ を求めよ」(「Bのとき $|B|$ を求めよ。」など)。「|X|」が1つだけの行に限る
_DET_INLINE = re.compile(r"\$\s*\|\s*([A-Z0-9+\-*()](?:[A-Z0-9+\-*() ]*[A-Z0-9+\-*()])?)\s*\|\s*\$\s*(?:の値)?を(?:求め|計算)")
_INV = re.compile(r"([A-Z])\s*\^\s*\{\s*-1\s*\}")
_INV2 = re.compile(r"\$?\s*([A-Z])\s*(?:\$\s*)?の逆行列")
# 逆行列の問題(厳しめの形だけ。「A^{-1}B」「ABの逆行列」「A^2の逆行列」は拾わない)
_INV_POW = re.compile(r"^\s*(?:\$\s*)?([A-Z])\s*\^\s*\{\s*-1\s*\}\s*(?:\$\s*)?(?:の値)?を(?:求め|計算)")
_INV_OF = re.compile(r"(?<![A-Za-z)\}\^\]])\$?\s*([A-Z])\s*(?:\$\s*)?の逆行列")
_INV_DEF = re.compile(r"\$?\s*([A-Z])\s*=\s*\\begin\{pmatrix\}.*?\\end\{pmatrix\}\s*(?:\$\s*)?の逆行列", re.S)
_LABEL = re.compile(r"^\s*(?:[\(（]\s*\d+\s*[\)）]|問\s*\d+|\d+\s*[\.．])\s*")
_FUNC = re.compile(r"\$\s*[A-Za-z]\w*\(([A-Za-z])\)\s*=\s*([^$\s](?:[^$]*[^$\s])?)\s*\$")

# 計時ログ(grep TIMING)。ハンドラは qwen_client 側で設定済み(未設定なら何も出さない)
_tlog = logging.getLogger("notevlm.timing")


def _log_rule(stage: str, started: float, **fields) -> None:
    extra = " ".join(f"{k}={v}" for k, v in fields.items())
    _tlog.info("[TIMING] stage=%s thread=%s seconds=%.2f %s",
               stage, threading.current_thread().name, time.monotonic() - started, extra)


def _last_line(t): return t.strip().split("\n")[-1]


def _inverse_name(q: str, last: str):
    """最後の行が「Xの逆行列を求めよ」「X^{-1} を求めよ」の形なら X。違う形・複数の行列の式なら None"""
    defs = matrix_definitions(q)
    body = _LABEL.sub("", last.strip())
    m = _INV_POW.match(body)
    if m:
        name = m.group(1)
    else:
        m = _INV_DEF.search(last)
        if m and last.count("\\begin{pmatrix}") == 1:
            name = m.group(1)
        else:
            m = _INV_OF.search(body)
            if not m: return None
            before = re.sub(r"[$\s]+$", "", body[:m.start()])
            if re.search(r"[+\-*/×·(=^]$|\\(?:cdot|times)$", before): return None
            name = m.group(1)
    if name not in defs or not defs[name].is_square:
        return None
    d = det_limited(defs[name])
    if d is None or d == 0:                       # 時間切れ(None)も、逆行列が無い扱いにして、判定しない
        return None
    return name

def _rhs(text: str) -> str:
    s = text.strip().strip("$").strip()
    return s.split("=")[-1] if "=" in s else s

def _res(idx, ok, comment, method="rule", complete=True):
    return {"question_index": idx, "is_complete": complete, "is_correct": ok,
            "comment": comment, "verification_method": method if ok is not None else "undecided"}

# ---------- 問題の「仕様」(申込書) と 判定器カタログ ----------
# 仕様: {"task": 種類, ...その種類に必要な欄}
# 仕様を作る方法は何でもよい(今は文言のルール。将来は AI が書いた仕様も同じ形で受け取る)。
# 判定するのは JUDGES の中の関数だけ。○×は必ず計算で決める。

def spec_from_rules(question_text: str) -> dict | None:
    """今までの文言・形のルールで、問題の仕様を作る。作れなければ None。"""
    q = question_text
    last = _last_line(q)
    vd = vector_definitions(q)
    if vd:
        expr = _vector_expr_from_line(last)
        if expr and eval_vector_expr(expr, vd) is not None:
            return {"task": "vector_expr", "expr": expr, "question": q}
    # 積分を求める問題(「\\int … dx を求めよ」「\\int_a^b … dx を計算せよ」)
    if "\\int" in last and re.search(r"求め|計算", last) and ic.parse_problem(q) is not None:
        return {"task": "integrate", "question": q}
    # 行列式を求める問題は、「行列の計算」より先に見分ける(行列の計算の判定器は行列式を判定できないため)
    if "\\begin{pmatrix}" in q and last.count("|") == 2:
        m = _DET_INLINE.search(last)
        if m:
            return {"task": "determinant", "expr": m.group(1), "question": q}
    if "\\begin{pmatrix}" in q:
        name = _inverse_name(q, last)
        if name:
            return {"task": "inverse", "name": name, "question": q}
    if "\\begin{pmatrix}" in q and "求め" in last:
        # 求めるもの(AB、A+B など)をルールで読めたら添える。LLM の仕様書と、求めるものまで突き合わせる
        targets = matrix_targets(q, matrix_definitions(q), min_parts=1)
        return {"task": "matrix_expr", "question": q, "targets": targets} if targets else {"task": "matrix_expr", "question": q}
    if "偶関数" in q and "奇関数" in q:
        m = _FUNC.search(last)
        if m:
            return {"task": "parity", "func": m.group(2), "var": m.group(1)}
        return None
    if "微分せよ" in last:
        m = _DEF.search(last)
        if m:
            return {"task": "differentiate", "expr": m.group(2), "var": m.group(1) or "x"}
    # 行列の定義が問題文(共通の指示を含む)にあるときの、行列式・逆行列
    if "\\begin{pmatrix}" in q:
        m = _DET.search(last)
        if m:
            return {"task": "determinant", "expr": m.group(1), "question": q}
        m = _INV.search(last) or _INV2.search(last)
        if m:
            return {"task": "inverse", "name": m.group(1), "question": q}
    return None


def _vector_expr_from_line(line: str):
    """「(1) $a + b$ を求めよ。」「(2) a - b を求めよ」から式(a + b)を取り出す。無ければ None"""
    for kw in ("を求め", "を計算", "の値を求め"):
        if kw in line:
            head = line.split(kw)[0]
            break
    else:
        return None
    chunks = re.findall(r"\$([^$]+)\$", head)
    if chunks:
        return chunks[-1].strip()
    e = re.sub(r"^\s*[（(]?\d+[）)]?\s*", "", head)
    e = re.split(r"のとき|とき", e)[-1].strip()
    return e or None


def _judge_vector_expr(spec, steps):
    defs = vector_definitions(spec["question"])
    r = eval_vector_expr(spec["expr"], defs)
    if r is None or not steps:
        return None, None, True
    kind, val = r
    if kind == "num":
        ans = last_number(steps)
        if ans is None:
            return None, None, True
        ok = same_value(val, ans)
        if ok is None:
            return None, None, True
        return ok, (None if ok else "答えの値が正しくありません。計算を見直してみましょう。"), True
    lv = last_vector(steps)
    if lv is None:
        return None, None, True
    ans, simple = lv
    if ans.shape != val.shape:
        return False, "答えのベクトルの成分の数が合いません。", True
    res = [same_value(x, y) for x, y in zip(ans, val)]
    bad = [i + 1 for i, x in enumerate(res) if x is False]
    if bad:
        return False, "第" + "・".join(map(str, bad)) + "成分が正しくありません。計算を見直してみましょう。", True
    if any(x is None for x in res) or not simple:
        return None, None, True          # 計算が残っている / 読めない → 判定不能
    return True, None, True


def _judge_matrix_expr(spec, steps):
    # 求めるもの(targets)が仕様書にあれば、それを1つずつ確かめる(ルールと LLM が一致したもの、
    # またはルールが読めず LLM だけが読めたもの)。無ければ、問題文から読める範囲で確かめる
    if spec.get("targets"):
        multi = check_matrix_targets(spec["question"], steps, spec["targets"])
    else:
        # 「積 AB と BA を求めよ」のように、求めるものが複数ある問題は、1つずつ確かめる
        multi = check_matrix_multi(spec["question"], steps)
    if multi is not None:
        r, names = multi
        if r == "正":
            return True, None, True
        if r == "誤":
            return False, f"{'・'.join(names)} の計算結果が正しくありません。行列の計算をもう一度確認してみましょう。", True
        return None, None, True                  # 読めない答え・想定外の書き方は、判定不能(AI へ)
    r = check_matrix("", spec["question"], steps)
    if r == "判定不能":
        return None, None, True
    return r == "正", (None if r == "正" else "計算結果が正しくありません。行列の計算をもう一度確認してみましょう。"), True


def _judge_parity(spec, steps):
    joined = " ".join(steps)
    has_domain = any(k in joined for k in ("定義域", "\\le", "≦", "≤", "<", "R"))
    r = check_parity(spec["func"], spec["var"], joined, "x" if has_domain else None)
    if r == "判定不能":
        return None, None, True
    if r == "正":
        return True, None, True
    if r == "一部正":
        return False, "偶奇の判定は合っていますが、定義域が書かれていません。", False
    return False, "偶関数・奇関数の判定が正しくありません。f(-x) を計算して確かめてみましょう。", True


def _judge_differentiate(spec, steps):
    if not steps:
        return None, None, True
    var = sp.Symbol(spec["var"])
    f = latex_to_expr(spec["expr"])
    ans = latex_to_expr(_rhs(steps[-1]))
    if f is None or ans is None:
        return None, None, True
    r = same_value(ans, sp.diff(f, var))
    if r is None:
        return None, None, True
    return r, (None if r else "最終答えが正しくありません。微分の公式の適用を見直してみましょう。"), True


def _judge_determinant(spec, steps):
    defs = matrix_definitions(spec["question"])
    M = eval_matrix_expr(spec["expr"], defs)
    ans = last_number(steps)
    if M is None or not M.is_square or ans is None:
        return None, None, True
    d = det_limited(M, nsimplify=True)
    ok = None if d is None else same_value(d, ans)
    if ok is None:
        return None, None, True
    return ok, (None if ok else "行列式の値が正しくありません。計算を見直してみましょう。"), True


_PM_ONLY = re.compile(r"\\begin\{pmatrix\}.*?\\end\{pmatrix\}", re.S)


def _matrix_with_coeff(text: str):
    """行の最後の「=」の右側が「行列」または「数の係数 × 行列」ならその行列。それ以外は None"""
    rhs = text.strip().strip("$").strip().split("=")[-1].strip().strip("$").strip()
    ms = list(_PM_ONLY.finditer(rhs))
    if len(ms) != 1 or rhs[ms[0].end():].strip():
        return None
    M = bare_matrix(ms[0].group(0))
    if M is None:
        return None
    head = rhs[:ms[0].start()].strip()
    if not head:
        return M
    c = latex_to_expr(head)
    if c is None or c.free_symbols:
        return None
    return c * M


def _judge_inverse(spec, steps):
    defs = matrix_definitions(spec["question"])
    A = defs.get(spec["name"])
    if A is None or not A.is_square or not steps:
        return None, None, True
    dA = det_limited(A)
    if dA is None or dA == 0:
        return None, None, True
    ans = _matrix_with_coeff(steps[-1])   # 「行列そのもの」か「数×行列」のときだけ判定する
    if ans is None:
        return None, None, True
    if ans.shape != A.shape:
        return False, "逆行列の大きさが元の行列と合いません。", True
    diff = matrix_simplify_limited(A * ans - sp.eye(A.rows))
    if diff is None:
        return None, None, True                   # 時間切れは判定不能
    ok = bool(diff.is_zero_matrix)
    return ok, (None if ok else f"逆行列が正しくありません。{spec['name']} と掛けて単位行列になるか確かめてみましょう。"), True


# 判定器カタログ: 種類 → 判定関数。戻り値は (正誤 True/False/None, コメント, 完結しているか)
JUDGES = {
    "vector_expr": _judge_vector_expr,
    "matrix_expr": _judge_matrix_expr,
    "parity": _judge_parity,
    "differentiate": _judge_differentiate,
    "determinant": _judge_determinant,
    "inverse": _judge_inverse,
    "integrate": lambda spec, steps: ic.judge_integral(spec, steps),
}


def reference_answer(spec: dict, steps: list[str]) -> str | None:
    """×のときのヒント作りのために、計算で出した「正しい答え」を文字列で返す。出せない種類は None。
    (この値は、AIが学生の答えとの違いを見つけるための手がかり。学生には見せない)"""
    try:
        task = (spec or {}).get("task")
        if task == "integrate":
            return ic.reference_for_hint(spec, steps)
        if task == "vector_expr":
            r = eval_vector_expr(spec["expr"], vector_definitions(spec["question"]))
            return None if r is None else sp.latex(r[1])
        if task == "matrix_expr":
            multi = matrix_multi_reference(spec["question"], spec.get("targets"))
            if multi is not None:
                return multi
            M = matrix_expected(spec["question"], matrix_definitions(spec["question"]))
            return None if M is None else sp.latex(M)
        if task == "differentiate":
            f = latex_to_expr(spec["expr"])
            if f is None:
                return None
            d = simplify_limited(sp.diff(f, sp.Symbol(spec["var"])))
            return None if d is None else sp.latex(d)
        if task == "determinant":
            M = eval_matrix_expr(spec["expr"], matrix_definitions(spec["question"]))
            if M is None or not M.is_square:
                return None
            d = det_limited(M, nsimplify=True)
            return None if d is None else sp.latex(d)
        if task == "inverse":
            A = matrix_definitions(spec["question"]).get(spec["name"])
            if A is None or not A.is_square:
                return None
            d = det_limited(A)
            if d is None or d == 0:
                return None
            inv = inv_limited(A)
            return None if inv is None else sp.latex(inv)
    except Exception:
        return None
    return None


def judge_spec(question_index: int, spec: dict, steps: list[str]) -> dict | None:
    """仕様と学生の解答から評価辞書を作る。種類がカタログに無ければ None(=AIへ)。"""
    fn = JUDGES.get((spec or {}).get("task"))
    if fn is None:
        return None
    ok, comment, complete = fn(spec, steps)
    if ok is None:
        return None
    ev = _res(question_index, ok, comment, complete=complete)
    ev["task"] = spec["task"]
    ev["_spec"] = spec   # ×のときのヒント作りに使う内部の欄(evaluate_blocks が取り除く)
    if spec["task"] == "parity" and complete is False:
        ev["last_step_correct"] = True  # 偶奇を答えた行自体は正しい
    if spec["task"] == "matrix_expr" and (len(spec.get("targets") or []) >= 2
                                          or matrix_targets(spec["question"], matrix_definitions(spec["question"]))):
        # 答えが複数ある問題は、最後の行の印を問題の判定で書き換えない
        # (AB が誤りで BA が正しいとき、正しい BA の行に × が付かないように。行ごとの ○× はそのまま使う)
        ev["last_step_correct"] = None
    return ev


def verify_problem(pg: dict) -> dict | None:
    """決められたら評価辞書、対象外なら None(=AI評価へ)。"""
    t0 = time.monotonic()
    spec = spec_from_rules(pg["question_text"])
    if spec is None:
        _log_rule("rule:problem", t0, task="none", decided=False)
        return None
    ev = judge_spec(pg["question_index"], spec, pg["solution_steps"])
    _log_rule("rule:problem", t0, task=spec.get("task"), decided=ev is not None)
    return ev


def _same_val(va, vb):
    """("vec", Matrix) / ("num", 値) どうしを比べる。True/False/None"""
    if va[0] != vb[0]:
        return None
    if va[0] == "num":
        return same_value(va[1], vb[1])
    if va[1].shape != vb[1].shape:
        return False
    res = [same_value(x, y) for x, y in zip(va[1], vb[1])]
    if any(x is False for x in res):
        return False
    return True if all(x is True for x in res) else None


def _matrix_compare(a: str, b: str, mdefs: dict | None):
    """行列式 |A|・逆行列 A^{-1}・行列の書き込みを含む2つの式を、問題文の行列の定義から計算して比べる"""
    if not mdefs and "\\begin" not in a + b:
        return None
    ma, mb = eval_matrix_step(a, mdefs or {}), eval_matrix_step(b, mdefs or {})
    if ma is None or mb is None:
        return None
    return _same_val(ma, mb)


_MAT_NAME = re.compile(r"(?<![A-Za-z\\])([A-Z])(?![a-z])")


def _has_matrix_name(text: str, mdefs: dict | None) -> bool:
    """問題文で定義された行列の名前(A, B など)を含むか"""
    if not mdefs:
        return False
    t = re.sub(r"\\(?:begin|end)\{[A-Za-z*]+\}", " ", text)
    return any(m.group(1) in mdefs for m in _MAT_NAME.finditer(t))


def _same_step(a_text: str, b_text: str, defs: dict, mdefs: dict | None = None):
    """2つの式が同じ値か。ベクトル・数は値で、文字を含む式は今までどおり式として比べる。
    行列の名前を含む式は、行列としてだけ比べる(「B·A」と「A·B」を、入れ替えてよい文字の積として読まないため)"""
    if budget_exhausted():
        return None
    # 行列の名前を含む式は、数として計算する前に、行列としてだけ比べる(A^{-1}A を 1、AB-BA を 0 にしない)
    if _has_matrix_name(a_text, mdefs) or _has_matrix_name(b_text, mdefs):
        return _matrix_compare(a_text, b_text, mdefs)
    va, vb = eval_step_value(a_text, defs), eval_step_value(b_text, defs)
    if va is not None and vb is not None:
        return _same_val(va, vb)
    ea, eb = latex_to_expr(a_text), latex_to_expr(b_text)
    r = same_value(eb, ea)
    if r is None:
        r = _matrix_compare(a_text, b_text, mdefs)
    return r


# 「=」ではない関係(不等号・≠・:= など)を含む行は、「=」で区切って比べない
_NOT_EQ = re.compile(r"\\(?:neq?|leq?|geq?)(?![A-Za-z])|[≠≦≧≤≥]|<=|>=|:=|==")


def _compare(a: str, b: str, defs: dict, mdefs: dict | None = None):
    """2つの部分が同じ値か。両側とも読めて、含む文字が同じものだけ比べる(名前と値は比べない)。
    問題文に行列の定義があれば、|A| や A^{-1} も行列の値として比べる。
    採点の計算時間の予算を使い切っていたら、比べずに判定不能(None)。
    式や行列の読み取り(この場で行う分)にかかった時間も、予算から引く
    (行列を何十個も並べた行で、予算を使い切っても読み取りだけが続き、採点が長引くのを防ぐ)。
    この場の分は、このスレッドの CPU 時間(time.thread_time)で数える。計算の枠の空きを待つ時間と、
    別プロセスの計算の時間は入らない(run_limited が引く)。比べている間に、この場の簡約(simplify_limited)が
    すでに予算から引いた分は差し引く(同じ時間を2回数えない)"""
    if budget_exhausted():
        return None
    budget = current_budget()
    c0 = time.thread_time()
    s0 = inline_spent()
    try:
        return _compare_impl(a, b, defs, mdefs)
    finally:
        if budget is not None:
            spend(max(0.0, (time.thread_time() - c0) - (inline_spent() - s0)))


def _compare_impl(a: str, b: str, defs: dict, mdefs: dict | None = None):
    # 行列の名前を含む式は、数として計算する前に、行列としてだけ比べる(読めなければ判定不能)
    if _has_matrix_name(a, mdefs) or _has_matrix_name(b, mdefs):
        return _matrix_compare(a, b, mdefs)
    va, vb = eval_step_value(a, defs), eval_step_value(b, defs)
    if va is not None and vb is not None:
        return _same_val(va, vb)
    ea, eb = latex_to_expr(a), latex_to_expr(b)
    if ea is None or eb is None or ea.free_symbols != eb.free_symbols:
        return _matrix_compare(a, b, mdefs)
    return same_value(ea, eb)


def chain_results(text: str, defs: dict | None = None, prev_last: str | None = None, mdefs: dict | None = None) -> list[dict]:
    """1行の中の「a = b = c = d」を、「=」ごとに分けて、隣どうしを比べる。
    「=」で始まる行は、直前の行の最後の式(prev_last)と最初の部分を比べる。
    戻り値: [{"eq": 何番目の「=」か, "lhs": 左側, "rhs": 右側, "is_correct": True/False/None}, ...]"""
    defs = defs or {}
    s = text.strip().strip("$").strip()
    if _NOT_EQ.search(s):
        return []
    segs = split_top(s, seps="=")
    if len(segs) < 2:
        return []
    out = []
    lead = not segs[0].strip()
    if lead:
        if prev_last is not None and segs[1].strip():
            out.append({"eq": 1, "lhs": prev_last, "rhs": segs[1].strip(), "is_correct": _compare(prev_last, segs[1].strip(), defs, mdefs)})
        start = 1
    else:
        start = 0
    for i in range(start, len(segs) - 1):
        a, b = segs[i].strip(), segs[i + 1].strip()
        if not a or not b:
            continue
        out.append({"eq": i + 1, "lhs": a, "rhs": b, "is_correct": _compare(a, b, defs, mdefs)})
    return out


def _chain(text: str, defs: dict | None = None):
    """行内の連鎖をまとめた結果: 1つでも食い違えば False、食い違いが無く1つでも一致すれば True、決められなければ None"""
    res = [x["is_correct"] for x in chain_results(text, defs) if x["is_correct"] is not None]
    if not res:
        return None
    return all(res)


def _rhs_top(text: str) -> str:
    """最後の「=」(括弧の外)の右側"""
    s = text.strip().strip("$").strip()
    parts = split_top(s, seps="=")
    return parts[-1] if len(parts) > 1 else s


def attribute_errors(chain: list[dict], defs: dict | None = None, mdefs: dict | None = None) -> list:
    """「=」ごとの結果から、「どの行で誤りが生じたか」だけを ×(False) にした判定を返す。
    ・隣どうしが食い違った「=」は ×。ただし、その1つ前の「=」も食い違っていて、
      この行の式が「誤りが生じる前の値」に戻っているなら ○(誤りは前の行にある)。
    ・誤った値をそのまま引き継いだ行(隣と一致する行)は、もともと ○。
    ・読めない部分(None)は None のまま。"""
    defs = defs or {}
    exprs = []                                # e_0, e_1, ... (行内の式を左から並べたもの)
    contiguous = True
    for j, x in enumerate(chain):
        if j == 0:
            exprs.append(x["lhs"])
        elif chain[j - 1]["rhs"] != x["lhs"]:
            contiguous = False
        exprs.append(x["rhs"])
    out = []
    for j, x in enumerate(chain):
        v = x["is_correct"]
        if v is False and contiguous and j >= 1 and chain[j - 1]["is_correct"] is False:
            back = _compare(exprs[j + 1], exprs[j - 1], defs, mdefs)    # この行の式 と 誤りの前の式
            if back is True:
                v = True
        out.append(v)
    return out


def _rows_for_display(chain: list[dict], lead: bool, verdicts: list | None = None) -> list[dict]:
    """画面で1行ずつ表示するための行。最初の「=」は「左 = 右」、それ以降は「= 右」の形にする。"""
    rows = []
    verdicts = verdicts if verdicts is not None else [x["is_correct"] for x in chain]
    for x, v in zip(chain, verdicts):
        if x["eq"] == 1 and not lead:
            latex = f"{x['lhs']} = {x['rhs']}"
        else:
            latex = f"= {x['rhs']}"
        if v is False:
            c = ("直前の行の式と、値が一致しません。計算を確認してみましょう。" if (lead and x["eq"] == 1)
                 else "この「=」の前後で、値が一致しません。計算を確認してみましょう。")
        else:
            c = None
        rows.append({"latex": latex, "is_correct": v, "comment": c})
    return rows


# ---------- 行の種類(連鎖 / 主張 / 文章) ----------
# 連鎖: 直前の行と同じ値になる計算の流れ(=で始まる行、左辺が同じ行など)。直前の行と比べる。
# 主張: 結論・場合分け・列挙(x=2、λ=3 のとき…、よって …)。直前の行とは比べず、問題に当てはめて確かめる。
# 文章: 式の関係のない説明(「第1列で展開する」)。○×を付けない。
_CONCLUSION = re.compile(r"よって|ゆえに|したがって|従って|∴|\\therefore|答")
_CASE = re.compile(r"のとき|ならば|場合|とおく|とする|代入")
_JA = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_CONST_RHS = re.compile(r"^(?:[\d.,，/\-+(){}]|\\(?:d?frac|sqrt|pi))*$")   # 文字を含まない右辺(数・分数・数の並び)
_ARITH_RHS = re.compile(r"^(?:[\d.()+\-*/^{}]|\\(?:cdot|times|d?frac|sqrt|pi))+$")   # 数だけの計算式(1+2+3 など)


def _norm_expr(s: str) -> str:
    return re.sub(r"[\s$]", "", s)


def _is_text_line(t: str) -> bool:
    """式の関係のない説明の行(「第1列で展開する」)。直前の行の候補から外す"""
    s = t.strip().strip("$").strip()
    return (len(split_top(s, seps="=")) < 2 and not s.startswith("=") and not _NOT_EQ.search(s)
            and not _CONCLUSION.search(s) and bool(_JA.search(s)))


def classify_step(text: str, prev_steps: list[str] | None) -> str:
    """"chain" / "claim" / "text"。迷うものは chain(今までどおり)にする。"""
    s = text.strip().strip("$").strip()
    prev_steps = [t for t in (prev_steps or []) if not _is_text_line(t)]
    if s.startswith("=") or _NOT_EQ.search(s):
        return "chain"
    segs = split_top(s, seps="=")
    if len(segs) < 2:                      # 「=」がない行
        if _CONCLUSION.search(s):
            return "claim"
        return "text" if _JA.search(s) else "chain"
    if _CONCLUSION.search(s) or _CASE.search(s):
        return "claim"
    if not prev_steps:
        return "chain"
    lhs, rhs = _norm_expr(segs[0]), _norm_expr(segs[-1])
    prev = prev_steps[-1].strip().strip("$").strip()
    prev_segs = split_top(prev, seps="=")
    prev_lhs = _norm_expr(prev_segs[0]) if len(prev_segs) > 1 else ""
    prev_rhs = _norm_expr(_rhs_top(prev))
    # 左辺が文字1つで右辺が定数: 解・値の主張(x=2 のあとの x=-2 は、言い直しではなく、別の主張)
    if re.fullmatch(r"[A-Za-z]|\\[A-Za-z]+|[α-ωΑ-Ω]", lhs) and _CONST_RHS.match(rhs):
        # ただし、直前の行が「同じ文字 = 計算式」(S=1+2+3)なら、その結果の言い直し(S=6)なので、連鎖
        if lhs == prev_lhs and _ARITH_RHS.match(prev_rhs) and re.search(r"[+\-*/^]|\\(?:cdot|times|d?frac|sqrt)", prev_rhs.lstrip("-")):
            return "chain"
        return "claim"
    if lhs == prev_lhs or lhs == prev_rhs or rhs == prev_rhs:
        return "chain"
    return "claim"


def _value_only(text: str, defs: dict, mdefs: dict | None) -> bool:
    """式に、定義された行列・ベクトルの名前のほかに、文字(変数)が無いか"""
    t = re.sub(r"\\(?:begin|end)\{[A-Za-z*]+\}", " ", text)
    t = re.sub(r"\\[A-Za-z]+", " ", t)
    names = set(mdefs or {}) | set(defs or {})
    t = re.sub(r"[A-Za-z]+", lambda m: "" if m.group(0) in names or all(c in names for c in m.group(0)) else m.group(0), t)
    return re.search(r"[A-Za-z]", t) is None


def _claim_or_text_eval(p: dict, kind: str, defs: dict, mdefs: dict | None) -> dict:
    prev = [t for t in (p.get("previous_steps") or []) if not _is_text_line(t)]
    base = {"block_index": p["block_index"], "step_kind": kind}
    if kind == "text":
        return {**base, "is_correct": None, "verification_method": "n/a", "comment": None}
    r = None
    if prev and _same_step(_rhs_top(prev[-1]), _rhs_top(p["text"]), defs, mdefs) is True:
        r = True   # 直前の行と同じ値なら、言い直しとして ○(食い違っても、×にはしない)
    if r is None:
        r = verify_claim(p["text"], p.get("question_text") or "", prev)
    comment = {True: None, False: "この主張は、問題に当てはめると成り立ちません。確かめてみましょう。", None: None}[r]
    ev = {**base, "is_correct": r, "verification_method": "rule" if r is not None else "undecided",
          "comment": comment}
    if r is None:
        # 「BA = (B)(A) = (展開式)」のように、新しい式の書き出しでも、その行の「=」の前後だけで値の流れを
        # 確かめられる行は、直前の行とは比べずに、行の中だけで判定する(「=」ごとの行にも分ける)
        try:
            text = p["text"].strip().strip("$").strip()
            # 値が決まる式(数だけの式と、問題文で定義された行列・ベクトルの名前)だけを対象にする。
            # 文字を含む式は、問題の条件(「x^2 = x+1 のとき」など)を使った変形かもしれないので、比べない
            if not _value_only(text, defs, mdefs):
                return ev
            chain = chain_results(text, defs, None, mdefs)
            if len(chain) >= 2 and all(x["is_correct"] is not None for x in chain):
                r = all(x["is_correct"] for x in chain)
                ev["is_correct"] = r
                ev["verification_method"] = "rule"
                if r:
                    ev["comment"] = None
                else:
                    bad = next(x for x in chain if x["is_correct"] is False)
                    ev["comment"] = f"この行の{bad['eq']}つ目の「=」の前後で、値が一致しません。計算を確認してみましょう。"
                ev["parts"] = chain
                lead = not split_top(text, seps="=")[0].strip()
                ev["rows"] = _rows_for_display(chain, lead, attribute_errors(chain, defs, mdefs))
        except Exception as exc:   # 行の中で確かめられなければ、判定不能のまま(採点全体は止めない)
            logging.getLogger(__name__).debug("主張の行の中の計算を確かめられませんでした: %s", exc)
    return ev


_PLUS_C_END = re.compile(r"\+\s*C\s*$")


def _integral_step_eval(p: dict, text: str, prev: list[str]) -> dict | None:
    """積分の問題の中の、積分を含む行・[F]_a^b の行・+C の行を、微分や数値計算で確かめる。
    対象外の行は None(今までの処理へ)。対象の行で確かめられなかったものは、AIに回さず判定不能(灰色)にする。"""
    qtext = p.get("question_text") or ""
    if "\\int" not in qtext or _is_text_line(text):
        return None
    s = text.strip().strip("$").strip()
    prev_marked = bool(prev) and ic.has_integral_markup(prev[-1])
    if not (ic.has_integral_markup(text) or prev_marked or _PLUS_C_END.search(s)):
        return None
    try:
        results = [ic.check_line(text, _rhs_top(prev[-1]) if prev else None)]
        pi = ic.parse_problem(qtext)
        last_seg = _rhs_top(s)
        if (pi is not None and pi["lower"] is None and _PLUS_C_END.search(last_seg.strip())
                and not ic.has_integral_markup(last_seg)):
            # 「…+ C」で終わる行は、微分すると問題の被積分関数に戻るはず
            f, D = ic.to_expr(pi["body"]), ic.derivative_of(last_seg, pi["var"])
            if f is not None and D is not None:
                results.append(ic._decide(D, f))
        r = False if any(x is False for x in results) else (True if any(x is True for x in results) else None)
    except Exception:
        r = None
    base = {"block_index": p["block_index"]}
    if r is None:
        return {**base, "step_kind": "claim", "is_correct": None, "verification_method": "undecided", "comment": None}
    comment = None if r else "この行の積分(または式の値)が、前後の式と一致しません。微分して確かめるなどして、見直してみましょう。"
    if r:
        comment = "計算が合っています。"
    ev = {**base, "step_kind": "chain", "is_correct": r, "verification_method": "rule", "comment": comment}
    if r is False:
        facts: list[str] = []
        pair = ic.first_mismatch(text, _rhs_top(prev[-1]) if prev else None)
        if pair is not None:
            facts = ic.describe_mismatch(*pair)
        elif _PLUS_C_END.search(s):
            facts = ["この行の答え(+C の式)を微分しても、問題の被積分関数に戻らない"]
        ev["_hint_ctx"] = _hint_ctx(p, text, prev, pair, facts)
    return ev


def _hint_ctx(p: dict, text: str, prev: list[str], pair, facts: list[str]) -> dict:
    """×の行のコメントをAIに書かせるための材料(内部の欄 _hint_ctx。documents.py が取り除く)"""
    return {"question": p.get("question_text") or "", "prev": prev[-1] if prev else "", "line": text,
            "pair": list(pair) if pair else None, "facts": facts}


def _verify_steps_impl(paired_solutions: list[dict]) -> list[dict]:
    """各ステップを、直前の式と比べる。あわせて1行内の「a = b = c」を「=」ごとに確かめる。
    どちらか一方でも食い違えば ×、食い違いが無く1つでも一致が確かめられれば ○、それ以外は判定不能(None)。
    1行に「=」が2つ以上あるときは、「=」ごとの結果を parts に入れ、×ならコメントで何番目の「=」かを示す。
    問題文にベクトルの定義(a = (1,2,3))があれば、名前つきの式も値として比べる。"""
    out = []
    for p in paired_solutions:
        # 直前の行は、説明の文章を除いた、式の行だけを使う
        prev = [t for t in (p.get("previous_steps") or []) if not _is_text_line(t)]
        defs = vector_definitions(p.get("question_text") or "")
        mdefs = matrix_definitions(p.get("question_text") or "")
        text = p["text"]
        if budget_exhausted():
            # 予算を使い切ったあとは、比べられる部分だけで ○ にしないよう、判定不能にする(説明の文章はそのまま)
            kind = classify_step(text, prev)
            out.append({"block_index": p["block_index"], "is_correct": None,
                        "verification_method": "n/a" if kind == "text" else "undecided",
                        "comment": None, "step_kind": kind})
            continue
        iv = _integral_step_eval(p, text, prev)
        if iv is not None:
            out.append(iv)
            continue
        kind = classify_step(text, prev)
        if kind != "chain":
            out.append(_claim_or_text_eval(p, kind, defs, mdefs))
            continue
        r = None
        if prev:
            r = _same_step(_rhs_top(prev[-1]), _rhs_top(text), defs, mdefs)
        chain = chain_results(text, defs, _rhs_top(prev[-1]) if prev else None, mdefs)
        cv = [x["is_correct"] for x in chain if x["is_correct"] is not None]
        c = None if not cv else all(cv)
        if budget_exhausted() and r is not False and c is not False and any(x["is_correct"] is None for x in chain):
            r = c = None   # 途中で予算が切れ、比べ残した「=」がある。残りの一致だけで ○ にしない
        if r is True and c is None and chain and _has_matrix_name(text, mdefs):
            r = None       # 行列の行で、行の中の「=」が全部読めない(√2·A など)。前の行との一致だけで ○ にしない
        if r is False or c is False:
            r = False
        elif r is True or c is True:
            r = True
        else:
            r = None
        n_eq = len(split_top(text.strip().strip("$").strip(), seps="=")) - 1
        comment = {True: "計算が合っています。", False: "式の値が一致しません。計算を確認してみましょう。", None: None}[r]
        if r is False and n_eq >= 2:
            bad = next((x for x in chain if x["is_correct"] is False), None)
            if bad is not None:
                comment = f"この行の{bad['eq']}つ目の「=」の前後で、値が一致しません。計算を確認してみましょう。"
        ev = {"block_index": p["block_index"], "is_correct": r,
              "verification_method": "rule" if r is not None else "undecided",
              "comment": comment, "step_kind": "chain"}
        if r is False:
            bad = next((x for x in chain if x["is_correct"] is False), None)
            if bad is not None:
                pair = (bad["lhs"], bad["rhs"])
            elif prev:
                pair = (_rhs_top(prev[-1]), _rhs_top(text))
            else:
                pair = None
            facts = ic.describe_mismatch(*pair) if pair else []
            ev["_hint_ctx"] = _hint_ctx(p, text, prev, pair, facts)
        if n_eq >= 2:
            ev["parts"] = chain
            # 画面で「=」ごとに分けて表示するための行。
            # 直前の行との食い違いだけで×になった場合や、全部判定不能の場合は、分けずに1行で表示する。
            lead = not split_top(text.strip().strip("$").strip(), seps="=")[0].strip()
            any_decided = any(x["is_correct"] is not None for x in chain)
            row_wrong = any(x["is_correct"] is False for x in chain)
            if len(chain) >= 2 and any_decided and (r is not False or row_wrong):
                ev["rows"] = _rows_for_display(chain, lead, attribute_errors(chain, defs, mdefs))
        out.append(ev)
    return out


def verify_steps(paired_solutions: list[dict]) -> list[dict]:
    """_verify_steps_impl に計時ログを付けただけの入口(中身と戻り値は同じ)。"""
    t0 = time.monotonic()
    out = _verify_steps_impl(paired_solutions)
    _log_rule("rule:steps", t0, steps=len(out), undecided=sum(1 for e in out if e["is_correct"] is None))
    return out


# ---------- files.py から使う結合用の関数 ----------
def merge_steps(paired: list[dict], rule_steps: list[dict], ai_steps: list[dict] | None) -> list[dict]:
    """ルールで決まったステップはそれを採用。判定不能のものだけAIの結果で補う。
    どちらでも決まらなければ is_correct=None(判定不能)のまま残す(欠落させない)。"""
    ai_by = {e.get("block_index"): e for e in (ai_steps or [])}
    out = []
    for p, r in zip(paired, rule_steps):
        # 判定できたもの、および「主張」「文章」の行は、規則側の結果をそのまま使う(AIには回さない)
        if r["is_correct"] is not None or r.get("step_kind") in ("claim", "text"):
            out.append(r)
            continue
        e = ai_by.get(p["block_index"])
        if e is not None and e.get("is_correct") is not None:
            out.append({**e, "block_index": p["block_index"], "verification_method": "ai"})
        else:
            out.append({"block_index": p["block_index"], "is_correct": None,
                        "verification_method": "undecided", "comment": None})
    return out

def undecided_problem(question_index: int) -> dict:
    return {"question_index": question_index, "is_complete": True, "is_correct": None,
            "comment": None, "verification_method": "undecided"}

def build_incorrect_problems(segments, solution_evals: list[dict], problem_evals: list[dict]) -> list[dict]:
    """×の問題ごとに、その問題自身のステップだけを集める(他の問題の式を混ぜない)。"""
    sol_by = {e.get("block_index"): e.get("is_correct") for e in solution_evals}
    seg_by = {s.question_index: s for s in segments}
    out = []
    for pe in problem_evals:
        if pe.get("is_correct") is not False:
            continue
        seg = seg_by.get(pe.get("question_index"))
        if seg is None:
            continue
        out.append({
            "question": seg.question_text,
            "comment": pe.get("comment") or "",
            "incorrect_steps": [s.text for s in seg.steps if sol_by.get(s.block_index) is False],
            "correct_steps": [s.text for s in seg.steps if sol_by.get(s.block_index) is True],
        })
    return out