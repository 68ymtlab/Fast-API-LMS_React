"""小問に分けて教科書だけで答え、その答えだけから説明を組み立てる流れ（TUTOR_FLOW=qa、既定は使わない）。

なぜ（reports/tutor_eval/entail_offline.md）：
- 自由に書いた説明を、あとから同じモデルに確かめさせる方法は、重大な誤りの見逃しが 4〜5 割あった（確かめ A・B、F1〜F3）。
- 一方、下書きを見せずに「狭い問いに、教科書の文と計算だけで答える」と、下書きが誤った所で正しく答えることが多かった
  （陽性 16 文のうち medium で 6 文は正しく答え、8 文は「教科書には書かれていない」などで誤りを言わず、同じ誤りは 1 文）。
  そこで、確かめるのではなく、その答えから説明を組み立てる。教科書によらない一般の流れ（問いの分割・答え・組み立て）だけを使う。

流れ：
1. 分解した問い（説明・理由・はい/いいえ）を、1〜3 個の狭い小問に分ける（教科書に関係しない一般の指示）。
2. 小問ごとに、教科書の文（検索した塊を文に分けて番号を付けたもの）と計算結果だけで答える（考える量 medium、1 回にまとめる）。
   使った文の番号を挙げ、主張が成り立つ条件を書き、言えなければ「教科書には書かれていない」。
3. 小問の答えと計算結果だけから、学生向けの説明を書く（medium）。理由・一般化・条件を足さない。
4. 既存のコードの確かめ（引用の前提・行の和と足す向き・学生の結果の正誤・書いたあとの確かめで指摘された文の削除）。
5. 画面：説明 → コードの計算（✓）→ 教科書の該当箇所（答えに使った文だけ）。計算と教科書の箇所を先に送る（段階 partial）。
教科書に無い質問（判定 none）は、この会話で「AI の知識で答えてよいか」を学生に聞き（outside_consent）、その答えに従う。
"""
from __future__ import annotations

import os
import re

from . import strict_answer as SA
from . import thinkcall as TC

CONSENT_OPTIONS = [{"id": "outside_yes", "label": "答えてほしい"}, {"id": "outside_no", "label": "答えなくていい"}]
# 教科書の範囲外は AI（モデル）の知識で答える。教科書で確かめていないので、間違えることがあると最初に言う（2026-12-18 開発者の方針：
# 誤りの文を 1 つずつ見つけて直す対策は終わりがない。範囲外の答えの正しさはモデルしだいで、モデルを変えれば変わる）
MSG_CONSENT = ("教科書を探しましたが、この質問の答えは見つかりませんでした。AI の知識で答えることはできますが、"
               "教科書で確かめていないので、間違っていることがあります。それでも答えてよいですか？")
MSG_CONSENT_PART = "その部分は AI の知識で答えられますが、教科書で確かめていないので、間違っていることがあります。答えてよいですか？"
MSG_MISSING = "この質問の一部（{qs}）は、教科書の該当箇所が見つかりませんでした。"
# 「教科書に無い」とは言い切らない（検索で見つからなかっただけのこともある：turn.py の方針。2026-12-21 の洗い出し）
MSG_NO = "教科書で該当する箇所が見つからなかったので、ここでは AI による説明はしていません。近い教科書の箇所を見るか、先生に質問してください。"
LABEL_OUTSIDE = "**教科書の範囲外・AIの知識による回答**"
HEAD_CALC = "**✓ システムが計算して確かめた結果**"
HEAD_REF = "**教科書の該当箇所**"
SILENT = "教科書には書かれていない"


def enabled() -> bool:
    return os.environ.get("TUTOR_FLOW", "").strip().lower() == "qa"


def why_enabled() -> bool:
    """理由の問いで、教科書が理由をはっきり書いていない部分を、AI の推測として分けて出すか（TUTOR_QA_WHY=1、既定は使わない）。
    hv_qa3・g1qa_known_v4 の残りの重大は、正しい箇所を引用しながら、教科書が書いていない理由をモデルが作ったもの
    （i172_r1：証明の手順はあるが「なぜ直接入れ替えないか」は書かれていない。i275_r2：最後のまとめの文に新しい原因を足した）。"""
    return os.environ.get("TUTOR_QA_WHY", "").strip() == "1"


def example_enabled() -> bool:
    """説明のあとに、計算エンジンで作った小さな数の例（手順つき）を付けるか（TUTOR_QA_EXAMPLE、既定は付ける。0 で止める）。"""
    return os.environ.get("TUTOR_QA_EXAMPLE", "1").strip() != "0"


def effort() -> str:
    return os.environ.get("TUTOR_QA_EFFORT", "medium").strip() or "medium"


# ---------------------------------------------------------------------------
# 1. 小問に分ける
# ---------------------------------------------------------------------------

SUB_SYSTEM = """あなたは、線形代数の学生の質問を、教科書の文だけで答えられる狭い小問に分ける係です。答えは書きません。JSON だけを書きます。
- 問いの一覧のうち、説明・理由・はい/いいえの問いごとに、小問を 1〜3 個にする。計算の問いは小問にしない（システムが計算する）。
- 小問は、1 つの事実・1 つの理由・1 つの条件だけを聞く短い疑問文にする（例：「行を入れ替えると行列式はどうなるか」「この操作をするのはなぜか」
  「この性質が成り立つための条件は何か」）。学生の言い方に引きずられず、学生の考えが正しいかを聞く問いは、その内容を中立に聞く。
- 小問に答え（結論・理由）を書き込まない。
JSON {"subs": [{"ask": 1, "q": "..."}]}（ask は問いの番号）。"""
SUB_SCHEMA = {"type": "object", "properties": {"subs": {"type": "array", "maxItems": 8, "items": {
    "type": "object", "properties": {"ask": {"type": "integer"}, "q": {"type": "string", "maxLength": 120}},
    "required": ["ask", "q"], "additionalProperties": False}}}, "required": ["subs"], "additionalProperties": False}


def sub_questions(llm, question: str, asks: list[dict], uncovered: list[int] | None = None) -> list[dict]:
    """uncovered：計算で答えられなかった計算の問いの番号（0 から）。その問いは「求め方」の小問として教科書に聞く
    （hv の i050：計算の問いだけの質問で計算が無く、小問が 1 つもできずに何も答えなかった）。"""
    talk = [(i, a) for i, a in enumerate(asks, 1) if a.get("kind") != "compute"]
    talk += [(i + 1, {"text": f"{asks[i]['text']}の求め方", "kind": "explain"}) for i in (uncovered or [])
             if 0 <= i < len(asks) and asks[i].get("kind") == "compute"]
    if not talk:
        return []
    lst = "\n".join(f"{i}. {a['text']}（{a.get('kind')}）" for i, a in talk)
    d = llm.json("qa_subs", SUB_SYSTEM, f"学生の質問: {question}\n\n問いの一覧:\n{lst}", schema_name="qa_subs",
                 schema=SUB_SCHEMA, max_tokens=600, temperature=0.0) or {}
    out = []
    for s in d.get("subs") or []:
        q = str(s.get("q") or "").strip()
        if q and len(out) < 8:
            out.append({"ask": int(s.get("ask") or 0), "q": q})
    if not out:  # 分けられなければ、問いそのものを小問にする
        out = [{"ask": i, "q": a["text"]} for i, a in talk]
    return out


# ---------------------------------------------------------------------------
# 2. 教科書の文と計算だけで答える
# ---------------------------------------------------------------------------

def sentences(results: list[dict], max_units: int = 8) -> list[tuple[str, str, dict]]:
    """検索した塊を文に分け、番号（V0146-3）を付ける。[(番号, 文, 塊)]。"""
    out = []
    for r in (results or [])[:max_units]:
        uid = r.get("uid") or r.get("entity_id")
        if not uid:
            continue
        parts = [p.strip() for p in re.split(r"(?<=[。．])|\n\s*\n", r.get("content") or "") if p and p.strip()]
        out += [(f"{uid}-{i + 1}", p, r) for i, p in enumerate(parts)]
    return out


