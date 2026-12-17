"""書き出しの検証（設計書 5.3）と多数決（5.5）。

- `validate_extraction(problem, input_text)`：形・必要なもの・大きさ・数字の照合
- `vote(problems)`：複数回の書き出しの多数決。割れたら学生に確認する文を作る

not_square（det など）は ok=False だが needs_confirmation=False：engine が『定義されない』と答えとして説明する。
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter

import sympy as sp
from sympy.parsing.sympy_parser import parse_expr

from ._common import (
    _TRANSFORMS,
    disp,
    disp_vec,
    fmt,
    independence_vectors,
    is_symbolic,
    main_matrix,
    normalize_text,
    parse_entry,
    second_matrix,
    system_parts,
    vector_list,
)
from .schema import ExtractedProblem, ExtractionCheck, ExtractionIssue

__all__ = ["validate_extraction", "vote", "text_numbers"]

OP_JA = {
    "det": "行列式", "inverse": "逆行列", "solve": "連立方程式の解", "rank": "rank", "rref": "掃き出した結果",
    "eigen": "固有値・固有ベクトル", "diagonalize": "対角化", "power": "累乗", "product": "積", "transpose": "転置",
    "independence": "1次独立かどうか", "inner": "内積", "cross": "外積", "norm": "大きさ", "unsupported": "（未対応の操作）",
}
SQUARE_OPS = {"det", "inverse", "eigen", "diagonalize", "power"}
MATRIX_OPS = {"det", "inverse", "rank", "rref", "eigen", "diagonalize", "power", "transpose"}
CONFIRM_CODES = {"digits_mismatch", "votes_disagree"}


# ---------------------------------------------------------------------------
# 入力の文字から数字を取り出す
# ---------------------------------------------------------------------------

_SUP_MAP = {ord(c): f"^{d}" for c, d in zip("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")}
_SUP_MAP[ord("⁻")] = "^-"

# 成分ではない数（大きさ・番号・行と列の位置・節の番号・添字）
_NOT_ENTRY = [
    r"(?<![\d.])\d+\s*[xX*]\s*\d+(?![\d.])(?=\s*(?:行列|の|型|$|\s|[、,。]))",   # 2×2、3x3 行列
    r"\d+\s*(?:次|行目|列目|行|列|番目|個|つ|元|章|節|ページ|頁|乗|回|問)",
    r"第\s*\d+",
    r"\(\s*\d+\s*,\s*\d+\s*\)\s*成分",
    r"(?:例題|問題|定理|例|演習|練習|問|[pP]\.)\s*\d+(?:\s*[.\-．]\s*\d+)*(?:\s*\(\s*\d+\s*\))?",
    r"(?<=[A-Za-zλ])_?\{?\d+\}?",                     # x1、a_{12} などの添字
]
_NUM_TOKEN = re.compile(r"-?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?")
_EXP_RE = re.compile(r"\^\s*\{?\s*(-?\d+)\s*\}?")


def _prep(text: str) -> str:
    t = (text or "").translate(_SUP_MAP)
    t = normalize_text(t)
    t = re.sub(r"\\[dt]?frac\s*\{\s*(-?\d+)\s*\}\s*\{\s*(\d+)\s*\}", r"\1/\2", t)
    t = re.sub(r"\\(?:begin|end)\{[a-z*]+\}", " ", t)
    return t


def _tokens(t: str) -> list[str]:
    out = []
    for m in _NUM_TOKEN.finditer(t):
        tok = m.group(0)
        start = m.start()
        if tok.startswith("-") and start > 0 and (t[start - 1].isalnum() or t[start - 1] in ")]}"):
            tok = tok[1:]                     # 3-2 の "-" は引き算として符号に数えない
        if start > 0 and (t[start - 1].isdigit() or t[start - 1] == "."):
            continue
        try:
            out.append(fmt(parse_entry(tok)))
        except ValueError:
            continue
    return out


def text_numbers(text: str) -> tuple[Counter, list[str]]:
    """入力の文字に出てくる成分らしい数の多重集合と、べき（A^5 の 5 など）のリスト。"""
    t = _prep(text)
    exps = [fmt(sp.Integer(x)) for x in _EXP_RE.findall(t)]
    t = _EXP_RE.sub(" ", t)
    for pat in _NOT_ENTRY:
        t = re.sub(pat, " ", t)
    return Counter(_tokens(t)), exps


def _entry_numbers(s: str) -> list[str]:
    """成分の文字列の中の数（"2a+1" → 2, 1）。数そのものなら正規化した1つ。"""
    try:
        v = parse_entry(s)
    except ValueError:
        return []
    if not is_symbolic(v) and v.is_Rational:
        return [fmt(v)]
    # √3 のような無理数の成分は、文の数と同じく書かれた数字（3）で比べる。「−√3」を 1 つの数 −sqrt(3) として数え、
    # 文の「3」と合わずに、正しく写した行列の確認を求めていた（E1 の確認、h116 の 2 回とも）
    return _tokens(_prep(s))


# ---------------------------------------------------------------------------
# 形・必要なもの・大きさ
# ---------------------------------------------------------------------------

def _shape_issues(p: ExtractedProblem, issues: list[ExtractionIssue]) -> bool:
    ok = True
    letters: set[str] = set()
    for name, M in p.matrices.items():
        if not M or not all(isinstance(r, list) and r for r in M):
            issues.append(ExtractionIssue(code="schema", detail=f"行列 {name} が空です"))
            ok = False
            continue
        if len({len(r) for r in M}) != 1:
            issues.append(ExtractionIssue(code="schema", detail=f"行列 {name} の行の長さがそろっていません"))
            ok = False
        for i, row in enumerate(M):
            for j, x in enumerate(row):
                try:
                    letters |= {str(s) for s in parse_entry(x).free_symbols}
                except ValueError:
                    issues.append(ExtractionIssue(code="schema", detail=f"{name} の ({i + 1},{j + 1}) 成分 {x!r} を読めません"))
                    ok = False
    for name, v in p.vectors.items():
        if not v:
            issues.append(ExtractionIssue(code="schema", detail=f"ベクトル {name} が空です"))
            ok = False
        for j, x in enumerate(v):
            try:
                letters |= {str(s) for s in parse_entry(x).free_symbols}
            except ValueError:
                issues.append(ExtractionIssue(code="schema", detail=f"ベクトル {name} の第{j + 1}成分 {x!r} を読めません"))
                ok = False
    if len(letters) >= 3:
        issues.append(ExtractionIssue(code="too_large", detail=f"文字が {len(letters)} 種類あります（{', '.join(sorted(letters))}）"))
    return ok


def _dims(M) -> tuple[int, int]:
    return len(M), len(M[0]) if M and M[0] else 0


def _requirements(p: ExtractedProblem, issues: list[ExtractionIssue], max_size: int) -> None:
    op = p.operation
    miss = lambda d: issues.append(ExtractionIssue(code="missing_object", detail=d))  # noqa: E731
    for name, M in p.matrices.items():
        r, c = _dims(M)
        if max(r, c) > max_size:
            issues.append(ExtractionIssue(code="too_large", detail=f"{name} は {r}×{c}（上限 {max_size}×{max_size}）"))
    for name, v in p.vectors.items():
        if len(v) > max_size:
            issues.append(ExtractionIssue(code="too_large", detail=f"ベクトル {name} の成分が {len(v)} 個（上限 {max_size}）"))
    if op in MATRIX_OPS:
        mm = main_matrix(p)
        if mm is None:
            miss(f"{OP_JA[op]}を求める行列がありません")
            return
        r, c = _dims(mm[1])
        if op in SQUARE_OPS and r != c:
            issues.append(ExtractionIssue(code="not_square", detail=f"{mm[0]} は {r}×{c} 行列（正方行列でない）"))
        if op == "power":
            n = p.params.get("n")
            if n is None:
                miss("何乗するか（params.n）がありません")
            else:
                try:
                    v = parse_entry(n)
                    if not (v.is_Integer or (is_symbolic(v) and v.is_Symbol)):
                        issues.append(ExtractionIssue(code="schema", detail=f"n = {n} は整数ではありません"))
                except ValueError:
                    issues.append(ExtractionIssue(code="schema", detail=f"n = {n!r} を読めません"))
    elif op == "product":
        a, b = main_matrix(p), second_matrix(p)
        vec = next(iter(p.vectors.values()), None) if p.vectors else None
        if a is not None and b is None and vec is not None:
            # 行列と列ベクトルの積（1 次変換の像）：ベクトルの成分の数が行列の列数と合えばよい
            if _dims(a[1])[1] != len(vec):
                issues.append(ExtractionIssue(code="size_mismatch",
                                              detail=f"{a[0]} の列数 {_dims(a[1])[1]} とベクトルの成分の数 {len(vec)} が違います"))
        elif a is None or b is None:
            miss("積を求める2つの行列（A と B）がありません")
        elif _dims(a[1])[1] != _dims(b[1])[0]:
            issues.append(ExtractionIssue(code="size_mismatch",
                                          detail=f"{a[0]} の列数 {_dims(a[1])[1]} と {b[0]} の行数 {_dims(b[1])[0]} が違います"))
    elif op == "solve":
        parts = system_parts(p)
        if parts is None:
            miss("係数行列 A と右辺 b（または拡大係数行列 Ab）がありません")
        else:
            A, b = parts
            if "Ab" in p.matrices and _dims(p.matrices["Ab"])[1] < 2:
                issues.append(ExtractionIssue(code="size_mismatch", detail="拡大係数行列の列が足りません"))
            elif len(A) != len(b):
                issues.append(ExtractionIssue(code="size_mismatch", detail=f"係数行列は {len(A)} 行、右辺は {len(b)} 個"))
    elif op == "independence":
        if not independence_vectors(p):
            miss("調べるベクトル（matrices.vectors）がありません")
        else:
            lens = {len(v) for _, v in independence_vectors(p)}
            if len(lens) != 1:
                issues.append(ExtractionIssue(code="size_mismatch", detail="ベクトルの成分の個数がそろっていません"))
    elif op in ("inner", "cross"):
        vs = vector_list(p)
        if len(vs) < 2:
            miss(f"{OP_JA[op]}を求める2つのベクトル（a と b）がありません")
        elif len(vs[0][1]) != len(vs[1][1]):
            issues.append(ExtractionIssue(code="size_mismatch", detail="2つのベクトルの成分の個数が違います"))
        elif op == "cross" and len(vs[0][1]) != 3:
            issues.append(ExtractionIssue(code="size_mismatch", detail="外積は3次元のベクトルだけ"))
    elif op == "norm":
        if not vector_list(p):
            miss("大きさを求めるベクトル（a）がありません")


# ---------------------------------------------------------------------------
# 数字の照合
# ---------------------------------------------------------------------------

def _row_hint(p: ExtractedProblem, name: str, i: int, row) -> str:
    many = len(p.matrices) + len(p.vectors) > 1
    if i < 0:
        return f"ベクトル {name} は {disp_vec(row)} で合っていますか？"
    vals = []
    for x in row:
        try:
            vals.append(disp(parse_entry(x)))
        except ValueError:
            vals.append(str(x))
    prefix = f"{name} の" if many else ""
    return f"{prefix}{i + 1}行目は ({', '.join(vals)}) で合っていますか？"


_VAR_ORDER = "xyzw"


def _var_key(s) -> tuple:
    n = str(s)
    return (_VAR_ORDER.index(n) if n in _VAR_ORDER else 10, n)


def _parse_equations(text: str):
    t = _prep(text).replace("＝", "=")
    chunks = re.split(r"[,、，;\n]|\\\\|かつ|および", t)
    eqs = []
    for ch in chunks:
        for m in re.finditer(r"[0-9A-Za-z+\-*/^.()\s]*=[0-9A-Za-z+\-*/^.()\s]*", ch):
            s = m.group(0).strip()
            if s.count("=") != 1:
                continue
            lhs, rhs = (x.strip() for x in s.split("="))
            if not lhs or not rhs:
                continue
            words = re.findall(r"[A-Za-z]+\d*", s)
            if any(len(re.sub(r"\d", "", w)) > 1 for w in words):
                return None
            local = {w: sp.Symbol(w) for w in set(words)}
            try:
                expr = sp.expand(parse_expr(lhs, local_dict=local, transformations=_TRANSFORMS)
                                 - parse_expr(rhs, local_dict=local, transformations=_TRANSFORMS))
            except Exception:  # noqa: BLE001
                return None
            syms = sorted(expr.free_symbols, key=_var_key)
            if not syms:
                continue
            try:
                if sp.Poly(expr, *syms).total_degree() > 1:
                    return None
            except sp.PolynomialError:
                return None
            eqs.append(expr)
    return eqs


def _equation_text(row, b) -> str:
    names = ["x", "y", "z", "w"] if len(row) <= 4 else [f"x{i + 1}" for i in range(len(row))]
    expr = sum(parse_entry(c) * sp.Symbol(v) for c, v in zip(row, names))
    return f"{disp(sp.sympify(expr))} = {disp(parse_entry(b))}"


def _check_equations(p: ExtractedProblem, text: str):
    """方程式の文から係数を読み、式ごとに書き出しと比べる。比べられないときは None。"""
    parts = system_parts(p)
    if parts is None:
        return None
    A, b = parts
    eqs = _parse_equations(text)
    if not eqs or len(eqs) != len(A):
        return None
    allv = sorted(set().union(*(e.free_symbols for e in eqs)), key=_var_key)
    if len(allv) != len(A[0]):
        return None
    for i, e in enumerate(eqs):
        coeffs = [fmt(e.coeff(v)) for v in allv] + [fmt(-e.subs({v: 0 for v in allv}))]
        try:
            want = [fmt(parse_entry(x)) for x in list(A[i]) + [b[i]]]
        except ValueError:
            return None
        if Counter(coeffs) != Counter(want):
            try:
                return f"{i + 1}つ目の式は {_equation_text(A[i], b[i])} で合っていますか？"
            except ValueError:
                return f"{i + 1}つ目の式で合っていますか？"
    return ""


def _split_rows(text: str) -> list[str]:
    t = _prep(text)
    parts = re.split(r"\s/\s|\\\\|\n|;|\]\s*,?\s*\[|\)\s*,?\s*\(", t)
    return [x for x in parts if _NUM_TOKEN.search(x)]


def _check_digits(p: ExtractedProblem, text: str) -> str | None:
    """None：一致。文字列：確認の文。"""
    text = re.sub(r"\d+(?:\.\d+)?\s*(?:°|度)", " ", text)  # 「90°回転の行列 […]」の 90 は成分ではない
    # 「定理3.1 みたいに」「0 が多い列」「2 行目」の数も成分ではない（読み取りの確認を求めていた）
    text = re.sub(r"(?:定理|例題|例|問|系|定義|付録)\s*[A-Z]?\s*\d+(?:\.\d+)*", " ", text)
    text = re.sub(r"\d+\s*(?:が多い|が少ない|個|行目|列目|次元|次の|乗)", " ", text)
    text = re.sub(r"(?:全部|すべて|全て|みんな)\s*(?:が\s*)?\d+", " ", text)  # 「右上が全部0のブロック」
    if p.operation == "solve" and "=" in _prep(text):
        res = _check_equations(p, text)
        if res is not None:
            return res or None
    got, _exps = text_numbers(text)                  # A^5 の 5（べき）は成分に数えない
    rows = [(name, i, row) for name, M in p.matrices.items() for i, row in enumerate(M)]
    rows += [(name, -1, list(v)) for name, v in p.vectors.items()]
    want: Counter = Counter()
    for _, _, row in rows:
        for x in row:
            want.update(_entry_numbers(x))
    for v in p.params.values():
        for tok in _entry_numbers(v):
            if got[tok] > want[tok]:
                got[tok] -= 1
    if p.operation == "solve" and "=" in _prep(text):
        # 方程式として読めなかった：係数の 1・0 は書かれないことが多いので、符号と 0・±1 を除いて比べる
        strip = lambda c: Counter({k.lstrip("-"): 0 for k in c}) + Counter(  # noqa: E731
            [k.lstrip("-") for k, n in c.items() for _ in range(n) if k.lstrip("-") not in ("0", "1")])
        if strip(got) == strip(want):
            return None
        return _first_bad_row(p, rows, strip(want) - strip(got), sign_free=True) or \
            "読み取った連立方程式で合っていますか？"
    if +got == +want:
        return None
    # 読み取った成分の数はすべて文にあり、文に余る数が 2 個以下（「内積を出したら −1」「大きさ1」など）なら確認しない。
    # 確認で止めると質問に答えないまま終わっていた（3 つ目の 60 問）。読み取った行列は回答の上に表示される
    if not +(want - got) and sum((+(got - want)).values()) <= 2:
        return None
    # 「1 1/4 1」の "/" は分数か行の区切りか決まらない：区切りとして読んで一致すれば良しとする
    alt, _ = text_numbers(re.sub(r"(?<=\d)/(?=\d)", " / ", _prep(text)))
    for v in p.params.values():
        for tok in _entry_numbers(v):
            if alt[tok] > want[tok]:
                alt[tok] -= 1
    if +alt == +want:
        return None
    # 行に分けて書いてあれば、行ごとに比べて最初に違う行を指す
    single = [(n, i, r) for n, i, r in rows if n == (main_matrix(p) or ("", []))[0]]
    text_rows = _split_rows(text)
    if single and len(text_rows) == len(single) and len(rows) == len(single):
        for (name, i, row), tr in zip(single, text_rows):
            tr_nums, _ = text_numbers(tr)
            row_nums = Counter(t for x in row for t in _entry_numbers(x))
            if +tr_nums != +row_nums:
                return _row_hint(p, name, i, row)
    return _first_bad_row(p, rows, want - got) or _first_bad_row(p, rows, got - want, any_row=True) \
        or "読み取った行列で合っていますか？"


def _first_bad_row(p, rows, surplus: Counter, sign_free: bool = False, any_row: bool = False) -> str | None:
    if not surplus:
        return None
    for name, i, row in rows:
        vals = [t.lstrip("-") if sign_free else t for x in row for t in _entry_numbers(x)]
        if any_row:
            # 入力にだけある数：符号ちがいの成分を持つ行を探す
            flip = {(v[1:] if v.startswith("-") else "-" + v) for v in surplus}
            if any(v in flip for v in vals):
                return _row_hint(p, name, i, row)
            continue
        if any(v in surplus for v in vals):
            return _row_hint(p, name, i, row)
    return None


# ---------------------------------------------------------------------------
# 公開する関数
# ---------------------------------------------------------------------------

def validate_extraction(problem: ExtractedProblem, input_text: str | None, *, max_size: int = 6) -> ExtractionCheck:
    """書き出しの検証。input_text が None（行列の入力欄から来た）なら数字の照合はしない。"""
    issues: list[ExtractionIssue] = []
    shape_ok = _shape_issues(problem, issues)
    if problem.operation != "unsupported":
        _requirements(problem, issues, max_size)
    hint = ""
    if input_text is not None and shape_ok and problem.operation != "unsupported" and \
            (problem.matrices or problem.vectors):
        bad = _check_digits(problem, input_text)
        if bad:
            issues.append(ExtractionIssue(code="digits_mismatch", detail="入力の数字と書き出した成分が一致しません"))
            hint = bad
    needs = any(i.code in CONFIRM_CODES for i in issues)
    return ExtractionCheck(ok=not issues, issues=issues, needs_confirmation=needs,
                           confirmation_hint=hint if needs else "")


def _canon_entry(x) -> str:
    try:
        return fmt(parse_entry(x))
    except ValueError:
        return unicodedata.normalize("NFKC", str(x)).strip()


def _canonical(p: ExtractedProblem) -> dict:
    return {
        "operation": p.operation,
        "matrices": {k: [[_canon_entry(x) for x in r] for r in M] for k, M in sorted(p.matrices.items())},
        "vectors": {k: [_canon_entry(x) for x in v] for k, v in sorted(p.vectors.items())},
        "params": {k: _canon_entry(v) for k, v in sorted(p.params.items())},
        "method_hint": (p.method_hint or "").strip().lower() or None,
    }


def _diff_hint(a: dict, b: dict, pa: ExtractedProblem) -> str:
    if a["operation"] != b["operation"]:
        return f"{OP_JA.get(a['operation'], a['operation'])}を求める問題で合っていますか？"
    many = len(a["matrices"]) + len(a["vectors"]) > 1
    for name, M in a["matrices"].items():
        N = b["matrices"].get(name)
        if N is None or _dims(M) != _dims(N):
            r, c = _dims(M)
            return f"{'行列 ' + name + ' は ' if many or name != 'A' else ''}{r}×{c} の行列で合っていますか？"
        for i, (r1, r2) in enumerate(zip(M, N)):
            if r1 != r2:
                return _row_hint(pa, name, i, pa.matrices[name][i])
    for name, v in a["vectors"].items():
        if b["vectors"].get(name) != v:
            return _row_hint(pa, name, -1, pa.vectors[name])
    for name in b["matrices"]:
        if name not in a["matrices"]:
            return f"行列 {name} はありませんか？"
    if a["params"] != b["params"]:
        return "、".join(f"{k} = {v}" for k, v in a["params"].items()) + " で合っていますか？"
    return "読み取った問題で合っていますか？"


def vote(problems: list[ExtractedProblem]) -> tuple[ExtractedProblem | None, ExtractionCheck]:
    """数を正規化して多数決。過半数があればその書き出し（最初のもの）を返す。

    過半数がない：いちばん多い候補（同数なら先のもの）を返し、votes_disagree・needs_confirmation=True、
    その候補と次の候補が最初に違う所を確認の文にする（「3行目は (2, −1, 4) で合っていますか？」）。
    空のリストなら (None, missing_object)。
    """
    if not problems:
        return None, ExtractionCheck(ok=False, issues=[ExtractionIssue(code="missing_object", detail="書き出しがありません")])
    keys = [json.dumps(_canonical(p), sort_keys=True, ensure_ascii=False) for p in problems]
    counts = Counter(keys)
    order = sorted(counts, key=lambda k: (-counts[k], keys.index(k)))
    top = order[0]
    first = problems[keys.index(top)]
    if counts[top] * 2 > len(problems):
        return first, ExtractionCheck(ok=True)
    second = order[1]
    hint = _diff_hint(json.loads(top), json.loads(second), first)
    detail = f"{len(problems)} 回の書き出しが {len(counts)} 通りに割れました（最多 {counts[top]} 回）"
    return first, ExtractionCheck(ok=False, issues=[ExtractionIssue(code="votes_disagree", detail=detail)],
                                  needs_confirmation=True, confirmation_hint=hint)
