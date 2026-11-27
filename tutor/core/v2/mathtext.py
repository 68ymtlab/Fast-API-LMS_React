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


def tidy(text: str) -> str:
    if not text or "$" not in text:
        return text
    return _MATH.sub(lambda m: _fix(m.group(0)), text)
