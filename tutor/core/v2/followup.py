"""会話の続きの質問（「もっと簡単に言って」「じゃあ固有ベクトルは？」「なんで？具体例で」）を、前のやりとりから
1 つで読める質問に書き直す。

LMS の画面の確認（reports/tutor_eval/debug2_qs.json の h1〜h3）：qa の流れは毎回送られた文だけで答えていたので、
「固有値ってなに？」のあとの「もっと簡単に言って」を「この概念を最も簡潔に定義すると何か」と分けて教科書に無いとし、
中身の無い文を返した。書き直すのは、会話の途中で、短く、前を指す言葉がある発言だけ（ほかの質問は今までどおり）。

2026-12-17：会話の評価（reports/tutor_eval/multiturn、35 会話・152 ターン）で、2 ターン目以降 117 ターン中 52 ターンで
流れが切れた。「(2,2)だけもう一回」「逆行列をどちらから掛けるかだけ教えてください」のように、短くないか前を指す言葉が無い
発言は書き直されず、答えの段は前の問題を知らないまま答えた（質問の数だけで別の行列を作った、など）。
そこで、会話の途中の発言は毎回書き直しにかける（TUTOR_FOLLOWUP=short で前の決め方に戻せる）。新しい問題・一般的な質問は
モデルがそのまま返す。書き直しが学生の数を落とすか、会話に無い数を足したら、書き直しは使わない（check）。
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
    "あなたは線形代数のチューターの前処理係です。学生の最新の発言は、前のやりとりの続きかもしれません。"
    "前のやりとりを読まなくても同じ意味になる 1 つの質問に書き直してください。\n"
    "- 発言がそれだけで意味の通る質問なら（問題の数がすべて書いてある、前と関係のない新しい問題、"
    "「そもそも〇〇って何？」のような一般的な質問）、発言をそのまま返す。\n"
    "- 前の問題の続きなら、その問題の行列・ベクトル・連立方程式・点・変換の条件を、前のやりとりに書かれた成分のまま書き込む。"
    "何を求めるのか（どの成分か、どちらの積か、何を使うのか）もはっきり書く。"
    "指示語（それ・この行列・さっきの など）や省かれた話題も、具体的な用語・行列・数に置きかえる。\n"
    "- 会話の中で同じ名前（A など）が決め直されていたら、いちばん新しいものを使う。"
    "学生が「最初の A」のようにはっきり指していれば、それを使う。\n"
    "- 書き直した質問の中では、1 つの名前（A・B など）を 1 つの行列にだけ使う。前の問題の行列と今の行列で名前が重なるときは、"
    "「最初の B = （成分）」「新しい A = （成分）」のように呼び分ける。\n"
    "- 「じゃあ〜なら？」「〜だったら？」のように条件だけを変えた発言は、前と同じものを求める質問にする"
    "（前に逆行列を求めていたなら、新しい条件での逆行列を求める）。\n"
    "- チューターが前に出した結果を使う質問（「その逆行列で」「さっきの BA の行列式」）では、それが何の結果か"
    "（例：前の問題の行列 A = （成分） の逆行列）を書く。チューターの答えに書かれた値を写すときは、何の結果かも一緒に書く。\n"
    "- 学生が自分について言ったこと（わかったところ、勘違い、自分の答えや計算）は落とさずに残す。"
    "自分の考えや思い込みを言っただけの発言でも、前の問題の続きなら、その問題の式や行列を書き込む。"
    "学生の発言にある数・式は、すべて残す。\n"
    "- 学生が聞きたいこと・頼んでいること（もっと簡単に、例を出して、理由を知りたい、そこだけ など）はそのまま残す。答えは書かない。\n"
    "- 前のやりとりに無い内容・数は足さない。学生の言い方の意味が決めきれないところは、別の言葉に読みかえず、学生の言葉のまま残す。\n"
    "- 学生の口調（です・ます／くだけた言い方）のまま、1 文から 3 文で。\n"
    'JSON だけを返す：{"standalone": "書き直した質問"}'
)
SCHEMA = {"type": "object", "properties": {"standalone": {"type": "string"}}, "required": ["standalone"],
          "additionalProperties": False}


def enabled() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") != "0"


def _short_only() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") == "short"


def needs(text: str, history: list[dict] | None) -> bool:
    """書き直しにかけるか。前のやりとりがある発言はすべて（TUTOR_FOLLOWUP=short なら、短く前を指す言葉がある発言だけ）。"""
    if not history or not any(h.get("role") == "user" for h in history):
        return False
    t = (text or "").strip()
    if _short_only():
        return 0 < len(t) <= MAX_LEN and bool(_MARK.search(t))
    return len(t) > 0


TURNS = 6  # 書き直しに見せる往復の数（turn.HISTORY_KEEP = 12 件 = 6 往復）


def _history_text(history: list[dict], turns: int = TURNS) -> str:
    rows = [h for h in history if h.get("role") in ("user", "assistant")][-2 * turns:]
    out = []
    for h in rows:
        who = "学生" if h["role"] == "user" else "チューター"
        body = re.sub(r"\s+", " ", str(h.get("text") or "")).strip()
        asked = re.sub(r"\s+", " ", str(h.get("asked") or "")).strip()
        if asked and asked != body:
            body = f"{body}（＝{asked}）"  # 前に書き直した質問。前の問題の数がここに書いてある
        if body:
            out.append(f"{who}: {body}")
    return "\n".join(out)


_FW = str.maketrans("０１２３４５６７８９．", "0123456789.")
_NUM = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text: str) -> list[str]:
    return _NUM.findall((text or "").translate(_FW))


def check(text: str, q: str, history_text: str) -> str:
    """書き直しを使ってよいか。だめなら理由（空なら使ってよい）。
    学生の発言の数はすべて書き直しに残り、書き直しの数はすべて発言か前のやりとりにあること（計算に使う数は質問の数から
    確かめているので、書き直しが数を作ると、その確かめをすり抜ける）。"""
    got = _numbers(q)
    lost = [n for n in dict.fromkeys(_numbers(text)) if n not in got]
    if lost:
        return f"lost_numbers:{lost[:5]}"
    seen = set(_numbers(text)) | set(_numbers(history_text))
    new = [n for n in dict.fromkeys(got) if n not in seen]
    if new:
        return f"new_numbers:{new[:5]}"
    clash = _name_clash(q)
    if clash:
        return f"name_clash:{clash}"
    return ""


_NAMED = re.compile(r"(?<![A-Za-z])([A-Z])\s*=\s*(\[\[[^\]]*\](?:\s*,\s*\[[^\]]*\])*\s*\])")
_QUAL = re.compile(r"(最初の|はじめの|初めの|前の|元の|もとの|新しい|今の|別の)\s*(?:行列\s*)?$")


def _name_clash(q: str) -> str:
    """同じ名前（呼び分けの言葉も同じ）に、違う行列を 2 つ書いていればその名前（会話の評価 m023：書き直しが新しい A と
    最初の問題の A を両方「A = …」と書き、答えの段が古い A を使った）。"""
    seen: dict[tuple[str, str], str] = {}
    for m in _NAMED.finditer(q):
        qual = _QUAL.search(q[max(0, m.start() - 12):m.start()])
        key = ((qual.group(1) if qual else ""), m.group(1))
        body = re.sub(r"\s+", "", m.group(2)).replace("−", "-")
        if key in seen and seen[key] != body:
            return m.group(1)
        seen[key] = body
    return ""


def rewrite(llm, text: str, history: list[dict], info: dict | None = None) -> str | None:
    """1 つで読める質問（書き直せない・使えなければ None。info に理由を書く）。"""
    hist = _history_text(history)
    user = f"前のやりとり:\n{hist}\n\n学生の最新の発言: {text.strip()}"
    data = llm.json("followup", SYSTEM, user, schema_name="v2_followup", schema=SCHEMA, max_tokens=600)
    q = str((data or {}).get("standalone") or "").strip()
    if not q or len(q) > MAX_OUT:
        if info is not None:
            info["rejected"] = "empty" if not q else "too_long"
        return None
    why = check(text, q, hist)
    if why:
        if info is not None:
            info["rejected"], info["proposed"] = why, q[:MAX_OUT]
        return None
    return q


MAX_OUT = 500  # 3×3 の行列や連立方程式を書き込むと 300 字を超えることがある


_LEAD = re.compile(r"^（「.*?」として答えます）\s*", re.DOTALL)


def strip_lead(text: str) -> str:
    """答えの最初の受け取り方の 1 行を外す（会話の記録に残す答えの本文が、この行で埋まらないように）。"""
    return _LEAD.sub("", text or "", count=1)


def lead_line(question: str) -> str:
    """答えの最初に置く 1 行（どう受け取ったかを学生に見せる）。"""
    return f"（「{question}」として答えます）"
