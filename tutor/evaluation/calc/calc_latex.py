r"""Parse the LaTeX used in the textbook markdown into matrices, linear systems and vectors.

The markdown escapes row separators, so a row break appears as ``\\\\`` (sometimes ``\\\``);
entries may be wrapped in braces (``{ - 1}``) or written as ``\\frac{9}{{13}}``.
"""
from __future__ import annotations

import re
from fractions import Fraction

import sympy as sp

from calc_gold import VAR_NAMES, sstr

MATRIX_ENVS = ("pmatrix", "vmatrix", "bmatrix", "matrix", "array")
_ENV_RE = re.compile(r"\\begin\s*\{(pmatrix|vmatrix|bmatrix|matrix|array|cases)\}")
_ROW_SPLIT = re.compile(r"\\{2,}")
_FULLWIDTH = str.maketrans("０１２３４５６７８９－＋．／", "0123456789-+./")


def find_envs(text: str) -> list[tuple[str, str]]:
    """All ``\\begin{env} ... \\end{env}`` blocks in order: ``[(env, body), ...]`` (non-nested scan)."""
    out: list[tuple[str, str]] = []
    pos = 0
    while True:
        m = _ENV_RE.search(text, pos)
        if not m:
            return out
        env = m.group(1)
        start = m.end()
        if env == "array":
            # skip the column spec {cc|c} or {*{20}{c}}
            spec = re.match(r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}", text[start:])
            if spec:
                start += spec.end()
        end_re = re.compile(r"\\end\s*\{" + env + r"\}")
        e = end_re.search(text, start)
        if not e:
            return out
        out.append((env, text[start:e.start()]))
        pos = e.end()


def _strip_braces(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"\{\s*\{([^{}]*)\}\s*\}", r"{\1}", s)
    return s


