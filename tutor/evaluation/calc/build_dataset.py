#!/usr/bin/env python3
"""Build the base items of the calculation evaluation set (tutor_v2 design 14.2).

1. Locate the computational examples (例題 / 例) of the linear-algebra textbook whose data is a
   concrete matrix / system / vector, parse the LaTeX into a gold ``ExtractedProblem`` and compute
   the reference answer with sympy (``calc_gold``; independent of ``calc.engine``).
2. Cross-check the gold answer against the textbook's own worked answer (numbers found nearby).
3. Fill every operation up to its target with generated items (``source="generated"``) whose
   properties are controlled (singular or not, solution type, integer eigenvalues, ...).

Output: ``data/items.jsonl`` and ``data/dataset_stats.json``. The textbook is private: only the
generated ``data/`` folder (git-ignored) may contain text taken from it. This script stores only
locators (section numbers and LaTeX shapes), never textbook sentences.

Usage::

    python tutor/evaluation/calc/build_dataset.py [--textbook PATH] [--seed 20261125] [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
TUTOR_ROOT = HERE.parents[1]
for p in (HERE, TUTOR_ROOT / "core"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from calc_gen import generate_matching  # noqa: E402
from calc_gold import (  # noqa: E402
    OPERATIONS,
    answer_values,
    classify,
    gold_answer,
    problem_size,
    size_bucket,
    tags_from_props,
)
from calc_latex import matrices_in, named_tuples_in, numbers_in_latex, systems_in, tuples_in  # noqa: E402

DEFAULT_TEXTBOOK = Path(
    os.environ.get(
        "CALC_EVAL_TEXTBOOK",
        "/Users/kaihara/workspace/project/agents/workspace/docs/lms/線形代数/book_merged_cleaned.md",
    )
)
DATA_DIR = HERE / "data"
DATASET_VERSION = "calc_eval_v1"

# Markers (regexes) used to find examples. They match numbering/notation only.
EX_MARK = r"^\s*(\*\*)?例(\*\*)?\s*[．.。]"          # an in-text example ("例．")
HEADING = re.compile(r"^#{1,3}\s")                      # a section / slide heading ends a window
ANSWER_START = re.compile(r"^\s*(\*\*)?(解答|証明)")

# ---------------------------------------------------------------------------------------------
# Textbook locators. after/after_nth: start searching after this heading match; anchor/nth: the
# example line; line: pick one line of the window; take: which parsed objects become the problem.
# note: why the textbook's own answer cannot be compared number-by-number (manual review).
# ---------------------------------------------------------------------------------------------
LOCATORS: list[dict[str, Any]] = [
    # 2.1 matrix products
    dict(key="2.1-ex1", section="2.1 例", after=r"^## 2\.1", anchor=EX_MARK, nth=1, op="product", take=("matrix", [0, 1])),
    dict(key="2.1-ex2-1", section="2.1 例(1)", after=r"^## 2\.1", anchor=EX_MARK, nth=2, line=r"^\s*\(1\)", op="product", take=("matrix", [0, 1])),
    dict(key="2.1-ex2-5", section="2.1 例(5)", after=r"^## 2\.1", anchor=EX_MARK, nth=2, line=r"^\s*\(5\)", op="product", take=("matrix", [0, 1])),
    dict(key="2.1-ex2-6", section="2.1 例(6)", after=r"^## 2\.1", anchor=EX_MARK, nth=2, line=r"^\s*\(6\)", op="product", take=("matrix", [0, 1])),
    # 2.2 systems and inverses
    dict(key="2.2-ex1", section="2.2 例(掃き出し法)", after=r"^## 2\.2", anchor=EX_MARK, nth=0, op="solve", take=("system", [0])),
    dict(key="ex2.2", section="例題2.2", anchor=r"例題2\.2", op="solve", take=("system", [0])),
    dict(key="ex2.3", section="例題2.3", anchor=r"例題2\.3", line=r"\\begin\{cases\}", op="solve", take=("system", [0]),
         note="system appears in the worked answer (unknowns c, b, a)"),
    dict(key="ex2.4", section="例題2.4", anchor=r"例題2\.4", op="solve", take=("system", [0])),
    dict(key="ex2.5", section="例題2.5", anchor=r"例題2\.5", op="solve", take=("system", [0])),
    dict(key="ex2.6", section="例題2.6", anchor=r"例題2\.6", op="solve", take=("system", [0]),
         note="textbook writes the solution as (1/13){c(7,9,13)+(-4,-7,0)}; same set, different scaling"),
    dict(key="2.2-ex-inv2", section="2.2 例(逆行列 公式)", after=r"^## 2\.2", anchor=EX_MARK, nth=1, op="inverse", take=("matrix", [0]),
         note="textbook writes A^{-1} = (1/2)(...) with the scalar factored out"),
    dict(key="2.2-ex-solve-inv", section="2.2 例(逆行列で解く)", after=r"^## 2\.2", anchor=EX_MARK, nth=2, op="solve", take=("system", [0])),
    dict(key="2.2-ex-inv-rr", section="2.2 例(掃き出しで逆行列)", after=r"^## 2\.2", anchor=EX_MARK, nth=3, op="inverse", take=("matrix", [0])),
    dict(key="2.2-ex-inv-rr3", section="2.2 例(3次の逆行列)", after=r"^## 2\.2", anchor=EX_MARK, nth=3, line=r"B = \\begin\{pmatrix\}", op="inverse", take=("matrix", [0])),
    # 2.3 composition of linear maps (BA and AB)
    dict(key="2.3-comp-BA", section="2.3 例(合成 BA)", after=r"^# 第2章", anchor=EX_MARK, nth=0, op="product", take=("matrix", [1, 0])),
    dict(key="2.3-comp-AB", section="2.3 例(合成 AB)", after=r"^# 第2章", anchor=EX_MARK, nth=0, op="product", take=("matrix", [0, 1])),
    # 3 determinants
    dict(key="3.1-ex-det2", section="3.1 例(2次行列式)", after=r"^# 3\.1", anchor=EX_MARK, nth=0, op="det", take=("matrix", [0])),
    dict(key="3.1-ex-transpose", section="3.1 例(転置)", after=r"^# 第3章", after_nth=1, anchor=EX_MARK, nth=0, op="transpose", take=("matrix", [0])),
    dict(key="ex3.1", section="例題3.1", anchor=r"例題3\.1", line=r"\\begin\{vmatrix\}", op="det", take=("matrix", [0])),
    dict(key="ex3.2-1", section="例題3.2(1)", anchor=r"例題3\.2", op="det", line=r"^\s*\(1\)", take=("matrix", [0])),
    dict(key="ex3.2-2", section="例題3.2(2)", anchor=r"例題3\.2", op="det", line=r"^\s*\(1\)", take=("matrix", [1])),
    dict(key="ex3.4", section="例題3.4", anchor=r"例題3\.4", op="inverse", take=("matrix", [0])),
    dict(key="ex3.5", section="例題3.5", anchor=r"例題3\.5", line=r"\\begin\{cases\}", op="solve", take=("system", [0])),
    # 1.1 / 1.2 vectors
    dict(key="1.1-ex-norm", section="1.1 例(大きさ)", anchor=r"\\mathbb\{a\} = \(1, 2, 3\), \\mathbb\{b\} = \(1, 1, 1\)",
         line=r"\\left\\\| \{\\mathbb\{b\} - \\mathbb\{a\}\}", op="norm", take=("tuple", [0])),
    dict(key="ex1.3-inner", section="例題1.3", anchor=r"例題1\.3", op="inner", take=("named", ["a", "b"]),
         note="the example asks for the angle; the textbook shows the inner product as 3×1+1×2"),
    dict(key="ex1.4-inner", section="例題1.4", anchor=r"例題1\.4", op="inner", take=("named", ["a", "b"]),
         note="the example asks for the angle; the textbook shows the inner product as 4·1+1·4+1·1"),
    dict(key="1.2-ex-cross", section="1.2 例(外積)", anchor=r"\\mathbb\{a\} = \(1, 2, 3\), \\mathbb\{b\} = \(2, 5, 8\)", op="cross", take=("named", ["a", "b"])),
    dict(key="ex1.7-cross", section="例題1.7", anchor=r"例題1\.7", line=r"\\overrightarrow\{\\text\{AB\}\} = \(", op="cross", take=("tuple", [0, 1])),
    dict(key="ex1.7-norm", section="例題1.7", anchor=r"例題1\.7", line=r"\\left\\\| \\overrightarrow", op="norm", take=("tuple", [0])),
    # 4.1 independence
    dict(key="4.1-ex1-1", section="4.1 例(1)", after=r"^# 4\.1", anchor=EX_MARK, nth=0, line=r"^\s*\(1\)", op="independence", take=("matrix", [0, 1])),
    dict(key="4.1-ex1-2", section="4.1 例(2)", after=r"^# 4\.1", anchor=EX_MARK, nth=0, line=r"^\s*\(2\)", op="independence", take=("matrix", [0, 1])),
    dict(key="4.1-ex2", section="4.1 例(1次独立)", after=r"^# 4\.1", anchor=EX_MARK, nth=1, op="independence", take=("matrix", [0, 1, 2])),
    dict(key="4.1-ex3", section="4.1 例(1次従属)", after=r"^# 4\.1", anchor=EX_MARK, nth=2, op="independence", take=("matrix", [0, 1, 2])),
    dict(key="A-span", section="ベクトル空間 例(生成系)", after=r"^## 部分空間", anchor=EX_MARK, nth=1, op="independence", take=("matrix", [0, 1, 2]),
         note="the example shows a1+a2+a3=0 (dependent) without using the word"),
    # 4.2 / 4.3 eigen and diagonalization
    dict(key="ex4.1-1", section="例題4.1(1)", anchor=r"例題4\.1", op="eigen", line=r"\(1\)", take=("matrix", [0])),
    dict(key="ex4.1-2", section="例題4.1(2)", anchor=r"例題4\.1", op="eigen", line=r"\(1\)", take=("matrix", [1])),
    dict(key="ex4.2", section="例題4.2", anchor=r"例題4\.2", op="eigen", take=("matrix", [0])),
    dict(key="ex4.3", section="例題4.3", anchor=r"例題4\.3", op="diagonalize", take=("matrix", [0])),
    dict(key="4.3-ex-app", section="4.3 例(対角化の応用)", after=r"^# 4\.3", anchor=EX_MARK, nth=0, op="diagonalize", take=("matrix", [0])),
]

# Target number of base items per operation, and the (shape, property) cells used to fill them.
TARGETS: dict[str, int] = {
    "det": 20, "inverse": 16, "solve": 22, "rank": 14, "rref": 12, "independence": 16, "eigen": 18,
    "diagonalize": 16, "power": 8, "product": 8, "transpose": 5, "inner": 7, "cross": 6, "norm": 6,
}

E_INT = {"eig_class": "int", "repeated": False, "diagonalizable": True}
E_REP = {"eig_class": "int", "repeated": True, "diagonalizable": True}
E_DEF = {"eig_class": "int", "repeated": True, "diagonalizable": False}
E_CPX = {"eig_class": "complex", "repeated": False, "diagonalizable": True}

CELLS: dict[str, list[dict]] = {
    "det": [{"shape": s, "singular": f} for s in ("2x2", "3x3", "4x4") for f in (False, True)],
    "inverse": [{"shape": "2x2", "invertible": True}, {"shape": "3x3", "invertible": True},
                {"shape": "4x4", "invertible": True}, {"shape": "3x3", "invertible": False},
                {"shape": "2x2", "invertible": False}, {"shape": "3x3", "invertible": True},
                {"shape": "4x4", "invertible": False}],
    "solve": [{"shape": s, "solution_type": t} for s, t in (
        ("2x2", "unique"), ("3x3", "unique"), ("4x4", "unique"), ("3x3", "none"), ("3x3", "infinite"),
        ("2x2", "none"), ("2x2", "infinite"), ("4x4", "infinite"), ("4x4", "none"), ("2x3", "infinite"),
        ("3x4", "infinite"), ("3x4", "none"), ("3x2", "unique"))],
    "rank": [{"shape": s, "rank": r, "full_rank": r == min(map(int, s.split("x")))} for s, r in (
        ("3x3", 2), ("3x3", 3), ("3x4", 2), ("4x4", 3), ("4x4", 2), ("2x3", 1), ("2x2", 1), ("4x3", 2),
        ("3x4", 3), ("4x4", 4), ("2x2", 2), ("3x3", 1))],
    "rref": [{"shape": s, "rank": r, "full_rank": r == min(map(int, s.split("x")))} for s, r in (
        ("3x3", 3), ("3x3", 2), ("3x4", 3), ("3x4", 2), ("2x3", 2), ("4x4", 3), ("2x2", 2), ("4x4", 4),
        ("2x4", 2), ("4x3", 3))],
    "independence": [{"shape": f"{k}vec_R{d}", "independent": ind} for k, d in ((2, 2), (3, 3), (2, 3), (3, 4), (4, 4))
                     for ind in (True, False)],
    "eigen": [{"shape": s, **c} for s, c in (
        ("2x2", E_INT), ("3x3", E_INT), ("3x3", E_REP), ("3x3", E_DEF), ("4x4", E_INT), ("4x4", E_REP),
        ("2x2", E_CPX), ("2x2", E_DEF))],
    "diagonalize": [{"shape": s, **c} for s, c in (
        ("2x2", E_INT), ("3x3", E_INT), ("3x3", E_REP), ("3x3", E_DEF), ("2x2", E_DEF), ("4x4", E_INT),
        ("4x4", E_REP))],
    "power": [{"shape": s, **c, "n": n} for s, c, n in (
        ("2x2", E_INT, 3), ("2x2", E_INT, 5), ("3x3", E_INT, 2), ("3x3", E_INT, 3), ("2x2", E_DEF, 4),
        ("2x2", E_INT, 4), ("3x3", E_REP, 3), ("4x4", E_INT, 2))],
    "product": [{"shape": s} for s in ("2x2*2x2", "3x3*3x3", "2x3*3x2", "3x2*2x3", "2x3*3x3", "3x4*4x2", "4x4*4x4")],
    "transpose": [{"shape": s} for s in ("2x3", "3x3", "3x4", "4x2", "4x4")],
    "inner": [{"shape": f"R{d}", "orthogonal": o} for d, o in ((2, False), (3, False), (4, False), (3, True), (2, True), (4, True))],
    "cross": [{"shape": "R3", "parallel": p} for p in (False, False, True)],
    "norm": [{"shape": f"R{d}", "integer_norm": i} for d in (2, 3, 4) for i in (False, True)],
}


# ---------------------------------------------------------------------------------------------
def _find_line(lines: list[str], pattern: str, start: int = 0, nth: int = 0) -> int:
    rx = re.compile(pattern)
    seen = 0
    for i in range(start, len(lines)):
        if HEADING.match(lines[i]) and not pattern.startswith("^#"):
            # headings are never example lines (the slide titles repeat 例題 names)
            continue
        if rx.search(lines[i]):
            if seen == nth:
                return i
            seen += 1
    raise LookupError(pattern)


def _window(lines: list[str], start: int, max_lines: int = 45) -> list[str]:
    out = [lines[start]]
    for i in range(start + 1, min(len(lines), start + max_lines)):
        if HEADING.match(lines[i].lstrip()) or re.search(r"例題\s*\d", lines[i]) and not re.search(r"例題\s*\d", lines[start]):
            break
        if re.search(r"^\s*(\*\*)?例題\s*\d", lines[i]):
            break
        out.append(lines[i])
    return out


def locate(lines: list[str], loc: dict) -> tuple[str, str, int]:
    """Return (problem region text, textbook answer window, 1-based line) for a locator."""
    start = 0
    if loc.get("after"):
        start = _find_line(lines, loc["after"], 0, loc.get("after_nth", 0)) + 1
    idx = _find_line(lines, loc["anchor"], start, loc.get("nth", 0))
    window = _window(lines, idx)
    if loc.get("line"):
        rx = re.compile(loc["line"])
        picked = next((ln for ln in window if rx.search(ln)), None)
        if picked is None:
            raise LookupError(f"line {loc['line']} not in window of {loc['key']}")
        region = picked
    else:
        stmt = []
        for ln in window:
            if stmt and ANSWER_START.match(ln):
                break
            stmt.append(ln)
        region = "\n".join(stmt)
    answer = "\n".join(ln for ln in window if "images/" not in ln).strip()
    return region, answer, idx + 1


def problem_from_region(op: str, take: tuple[str, list], region: str) -> dict:
    kind, idxs = take
    problem: dict[str, Any] = {"operation": op, "matrices": {}, "vectors": {}, "params": {}}
    if kind == "matrix":
        ms = matrices_in(region)
        picked = [ms[i] for i in idxs]
        if op == "independence":
            problem["matrices"]["vectors"] = [[row[0] for row in m] for m in picked]
        elif op == "product":
            problem["matrices"]["A"], problem["matrices"]["B"] = picked
        else:
            problem["matrices"]["A"] = picked[0]
    elif kind == "system":
        coeffs, rhs, names = systems_in(region)[idxs[0]]
        problem["matrices"]["A"] = coeffs
        problem["vectors"]["b"] = rhs
        problem["params"]["unknowns"] = ",".join(names)
    elif kind == "tuple":
        ts = tuples_in(region)
        names = ["a", "b"]
        for n, i in zip(names, idxs):
            problem["vectors"][n] = ts[i]
    elif kind == "named":
        named = named_tuples_in(region)
        for n in idxs:
            problem["vectors"][n] = named[n]
    else:
        raise ValueError(kind)
    return problem


# ---------------------------------------------------------------------------------------------
def _key_numbers(values: list[str]) -> set[Fraction]:
    out: set[Fraction] = set()
    for v in values:
        out |= numbers_in_latex(str(v).replace("*", " ").replace("I", " "))
    return out


def textbook_check(op: str, gold: dict, answer_text: str, note: str | None) -> dict:
    """Compare the gold answer with the numbers / words of the textbook's worked answer."""
    found = numbers_in_latex(answer_text)
    status, missing = "agree", []
    if op == "solve" and gold["solution"]["type"] == "none":
        ok = bool(re.search(r"存在しない|解なし|解はない", answer_text))
        missing = [] if ok else ["no-solution statement"]
    elif op == "independence":
        ind = [m.end() for m in re.finditer(r"[1１]次独立", answer_text)]
        dep = [m.end() for m in re.finditer(r"[1１]次従属", answer_text)]
        last = "independent" if (ind and (not dep or ind[-1] > dep[-1])) else ("dependent" if dep else None)
        want = "independent" if gold["independent"] else "dependent"
        missing = [] if last == want else [f"statement '{want}' (found {last})"]
    elif op == "diagonalize":
        keys = _key_numbers([x for i, row in enumerate(gold.get("D", [])) for j, x in enumerate(row) if i == j])
        missing = sorted(str(k) for k in keys - found)
    elif op == "inverse" and gold.get("inverse"):
        keys = _key_numbers(answer_values(gold))
        missing = sorted(str(k) for k in keys - found)
    else:
        keys = _key_numbers(answer_values(gold))
        if op == "solve" and gold["solution"]["type"] == "infinite":
            keys = _key_numbers(gold["solution"]["particular"] + [x for b in gold["solution"]["basis"] for x in b])
        missing = sorted(str(k) for k in keys - found)
    if missing:
        status = "not_comparable" if note else "disagree"
    return {"status": status, "missing": missing, "note": note or ""}


