"""Generators of small-integer problems with controlled properties.

Used both for generated base items (``source="generated"``) and for the number-changed
variants of every base item (variants.py). A generator receives the target property class
(see ``calc_gold.classify``) and builds a problem of the same operation and shape; the
caller re-classifies the result and rejects it if any property differs.
"""
from __future__ import annotations

import random
from typing import Any

import sympy as sp

from calc_gold import classify, column_matrix, mat_str, vec_str

Rng = random.Random


def _parse_shape(shape: str) -> tuple[int, int]:
    r, c = shape.split("x")
    return int(r), int(c)


def _rand_int(rng: Rng, lo: int, hi: int, nonzero: bool = False) -> int:
    while True:
        v = rng.randint(lo, hi)
        if not nonzero or v != 0:
            return v


def rand_matrix(rng: Rng, rows: int, cols: int, lo: int = -4, hi: int = 5) -> sp.Matrix:
    return sp.Matrix(rows, cols, lambda i, j: rng.randint(lo, hi))


def _max_abs(m: sp.Matrix) -> int:
    return max(abs(int(x)) for x in m) if len(m) else 0


def unimodular(rng: Rng, n: int, max_entry: int = 3) -> sp.Matrix:
    """Integer matrix with det = +-1 and small entries (product of elementary matrices)."""
    for _ in range(500):
        p = sp.eye(n)
        for _ in range(rng.randint(n, 3 * n)):
            i, j = rng.sample(range(n), 2)
            if rng.random() < 0.2:
                p.row_swap(i, j)
            else:
                c = _rand_int(rng, -2, 2, nonzero=True)
                p[i, :] = p[i, :] + c * p[j, :]
        if _max_abs(p) <= max_entry and p != sp.eye(n):
            return p
    return sp.eye(n)


def singular_matrix(rng: Rng, rows: int, cols: int, lo: int = -4, hi: int = 5) -> sp.Matrix:
    """Square matrix of rank rows-1 (a row is a small combination of two others)."""
    for _ in range(500):
        m = rand_matrix(rng, rows, cols, lo, hi)
        i, j = rng.sample(range(rows), 2) if rows > 2 else (0, 1)
        k = rng.choice([r for r in range(rows) if r not in (i, j)]) if rows > 2 else None
        a = _rand_int(rng, -2, 2, nonzero=True)
        if k is None:
            m[1, :] = a * m[0, :]
        else:
            b = rng.randint(-1, 1)
            m[k, :] = a * m[i, :] + b * m[j, :]
        if m.rank() == rows - 1 and _max_abs(m) <= 12:
            return m
    raise RuntimeError("could not build a singular matrix")


def rank_matrix(rng: Rng, rows: int, cols: int, r: int) -> sp.Matrix:
    for _ in range(1000):
        if r == min(rows, cols):
            m = rand_matrix(rng, rows, cols, -3, 4)
        else:
            b = rand_matrix(rng, rows, r, -2, 3)
            c = rand_matrix(rng, r, cols, -2, 3)
            m = b * c
        if m.rank() == r and _max_abs(m) <= 12 and all(any(x != 0 for x in m.row(i)) for i in range(min(r, rows))):
            return m
    raise RuntimeError("could not build a matrix with the requested rank")


def similar_integer(rng: Rng, diag_or_jordan: sp.Matrix, max_entry: int) -> sp.Matrix:
    n = diag_or_jordan.rows
    for _ in range(2000):
        p = unimodular(rng, n, max_entry=2 if n >= 4 else 3)
        a = p * diag_or_jordan * p.inv()
        zeros = sum(1 for x in a if x == 0)
        # avoid triangular / mostly-zero matrices whose eigenvalues can be read off the diagonal
        if (all(x.is_integer for x in a) and _max_abs(a) <= max_entry and not a.is_upper and not a.is_lower
                and zeros <= n - 1):
            return a
    raise RuntimeError("could not build a similar integer matrix")