def first_top_enabled() -> bool:
    """最初の検索の上位の塊を材料に足すか（TUTOR_QA_FIRST_TOP=1、既定は使わない）。検索の網羅は 0.951 → 0.976 に上がったが、
    開発用の確かめ（hv_qa5・g1qa_known_v6）で回答の質は上がらず（不足 11 → 12、重大 2 → 5）、固定版では使わないと利用者が決めた"""
    return os.environ.get("TUTOR_QA_FIRST_TOP", "").strip() == "1"


FIRST_TOP = 8            # 最初の検索の並びから、必ず材料に入れる塊の数
MAX_EVIDENCE_UNITS = 12  # 小問の答えに渡す塊の上限（集めた塊が先、最初の検索の上位はそのあと）


def with_first_top(results: list[dict], ranking: list[str], k: int = FIRST_TOP, cap: int = MAX_EVIDENCE_UNITS) -> list[dict]:
    """集めた塊（判定の根拠・探し直し）のあとに、最初の検索の上位 k 塊のうちまだ無いものを足す（重複なし、全体で cap まで）。
    前提の確かめ（unit_premise_failures）は、このあとの文の段でほかの塊と同じにかかる。"""
    from . import units as UN

    out = list(results or [])
    have = {r.get("uid") or r.get("entity_id") for r in out}
    for u in (ranking or [])[:k]:
        if len(out) >= cap:
            break
        if u in have:
            continue
        try:
            r = UN.result(u, None)
        except Exception:  # noqa: BLE001 - 塊の無い番号（別の検索器）は足さない
            continue
        out += SA.prepare([r])
        have.add(u)
    return out[:max(cap, len(results or []))]


ANSWER_SYSTEM = """あなたは、線形代数の小問に、渡された教科書の文とシステムの計算結果「だけ」を使って答える係です。あなたの一般知識で補わない。
- 各小問に短く答える。答えに使った教科書の文の番号を cite に挙げる（計算結果を使ったら calc を true）。
- 主張が成り立つ条件（前提）があれば、必ず答えに書く（「〜のとき」「〜ならば」）。教科書の文より広く言わない。
- 教科書の文・計算結果から言えなければ、answer を「教科書には書かれていない」にし、silent を true にする。
- 計算結果に「学生の今の位置」があり、小問が次にする操作を聞いているなら、そこに書かれた次の一手の操作（どの行に何をするか）を、
  条件（「まだしていなければ」）があれば条件ごと答える。同じ段の操作が残っているのに、教科書の一般の順番から先の操作（次の列など）を次の一手として答えない。
- 計算結果に「学生の答えの確かめ」があり、小問が学生の答えの正誤を聞いているなら、それに従って答える（解の 1 つだけなら、答えとしては不完全）。
最後に JSON {"answers": [{"id": "Q1", "answer": "...", "cite": ["V0001-2"], "calc": false, "silent": false}]} を書く（すべての小問について）。"""


ANSWER_WHY_NOTE = """
- 理由・なぜを聞く小問には reason_stated も書く：explicit（教科書の文がその理由そのものを述べている）／ implicit（導出・証明・手順だけが
  書かれていて、理由そのものは書かれていない）／ none（どちらも無い）。どちらの場合も、拠った文の番号を cite に挙げる。
  implicit のときの answer は、教科書が示していること（手順・導出）だけを書き、理由を推測して書かない。
  理由の小問でなければ reason_stated は空。"""


def answer_subs(llm, question: str, subs: list[dict], sents: list[tuple[str, str, dict]], facts: str,
                eff: str | None = None) -> list[dict]:
    if not subs:
        return []
    why = why_enabled()
    tb = "\n".join(f"[{sid}] {s}" for sid, s, _r in sents) or "（なし）"
    qs = "\n".join(f"Q{i + 1}: {s['q']}" for i, s in enumerate(subs))
    user = f"学生の質問: {question}\n\n教科書の文:\n{tb}\n\nシステムの計算結果:\n{facts.strip() or '（なし）'}\n\n小問:\n{qs}"
    data = TC.json_obj(llm, "qa_answer", ANSWER_SYSTEM + (ANSWER_WHY_NOTE if why else ""), user, effort=eff or effort(),
                       max_tokens=12000, temperature=0.0)
    rows = {str(a.get("id")): a for a in (data or {}).get("answers") or [] if isinstance(a, dict)}
    known = {sid for sid, _s, _r in sents}
    out = []
    for i, s in enumerate(subs):
        a = rows.get(f"Q{i + 1}") or {}
        ans = str(a.get("answer") or "").strip()
        silent = bool(a.get("silent")) or not ans or SILENT in ans[:20]
        cite = [c for c in a.get("cite") or [] if c in known] if not silent else []
        row = {**s, "answer": SILENT if silent else ans, "silent": silent, "cite": cite, "calc": bool(a.get("calc"))}
        if why:
            rs = str(a.get("reason_stated") or "").strip()
            row["reason_stated"] = rs if rs in ("explicit", "implicit", "none") else ""
            if rs in ("implicit", "none") and silent:  # 理由は無いが、示されていること（手順）の文の番号は残す
                row["cite"] = [c for c in a.get("cite") or [] if c in known]
        out.append(row)
    return out


# ---------------------------------------------------------------------------
# 3. 小問の答えだけから説明を組み立てる
# ---------------------------------------------------------------------------

COMPOSE_SYSTEM = """あなたは、工学系 1 年生に線形代数を教えるチューターです。下の「小問の答え」と「システムの計算結果」だけを材料に、学生への説明を書きます。
- 使ってよい数学の内容（結論・理由・条件・式）は、小問の答えと計算結果にあるものだけ。理由・一般化・条件・例・別の方法を足さない。
  条件つきの答えは、条件を落とさずに書く。
- 言い回しと順番は変えてよい。数学の主張を含まないつなぎの言葉や、たとえ（イメージ）は足してよい。
- 答えが「教科書には書かれていない」小問には触れず、自分の知識で補わない（見つからなかったことはシステムが別に知らせる）。
- 教科書・渡された文・小問の答えに「書かれていない」「明示されていない」「載っていない」「範囲外」のような文は書かない
  （見つからなかったことはシステムが知らせる）。教科書の証明の方法や手順（「教科書が示す根拠は〜」「教科書の手順は〜」）は、
  拠った文の番号を挙げられるときだけ書く。教科書の内容を述べる文（「教科書の定義では〜」「教科書では〜と述べられています」）は、
  拠った文の番号を attrib に挙げる。定理の番号を挙げて「定理3.8 より〜」と書くのはよい。
- 計算結果は「下の計算」と触れ、数を書き写さない。
- 小問の答えにある具体的な数・式・解が、教科書の例や例題のもの（学生の問題とは別の数）なら、学生の問題の答えや解のように書かない。
  学生の問題の具体的な数・解と、学生が出した数・解の正誤は、計算結果にあるものだけで言う。計算結果が無いときは、それらは書かず、やり方を説明する
  （考え方・用語の正誤は、これまでどおり小問の答えから言ってよい）。
- 最初の文で学生の問いに答える。学生の考えの正誤は、小問の答えか、計算結果の「学生の答えの確かめ」に書かれているときだけ言う。
- 計算結果に「学生の答えの確かめ」で「不完全」とあれば、「はい」「正しい」「合っています」で始めず、最初の文で
  「解の 1 つではありますが、それだけでは答えになっていません（答えは一般解です）」のように言う。一般解を書くかどうかを、問題しだい・任意のようには書かない。
- 計算結果に「学生の今の位置」があれば、学生の次の一手として、そこに書かれた操作を、どの行に何をするかまで書く
  （「3 行目から 1 行目を引く」）。「まだしていなければ」と条件があれば、条件をつけて書き、学生がもうしたと書いている操作は次の一手にしない。
  同じ段の操作が残っているのに、それより先の段（次の列・対角成分を 1 にするなど）を次の一手として案内しない。
- 書き方：最初の段落は 1〜2 文で、問いへの答えだけを書く。そのあとは、話の区切りごとに段落を分け（空行を入れる）、1 段落は 2〜3 文まで。
  1 文に条件や言い換えを詰め込まず、1 文で 1 つのことを言う。教科書の言い回しを並べ直すのではなく、1 年生に話すやさしい言葉にする
  （用語は教科書のまま）。手順は「まず〜。次に〜。」のように順に書く。
  短くするときも、条件（〜のとき・〜ならば）・否定・「すべて」「ある」のような量の言葉は削らず、結論と同じ文に残す。字数は目安。
  式をことばに言い換えるときも、どの成分・項がどの位置に来るか、符号、順番、向き（何と何を入れ替えるか）は、小問の答えと計算結果の式のとおりに書く。
  式と合っているか確かめられない言い換えは書かない。
- です・ます調。見出し・箇条書きの記号は使わない（段落だけ）。数式は $…$。200〜450 字。教科書の文の番号（V0001-2 など）は書かない。"""


