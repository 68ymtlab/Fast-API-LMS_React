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
_BB_LOWER = re.compile(r"\\mathbb\s*\{\s*([a-z0-9])\s*\}")  # \mathbb{0}（零ベクトル）も太字に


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


# ---------------------------------------------------------------------------
# モデルが自分で計算した行列の積を確かめる（比較 6 回目：BA の 2 成分を誤った）
# 「(行列)(行列) = … = (数だけの行列)」の形を見つけ、最後の行列が積と違えば正しい値に置きかえる
# ---------------------------------------------------------------------------

_PMAT = re.compile(r"\\begin\{([pbv]?matrix)\}(.*?)\\end\{\1\}", re.S)


def _num_matrix(body: str):
    from fractions import Fraction
    rows = [r for r in re.split(r"\\\\", body) if r.strip()]
    out = []
    for r in rows:
        row = []
        for c in r.split("&"):
            c = c.strip().replace("−", "-").replace(" ", "")
            m = re.fullmatch(r"(-?)\\[dt]?frac\{(\d+)\}\{(\d+)\}", c)
            try:
                row.append(Fraction(int(m.group(2)), int(m.group(3))) * (-1 if m.group(1) else 1) if m else Fraction(c))
            except (ValueError, ZeroDivisionError):
                return None
        out.append(row)
    return out if out and len({len(r) for r in out}) == 1 else None


def _fmt(x) -> str:
    if x.denominator == 1:
        return str(x.numerator)
    return ("-" if x < 0 else "") + f"\\frac{{{abs(x.numerator)}}}{{{x.denominator}}}"


def fix_products(text: str, log: list | None = None) -> str:
    def seg_fix(seg: str) -> str:
        ms = list(_PMAT.finditer(seg))
        repl = {}
        for i in range(len(ms) - 2):
            a, b = ms[i], ms[i + 1]
            if seg[a.end():b.start()].strip(" \\cdot") != "":
                continue  # 2 つの行列が並んでいる（積）ときだけ
            A, B = _num_matrix(a.group(2)), _num_matrix(b.group(2))
            if not A or not B or len(A[0]) != len(B):
                continue
            # 積のあとの「= …」の中で、最初の「数だけの行列」を結果とみなす
            prev = b
            for c in ms[i + 2:]:
                between = seg[prev.end():c.start()]  # 直前の行列との間は「=」だけ（文や別の式があれば、積の結果ではない）
                prev = c
                if between.strip() != "=":
                    break
                C = _num_matrix(c.group(2))
                if C is None:
                    continue
                P = [[sum(A[r][k] * B[k][q] for k in range(len(B))) for q in range(len(B[0]))] for r in range(len(A))]
                if len(C) == len(P) and len(C[0]) == len(P[0]) and C != P:
                    kind = c.group(1)
                    repl[c.span()] = f"\\begin{{{kind}}}" + " \\\\ ".join(" & ".join(_fmt(x) for x in row) for row in P) + f"\\end{{{kind}}}"
                    if log is not None:
                        log.append({"wrote": c.group(0), "fixed": repl[c.span()]})
                break
        for (s, e) in sorted(repl, reverse=True):
            seg = seg[:s] + repl[(s, e)] + seg[e:]
        return seg

    if not text or "matrix" not in text:
        return text
    return _MATH.sub(lambda m: seg_fix(m.group(0)), text)



# ---------------------------------------------------------------------------
# 教科書の用語・記号にそろえる（意味は変わらない置きかえだけ）
# ---------------------------------------------------------------------------

_TERMS = [("ランク", "階数"), ("線形結合", "1次結合"), ("デ・モアブル", "ド・モアブル"), ("ド・モアーブル", "ド・モアブル"), ("手性", "向き")]
_DET_LEFT = re.compile(r"\\(?:det|operatorname\{det\})\s*\\left\(\s*(.*?)\s*\\right\)")
_DET_PAREN = re.compile(r"\\(?:det|operatorname\{det\})\s*\(([^()$]*)\)")
_DET_NAME = re.compile(r"\\(?:det|operatorname\{det\})\s*([A-Z](?:\^\{?-?1\}?|')?)(?![A-Za-z])")
_DET_TEXT = re.compile(r"(?<![A-Za-z\\])det\s*([A-Z])(?![A-Za-z])")


def textbook_terms(text: str) -> str:
    if not text:
        return text
    out = []
    pos = 0
    for m in _MATH.finditer(text):
        out.append(_plain_terms(text[pos:m.start()]))
        seg = m.group(0)
        seg = _DET_LEFT.sub(lambda k: f"\\left|{k.group(1)}\\right|", seg)
        seg = _DET_PAREN.sub(lambda k: f"|{k.group(1)}|", seg)
        seg = _DET_NAME.sub(lambda k: f"|{k.group(1)}|", seg)
        out.append(seg)
        pos = m.end()
    out.append(_plain_terms(text[pos:]))
    return "".join(out)


def _plain_terms(t: str) -> str:
    for a, b in _TERMS:
        t = t.replace(a, b)
    return _DET_TEXT.sub(lambda k: f"|{k.group(1)}|", t)