def _eigen_matrix(rng: Rng, n: int, props: dict) -> sp.Matrix:
    cls = props.get("eig_class", "int")
    repeated = bool(props.get("repeated", False))
    diagonalizable = bool(props.get("diagonalizable", True))
    max_entry = {2: 9, 3: 9, 4: 12}.get(n, 12)
    if cls == "complex":
        for _ in range(2000):
            m = rand_matrix(rng, n, n, -4, 4)
            vals = m.eigenvals()
            if any(not sp.simplify(v).is_real for v in vals) and len(vals) == n:
                return m
        raise RuntimeError("complex eigen")
    if cls in ("rational", "irrational"):
        for _ in range(5000):
            m = rand_matrix(rng, n, n, -4, 5)
            if classify({"operation": "eigen", "matrices": {"A": mat_str(m)}})["eig_class"] == cls:
                c = classify({"operation": "eigen", "matrices": {"A": mat_str(m)}})
                if c["repeated"] == repeated and c["diagonalizable"] == diagonalizable:
                    return m
        raise RuntimeError("irrational eigen")
    # integer eigenvalues
    for _ in range(200):
        if not repeated:
            lams = rng.sample(range(-3, 5), n)
            core = sp.diag(*lams)
        elif diagonalizable:
            # k == n would give a scalar matrix (λE); keep at least one other eigenvalue when possible
            k = rng.randint(2, n - 1) if n > 2 else 2
            lam = rng.randint(-2, 4)
            others = rng.sample([x for x in range(-3, 5) if x != lam], n - k)
            core = sp.diag(*([lam] * k + others))
        else:
            lam = rng.randint(-2, 4)
            others = rng.sample([x for x in range(-3, 5) if x != lam], n - 2)
            core = sp.diag(*([lam, lam] + others))
            core[0, 1] = 1
        try:
            a = similar_integer(rng, core, max_entry)
        except RuntimeError:
            continue
        return a
    raise RuntimeError("integer eigen")