def neighbours(cites: list[str], sents: list[tuple[str, str, dict]], k: int = 2) -> list[tuple[str, str]]:
    """拠った文と、同じ塊の前後 k 文（但し書き・条件が離れた文にあることがある：hv の i157 で、ある公式を述べた文だけを拠り所にし、
    直後の「それより行基本変形を使う」という但し書きを落とした）。"""
    pos = {sid: i for i, (sid, _s, _r) in enumerate(sents)}
    out: dict[str, str] = {}
    for c in cites:
        if c not in pos:
            continue
        uid = c.rsplit("-", 1)[0]
        i = pos[c]
        for j in range(max(0, i - k), min(len(sents), i + k + 1)):
            sid, s, _r = sents[j]
            if sid.rsplit("-", 1)[0] == uid:
                out[sid] = s
    return sorted(out.items(), key=lambda x: pos[x[0]])


# 直前の説明への注文（turn._answer_redo）で書き直すときの指示。材料（小問の答え・教科書の文）は前の説明と同じで、出し方だけを変える
COMPOSE_STYLE = {
    "simpler": ("\n- これは書き直しです。学生は前の説明が分かりにくかった。同じ小問の答えだけを使い、もっとやさしく書き直す。"
                "1 文を短くし、手順は「まず〜。次に〜。」と 1 段ずつ書く。用語は教科書のまま使い、初めて使うところで一言で言い換える。"
                "新しい内容（理由・条件・方法・数値の例）は足さない。最初の段落は前の説明の要点を 1 文で。150〜400 字。"),
    "again": ("\n- これは書き直しです。同じ小問の答えだけを使い、前とは別の言い方・別の順番で説明し直す。"
              "新しい内容（理由・条件・方法・数値の例）は足さない。200〜450 字。"),
    # ヒントの進め方の学生が、自分の問題で「どうやって解くの？」と聞いた（turn の method_hold）：答えは預けてボタンで出す
    "hint": ("\n- この学生には、自分で解けるように、この問題の答えをまだ見せていない。学生の問題の数を式や公式に代入した結果・途中の値・"
             "答え（行列・解・値）は書かない。やり方と、学生が最初に何を計算すればよいかだけを書く"
             "（「a = 2、b = 1、c = 5、d = 3 を公式に当てはめて計算してみてください」はよい）。"),
    # 自分の答え・式・はい／いいえを確かめた（turn の hold_kind "check"）：正誤と違う所と次の一手だけ。正しい答えはボタンで出す
    "check": ("\n- この学生には、自分で解けるように、この問題の答えをまだ見せていない。学生が確かめたいことに、合っているか・違うかを"
              "はっきり書く。違うなら、どこが違うか（何行何列の成分・どの段・どの条件）と、次に見直す一手だけを書く。"
              "正しい答え（行列・解・値）や、学生の数を代入した途中の値は書かない。"),
    # 途中まで解いて次の一手を聞いた（turn の hold_kind "next_step"）
    "next": ("\n- この学生は途中まで解いて、次の一手を聞いている。材料にある次の操作だけを書く。その操作をした結果の行・途中の値・"
             "答えは書かない。"),
    "detail": ("\n- これは書き直しです。同じ小問の答えだけを使い、前より詳しく書く。小問の答えにある条件・手順のつながりを省かずに書く。"
               "小問の答えに無い内容（理由・条件・方法・数値の例）は足さない。300〜600 字。"),
}


def compose(llm, question: str, answers: list[dict], facts: str, eff: str | None = None,
            sents: list[tuple[str, str, dict]] | None = None, style: str | None = None) -> str:
    """説明（と、含意・教科書の帰属の文の一覧：IMPL_MARK のあと。split_impl で分ける）。小問の答えには拠った教科書の文の番号を添え、
    拠った文の前後の文も渡す（但し書きに反することを書かないように）。"""
    why = why_enabled()
    lst = "\n".join(f"- {'A' + str(i + 1) + ' ' if why else ''}小問：{a['q']}\n  答え：{a['answer']}"
                    + (f"（cite: {', '.join(a['cite'])}）" if a.get("cite") else "")
                    + (f"（reason_stated: {a['reason_stated']}）" if why and a.get("reason_stated") else "")
                    for i, a in enumerate(answers)) or "（なし）"
    near = neighbours([c for a in answers for c in a.get("cite") or []], sents or [])
    near_md = ("\n\n拠った教科書の文と、その前後の文（但し書き・条件に反することを書かない。ここから新しい内容は足さない）:\n"
               + "\n".join(f"[{sid}] {s}" for sid, s in near)) if near else ""
    user = f"学生の質問: {question}\n\n小問の答え:\n{lst}{near_md}\n\nシステムの計算結果:\n{facts.strip() or '（なし）'}"
    system = (COMPOSE_SYSTEM + COMPOSE_STYLE.get(style or "", "") + (COMPOSE_WHY_NOTE if why else "") + COMPOSE_IMPL_NOTE
              + (COMPOSE_CAUSAL_NOTE if why else ""))
    return (TC.text(llm, "qa_compose", system, user, effort=eff or effort(), max_tokens=12000, temperature=0.2) or "").strip()


# ---------------------------------------------------------------------------
# 5. 画面の並び
# ---------------------------------------------------------------------------

MAX_BOOK_FIGS = 2  # 教科書の該当箇所に添える教科書の図の上限（回答全体で）
_IMG_REF = re.compile(r"!\[[^\]]*\]\(([^)]*)\)|\(?(images/[^)\s]+)\)?")


def _unit_figures(r: dict, unit_sents: list[str], cited_idx: list[int], hidden: set | frozenset) -> list[dict]:
    """使った文、またはその前後 1 文の中で参照されている教科書の図（回答に入れてよいものだけ、出てくる順）。"""
    near = {j for i in cited_idx for j in (i - 1, i, i + 1) if 0 <= j < len(unit_sents)}
    text = "\n".join(unit_sents[j] for j in sorted(near))
    ok = [f for f in r.get("figures") or [] if f.get("inline_ok") and f["id"] not in hidden and f.get("path")]
    out = [f for f in ok if f["path"] in text]
    if book_figs_mode() == "unit":  # 引いた塊の中の図なら、使った文の近くに無くても出す（近くの図を先に）
        out += [f for f in ok if f not in out]
    return out


def book_figs_mode() -> str:
    """教科書の図の選び方。near（既定）：使った文と前後 1 文が参照する図。unit：引いた塊の中の図すべて。"""
    return "unit" if os.environ.get("TUTOR_BOOK_FIGS", "near").strip() == "unit" else "near"


def _clean_img_refs(text: str, shown: dict[str, str]) -> str:
    """原文の図の参照（images/…）を、表示する図なら「（下の図）」、そうでなければ「（教科書の図）」にする。"""
    def repl(m: re.Match) -> str:
        path = m.group(1) or m.group(2) or ""
        return "（下の図）" if path in shown else "（教科書の図）"
    return _IMG_REF.sub(repl, text or "")


_SENT_ID = re.compile(r"[ \t]*[\[［(（]\s*[A-Z]\d{3,5}-\d+\s*[\]］)）](?:\s*[〜~～－-]\s*[\[［(（]\s*[A-Z]\d{3,5}-\d+\s*[\]］)）])?")


def strip_sentence_ids(md: str) -> str:
    """説明に残った文の番号（[V0186-2]、[V0185-2]〜[V0185-4]）を消す。モデルに渡した文の印で、学生には意味が無い（LMS の画面の確認 i038）。"""
    return _SENT_ID.sub("", md or "")


QUOTE_GAP = "（中略）"
# 文の終わりが「…平面の方程式は」のように前置きで、続きの式が次の文になっているもの
_LEAD_IN = re.compile(r"(は|が|を|に|で|と|の|，|,|：|:)\s*$")


