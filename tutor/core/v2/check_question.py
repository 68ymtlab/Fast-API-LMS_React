"""確認問題（設計書 7.4・T9）：sympy が類題と正解を作り、学生の答えを sympy で判定する。

類題の条件：同じ操作・同じ大きさ・小さな整数・同じ特別な場合（逆行列がない など）・答えは元の問題と違う。
正解は state["check_q"]["gold"] に持つ（LLM は数を作らない）。
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
import unicodedata

import sympy as sp

from calc._common import latex_mat, main_matrix, parse_entry, second_matrix
from calc.engine import compute, compute_direct  # noqa: F401
from calc.parse_text import parse_matrices
from calc.schema import CalcResult, ExtractedProblem

OP_JA = {
    "det": "行列式", "inverse": "逆行列", "solve": "連立1次方程式", "rank": "rank（階数）",
    "eigen": "固有値", "diagonalize": "対角化", "power": "累乗", "product": "積", "transpose": "転置",
    "independence": "1次独立かどうか", "inner": "内積", "cross": "外積", "norm": "大きさ", "rref": "掃き出し",
    "lu": "LU 分解", "gram_schmidt": "グラム・シュミットの直交化", "cayley_hamilton": "ケイリー・ハミルトンの定理",
    "jordan": "ジョルダン標準形",
}
_NO_CHECK = {"too_large", "timeout", "unsupported", "not_square", "not_factorable"}
TIME_BUDGET_S = 1.5


# ---------------------------------------------------------------------------
# 正解（gold）の取り出し
# ---------------------------------------------------------------------------

def gold_of(res: CalcResult) -> dict | None:
    """答えの形と正解。数で採点できない正解（文字を含む・値が無い）は None（確認問題を出さない）。
    文字を含む |A| = 2a を数の欄で 2 と読んで「値が違います」にした・値の無い正解で採点が落ちた（2026-12-21 astra6.3）"""
    g = _gold_of(res)
    if g is None or g.get("value") is None:
        return None
    def strs(v):
        if isinstance(v, (list, tuple)):
            return [x for y in v for x in strs(y)]
        return [v] if isinstance(v, str) else []
    if any(re.search(r"[A-Za-zλ]", x.replace("sqrt", "")) for x in strs(g.get("value"))):
        return None
    return g


def _gold_of(res: CalcResult) -> dict | None:
    op, sc, st = res.operation, res.special_case, res.structured or {}
    if sc in _NO_CHECK:
        return None
    if op == "det":
        return {"type": "number", "value": st.get("det")}
    if op == "inverse":
        if sc == "no_inverse":
            return {"type": "yesno", "value": False}
        return {"type": "matrix", "value": st.get("inverse")}
    if op == "rank":
        return {"type": "number", "value": str(st.get("rank"))}
    if op == "eigen":
        if sc == "complex_eigen":
            return {"type": "yesno", "value": False}
        return {"type": "set", "value": sorted(st.get("eigenvalues", {}), key=lambda x: sp.sympify(x))}
    if op == "diagonalize":
        if sc == "not_diagonalizable":
            return {"type": "yesno", "value": False}
        if sc == "complex_eigen":
            return None
        return {"type": "set", "value": sorted(st.get("eigenvalues", {}), key=lambda x: sp.sympify(x))}
    if op == "solve":
        sol = st.get("solution") or {}
        if sc == "no_solution":
            return {"type": "yesno", "value": False}
        if sc == "infinite_solutions":
            return {"type": "yesno", "value": False}
        return {"type": "tuple", "value": sol.get("particular"), "names": st.get("variables")}
    if op == "independence":
        return {"type": "yesno", "value": bool(st.get("independent"))}
    if op in ("product", "power", "transpose"):
        return {"type": "matrix", "value": st.get(op)}
    if op in ("inner", "norm"):
        return {"type": "number", "value": st.get(op)}
    if op == "cross":
        return {"type": "tuple", "value": st.get("cross"), "names": None}
    return None


def answer_format(gold: dict) -> str:
    return {"number": "number", "matrix": "matrix", "yesno": "yes_no"}.get(gold["type"], "text")


# ---------------------------------------------------------------------------
# 類題を作る
# ---------------------------------------------------------------------------

def _rint(rng: random.Random, lo: int = -2, hi: int = 4) -> int:
    return rng.randint(lo, hi)


def _rand_matrix(rng, r, c, lo=-2, hi=4):
    return [[_rint(rng, lo, hi) for _ in range(c)] for _ in range(r)]


def _unimodular(rng, n):
    L = sp.eye(n)
    U = sp.eye(n)
    for i in range(n):
        for j in range(n):
            if i > j:
                L[i, j] = rng.choice([-1, 0, 1])
            elif i < j:
                U[i, j] = rng.choice([-1, 0, 1])
    return L * U


def _from_jordan(rng, n, kind):
    P = _unimodular(rng, n)
    if kind == "diag":
        vals = rng.sample([-2, -1, 1, 2, 3, 4], n)
        J = sp.diag(*vals)
    elif kind == "jordan":
        a = rng.choice([-1, 1, 2, 3])
        J = sp.diag(*([a] * n))
        J[0, 1] = 1
    else:  # complex
        a, b = rng.choice([0, 1, 2]), rng.choice([1, 2])
        J = sp.zeros(n)
        J[0, 0], J[0, 1], J[1, 0], J[1, 1] = a, -b, b, a
        for k in range(2, n):
            J[k, k] = rng.choice([-1, 1, 2])
    A = P * J * P.inv()
    if all(A[i, j] == 0 for i in range(n) for j in range(n) if i != j):
        raise ValueError("diagonal")   # 対角行列は手順の練習にならない
    return [[int(A[i, j]) for j in range(n)] for i in range(n)]


def _singular(rng, r, c):
    M = _rand_matrix(rng, r, c, -2, 3)
    if r >= 2:
        a, b = rng.choice([1, 2, -1]), rng.choice([0, 1])
        M[r - 1] = [a * M[0][j] + b * M[1 % (r - 1)][j] for j in range(c)] if r > 2 else [a * M[0][j] for j in range(c)]
    return M


def _S(M):
    return [[str(x) for x in row] for row in M]


def _variant(p: ExtractedProblem, special: str, rng: random.Random) -> ExtractedProblem:
    op = p.operation
    mats = {k: v for k, v in p.matrices.items()}
    vecs = {k: v for k, v in p.vectors.items()}
    new_m: dict = {}
    new_v: dict = {}
    if op in ("eigen", "diagonalize") and "A" in mats:
        n = len(mats["A"])
        kind = {"none": "diag", "not_diagonalizable": "jordan", "complex_eigen": "complex"}.get(special, "diag")
        new_m["A"] = _S(_from_jordan(rng, n, kind))
    elif op == "solve":
        if "Ab" in mats:
            r, c = len(mats["Ab"]), len(mats["Ab"][0]) - 1
        else:
            r, c = len(mats.get("A", [[0]])), len(mats.get("A", [[0]])[0])
        x0 = [_rint(rng, -2, 3) for _ in range(c)]
        if special == "none":
            A = _rand_matrix(rng, r, c, -2, 3)
            b = [sum(A[i][j] * x0[j] for j in range(c)) for i in range(r)]
        else:
            A = _singular(rng, r, c)
            b = [sum(A[i][j] * x0[j] for j in range(c)) for i in range(r)]
            if special == "no_solution":
                b[-1] += rng.choice([1, 2, -1])
        if "Ab" in mats:
            new_m["Ab"] = _S([A[i] + [b[i]] for i in range(r)])
        else:
            new_m["A"] = _S(A)
            new_v["b"] = [str(x) for x in b]
    else:
        singular = special in ("no_inverse",) or (op in ("rank", "independence") and rng.random() < 0.5)
        for k, M in mats.items():
            if k == "vectors":
                vs = [[str(_rint(rng, -2, 3)) for _ in v] for v in M]
                if op == "independence" and singular and len(vs) >= 2:
                    a = rng.choice([1, 2, -1])
                    vs[-1] = [str(a * int(x)) for x in vs[0]]
                new_m[k] = vs
            else:
                r, c = len(M), len(M[0]) if M else 0
                new_m[k] = _S(_singular(rng, r, c) if singular else _rand_matrix(rng, r, c, -2, 4))
        for k, v in vecs.items():
            new_v[k] = [str(_rint(rng, -2, 4)) for _ in v]
    return ExtractedProblem(operation=op, matrices=new_m, vectors=new_v, params=dict(p.params),
                            method_hint=p.method_hint, source_text_span="")


def _small(gold: dict, op: str) -> bool:
    def ok_num(s, bound):
        try:
            x = sp.nsimplify(parse_entry(str(s)))
        except Exception:  # noqa: BLE001
            return False
        return x.is_Integer and abs(int(x)) <= bound
    t, v = gold["type"], gold["value"]
    if t == "number":
        if op == "norm":
            return True
        return ok_num(v, 12) and (op != "det" or str(v) != "0")
    if t == "matrix":
        return v is not None and all(ok_num(x, 9) for row in v for x in row)
    if t in ("set", "tuple"):
        return v is not None and all(ok_num(x, 9) for x in v)
    return True


def _key(p: ExtractedProblem) -> str:
    return json.dumps({"m": p.matrices, "v": p.vectors}, sort_keys=True)


def make_check_question(problem: ExtractedProblem, result: CalcResult, *, seed: int | None = None,
                        avoid: list[dict] | None = None) -> dict | None:
    """類題を作る。作れない（大きすぎる・未対応・時間切れ）ときは None。"""
    gold0 = gold_of(result)
    if gold0 is None or result.special_case in _NO_CHECK:
        return None
    if seed is None:
        seed = int(hashlib.sha1(_key(problem).encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    avoid_vals = [json.dumps(g, sort_keys=True) for g in (avoid or [])] + [json.dumps(gold0, sort_keys=True)]
    t0 = time.monotonic()
    fallback = None
    tries = 0
    while time.monotonic() - t0 < TIME_BUDGET_S and tries < 400:
        tries += 1
        try:
            cand = _variant(problem, result.special_case, rng)
        except Exception:  # noqa: BLE001
            continue
        if _key(cand) == _key(problem):
            continue
        # 時間制限つきの別プロセスで計算する（ここで直に計算すると、大きな行列で要求のスレッドが止まる）
        left = TIME_BUDGET_S - (time.monotonic() - t0)
        if left <= 0.05:
            break
        res = compute(cand, timeout_s=min(1.0, left))
        if res.special_case != result.special_case:
            continue
        gold = gold_of(res)
        if gold is None:
            continue
        if gold["type"] == "yesno":
            if gold["value"] != gold0["value"]:
                continue
        elif json.dumps(gold, sort_keys=True) in avoid_vals:
            continue
        if not _small(gold, problem.operation):
            fallback = fallback or (cand, res, gold)
            continue
        return _package(cand, res, gold, tries)
    if fallback is not None and fallback[2]["type"] != "matrix":
        return _package(*fallback, tries)
    return None


def _obj_latex(p: ExtractedProblem) -> str:
    parts = []
    for k, M in p.matrices.items():
        if k == "vectors":
            vs = ",\\ ".join(f"\\boldsymbol{{a}}_{{{i + 1}}} = {latex_mat([[parse_entry(x)] for x in v])}" for i, v in enumerate(M))
            parts.append(vs)
        elif k == "Ab":
            parts.append(f"(A\\,|\\,\\boldsymbol{{b}}) = {latex_mat([[parse_entry(x) for x in r] for r in M])}")
        else:
            parts.append(f"{'B' if k == 'A' and p.operation != 'product' else k} = {latex_mat([[parse_entry(x) for x in r] for r in M])}")
    for k, v in p.vectors.items():
        name = f"\\boldsymbol{{{k}}}"
        parts.append(f"{name} = {latex_mat([[parse_entry(x)] for x in v])}")
    return ",\\quad ".join(parts)


def _question_text(p: ExtractedProblem, gold: dict, special: str) -> str:
    op = p.operation
    obj = f"$${_obj_latex(p)}$$"
    # 問いの名前は、上に出した行列・ベクトルの名前と合わせる（行列が B だけのとき「$||$ を求めて」、行列とベクトルの積に
    # 「$AB$ を求めて」と書いていた：2026-12-21 astra6.3）
    mkeys = [k for k in p.matrices if k not in ("vectors", "Ab")]
    shown = ["B" if k == "A" and op != "product" else k for k in mkeys]
    name = shown[0] if len(shown) == 1 else ("B" if "A" in p.matrices and op != "product" else "")
    vkeys = list(p.vectors)
    va, vb = (vkeys + ["a", "b"])[:2] if len(vkeys) < 2 else vkeys[:2]
    m1, m2 = main_matrix(p), second_matrix(p)  # 積の順は計算エンジンと同じ決め方（A が先・次に B）。表示の順では決めない
    if len(shown) == 2 and m1 and m2:          # （B, A の順に入った問題で「BA」と聞いて AB で採点した：astra6.3）
        prod_q = f"${m1[0]}{m2[0]}$ を求めてください（行列で答えてください。例: 1 2 / 3 4）。"
    elif len(shown) == 1 and vkeys:
        prod_q = f"${shown[0]}\\boldsymbol{{{vkeys[0]}}}$ を求めてください（縦ベクトルを 1 列の行列で答えてください。例: 1 / 2）。"
    else:
        prod_q = "積を求めてください（行列で答えてください。例: 1 2 / 3 4）。"
    if gold["type"] == "yesno":
        q = {
            "inverse": f"行列 {name} は逆行列をもちますか？",
            "eigen": f"行列 {name} の固有値はすべて実数ですか？",
            "diagonalize": f"行列 {name} は対角化できますか？",
            "solve": "この連立1次方程式の解はただ1つに決まりますか？" if special == "infinite_solutions"
            else "この連立1次方程式は解をもちますか？",
            "independence": "これらのベクトルは1次独立ですか？",
        }.get(op, "成り立ちますか？")
        return f"同じ考え方で確かめてみましょう。\n\n{obj}\n\n{q}「はい」か「いいえ」で答えてください。"
    ask = {
        "det": f"$|{name}|$ を求めてください。",
        "inverse": f"${name or 'B'}^{{-1}}$ を求めてください（行列で答えてください。例: 1 2 / 3 4）。",
        "rank": f"$\\operatorname{{rank}} {name}$ を求めてください。",
        # 採点は重複を数えないので、問いも「異なる固有値」にする（「D の対角成分をすべて」と聞いて 2, 4, 2, 4 を正解にしていた：
        # 2026-12-21 astra6.3）
        "eigen": f"行列 {name} の異なる固有値をすべて答えてください（重複は 1 回だけ。例: 1, 3）。",
        "diagonalize": f"行列 {name} を対角化したときの $D$ の対角成分になる、異なる固有値をすべて答えてください（重複は 1 回だけ。例: 1, 3）。",
        "solve": "解を答えてください（例: x = 1, y = 2）。",
        "product": prod_q,
        "power": f"${name}^{{{p.params.get('n', 'n')}}}$ を求めてください（行列で答えてください）。",
        "transpose": f"${{}}^t\\!{name}$ を求めてください（行列で答えてください）。",
        "inner": f"内積 $\\boldsymbol{{{va}}}\\cdot\\boldsymbol{{{vb}}}$ を求めてください。",
        "norm": f"大きさ $|\\boldsymbol{{{va}}}|$ を求めてください。",
        "cross": f"外積 $\\boldsymbol{{{va}}}\\times\\boldsymbol{{{vb}}}$ を求めてください（例: (1, 2, 3)）。",
    }.get(op, "答えを求めてください。")
    return f"同じ手順で解いてみましょう。\n\n{obj}\n\n{ask}"


def _package(p: ExtractedProblem, res: CalcResult, gold: dict, tries: int) -> dict:
    cid = "cq" + hashlib.sha1(_key(p).encode()).hexdigest()[:8]
    return {
        "id": cid,
        "text_md": _question_text(p, gold, res.special_case),
        "answer_format": answer_format(gold),
        "operation": p.operation,
        "special_case": res.special_case,
        "problem": p.model_dump(),
        "gold": gold,
        "tries": tries,
        "attempts": 0,
        "solved": False,
    }


def same_problem(problem: ExtractedProblem, result: CalcResult) -> dict | None:
    """類題ではなく、その問題そのものの答えを確かめる形（演習のヒントで使う。正解は応答に載せない）。"""
    gold = gold_of(result)
    if gold is None or result.special_case in _NO_CHECK:
        return None
    cq = _package(problem, result, gold, 0)
    cq["text_md"] = "解けたら、下の欄に答えを入れてください。合っているかどうかだけを確かめます。"
    cq["exercise"] = True
    return cq


def public_view(cq: dict | None) -> dict | None:
    """応答に載せる形（正解は載せない）。"""
    if not cq:
        return None
    return {"id": cq["id"], "text_md": cq["text_md"], "answer_format": cq["answer_format"]}


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------

_MINUS = "−‐‑‒–—―﹣－ー"
_NUM_TOKEN = re.compile(r"-?\s?(?:\d+(?:\.\d+)?\s*(?:√\s*\d+|\*?\s*sqrt\(\d+\))|\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?|√\d+|sqrt\(\d+\))")


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    for c in _MINUS:
        t = t.replace(c, "-")
    t = re.sub(r"\\[dt]?frac\{(-?\d+)\}\{(\d+)\}", r"\1/\2", t)
    t = re.sub(r"\\sqrt\{(\d+)\}", r"√\1", t)
    return t


def _val(s: str):
    s = s.replace(" ", "")
    s = re.sub(r"(\d)\*?√(\d+)", r"\1*sqrt(\2)", s)   # 3√2 → 3*sqrt(2)
    s = re.sub(r"(\d)sqrt", r"\1*sqrt", s)
    s = re.sub(r"√(\d+)", r"sqrt(\1)", s)
    return sp.nsimplify(parse_entry(s))


def _numbers(text: str) -> list:
    t = _norm(text)
    t = re.sub(r"[A-Za-zλ]\s*_?\{?\d+\}?(?=\s*[=＝])", " ", t)   # x1 = の添字
    out = []
    for m in _NUM_TOKEN.finditer(t):
        try:
            out.append(_val(m.group(0)))
        except Exception:  # noqa: BLE001
            continue
    return out


def _eq(a, b) -> bool:
    try:
        return sp.simplify(sp.nsimplify(a) - sp.nsimplify(b)) == 0
    except Exception:  # noqa: BLE001
        return False


_YES_RE = re.compile(r"^(?:はい|yes|ある|あります|もつ|もちます|できる|できます|決まる|決まります|1次独立|独立|実数|y)\b|^(?:はい|ある|もつ|できる|決まる)", re.I)
_NO_RE = re.compile(r"いいえ|ない|ません|no\b|できない|もたない|従属|^n$", re.I)


_LEAD_YES = re.compile(r"^(?:はい|yes|y\b|うん|ある|あります|もつ|もちます|できる|できます|決まる|1次独立|独立)", re.I)
_LEAD_NO = re.compile(r"^(?:いいえ|no\b|n\b|ない|ありません|もたない|もちません|できない|できません|決まらない|1次従属|従属)", re.I)


# 言葉のすぐ後ろの否定だけを見る（「もちます。行列式が0でないから」の理由の「ない」を拾って「いいえ」と読んでいた：Opus のレビュー）
_NEGATED = re.compile(r"^(?:して(?:い)?|し)?(?:(?:で(?:は)?|じゃ)(?:ない|無い|ありません)|ない|無い|ません|(?:だ)?と(?:は)?思(?:わない|いません))")
# 迷い・分からないは採点しない（「わかりません」「知らない」が「いいえ」として正解になった：astra6.3）
_UNSURE = re.compile(r"分から|わから|分かり|わかり|分かん|わかん|知ら|自信|たぶん|多分|かも|どっち|どちら")


_AMBIG = "ambiguous"  # 頭の言葉で「どちらとも決めない」と決まったしるし（後ろの検索に回さない）


def _yesno_leading(text: str):
    t = _norm(text).strip()
    mn = _LEAD_NO.match(t)
    if mn:
        # 「1次従属ではない」のような否定の否定は、どちらとも決めない（いいえと読んでいた：astra6.3）
        return _AMBIG if _NEGATED.match(re.sub(r"\s", "", t[mn.end():])) else False
    m = _LEAD_YES.match(t)
    if m:
        # 「1次独立でない」「独立ではない」を「はい」と読んでいた（2026-12-21 astra6.3）。はい・yes 以外の言葉で始まる
        # ときは、すぐ後ろの否定を見る
        if not re.match(r"(?:はい|yes|y\b|うん)", t, re.I) and _NEGATED.match(re.sub(r"\s", "", t[m.end():])):
            return False
        return True
    return None


def _yesno(text: str) -> bool | None:
    """文の頭の「はい／いいえ」を先に見る（「はい、det B が 0 でないので」の「ない」を否定と読まない）。"""
    if _UNSURE.search(_norm(text)) and not re.match(r"\s*(?:はい|いいえ)", _norm(text)):
        return None
    lead = _yesno_leading(text)
    if lead == _AMBIG:
        return None
    if lead is not None:
        return lead
    t = _norm(text).strip()
    if _UNSURE.search(t):
        return None  # 「自信がない」を「いいえ」と読んで採点していた（2026-12-21 astra6.3）。はっきり答えてもらう
    if _NO_RE.search(t):
        return False
    if _YES_RE.search(t):
        return True
    return None


def parse_answer(cq: dict, text: str):
    g = cq["gold"]
    t = g["type"]
    if t == "yesno":
        return _yesno(text)
    if t == "number":
        # 数 1 つだけの答えを読む。「2+5」「99,5」の最後の数だけを読んで、5 と一致すれば正解にしていた（2026-12-21 astra6.3）
        if re.search(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]", text or ""):
            return None  # 「1²」を NFKC で 12 と読んでいた（astra6.3）
        whole = _norm(text)
        if whole.count("=") > 1 or re.search(r"\d", whole.split("=")[0]) and "=" in whole:
            return None  # 「1=5」「5=5=5」の最後だけを読んでいた（astra6.3）
        s = whole.split("=")[-1].strip()
        s = re.sub(r"^(?:答えは|こたえは|答え\s*[:：]|値は|結果は|(?:[A-Za-z]\s*の\s*)?(?:行列式|ランク|階数|内積|大きさ|ノルム|長さ|固有値)\s*は"
                   r"|(?:rank|det)\s*\(?\s*[A-Za-z]?\s*\)?\s*は|\|[A-Za-z]\|\s*は)\s*", "", s, flags=re.I)
        s = re.sub(r"^\+\s*", "", s)
        if s.count("(") != s.count(")") or s.count("$") % 2 or re.search(r"\(\s*\)", s):
            return None
        s = re.sub(r"\s*(?:です|でした|だと思います|だと思う|と思います|だよ|だ|になります|になりました|になる)?"
                   r"\s*[。．.,、，!！?？]*$", "", s).strip()
        s = re.sub(r"√\s+", "√", s)
        s = re.sub(r"(?<=\d)\s*/\s*(?=\d)", "/", s)
        if len(list(_NUM_TOKEN.finditer(s))) != 1 or _NUM_TOKEN.sub("", s).strip(" $()"):
            return None
        nums = _numbers(s)
        return nums[0] if len(nums) == 1 else None
    if t == "matrix":
        mats = parse_matrices(_norm(text))
        if not mats:
            return None
        try:
            return [[_val(x) for x in row] for row in mats[0]]
        except Exception:  # noqa: BLE001
            return None
    if t == "set":
        nums = _numbers(text)
        return nums or None
    if t == "tuple":
        names = g.get("names") or []
        t2 = _norm(text)
        if names and all(re.search(rf"(?<![A-Za-z]){re.escape(n)}\s*=", t2) for n in names):
            vals = []
            for n in names:
                m = re.search(rf"(?<![A-Za-z]){re.escape(n)}\s*=\s*([^,、，\s]+)", t2)
                vals.append(_numbers(m.group(1))[0] if m and _numbers(m.group(1)) else None)
            return vals if None not in vals else None
        nums = _numbers(text)
        return nums or None
    return None


# 正解のときに添える一言は付けない。採点は最後の値だけを見ていて、学生がどの手順で解いたかは分からない。以前は
# 「1列目を0にして次数を下げる手順が、そのまま使えています」などと手順をほめていて、2×2（ad − bc の 1 段）や
# サラスで解いた問題にも出ていた（2026-12-21 の定型文の洗い出し）
_CORRECT_WHY: dict[str, str] = {}
_NO_HINT = {
    "inverse": "行列式 $|B|$ の値を計算して、0 かどうかを確かめてみてください。",
    "eigen": "固有方程式 $|B-\\lambda E|=0$ の解が実数になるかを確かめてみてください。",
    "diagonalize": "重複する固有値について、固有空間の次元（1次独立な固有ベクトルの本数）を数えてみてください。",
    "solve": "拡大係数行列を掃き出して、最後の行がどうなるかを確かめてみてください。",
    "independence": "ベクトルを並べた行列の rank と、ベクトルの本数を比べてみてください。",
}


def grade(cq: dict, text: str) -> dict:
    """{"correct": True/False/None, "point": 違う所の1点（None=読めない）, "why": 正解の理由}"""
    g = cq["gold"]
    op = cq.get("operation", "")
    got = parse_answer(cq, text)
    if got is None:
        fmt = {"number": "数を1つ（例: -3、1/2）", "matrix": "行列（例: 1 2 / 3 4）", "yesno": "「はい」か「いいえ」",
               "set": "数をカンマで区切って（例: 1, 3）", "tuple": "x = 1, y = 2 のような形"}[g["type"]]
        return {"correct": None, "point": f"答えを読み取れませんでした。{fmt}で送ってください。", "parsed": None}
    t, gv = g["type"], g["value"]
    why = _CORRECT_WHY.get(op, "")
    if t == "yesno":
        ok = got == gv
        point = "" if ok else "結論（はい／いいえ）が違います。" + _NO_HINT.get(op, "")
        return {"correct": ok, "point": point, "why": why, "parsed": got}
    if t == "number":
        gold = _val(str(gv))
        if _eq(got, gold):
            return {"correct": True, "point": "", "why": why, "parsed": str(got)}
        # 学生がどこで間違えたかは分からないので、手順の特定の段や操作（行の入れかえ など）を名指ししない。
        # 以前は 2×2 の行列式にも「① 1列目を0にする段で」、内積にも「行の入れかえ（Ⅲ）」と言っていた（2026-12-21 の洗い出し）
        if _eq(got, -gold):
            point = "符号だけが違います。途中の計算の符号を確かめてみてください。"
        elif op == "rank" and got > gold:
            point = "0 でない行の数が多すぎます。最後まで掃き出して、0 になる行がないか確かめてみてください。"
        elif op == "rank":
            point = "0 でない行の数が少なすぎます。0 になったと思った行が、本当にすべて 0 か確かめてみてください。"
        else:
            point = "値が違います。途中の計算を 1 つずつ確かめてみてください。"
        return {"correct": False, "point": point, "parsed": str(got)}
    if t == "matrix":
        gold = [[_val(x) for x in row] for row in gv]
        if len(got) != len(gold) or any(len(a) != len(b) for a, b in zip(got, gold)):
            return {"correct": False, "point": f"行列の大きさが違います（{len(gold)}×{len(gold[0])} の行列になります）。",
                    "parsed": [[str(x) for x in r] for r in got]}
        for i, (ra, rb) in enumerate(zip(got, gold)):
            for j, (a, b) in enumerate(zip(ra, rb)):
                if not _eq(a, b):
                    return {"correct": False, "point": f"({i + 1},{j + 1}) 成分が違います。その成分の計算を確かめてみてください。",
                            "parsed": [[str(x) for x in r] for r in got]}
        return {"correct": True, "point": "", "why": why, "parsed": [[str(x) for x in r] for r in got]}
    if t == "set":
        gold = [_val(str(x)) for x in gv]
        wrong = [x for x in got if not any(_eq(x, y) for y in gold)]
        missing = [y for y in gold if not any(_eq(x, y) for x in got)]
        if not wrong and not missing:
            return {"correct": True, "point": "", "why": why, "parsed": [str(x) for x in got]}
        if wrong:
            point = f"${sp.latex(wrong[0])}$ は固有値ではありません。固有多項式の因数分解を確かめてみてください。"
        else:
            point = "固有値が足りません。固有方程式の解をすべて挙げてください。"
        return {"correct": False, "point": point, "parsed": [str(x) for x in got]}
    if t == "tuple":
        gold = [_val(str(x)) for x in gv]
        named = bool(g.get("names"))
        names = g.get("names") or [f"{i + 1}番目の成分" for i in range(len(gold))]
        if len(got) != len(gold):
            return {"correct": False, "point": f"値の個数が違います（{len(gold)} 個です）。", "parsed": [str(x) for x in got]}
        for n, a, b in zip(names, got, gold):
            if not _eq(a, b):
                # 名前の無い成分（外積など）は、代入して確かめる「元の式」が無い（2026-12-21 の洗い出し）
                point = (f"{n} の値が違います。求めた値を元の式に代入して確かめてみてください。" if named
                         else f"{n}の値が違います。その成分の計算を確かめてみてください。")
                return {"correct": False, "point": point,
                        "parsed": [str(x) for x in got]}
        return {"correct": True, "point": "", "why": why, "parsed": [str(x) for x in got]}
    return {"correct": None, "point": "判定できませんでした。", "parsed": None}


def looks_like_answer(cq: dict, text: str) -> bool:
    """確認問題が出ているとき、自由入力の文が『答え』らしいか（短い数・行列・はい／いいえ）。"""
    t = (text or "").strip()
    if not t or len(t) > 60:
        return False
    if re.search(r"[?？]|何|なに|どう|なぜ|教えて|とは|求め方|やり方|方法|意味|わから|分から|知りたい", t):
        return False
    # 「A = …, B = … のとき AB を求めて」：頼む言い方・条件の「のとき」は新しい問題（行列の = を答えの = と読み、確認問題の
    # 答えとして「値が違います」と採点した：2026-12-21 の画面の確認）
    if re.search(r"求めて|求めよ|求めなさい|計算して|計算せよ|計算しなさい|出して|のとき|ときの", t):
        return False
    from calc.parse_text import detect_operations

    if cq["gold"]["type"] == "yesno" and _yesno_leading(t) is not None:
        return True  # 「はい、det B が 0 でないので」：文の頭で答えている
    has_answer = re.search(r"[=＝]\s*[-−]?\s*[\d√(（\[]", t)  # 「det B = -1」は答え
    if detect_operations(t) and not has_answer:  # 「4x4の行列式」のように操作の名前がある文は新しい質問
        return False
    if (detect_operations(t) and re.search(r"(?<![A-Za-z])[A-Z]\s*[=＝]\s*\[\s*\[", t)
            and re.search(r"(?:は|を|って|の)\s*[、。…!！]*\s*$", t) and not re.search(r"になり|になっ|でした|です|出た|求まっ|答え", t)):
        # 「A = [[…]]、の逆行列は」の形：名前を付けた行列と操作の名前は、新しい問題（2026-12-17 の実験の流し直しで、
        # 確かめの問題の答えとして採点し「値の個数が違います」と返した）
        return False
    if cq["gold"]["type"] == "yesno":
        # はい／いいえは、文の頭で答えているか、ごく短いときだけ答えとみなす
        if _yesno_leading(t) is None and len(_norm(t)) > 12:
            return False
    else:
        # 答えの部分（数・式・記号・行列）以外の言葉が多い文は質問とみなす
        rest = re.sub(r"[\d\s.,，、。()（）\[\]{}=＝+\-−/√^*×a-zA-Zλ$\\|]|答え|は|です|だと|になり|ます|思い|かな|と", "", _norm(t))
        if len(rest) > 6:
            return False
    return parse_answer(cq, t) is not None