def generate(op: str, props: dict, rng: Rng, params: dict | None = None) -> dict:
    """One random problem of operation ``op`` that should satisfy ``props`` (shape included)."""
    shape = props["shape"]
    problem: dict[str, Any] = {"operation": op, "matrices": {}, "vectors": {}, "params": {}}
    if op in ("det", "inverse"):
        n, _ = _parse_shape(shape)
        want_singular = props.get("singular", False) if op == "det" else not props.get("invertible", True)
        lo, hi = (-3, 4) if n >= 4 else (-4, 5)
        if want_singular:
            m = singular_matrix(rng, n, n, lo, hi)
        else:
            while True:
                m = rand_matrix(rng, n, n, lo, hi)
                d = m.det()
                if d != 0 and (op == "det" or abs(d) <= 12):
                    break
        problem["matrices"]["A"] = mat_str(m)
    elif op in ("rank", "rref"):
        r, c = _parse_shape(shape)
        problem["matrices"]["A"] = mat_str(rank_matrix(rng, r, c, int(props["rank"])))
    elif op == "transpose":
        r, c = _parse_shape(shape)
        problem["matrices"]["A"] = mat_str(rand_matrix(rng, r, c, -5, 9))
    elif op == "product":
        sa, sb = shape.split("*")
        ra, ca = _parse_shape(sa)
        rb, cb = _parse_shape(sb)
        problem["matrices"]["A"] = mat_str(rand_matrix(rng, ra, ca, -3, 5))
        problem["matrices"]["B"] = mat_str(rand_matrix(rng, rb, cb, -3, 5))
    elif op == "power":
        n, _ = _parse_shape(shape)
        k = int(props.get("n", (params or {}).get("n", 3)))
        a = _eigen_matrix(rng, n, props) if props.get("eig_class") == "int" else rand_matrix(rng, n, n, -3, 3)
        if props.get("eig_class") == "int":
            # keep entries of A^n moderate: retry a few times
            for _ in range(50):
                if _max_abs(a ** k) <= 2000:
                    break
                a = _eigen_matrix(rng, n, props)
        problem["matrices"]["A"] = mat_str(a)
        problem["params"]["n"] = str(k)
    elif op in ("eigen", "diagonalize"):
        n, _ = _parse_shape(shape)
        problem["matrices"]["A"] = mat_str(_eigen_matrix(rng, n, props))
    elif op == "solve":
        m, n = _parse_shape(shape)
        kind = props["solution_type"]
        for _ in range(2000):
            if kind == "unique":
                a = rand_matrix(rng, m, n, -3, 4)
                if a.rank() != n:
                    continue
                x = sp.Matrix([rng.randint(-3, 4) for _ in range(n)])
                b = a * x
            else:
                r = min(m, n) - 1 if (kind == "none" or m >= n) else rng.randint(max(1, min(m, n) - 1), min(m, n))
                if kind == "none" and r < 1:
                    continue
                if r < 1:
                    r = 1
                a = rank_matrix(rng, m, n, r)
                x = sp.Matrix([rng.randint(-2, 3) for _ in range(n)])
                b = a * x
                if kind == "none":
                    i = rng.randrange(m)
                    b[i] += _rand_int(rng, -3, 3, nonzero=True)
            if _max_abs(b) > 30:
                continue
            p = {"operation": "solve", "matrices": {"A": mat_str(a)}, "vectors": {"b": vec_str(b)}, "params": {}}
            if classify(p)["solution_type"] == kind:
                return p
        raise RuntimeError("solve generation failed")
    elif op == "independence":
        k, d = shape.replace("vec_R", "x").split("x")
        k, d = int(k), int(d)
        for _ in range(2000):
            vs = [sp.Matrix([rng.randint(-3, 4) for _ in range(d)]) for _ in range(k)]
            if not props.get("independent", True) and k <= d and k >= 2:
                i = rng.randrange(k)
                others = [j for j in range(k) if j != i]
                comb = sp.zeros(d, 1)
                for j in rng.sample(others, min(2, len(others))):
                    comb += _rand_int(rng, -2, 2, nonzero=True) * vs[j]
                vs[i] = comb
            if any(all(x == 0 for x in v) for v in vs) or max(abs(int(x)) for v in vs for x in v) > 12:
                continue
            problem["matrices"]["vectors"] = [vec_str(v) for v in vs]
            if (column_matrix(problem["matrices"]["vectors"]).rank() == k) == bool(props.get("independent", True)):
                return problem
        raise RuntimeError("independence generation failed")
    elif op in ("inner", "cross", "norm"):
        d = int(shape[1:])
        if op == "norm":
            if props.get("integer_norm"):
                triples = {2: [(3, 4), (6, 8), (5, 12)], 3: [(1, 2, 2), (2, 3, 6), (2, 6, 9), (1, 4, 8), (4, 4, 7)],
                           4: [(1, 1, 1, 1), (1, 2, 2, 4), (2, 4, 5, 6), (1, 1, 3, 5), (2, 2, 4, 5)]}[d]
                v = [x * rng.choice([1, -1]) for x in rng.choice(triples)]
                rng.shuffle(v)
            else:
                while True:
                    v = [rng.randint(-4, 5) for _ in range(d)]
                    if not sp.sqrt(sum(x * x for x in v)).is_integer:
                        break
            problem["vectors"]["a"] = [str(x) for x in v]
        else:
            for _ in range(2000):
                a = [rng.randint(-4, 5) for _ in range(d)]
                if op == "inner" and props.get("orthogonal"):
                    # pick b orthogonal to a with small entries
                    b = [rng.randint(-4, 5) for _ in range(d)]
                    j = next((i for i, x in enumerate(a) if x != 0), None)
                    if j is None:
                        continue
                    s = sum(a[i] * b[i] for i in range(d) if i != j)
                    if s % a[j] != 0:
                        continue
                    b[j] = -s // a[j]
                elif op == "cross" and props.get("parallel"):
                    k2 = _rand_int(rng, -3, 3, nonzero=True)
                    b = [k2 * x for x in a]
                else:
                    b = [rng.randint(-4, 5) for _ in range(d)]
                if all(x == 0 for x in a) or all(x == 0 for x in b) or max(abs(x) for x in a + b) > 12:
                    continue
                p = {"operation": op, "matrices": {}, "vectors": {"a": [str(x) for x in a], "b": [str(x) for x in b]}, "params": {}}
                c = classify(p)
                if all(c.get(k) == v for k, v in props.items()):
                    return p
            raise RuntimeError(f"{op} generation failed")
    else:
        raise ValueError(op)
    return problem


def generate_matching(op: str, props: dict, rng: Rng, avoid: list[dict] | None = None, tries: int = 60) -> dict:
    """Generate until ``classify(problem) == props`` and the numbers differ from every problem in ``avoid``."""
    avoid_keys = {_key(p) for p in (avoid or [])}
    last_err: Exception | None = None
    for _ in range(tries):
        try:
            p = generate(op, props, rng)
        except RuntimeError as exc:
            last_err = exc
            continue
        if classify(p) == props and _key(p) not in avoid_keys:
            return p
    raise RuntimeError(f"no {op} problem matching {props}: {last_err}")


def _key(p: dict) -> str:
    import json

    return json.dumps({"m": p.get("matrices"), "v": p.get("vectors"), "p": p.get("params")}, sort_keys=True)