def _with_continuations(all_sents: list[str], idx: list[int], limit: int = 2) -> list[int]:
    """使った文の番号に、前置きで終わる文の続き（次の文、最大 limit 文）と、使った文の直前の前置きの文を足す。
    続きを落として離れた文をつなぐと、教科書に無い主張になった：「(p,q,r) を通り (a,b,c) を法線ベクトルとする平面の方程式は」
    のあとに、原点を通る場合の式 ax+by+cz=0 が続いて表示された（画面の確認 i295）。"""
    out = set(idx)
    for i in idx:
        if i > 0 and _LEAD_IN.search(_strip_md(all_sents[i - 1])):
            out.add(i - 1)  # 式だけを使ったときは、その式の前置きの文も出す（何の式かが分かるように）
        j = i
        while j + 1 < len(all_sents) and j - i < limit and _LEAD_IN.search(_strip_md(all_sents[j])):
            j += 1
            out.add(j)
    return sorted(out)


def _strip_md(s: str) -> str:
    return re.sub(r"[*_>\s]+$", "", s or "")


def reference_md(answers: list[dict], sents: list[tuple[str, str, dict]], premise_bad: dict | None = None, *,
                 figures: bool = False, hidden: set | frozenset = frozenset(),
                 fig_out: list | None = None) -> tuple[str, list[dict]]:
    """答えに使った教科書の文だけを、塊ごとに場所を付けて並べる（原文のまま）。前提が成り立たない塊には注意を添える。
    figures=True なら、使った文（と前後 1 文）が参照している教科書の図を、その塊の引用の直後に [[fig:F..]] で添え、
    fig_out に画面に渡す形で足す（図はコードが選ぶ。モデルには選ばせない）。原文の図の参照（images/…）は文にする。"""
    from . import cite

    used = []
    for a in answers:
        for c in a.get("cite") or []:
            if c not in used:
                used.append(c)
    by_unit: dict[str, list[str]] = {}
    unit_of: dict[str, dict] = {}
    unit_all: dict[str, list[str]] = {}
    unit_idx: dict[str, list[int]] = {}
    for sid, s, r in sents:
        uid = sid.rsplit("-", 1)[0]
        unit_all.setdefault(uid, []).append(s)
        if sid in used:
            by_unit.setdefault(uid, []).append(s)
            unit_idx.setdefault(uid, []).append(len(unit_all[uid]) - 1)
            unit_of[uid] = r
    for uid in by_unit:  # 前置きで終わる文は続きの文（式）まで、離れた文の間には（中略）を入れる
        idx = _with_continuations(unit_all[uid], unit_idx[uid])
        unit_idx[uid] = idx
        ss = []
        for k, i in enumerate(idx):
            if k and i > idx[k - 1] + 1:
                ss.append(QUOTE_GAP)
            ss.append(unit_all[uid][i])
        by_unit[uid] = ss
    parts, blocks = [], []
    n_figs = 0
    for uid, ss in by_unit.items():
        r = unit_of[uid]
        where = cite.place(cite.locate(r)) or ""
        note = (premise_bad or {}).get(uid)
        figs = []
        if figures:
            figs = _unit_figures(r, unit_all[uid], unit_idx[uid], hidden)[:max(0, MAX_BOOK_FIGS - n_figs)]
            n_figs += len(figs)
        shown = {f["path"]: f["id"] for f in figs}
        body = _clean_img_refs("\n\n".join(ss), shown)
        lines = [f"**教科書の原文**（{where}）" if where else "**教科書の原文**", ""] + body.split("\n")
        if r.get("errata"):
            lines += ["", SA.MSG_ERRATA]
        md = "\n".join(("> " + ln) if ln.strip() else ">" for ln in lines)
        if note:
            md = f"（この行列には当てはまりません：{note}）\n\n" + md
        if figs:
            md += "\n\n" + "\n\n".join(f"[[fig:{f['id']}]]" for f in figs)
            if fig_out is not None:
                fig_out += [{"id": f["id"], "src": f["path"], "caption": f["caption"], "uid": uid,
                             "where": cite.place(cite.locate(r), with_label=True)} for f in figs]
        parts.append(md)
        blocks.append({"kind": "reference", "md": md, "uid": uid, "where": where, "verified": True,
                       **({"note": note} if note else {}), **({"figures": [f["id"] for f in figs]} if figs else {})})
    return "\n\n".join(parts), blocks


# ---------------------------------------------------------------------------
# システムが描く図（figplan）と、次の質問の候補。どちらもコードが決め、モデルの文は使わない
# ---------------------------------------------------------------------------

HEAD_FIG = "**システムが描いた図**"


def figure_md(plan: dict) -> str:
    """テンプレートの図の段（見出し → 見るポイント → 図 → 分かること）。前後の文は図のデータからコードが作った定型文。"""
    return f"{HEAD_FIG}\n\n{plan['default_before']}\n\n[[fig:{plan['id']}]]\n\n{plan['default_after']}"


def _sub_name(name: str) -> str:
    return re.sub(r"\s*[（(][^）)]*[A-Za-z][^）)]*[）)]\s*$", "", name or "").strip()


def next_steps(uids: list[str]) -> list[dict]:
    """答えに使った最初の塊の前後の項目（教科書の並び、同じ章の中）を、次の質問の候補にする。
    [{"id": "ask:prev"|"ask:next", "label", "text"}]。塊の一覧が無ければ []。"""
    from . import units as UN

    if not uids:
        return []
    try:
        d = UN.data()
    except Exception:  # noqa: BLE001
        return []
    order = list(d["order"])
    if uids[0] not in d["loc"] or uids[0] not in order:
        return []

    def key(uid: str):
        loc = d["loc"][uid]
        name = _sub_name(loc.get("sub") or loc.get("sec_title") or "")
        if name.startswith(("（", "(")):  # 「（2.2の導入）」のような見出しの無い塊は、節の題名で示す（ボタンに番号だけが出ていた）
            name = _sub_name(loc.get("sec_title") or "")
        return (loc.get("sec_no"), name)

    i = order.index(uids[0])
    here = key(uids[0])
    out = []
    for step, cid, head in ((-1, "ask:prev", "前の項目"), (1, "ask:next", "次の項目")):
        j = i
        while 0 <= j + step < len(order):
            j += step
            if d["loc"][order[j]].get("chapter") != d["loc"][uids[0]].get("chapter"):
                break  # 章をまたがない（別の章の話題は、次に学ぶ内容とは限らない）
            k = key(order[j])
            if k != here and k[1]:
                name = k[1]
                out.append({"id": cid, "label": f"{head}：{name}", "text": f"「{name}」について教えてください。"})
                break
    return out


def unit_premise_failures(sents: list[tuple[str, str, dict]], question: str) -> dict[str, str]:
    """答えに使える塊のうち、前提（対角化できる・正則 …）が質問の行列で成り立たないもの {uid: コードの説明}。"""
    M = SA.question_matrix(question)
    if M is None:
        return {}
    out: dict[str, str] = {}
    seen = set()
    for sid, _s, r in sents:
        uid = sid.rsplit("-", 1)[0]
        if uid in seen:
            continue
        seen.add(uid)
        q = {"uid": uid, "kind": r.get("type"), "md": r.get("content") or ""}
        for kind in SA.premises_of(SA.theorem_text_for(q)):
            ok, why = SA.decide_premise(kind, M)
            if ok is False:
                out[uid] = why
                break
    return out


# ---------------------------------------------------------------------------
# 6. 説明の文の、コードの確かめ（消すだけ。書き直さない）
#    hv の 60 問の監査（qa の流れ）：重大はすべて組み立てた説明の中。i184 は対偶の向きを逆（裏）にし、i285 は教科書の例題の値を
#    学生の問題の値として使った。
# ---------------------------------------------------------------------------

