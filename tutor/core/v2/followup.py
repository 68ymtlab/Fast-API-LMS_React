"""会話の続きの質問（「もっと簡単に言って」「じゃあ固有ベクトルは？」「なんで？具体例で」）を、前のやりとりから
1 つで読める質問に書き直す。

LMS の画面の確認（reports/tutor_eval/debug2_qs.json の h1〜h3）：qa の流れは毎回送られた文だけで答えていたので、
「固有値ってなに？」のあとの「もっと簡単に言って」を「この概念を最も簡潔に定義すると何か」と分けて教科書に無いとし、
中身の無い文を返した。書き直すのは、会話の途中で、短く、前を指す言葉がある発言だけ（ほかの質問は今までどおり）。
"""
from __future__ import annotations

import os
import re

MAX_LEN = 40  # これより長い発言は、それだけで読める質問として扱う
_MARK = re.compile(
    r"^(?:じゃあ|じゃ|では|それ|これ|その|この|あと|もっと|さらに|なんで|なぜ|どうして|例|具体例|さっき|今の|いまの|上の|前の|"
    r"同じ|逆に|ほかに|他に|続き|つまり|ということは|え[、？?]?)"
    r"|(?:それ|これ|その|この|さっき|上の|今の|いまの|前の|同じ)(?:行列|ベクトル|式|答え|問題|例|方法|やり方|計算|固有値|場合|とき)?(?:は|って|の|を|で|が)"
    r"|もっと|具体例|例を|例で|簡単に|わかりやすく|分かりやすく|詳しく|言い換え")

SYSTEM = (
    "あなたは線形代数のチューターの前処理係です。学生の最新の発言は、直前のやりとりの続きです。"
    "前のやりとりを読まなくても意味が通る 1 つの質問に書き直してください。\n"
    "- 学生が聞きたいこと・頼んでいること（もっと簡単に、例を出して、理由を知りたい など）はそのまま残す。答えは書かない。\n"
    "- 指示語（それ・この行列・さっきの など）や省かれた話題は、前のやりとりの具体的な用語・行列・ベクトル・数に置きかえる。"
    "行列・ベクトルは前のやりとりに書かれた成分をそのまま書く。\n"
    "- 前のやりとりに無い内容・数は足さない。チューターの答えの内容（値・結論）は質問に入れない。\n"
    "- 学生の口調（です・ます／くだけた言い方）のまま、1 文か 2 文で。\n"
    "- 前のやりとりと関係のない新しい質問なら、発言をそのまま返す。\n"
    'JSON だけを返す：{"standalone": "書き直した質問"}'
)
SCHEMA = {"type": "object", "properties": {"standalone": {"type": "string"}}, "required": ["standalone"],
          "additionalProperties": False}


def enabled() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") != "0"


def needs(text: str, history: list[dict] | None) -> bool:
    """前のやりとりがあり、短く、前を指す言葉がある発言か。"""
    if not history or not any(h.get("role") == "user" for h in history):
        return False
    t = (text or "").strip()
    return 0 < len(t) <= MAX_LEN and bool(_MARK.search(t))


def _history_text(history: list[dict], turns: int = 2) -> str:
    rows = [h for h in history if h.get("role") in ("user", "assistant")][-2 * turns:]
    out = []
    for h in rows:
        who = "学生" if h["role"] == "user" else "チューター"
        body = re.sub(r"\s+", " ", str(h.get("text") or "")).strip()
        if body:
            out.append(f"{who}: {body}")
    return "\n".join(out)


def rewrite(llm, text: str, history: list[dict]) -> str | None:
    """1 つで読める質問（書き直せなければ None）。"""
    user = f"前のやりとり:\n{_history_text(history)}\n\n学生の最新の発言: {text.strip()}"
    data = llm.json("followup", SYSTEM, user, schema_name="v2_followup", schema=SCHEMA, max_tokens=400)
    q = str((data or {}).get("standalone") or "").strip()
    if not q or len(q) > 300:
        return None
    return q


def lead_line(question: str) -> str:
    """答えの最初に置く 1 行（どう受け取ったかを学生に見せる）。"""
    return f"（「{question}」として答えます）"
