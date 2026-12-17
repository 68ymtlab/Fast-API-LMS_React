"""教科書に答えがあるかの判定（M4.5）。検索した上位の塊に、質問の答えが「書かれているか」を判定する。

full    … 教科書に答えが書かれている → 教科書の内容を解説する（根拠の塊を骨組みにする）
partial … 一部だけ書かれている       → 教科書の部分を解説し、足りない部分は「教科書外の補足」と区切って補う
none    … 書かれていない             → 「教科書には載っていない」と知らせて、モデルの知識で答える

評価（rag/reports/tutor_v2_answerability.md、ベンチ v2 dev）:
  答えの塊が上位5件にある問 127問 → full 91%・partial 8%・none 1.6%、根拠の塊が正解 98%
  教科書外の話題 23問 → none 100%。1件ずつで 1.7 秒（中央値）。
  検索の1位の点数が SCORE_GATE 以下なら判定を省いて none にする（教科書外 15/23 を即決、答えのある問を省いた例は 0/127）。
"""
from __future__ import annotations

from . import cite

SCORE_GATE = 0.05
# 検索の 1 位がこれ以上なのに「none」と判定されたら「partial」にする（教科書の関連する内容で答え、足りない所だけを知らせる）。
# 例：「固有値が重解のときは」「行列式が 0 の意味」で、関連の強い節（0.8〜0.99）があるのに「教科書外」と知らせていた
STRONG_SCORE = 0.8
MAX_CHARS_PER_UNIT = 1500

SYSTEM = """あなたは、教科書の抜粋に質問の答えが書かれているかを判定する係です。答えを作る必要はありません。
判定の決まり:
- 「書かれているか」で判定する。あなたの一般知識で補えるか、ではない。
- full: 抜粋のどれかに、質問の答えそのもの（定義・手順・理由・結論）が書かれている。
- partial: 答えの一部だけが書かれている（例：定義はあるが、聞かれている理由や使い方は書かれていない）。
- none: 答えが書かれていない。関連する用語が出てくるだけなら none。
- 「なぜ」を聞く質問は、理由が書かれているときだけ full。式や結論だけなら partial か none。
- 質問が誤解を含む確認（「〜ですよね？」「〜で合っていますか？」）の場合は、抜粋から正しい内容が分かれば full とする
  （誤解を正せるだけの記述があればよい）。
- support には、答えが書かれている抜粋の番号を、主なものから最大2個入れる（none なら空）。
- missing は partial と none のときだけ、書かれていない部分を40字以内で書く。full のときは空文字。"""

SCHEMA = {"type": "object", "properties": {
    "verdict": {"type": "string", "enum": ["full", "partial", "none"]},
    "support": {"type": "array", "items": {"type": "integer"}},
    "missing": {"type": "string", "maxLength": 80}},
    "required": ["verdict", "support", "missing"], "additionalProperties": False}


def excerpts(results: list[dict], max_chars: int = MAX_CHARS_PER_UNIT) -> str:
    lines = []
    for i, r in enumerate(results):
        where = cite.place(cite.locate(r)) or "場所不明"
        body = (r.get("content") or "").strip()
        if len(body) > max_chars:
            body = body[:max_chars] + "…（以下略）"
        lines.append(f"[{i + 1}] 場所: {where} ／ 種類: {r.get('type', '')}\n{body}")
    return "\n\n".join(lines)


# 聞かれたことだけに答える回答（strict_answer、TUTOR_STRICT_ANSWER）の判定。教科書に無いと判定すると説明しないので、
# 判定の none が回答の拒否になる。PoC の 43 問で、教科書の記述を組み合わせれば答えられる質問を none にして答えなかった
# （h062：定理3.4 の証明が転置そのもの、h053：2.2 の AB = (ad−bc)E）。組み合わせて言える答えは書かれているとみなす
STRICT_NOTE = """
- 抜粋のいくつかの記述（定義・定理・証明・注・例題の解答）を組み合わせれば答えが言えるときも、書かれているとみなす
  （組み合わせで質問の全部に答えられるなら full、一部なら partial）。あなたの一般知識を足さないと言えないことだけを「書かれていない」とする。
- 「なぜ」を聞く質問で、その事実の証明や導出が抜粋にあれば、理由が書かれているとみなす。"""


def judge(llm, question: str, results: list[dict], strict: bool = False) -> dict:
    """{"verdict", "support"(results の添字), "missing", "gated"}。strict：組み合わせで答えられれば書かれているとみなす。"""
    if not results:
        return {"verdict": "none", "support": [], "missing": "", "gated": "no_results"}
    top = max(float(r.get("rerank_score") or 0.0) for r in results)
    if r0_has_score(results) and top <= SCORE_GATE:
        return {"verdict": "none", "support": [], "missing": "", "gated": f"score<={SCORE_GATE}", "top_score": top}
    d = llm.json("answerable", SYSTEM + (STRICT_NOTE if strict else ""), f"質問: {question}\n\n教科書の抜粋:\n{excerpts(results)}",
                 schema_name="answerable", schema=SCHEMA, max_tokens=200, temperature=0.0)
    if not isinstance(d, dict) or d.get("verdict") not in ("full", "partial", "none"):
        # 判定できなかったときは、教科書の抜粋を使う側（partial）に倒す（教科書にあるのに「無い」と言うより安全）
        return {"verdict": "partial", "support": [0], "missing": "", "gated": "judge_failed", "top_score": top}
    sup = []
    for i in d.get("support") or []:
        if isinstance(i, int) and 1 <= i <= len(results) and (i - 1) not in sup:
            sup.append(i - 1)
    verdict = d["verdict"]
    if verdict in ("full", "partial") and not sup:
        sup = [0]
    if verdict == "none" and r0_has_score(results) and top >= STRONG_SCORE:
        strong = [i for i, r in enumerate(results[:3]) if float(r.get("rerank_score") or 0) >= STRONG_SCORE]
        return {"verdict": "partial", "support": strong[:2] or [0], "missing": (d.get("missing") or "").strip()[:80],
                "gated": f"none_with_strong_hit>={STRONG_SCORE}", "top_score": top}
    if verdict == "none":
        sup = []
    return {"verdict": verdict, "support": sup[:2], "missing": (d.get("missing") or "").strip()[:80],
            "gated": None, "top_score": top}


def r0_has_score(results: list[dict]) -> bool:
    """点数で判定を省くのは、並べ替えの点数が付いている検索（338塊）のときだけ。"""
    return any(r.get("rerank_score") is not None for r in results) and results[0].get("source") == "units_v2"


def reorder(results: list[dict], support: list[int]) -> list[dict]:
    """根拠の塊を先頭に並べる（調査では、教科書の方法の塊が1位にあるかで、教科書どおりに書くかが決まった）。"""
    first = [results[i] for i in support if i < len(results)]
    rest = [r for i, r in enumerate(results) if i not in support]
    return first + rest