IMPL_MARK = "@@IMPL@@"
INFER_MARK = "@@INFER@@"
INFER_HEAD = "**教科書には理由がはっきり書かれていないため、以下は教科書の内容からのAIの推測です**"
COMPOSE_WHY_NOTE = f"""
- 理由の答えの扱い（reason_stated）：explicit の理由は、そのまま説明に使う。implicit・none の小問は、説明には教科書が示していること
  （手順・導出）だけを書き、理由は書かない。その理由を推測して書くなら、説明のあと（{IMPL_MARK} より前）に単独の行「{INFER_MARK}」を置き、
  その後に「〜と考えられます」「〜からだと推測できます」のような推測の言い方で、短く（2〜4 文）書く。推測が無ければ {INFER_MARK} は書かない。
- 理由・原因を述べる文（なぜなら・ため・から・ので・由来・分かれ目・原因・〜によって）は、小問の答えにある理由だけを使う。新しい原因を足さない。"""
COMPOSE_CAUSAL_NOTE = """
同じ JSON に "causal": [{"sentence": "説明（推測の部分を除く）の中で理由・原因を述べた文をそのまま", "source": "その理由がある小問の番号（A1 など）。無ければ空"}] も書く。"""
COMPOSE_IMPL_NOTE = f"""
説明を書き終えたら、単独の行「{IMPL_MARK}」のあとに JSON を 1 つ書く（学生には見せない）。説明の中で「P ならば Q」（含意）または
その対偶・逆を述べた文ごとに：{{"impl": [{{"sentence": "説明の中のその文をそのまま", "p": "前提（肯定の形）", "p_neg": false,
"q": "結論（肯定の形）", "q_neg": false, "cite": "その文が拠った教科書の文の番号（小問の答えの cite から。無ければ空）",
"form": "statement", "of": ""}}]}}。form は、その文がほかの含意の対偶として述べた文なら "contrapositive"、逆なら "converse"、
それ以外は "statement"。対偶・逆のときは、元の含意の文（説明の中の文そのまま）を of に書く。
さらに、「教科書は〜」「教科書では〜」「教科書の定義では〜」「教科書の例では〜」のように教科書が述べていることを書いた文ごとに、
"attrib": [{{"sentence": "その文をそのまま", "cite": "拠った教科書の文の番号"}}] も同じ JSON に書く（無ければ空の配列）。
p・q には肯定の形を書き、否定は p_neg・q_neg を true にする（「1 次従属」は「1 次独立」の否定、「〜でない」「成立しない」も否定）。
含意の文が無ければ {{"impl": []}}。"""

TB_IMPL_SYSTEM = """あなたは、教科書の文が述べている含意（P ならば Q）を取り出す係です。文ごとに 1 つ書く。JSON だけを書く。
- kind：implication（P ならば Q）／ iff（必要十分・同値）／ none（含意を述べていない）。
- p・q には肯定の形を書き、否定は p_neg・q_neg を true にする（「1 次従属」は「1 次独立」の否定、「〜でない」「成立しない」も否定）。
JSON {"items": [{"id": "V0001-2", "kind": "implication", "p": "...", "p_neg": false, "q": "...", "q_neg": false}]}。"""


def split_impl(raw: str) -> tuple[str, list[dict]]:
    """組み立ての出力を、説明と含意の一覧に分ける（印が無ければ一覧は空）。"""
    import json

    from .thinkcall import parse_json

    if IMPL_MARK not in (raw or ""):
        return (raw or "").strip(), []
    text, _, js = raw.partition(IMPL_MARK)
    data = parse_json(js) if js.strip() else None
    if data is None:
        try:
            data = json.loads(js.strip())
        except Exception:  # noqa: BLE001
            data = None
    impls = [x for x in (data or {}).get("impl") or [] if isinstance(x, dict) and x.get("sentence")]
    attrib = [x for x in (data or {}).get("attrib") or [] if isinstance(x, dict) and x.get("sentence")]
    causal = [x for x in (data or {}).get("causal") or [] if isinstance(x, dict) and x.get("sentence")]
    return text.strip(), impls + [{**x, "attrib": True} for x in attrib] + [{**x, "causal": True} for x in causal]


def split_infer(text: str) -> tuple[str, str]:
    """説明と、AI の推測の部分（INFER_MARK のあと）に分ける。"""
    if INFER_MARK not in (text or ""):
        return (text or "").strip(), ""
    main, _, inf = text.partition(INFER_MARK)
    return main.strip(), inf.strip()


CAUSAL = re.compile(r"なぜなら|ため[、。にで]|ためです|から[、。]|からです|ので[、。]?|由来|分かれ目|原因|によって(?:生じ|起き|決ま)|に起因|理由は")


def route_causal(text: str, listed: list[dict], answers: list[dict]) -> tuple[str, list[str], list[str]]:
    """理由・原因の文を、出どころの小問で振り分ける（消すか移すだけ。書き直さない）。
    出どころの小問が explicit（または理由の小問でない）なら残す。implicit・none の小問から来た文と、出どころの無い文は推測へ移す。
    ただし理由の小問がすべて explicit なのに出どころの無い文は、推測にせず消す。戻り値：(説明, 推測へ移した文, 消した文)。"""
    src = {_core(str(x.get("sentence"))): str(x.get("source") or "").strip() for x in listed if x.get("causal")}
    kinds = {f"A{i + 1}": (a.get("reason_stated") or "") for i, a in enumerate(answers)}
    why_kinds = [k for k in kinds.values() if k]
    all_explicit = bool(why_kinds) and all(k == "explicit" for k in why_kinds)
    moved, deleted, out = [], [], []
    for ln in (text or "").split("\n"):
        if ln.strip().startswith(("$$", ">")):
            out.append(ln)
            continue
        keep = []
        for p in re.split(r"(?<=[。！？])", ln):
            if not p.strip():
                continue
            if not CAUSAL.search(p):
                keep.append(p)
                continue
            sid = src.get(_core(p), "")
            k = kinds.get(sid)
            if sid and k in ("", "explicit"):
                keep.append(p)  # 出どころの小問が理由を述べている（または理由の小問でない事実）
            elif not sid and all_explicit:
                deleted.append(p.strip())
            else:
                moved.append(p.strip())
        if keep or not ln.strip():
            out.append("".join(keep))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip(), moved, deleted


def _core(t: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKC", t or "")
    return re.sub(r"[\s$\\{}()（）「」『』、。,.:：・]|が|は|を|の|に|で|と|する|される|成り立つ|成立", "", t)


def _sim(a: str, b: str) -> float:
    a, b = _core(a), _core(b)
    if not a or not b:
        return 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)} or {a}
    gb = {b[i:i + 2] for i in range(len(b) - 1)} or {b}
    return len(ga & gb) / len(ga | gb)


def compare_impl(ai: dict, tb: dict) -> str:
    """AI の含意と教科書の含意の向き：ok（同じ・対偶）／ mismatch（逆・裏）／ unsure（読めない）。"""
    if tb.get("kind") == "iff":
        return "ok"
    if tb.get("kind") != "implication":
        return "unsure"
    same = _sim(ai.get("p"), tb.get("p")) + _sim(ai.get("q"), tb.get("q"))
    swap = _sim(ai.get("p"), tb.get("q")) + _sim(ai.get("q"), tb.get("p"))
    if max(same, swap) < 0.7 or abs(same - swap) < 0.2:
        return "unsure"
    ap, aq = bool(ai.get("p_neg")), bool(ai.get("q_neg"))
    tp, tq = bool(tb.get("p_neg")), bool(tb.get("q_neg"))
    if same > swap:
        if ap == tp and aq == tq:
            return "ok"
        if ap != tp and aq != tq:
            return "mismatch"  # 裏
        return "unsure"
    if ap != tq and aq != tp:
        return "ok"  # 対偶
    if ap == tq and aq == tp:
        return "mismatch"  # 逆
    return "unsure"


def relation_ok(x: dict, o: dict) -> str:
    """説明が「o の対偶（逆）」として述べた文 x が、本当に o の対偶（逆）になっているか：ok / mismatch / unsure。"""
    same = _sim(x.get("p"), o.get("p")) + _sim(x.get("q"), o.get("q"))
    swap = _sim(x.get("p"), o.get("q")) + _sim(x.get("q"), o.get("p"))
    if max(same, swap) < 0.7 or abs(same - swap) < 0.2:
        return "unsure"
    xp, xq, op, oq = bool(x.get("p_neg")), bool(x.get("q_neg")), bool(o.get("p_neg")), bool(o.get("q_neg"))
    form = x.get("form")
    if form == "contrapositive":
        if swap > same and xp != oq and xq != op:
            return "ok"
        return "mismatch" if (swap > same and xp == oq and xq == op) or (same > swap and xp != op and xq != oq) else "unsure"
    if form == "converse":
        if swap > same and xp == oq and xq == op:
            return "ok"
        return "mismatch" if (swap > same and xp != oq and xq != op) or (same > swap and xp != op and xq != oq) else "unsure"
    return "unsure"


