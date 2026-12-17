"""Gold answers and property classes for the calculation evaluation set.

The reference answers here are computed with sympy directly and do NOT use
``calc.engine`` so that the gold stays independent of the system under test.

Problems are plain dicts with the same shape as ``calc.schema.ExtractedProblem``:
``{"operation": ..., "matrices": {...}, "vectors": {...}, "params": {...}}``.

Canonical layout used by this evaluation (the engine accepts the same layout):
- det / inverse / rank / rref / eigen / diagonalize / transpose: matrices["A"]
- power: matrices["A"], params["n"]
- product: matrices["A"], matrices["B"] (the answer is AB)
- solve: matrices["A"] (coefficients), vectors["b"] (right-hand side)
- independence: matrices["vectors"] = list of vectors (each one is a column vector)
- inner / cross: vectors["a"], vectors["b"]
- norm: vectors["a"]
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

import sympy as sp

VAR_NAMES = ["x", "y", "z", "w"]

OPERATIONS = [
    "det", "inverse", "solve", "rank", "rref", "independence", "eigen",
    "diagonalize", "power", "product", "transpose", "inner", "cross", "norm",
]


# ---------------------------------------------------------------- conversions
def to_sym(value: Any) -> sp.Expr:
    """Entry string (``"3"``, ``"-2/5"``, ``"0.5"``, ``"sqrt(2)"``) -> exact sympy value."""
    if isinstance(value, sp.Basic):
        return value
    if isinstance(value, bool):
        raise ValueError("bool is not a number")
    if isinstance(value, int):
        return sp.Integer(value)
    if isinstance(value, float):
        return sp.nsimplify(value, rational=True)
    text = str(value).strip()
    if not text:
        raise ValueError("empty entry")
    return sp.nsimplify(sp.sympify(text, rational=True))


def sstr(value: Any) -> str:
    """Canonical string of an exact value (``"-2/5"``, ``"sqrt(5)"``, ``"1 + 2*I"``)."""
    expr = sp.nsimplify(sp.simplify(to_sym(value)))
    return str(expr)


def mat(rows: list[list[Any]]) -> sp.Matrix:
    return sp.Matrix([[to_sym(v) for v in row] for row in rows])


def mat_str(m: sp.Matrix) -> list[list[str]]:
    return [[sstr(m[i, j]) for j in range(m.cols)] for i in range(m.rows)]


def vec_str(v) -> list[str]:
    return [sstr(x) for x in list(v)]


def shape_str(rows: int, cols: int) -> str:
    return f"{rows}x{cols}"


# ---------------------------------------------------------------- problem helpers
def main_matrix(problem: dict) -> sp.Matrix:
    mats = problem.get("matrices") or {}
    if "A" in mats:
        return mat(mats["A"])
    if mats:
        return mat(next(iter(mats.values())))
    raise ValueError("problem has no matrix")


def system_parts(problem: dict) -> tuple[sp.Matrix, sp.Matrix]:
    mats = problem.get("matrices") or {}
    vecs = problem.get("vectors") or {}
    if "Ab" in mats:
        ab = mat(mats["Ab"])
        return ab[:, :-1], ab[:, -1]
    a = mat(mats["A"])
    if "b" in vecs:
        b = sp.Matrix([to_sym(v) for v in vecs["b"]])
    elif "b" in mats:
        b = mat(mats["b"])
        if b.rows == 1 and a.rows != 1:
            b = b.T
    else:
        raise ValueError("solve problem without b")
    return a, b


def independence_vectors(problem: dict) -> list[list[Any]]:
    mats = problem.get("matrices") or {}
    if "vectors" in mats:
        return list(mats["vectors"])
    vecs = problem.get("vectors") or {}
    return [list(v) for v in vecs.values()]


def column_matrix(vectors: list[list[Any]]) -> sp.Matrix:
    cols = [sp.Matrix([to_sym(x) for x in v]) for v in vectors]
    return sp.Matrix.hstack(*cols)


def problem_size(problem: dict) -> str:
    op = problem["operation"]
    if op in ("inner", "cross", "norm"):
        v = next(iter((problem.get("vectors") or {}).values()))
        return f"R{len(v)}"
    if op == "independence":
        vs = independence_vectors(problem)
        return f"{len(vs)}vec_R{len(vs[0])}"
    if op == "solve":
        a, _ = system_parts(problem)
        return shape_str(a.rows, a.cols)
    if op == "product":
        a = mat(problem["matrices"]["A"])
        b = mat(problem["matrices"]["B"])
        return f"{shape_str(a.rows, a.cols)}*{shape_str(b.rows, b.cols)}"
    m = main_matrix(problem)
    return shape_str(m.rows, m.cols)


def size_bucket(problem: dict) -> str:
    """Coarse size for breakdowns: 2, 3, 4 (largest matrix dimension or vector length)."""
    op = problem["operation"]
    if op in ("inner", "cross", "norm"):
        v = next(iter((problem.get("vectors") or {}).values()))
        return str(len(v))
    if op == "independence":
        vs = independence_vectors(problem)
        return str(max(len(vs), len(vs[0])))
    if op == "solve":
        a, _ = system_parts(problem)
        return str(max(a.rows, a.cols))
    if op == "product":
        a = mat(problem["matrices"]["A"])
        b = mat(problem["matrices"]["B"])
        return str(max(a.rows, a.cols, b.rows, b.cols))
    m = main_matrix(problem)
    return str(max(m.rows, m.cols))


def input_values(problem: dict) -> list[sp.Expr]:
    out: list[sp.Expr] = []
    for m in (problem.get("matrices") or {}).values():
        for row in m:
            if isinstance(row, list):
                out.extend(to_sym(x) for x in row)
            else:
                out.append(to_sym(row))
    for v in (problem.get("vectors") or {}).values():
        out.extend(to_sym(x) for x in v)
    for v in (problem.get("params") or {}).values():
        try:
            out.append(to_sym(v))
        except Exception:  # noqa: BLE001
            pass
    return out


# ---------------------------------------------------------------- eigen helpers
def eigen_data(a: sp.Matrix) -> tuple[dict[sp.Expr, int], dict[sp.Expr, list[sp.Matrix]]]:
    vals: dict[sp.Expr, int] = {}
    vecs: dict[sp.Expr, list[sp.Matrix]] = {}
    for lam, mult, basis in a.eigenvects():
        lam = sp.nsimplify(sp.simplify(lam))
        vals[lam] = int(mult)
        vecs[lam] = [sp.Matrix([sp.simplify(x) for x in b]) for b in basis]
    return vals, vecs


def _nice_vector(v: sp.Matrix) -> sp.Matrix:
    """Scale an eigen/null vector to small integers when it is rational."""
    entries = list(v)
    if all(e.is_rational for e in entries):
        dens = [sp.fraction(sp.Rational(e))[1] for e in entries]
        lcm = 1
        for d in dens:
            lcm = lcm * int(d) // math.gcd(lcm, int(d))
        ints = [sp.Integer(e * lcm) for e in entries]
        g = 0
        for x in ints:
            g = math.gcd(g, int(abs(x)))
        g = g or 1
        ints = [x / g for x in ints]
        first = next((x for x in ints if x != 0), 1)
        if first < 0:
            ints = [-x for x in ints]
        return sp.Matrix(ints)
    return v


def eig_class(vals: dict[sp.Expr, int]) -> str:
    keys = list(vals)
    if any(not k.is_real for k in keys):
        return "complex"
    if all(k.is_integer for k in keys):
        return "int"
    if all(k.is_rational for k in keys):
        return "rational"
    return "irrational"


# ---------------------------------------------------------------- gold answers
def gold_answer(problem: dict) -> dict:
    op = problem["operation"]
    if op == "det":
        return {"det": sstr(main_matrix(problem).det())}
    if op == "inverse":
        a = main_matrix(problem)
        if a.rows != a.cols or a.det() == 0:
            return {"inverse": None, "special_case": "no_inverse"}
        return {"inverse": mat_str(a.inv())}
    if op == "rank":
        return {"rank": int(main_matrix(problem).rank())}
    if op == "rref":
        return {"rref": mat_str(main_matrix(problem).rref()[0])}
    if op == "transpose":
        return {"transpose": mat_str(main_matrix(problem).T)}
    if op == "product":
        a = mat(problem["matrices"]["A"])
        b = mat(problem["matrices"]["B"])
        return {"product": mat_str(a * b)}
    if op == "power":
        n = int(problem["params"]["n"])
        return {"power": mat_str(main_matrix(problem) ** n)}
    if op == "solve":
        return {"solution": solve_gold(problem)}
    if op == "independence":
        vs = independence_vectors(problem)
        m = column_matrix(vs)
        r = int(m.rank())
        return {"independent": r == len(vs), "rank": r}
    if op == "eigen":
        vals, vecs = eigen_data(main_matrix(problem))
        return {
            "eigenvalues": {sstr(k): v for k, v in vals.items()},
            "eigenvectors": {sstr(k): [vec_str(_nice_vector(b)) for b in bs] for k, bs in vecs.items()},
        }
    if op == "diagonalize":
        a = main_matrix(problem)
        if not a.is_diagonalizable():
            return {"diagonalizable": False}
        vals, vecs = eigen_data(a)
        cols: list[sp.Matrix] = []
        diag: list[sp.Expr] = []
        for lam in sorted(vals, key=sp.default_sort_key):
            for b in vecs[lam]:
                cols.append(_nice_vector(b))
                diag.append(lam)
        p = sp.Matrix.hstack(*cols)
        d = sp.diag(*diag)
        assert sp.simplify(p.inv() * a * p - d) == sp.zeros(a.rows, a.cols)
        return {"diagonalizable": True, "P": mat_str(p), "D": mat_str(d)}
    if op == "inner":
        a, b = _two_vectors(problem)
        return {"inner": sstr(a.dot(b))}
    if op == "cross":
        a, b = _two_vectors(problem)
        return {"cross": vec_str(a.cross(b))}
    if op == "norm":
        v = next(iter(problem["vectors"].values()))
        vv = sp.Matrix([to_sym(x) for x in v])
        return {"norm": sstr(sp.sqrt(vv.dot(vv)))}
    raise ValueError(f"unsupported operation {op}")


def _two_vectors(problem: dict) -> tuple[sp.Matrix, sp.Matrix]:
    vecs = problem["vectors"]
    names = list(vecs)
    a = sp.Matrix([to_sym(x) for x in vecs[names[0]]])
    b = sp.Matrix([to_sym(x) for x in vecs[names[1]]])
    return a, b


def solve_gold(problem: dict) -> dict:
    a, b = system_parts(problem)
    aug = a.row_join(b)
    ra, raug = a.rank(), aug.rank()
    if ra < raug:
        return {"type": "none", "particular": [], "basis": []}
    sol, params = a.gauss_jordan_solve(b)
    particular = sol.subs({p: 0 for p in params})
    if ra == a.cols:
        return {"type": "unique", "particular": vec_str(particular), "basis": []}
    basis = [vec_str(_nice_vector(v)) for v in a.nullspace()]
    return {"type": "infinite", "particular": vec_str(particular), "basis": basis}


# ---------------------------------------------------------------- property classes
def classify(problem: dict) -> dict:
    """Property class that a number-changed variant must preserve."""
    op = problem["operation"]
    props: dict[str, Any] = {"shape": problem_size(problem)}
    if op == "det":
        props["singular"] = main_matrix(problem).det() == 0
    elif op == "inverse":
        a = main_matrix(problem)
        props["invertible"] = bool(a.rows == a.cols and a.det() != 0)
    elif op in ("rank", "rref"):
        a = main_matrix(problem)
        r = int(a.rank())
        props["rank"] = r
        props["full_rank"] = r == min(a.rows, a.cols)
    elif op == "solve":
        props["solution_type"] = solve_gold(problem)["type"]
    elif op == "independence":
        vs = independence_vectors(problem)
        props["independent"] = int(column_matrix(vs).rank()) == len(vs)
    elif op in ("eigen", "diagonalize", "power"):
        a = main_matrix(problem)
        vals, _ = eigen_data(a)
        props["eig_class"] = eig_class(vals)
        props["repeated"] = any(m > 1 for m in vals.values())
        props["diagonalizable"] = bool(a.is_diagonalizable())
        if op == "power":
            props["n"] = int(problem["params"]["n"])
    elif op == "inner":
        a, b = _two_vectors(problem)
        props["orthogonal"] = a.dot(b) == 0
    elif op == "cross":
        a, b = _two_vectors(problem)
        props["parallel"] = a.cross(b) == sp.zeros(3, 1)
    elif op == "norm":
        v = next(iter(problem["vectors"].values()))
        vv = sp.Matrix([to_sym(x) for x in v])
        props["integer_norm"] = bool(sp.sqrt(vv.dot(vv)).is_integer)
    return props


def tags_from_props(op: str, props: dict) -> list[str]:
    tags = []
    for k, v in props.items():
        if k == "shape":
            continue
        if isinstance(v, bool):
            tags.append(k if v else f"not_{k}")
        else:
            tags.append(f"{k}={v}")
    return tags


def answer_values(answer: Any) -> list[str]:
    """Flatten every scalar string inside a gold/structured answer."""
    out: list[str] = []

    def walk(x: Any) -> None:
        if x is None or isinstance(x, bool):
            return
        if isinstance(x, dict):
            for k, v in x.items():
                if k in ("type", "special_case"):
                    continue
                if k not in ("det", "inner", "norm", "rank", "inverse", "rref", "transpose", "product",
                             "power", "solution", "particular", "basis", "cross", "eigenvalues",
                             "eigenvectors", "P", "D", "independent", "diagonalizable"):
                    # keys of eigen dicts are eigenvalues
                    out.append(str(k))
                walk(v)
        elif isinstance(x, (list, tuple)):
            for y in x:
                walk(y)
        else:
            out.append(str(x))

    walk(answer)
    return out


def multiset(values: list[Any]) -> Counter:
    return Counter(sstr(v) for v in values)
