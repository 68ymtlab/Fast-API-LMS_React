"""Mathematically correct answer comparison for the calculation evaluation.

- det / rank / inner / norm: scalar equality (exact; a decimal is accepted only within 1e-9)
- inverse / rref / transpose / product / power: exact matrix equality
- cross: exact vector equality
- independence: the yes/no verdict
- eigen: eigenvalues as a multiset; eigenvectors by span equality of each eigenspace
- solve: solution-set equality (unique vector / "none" / particular + span for infinitely many)
- diagonalize: P invertible, D diagonal and P^{-1} A P = D (so diag(D) is the eigenvalue multiset);
  "not diagonalizable" must match the gold verdict

Also: ``parse_final_answer`` (the ``最終答え: {json}`` line of a free-text LLM answer),
``normalize_candidate`` (accepts the key aliases an engine or an LLM may use),
``compare_extraction`` (extracted problem vs gold problem, with an error type) and the
"numbers not in the reference values" checks.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)

from calc_gold import column_matrix, independence_vectors, main_matrix, mat, system_parts, to_sym
from calc_latex import latex_to_expr_text

_TRANSFORMS = standard_transformations + (implicit_multiplication_application, convert_xor)
_FW = str.maketrans("０１２３４５６７８９－＋．／，（）", "0123456789-+./,()")
_MINUS = re.compile(r"[ー−–—‐﹣]")
_ALLOWED_NAMES = {"sqrt", "I"}


class ParseError(ValueError):
    pass


@dataclass
class Verdict:
    correct: bool
    reason: str = ""

    def __bool__(self) -> bool:  # pragma: no cover - convenience
        return self.correct


# ------------------------------------------------------------------ scalars / matrices
def normalize_text(s: str) -> str:
    s = s.translate(_FW)
    s = _MINUS.sub("-", s)
    return s


def parse_scalar(x: Any) -> sp.Expr:
    """Number written by an engine or an LLM -> sympy value. Only numbers, + - * / ^ ( ),
    sqrt / √ / \\sqrt, \\frac and the imaginary unit are accepted."""
    if isinstance(x, bool) or x is None:
        raise ParseError(f"not a number: {x!r}")
    if isinstance(x, int):
        return sp.Integer(x)
    if isinstance(x, float):
        return sp.Float(x)
    if isinstance(x, sp.Basic):
        return x
    if not isinstance(x, str):
        raise ParseError(f"not a number: {x!r}")
    t = normalize_text(x).strip().strip("$").strip()
    if not t:
        raise ParseError("empty")
    t = re.sub(r"√\s*\(", "sqrt(", t)
    t = re.sub(r"√\s*\{([^{}]*)\}", r"sqrt(\1)", t)
    t = re.sub(r"√\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", t)
    t = latex_to_expr_text(t)
    t = t.replace("×", "*").replace("·", "*").replace("・", "*").replace("^", "**")
    if not re.fullmatch(r"[0-9A-Za-z_+\-*/().\s]*", t):
        raise ParseError(f"unexpected characters in {x!r}")
    names = set(re.findall(r"[A-Za-z_]+", t))
    if not names <= _ALLOWED_NAMES:
        raise ParseError(f"unexpected names {sorted(names - _ALLOWED_NAMES)} in {x!r}")
    try:
        v = parse_expr(t, local_dict={"sqrt": sp.sqrt, "I": sp.I}, global_dict={"Integer": sp.Integer,
                       "Float": sp.Float, "Rational": sp.Rational, "Symbol": sp.Symbol, "Mul": sp.Mul,
                       "Add": sp.Add, "Pow": sp.Pow}, transformations=_TRANSFORMS, evaluate=True)
    except Exception as exc:  # noqa: BLE001
        raise ParseError(f"cannot parse {x!r}: {exc}") from exc
    if not isinstance(v, sp.Expr) or v.free_symbols:
        raise ParseError(f"not a number: {x!r}")
    return v


def scalars_equal(a: Any, b: Any) -> bool:
    try:
        x, y = parse_scalar(a), parse_scalar(b)
    except ParseError:
        return False
    if x.has(sp.Float) or y.has(sp.Float):
        xv, yv = complex(sp.N(x, 30)), complex(sp.N(y, 30))
        return abs(xv - yv) <= 1e-9 * max(1.0, abs(yv))
    return sp.simplify(x - y) == 0


def parse_matrix(x: Any) -> sp.Matrix:
    if isinstance(x, sp.MatrixBase):
        return sp.Matrix(x)
    if isinstance(x, str):
        try:
            x = json.loads(normalize_text(x))
        except json.JSONDecodeError as exc:
            raise ParseError(f"matrix is not JSON: {x[:60]!r}") from exc
    if not isinstance(x, list) or not x:
        raise ParseError("matrix must be a non-empty list of rows")
    if not all(isinstance(r, list) for r in x):
        raise ParseError("matrix rows must be lists")
    width = len(x[0])
    if width == 0 or any(len(r) != width for r in x):
        raise ParseError("ragged matrix")
    return sp.Matrix([[parse_scalar(v) for v in r] for r in x])


def parse_vector(x: Any) -> sp.Matrix:
    if isinstance(x, dict):
        x = list(x.values())
    if isinstance(x, list) and x and all(isinstance(r, list) and len(r) == 1 for r in x):
        x = [r[0] for r in x]
    if not isinstance(x, list) or not x or any(isinstance(v, (list, dict)) for v in x):
        raise ParseError("vector must be a flat list")
    return sp.Matrix([parse_scalar(v) for v in x])


def matrices_equal(a: sp.Matrix, b: sp.Matrix) -> bool:
    if a.shape != b.shape:
        return False
    return all(scalars_equal(x, y) for x, y in zip(a, b))


def span_equal(gold: list[sp.Matrix], cand: list[sp.Matrix]) -> bool:
    """Same subspace: rank(G) = rank(C) = rank([G | C])."""
    if not gold and not cand:
        return True
    if not gold or not cand:
        return False
    g = sp.Matrix.hstack(*gold)
    c = sp.Matrix.hstack(*cand)
    if g.rows != c.rows:
        return False
    rg, rc = g.rank(simplify=True), c.rank(simplify=True)
    return rg == rc == sp.Matrix.hstack(g, c).rank(simplify=True)


def in_span(vec: sp.Matrix, basis: list[sp.Matrix]) -> bool:
    if all(sp.simplify(x) == 0 for x in vec):
        return True
    if not basis:
        return False
    g = sp.Matrix.hstack(*basis)
    return g.rank(simplify=True) == sp.Matrix.hstack(g, vec).rank(simplify=True)


# ------------------------------------------------------------------ candidate normalization
_ALIASES: dict[str, tuple[str, ...]] = {
    "det": ("det", "determinant", "value", "answer"),
    "rank": ("rank", "answer", "value"),
    "inverse": ("inverse", "inv", "A_inv", "A^-1", "answer", "matrix"),
    "rref": ("rref", "reduced", "answer", "matrix"),
    "transpose": ("transpose", "At", "answer", "matrix"),
    "product": ("product", "AB", "result", "answer", "matrix"),
    "power": ("power", "result", "A^n", "An", "answer", "matrix"),
    "inner": ("inner", "dot", "value", "answer"),
    "cross": ("cross", "vector", "answer", "result"),
    "norm": ("norm", "length", "value", "answer"),
}

_TYPE_ALIASES = {
    "unique": "unique", "one": "unique", "single": "unique", "一意": "unique", "ただ1つ": "unique",
    "none": "none", "no_solution": "none", "nosolution": "none", "inconsistent": "none", "なし": "none", "解なし": "none",
    "infinite": "infinite", "infinite_solutions": "infinite", "infinitely_many": "infinite", "infinitely many": "infinite",
    "無数": "infinite", "不定": "infinite",
}

_NONE_WORDS = ("none", "null", "なし", "存在しない", "no_inverse", "does not exist", "not invertible")


def _first(d: dict, keys: tuple[str, ...]) -> tuple[bool, Any]:
    for k in keys:
        if k in d:
            return True, d[k]
    return False, None


def _to_bool(x: Any, true_words: tuple[str, ...], false_words: tuple[str, ...]) -> bool | None:
    if isinstance(x, bool):
        return x
    if isinstance(x, str):
        t = x.strip().lower()
        if any(w in t for w in false_words):
            return False
        if any(w in t for w in true_words):
            return True
    return None


def normalize_candidate(op: str, cand: Any) -> dict:
    """Map an engine ``structured`` dict or an LLM final-answer JSON to the gold layout."""
    if not isinstance(cand, dict):
        if op in _ALIASES:
            return {_ALIASES[op][0]: cand}
        return {}
    c = dict(cand)
    special = str(c.get("special_case") or "")
    if op in _ALIASES:
        found, val = _first(c, _ALIASES[op])
        out = {_ALIASES[op][0]: val if found else None}
        if op == "inverse":
            if special == "no_inverse" or (isinstance(val, str) and any(w in val.lower() for w in _NONE_WORDS)) \
                    or (found and val is None) or c.get("invertible") is False:
                out = {"inverse": None, "special_case": "no_inverse"}
        return out
    if op == "solve":
        sol = c.get("solution", c)
        if not isinstance(sol, dict):
            sol = {"type": sol}
        t = str(sol.get("type") or "").strip().lower()
        t = _TYPE_ALIASES.get(t, t)
        if not t:
            if special == "no_solution":
                t = "none"
            elif special == "infinite_solutions":
                t = "infinite"
            elif sol.get("particular") is not None:
                t = "infinite" if sol.get("basis") else "unique"
        return {"solution": {"type": t, "particular": sol.get("particular") or [], "basis": sol.get("basis") or []}}
    if op == "independence":
        for k in ("independent", "linearly_independent", "is_independent"):
            if k in c:
                b = _to_bool(c[k], ("true", "yes", "独立", "independent"), ("false", "no", "従属", "dependent"))
                return {"independent": b}
        if "dependent" in c:
            b = _to_bool(c["dependent"], ("true", "yes"), ("false", "no"))
            return {"independent": None if b is None else not b}
        found, val = _first(c, ("answer", "result", "verdict"))
        b = _to_bool(val, ("1次独立", "一次独立", "independent", "独立"), ("従属", "dependent"))
        return {"independent": b}
    if op == "eigen":
        vals = c.get("eigenvalues")
        vecs = c.get("eigenvectors") or {}
        if isinstance(vals, list) and vals and isinstance(vals[0], dict):
            # [{"value": .., "multiplicity": .., "vectors": [..]}]
            items = vals
            vals, vecs = {}, {}
            for it in items:
                key = str(it.get("value", it.get("eigenvalue")))
                vals[key] = it.get("multiplicity", it.get("mult", 1))
                if "vectors" in it or "eigenvectors" in it:
                    vecs[key] = it.get("vectors", it.get("eigenvectors"))
        return {"eigenvalues": vals, "eigenvectors": vecs}
    if op == "diagonalize":
        d = c.get("diagonalizable")
        b = _to_bool(d, ("true", "yes", "できる", "可能"), ("false", "no", "できない", "不可"))
        if b is None:
            if special == "not_diagonalizable":
                b = False
            elif c.get("P") is not None and c.get("D") is not None:
                b = True
        return {"diagonalizable": b, "P": c.get("P"), "D": c.get("D")}
    return c


# ------------------------------------------------------------------ comparison
def compare_answer(op: str, gold: dict, cand: Any, problem: dict | None = None) -> Verdict:
    """Is ``cand`` (engine structured answer or parsed LLM JSON) a correct answer? Never raises."""
    try:
        return _compare(op, gold, normalize_candidate(op, cand), problem)
    except ParseError as exc:
        return Verdict(False, f"parse: {exc}")
    except Exception as exc:  # noqa: BLE001
        return Verdict(False, f"compare_error: {type(exc).__name__}: {exc}")


def _compare(op: str, gold: dict, cand: dict, problem: dict | None) -> Verdict:
    if op in ("det", "inner", "norm"):
        v = cand.get(op)
        if v is None:
            return Verdict(False, "missing")
        return Verdict(scalars_equal(v, gold[op]), "value")
    if op == "rank":
        v = cand.get("rank")
        if v is None:
            return Verdict(False, "missing")
        return Verdict(scalars_equal(v, gold["rank"]), "value")
    if op == "inverse":
        if gold.get("inverse") is None:
            return Verdict(cand.get("inverse") is None and cand.get("special_case") == "no_inverse", "no_inverse")
        if cand.get("inverse") is None:
            return Verdict(False, "missing or said no inverse")
        return Verdict(matrices_equal(parse_matrix(cand["inverse"]), mat(gold["inverse"])), "matrix")
    if op in ("rref", "transpose", "product", "power"):
        v = cand.get(op)
        if v is None:
            return Verdict(False, "missing")
        return Verdict(matrices_equal(parse_matrix(v), mat(gold[op])), "matrix")
    if op == "cross":
        v = cand.get("cross")
        if v is None:
            return Verdict(False, "missing")
        return Verdict(matrices_equal(parse_vector(v), sp.Matrix([to_sym(x) for x in gold["cross"]])), "vector")
    if op == "independence":
        if cand.get("independent") is None:
            return Verdict(False, "missing")
        return Verdict(bool(cand["independent"]) == bool(gold["independent"]), "verdict")
    if op == "solve":
        return compare_solution(gold["solution"], cand["solution"])
    if op == "eigen":
        return compare_eigen(gold, cand)
    if op == "diagonalize":
        if problem is None:
            raise ValueError("diagonalize comparison needs the problem (matrix A)")
        return compare_diagonalization(main_matrix(problem), gold, cand)
    return Verdict(False, f"unknown operation {op}")


def compare_solution(gold: dict, cand: dict) -> Verdict:
    gt, ct = gold["type"], cand.get("type")
    if gt != ct:
        return Verdict(False, f"type {ct} != {gt}")
    if gt == "none":
        return Verdict(True, "none")
    gp = parse_vector(gold["particular"])
    if not cand.get("particular"):
        return Verdict(False, "missing particular solution")
    cp = parse_vector(cand["particular"])
    if cp.rows != gp.rows:
        return Verdict(False, "length")
    if gt == "unique":
        return Verdict(matrices_equal(cp, gp), "vector")
    gb = [parse_vector(b) for b in gold["basis"]]
    cb = [parse_vector(b) for b in cand.get("basis") or []]
    if any(b.rows != gp.rows for b in cb):
        return Verdict(False, "basis length")
    if not span_equal(gb, cb):
        return Verdict(False, "span differs")
    return Verdict(in_span(cp - gp, gb), "particular in solution set")


def _match_key(key: Any, keys: list[sp.Expr]) -> sp.Expr | None:
    try:
        v = parse_scalar(key)
    except ParseError:
        return None
    for k in keys:
        if scalars_equal(v, k):
            return k
    return None


def _cand_eigenvalues(vals: Any) -> Counter | None:
    out: Counter = Counter()
    if isinstance(vals, dict):
        for k, m in vals.items():
            try:
                mult = int(parse_scalar(m)) if not isinstance(m, int) else m
            except (ParseError, TypeError):
                return None
            out[parse_scalar(k)] += mult
        return out
    if isinstance(vals, list):
        for k in vals:
            out[parse_scalar(k)] += 1
        return out
    return None


def compare_eigen(gold: dict, cand: dict) -> Verdict:
    gvals = {to_sym(k): int(m) for k, m in gold["eigenvalues"].items()}
    cvals = _cand_eigenvalues(cand.get("eigenvalues"))
    if not cvals:
        return Verdict(False, "missing eigenvalues")
    keys = list(gvals)
    merged: Counter = Counter()
    for v, m in cvals.items():
        k = _match_key(v, keys)
        if k is None:
            return Verdict(False, f"eigenvalue {v} not in gold")
        merged[k] += m
    if dict(merged) != gvals:
        return Verdict(False, "eigenvalue multiset differs")
    gvecs = gold.get("eigenvectors") or {}
    if not gvecs:
        return Verdict(True, "eigenvalues")
    cvecs = cand.get("eigenvectors") or {}
    if not isinstance(cvecs, dict):
        return Verdict(False, "eigenvectors must be a dict")
    by_key: dict[sp.Expr, list[sp.Matrix]] = {}
    for k, vs in cvecs.items():
        mk = _match_key(k, keys)
        if mk is None:
            return Verdict(False, f"eigenvector key {k} not an eigenvalue")
        if isinstance(vs, list) and vs and not isinstance(vs[0], (list, dict)):
            vs = [vs]
        by_key.setdefault(mk, []).extend(parse_vector(v) for v in (vs or []))
    for k_str, basis in gvecs.items():
        k = to_sym(k_str)
        gb = [sp.Matrix([to_sym(x) for x in b]) for b in basis]
        if not span_equal(gb, by_key.get(k, [])):
            return Verdict(False, f"eigenspace of {k_str} differs")
    return Verdict(True, "eigenvalues and eigenspaces")


def compare_diagonalization(a: sp.Matrix, gold: dict, cand: dict) -> Verdict:
    if not gold["diagonalizable"]:
        return Verdict(cand.get("diagonalizable") is False, "not diagonalizable")
    if cand.get("diagonalizable") is False:
        return Verdict(False, "said not diagonalizable")
    if cand.get("P") is None or cand.get("D") is None:
        return Verdict(False, "missing P or D")
    p, d = parse_matrix(cand["P"]), parse_matrix(cand["D"])
    n = a.rows
    if p.shape != (n, n) or d.shape != (n, n):
        return Verdict(False, "shape")
    if any(sp.simplify(d[i, j]) != 0 for i in range(n) for j in range(n) if i != j):
        return Verdict(False, "D not diagonal")
    if sp.simplify(p.det()) == 0:
        return Verdict(False, "P singular")
    if sp.simplify(p.inv() * a * p - d) != sp.zeros(n, n):
        return Verdict(False, "P^-1 A P != D")
    gd = Counter(sp.nsimplify(to_sym(gold["D"][i][i])) for i in range(n))
    cd = Counter(sp.nsimplify(sp.simplify(d[i, i])) for i in range(n))
    return Verdict(gd == cd, "P^-1 A P = D")


# ------------------------------------------------------------------ final answer parsing
FINAL_MARK = "最終答え"


def _balanced_json(text: str, start: int) -> str | None:
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _loads_lenient(blob: str) -> Any:
    try:
        return json.loads(blob)
    except json.JSONDecodeError:
        pass
    fixed = re.sub(r",\s*([}\]])", r"\1", blob)
    fixed = re.sub(r"\bTrue\b", "true", re.sub(r"\bFalse\b", "false", re.sub(r"\bNone\b", "null", fixed)))
    if "'" in fixed and '"' not in fixed:
        fixed = fixed.replace("'", '"')
    return json.loads(fixed)


def parse_final_answer(text: str) -> dict | None:
    """The JSON after the last ``最終答え:`` marker (falls back to the last JSON object in the text)."""
    if not text:
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    idx = text.rfind(FINAL_MARK)
    candidates = []
    if idx >= 0:
        j = text.find("{", idx)
        if j >= 0:
            candidates.append(_balanced_json(text, j))
    # fallback: last balanced JSON object anywhere
    for m in reversed(list(re.finditer(r"\{", text))):
        blob = _balanced_json(text, m.start())
        if blob and blob.count("{") >= 1:
            candidates.append(blob)
            break
    for blob in candidates:
        if not blob:
            continue
        try:
            v = _loads_lenient(blob)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(v, dict):
            return v
    return None


# ------------------------------------------------------------------ numbers not in the reference
_NUM = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?:\s*/\s*(\d+))?")


def numbers_in_text(text: str) -> set[Fraction]:
    """Absolute values of the numbers written in ``text`` (fractions a/b also as a/b)."""
    t = normalize_text(str(text))
    t = latex_to_expr_text(t) if "\\" in t else t
    out: set[Fraction] = set()
    for a, b in re.findall(r"\(\(([\d.]+)\)/\(([\d.]+)\)\)", t):
        try:
            out.add(abs(Fraction(a) / Fraction(b)))
        except (ValueError, ZeroDivisionError):
            pass
    for m in _NUM.finditer(t):
        try:
            v = Fraction(m.group(1))
        except ValueError:
            continue
        if m.group(2):
            try:
                out.add(abs(v / Fraction(m.group(2))))
            except ZeroDivisionError:
                pass
        else:
            out.add(abs(v))
    return out


def reference_numbers(values: list[Any]) -> set[Fraction]:
    """Numbers that may appear: every token of the reference strings plus their exact values."""
    out: set[Fraction] = set()
    for v in values:
        s = str(v)
        out |= numbers_in_text(s)
        try:
            x = parse_scalar(s)
            if x.is_Rational:
                out.add(abs(Fraction(int(x.p), int(x.q))))
        except ParseError:
            pass
    return out


def unsupported_numbers(text_or_values: Any, allowed: list[Any]) -> list[str]:
    """Numbers in ``text_or_values`` (a string, or a list/dict of answer values) not among ``allowed``.

    Signs are ignored (``-3`` is supported by ``3``) so that tokenization of ``a-3`` cannot create
    false alarms; 0 and 1 are always allowed (coefficients, indices)."""
    if isinstance(text_or_values, (list, dict)):
        text = json.dumps(text_or_values, ensure_ascii=False)
    else:
        text = str(text_or_values or "")
    ref = reference_numbers(allowed) | {Fraction(0), Fraction(1)}
    bad = sorted(numbers_in_text(text) - ref)
    return [str(b) for b in bad]


def determined_part(op: str, cand: Any) -> Any:
    """The part of an answer that is uniquely determined (used for the unsupported-number check).

    Eigenvectors, the basis / particular solution of an infinite solution set and the matrix P of a
    diagonalization may be scaled or chosen freely, so their numbers are not compared with the gold."""
    c = normalize_candidate(op, cand)
    if op == "eigen":
        vals = c.get("eigenvalues")
        return list(vals.items()) if isinstance(vals, dict) else vals
    if op == "solve":
        sol = c.get("solution") or {}
        return sol.get("particular") if sol.get("type") == "unique" else []
    if op == "diagonalize":
        d = c.get("D")
        if isinstance(d, list) and all(isinstance(r, list) for r in d):
            return [r[i] for i, r in enumerate(d) if i < len(r)]
        return []
    if op == "independence":
        return []
    return c


# ------------------------------------------------------------------ extraction exact match
def canonical_problem(problem: dict) -> dict:
    """Problem -> operation + the objects that define the computation (layout-independent)."""
    op = problem.get("operation")
    out: dict[str, Any] = {"operation": op}
    mats = problem.get("matrices") or {}
    vecs = problem.get("vectors") or {}
    if op == "solve":
        a, b = system_parts(problem)
        out["M"] = a.row_join(b)
    elif op == "independence":
        out["M"] = column_matrix(independence_vectors(problem))
    elif op in ("inner", "cross", "norm"):
        names = list(vecs)
        out["vecs"] = [sp.Matrix([to_sym(x) for x in vecs[n]]) for n in names[: 1 if op == "norm" else 2]]
    elif op == "product":
        out["A"] = mat(mats["A"])
        out["B"] = mat(mats["B"])
    else:
        out["M"] = main_matrix(problem)
        if op == "power":
            out["n"] = str((problem.get("params") or {}).get("n", "")).strip()
    return out


def _mat_error(g: sp.Matrix, c: sp.Matrix) -> str | None:
    if g.shape == c.shape and matrices_equal(g, c):
        return None
    if g.T.shape == c.shape and matrices_equal(g.T, c):
        return "transpose"
    if g.shape != c.shape:
        return "size"
    if all(scalars_equal(abs(parse_scalar(x)), abs(parse_scalar(y))) for x, y in zip(g, c)):
        return "sign"
    return "transcription"


def compare_extraction(gold: dict, cand: dict | None) -> tuple[bool, str]:
    """(exact_match, error_type). error_type is "" | operation | size | transpose | sign | transcription | missing | invalid."""
    if cand is None:
        return False, "missing"
    if hasattr(cand, "model_dump"):
        cand = cand.model_dump()
    if cand.get("operation") != gold.get("operation"):
        return False, "operation"
    try:
        g = canonical_problem(gold)
        c = canonical_problem(cand)
    except Exception:  # noqa: BLE001
        return False, "invalid"
    for key in ("M", "A", "B"):
        if key in g:
            err = _mat_error(g[key], c.get(key)) if c.get(key) is not None else "missing"
            if err:
                return False, err
    if "vecs" in g:
        if len(c.get("vecs", [])) != len(g["vecs"]):
            return False, "size"
        for gv, cv in zip(g["vecs"], c["vecs"]):
            err = _mat_error(gv, cv)
            if err and err != "transpose":
                return False, err
    if "n" in g and g["n"] != c.get("n"):
        return False, "transcription"
    return True, ""
