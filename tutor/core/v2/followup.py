"""会話の続きの質問（「もっと簡単に言って」「じゃあ固有ベクトルは？」「なんで？具体例で」）を、前のやりとりから
1 つで読める質問に書き直す。

LMS の画面の確認（reports/tutor_eval/debug2_qs.json の h1〜h3）：qa の流れは毎回送られた文だけで答えていたので、
「固有値ってなに？」のあとの「もっと簡単に言って」を「この概念を最も簡潔に定義すると何か」と分けて教科書に無いとし、
中身の無い文を返した。書き直すのは、会話の途中で、短く、前を指す言葉がある発言だけ（ほかの質問は今までどおり）。

2026-12-17：会話の評価（reports/tutor_eval/multiturn、35 会話・152 ターン）で、2 ターン目以降 117 ターン中 52 ターンで
流れが切れた。「(2,2)だけもう一回」「逆行列をどちらから掛けるかだけ教えてください」のように、短くないか前を指す言葉が無い
発言は書き直されず、答えの段は前の問題を知らないまま答えた（質問の数だけで別の行列を作った、など）。
そこで、会話の途中の発言は毎回この段にかける（TUTOR_FOLLOWUP=short で、短く前を指す発言だけに戻せる）。

はじめはモデルに 1 つで読める質問を書かせたが（290e5bc〜621b24d）、モデルが前の行列・数を書き写した文がそのまま質問になるので、
写し間違い・A と B の入れかえ・チューターの値の持ち込みを正規表現で見張ることになり、レビューのたびに抜け道が見つかった
（reports/tutor_eval/pr/review17〜20）。今は、モデルには「今の発言がどの前の学生の発言の問題の続きか」を番号で選ばせるだけで、
質問はコードが「選んだ前の発言そのまま ＋ 今の発言そのまま」をつないで作る。行列・数は学生が打った文（と、コードが計算から
作った確かめの問題の文）からしか入らない。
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
    "あなたは線形代数のチューターの前処理係です。学生の最新の発言が、前のどの発言の問題・話題の続きかを選んでください。\n"
    "- 前のやりとりの学生の発言には [番号] が付いています。最新の発言に答えるのに必要な問題（行列・ベクトル・連立方程式・点・"
    "変換の条件）や話題が書かれた学生の発言の番号を選ぶ（多くても 3 つ）。\n"
    "- 最新の発言がそれだけで意味の通る質問なら（問題の数がすべて書いてある、前と関係のない新しい問題、"
    "「そもそも〇〇って何？」のような一般的な質問）、何も選ばない。\n"
    "- 会話の中で同じ名前（A など）が決め直されていたら、最新の発言が指しているほうの発言だけを選ぶ"
    "（ふつうはいちばん新しいもの。「最初の A」のようにはっきり指していれば、その発言）。\n"
    "- 前の説明について聞いている（「もっと簡単に」「なんで？」「さっきの ad−bc って？」）なら、その説明を求めた学生の発言を選ぶ。"
    "チューターの結果を使う質問（「その逆行列で」）なら、その結果を求めた学生の発言を選ぶ。\n"
    "- [0] の確かめの問題があり、最新の発言がその答え（「5 で合ってる？」「正則だと思うけど正しい？」など）なら、0 だけを選ぶ。\n"
    'JSON だけを返す：{"use": [番号, ...]}'
)
SCHEMA = {"type": "object", "properties": {"use": {"type": "array", "items": {"type": "integer"}}}, "required": ["use"],
          "additionalProperties": False}
# つないだ質問の形：今の発言を先に置き（後ろの段の「最初の問い」「先頭の主張」が今の発言になるように：r21）、そのあとに前の発言
SEP = "\n（この質問は、学生が前に送った次の発言の続き）\n"
SEP_CQ = "\n（この質問は、チューターが出した次の確かめの問題への答え）\n"
CQ_PART = "チューターが出した確かめの問題: "  # 確かめの問題への答えにつないだ発言の、続きとしてつなぐ形
MAX_USE = 3
MAX_OUT = 1200  # 前の発言は 1 つ 300 字まで


def enabled() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") != "0"


def _short_only() -> bool:
    return os.environ.get("TUTOR_FOLLOWUP", "1") == "short"


def needs(text: str, history: list[dict] | None, short_only: bool = False) -> bool:
    """書き直しにかけるか。前のやりとりがある発言はすべて（TUTOR_FOLLOWUP=short か short_only なら、短く前を指す言葉がある
    発言だけ。turn は確かめの問題を出して答えを待っているあいだ short_only にする：書き直しは確かめの問題を知らない）。"""
    if not history or not any(h.get("role") == "user" for h in history):
        return False
    t = (text or "").strip()
    if short_only or _short_only():
        return 0 < len(t) <= MAX_LEN and bool(_MARK.search(t))
    return len(t) > 0


TURNS = 6  # 見せる往復の数（turn.HISTORY_KEEP = 12 件 = 6 往復）


def _one(t) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip()


def _listing(history: list[dict], check_q: str = "", turns: int = TURNS) -> tuple[str, list[str]]:
    """モデルに見せる前のやりとり（学生の発言に [番号]）と、番号ごとにつなぐ文。つなぐのは学生が打った文そのもので、前につないだ
    質問（"asked"）は使わない：入れ子になると、決め直す前の古い行列と新しい行列が両方入り、見せた文とつなぐ文も食い違う（r21）。"""
    rows = [h for h in history if h.get("role") in ("user", "assistant")][-2 * turns:]
    lines, items = [], []
    for h in rows:
        if h["role"] == "user":
            said = _one(h.get("text"))
            if not said or said == "[matrix]" or _CHOICE_ID.fullmatch(said):  # 選択肢の id（more_detail、op:det …）
                continue
            asked = str(h.get("asked") or "")
            # 確かめの問題への答えにつないだ発言（[0] だけでつないだもの。SEP を含まない）は、続きとしては確かめの問題の文を
            # つなぎ、学生の古い答えはつながない（「5 で合ってる？」が元の問題や次の問いへの主張に読まれない：r23・r25）。
            # モデルにもその問題を見せる（見せる文とつなぐ文をそろえる：r25）。学生の発言にもつないだ形は学生の文で出す（入れ子：r24）
            if SEP_CQ in asked and SEP not in asked:
                cq = asked.split(SEP_CQ, 1)[1].strip()
                items.append(CQ_PART + cq)
                lines.append(f"[{len(items)}] 学生: {said}（チューターが出した確かめの問題への答え。その問題: {_one(cq)[:200]}）")
            else:
                items.append(str(h.get("text")).strip())
                lines.append(f"[{len(items)}] 学生: {said}")
        else:
            body = _one(h.get("text"))[:300]
            if body:
                lines.append(f"チューター: {body}")
    if check_q:
        lines.append(f"[0] チューター（確かめの問題。学生はこれに答えているかもしれない）: {_one(check_q)}")
    return "\n".join(lines), items


def rewrite(llm, text: str, history: list[dict], info: dict | None = None, check_q: str = "") -> str | None:
    """選んだ前の発言（そのまま）に今の発言（そのまま）をつないだ質問。何も選ばなければ None。info に選んだ番号・理由を書く。
    check_q は答えを待っている確かめの問題の文（画面には答えの下に別の欄で出て、会話の記録には残らない：r19）。"""
    info = info if info is not None else {}
    listing, items = _listing(history, check_q)
    user = f"前のやりとり:\n{listing}\n\n学生の最新の発言: {text.strip()}"
    data = llm.json("followup", SYSTEM, user, schema_name="v2_followup", schema=SCHEMA, max_tokens=200)
    raw = (data or {}).get("use") if isinstance(data, dict) else None
    use: list[int] = []
    for i in raw if isinstance(raw, list) else []:
        if isinstance(i, int) and not isinstance(i, bool) and (1 <= i <= len(items) or (i == 0 and check_q)) and i not in use:
            use.append(i)
    info["use"] = use
    if raw and len(use) < len(raw):
        info["dropped"] = [x for x in raw if x not in use][:5]
    if not use:
        return None
    if 0 in use and not _ANSWERISH.search(text):  # 確かめの問題の答えに見えない発言は、確かめの問題につながない（r22）
        use = [i for i in use if i != 0]
        info["use"] = use
        if not use:
            return None
    elif 0 in use and len(use) > 1:
        # 答えに見える言葉のある発言で [0] とほかの番号が一緒なら、つながない。確かめの問題だけにすると「固有ベクトルは何ですか」
        # が確かめの問題の行列で答えられ（r25）、元の問題だけにすると確かめの問題への答えが元の問題で判定される（r24）
        info["rejected"] = "check_and_others"
        return None
    if use == [0]:  # 確かめの問題への答え：確かめの問題だけにつなぐ（答えの書き方の例・呼びかけの文は外す：r21・r22）
        q = text.strip() + SEP_CQ + _cq_body(check_q)
        return q if len(q) <= MAX_OUT else None
    else:  # 学生の発言と確かめの問題を両方選んだら、学生の発言だけ（確かめの問題は値を変えた同じ名前の行列を使う：r21）
        use = [i for i in use if i != 0]
        info["use"] = use
        parts = []
        for i in sorted(use)[-MAX_USE:]:  # 古い順
            if items[i - 1] not in parts:
                parts.append(items[i - 1])
        # 選んだ発言の名前つきの行列が、あとの発言（今の発言も）で別の行列に決め直されていたら、その行列の中身を伏せる（同じ
        # 名前の行列が 2 つ入ると、後ろの段がどちらを使うか決まらない：r22。発言ごと外すと「じゃあ A=… だったら？」で何を
        # 求めるかが消える）
        # 確かめの問題の行は、あとの発言（今の発言も）に行列・ベクトルが 1 つでもあれば、名前に関係なく中身をすべて伏せ、
        # 伏せた所の外に数が残れば外す。確かめの問題は A を B と呼びかえ、(A|b)・太字のベクトルは名前つきに読めないので、名前
        # では決め直しが見つからない（r26・r27）
        kept, changed = [], 0
        for k, p in enumerate(parts):
            later = parts[k + 1:] + [text]
            seen = [_new_data(t) for t in later] if p.startswith(CQ_PART) else []
            if "new" in seen:
                m = _mask_all(p)
                ok = not re.search(r"\d", m) and not _claims(m)
            elif "unsure" in seen:  # 新しい問題か学生の答えか決められない行列がある：確かめの問題の行はつながない（r29）
                m, ok = p, False
            else:
                m = _mask_redefined(p, later)
                # 伏せた発言に学生の結果（「-2 になった」）があれば、その発言はつながない。伏せたあとは、その結果が新しい行列に
                # ついてのものに読める（r23）
                ok = m == p or not _claims(m)
            changed += m != p
            if ok:
                kept.append(m)
        if changed:
            info["redefined"] = changed
        # 確かめの問題の行と、行列のある学生の発言が両方残ったら、行列のあるものは新しいほう 1 つだけ（確かめの問題は A を B と
        # 呼びかえ値も変えるので、名前では決め直しが見つからず、別の 2 つの問題が並ぶ：r28）
        if any(p.startswith(CQ_PART) for p in kept):
            data = [k for k, p in enumerate(kept) if p.startswith(CQ_PART) or _new_data(p) == "new"]
            kept = [p for k, p in enumerate(kept) if k not in data[:-1]]
        parts = kept
        if not parts:
            return None
    q = text.strip() + SEP + "\n".join(parts)
    if len(q) > MAX_OUT:
        info["rejected"] = "too_long"
        return None
    return q


_EXAMPLE = re.compile(r"[（(][^（）()\n]*例\s*[:：][^\n]*?[）)](?=。|\n|$)|例\s*[:：][^。\n]*")
_CALL = re.compile(r"^[^\n。]*ましょう。\s*")  # 「同じ手順で解いてみましょう。」（「解いて」で振り分けが連立方程式になる：r22）
_ANSWERISH = re.compile(r"合って|あって|正し|ですか|でしょうか|でいい|で大丈夫|でOK|かな|答えは|になった|になりました")
_WORK = re.compile(r"(?:に|と)(?:なった|なりました)|(?:計算し|求め|解い|出し|やっ|かけ|掛け|変形し)(?:たら|てみたら|た結果|たところ)"
                   r"|(?:が|と)出た|が出ました|でした|だった")  # plan._DID と同じ範囲
_CLAIM = re.compile(r"思|合って|あって|正し|だよね|でいい|で大丈夫|でOK")
# 「は v=」「は、v=」「: v=」「→ v=」のあとの中身は、学生の答え（「A=…、B=… のとき」の区切りは含めない）
_ANSWER_SLOT = re.compile(r"(?:(?:は|が|って)\s*[、，,]?|[:：→]|で)\s*[A-Za-z](?:_?\w)?\s*=\s*$")
_CHOICE_ID = re.compile(r"[a-z][a-z0-9]*(?:[_:][\w.\-]+)+")  # more_detail・op:det など（「_」か「:」を含む）


def _claims(part: str) -> bool:
    """伏せた発言に、学生の結果・答えが入っていそうか（伏せたあとに残すと、その結果が新しい行列についてのものに読める：
    r23・r24・r25）。結果・主張の言い回しがあるか、伏せた所の外に数・名前の無い行列・ベクトルが 1 つでも残っていれば外す。
    外しすぎても前の発言がつながらないだけで、値は誤らない。"""
    if SEP_CQ in part or _WORK.search(part) or _CLAIM.search(part):
        return True
    try:
        from calc.parse_text import scan

        sc = scan(part)
        if sc.leftover_numbers or any(not m.name for m in sc.matrices) or any(not v.name for v in sc.vectors):
            return True
    except Exception:  # noqa: BLE001 - 読めなければ、外す側に倒す
        return True
    # 名前を付けた答え（「固有ベクトルは v=(1,-1)？」「逆行列は B=[[…]] かな」）：伏せずに残った名前つきの行列・ベクトルが
    # 「は」「が」「って」のすぐあとにあれば外す（r26）。「A=…, B=… のとき AB は？」のように条件として並べたものは残す
    # 名前つきのものが残っていて「ですか」「かな」などで問い返す発言も外す（「固有ベクトル v=(…) ですか」：r27）
    norm = _norm(part)
    found = _found(part)
    return any(_ANSWER_SLOT.search(norm[:a]) for _, _, a, _ in found) or bool(found and _ANSWERISH.search(part))


def _cq_body(check_q: str) -> str:
    return _CALL.sub("", _EXAMPLE.sub("", check_q).strip()).strip()


# 「b=[5,6]」（scan は読まないが、後ろの段の一部は読む）
_VEC1 = re.compile(r"(?<![\w\]])([A-Za-z])\s*=\s*\[\s*(-?[\d./]+(?:\s*,\s*-?[\d./]+)+)\s*\](?!\s*\])")


def _norm(text: str) -> str:
    try:
        from calc.parse_text import normalize_text

        return normalize_text(text or "")
    except Exception:  # noqa: BLE001
        return text or ""


def _found(text: str) -> list[tuple[str, str, int, int]]:
    """名前つきの行列・ベクトル（名前, 中身, 始め, 終わり）。後ろの段と同じ calc.parse_text.scan で読む（r23）。位置は
    normalize_text をかけた文の上のもの（「…」「⁻¹」で長さが変わる：r24）なので、伏せるのも正規化した文にする。"""
    norm = _norm(text)
    try:
        from calc.parse_text import scan

        sc = scan(norm)
        out = [(m.name, _key(m.matrix), m.start, m.end) for m in sc.matrices if m.name]
        out += [(v.name, _key([v.vector]), v.start, v.end) for v in sc.vectors if v.name]
    except Exception:  # noqa: BLE001 - 読めなければ、伏せない
        out = []
    for m in _VEC1.finditer(norm):
        if not any(a < m.end() and m.start() < b for _, _, a, b in out):
            out.append((m.group(1), _key([m.group(2).split(",")]), m.start() + m.group(0).index("["), m.end()))
    return out


def _key(rows) -> str:
    return "|".join(",".join(re.sub(r"\s+", "", str(x)).replace("−", "-") for x in r) for r in rows)


def _named(text: str) -> dict[str, tuple[str, ...]]:
    """発言の中の名前つきの行列・ベクトル（名前 → 中身の並び）。scan は a_1・a_2 を同じ「a」と読むので、同じ名前のものは
    並びごと比べる（1 つでも違えば決め直し：r25）。"""
    out: dict[str, tuple[str, ...]] = {}
    for n, k, _, _ in _found(text):
        out[n] = out.get(n, ()) + (k,)
    return out


_OLD = "（決め直す前の行列）"


def _spans(text: str, kinds: bool = False) -> list:
    """行列・ベクトルの位置（名前の有無を問わない。正規化した文の上）。kinds なら (始め, 終わり, 2 行以上の行列か)。"""
    norm = _norm(text)
    try:
        from calc.parse_text import scan

        sc = scan(norm)
        out = [(m.start, m.end, len(m.matrix) >= 2) for m in sc.matrices] + [(v.start, v.end, False) for v in sc.vectors]
    except Exception:  # noqa: BLE001
        out = []
    for m in _VEC1.finditer(norm):
        a = m.start() + m.group(0).index("[")
        if not any(x < m.end() and a < y for x, y, _ in out):
            out.append((a, m.end(), False))
    return out if kinds else [(a, b) for a, b, _ in out]


_POS_AFTER = re.compile(r"\s*(?:成分|要素|番目|行目|列目)")  # 「(2,2)成分」の (2,2) は行列・ベクトルではない
# 答えにあたる量の言葉のすぐあとの名前つきのもの（「固有ベクトルは v=」「逆行列は B=」「解: x=」）は学生の答え。「今度は A=」
# 「行列が A=」は新しい問題（r29）
_QTY_SLOT = re.compile(r"(?:ベクトル|逆行列|解|答え|行列式|固有値|結果|積|和|差|値|転置)\s*(?:は|が|って|[:：→])\s*[、，,]?\s*"
                       r"[A-Za-z](?:_?\w)?\s*=\s*$")
_EQS = re.compile(r"\d*\s*[a-z]\s*[-+]\s*\d*\s*[a-z][^=\n]{0,20}=\s*-?\d")  # 「2x+y=5」


def _new_data(text: str) -> str:
    """発言が新しい行列・ベクトル・連立方程式を出しているか（確かめの問題の行を伏せるきっかけ）。"new"：出している。
    "unsure"：2 行以上の行列があるが、学生の答えにも読める（確かめの問題の行はつながない）。""：出していない。
    「(2,2)成分」の番号と、学生の答え（量の言葉のあとの名前つきのもの、答えらしい言い方の発言の名前の無いベクトル）は
    数えない（r28・r29）。"""
    norm = _norm(text)
    answerish = bool(_ANSWERISH.search(text) or _CLAIM.search(text))
    named = {a for _, _, a, _ in _found(text)}
    unsure = False
    for a, b, big in _spans(text, kinds=True):
        if _POS_AFTER.match(norm[b:]):
            continue
        answer = _QTY_SLOT.search(norm[:a]) if a in named else answerish
        if not answer:
            return "new"
        unsure = unsure or big
    if _EQS.search(norm) and not answerish:
        return "new"
    return "unsure" if unsure else ""


def _mask_all(part: str) -> str:
    """part の行列・ベクトルの中身を、名前の有無を問わずすべて伏せる（位置の扱いは _mask_redefined と同じ）。"""
    spans = _spans(part)
    if not spans:
        return part
    norm = _norm(part)
    out = part if len(norm) == len(part) else norm
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + _OLD + out[b:]
    return out


def _mask_redefined(part: str, later: list[str]) -> str:
    """part の名前つきの行列・ベクトルのうち、later のどれかで別の中身に決め直されたものの中身を伏せる。位置は正規化した文の
    上のものなので、正規化で長さが変わる発言（「…」「⁻¹」）は正規化した文に伏せて返す（r24）。"""
    mine = _named(part)
    gone = {n for t in later for n, b in _named(t).items() if n in mine and mine[n] != b}
    if not gone:
        return part
    norm = _norm(part)
    out = part if len(norm) == len(part) else norm
    for _, _, a, b in sorted((f for f in _found(part) if f[0] in gone), key=lambda f: f[2], reverse=True):
        out = out[:a] + _OLD + out[b:]
    return out


_LEAD = re.compile(r"^（(?:(?:前の)?「.*?」(?:の続き)?|確かめの問題への答え)として答えます）\s*", re.DOTALL)


def strip_lead(text: str) -> str:
    """答えの最初の受け取り方の 1 行を外す（会話の記録に残す答えの本文が、この行で埋まらないように）。"""
    return _LEAD.sub("", text or "", count=1)


def lead_line(question: str, check: bool = False) -> str:
    """答えの最初に置く 1 行（どの発言の続きとして受け取ったかを学生に見せる）。"""
    if check or (SEP_CQ in question and SEP not in question):
        return "（確かめの問題への答えとして答えます）"
    if SEP not in question:
        return f"（「{question}」として答えます）"
    prev = question.split(SEP, 1)[1].replace(SEP_CQ, "\n確かめの問題: ")
    prev = " ／ ".join(_one(x) for x in prev.split("\n") if x.strip())
    if len(prev) > 120:
        prev = re.sub(r"\$\$.*?\$\$", "（式）", prev)  # 長い式で 1 行が空にならないように（r26）
        bits = prev.split("$")  # インラインの式は、$ の組の内側（奇数番目）だけを見る（r27・r28）
        if len(bits) % 2:
            prev = "".join(b if i % 2 == 0 else ("（式）" if len(b) >= 30 else f"${b}$") for i, b in enumerate(bits))
    if len(prev) > 120:
        prev = prev[:120]
        if prev.count("$$") % 2:  # 数式の途中で切らない（$$…$$ も）
            prev = prev[:prev.rfind("$$")]
        if prev.count("$") % 2:
            prev = prev[:prev.rfind("$")]
        prev = prev.rstrip() + "…"
    return f"（前の「{prev}」の続きとして答えます）"
