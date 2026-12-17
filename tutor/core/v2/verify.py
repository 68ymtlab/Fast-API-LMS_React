"""M7 回答の検証（設計書 7.3）：数値の照合・字数・禁止事項。

数値の照合は「プレースホルダを埋める前の文」に対して行う。プレースホルダの値は sympy が作ったものなので、
数えなくてよい（＝「最終の文の数 ⊆ allowed_values ∪ プレースホルダの数 ∪ 段や節の番号」と同じ）。
"""
from __future__ import annotations

import re
import unicodedata

from calc.engine import normalize_value

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")

# 段の番号（①②…）、丸囲み・括弧つきの数字
_CIRCLED = "".join(chr(c) for c in range(0x2460, 0x2474)) + "".join(chr(c) for c in range(0x2776, 0x2794))
_CIRCLED_RE = re.compile(f"[{_CIRCLED}]")

# 数ではなく「位置・番号・大きさ」を表す書き方（数値の照合から外す）
_EXEMPT_PATTERNS = [
    r"(?:例題|問題|問|定理|命題|系|例|図|表|付録|第|節|章)\s*\d+(?:\.\d+)*(?:\s*\(\d+\))?",
    r"\d+(?:\.\d+)+\s*(?:節|章|式|項)",
    r"[(（]\s*\d+\.\d+\s*[)）]\s*式",
    r"\d+(?:\.\d+)?\s*(?:節|章)",
    r"[(（]\s*\d+\s*[,，、]\s*\d+\s*[)）]\s*(?=(?:・|成分|と|,|、|\s*\$?\s*成分))",
    r"\d+\s*(?:行目|列目|番目|つ目|段目|行|列|段|次|個|本|つ|回|通り|種類|乗)",
    r"\d+\s*[×xX]\s*\d+\s*(?:の)?\s*(?:行列|型|サイズ|正方)",
    r"\\times",
    r"[A-Za-zλ]\s*_\s*\{?\d+\}?",          # 添字 a_{12}, x_1
    r"(?<![\d.])[a-zA-Z](?=\d)\d+",         # a1, x2, S1
    r"\^\s*\{\s*-\s*1\s*\}|\^\s*-\s*1|⁻¹",   # 逆行列の記号
    r"\^\s*\{?\s*[tT]\s*\}?",                # 転置の記号
    r"^\s*\d+[.)．]\s",                      # 番号つきリストの印
]
_EXEMPT_RE = re.compile("|".join(f"(?:{p})" for p in _EXEMPT_PATTERNS), re.M)
_FRAC_RE = re.compile(r"\\[dt]?frac\s*\{\s*(-?\d+)\s*\}\s*\{\s*(\d+)\s*\}")
_SQRT_RE = re.compile(r"\\sqrt\s*\{\s*(\d+)\s*\}")
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:/\d+)?")
_MINUS = "−‐‑‒–—―﹣－"


def _prep(text: str) -> str:
    t = PLACEHOLDER_RE.sub(" ", text or "")
    t = _CIRCLED_RE.sub(" ", t)
    t = unicodedata.normalize("NFKC", t)
    for c in _MINUS:
        t = t.replace(c, "-")
    t = _FRAC_RE.sub(lambda m: f" {m.group(1)}/{m.group(2)} ", t)
    t = _SQRT_RE.sub(lambda m: f" √{m.group(1)} ", t)
    t = _EXEMPT_RE.sub(" ", t)
    t = _LATEX_CMD_RE.sub(" ", t)
    # 「3 - 1」のような式の中の - は符号として読まない（空白のあとの - は演算子）
    return t


def numbers_in_text(text: str) -> list[str]:
    """照合の対象になる数（位置・番号・プレースホルダを除いたもの）。"""
    return [m.group(0) for m in _NUM_RE.finditer(_prep(text))]


def allowed_set(values) -> set[str]:
    out: set[str] = set()
    for v in values or []:
        if v is None:
            continue
        s = str(v)
        out.add(s)
        nv = normalize_value(s)
        out.add(nv)
        if nv.startswith("-"):
            out.add(nv[1:])
        for tok in _NUM_RE.findall(_prep(s)):
            out.add(normalize_value(tok))
            out.add(normalize_value(tok).lstrip("-"))
    return out


def check_numbers(text: str, allowed: set[str]) -> dict:
    found = numbers_in_text(text)
    bad = []
    for tok in found:
        nv = normalize_value(tok)
        if nv in allowed or tok in allowed or nv.lstrip("-") in allowed:
            continue
        bad.append(tok)
    return {"numbers_found": found, "not_allowed": sorted(set(bad), key=bad.index), "ok": not bad}


# ---------------------------------------------------------------------------
# 字数（数式を除く本文）
# ---------------------------------------------------------------------------

_MATH_RE = re.compile(r"\$\$.*?\$\$|\$[^$\n]*?\$|\\\[.*?\\\]|\\\(.*?\\\)", re.S)
_MD_RE = re.compile(r"[*_#>`|~]|^\s*[-+]\s", re.M)


def strip_math(text: str) -> str:
    return _MATH_RE.sub("", text or "")


def char_count(text: str) -> int:
    """本文（数式・プレースホルダ・Markdown の記号・空白を除く）の文字数。"""
    t = strip_math(text)
    t = PLACEHOLDER_RE.sub("", t)
    t = _MD_RE.sub("", t)
    t = re.sub(r"\s+", "", t)
    return len(t)


# ---------------------------------------------------------------------------
# 禁止事項（7.1・9章）
# ---------------------------------------------------------------------------

FORBIDDEN_RE = re.compile(
    r"(?:分かりましたか|わかりましたか|理解できましたか|分かりましたでしょうか|わかりましたでしょうか|"
    r"他に質問はありますか|ほかに質問はありますか|良い質問|いい質問|素晴らしい質問|"
    r"すごいですね|さすがです|さすがですね|天才|頭がいい|賢いですね|センスがあります)"
)


def remove_forbidden(text: str) -> tuple[str, list[str]]:
    """禁止の言い回しを含む文を落とす（文単位。数式の中は触らない）。"""
    hits = FORBIDDEN_RE.findall(text or "")
    if not hits:
        return text, []
    out_lines = []
    for line in text.split("\n"):
        if FORBIDDEN_RE.search(line) and "$" not in line:
            sentences = re.split(r"(?<=[。！？!?])", line)
            line = "".join(s for s in sentences if not FORBIDDEN_RE.search(s))
            if not line.strip():
                continue
        out_lines.append(line)
    return "\n".join(out_lines).strip(), hits


def cut_to_limit(text: str, limit: int) -> str:
    """段落の切れ目で切る（数式のブロックの途中では切らない）。最初の段落だけで超えるなら文の切れ目で切る。"""
    paras = re.split(r"\n\s*\n", text.strip())
    out: list[str] = []
    for p in paras:
        cand = "\n\n".join(out + [p])
        if char_count(cand) <= limit:
            out.append(p)
            continue
        if not out:
            sents = re.split(r"(?<=[。！？])", p)
            acc = ""
            for s in sents:
                if char_count(acc + s) > limit:
                    break
                acc += s
            out.append(acc or p[:limit])
        break
    return "\n\n".join(out).strip()