def check_implications(llm, impls: list[dict], sent_text: dict[str, str]) -> tuple[list[str], dict]:
    """説明の含意の文と、拠った教科書の文の含意（教科書の文だけを見て取り出す。1 回の呼び出し）を、コードで向きを比べる。
    戻り値：(消す文, 記録)。読めないものは残して数える。"""
    info = {"n": len(impls), "mismatch": [], "unsure": 0, "no_cite": 0}
    drop: list[str] = []
    # 説明の中の「対偶・逆」が、元にした説明の中の含意と本当にその関係か（コードだけ。呼び出しなし）：i184 は「方向②の対偶」として裏を書いた
    by_sent = {_core(str(x.get("sentence"))): x for x in impls}
    for x in impls:
        if x.get("form") in ("contrapositive", "converse") and x.get("of"):
            o = by_sent.get(_core(str(x["of"])))
            if o is None:
                o = max(impls, key=lambda y: _sim(str(y.get("sentence")), str(x["of"])) if y is not x else -1)
                if _sim(str(o.get("sentence")), str(x["of"])) < 0.5:
                    continue
            if relation_ok(x, o) == "mismatch":
                drop.append(str(x["sentence"]).strip())
                info["mismatch"].append({"sentence": str(x["sentence"])[:200], "of": str(x["of"])[:120], "form": x["form"]})
    impls = [x for x in impls if str(x.get("sentence")).strip() not in drop]
    cites = sorted({str(x.get("cite") or "").strip() for x in impls} & set(sent_text))
    info["no_cite"] = sum(1 for x in impls if str(x.get("cite") or "").strip() not in sent_text)
    if not cites:
        info["unsure"] = len(impls)
        return drop, info
    user = "\n".join(f"[{c}] {sent_text[c]}" for c in cites)
    data = TC.json_obj(llm, "qa_tb_impl", TB_IMPL_SYSTEM, user, effort="low", max_tokens=6000, temperature=0.0)
    tb = {str(x.get("id")): x for x in (data or {}).get("items") or [] if isinstance(x, dict)}
    for x in impls:
        c = str(x.get("cite") or "").strip()
        if c not in tb:
            info["unsure"] += 1
            continue
        r = compare_impl(x, tb[c])
        if r == "mismatch":
            drop.append(str(x["sentence"]).strip())
            info["mismatch"].append({"sentence": str(x["sentence"])[:200], "cite": c})
        elif r == "unsure":
            info["unsure"] += 1
    return drop, info


def drop_sentences(text: str, sents: list[str]) -> str:
    for s in sents:
        if s and s in text:
            text = text.replace(s, "", 1)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# 学生の問題を指す言い方
STUDENT_REF = re.compile(r"本問|この問題|あなたの|質問の(?:行列|式|ベクトル|点|方程式|曲線|直線|平面)|今回の|この(?:行列|ベクトル|点|"
                         r"連立\s*1?\s*次?方程式|方程式|曲線|直線|平面|2\s*次曲線)")
_NUMTOK = re.compile(r"(?<![A-Za-z_^\d.])[-−]?\d+(?:\.\d+)?(?:/\d+)?(?![\d.])")
_ORD = re.compile(r"^\s*(?:行|列|次|個|つ|番|本|回|乗|重|項|成分|章|節)")


def numbers(text: str) -> set[str]:
    """文の中の値（数・分数）。\\frac{a}{b} は a/b、右肩（x^2）と、行・列・次・個 などの番号は数えない。"""
    import unicodedata

    t = unicodedata.normalize("NFKC", text or "").replace("−", "-").replace("$", " ")
    t = re.sub(r"\\[dt]?frac\s*\{\s*(-?\d+)\s*\}\s*\{\s*(\d+)\s*\}", r"\1/\2", t)
    t = re.sub(r"\d+\s*(?:×|\\times|✕)\s*\d+", " ", t)  # 大きさ（2×2 の小行列式）
    t = re.sub(r"\^\s*\{?\s*-?\d+\s*\}?", " ", t)  # 右肩
    t = re.sub(r"_\s*\{?\s*\d+\s*\}?", " ", t)  # 添字
    t = re.sub(r"(?:定理|例題|定義|系|問|式)\s*[A-Z]?\d+(?:\.\d+)*|[(（]\s*\d+\.\d+\s*[)）]|[A-Z]\.\d+", " ", t)  # 番号
    out = set()
    for m in _NUMTOK.finditer(t):
        if _ORD.match(t[m.end():m.end() + 4]):
            continue
        v = m.group(0).replace("−", "-")
        out.add(v.lstrip("-"))
    return out


EXAMPLE_KINDS = ("例題", "解答", "例")


# 学生が自分の解いた結果・考えについて聞いている言い方（そのときは「この例」「この場合」も学生の問題を指す）
STUDENT_WORK = re.compile(r"答えは|答えが|だった|になった|と思った|と思って|解いた|計算した|やってみた|自分の|私の|僕の|間違え|見落と")
_STUDENT_EXTRA = re.compile(r"この例|この場合")
# 教科書の例だとはっきり言って値を書いた文（学生の問題の値とは言っていない）
_TEXTBOOK_EXAMPLE = re.compile(r"教科書の例|例題\s*[A-Z]?\.?\d|教科書では|教科書に")
_CONCLUDE_STUDENT = re.compile(r"答えは|です|である|になります|となります|ません")
_HEDGE_STUDENT = re.compile(r"かどうか|確かめ|送って|ならば|なら[、,]|とき[はに、,]|場合[はに、,]|でしょう")
MSG_ASK_DATA = "あなたの問題の式（または行列）と、出した値を送ってもらえれば、その数で確かめます。"


def check_example_values(text: str, allowed_src: str) -> tuple[str, list[str]]:
    """出どころ（allowed_src）に無い数・数の行列を書いた文と別行の数式を消す。例の数の写し間違い・自分で計算した途中の数
    （計算を誤れば、その数は原文に無い）を残さない。0 と 1 は数えない。"""
    from . import worked_example as WE

    keys = WE.matrix_keys(allowed_src)
    nums = numbers(allowed_src) | {"0", "1"}

    def bad(seg: str) -> bool:
        return bool(WE.numeric_structures(seg, keys) or (numbers(seg) - nums))

    removed: list[str] = []
    paras = []
    for para in (text or "").split("\n\n"):
        lines = []
        for ln in para.split("\n"):
            st = ln.strip()
            if st.startswith("$$"):
                if bad(st):
                    removed.append(st[:80])
                    continue
                lines.append(ln)
                continue
            kept = [p for p in re.split(r"(?<=[。！？])", ln) if p]
            ok = [p for p in kept if not (p.strip() and bad(p))]
            removed += [p.strip()[:80] for p in kept if p not in ok]
            if "".join(ok).strip() or not st:
                lines.append("".join(ok))
        if "\n".join(lines).strip():
            paras.append("\n".join(lines))
    if not removed:
        return text, []
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(paras)).strip(), removed


# ---------------------------------------------------------------------------
# 教科書の例をたどる段（2026-12-18 利用者：例が説明の下に別に出て、説明とつながっていない。説明だけ読めば分かるようにしてほしい）。
# 説明に織り込ませる指示は、モデルが「教科書の例では」と示さずに例の途中を一般の手順のように書いた（4 問中 3 問）。そこで別の呼び出しで
# 「説明の手順が例のどこに当たるか」だけを書かせ、見出しはコードが付ける。数・行列は例の原文と質問にあるものだけを残す
# ---------------------------------------------------------------------------