def build_textbook_items(textbook: Path) -> tuple[list[dict], list[dict]]:
    lines = textbook.read_text(encoding="utf-8").splitlines()
    items, failures = [], []
    for loc in LOCATORS:
        try:
            region, answer, line_no = locate(lines, loc)
            problem = problem_from_region(loc["op"], loc["take"], region)
            gold = gold_answer(problem)
        except Exception as exc:  # noqa: BLE001
            failures.append({"key": loc["key"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        items.append({
            "source": "textbook",
            "section": loc["section"],
            "locator": loc["key"],
            "textbook_line": line_no,
            "gold_problem": problem,
            "gold_answer": gold,
            "textbook_answer_raw": answer,
            # an example picked by a single line ("(2) ...") is checked against that line only
            "textbook_check": textbook_check(loc["op"], gold, region if loc.get("line") and loc["op"] == "independence" else answer,
                                             loc.get("note")),
        })
    return items, failures


def build_generated_items(textbook_items: list[dict], seed: int) -> list[dict]:
    rng = random.Random(seed)
    have = Counter(it["gold_problem"]["operation"] for it in textbook_items)
    out: list[dict] = []
    for op in OPERATIONS:
        need = max(0, TARGETS[op] - have[op])
        cells = CELLS[op]
        produced: list[dict] = []
        k = 0
        while len(produced) < need:
            cell = cells[k % len(cells)]
            k += 1
            problem = generate_matching(op, cell, rng, avoid=produced)
            produced.append(problem)
            out.append({
                "source": "generated",
                "section": "generated",
                "gold_problem": problem,
                "gold_answer": gold_answer(problem),
                "textbook_answer_raw": None,
                "textbook_check": None,
            })
    return out


def finalize(items: list[dict]) -> list[dict]:
    try:
        from calc.schema import ExtractedProblem  # shared contract
    except Exception:  # noqa: BLE001
        ExtractedProblem = None  # type: ignore[assignment]
    counters: Counter = Counter()
    out = []
    for it in items:
        p = it["gold_problem"]
        op = p["operation"]
        if ExtractedProblem is not None:
            ExtractedProblem.model_validate(p)
        props = classify(p)
        prefix = "tb" if it["source"] == "textbook" else "gen"
        counters[(prefix, op)] += 1
        rec = {
            "id": f"{prefix}-{op}-{counters[(prefix, op)]:02d}",
            "source": it["source"],
            "section": it["section"],
            "operation": op,
            "size": problem_size(p),
            "size_bucket": size_bucket(p),
            "props": props,
            "tags": tags_from_props(op, props),
            "gold_problem": p,
            "gold_answer": it["gold_answer"],
            "textbook_answer_raw": it.get("textbook_answer_raw"),
            "textbook_check": it.get("textbook_check"),
        }
        if it.get("locator"):
            rec["locator"] = it["locator"]
            rec["textbook_line"] = it["textbook_line"]
        out.append(rec)
    return out


def dataset_stats(items: list[dict], failures: list[dict] | None = None) -> dict:
    by_op = Counter(i["operation"] for i in items)
    by_src = Counter(i["source"] for i in items)
    by_size = Counter(i["size_bucket"] for i in items)
    by_op_src = Counter(f"{i['operation']}/{i['source']}" for i in items)
    by_op_size = Counter(f"{i['operation']}/{i['size_bucket']}" for i in items)
    checks = Counter((i.get("textbook_check") or {}).get("status") for i in items if i["source"] == "textbook")
    return {
        "dataset_version": DATASET_VERSION,
        "n_items": len(items),
        "by_operation": dict(sorted(by_op.items())),
        "by_source": dict(by_src),
        "by_size_bucket": dict(sorted(by_size.items())),
        "by_operation_source": dict(sorted(by_op_src.items())),
        "by_operation_size": dict(sorted(by_op_size.items())),
        "textbook_check": dict(checks),
        "textbook_disagreements": [i["id"] for i in items if (i.get("textbook_check") or {}).get("status") == "disagree"],
        "textbook_locator_failures": failures or [],
    }


def ensure_data_ignored(data_dir: Path) -> None:
    """data/ may hold textbook text: keep it out of git with a self-ignoring .gitignore ("*")."""
    data_dir.mkdir(parents=True, exist_ok=True)
    gi = data_dir / ".gitignore"
    if not gi.exists():
        gi.write_text("# generated evaluation data (may contain private textbook text); never commit\n*\n", encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.resolve() == DATA_DIR.resolve() or DATA_DIR.resolve() in path.parent.resolve().parents:
        ensure_data_ignored(DATA_DIR)
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build(textbook: Path, seed: int) -> tuple[list[dict], dict]:
    tb_items, failures = build_textbook_items(textbook) if textbook.exists() else ([], [{"key": "*", "error": "textbook not found"}])
    gen_items = build_generated_items(tb_items, seed)
    items = finalize(tb_items + gen_items)
    return items, dataset_stats(items, failures)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--textbook", type=Path, default=DEFAULT_TEXTBOOK)
    ap.add_argument("--seed", type=int, default=20261125)
    ap.add_argument("--out", type=Path, default=DATA_DIR)
    args = ap.parse_args(argv)
    items, stats = build(args.textbook, args.seed)
    write_jsonl(args.out / "items.jsonl", items)
    (args.out / "dataset_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("by_operation_source", "by_operation_size")}, ensure_ascii=False, indent=1))
    print(f"wrote {len(items)} items to {args.out / 'items.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
