"""説明の回答を、渡した教科書の抜粋と照らし合わせ、食い違う・誤っている主張の文だけを直す。

監査で重大な推論の誤りがあった回答 35 件（誤り 42 件）と、誤りなしの説明の回答 45 件で測ると（考えさせない判定）、
既知の誤り 8 件を同じ所で見つけ、誤りなしの回答では 1 件も挙げなかった（中央値 7.5 秒）。見つけるのは一部だが、
挙げたものはほぼ本当の誤りなので、挙げた文だけを理由つきで書き直す（claim_check の 1 文の書き直しを使う）。
同じ質問に 2 回答えさせて結論を比べるやり方は、重大な誤りの 8 問を 1 問も見つけなかったので使わない。
TUTOR_GROUND_CHECK=0 で止める。

2026-12-04（E2）：書いたあとの考えさせる確かめ（verify_claims）を既定にしたので、既定では動かさない（TUTOR_GROUND_CHECK=1 で動かす）。
hold6_*・effort_* の監査の重大な誤り 76 件（説明の回答 59 件）で、verify_claims（考える量 low）は 52 件を同じ所で見つけ、
誤りなしの回答 60 件で何かを挙げたのは 3 件。この照合は同じ回答の一部（12 件中 3 件）しか見つけず、挙げた文を 1 文だけ
書き直すので、前後と矛盾した（h056）。verify_claims を止めた（TUTOR_VERIFY=0）ときは、これまでどおり動かす。
"""
from __future__ import annotations

import os
import re
from difflib import SequenceMatcher

from . import claim_check as CC
from . import prompts_v2 as P

SYSTEM = """あなたは大学 1 年の線形代数の採点者です。学生の質問、教科書の抜粋（チューターに根拠として渡したもの）、用語表、チューターの回答を渡します。
回答の本文から、次の主張を探します。
(a) 教科書の抜粋・用語表と食い違う主張（定義・定理の条件・記号・向き・名前の取り違え）
(b) 数学的に誤っている主張（条件・向き・必要十分・例外の見落とし、過度の一般化、同じ操作と逆の操作の取り違え、自己矛盾）
(c) 「システムが計算した結果」（コードが計算した正しい値）と食い違う主張（その問題について本文が自分で計算・推論した値や式）
言い方が少し雑なだけ・説明が足りないだけ・教科書に書いていないが正しいことは挙げません。確かに誤りと言えるものだけを挙げます。
「この問題の計算」「計算の例」「比べてみる」のブロックはコードが計算したものなので確かめません。
quote は回答からそのまま写した短い引用（20〜60 字）。JSON {"errors": [{"quote": "...", "why": "..."}]} だけを書く（無ければ空の配列）。

""" + P.GLOSSARY
SCHEMA = {"type": "object", "properties": {"errors": {"type": "array", "items": {"type": "object", "properties": {
    "quote": {"type": "string"}, "why": {"type": "string"}}, "required": ["quote", "why"]}}}, "required": ["errors"]}
MAX_FIX = 3


def enabled() -> bool:
    v = os.environ.get("TUTOR_GROUND_CHECK", "").strip()
    if v:
        return v != "0"
    return os.environ.get("TUTOR_VERIFY", "1") == "0"


def check(llm, question: str, context: str, text: str, facts: str = "") -> list[dict]:
    user = (f"質問: {question}\n\n教科書の抜粋:\n{(context or '（なし。教科書に答えが見つからなかった）')[:6000]}\n\n"
            + (f"システムが計算した結果（正しい）:\n{facts}\n\n" if facts else "")
            + f"回答:\n{text}")
    data = llm.json("ground_check", SYSTEM, user, schema_name="ground_check", schema=SCHEMA, max_tokens=800) or {}
    return [e for e in (data.get("errors") or []) if isinstance(e, dict) and str(e.get("quote") or "").strip()][:MAX_FIX]


def _norm(s: str) -> str:
    return re.sub(r"[\s$\\{}()（）「」、。,.*]", "", s or "")


def locate(text: str, quote: str) -> str | None:
    """引用を含む文（。で区切る。数式だけの行は対象にしない）。見つからなければ None。"""
    q = _norm(quote)
    if len(q) < 4:
        return None
    best, best_n = None, 0
    for line in (text or "").split("\n"):
        if not line.strip() or line.lstrip().startswith(("$$", "[[fig:", "<!--", "（検算：")):
            continue
        for sent in re.split(r"(?<=[。！？])", line):
            s = _norm(sent)
            if not s:
                continue
            m = SequenceMatcher(None, q, s).find_longest_match(0, len(q), 0, len(s))
            if m.size > best_n:
                best, best_n = sent.strip(), m.size
    return best if best and best_n >= min(8, max(4, len(q) // 2)) else None


def check_and_fix(llm, question: str, context: str, text: str, facts: str = "") -> tuple[str, dict]:
    """(直した本文, 記録)。挙げられた主張を含む文を、理由を添えて 1 文ずつ書き直す。"""
    info: dict = {"flagged": [], "fixed": []}
    flags = check(llm, question, context, text, facts)
    for e in flags:
        sent = locate(text, e["quote"])
        info["flagged"].append({"quote": e["quote"][:200], "why": str(e.get("why", ""))[:200], "located": bool(sent)})
        if not sent:
            continue
        new = CC._fix(llm, question, text, sent, str(e.get("why", "")))
        if new and new != sent and len(new) <= max(3 * len(sent), 200):
            text = text.replace(sent, new, 1)
            info["fixed"].append({"before": sent[:200], "after": new[:200]})
    return text, info