WALK_HEAD = "**教科書の例で見ると**"
WALK_HEAD_CALC = "**システムが計算した例で見ると**（教科書にない数の例。数はシステムが計算して確かめた）"
WALK_KIND = {"textbook": ("教科書の例", "教科書の例で見ると"), "calc": ("例（システムが計算した、教科書にない数の例）", "システムが計算した例で見ると")}
WALK_SYSTEM = """あなたは、工学系 1 年生に線形代数を教えるチューターです。学生への説明（下の「小問の答え」）で述べた定義・手順が、
下の「{kind}」のどこに当たるかを、例をたどって説明します。この文は説明のすぐあとに「{head}」という見出しの下に置かれます。
- 1 行目には「判定：合う」か「判定：合わない」だけを書く。この例が、説明の定義・手順を実際に示す例になっていれば「合う」。
  説明の手順が例に出てこない、例が別のことを求めている、例が自明（単位行列・対角行列などで手順が見えない）、例の結果が説明と逆
  （説明は BA なのに例は AB を計算しているなど）なら「合わない」。「合わない」ならそこで終える。
- 「合う」なら、2 行目から本文を書く。
- 最初の文で、例が何をする問題か（例の行列・連立方程式・求めるもの）を書く。
- 次に、小問の答えの手順に沿って、例の操作・途中の行列・結果を「まず〜。次に〜。」と 2〜4 段たどり、最後に例の答え（結果）を書く。
  どの段が、説明のどの手順に当たるかが分かるように書く。
- 数・行列・式・操作の書き方（「2行+1行×(-3)」など）は、例の原文にあるものを書き写す。自分で計算した数、原文に無い行列・式は書かない。
- 小問の答えにも例にも無い主張（定理・条件・理由）を足さない。教科書の文の番号は書かない。
- 例を学生の問題のように書かない（「この例では」と書く）。「小問」という言葉は使わず、説明のことは「上の説明」と書く。
  行列に名前（A・B など）を使うなら、最初の文で例の行列に名前を付ける（例の原文の名前のまま）。
- です・ます調。見出し・箇条書きの記号は使わない。数式は $…$。150〜400 字。"""
WALK_MIN_SENTENCES = 2


_FITS = re.compile(r"^\s*\**\s*判定\s*[:：]\s*(合う|合わない)\s*\**\s*$", re.M)


def walk_example(llm, question: str, answers: list[dict], example_src: str, eff: str | None = None,
                 kind: str = "textbook") -> tuple[bool, str]:
    """例をたどる段。(例が説明に合うか, 本文（見出しなし）)。kind は textbook（教科書の例の原文）か calc（システムが計算した例の手順）。
    判定の行が無い・読めないときは合わないとする（合わない例を説明に入れない側に倒す）。"""
    name, head = WALK_KIND.get(kind, WALK_KIND["textbook"])
    lst = "\n".join(f"- 小問：{a['q']}\n  答え：{a['answer']}" for a in answers if not a.get("silent")) or "（なし）"
    user = f"学生の質問: {question}\n\n小問の答え:\n{lst}\n\n{name}:\n{example_src.strip()}"
    raw = (TC.text(llm, "qa_example_walk", WALK_SYSTEM.format(kind=name, head=head), user, effort=eff or effort(), max_tokens=6000,
                   temperature=0.2) or "").strip()
    m = _FITS.search(raw)
    if not m or m.group(1) != "合う":
        return False, ""
    return True, raw[m.end():].strip()


def check_walk(text: str, example_src: str, question: str) -> tuple[str, list[str]]:
    """例をたどる段の確かめ：数・行列は例の原文と質問にあるものだけ。半分以上消えたり 2 文に満たなければ、段ごと使わない。"""
    text = strip_sentence_ids(text or "")
    if not text.strip():
        return "", []
    kept_text, removed = check_example_values(text, example_src + "\n" + question)
    n_kept = len([p for p in re.split(r"(?<=[。！？])", kept_text) if p.strip()])
    if n_kept < WALK_MIN_SENTENCES or len(removed) * 2 > n_kept + len(removed):
        return "", removed + ["（段ごと使わない）"]
    return kept_text, removed


def check_values(text: str, allowed_src: str, question: str = "") -> tuple[str, list[str]]:
    """学生の問題を指す文が、質問・会話・計算結果のどこにも無い値を使っていれば消す（教科書は値の出どころにしない：
    教科書の例の値を学生の問題の値として書いた誤り。i285 は、説明の塊に埋め込まれた例の値を「この問題の答えは楕円」と書いた）。
    0 と 1 は式の形に出るので数えない。allowed_src には質問・会話・計算結果だけを渡す。"""
    allowed = numbers(allowed_src) | {"0", "1"}
    work = bool(STUDENT_WORK.search(question or ""))
    # 学生が自分の結果を聞き、質問に数が無い：学生の問題は分からないので、その問題についての言い切りと、出どころの無い値の文は消す
    # （i285_r3：「この問題の答えは楕円です」の次の文で、例の値を「小問の答えに明記」と書いた）
    blind = work and not (numbers(question) - {"0", "1"})
    removed: list[str] = []
    out_lines: list[str] = []
    drop_next_display = False
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if s.startswith("$$"):
            if drop_next_display and (numbers(s) - allowed):
                removed.append(s[:120])
                continue
            out_lines.append(ln)
            continue
        if not s:  # 空行では、消した文の直後の式かどうかを持ち越す
            out_lines.append(ln)
            continue
        drop_next_display = False
        kept = []
        for p in re.split(r"(?<=[。！？])", ln):
            if not p.strip():
                continue
            ref = STUDENT_REF.search(p) or (work and _STUDENT_EXTRA.search(p))
            if (ref and (numbers(p) - allowed)) or (blind and not _TEXTBOOK_EXAMPLE.search(p) and (numbers(p) - allowed)) or (
                    blind and ref and _CONCLUDE_STUDENT.search(p) and not _HEDGE_STUDENT.search(p)):
                removed.append(p.strip())
                drop_next_display = True
                continue
            kept.append(p)
        if "".join(kept).strip() or not s:
            out_lines.append("".join(kept))
    if not removed:
        return text, []
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip(), removed


# ---------------------------------------------------------------------------
# 7. 聞かれた値（値・計算して・求めて）が説明にも計算の欄にも無いとき、コードの計算の答えを 1 行で足す
#    hv の 60 問の不足：i013・i221 は計算が付いていたのに、問いとの照合が「一部」で、説明の材料から外れて値が出なかった
# ---------------------------------------------------------------------------

# 値を聞く言い方と、計算で求まる量の名前（教科書によらない線形代数の一般の語）
VALUE_ASK = re.compile(r"値|いくつ|計算し|求め|どうなる|具体的|何になる|いくら|座標|成分|行列は|ベクトルは|基底|次元|階数|固有値|"
                       r"固有ベクトル|逆行列|行列式|交点|面積|体積|解は|解を")


def requested_lines(asks: list[dict], matched: list, kept: list, text: str) -> list[str]:
    """値を聞く問いがあり、計算があるのに、その答えの値が本文に無いとき、足す 1 行（「✓ 」＋計算の答え）。
    候補は、問いと照合した計算、無ければ分解が残したほかの計算（説明・はい/いいえの根拠として確かめに通ったもの）。"""
    if not any(a.get("kind") == "compute" or VALUE_ASK.search(a.get("text", "")) for a in asks or []):
        return []
    have = numbers(text)
    out = []
    for t in (matched or kept or []):
        ans = getattr(t, "answer", "") or ""
        vals = numbers(ans) - {"0", "1"}
        if vals and not vals <= have:
            out.append("✓ " + ans.strip())
            have |= vals
    return out



# ---------------------------------------------------------------------------
# 8. 画面に無い計算を指す文を消す（hv の qa2 の監査：i296 で「下の計算を見ると」と書いたのに計算が画面に無かった（60 回答中 15））
# ---------------------------------------------------------------------------

CALC_REF = re.compile(r"下の計算|計算結果|システムの計算|計算の結果|下に示した計算")
ATTRIB = re.compile(r"教科書(?:は|では|の手順|が示す|に(?:よ|従|沿)|で示|の方法|の説明)")
_NEG_ATTRIB = re.compile(r"書かれていな|書かれていませ|述べていな|述べていませ|示していな|示していませ")


def _sentence_split(text: str):
    for ln in (text or "").split("\n"):
        yield ln, [p for p in re.split(r"(?<=[。！？])", ln) if p.strip()]


# ---------------------------------------------------------------------------
# 説明の改行（見やすさ）。文は変えず、改行の位置だけを変える
# ---------------------------------------------------------------------------

