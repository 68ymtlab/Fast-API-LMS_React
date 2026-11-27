"""回答の数式（$…$ / $$…$$）の中に書かれた日本語を \\text{…} で囲む。

モデルは「$0x + 0y = (0でない数)$」のように、数式の中に日本語を書くことがある。
KaTeX は数式の中の文字を斜体の数式用の書体で並べるので、日本語が読みにくくなる。
すでに \\text{} などの中にある日本語はそのまま。
"""
from __future__ import annotations

import re

_MATH = re.compile(r"(\$\$.+?\$\$|\$[^$\n]+?\$)", re.S)
_JA = re.compile(r"[ぁ-んァ-ヶーｦ-ﾟ一-龯々〆、。「」（）・]+(?:\s+[ぁ-んァ-ヶーｦ-ﾟ一-龯々〆、。「」（）・]+)*")
_TEXTCMD = re.compile(r"\\(?:text|mathrm|textrm|mbox|textbf|mathbf|operatorname)\s*\{[^{}]*\}")


def _fix(seg: str) -> str:
    keep: list[str] = []

    def hold(m: re.Match) -> str:
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"

    s = _TEXTCMD.sub(hold, seg)
    s = _JA.sub(lambda m: r"\text{" + m.group(0) + "}", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], s)


# ベクトルを \mathbb{a}（黒板太字の小文字）で書いてしまうことがある。教科書の書き方（太字）に直す。\mathbb{R} などの大文字はそのまま
_BB_LOWER = re.compile(r"\\mathbb\s*\{\s*([a-z])\s*\}")


# \begin{array}{c|c} … 1 & 2 & 1 & 0 \\ … のように、列の指定より実際の列が多いと、数式の表示がエラーになる。
# 列の指定を実際の列の数に合わせる（縦線が 1 本で列が偶数なら、真ん中に縦線：cc|cc）
_ARRAY = re.compile(r"\\begin\{array\}\{([^{}]*)\}(.*?)\\end\{array\}", re.S)


def _fix_array(m: re.Match) -> str:
    spec, body = m.group(1), m.group(2)
    n_spec = len(re.findall(r"[lcr]", spec))
    rows = [r for r in re.split(r"\\\\", body) if r.strip()]
    n_cols = max((r.count("&") + 1 for r in rows), default=n_spec)
    if n_cols <= n_spec:
        return m.group(0)
    if spec.count("|") == 1 and n_cols % 2 == 0:
        new = "c" * (n_cols // 2) + "|" + "c" * (n_cols // 2)
    else:
        new = spec + "c" * (n_cols - n_spec)
    return "\\begin{array}{" + new + "}" + body + "\\end{array}"


def tidy(text: str) -> str:
    if not text or "$" not in text:
        return text
    return _MATH.sub(lambda m: _ARRAY.sub(_fix_array, _BB_LOWER.sub(r"\\boldsymbol{\1}", _fix(m.group(0)))), text)