def latex_to_expr_text(s: str) -> str:
    """LaTeX scalar -> sympy-parsable text (no evaluation)."""
    s = s.translate(_FULLWIDTH).replace("−", "-")
    s = re.sub(r"\\(displaystyle|left|right|,|;|quad|qquad|!|\s)", " ", s)
    s = s.replace("\\cdot", "*").replace("\\times", "*")
    s = _strip_braces(s)
    for _ in range(5):
        s = re.sub(r"\\d?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"((\1)/(\2))", s)
        s = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", s)
    s = re.sub(r"\\sqrt\s*(\d+)", r"sqrt(\1)", s)
    s = s.replace("{", "(").replace("}", ")")
    s = re.sub(r"(?<![a-zA-Z])i(?![a-zA-Z])", "I", s)
    return s.strip()


def parse_entry(s: str) -> str:
    """One numeric matrix entry -> canonical string. Raises ValueError for symbols/ellipsis."""
    t = latex_to_expr_text(s)
    if not t:
        raise ValueError("empty entry")
    if re.search(r"\\|dots|[a-zA-HJ-Z]", t.replace("sqrt", "")):
        raise ValueError(f"non-numeric entry: {s!r}")
    t = re.sub(r"(\d)\s*\(", r"\1*(", t)
    return sstr(sp.sympify(t, rational=True))


def parse_matrix_body(body: str) -> list[list[str]]:
    rows = []
    for raw in _ROW_SPLIT.split(body):
        raw = raw.strip()
        if not raw:
            continue
        cells = [c for c in raw.split("&")]
        cells = [c.replace("|", " ") for c in cells]
        cells = [c for c in cells if c.strip() != ""]
        rows.append([parse_entry(c) for c in cells])
    if not rows:
        raise ValueError("empty matrix")
    width = len(rows[0])
    if any(len(r) != width for r in rows):
        raise ValueError(f"ragged matrix: {[len(r) for r in rows]}")
    return rows


def matrices_in(text: str) -> list[list[list[str]]]:
    """Every numeric matrix in ``text`` (in order). Non-numeric ones are skipped."""
    out = []
    for env, body in find_envs(text):
        if env == "cases":
            continue
        try:
            out.append(parse_matrix_body(body))
        except (ValueError, sp.SympifyError, TypeError):
            continue
    return out


def _implicit_mul(s: str) -> str:
    s = re.sub(r"(\d|\))\s*([a-zA-Z(])", r"\1*\2", s)
    return s


def parse_linear_system(body: str) -> tuple[list[list[str]], list[str], list[str]]:
    """Body of ``\\begin{cases}`` -> (coefficients, rhs, variable names in column order)."""
    eqs = []
    for raw in _ROW_SPLIT.split(body):
        raw = raw.strip()
        if raw.startswith("{") and raw.endswith("}"):
            raw = raw[1:-1].strip()
        if not raw or "=" not in raw:
            continue
        eqs.append(raw)
    if not eqs:
        raise ValueError("no equations")
    exprs = []
    order: list[str] = []
    for eq in eqs:
        lhs, rhs = eq.split("=", 1)
        lt = _implicit_mul(latex_to_expr_text(lhs))
        rt = _implicit_mul(latex_to_expr_text(rhs))
        for name in re.findall(r"[a-zA-Z]\w*", lt + " " + rt):
            if name not in order and name not in ("sqrt", "I"):
                order.append(name)
        exprs.append((sp.sympify(lt, rational=True), sp.sympify(rt, rational=True)))
    if set(order) <= set(VAR_NAMES):
        order = [v for v in VAR_NAMES if v in order]
    syms = [sp.Symbol(n) for n in order]
    coeffs, rhs = [], []
    for lt, rt in exprs:
        e = sp.expand(lt - rt)
        row = []
        for s in syms:
            c = e.coeff(s)
            if c.free_symbols:
                raise ValueError("non-linear equation")
            row.append(sstr(c))
        const = e.subs({s: 0 for s in syms})
        if const.free_symbols:
            raise ValueError("non-linear equation")
        coeffs.append(row)
        rhs.append(sstr(-const))
    return coeffs, rhs, order


def systems_in(text: str) -> list[tuple[list[list[str]], list[str], list[str]]]:
    out = []
    for env, body in find_envs(text):
        if env != "cases":
            continue
        try:
            out.append(parse_linear_system(body))
        except (ValueError, sp.SympifyError, TypeError):
            continue
    return out


_TUPLE_RE = re.compile(r"\(\s*(-?\s*\d+(?:\s*,\s*-?\s*\d+){1,3})\s*\)")


def tuples_in(text: str) -> list[list[str]]:
    """Row-vector tuples such as ``(3, 1)`` or ``(2, 4, 4)`` (integers only)."""
    out = []
    for m in _TUPLE_RE.finditer(text.translate(_FULLWIDTH)):
        out.append([str(int(x.replace(" ", ""))) for x in m.group(1).split(",")])
    return out


def named_tuples_in(text: str) -> dict[str, list[str]]:
    """``\\mathbb{a} = (3, 1)`` -> {"a": ["3", "1"]} (only numeric tuples)."""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"\\mathbb\{(\w)\}\s*=\s*\(([^()]*)\)", text):
        try:
            vals = [str(int(x.strip().replace(" ", ""))) for x in m.group(2).split(",")]
        except ValueError:
            continue
        out.setdefault(m.group(1), vals)
    return out


# --------------------------------------------------------------- numbers in free text
_NUM_TOKEN = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?:\s*/\s*(\d+))?")


def numbers_in_latex(text: str) -> set[Fraction]:
    """Absolute values of the numbers written in a LaTeX/markdown passage (fractions included)."""
    t = latex_to_expr_text(text)
    out: set[Fraction] = set()
    for a, b in re.findall(r"\(\(([\d.]+)\)/\(([\d.]+)\)\)", t):
        try:
            out.add(abs(Fraction(a) / Fraction(b)))
        except (ValueError, ZeroDivisionError):
            pass
    for m in _NUM_TOKEN.finditer(t):
        try:
            v = Fraction(m.group(1))
            out.add(abs(v))
            if m.group(2):
                out.add(abs(v / Fraction(m.group(2))))
        except (ValueError, ZeroDivisionError):
            pass
    return out