_INLINE_MATH = re.compile(r"(?<![\\$])\$(?!\$)([^$\n]+?)(?<!\\)\$(?!\$)")
_DISPLAY_OR_INLINE = re.compile(r"\$\$[^$]+?\$\$|(?<![\\$])\$(?!\$)[^$\n]+?(?<!\\)\$(?!\$)")
LONG_INLINE = 45  # これより長い文中の数式は、行を分けて出す
_STEP_HEAD = re.compile(r"^(?:まず|次に|続いて|その後|最後に|[①-⑩]|[(（][1-9１-９][)）])")
_SENT_END = re.compile(r"(?<=[。！？])")


def _display_long(para: str) -> str:
    """文中の長い数式（行列・分数を含むもの、LONG_INLINE 字より長いもの）を、行を分けた表示の数式にする。
    同じ段落のまま（空行は入れない）なので、前後の文はつながったまま読める。"""
    def repl(m: re.Match) -> str:
        x = m.group(1).strip()
        if "\\begin{" in x or len(x) > LONG_INLINE:
            return f"\n$${x}$$\n"
        return m.group(0)
    out = _INLINE_MATH.sub(repl, para)
    return re.sub(r"[ \t]*\n[ \t]*", "\n", out).strip("\n")


def _sentences(para: str) -> list[str]:
    """段落を文に分ける（数式の中の「。」では切らない）。"""
    keep: list[str] = []

    def hide(m: re.Match) -> str:
        keep.append(m.group(0))
        return f"\x00{len(keep) - 1}\x00"

    hidden = _DISPLAY_OR_INLINE.sub(hide, para)
    parts = [x for x in _SENT_END.split(hidden) if x.strip()]
    return [re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], x) for x in parts]


def _split_steps(para: str) -> list[str]:
    """「まず〜。次に〜。最後に〜。」のように手順を 1 段落に続けて書いたものは、手順ごとに段落を分ける（手順の文が 2 つ以上のときだけ）。"""
    sents = _sentences(para)
    if sum(1 for x in sents if _STEP_HEAD.match(x.strip())) < 2:
        return [para]
    out: list[str] = []
    for x in sents:
        if out and _STEP_HEAD.match(x.strip()):
            out.append(x.strip())
        elif out:
            out[-1] += x
        else:
            out.append(x.strip())
    return [x.strip() for x in out if x.strip()]


def layout(md: str) -> str:
    """モデルが書いた説明の改行を整える：長い数式は行を分け、手順は手順ごとに段落を分ける。見出し・引用・表示の数式の段落、
    コードが付けた段は触らない。文の中身は変えない。"""
    if not md or not md.strip():
        return md
    out: list[str] = []
    for para in re.split(r"\n[ \t]*\n", md.strip()):
        p = para.strip()
        if not p or p.startswith(("**", ">", "$$", "|", "[[fig:", "<!--", "- ", "* ")) or re.match(r"^\d+[.)] ", p):
            out.append(p)
            continue
        out += [_display_long(x) for x in _split_steps(p)]
    return "\n\n".join(x for x in out if x)


def drop_calc_refs(text: str) -> tuple[str, list[str]]:
    """計算が画面に 1 つも無いとき、計算を指す文を消す。"""
    removed = []
    out = []
    for ln, parts in _sentence_split(text):
        if ln.strip().startswith(("$$", ">")):
            out.append(ln)
            continue
        keep = [p for p in parts if not CALC_REF.search(p)]
        removed += [p.strip() for p in parts if CALC_REF.search(p)]
        if keep or not ln.strip():
            out.append("".join(keep))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip(), removed




# ---------------------------------------------------------------------------
# 9. 教科書について述べた文（書かれている・いない、教科書が示す根拠）は、モデルの文からすべて消す（利用者の決定 2026-12-10）
#    最後の測定（final_qa）の重大 5 件のうち 2 件がこの形（j040：教科書にある内容を「明示されていません」、j153：証明を省略している
#    教科書について「教科書が示す根拠は帰納法」）。前の i173 も同じ形。見つからなかったことは、コードが小問の状態から定型の文で知らせる
# ---------------------------------------------------------------------------

# (a) 教科書・渡された文・小問の答えに「無い」と言う文（見つからなかったことはコードの定型の文で知らせる）
META_SUBJ = re.compile(r"教科書|渡された|小問|抜粋|今回の(?:教材|材料|資料)|資料|材料")
ABSENCE = re.compile(r"(?:書かれ|明示され|載っ|扱われ|記載され|触れられ)て(?:い)?(?:な|ませ)|記載がな|記述はな|記述はあ?りませ|範囲外")
# (b) 教科書の証明の方法・手順・根拠を言う文（j153：証明を省略している教科書について「教科書が示す根拠は帰納法」）
BASIS = re.compile(r"教科書(?:が|の)?示(?:す|している)(?:根拠|手順|方法)|教科書の(?:手順|証明|根拠)(?:は|では)|教科書の証明[^。]{0,20}による")
# (c) 教科書の内容を述べる文（残すのは、画面の「教科書の該当箇所」に出る文の番号を挙げたときだけ）
ATTRIB = re.compile(r"教科書(?:は|では|の定義|の例|の説明|に(?:よ|従|沿)|で示|の方法|でも|にも|には)")


# 「（なお、）教科書には…書かれていませんが、X」の前の節（無いと言う部分）。X は残す（final_qa の j014・j017・j158・j218・j219：
# 後ろの節は正しい数学の内容だった）
LEAD_ABSENCE = re.compile(r"^(?P<lead>.*?(?:(?:書かれ|明示され|載っ|扱われ|記載され|触れられ)て(?:い)?(?:ません|ない)|"
                          r"記述は(?:あり)?ません|記述はない)(?:が|けれども|けれど|ものの))[、，,]?\s*(?P<rest>.+)$", re.S)


def trim_absence(p: str) -> str | None:
    """無いと言う前の節だけを外した残り（外せなければ None）。残りが空か、残りも教科書についての文なら None。"""
    m = LEAD_ABSENCE.match(p.strip())
    if not m or not META_SUBJ.search(m.group("lead")):
        return None
    rest = m.group("rest").strip()
    if not re.sub(r"[。！？\s]", "", rest) or (ABSENCE.search(rest) and META_SUBJ.search(rest)) or BASIS.search(rest) \
            or META_SUBJ.search(rest):
        return None
    return rest


def drop_meta(text: str, listed: list[dict] | None = None, shown_ids: set[str] | None = None,
              trimmed: list[str] | None = None) -> tuple[str, list[str]]:
    """教科書についての文のうち、(a) 無いと言う文と (b) 証明の方法・手順・根拠を言う文を消す。(c) 教科書の内容を述べる文は、
    組み立てが拠った文の番号を挙げ、その文が画面に出るときだけ残す（listed・shown_ids を渡したとき）。消すだけ。"""
    ok = {_core(str(x.get("sentence"))) for x in listed or [] if str(x.get("cite") or "").strip() in (shown_ids or set())}
    removed, out = [], []
    for ln, parts in _sentence_split(text):
        if ln.strip().startswith(("$$", ">")):
            out.append(ln)
            continue
        keep = []
        for p in parts:
            absence = ABSENCE.search(p) and META_SUBJ.search(p)
            if absence and not BASIS.search(p):
                rest = trim_absence(p)
                if rest is not None:  # 前の節だけを外し、後ろの内容は残す（書き直さない）
                    if trimmed is not None:
                        trimmed.append(f"{p.strip()} → {rest}")
                    keep.append(rest)
                    continue
            attrib = ATTRIB.search(p) and listed is not None and _core(p) not in ok
            if absence or BASIS.search(p) or attrib:
                removed.append(p.strip())
                continue
            keep.append(p)
        if keep or not ln.strip():
            out.append("".join(keep))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip(), removed


def missing_line(qs: list[str]) -> str:
    """教科書の該当箇所が見つからなかった小問を知らせる定型の文（コードが小問の状態から決める）。"""
    qs = [q.rstrip("？?。") for q in qs if q]
    return MSG_MISSING.format(qs="、".join(qs[:3]) + ("ほか" if len(qs) > 3 else "")) if qs else ""
