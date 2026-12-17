#!/usr/bin/env python3
"""Render an item as a student question in three input formats (design 14.2).

- ``latex``    : LaTeX with pmatrix / cases (what a student copies from the textbook)
- ``ja_plain`` : Japanese plain text (「行列 A の 1行目が 1, 2, 3、2行目が …」, equations in words)
- ``messy``    : learner-style shorthand (「1 2 3/2 5 3/1 0 8 のdet」): uneven separators, missing
                 spaces, occasional full-width digits and 「ー」 for minus. Digits of different
                 entries are never glued together, so the question stays unambiguous.

Rendering is deterministic: ``render(instance, fmt, seed)`` always gives the same text.

Usage (writes data/questions.jsonl for inspection)::

    python tutor/evaluation/calc/formats.py [--seed 20261125]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from calc_gold import VAR_NAMES, system_parts, to_sym  # noqa: E402

FORMATS = ("latex", "ja_plain", "messy")

OP_JA = {
    "det": "行列式を求めてください。",
    "inverse": "逆行列を求めてください。",
    "solve": "を解いてください。",
    "rank": "階数（rank）を求めてください。",
    "rref": "を行基本変形で簡約化した行列（階段行列）を求めてください。",
    "independence": "が1次独立か1次従属か判定してください。",
    "eigen": "固有値と固有ベクトルを求めてください。",
    "diagonalize": "を対角化してください（対角化できない場合はそう答えてください）。",
    "power": "を求めてください。",
    "product": "を求めてください。",
    "transpose": "転置行列を求めてください。",
    "inner": "内積を求めてください。",
    "cross": "外積を求めてください。",
    "norm": "大きさ（ノルム）を求めてください。",
}

MESSY_OP = {
    "det": ["のdet", " det", "の行列式", "行列式は？"],
    "inverse": ["の逆行列", " 逆行列おしえて", "のinverse"],
    "solve": ["をとく", " 解いて", "の解は？"],
    "rank": ["のrank", " ランクは", "の階数"],
    "rref": ["のrref", " 簡約化して", "を掃き出して階段行列に"],
    "independence": [" 1次独立？", "は一次独立か", " 独立か従属か"],
    "eigen": ["の固有値と固有ベクトル", " 固有値 固有ベクトル", "のeigen"],
    "diagonalize": ["を対角化", " 対角化して", "の対角化 P と D"],
    "power": [],
    "product": [],
    "transpose": ["の転置", " 転置して", "のtranspose"],
    "inner": ["の内積", " 内積", "の内積は"],
    "cross": ["の外積", " 外積", "の外積は"],
    "norm": ["の大きさ", " ノルム", "の長さ"],
}

_FW = str.maketrans("0123456789", "０１２３４５６７８９")


def _rng(seed: int, inst_id: str, fmt: str) -> random.Random:
    return random.Random(f"{seed}:{inst_id}:{fmt}")


# ----------------------------------------------------------------- number text
def tex_num(s: str) -> str:
    v = to_sym(s)
    if v.is_Rational and not v.is_Integer:
        p, q = v.p, v.q
        return ("-" if p < 0 else "") + rf"\frac{{{abs(p)}}}{{{q}}}"
    return str(s)


def tex_matrix(m: list[list[str]]) -> str:
    rows = r" \\ ".join(" & ".join(tex_num(x) for x in row) for row in m)
    return r"\begin{pmatrix} " + rows + r" \end{pmatrix}"


def tex_col(v: list[str]) -> str:
    return tex_matrix([[x] for x in v])


def _unknowns(problem: dict, n: int) -> list[str]:
    names = (problem.get("params") or {}).get("unknowns")
    if names:
        out = names.split(",")
        if len(out) == n:
            return out
    if n <= len(VAR_NAMES):
        return VAR_NAMES[:n]
    return [f"x{i + 1}" for i in range(n)]


def equation_text(coeffs: list[str], rhs: str, names: list[str], *, spaced: bool = True, minus: str = "-") -> str:
    terms = []
    for c, name in zip(coeffs, names):
        v = to_sym(c)
        if v == 0:
            continue
        sign = "-" if v < 0 else "+"
        a = abs(v)
        coef = "" if a == 1 else (str(a) if a.is_Integer else f"({a})")
        terms.append((sign, f"{coef}{name}"))
    if not terms:
        lhs = "0"
    else:
        sign0, t0 = terms[0]
        parts = [("-" if sign0 == "-" else "") + t0]
        for sign, t in terms[1:]:
            parts.append(f" {sign} {t}" if spaced else f"{sign}{t}")
        lhs = "".join(parts)
    eq = f"{lhs} = {rhs}" if spaced else f"{lhs}={rhs}"
    return eq.replace("-", minus)


# ----------------------------------------------------------------- latex
def render_latex(inst: dict, rng: random.Random) -> str:
    p = inst["gold_problem"]
    op = inst["operation"]
    m = p.get("matrices") or {}
    v = p.get("vectors") or {}
    if op == "solve":
        a, b = system_parts(p)
        names = _unknowns(p, a.cols)
        eqs = [equation_text([str(x) for x in a.row(i)], str(b[i]), names) for i in range(a.rows)]
        body = r" \\ ".join(eqs)
        return rf"連立1次方程式 $\begin{{cases}} {body} \end{{cases}}$ を解いてください。"
    if op == "independence":
        vecs = m["vectors"]
        parts = ", ".join(rf"\boldsymbol{{a}}_{i + 1} = {tex_col(x)}" for i, x in enumerate(vecs))
        return f"ベクトル ${parts}$ {OP_JA[op]}"
    if op in ("inner", "cross", "norm"):
        a = "(" + ", ".join(tex_num(x) for x in v["a"]) + ")"
        if op == "norm":
            return rf"ベクトル $\boldsymbol{{a}} = {a}$ の{OP_JA[op]}"
        b = "(" + ", ".join(tex_num(x) for x in v["b"]) + ")"
        sym = r"\boldsymbol{a} \cdot \boldsymbol{b}" if op == "inner" else r"\boldsymbol{a} \times \boldsymbol{b}"
        return rf"$\boldsymbol{{a}} = {a},\ \boldsymbol{{b}} = {b}$ のとき、${sym}$ を求めてください。"
    if op == "product":
        return rf"$A = {tex_matrix(m['A'])},\ B = {tex_matrix(m['B'])}$ のとき、積 $AB$ を求めてください。"
    if op == "power":
        n = p["params"]["n"]
        return rf"$A = {tex_matrix(m['A'])}$ のとき、$A^{{{n}}}$ を求めてください。"
    a = tex_matrix(m["A"])
    if op in ("rref", "diagonalize"):
        return rf"行列 $A = {a}$ {OP_JA[op]}"
    return rf"行列 $A = {a}$ の{OP_JA[op]}"


# ----------------------------------------------------------------- ja_plain
def _plain_num(s: str) -> str:
    v = to_sym(s)
    if v.is_Rational and not v.is_Integer:
        return f"{'マイナス' if v < 0 else ''}{v.q}分の{abs(v.p)}"
    return str(s)


def _plain_rows(m: list[list[str]], name: str) -> str:
    rows = "、".join(f"{i + 1}行目が " + ", ".join(_plain_num(x) for x in row) for i, row in enumerate(m))
    return f"行列 {name} の{rows}"


def _plain_equation(coeffs: list[str], rhs: str, names: list[str]) -> str:
    """Equation in words: 「x の 2 倍と y の 3 倍の和から z を引くと 1」 style is ambiguous; use
    「x の係数が 2、y の係数が -3、z の係数が 1 で、右辺が 1」."""
    parts = "、".join(f"{n} の係数が {_plain_num(c)}" for c, n in zip(coeffs, names))
    return f"{parts}、右辺が {_plain_num(rhs)}"


def render_ja_plain(inst: dict, rng: random.Random) -> str:
    p = inst["gold_problem"]
    op = inst["operation"]
    m = p.get("matrices") or {}
    v = p.get("vectors") or {}
    if op == "solve":
        a, b = system_parts(p)
        names = _unknowns(p, a.cols)
        style = rng.choice(["coef", "eq"])
        lines = []
        for i in range(a.rows):
            coeffs = [str(x) for x in a.row(i)]
            if style == "coef":
                lines.append(f"{i + 1}つ目の式は {_plain_equation(coeffs, str(b[i]), names)}")
            else:
                lines.append(f"{i + 1}つ目の式は {equation_text(coeffs, str(b[i]), names)}")
        unk = "、".join(names)
        return f"未知数 {unk} の連立方程式を解いてください。" + "。".join(lines) + "です。"
    if op == "independence":
        vecs = "、".join(f"{i + 1}つ目が (" + ", ".join(_plain_num(x) for x in vec) + ")" for i, vec in enumerate(m["vectors"]))
        return f"列ベクトルが {len(m['vectors'])} 本あり、{vecs} です。これらが1次独立か1次従属か判定してください。"
    if op in ("inner", "cross", "norm"):
        a = ", ".join(_plain_num(x) for x in v["a"])
        if op == "norm":
            return f"ベクトル a の成分が {a} のとき、a の大きさを求めてください。"
        b = ", ".join(_plain_num(x) for x in v["b"])
        what = "内積 a・b" if op == "inner" else "外積 a×b"
        return f"ベクトル a の成分が {a}、ベクトル b の成分が {b} のとき、{what} を求めてください。"
    if op == "product":
        return f"{_plain_rows(m['A'], 'A')}、{_plain_rows(m['B'], 'B')} のとき、積 AB を求めてください。"
    if op == "power":
        return f"{_plain_rows(m['A'], 'A')} のとき、A の {p['params']['n']} 乗を求めてください。"
    rows = _plain_rows(m["A"], "A")
    if op in ("rref", "diagonalize"):
        return f"{rows} のとき、A {OP_JA[op]}"
    return f"{rows} のとき、{OP_JA[op]}"


# ----------------------------------------------------------------- messy
def _messy_num(s: str, rng: random.Random, p_fw: float = 0.15, p_bar: float = 0.3) -> str:
    v = to_sym(s)
    t = str(v) if not (v.is_Rational and not v.is_Integer) else f"{v.p}/{v.q}"
    if t.startswith("-") and rng.random() < p_bar:
        t = "ー" + t[1:]
    if rng.random() < p_fw:
        t = t.translate(_FW)
    return t


def _messy_matrix(m: list[list[str]], rng: random.Random) -> str:
    sep_entry = rng.choice([" ", ",", ", "])
    sep_row = rng.choice(["/", " / ", ";", "\n"])
    rows = [sep_entry.join(_messy_num(x, rng) for x in row) for row in m]
    body = sep_row.join(rows)
    if rng.random() < 0.4:
        body = "[" + body + "]"
    return body


def render_messy(inst: dict, rng: random.Random) -> str:
    p = inst["gold_problem"]
    op = inst["operation"]
    m = p.get("matrices") or {}
    v = p.get("vectors") or {}
    if op == "solve":
        a, b = system_parts(p)
        names = _unknowns(p, a.cols)
        minus = "ー" if rng.random() < 0.3 else "-"
        eqs = [equation_text([str(x) for x in a.row(i)], str(b[i]), names, spaced=False, minus=minus) for i in range(a.rows)]
        eqs = [e.translate(_FW) if rng.random() < 0.15 else e for e in eqs]
        sep = rng.choice([",", "、", " ", "\n"])
        return sep.join(eqs) + rng.choice(MESSY_OP["solve"])
    if op == "independence":
        vecs = " ".join("(" + ",".join(_messy_num(x, rng) for x in vec) + ")" for vec in m["vectors"])
        return vecs + rng.choice(MESSY_OP[op])
    if op in ("inner", "cross", "norm"):
        a = "(" + rng.choice([",", ", ", " "]).join(_messy_num(x, rng) for x in v["a"]) + ")"
        if op == "norm":
            return "a=" + a + rng.choice(MESSY_OP[op])
        b = "(" + rng.choice([",", ", ", " "]).join(_messy_num(x, rng) for x in v["b"]) + ")"
        return f"a={a} b={b}" + rng.choice(MESSY_OP[op])
    if op == "product":
        return f"A={_messy_matrix(m['A'], rng)} B={_messy_matrix(m['B'], rng)} " + rng.choice(["AB計算して", "のAB", "AかけるB"])
    if op == "power":
        n = p["params"]["n"]
        return f"A={_messy_matrix(m['A'], rng)} " + rng.choice([f"A^{n}", f"のA^{n}は", f"Aの{n}乗"])
    return _messy_matrix(m["A"], rng) + rng.choice(MESSY_OP[op])


RENDERERS = {"latex": render_latex, "ja_plain": render_ja_plain, "messy": render_messy}


def render(inst: dict, fmt: str, seed: int = 0) -> str:
    if fmt not in RENDERERS:
        raise ValueError(f"unknown format {fmt}")
    return RENDERERS[fmt](inst, _rng(seed, inst["id"], fmt))


def main(argv: list[str] | None = None) -> int:
    from variants import load_instances

    from build_dataset import DATA_DIR, write_jsonl

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=20261125)
    ap.add_argument("--data", type=Path, default=DATA_DIR)
    args = ap.parse_args(argv)
    rows = []
    for inst in load_instances(args.data):
        for fmt in FORMATS:
            rows.append({"id": inst["id"], "format": fmt, "question": render(inst, fmt, args.seed)})
    write_jsonl(args.data / "questions.jsonl", rows)
    print(json.dumps({"n_questions": len(rows)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
