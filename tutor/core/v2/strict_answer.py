"""聞かれたことだけに答える回答（G1、TUTOR_STRICT_ANSWER。既定は止める）。

なぜ（reports/tutor_eval/origin_out.json：Flash-Next・考える設定の説明の重大 38 件の出どころ）：
  教科書の言い直しの誤り 13、教科書にない付け足し 13（うち 9 件は付け足しの節）、具体的な場合への当てはめの誤り 10、
  教科書にない質問への回答 2。38 件中 18 件は聞かれていない部分（よくある誤解・補足・確かめ方・うまくいかない場合・一般化）にあった。
  そこで、モデルが自由に書く数学を次の 4 つで減らす（それぞれ切り替えられる）：
  - asks：分解した問いだけに答える。付け足しの節を書かせない指示にし、それでも書いた節はコードで消す（strip_addons）。
  - quote：定義・定理・公式・手順は、モデルに書き直させず、検索した教科書の塊の原文をコードが表示する
    （モデルは [[quote:n]] で塊と項目を選ぶだけ。言い直しの誤り：i182 の i・j、h062 の零ブロックの位置、i215 の行と列）。
  - apply：質問の具体的な数・行列についての結論は、コードの計算か、はい・いいえの判定にあるものだけ。無い結論の文は出さない
    （h086 のこの行列で共通因子が出る、h120 のこの行列では x=0 のみ）。
  - outside：教科書に答えが無い質問は、モデルの知識で説明しない（コードの計算と近い教科書の箇所だけ）。
    教科書に一部だけのときの「補足」も書かせない（h001・h007・h112 の誤りは補足の付け足し）。

  - search：質問が名指しした定理・例題・式（定理3.4、(1.7)式）の塊をそのまま取り、答えに使う概念の名前（余因子展開 など）でも探す。
    PoC の不足の主因は検索だった（g1_diag_retrieval.json：h062 は定理3.4・3.1 を名指ししても塊が入らず、h086 は 3.2 の余因子展開が入らない）。
  - cite_all：モデルが書く文はすべて根拠（抜粋n・計算）を付けさせ、根拠の無い文を消し、根拠から言えるかを 1 回の考える呼び出しで
    確かめて、言えない・分からない文を消す（PoC g1d の h113：教科書に答えがあると判定された回答の、モデルのつなぎの文の一般化の誤り）。
  - check_general：cite_all の軽い版。根拠の印は求めず、一般化・条件の言い切りの文（なら・必ず・常に・でなければ・とは限らない…）だけを
    根拠から言えるか・2 次曲線の符号の表と合うかで確かめ、言えない文と、それを前提にした文だけを消す。
  - tiers：回答を信頼の段に分ける（利用者の決定 2026-12-07：教科書にある質問で「確かめた」として見せる部分は誤り 0）。
    確かめた部分（教科書の原文・コードの計算・コードの判定・つなぎの言葉だけの文）を先に、モデルの説明は消さずに
    「AIによる説明（教科書・計算では確かめていません）」として後ろに分ける。応答に tier・blocks・unverified_explanation を付ける。
TUTOR_STRICT_ANSWER：0（既定・止める）／ 1（cite_all 以外のすべて）／ all（すべて）／ asks,quote,…,check_general のような一覧。
教科書の文はここに書かない（表示する原文は、実行時に検索した塊から取る）。
"""
from __future__ import annotations

import os
import re

PARTS = ("asks", "quote", "apply", "outside", "search", "cite_all", "check_general", "tiers")
# TUTOR_STRICT_ANSWER=1 で使う部分。cite_all はすべての文に根拠を求め、PoC g1f で正しい理由・当てはめの文まで消して不足が 5 → 14 に
# 増えた（重大は減らなかった）ので、既定には入れない（一般化の文だけを確かめる check_general を使う）
DEFAULT_PARTS = ("asks", "quote", "apply", "outside", "search", "check_general", "tiers")


def parts() -> frozenset[str]:
    v = os.environ.get("TUTOR_STRICT_ANSWER", "0").strip().lower()
    if v in ("", "0", "off", "false", "no"):
        return frozenset()
    if v in ("1", "on", "true", "yes"):
        return frozenset(DEFAULT_PARTS)
    if v == "all":
        return frozenset(PARTS)
    return frozenset(p.strip() for p in v.split(",") if p.strip() in PARTS)


def on(part: str | None = None) -> bool:
    p = parts()
    return bool(p) if part is None else part in p


# ---------------------------------------------------------------------------
# 1. 付け足しの節を消す（asks）
# ---------------------------------------------------------------------------

# 7 つ目の 300 問（hold7_final.json）の回答の見出しで、付け足しに当たるもの：確かめ方 67、ここからは…補足 75、よくある誤解 31、
# うまくいかない場合 21、教科書との関係 4、一般化 3、混同しやすい点 2、注意 2、間違えやすい点 3。
# 「まとめ」「結論」は答えそのものを含むことがあるので消さない。手順の段「④ P⁻¹AP = D を確かめる」は見出しが語で始まらないので残る
_ADDON_FAMILIES = {
    "misconception": r"よくある(?:誤解|間違い|まちがい|取り違え|ミス)|間違えやすい(?:点|所|ところ)?|まちがえやすい(?:点|所|ところ)?|"
                     r"混同しやすい(?:点|所|ところ)?|注意(?:点|すること|したい点)?",
    "check": r"確かめ方|確かめ|検算|自分で確かめる(?:方法)?|答えの確かめ方",
    "fail": r"うまくいかない(?:場合|とき)|うまくいかないとき",
    "supplement": r"補足|ここからは、?教科書で見つからなかった部分の補足です。?",
    "general": r"一般化|教科書との関係|発展|応用|使い道",
}
# 問いがその内容を聞いているときは残す（「どうやって確かめる？」の確かめ方、「よくある間違いは？」の誤解）
_ASKED = {
    "misconception": re.compile(r"誤解|間違|まちが|ミス|注意|勘違い"),
    "check": re.compile(r"確かめ|検算|チェック|確認"),
    "fail": re.compile(r"うまくいかな|できない(?:場合|とき)|失敗|だめ|ダメ"),
    "supplement": re.compile(r"(?!)"),
    "general": re.compile(r"一般|関係|応用|使い道|何に使|発展"),
}
_NUM = r"(?:[①-⑳]|[0-9０-９]+[.．、)）]|[(（][0-9０-９]+[)）])?"
_HEAD_LINE = re.compile(r"^\s*(?:#+\s*)?(?:\*\*)?\s*" + _NUM + r"\s*(?:\*\*)?\s*(?P<title>[^*\n]{1,40}?)\s*(?:\*\*)?\s*[:：]?\s*(?:\*\*)?\s*$")
_LABEL_LINE = re.compile(r"^\s*(?:\*\*)?\s*" + _NUM + r"\s*(?P<title>[^*：:\n]{1,16}?)\s*(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*\S")
_BOLD_HEAD = re.compile(r"^\s*(?:#+\s|\*\*[^*\n]{1,40}\*\*\s*[:：]?\s*$)")
_TOKEN_LINE = re.compile(r"^\s*\[\[\s*(?:fig|quote)\s*:[^\]]*\]\]\s*$")


def _family(title: str) -> str | None:
    t = re.sub(r"\s+", "", title or "")
    for fam, rx in _ADDON_FAMILIES.items():
        if re.fullmatch(rf"(?:{rx})(?:[（(][^）)]*[）)])?(?:の(?:例|方法|ポイント))?", t):
            return fam
    return None


def strip_addons(text: str, asked: str = "") -> tuple[str, list[str]]:
    """付け足しの節（見出しの行から次の見出しまで）と、「よくある誤解：…」の形の段落を消す。図の印は残す。
    asked：質問と問いの文（その節を聞いているなら残す）。戻り値は (本文, 消した見出し)。"""
    lines = (text or "").split("\n")
    out: list[str] = []
    removed: list[str] = []
    skipping = False
    for ln in lines:
        m = _HEAD_LINE.match(ln)
        fam = _family(m.group("title")) if m else None
        if fam and not _ASKED[fam].search(asked or ""):
            skipping = True
            removed.append(m.group("title").strip())
            continue
        if skipping:
            if _TOKEN_LINE.match(ln) and "fig" in ln:  # 図（コードが付けるもの）は残す
                out.append(ln)
                continue
            if (m and _BOLD_HEAD.match(ln)) or (m and re.match(r"^\s*(?:\*\*)?\s*[①-⑳]", ln)):
                skipping = False  # 次の見出し（付け足しでない）から再び出す
            else:
                continue
        lab = _LABEL_LINE.match(ln)
        fam2 = _family(lab.group("title")) if lab else None
        if fam2 and not _ASKED[fam2].search(asked or ""):
            removed.append(lab.group("title").strip())
            continue
        out.append(ln)
    if not removed:
        return text, []
    res = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return res, removed


# ---------------------------------------------------------------------------
# 2. 教科書の原文の引用（quote）
# ---------------------------------------------------------------------------

# 引用してよい塊の種類。例題・解答・例は数が多く長い（解答の中央値 571 字）ので引用せず、番号で触れる（従来どおり）
QUOTE_KINDS = ("定義", "定理", "説明", "注", "証明")
QUOTE_MAX = 2000  # 塊の最大は 1,454 字（証明）。それより長いものは来ない想定だが、念のため
MAX_QUOTES = 3
_TOKEN = re.compile(r"\[\[\s*(?:quote|引用)\s*[:：]\s*\[?\s*([0-9０-９]+)\s*\]?\s*(?:[:：#]\s*[(（]?\s*([0-9０-９]+)\s*[)）]?)?\s*\]\]")
_BOUND = re.compile(r"\[\[quote:(q[a-z]+)\]\]")
_ITEM = re.compile(r"(?m)^[ \t　]*(?:\*\*)?[(（]\s*([0-9０-９]+)\s*[)）]")
Z2H = str.maketrans("０１２３４５６７８９", "0123456789")


def quotable(results: list[dict]) -> list[int]:
    """引用できる抜粋の番号（1 から）。"""
    out = []
    for i, r in enumerate(results or []):
        if r.get("source") == "units_v2" and r.get("type") in QUOTE_KINDS and 0 < len(r.get("content") or "") <= QUOTE_MAX:
            out.append(i + 1)
    return out


def items(text: str) -> tuple[str, dict[int, str]]:
    """塊の本文を、前置き（前提）と (1)(2)… の項目に分ける。項目が無ければ ({全文}, {})。"""
    ms = list(_ITEM.finditer(text or ""))
    if len(ms) < 2:
        return text or "", {}
    lead = text[:ms[0].start()].rstrip()
    out: dict[int, str] = {}
    for j, m in enumerate(ms):
        k = int(m.group(1).translate(Z2H))
        end = ms[j + 1].start() if j + 1 < len(ms) else len(text)
        out.setdefault(k, text[m.start():end].strip())
    return lead, out


def quote_block(results: list[dict]) -> str:
    """説明を書く呼び出しに渡す、引用の決まりと引用できる抜粋の一覧（引用できる抜粋が無ければ空）。"""
    from . import cite

    ns = quotable(results)
    if not ns:
        return ""
    names = []
    for n in ns:
        r = results[n - 1]
        where = cite.place(cite.locate(r)) or "場所不明"
        _lead, its = items(r.get("content") or "")
        extra = f"、項目 ({min(its)})〜({max(its)})" if its else ""
        names.append(f"[{n}] {r.get('type', '')}（{where}{extra}）")
    return ("教科書の原文の引用（この回答の決まり）:\n"
            "- 定義・定理・公式・手順を述べるときは、自分の言葉で書き直さず、その抜粋の番号を [[quote:n]] と単独の行に書く（例：[[quote:2]]）。"
            "システムがそこに教科書の原文と場所を表示する。\n"
            "- 抜粋の中の (1)(2)… の項目の一部だけを使うときは [[quote:n:k]]（k は項目の番号）と書く。前提の文も一緒に表示される。\n"
            "- 引用した定義・定理の式や条件を、本文でもう一度書き写したり言い換えたりしない。本文には、それが問いにどう当てはまるか"
            "（つなぎの説明）だけを、引用と同じ記号で書く。\n"
            f"- 引用は {MAX_QUOTES} 個まで。引用できる抜粋：" + "、".join(names))


def _letters(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(97 + r) + s
    return "q" + s


def _clean(md: str) -> str:
    # 本文の図の参照（images/…）は表示できないので文にする（図は出典から開ける）
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "（教科書の図）", md or "")
    md = re.sub(r"\(?images/[^)\s]+\)?", "（教科書の図）", md)
    return md.strip()


def bind(text: str, results: list[dict], quotes: dict) -> tuple[str, list[str]]:
    """モデルが書いた [[quote:n]]・[[quote:n:k]] を確かめ、引用の中身を quotes（id → 情報）に登録して [[quote:qa]] にする。
    引用できない抜粋・無い項目・同じ引用の 2 回目は消す。戻り値は (本文, 消した印)。"""
    from . import cite

    ok = set(quotable(results))
    dropped: list[str] = []
    seen: set[str] = set()
    key_to_id = {(q["uid"], q["part"]): k for k, q in quotes.items()}

    def repl(m: re.Match) -> str:
        n = int(m.group(1).translate(Z2H))
        part = int(m.group(2).translate(Z2H)) if m.group(2) else None
        if n not in ok:
            dropped.append(m.group(0))
            return ""
        r = results[n - 1]
        lead, its = items(r.get("content") or "")
        if part is not None and part not in its:
            part = None  # 無い項目：塊の全文を出す（前提と結論を切らない）
        uid = r.get("uid") or r.get("entity_id")
        qid = key_to_id.get((uid, part))
        if qid is None:
            if len({q for q in quotes}) >= MAX_QUOTES * 3:
                dropped.append(m.group(0))
                return ""
            qid = _letters(len(quotes))
            body = (lead + "\n\n" + its[part]).strip() if part is not None else (r.get("content") or "")
            quotes[qid] = {"uid": uid, "part": part, "n": n, "where": cite.place(cite.locate(r)) or "", "kind": r.get("type", ""),
                           "md": _clean(body), "errata": bool(r.get("errata"))}
            key_to_id[(uid, part)] = qid
        if qid in seen or len(seen) >= MAX_QUOTES:
            dropped.append(m.group(0))
            return ""
        seen.add(qid)
        return f"\n\n[[quote:{qid}]]\n\n"

    out = _TOKEN.sub(repl, text or "")
    # 前に書いた回答（書き直しの元）に残っている、登録済みの印も数える
    for m in _BOUND.finditer(out):
        if m.group(1) not in quotes:
            out = out.replace(m.group(0), "")
    out = re.sub(r"[ \t]*\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", out).strip()
    return out, dropped


def quote_md(q: dict) -> str:
    head = f"**教科書の原文**（{q['where']}）" if q.get("where") else "**教科書の原文**"
    body = q.get("md") or ""
    lines = [head, ""] + body.split("\n") + (["", MSG_ERRATA] if q.get("errata") else [])
    return "\n".join(("> " + ln) if ln.strip() else ">" for ln in lines)


def used(text: str, quotes: dict | None) -> list[str]:
    return [m.group(1) for m in _BOUND.finditer(text or "") if m.group(1) in (quotes or {})]


def render(text: str, quotes: dict | None) -> str:
    """[[quote:qa]] を教科書の原文の引用ブロックにする（回答を返す直前、数式の整形の後。整形で原文の値が書きかわらないように）。"""
    if not quotes or "[[quote:" not in (text or ""):
        return text
    return _BOUND.sub(lambda m: quote_md(quotes[m.group(1)]) if m.group(1) in quotes else "", text)


def for_check(text: str, quotes: dict | None) -> str:
    """確かめの呼び出しに渡す形：引用の印を「ここに教科書の原文 [n] を表示」に置きかえる（原文そのものは確かめの対象にしない）。"""
    if not quotes:
        return text
    return _BOUND.sub(lambda m: (f"［ここに教科書の原文（抜粋 [{quotes[m.group(1)]['n']}]"
                                 + (f" の項目 ({quotes[m.group(1)]['part']})" if quotes[m.group(1)].get("part") else "")
                                 + "）をそのまま表示する］") if m.group(1) in quotes else "", text)


def strip_tokens(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _BOUND.sub("", _TOKEN.sub("", text or ""))).strip()


# ---------------------------------------------------------------------------
# 3. 具体的な場合への当てはめ（apply）
# ---------------------------------------------------------------------------

APPLY_RULE = ("質問の具体的な数・行列・ベクトル・式についての結論（値、〜できる・できない、正則、1 次独立、〜になる、この行列で〜が使える など）は、"
              "「システムが質問の数で計算した結果」か「システムが確かめた判定」にあるものだけを書き、「下の計算のとおり」のように触れる。"
              "それ以外は、教科書の事実と手順を一般の形で書き、「この行列で〜かどうかは、この手順で確かめる」と書く"
              "（確かめていない、この問題での結論を言い切らない）。")
# 学生の具体的な対象を指す言い方。「その」「与えられた」「求める」は一般の手順の説明でも使う（hold7_final の 300 回答で
# 「その平面の上に載りません」「与えられた点を Q とすると」を誤って拾った）ので入れない
_DEICTIC = re.compile(r"(?:この|今回の|質問の|あなたの)\s*(?:行列|ベクトル|連立\s*1?\s*次?\s*方程式|方程式|2\s*次曲線|"
                      r"曲線|1\s*次変換|変換|平面|直線|点|図形|問題|ベクトルの組|組)")
_CODE_REF = re.compile(r"下の計算|システムが(?:計算|確かめ)|この問題の計算|計算の結果|計算結果")
_HEDGE = re.compile(r"かどうか|確かめ|調べ|(?:なら|ならば|れば|たら)[、,\s]|とき[はに、,]|場合[はに、,]|ましょう|ください|てみ")
_CONCLUDE = re.compile(r"です|でした|である|できます|できない|ません|出ます|現れます|なります|なる[。、]|となり|になり|成り立|ありま|もちます|持ちます|"
                       r"一致|等し|使えます|言えます|限りま|満たし|正則|独立|従属")


def withhold(text: str, *, keep_first: bool = False) -> tuple[str, list[str]]:
    """学生の具体的な対象について言い切った文のうち、コードの計算を指していないものを消す。
    keep_first：最初の文は残す（はい・いいえの判定、またはコードの計算の結果に合わせて書かせた結論）。"""
    out_lines: list[str] = []
    removed: list[str] = []
    first_done = False
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if not s or s.startswith(("$$", "[[", ">", "|", "\\")) or _BOLD_HEAD.match(ln):
            out_lines.append(ln)
            continue
        parts = re.split(r"(?<=[。！？])", ln)
        kept = []
        for p in parts:
            if not p.strip():
                kept.append(p)
                continue
            is_first = not first_done
            first_done = True
            if keep_first and is_first:
                kept.append(p)
                continue
            if _DEICTIC.search(p) and _CONCLUDE.search(p) and not _CODE_REF.search(p) and not _HEDGE.search(p):
                removed.append(p.strip())
                continue
            kept.append(p)
        joined = "".join(kept)
        if joined.strip() or not s:
            out_lines.append(joined)
    if not removed:
        return text, []
    res = "\n".join(out_lines)
    res = re.sub(r"(?m)^\s*(?:[①-⑳]|\d+\.)\s*$\n?", "", res)  # 番号だけ残った行
    return re.sub(r"\n{3,}", "\n\n", res).strip(), removed


MSG_WITHHELD = "この問題での結論のうち、システムで確かめられなかったものは書いていません（手順で確かめてください）。"


# ---------------------------------------------------------------------------
# 4. 教科書に無い質問（outside）
# ---------------------------------------------------------------------------

MSG_OUTSIDE_NOTICE = "教科書を探しましたが、この質問の答えは見つかりませんでした。"
MSG_OUTSIDE_BODY = ("教科書に書かれていない内容は、誤った説明をしないように、このチューターでは説明しません。"
                    "先生や他の資料で確かめてください。")
MSG_PARTIAL_TAIL = "その部分は、誤った説明をしないように、このチューターでは説明していません。"


def nearest(results: list[dict], n: int = 3) -> list[str]:
    from . import cite

    out: list[str] = []
    for r in results or []:
        w = cite.place(cite.locate(r), with_label=False)
        if w and w not in out:
            out.append(w)
        if len(out) >= n:
            break
    return out


MSG_OUTSIDE_MORE = "教科書にはこの内容の説明が見つからなかったので、ここではこれ以上説明しません。"


def outside_text(results: list[dict], has_calc: bool, answered: bool = False) -> str:
    near = nearest(results)
    parts = [MSG_OUTSIDE_MORE if answered else MSG_OUTSIDE_BODY]
    if near:
        parts.append("近い内容は、教科書の次の箇所にあります：" + "、".join(near) + "。")
    if has_calc:
        parts.append("質問の数での計算（システムが計算して確かめたもの）だけを、下に示します。")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# 5. 教科書の記述を探し直す（PoC の不足：教科書にあるのに「無い」として答えなかった）
# ---------------------------------------------------------------------------

def with_proofs(results: list[dict], max_total: int = 8) -> list[dict]:
    """検索した定理のすぐ後ろに、その証明の塊を足す。塊の組（units.pairup）は例題と解答・証明だけで、定理と証明は組にならない。
    PoC の h062（定理3.4 が定理3.1 から転置で出せるのはなぜ）は、教科書の定理3.4 の証明がまさに転置を使うのに、
    判定に証明が渡らず「教科書に無い」となった。"""
    from . import units as UN

    if not results or results[0].get("source") != "units_v2":
        return results
    try:
        d = UN.data()
    except Exception:  # noqa: BLE001 - 塊が読めなければ足さない
        return results
    have = {r.get("uid") for r in results}
    out: list[dict] = []
    added = 0
    for r in results:
        out.append(r)
        uid = r.get("uid")
        if r.get("type") != "定理" or uid not in d["by"]:
            continue
        i = d["order"].index(uid)
        nxt = d["order"][i + 1] if i + 1 < len(d["order"]) else None
        if nxt and nxt not in have and d["by"][nxt].get("kind") == "証明" and len(results) + added < max_total:
            out.append(UN.result(nxt, r.get("rerank_score")))
            have.add(nxt)
            added += 1
    return out


def research_queries(question: str, plan: dict | None, missing: str) -> list[str]:
    """問いごとの検索語（説明・はい・いいえの問いの文、判定の「書かれていない部分」）。計算の問いはコードが答えるので探さない。"""
    qs = [a.get("text", "") for a in (plan or {}).get("asks") or [] if a.get("kind") != "compute"]
    qs.append(missing or "")
    out = []
    for q in qs:
        q = (q or "").strip()
        if q and q != (question or "").strip() and q not in out:
            out.append(q)
    return out[:3]


# ---------------------------------------------------------------------------
# 6. 教科書の記述と計算をつなぐ文（教科書に一部だけのとき）
# ---------------------------------------------------------------------------

# つなぎの文の書き方の指示は prompts_v2.STRICT_PARTIAL_RULES
_BRIDGE_LINE = re.compile(r"(?m)^[ \t]*\[\[\s*bridge\s*\]\][ \t]*$")
# 根拠の印。番号は「抜粋2」と書かせる（「[2]」は説明を書く処理の cite.split_refs が本文から消すので、PoC g1c で印が空の
# 「〔根拠:〕」になり、つなぎの文がすべて消えた）。古い書き方の [2] も受ける
_TAG = re.compile(r"[〔\[［(（]\s*根拠\s*[:：]\s*((?:(?:\[\s*[0-9０-９]+\s*\]|抜粋\s*[0-9０-９]+)[\s、,，と]*)+|計算|下の計算)\s*[〕\]］)）]")


_OPEN = {"〔": "〕", "［": "］", "[": "]", "（": "）", "(": ")"}
_TAGHEAD = re.compile(r"根拠\s*[:：]")


def _first_tag(out: str, pos: int = 0) -> tuple[int, int, str] | None:
    """pos から後ろで最初の根拠の印の (始まり, 終わり, 中身)。"""
    m = _TAGHEAD.search(out, pos)
    if not m:
        return None
    i, j = m.start(), m.start() - 1
    while j >= 0 and out[j] in " \t":
        j -= 1
    opener = out[j] if j >= 0 and out[j] in _OPEN else None
    start, k = (j if opener else i), m.end()
    if opener:
        close, depth, e = _OPEN[opener], 0, k
        while e < len(out):
            ch = out[e]
            if ch == opener and opener != "〔":
                depth += 1
            elif ch == close:
                if depth == 0:
                    break
                depth -= 1
            e += 1
        return start, min(e + 1, len(out)), out[k:e]
    mm = re.search(r"[。\n]", out[k:])
    e = k + (mm.start() if mm else len(out) - k)
    return start, e, out[k:e]


def _body_refs(body: str, results: list[dict]) -> tuple[list[int], bool]:
    from . import cite

    body = body.translate(Z2H)
    refs: list[int] = []
    for kind, a, b, proof in re.findall(r"(定理|例題|定義|系|問)\s*(\d+)\s*[.．]\s*(\d+)(\s*の?\s*証明)?", body):
        lab = f"{kind}{int(a)}.{int(b)}" + ("の証明" if proof else "")
        for n, r in enumerate(results or [], 1):
            if (cite.locate(r).get("label") or "").replace(" ", "") == lab:
                refs.append(n)
                break
    refs += [int(x) for x in re.findall(r"\d+", re.sub(r"(定理|例題|定義|系|問)\s*\d+\s*[.．]\s*\d+", "", body))]
    return list(dict.fromkeys(refs)), "計算" in body


def parse_tags(sent: str, results: list[dict]) -> tuple[str, list[int], bool, bool, bool]:
    """文の中の根拠の印をすべて読む（モデルが実際に書いた形：〔根拠: 抜粋1〕・〔根拠: 抜粋3, 7〕・〔根拠: 抜粋7、計算〕・
    （根拠：[1]）・根拠: [1, 2]・〔根拠: 定理2.2〕・〔根拠: 定理3.4の証明〕・〔根拠: 例題4.1、計算〕。全角・半角のコロンと括弧）。
    戻り値：(印を除いた文, 抜粋の番号, 計算を根拠にしたか, 印があったか, 文の頭に印があったか)。"""
    refs: list[int] = []
    calc = had = lead = False
    out, pos = sent, 0
    while True:
        sp = _first_tag(out, pos)
        if sp is None:
            break
        start, end, body = sp
        had = True
        if not out[:start].strip():
            lead = True
        r, c = _body_refs(body, results)
        refs += r
        calc = calc or c
        out = out[:start] + out[end:]
        pos = start
    return out.strip(), list(dict.fromkeys(refs)), calc, had, lead


def split_lead(sent: str) -> tuple[str, str]:
    """文の頭の根拠の印と、残りの文に分ける（頭に印が無ければ ("", 文)）。"""
    sp = _first_tag(sent)
    if sp is None or sent[:sp[0]].strip():
        return "", sent
    return sent[:sp[1]], sent[sp[1]:]


_BRIDGE_END = re.compile(r"\[\[\s*/\s*bridge\s*\]\]")


def bridge(text: str, results: list[dict], has_calc: bool) -> tuple[str, dict]:
    """[[bridge]] の後の段落で、根拠（抜粋の番号・名指しの定理/例題・コードの計算）を書いた文だけを残す。根拠の印は出典の表示にし、
    使った抜粋が本文で引用されていなければ、その原文を引用の印 [[quote:n]] で足す（根拠の文が学生に見えるように）。
    根拠の印の書き方の揺れを受ける（parse_tags）。印だけの行（「根拠: [1, 2]」）は、その段落の印の無い文の根拠として読む。
    文の頭の印は、段落の最初の文が印で始まるなら、その文の根拠（頭に書く書き方）、そうでなければ前の文の根拠と読む。"""
    from . import cite

    info = {"kept": 0, "dropped": [], "recovered": 0}
    text = _BRIDGE_END.sub("", text or "")
    m = _BRIDGE_LINE.search(text)
    if not m:
        # つなぎの段落が無い：印と根拠の行は表示しない
        t = cite._REFS_LINE.sub("", text)
        return _strip_all_tags(t, results), info
    head, rest = cite._REFS_LINE.sub("", text[:m.start()]).rstrip(), text[m.end():]
    end = re.search(r"(?m)^\s*(?:\*\*[^*\n]{1,40}\*\*\s*[:：]?\s*$|\[\[\s*fig\s*:)", rest)
    body, tail = (rest[:end.start()], rest[end.start():]) if end else (rest, "")
    tail = cite._REFS_LINE.sub("", tail)
    n_res = len(results or [])
    ok = set(quotable(results))
    quoted = {int(x.translate(Z2H)) for x in re.findall(r"\[\[\s*(?:quote|引用)\s*[:：]\s*([0-9０-９]+)", text)}
    need: list[int] = []
    blocks: list[str] = []
    chunks: list[list[str]] = []  # 段落ごとの行（引用の印の行は 1 行の段落）
    cur: list[str] = []
    for line in body.split("\n"):
        if re.match(r"^\s*\[\[\s*(?:quote|引用)\s*[:：][^\]]*\]\]\s*$", line):
            if cur:
                chunks.append(cur)
                cur = []
            chunks.append([line.strip()])
        elif not line.strip():
            if cur:
                chunks.append(cur)
                cur = []
        else:
            cur.append(line.strip())
    if cur:
        chunks.append(cur)

    def label(refs: list[int], calc: bool) -> str:
        names = [cite.place(cite.locate(results[n - 1])) for n in refs if 1 <= n <= n_res]
        bits = (["教科書 " + "、".join(w for w in names if w)] if any(names) else []) + (["下の計算"] if calc and has_calc else [])
        return "（" + "、".join(bits) + "）" if bits else ""

    for lines in chunks:
        if lines[0].startswith("[["):
            blocks.append(lines[0])
            continue
        # 文に分ける。行の区切りも覚える（印だけの行は段落の根拠、文のすぐ後ろの印はその文の根拠）
        sents: list[tuple[str, bool]] = []
        for ln in lines:
            ps = [p for p in re.split(r"(?<=[。！？])\s*(?=\S)", ln) if p.strip()]
            for p in ps:
                sents.append((p, len(ps) == 1))
        lead_style = bool(sents) and parse_tags(sents[0][0], results)[4] and bool(
            re.sub(r"[。、\s]", "", parse_tags(sents[0][0], results)[0]))
        items: list[dict] = []
        since = 0
        for p, own_line in sents:
            clean, refs, calc, had, lead = parse_tags(p, results)
            if had and not re.sub(r"[。、\s]", "", clean):  # 印だけ
                targets = [it for it in items[since:] if not it["had"]] if own_line else (
                    [items[-1]] if items and not items[-1]["had"] else [])
                for it in targets:
                    it.update(refs=refs, calc=calc, had=True, recovered=True)
                if own_line:
                    since = len(items)
                continue
            if had and lead and not lead_style and items and not items[-1]["had"]:
                pre, rest_s = split_lead(p)  # 頭の印は前の文の根拠（「…。〔根拠: …〕次の文」）
                r0, c0 = _body_refs(_first_tag(pre)[2], results)
                items[-1].update(refs=r0, calc=c0, had=True, recovered=True)
                clean, refs, calc, had, lead = parse_tags(rest_s, results)
            items.append({"text": clean, "refs": refs, "calc": calc, "had": had})
        kept: list[str] = []
        for it in items:
            valid = [n for n in it["refs"] if 1 <= n <= n_res]
            good = it["had"] and (valid or (it["calc"] and has_calc)) and not (it["refs"] and not valid and not it["calc"])
            if not good:
                info["dropped"].append(it["text"])
                continue
            info["kept"] += 1
            info["recovered"] += 1 if it.get("recovered") else 0
            t = it["text"]
            lab = label(valid, it["calc"])
            t = (t[:-1] + lab + t[-1]) if t and t[-1] in "。！？" else t + lab
            kept.append(t)
            need += [n for n in valid if n in ok and n not in quoted and n not in need]
        if kept:
            blocks.append("".join(kept))
    extra = "\n\n".join(f"[[quote:{n}]]" for n in need[:2])
    out = "\n\n".join(x for x in [head, *blocks, extra, tail.strip()] if x and x.strip())
    return _strip_all_tags(out, results), info


def _strip_all_tags(text: str, results: list[dict]) -> str:
    """つなぎの段落の外に残った根拠の印は、表示しない（文はそのまま）。"""
    out = []
    for ln in (text or "").split("\n"):
        if _TAGHEAD.search(ln) and not ln.lstrip().startswith(("[[", ">", "$$")):
            parts = re.split(r"(?<=[。！？])", ln)
            ln = "".join(parse_tags(p, results)[0] if _TAGHEAD.search(p) else p for p in parts)
        out.append(ln)
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 7. はい・いいえの一般の主張の反例（教科書に無いときも、コードで見つけた反例なら「いいえ」と言える）
# ---------------------------------------------------------------------------

BUILD_SYSTEM = """あなたは、線形代数の主張の真偽を確かめるため、コードが試す例の作り方を書く係です。真偽は判定しません。JSON だけを書きます。
主張が「前提 P のとき Q」の形なら、P を必ず満たす組を乱数から作る手順（setup）を書きます（P をたまたま満たす組を待たない）。
例：「a・b = a・c のとき b = c」なら setup = ["a = rand_vec(3)", "b = rand_vec(3)", "c = b + cross(a, rand_vec(3))"]、
given = ["dot(a, b) == dot(a, c)", "norm(a) != 0"]、check = "b == c"。
- setup：上から順の代入「名前 = 式」。乱数：rand(m, n)（m×n 行列。rand(n) は n 次正方）、rand_inv(n)（正則）、rand_diag(n)（対角）、
  rand_sym(n)（対称）、rand_vec(n)（列ベクトル）、randint()（0 でない整数）。
- given：主張の前提をすべて（学生が当然と思っている前提、たとえば「a は 0 でない」「A は正則」も）式で書く。
- check：主張の結論の式（主張が正しければ true）。学生の主張をそのまま書き、正しい形に直さない。
- 関数：det, inv, T（転置）, tr, rank, adj, dot, cross, norm, sqrt, abs, E(n), O(m,n)。* は行列の積、** は累乗。
- 質問に無い数（係数・成分）を書かない（次数・行列の大きさの数はよい）。
- 式で書けない主張（言葉の定義・名前・図形の種類）は {"setup": [], "given": [], "check": ""}。"""
BUILD_SCHEMA = {"type": "object", "properties": {
    "setup": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
    "given": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
    "check": {"type": "string"}},
    "required": ["setup", "given", "check"], "additionalProperties": False}


def _value_md(s: str) -> str | None:
    import ast

    try:
        v = ast.literal_eval(s)
    except Exception:  # noqa: BLE001
        return None
    if isinstance(v, list) and v and all(isinstance(r, list) for r in v):
        if all(len(r) == 1 for r in v):  # 列ベクトル
            return "(" + ", ".join(str(r[0]) for r in v) + ")"
        return "\\begin{pmatrix}" + " \\\\ ".join(" & ".join(str(x) for x in r) for r in v) + "\\end{pmatrix}"
    if isinstance(v, (int, float)):
        return str(v)
    return None


def _trivial(counter: dict) -> bool:
    """零ベクトル・零行列を含む反例は使わない（学生が暗に前提にしている「0 でない」を外した反例になりやすい）。"""
    import ast

    for s in counter.values():
        try:
            v = ast.literal_eval(s)
        except Exception:  # noqa: BLE001
            return True
        if isinstance(v, list) and all(x == 0 for r in v for x in (r if isinstance(r, list) else [r])):
            return True
    return False


def _keeps_premises(claim: str, spec: dict) -> bool:
    """主張に書かれた前提（正則・0 でない）を、作り方が落としていないか。落とした作り方の反例は、前提を外した反例になる
    （「A が正則なら AB = AC から B = C」に、正則でない A の反例を出してしまう）。"""
    src = " ".join(list(spec.get("setup") or []) + list(spec.get("given") or []))
    if re.search(r"正則|逆行列(?:が|を)(?:もつ|持つ|ある)", claim or "") and not re.search(r"rand_inv|det\s*\(|inv\s*\(", src):
        return False
    if re.search(r"(?:0|０|零)\s*(?:で(?:は)?ない|でない)|≠\s*0|≠\s*\\?boldsymbol\{?0|!=\s*0", claim or "") and "!=" not in src:
        return False
    return True


def counterexamples(llm, question: str, claims: list[dict]) -> list[dict]:
    """主張ごとに、コード（claim_test、乱数の組）で反例を探す。反例が見つかったものだけ {claim, counter, spec} を返す。
    反例が見つからないことを「正しい」とはしない（有限回の試行。codex_safety_proposal の指摘）。
    取り出しの式（verdict_extract）が前提を作れなかったとき（h016：乱数の b, c がたまたま a・b = a・c を満たすのを待った）は、
    前提を満たす組を作る式を書き直させて、もう一度試す。"""
    from . import claim_test as CT

    out: list[dict] = []
    for c in (claims or [])[:2]:
        specs = [c.get("test")] if c.get("test") else []
        found = None
        if specs:
            r = CT.test_claims(specs, question)[0]
            if (r.get("result") is False and r.get("counter") and not _trivial(r["counter"])
                    and _keeps_premises(c["claim"], specs[0])):
                found = (r, specs[0])
        if found is None:
            spec = llm.json("counter_build", BUILD_SYSTEM, f"質問: {question}\n主張: {c['claim']}",
                            schema_name="counter_build", schema=BUILD_SCHEMA, max_tokens=500, temperature=0.0)
            if isinstance(spec, dict) and str(spec.get("check") or "").strip() and _keeps_premises(c["claim"], spec):
                r = CT.test_claims([spec], question)[0]
                if r.get("result") is False and r.get("counter") and not _trivial(r["counter"]):
                    found = (r, spec)
        if found is not None:
            # 作った順（a, b, c）に並べる
            names = [str(x).split("=", 1)[0].strip() for x in found[1].get("setup") or []]
            cnt = found[0]["counter"]
            ordered = {k: cnt[k] for k in names if k in cnt} | {k: v for k, v in cnt.items() if k not in names}
            out.append({"claim": c["claim"], "counter": ordered, "spec": found[1]})
    return out


def _counter_line(claim: str, counter: dict, setup, tail: str = "この組では成り立ちません。") -> str:
    """コードが見つけた反例の 1 文。「いいえ。」では始めない（学生の問いが「〜したらダメ？」だと、「いいえ」が逆の意味に読めた：
    LMS の確認の「行列の積って順番を変えたらダメなの？」）。乱数で作った組でなければ（質問の行列そのものを確かめた）、
    「反例」とは呼ばない（「A=[[1,1],[0,1]] は対角化できる？」に、その A を反例として出した）。"""
    vals = [(k, _value_md(v)) for k, v in (counter or {}).items()]
    vals = [f"${k} = {v}$" for k, v in vals if v is not None]
    if not vals:
        return ""
    if setup and not any("rand" in str(x) for x in setup):
        return f"「{claim}」は成り立ちません（システムが計算して確かめました）。"
    return f"「{claim}」は、いつも成り立つとは限りません。反例（システムが計算して確かめた組）：{'、'.join(vals)}。{tail}"


def counter_md(rows: list[dict]) -> str:
    parts = []
    for r in rows:
        line = _counter_line(r["claim"], r["counter"], (r.get("spec") or {}).get("setup"),
                             "この組では前提は成り立ちますが、結論は成り立ちません。")
        if line:
            parts.append(line)
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# 8. 名指しされた定理・例題・式の塊と、答えに使う概念の名前での検索（search）
# ---------------------------------------------------------------------------

_NAMED = re.compile(r"(例題|定理|定義|系|問)\s*([0-9０-９]+)\s*[.．]\s*([0-9０-９]+)")
_EQREF = re.compile(r"[(（]\s*([0-9０-９]+)\s*[.．]\s*([0-9０-９]+)\s*[)）]\s*式|式\s*[(（]\s*([0-9０-９]+)\s*[.．]\s*([0-9０-９]+)\s*[)）]")
# 概念の名前で探した塊を足す下限（並べ替えの点）。PoC の 6 問で概念の名前の検索の点を見ると、答えの塊は 0.95 以上
# （余因子展開 → 定理3.8 0.999、内積の性質 → 1.0）、名前に合わない塊は 0.6 以下が多かった。1 つの名前で足すのは上位 2 つまで
TERM_MIN_SCORE = 0.8
TERM_KEEP = 2
MAX_NAMED = 4


def lookup(question: str) -> list[dict]:
    """質問が名指しした「定理3.4」「例題4.1」「(1.7)式」の塊（定理なら証明、例題なら解答も）。検索の順位に頼らない。"""
    from . import units as UN

    try:
        d = UN.data()
    except Exception:  # noqa: BLE001
        return []
    by_label: dict[str, str] = {}
    for uid in d["order"]:
        lab = d["loc"][uid].get("label")
        if lab and lab not in by_label and d["by"][uid].get("kind") != "解答":
            by_label[lab] = uid
    want: list[str] = []
    for m in _NAMED.finditer(question or ""):
        lab = f"{m.group(1)}{int(m.group(2).translate(Z2H))}.{int(m.group(3).translate(Z2H))}"
        if lab in by_label:
            want.append(by_label[lab])
    for m in _EQREF.finditer(question or ""):
        a, b = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        tag = f"({int(a.translate(Z2H))}.{int(b.translate(Z2H))})"
        for uid in d["order"]:  # 式の番号は式の行の終わりに (1.7) と書かれている
            if d["by"][uid].get("kind") in QUOTE_KINDS and tag in re.sub(r"\s", "", d["by"][uid].get("text", "")):
                want.append(uid)
                break
    out: list[str] = []
    for u in want:
        grp = [u]
        if u in d["partner"]:  # 例題 → 解答
            grp.append(d["partner"][u])
        elif d["by"][u].get("kind") == "定理":  # 定理 → すぐ後ろの証明
            i = d["order"].index(u)
            nxt = d["order"][i + 1] if i + 1 < len(d["order"]) else None
            if nxt and d["by"][nxt].get("kind") == "証明":
                grp.append(nxt)
        for x in grp:
            if x not in out:
                out.append(x)
    return [UN.result(u, 1.0) for u in out[:MAX_NAMED * 2]]


TERMS_SYSTEM = """あなたは、線形代数の学生の質問に答えるとき、教科書のどの概念・定理・方法を根拠に使うかを挙げる係です。答えは書きません。JSON だけを書きます。
- terms：答えの根拠になる教科書の用語・定理・方法の名前を 1〜3 個（例：「余因子展開」「転置行列の行列式」「行基本変形」「固有方程式」「内積の性質」）。
  質問の言葉の言い換えではなく、答えるときに使う概念を挙げる（「楽に固有値を出すコツ」なら「余因子展開」「行列式の性質」など）。
- 具体的な数・行列・ベクトルは書かない。1 つは 15 字以内。"""
TERMS_SCHEMA = {"type": "object", "properties": {"terms": {"type": "array", "items": {"type": "string", "maxLength": 20},
                                                           "maxItems": 3}},
                "required": ["terms"], "additionalProperties": False}


def concept_terms(llm, question: str) -> list[str]:
    d = llm.json("concept_terms", TERMS_SYSTEM, f"質問: {question}", schema_name="concept_terms", schema=TERMS_SCHEMA,
                 max_tokens=200, temperature=0.0) or {}
    out = []
    for t in d.get("terms") or []:
        t = re.sub(r"[0-9０-９\[\]()（）=＝]", "", str(t or "")).strip()
        if 2 <= len(t) <= 20 and re.search(r"[ぁ-んァ-ヶ一-龯]", t) and t not in out:  # 記号だけの語（「A,」）は検索語にしない
            out.append(t)
    return out[:3]


def merge(first: list[dict], results: list[dict], extra: list[dict], max_total: int = 9) -> list[dict]:
    """名指しの塊を先頭に、検索結果、概念の名前で見つけた塊の順に、重複なしで並べる。"""
    out, seen = [], set()
    for r in [*first, *results, *extra]:
        k = r.get("uid") or r.get("entity_id")
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out[:max_total]


# ---------------------------------------------------------------------------
# 9. 学生の問題を教科書の例題とみなさない（PoC g1b の i285：数の無い質問に、関係の無い例題B.5 を学生の問題とみなして
#    「結論自体は合っていました」と書いた）
# ---------------------------------------------------------------------------

# 「あなたの判定（楕円）は正しく」（PoC g1h の i285）のように、括弧書きを挟んだ言い方・「正しく」「誤り」も拾う
_JUDGE = re.compile(r"合って(?:い|た)|あって(?:い|た)|正しかった|正解でした|間違って(?:い|た)|間違いでした|誤って(?:い|た)|"
                    r"偶然|たまたま|結論自体は|あなたの(?:答え|結果|判定|計算|考え|結論)(?:[（(][^）)]*[）)])?(?:は|が|も)")


def _labels(text: str) -> set[str]:
    return {f"{m.group(1)}{int(m.group(2).translate(Z2H))}.{int(m.group(3).translate(Z2H))}"
            for m in _NAMED.finditer(text or "") if m.group(1) in ("例題", "問")}


def drop_unfounded(text: str, question: str, *, judge_ok: bool) -> tuple[str, list[str]]:
    """引用の外で、(1) 質問に無い例題・問の番号を挙げる文、(2) judge_ok でないとき、学生の結果を合っている・誤っていると
    言う文を消す。学生の問題が分からないのに、教科書の例題を学生の問題とみなして結論を言った（i285）ため。"""
    asked = _labels(question)
    out_lines, removed = [], []
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if not s or s.startswith(("$$", "[[", ">", "|", "\\")) or _BOLD_HEAD.match(ln):
            out_lines.append(ln)
            continue
        kept = []
        for p in re.split(r"(?<=[。！？])", ln):
            if not p.strip():
                kept.append(p)
                continue
            if (_labels(p) - asked) or (not judge_ok and _JUDGE.search(p)):
                removed.append(p.strip())
                continue
            kept.append(p)
        joined = "".join(kept)
        if joined.strip():
            out_lines.append(joined)
    if not removed:
        return text, []
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip(), removed


# ---------------------------------------------------------------------------
# 10. 塊の見出しの直しと、教科書の式の正誤表（errata）
# ---------------------------------------------------------------------------

_EXAMPLE_ASK = re.compile(r"例を|例で|具体例|例えば|たとえば|やって見せ|やってみせ|計算して見せ|見せて|実際に計算")


def asks_example(question: str) -> bool:
    """質問が数の例・計算を見せてほしいと言っているか（言っていなければ、strict では説明用の計算の例を付けない）。"""
    return bool(_EXAMPLE_ASK.search(question or ""))


def proof_label(uid: str) -> str | None:
    """定理のすぐ後ろの証明の塊の見出し（「定理3.4 の証明」）。証明の本文の先頭に別の定理の番号（「定理3.1と定理3.2 を用いて」）が
    あると、塊の番号の読み取り（units._label）がそれを拾い、PoC g1c の h062 で定理3.4 の証明を「定理3.1」と表示した。"""
    from . import units as UN

    d = UN.data()
    if uid not in d["by"] or d["by"][uid].get("kind") != "証明" or uid in d["parent"]:
        return None
    i = d["order"].index(uid)
    prev = d["order"][i - 1] if i > 0 else None
    if prev and d["by"][prev].get("kind") == "定理":
        lab = d["loc"][prev].get("label")
        return f"{lab} の証明" if lab else "定理の証明"
    return None


MSG_ERRATA = "（教科書の式を訂正して表示しています）"
_MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$", re.S)


def errata_path():
    from pathlib import Path

    p = os.environ.get("TUTOR_ERRATA_FILE")
    return Path(p) if p else Path(__file__).resolve().parents[2] / "data" / "errata.json"


def errata() -> dict[str, list[dict]]:
    """承認済み（status = "approved"）の正誤表だけを、塊ごとに返す。項目は {uid, math_index, latex, orig_sha1, status}。
    教科書の文は持たない：直す式の位置（塊の中で何番目の数式か）と、私たちが書いた訂正後の式、元の式の指紋（sha1）だけ。"""
    import json

    try:
        data = json.loads(errata_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, list[dict]] = {}
    for e in data.get("entries") or []:
        if e.get("status") == "approved" and e.get("uid") and isinstance(e.get("math_index"), int) and e.get("latex"):
            out.setdefault(e["uid"], []).append(e)
    return out


def apply_errata(uid: str, text: str, table: dict | None = None) -> tuple[str, bool]:
    """塊の本文に承認済みの訂正を当てる。元の式の指紋が合わなければ（塊の本文が変わった）当てない。"""
    import hashlib

    table = errata() if table is None else table
    ents = table.get(uid) or []
    if not ents:
        return text, False
    segs = list(_MATH.finditer(text or ""))
    changed = False
    for e in sorted(ents, key=lambda x: -x["math_index"]):  # 後ろから置きかえる（前の位置がずれない）
        k = e["math_index"]
        if not 0 <= k < len(segs):
            continue
        m = segs[k]
        if e.get("orig_sha1") and hashlib.sha1(m.group(0).encode("utf-8")).hexdigest() != e["orig_sha1"]:
            continue
        text = text[:m.start()] + e["latex"] + text[m.end():]
        changed = True
    return text, changed


def prepare(results: list[dict]) -> list[dict]:
    """strict の抜粋：証明の見出しを直し、承認済みの訂正を当てる（判定・説明を書く呼び出し・引用のすべてが同じ本文を見る）。"""
    if not results or results[0].get("source") != "units_v2":
        return results
    table = errata()
    out = []
    for r in results:
        uid = r.get("uid")
        r2 = dict(r)
        try:
            lab = proof_label(uid)
        except Exception:  # noqa: BLE001
            lab = None
        if lab:
            r2["label"] = lab
        if uid in table:
            r2["content"], fixed = apply_errata(uid, r2.get("content") or "", table)
            if fixed:
                r2["errata"] = True
        out.append(r2)
    return out


# ---------------------------------------------------------------------------
# 11. すべての文に根拠（cite_all）：根拠の無い文を消し、根拠から言えるかを確かめる
# ---------------------------------------------------------------------------

# 根拠なしで残してよい、つなぎの言葉だけの文：数式・記号・数・英字が無く、主張の言葉（条件・否定・言い切り）も無い短い文
_MATHY = re.compile(r"[$=≠<>≦≧≤≥+＋−\-×÷^|｜√∑]|[A-Za-z0-9０-９]|\\")
_CLAIMY = re.compile(r"なら|れば|たら|必ず|常に|いつも|限り|ない|無い|無く|ません|でき|成り立|等し|一致|正則|独立|従属|"
                     r"になる|となる|になり|となり|意味し|表し|決ま|わか|分か|言え|示し|同じ|違い|異な|ため|から[、。]|ので")
_DISPLAY = re.compile(r"^\s*\$\$")


def connective(sent: str) -> bool:
    s = _TAG.sub("", sent or "").strip()
    return bool(s) and len(s) <= 40 and not _MATHY.search(s) and not _CLAIMY.search(s)


def _tag_refs(sent: str) -> tuple[list[int], bool]:
    tags = list(_TAG.finditer(sent))
    refs = [int(n.translate(Z2H)) for t in tags for n in re.findall(r"[0-9０-９]+", t.group(1))]
    return refs, any("計算" in t.group(1) for t in tags)


def cite_filter(text: str, results: list[dict], has_calc: bool, *, keep_first: bool = False) -> tuple[str, dict]:
    """根拠の印（〔根拠: 抜粋n〕・〔根拠: 計算〕）の無い文を消す（つなぎの言葉だけの文と、はい・いいえの判定に合わせた最初の文は残す）。
    印は残す（あとの確かめ entail が使う）。別行の数式は、直前の文が残ったときだけ残す。"""
    info: dict = {"dropped": [], "kept": 0}
    out_lines: list[str] = []
    prev_kept = True
    first_done = False
    n_res = len(results or [])
    for ln in _BRIDGE_LINE.sub("", text or "").split("\n"):
        s = ln.strip()
        if not s:
            out_lines.append(ln)
            continue
        if s.startswith(("[[", ">")) or _BOLD_HEAD.match(ln):
            out_lines.append(ln)
            continue
        if _DISPLAY.match(ln):
            if prev_kept:
                out_lines.append(ln)
            else:
                info["dropped"].append(s[:80])
            continue
        ln2 = re.sub(r"([。！？])\s*(" + _TAG.pattern + r")", r"\2\1", ln)
        kept = []
        for p in re.split(r"(?<=[。！？])", ln2):
            if not p.strip():
                kept.append(p)
                continue
            is_first = not first_done
            first_done = True
            refs, calc = _tag_refs(p)
            ok_refs = [n for n in refs if 1 <= n <= n_res]
            if (refs and ok_refs) or (calc and has_calc and not (refs and not ok_refs)):
                kept.append(p)
                info["kept"] += 1
                prev_kept = True
            elif not refs and not calc and (connective(p) or (keep_first and is_first)):
                kept.append(p)
                prev_kept = True
            else:
                info["dropped"].append(p.strip())
                prev_kept = False
        joined = "".join(kept)
        if joined.strip():
            m = re.match(r"^(\s*(?:[-*・]|\d+[.．)]|[①-⑳])\s*)", ln)  # 箇条書きの印だけ残った行は出さない
            if not (m and not joined.strip()[len(m.group(1).strip()):].strip()):
                out_lines.append(joined)
    res = re.sub(r"\n{3,}", "\n\n", "\n".join(out_lines)).strip()
    return res, info


ENTAIL_SYSTEM = """あなたは、チューターの回答の文が、その文に付いた根拠（教科書の抜粋・システムの計算結果）だけから言えるかを確かめる係です。
各文について次を書きます。
- type：定理の適用／式変形／計算結果／一般化／その他（「〜なら〜」「必ず」「常に」「〜でなければ」は一般化か定理の適用）。
- premise：文の前提 P（「〜なら」「〜のとき」の部分。無ければ空）。conclusion：文の結論 Q。
- where：前提のある文（P ⇒ Q）では、根拠の抜粋・計算のどこが「P が成り立つのに Q が成り立たない場合」を排除しているかを、
  根拠の短い引用で書く。そういう箇所が無ければ空。定理の逆（Q ⇒ P）・裏（¬P ⇒ ¬Q）は、定理そのものの根拠にならない。
- ask：その文が答えている問いの番号（問いの一覧があるとき。無ければ 0）。
- depends_on：その文が前提にしている、ほかの文の id の一覧（前の文の結論を使っていれば、その文）。
- conic：2 次曲線の分類（楕円・双曲線・放物線・1 点・空集合・交わる 2 直線・退化しない）を、固有値 λ1, λ2 と k = |Ã|/|A| の符号の
  条件から言う文のときだけ書く（それ以外は null）。{"conds": [...], "kind": "..."}。
  conds は次から（文の前提と、根拠の前提（|A| ≠ 0 なら lam_nonzero）をすべて）：lam_same, lam_opposite, lam_zero, lam_nonzero,
  k_zero, k_nonzero, k_pos, k_neg, k_same_as_lam, k_opposite_lam。
  kind は次から 1 つ：ellipse, hyperbola, parabola_or_lines, point, empty, two_lines, nondegenerate（楕円か双曲線）, has_points（図形がある）。
- verdict：entailed（根拠だけからそのまま言える）／not_entailed（根拠と食い違う・根拠に無い内容を足す・根拠より広く言う）／unsure。
  一般化・条件の言い切りは、根拠に同じ条件で書かれているときだけ entailed。あなたの一般知識で正しくても、根拠に無ければ not_entailed。
最後に JSON {"checks": [{"id": "S1", "type": "...", "premise": "...", "conclusion": "...", "where": "...", "ask": 1,
"depends_on": [], "conic": null, "verdict": "..."}]} を書く（すべての文について）。"""


def _sentences_with_tags(text: str) -> list[str]:
    out = []
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if not s or s.startswith(("[[", ">", "$$")):
            continue
        for p in re.split(r"(?<=[。！？])", ln):
            if _TAG.search(p):
                out.append(p.strip())
    return out


_GENERAL = re.compile(r"なら|でなければ|必ず|常に|いつも|限り")

# 2 次曲線の分類の主張をコードで確かめる（Codex の案、PoC g1d の h113：「|Ã|/|A| が 0 でなければ退化しない」は、λ1, λ2, k が
# すべて同じ符号なら実数の点が無い（x² + y² + 1 = 0）ので誤り）。教科書の定理B.1 の形 λ1X² + λ2Y² + k = 0 を、
# calc_tools._kind2(p, q, 右辺) の表（右辺 = −k）で分類する
_CONIC_CONDS = {
    "lam_same": lambda p, q, k: p * q > 0, "lam_opposite": lambda p, q, k: p * q < 0,
    "lam_zero": lambda p, q, k: p * q == 0, "lam_nonzero": lambda p, q, k: p * q != 0,
    "k_zero": lambda p, q, k: k == 0, "k_nonzero": lambda p, q, k: k != 0, "k_pos": lambda p, q, k: k > 0,
    "k_neg": lambda p, q, k: k < 0, "k_same_as_lam": lambda p, q, k: p != 0 and k * p > 0,
    "k_opposite_lam": lambda p, q, k: p != 0 and k * p < 0,
}
_CONIC_KINDS = {"ellipse": {"ellipse"}, "hyperbola": {"hyperbola"}, "parabola_or_lines": {"parabola_or_lines"},
                "point": {"point"}, "empty": {"empty"}, "two_lines": {"two_lines"},
                "nondegenerate": {"ellipse", "hyperbola"},
                "has_points": {"ellipse", "hyperbola", "parabola_or_lines", "point", "two_lines"}}


def _conic_kind(p: int, q: int, k: int) -> str:
    from .calc_tools import _kind2

    s = _kind2(p, q, -k)
    if "1 点" in s:
        return "point"
    if "表す点のない" in s:
        return "empty"
    if "交わる 2 直線" in s:
        return "two_lines"
    if "双曲線" in s:
        return "hyperbola"
    if "放物線" in s:
        return "parabola_or_lines"
    return "ellipse"  # 円・楕円


def conic_check(claim) -> bool | None:
    """{"conds": [...], "kind": "..."} の主張が、符号の表で常に成り立つか（False：成り立たない符号の組がある／None：読めない）。"""
    if not isinstance(claim, dict):
        return None
    conds = [c for c in claim.get("conds") or [] if c in _CONIC_CONDS]
    allowed = _CONIC_KINDS.get(str(claim.get("kind") or ""))
    if allowed is None or len(conds) != len(claim.get("conds") or []):
        return None
    seen = False
    for p in (-1, 0, 1):
        for q in (-1, 0, 1):
            for k in (-1, 0, 1):
                if p == 0 and q == 0:
                    continue  # 2 次の項が無い（2 次曲線でない）
                if all(_CONIC_CONDS[c](p, q, k) for c in conds):
                    seen = True
                    if _conic_kind(p, q, k) not in allowed:
                        return False
    return True if seen else None


def entail(llm, question: str, results: list[dict], facts: str, text: str, *, effort: str = "low",
           asks: list[str] | None = None) -> tuple[str, dict]:
    """根拠の印のある文を、根拠から言えるかを 1 回の考える呼び出しでまとめて確かめる。消すのは：not_entailed・unsure・返事の無い文、
    前提のある文（定理の適用・一般化）で「P なのに Q でない場合」を排除する根拠の箇所（where）が無い文、2 次曲線の分類の主張で
    符号の表と食い違う文、消した文を前提にしている文。消したあとに中身の無くなった問いを info["empty_asks"] に返す。
    呼び出しが失敗したときは、一般化・条件の言い切りの文だけを消す（全部を消すと回答が無くなる）。"""
    from . import thinkcall as TC

    sents = _sentences_with_tags(text)
    info: dict = {"n": len(sents), "dropped": [], "failed": False, "empty_asks": []}
    if not sents:
        return text, info
    cited = sorted({n for s in sents for n in _tag_refs(s)[0] if 1 <= n <= len(results or [])})
    ex = "\n\n".join(f"抜粋{n}:\n{(results[n - 1].get('content') or '')[:1500]}" for n in cited) or "（なし）"
    lst = "\n".join(f"S{i + 1}: {s}" for i, s in enumerate(sents))
    ask_txt = ("\n\n問いの一覧:\n" + "\n".join(f"{i + 1}. {a}" for i, a in enumerate(asks))) if asks else ""
    user = (f"学生の質問: {question}{ask_txt}\n\n根拠の抜粋:\n{ex}\n\nシステムの計算結果:\n{facts.strip() or '（なし）'}\n\n"
            f"確かめる文（文末の〔根拠: …〕がその文の根拠）:\n{lst}")
    try:
        data = TC.json_obj(llm, "entail_check", ENTAIL_SYSTEM, user, effort=effort, max_tokens=8000, temperature=0.0)
    except Exception as exc:  # noqa: BLE001 - 呼び出し側で LLM の停止は扱う
        from llm_errors import LLMDownAbort, is_llm_unavailable

        if isinstance(exc, LLMDownAbort) or is_llm_unavailable(exc):
            raise
        data = None
    rows: dict[str, dict] = {}
    if isinstance(data, dict):
        for c in data.get("checks") or []:
            if isinstance(c, dict) and c.get("id"):
                rows[str(c["id"]).strip()] = c
    else:
        info["failed"] = True
    drop: dict[str, str] = {}
    for i, s in enumerate(sents):
        sid = f"S{i + 1}"
        if info["failed"]:
            if _GENERAL.search(_TAG.sub("", s)):
                drop[sid] = "failed_general"
            continue
        c = rows.get(sid)
        if c is None:
            drop[sid] = "missing"
            continue
        v = str(c.get("verdict") or "").strip()
        # 含意・一般化の文：言葉（なら・必ず・常に…）があるか、前提のある定理の適用・一般化
        implication = bool(_GENERAL.search(_TAG.sub("", s))) or (
            bool(str(c.get("premise") or "").strip()) and str(c.get("type") or "") in ("定理の適用", "一般化"))
        if v != "entailed":
            drop[sid] = v or "missing"
        elif implication and not str(c.get("where") or "").strip():
            drop[sid] = "no_where"  # P ⇒ Q を支える根拠の箇所が挙がらない
        elif conic_check(c.get("conic")) is False:
            drop[sid] = "conic_table"
    # 消した文を前提にしている文も消す（何度か回して、前提の連鎖をたどる）
    changed = True
    while changed and not info["failed"]:
        changed = False
        for i in range(len(sents)):
            sid = f"S{i + 1}"
            if sid in drop:
                continue
            deps = [str(d).strip() for d in (rows.get(sid) or {}).get("depends_on") or []]
            if any(d in drop for d in deps):
                drop[sid] = "depends_on_dropped"
                changed = True
    for i, s in enumerate(sents):
        sid = f"S{i + 1}"
        if sid in drop:
            row = rows.get(sid) or {}
            info["dropped"].append({"sentence": s, "verdict": drop[sid], "type": row.get("type"), "where": row.get("where")})
            text = text.replace(s, "", 1)
    if asks and not info["failed"]:
        left = {int(r.get("ask") or 0) for sid, r in rows.items() if sid not in drop and str(r.get("ask") or "0").isdigit()}
        had = {int(r.get("ask") or 0) for r in rows.values() if str(r.get("ask") or "0").isdigit()}
        info["empty_asks"] = [asks[a - 1] for a in sorted(had - left) if 1 <= a <= len(asks)]
    text = re.sub(r"(?m)^[ \t]*$\n(?=[ \t]*$)", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip(), info


def finalize_tags(text: str, results: list[dict], quotes: dict | None = None, max_quotes: int = 2) -> str:
    """残った根拠の印を、短い出典の表示（「（定理3.4）」「（下の計算）」）にする。根拠の抜粋が本文で引用されていなければ、
    その原文の引用の印を最後に足す（根拠の文が学生に見えるように。2 つまで）。"""
    from . import cite

    ok = set(quotable(results))
    quoted_uids = set()
    for m in re.finditer(r"\[\[\s*(?:quote|引用)\s*[:：]\s*([0-9０-９]+)", text or ""):
        quoted_uids.add(int(m.group(1).translate(Z2H)))
    quoted_uids |= {quotes[q]["n"] for q in used(text, quotes)} if quotes else set()  # 登録済みの印（[[quote:qa]]）
    need: list[int] = []

    def label(t: re.Match) -> str:
        ns = [int(n.translate(Z2H)) for n in re.findall(r"[0-9０-９]+", t.group(1))]
        if not ns:
            return "（下の計算）"
        names = []
        for n in ns:
            if not 1 <= n <= len(results or []):
                continue
            loc = cite.locate(results[n - 1])
            names.append(loc.get("label") or cite.place(loc, with_label=False) or "教科書")
            if n in ok and n not in quoted_uids and n not in need:
                need.append(n)
        return "（" + "、".join(dict.fromkeys(names)) + "）" if names else ""

    out = _TAG.sub(label, text or "")
    extra = "\n\n".join(f"[[quote:{n}]]" for n in need[:max_quotes])
    return (out.rstrip() + ("\n\n" + extra if extra else "")).strip()


MSG_EMPTY_ASK = "「{ask}」には、教科書と計算から確かめられた説明が残らなかったので、答えていません。"


def compact(results: list[dict]) -> list[dict]:
    """書き直し（もっと詳しく・短く）の確かめに使う抜粋（会話の状態に残すので、本文は 1,500 字まで）。"""
    keys = ("uid", "entity_id", "type", "section", "sec_no", "sec_title", "sub", "label", "source", "errata")
    return [{**{k: r.get(k) for k in keys if k in r}, "content": (r.get("content") or "")[:1500]} for r in results or []]


# ---------------------------------------------------------------------------
# 12. 計算の道具の入力の確かめで捨てられる計算を、質問の式からコードで作る（PoC g1e の i062・i042）
#     分解の計算は「質問に無い式」を入力にしたとして捨てられた（i062：行列の成分を比べた x+1=4、i042：直線の式を並べ替えた式）。
#     質問に書かれた式だけから、コードで式を作って解く・整理する
# ---------------------------------------------------------------------------

def _norm_math(t: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFKC", t or "").replace("−", "-").replace("ー", "-").replace("–", "-")


def _bracket_matrices(t: str) -> list[str]:
    out, i = [], 0
    while True:
        i = t.find("[[", i)
        if i < 0:
            return out
        depth, j = 0, i
        while j < len(t):
            depth += {"[": 1, "]": -1}.get(t[j], 0)
            j += 1
            if depth == 0:
                break
        out.append(t[i:j])
        i = j


def _parse_matrix(src: str):
    import sympy as sp

    rows = re.findall(r"\[([^\[\]]*)\]", src[1:-1])
    M = [[sp.sympify(c.strip(), convert_xor=True) for c in r.split(",")] for r in rows]
    if not M or any(len(r) != len(M[0]) for r in M):
        raise ValueError("shape")
    return sp.Matrix(M)


def matrix_equality(question: str):
    """「[[x+1,2],[3,y]] と [[4,2],[3,−1]] が等しいなら x と y は？」：成分ごとの式を作って sympy で解く。ただ 1 組の解のときだけ。"""
    import sympy as sp

    from .calc_tools import Tool, _step

    t = _norm_math(question)
    if not re.search(r"等し|一致|=", t):
        return None
    mats = []
    for s in _bracket_matrices(t):
        try:
            mats.append(_parse_matrix(s))
        except Exception:  # noqa: BLE001
            continue
    if len(mats) != 2 or mats[0].shape != mats[1].shape:
        return None
    A, B = mats
    syms = sorted((A.free_symbols | B.free_symbols), key=str)
    if not syms:
        return None
    eqs = [sp.Eq(a, b) for a, b in zip(A, B) if sp.simplify(a - b) != 0]
    if any(e is sp.false for e in eqs):
        return None
    eqs = [e for e in eqs if e is not sp.true]
    sol = sp.solve(eqs, syms, dict=True)
    if len(sol) != 1 or set(sol[0]) != set(syms):
        return None
    s0 = sol[0]
    if (A.subs(s0) - B.subs(s0)) != sp.zeros(*A.shape):
        return None
    ans = ",\\ ".join(f"{sp.latex(v)} = {sp.latex(s0[v])}" for v in syms)
    steps = [_step("対応する成分どうしが等しいという式を作る", [f"{_plain(e.lhs)} = {_plain(e.rhs)}" for e in eqs]),
             _step("式を解く", [f"{_plain(v)} = {_plain(s0[v])}" for v in syms])]
    return Tool(answer=f"$${ans}$$ です。", method="2 つの行列の対応する成分がすべて等しいという式を作り、それを解きます。",
                steps=steps, check="求めた値を代入すると、2 つの行列の成分がすべて一致する", ok=True,
                echo=f"{sp.latex(A)} = {sp.latex(B)}")


_CHAIN = re.compile(r"([0-9xyz+\-*/().\s]+)=([0-9xyz+\-*/().\s]+)=([0-9xyz+\-*/().\s]+)")


def _plain(e) -> str:
    """手順の欄の式（文字の表示。LaTeX ではない）：2*y → 2y、x**2 → x^2。"""
    return re.sub(r"(\d)\*([a-z])", r"\1\2", str(e).replace("**", "^"))


def _plane_text(expr) -> str:
    import sympy as sp

    x, y, z = sp.symbols("x y z")
    num = sp.expand(sp.numer(sp.together(expr)))
    poly = sp.Poly(num, x, y, z)
    coeffs = [c for c in poly.coeffs()]
    g = sp.gcd_list([sp.Integer(c) for c in coeffs]) if all(c.is_integer for c in coeffs) else 1
    num = sp.expand(num / g) if g not in (0, 1) else num
    lead = sp.Poly(num, x, y, z).coeffs()[0]
    if lead < 0:
        num = -num
    return f"{sp.latex(num)} = 0", num


def line_to_planes(question: str):
    """直線の式 (x−1)/2 = (y+3)/1 = z/(−1) を、「左 = 中」「中 = 右」の 2 つの平面の式に整理する（分母を払って ax+by+cz+d = 0）。"""
    import sympy as sp

    from .calc_tools import Tool, _step

    t = _norm_math(question)
    m = _CHAIN.search(t)
    if not m:
        return None
    x, y, z = sp.symbols("x y z")
    try:
        P = [sp.sympify(p.strip()) for p in m.groups()]
    except Exception:  # noqa: BLE001
        return None
    if [p.free_symbols for p in P] != [{x}, {y}, {z}] or any(sp.degree(p, v) != 1 for p, v in zip(P, (x, y, z))):
        return None
    (t1, e1), (t2, e2) = _plane_text(P[0] - P[1]), _plane_text(P[1] - P[2])
    src = [re.sub(r"\s+", "", g) for g in m.groups()]
    # 検算：直線上の 2 点（共通の値 s = 0, 1）が両方の平面の式を満たす
    ok = True
    for sv in (0, 1):
        pt = {v: sp.solve(sp.Eq(p, sv), v)[0] for p, v in zip(P, (x, y, z))}
        ok = ok and e1.subs(pt) == 0 and e2.subs(pt) == 0
    if not ok:
        return None
    steps = [_step("左 = 中 を取り出して分母を払う", [f"{src[0]} = {src[1]}", f"{_plain(e1)} = 0"]),
             _step("中 = 右 を取り出して分母を払う", [f"{src[1]} = {src[2]}", f"{_plain(e2)} = 0"])]
    return Tool(answer=f"2 つの平面は $${t1},\\quad {t2}$$ です。",
                method="直線の式の「左 = 中」と「中 = 右」をそれぞれ取り出し、分母を払って整理します。",
                steps=steps, check="直線上の 2 点が、どちらの平面の式も満たす", ok=True,
                echo=" = ".join(sp.latex(p) for p in P))


# 学生が名指しするやり方と、計算の手順に出てくる言葉（やり方が守られたかを手順の文で確かめる）
_METHODS = [(r"平方完成", ("平方完成",)), (r"サラス", ("サラス",)), (r"余因子|展開", ("展開",)),
            (r"掃き出", ("掃き出", "行基本変形")), (r"くくり出", ("くくり",)), (r"クラメル", ("クラメル",))]
_ROWNO = re.compile(r"([1-9１-９])\s*(行|列)目")


def _tool_text(t) -> str:
    return "\n".join([t.answer, t.method, t.why] + [st.get("label") or "" for st in t.steps]
                     + [o for st in t.steps for o in st.get("ops") or []])


def honours(tool, ask: str) -> bool | None:
    """問いが名指ししたやり方（展開・平方完成・1 行目 …）が、計算の手順に出ているか（名指しが無ければ None）。"""
    named = [kw for rx, kw in _METHODS if re.search(rx, ask or "")]
    rows = [f"{int(m.group(1).translate(Z2H))}{m.group(2)}目" for m in _ROWNO.finditer(ask or "")]
    if not named and not rows:
        return None
    txt = _tool_text(tool)
    return all(any(k in txt for k in kws) for kws in named) and all(r in txt for r in rows)


MSG_OTHER_METHOD = "（この計算は、質問で指定されたやり方とは別の方法で求めています。）"


def method_calc(question: str, plan: dict, ask: str):
    """問いがやり方を名指ししたのに、分解の計算が「聞かれた量ではない」と捨てられた（h055：1 行目で展開する手順）か、
    別のやり方の計算になった（h112：平方完成を聞かれて対角化）とき、そのやり方で計算し直す。やり方が手順に出なければ、
    別の方法で求めたと書き添える。入力は分解の計算のもの（質問の数の確かめは通す）。"""
    from . import calc_tools as CTL

    if not any(re.search(rx, ask or "") for rx, _ in _METHODS) and not _ROWNO.search(ask or ""):
        return None  # やり方の名指しが無い
    cands = []
    for c in list(plan.get("calcs") or []) + [r for r in plan.get("rejected") or [] if "not_the_asked" in str(r.get("why"))]:
        c = {k: v for k, v in c.items() if k not in ("why", "result")}
        if c.get("tool") == "conic_equation" and re.search(r"平方完成", ask):
            cands.append({**c, "args": {**(c.get("args") or {}), "what": "classify"}})
        elif c.get("tool") == "matrix_op" and (c.get("args") or {}).get("method"):
            cands.append(c)
    for c in cands:
        if CTL.numbers_from_question(c.get("args") or {}, question) or CTL.check_inputs(c, question):
            continue
        try:
            tool = CTL.run(CTL.with_names(c, question))
        except Exception:  # noqa: BLE001
            continue
        if not tool.ok:
            continue
        if honours(tool, ask) is False:
            tool.method = (tool.method + MSG_OTHER_METHOD).strip()
        return tool
    return None


def code_calcs(question: str, plan: dict | None) -> list[tuple[int, object]]:
    """答えていない計算の問いに、質問の式だけからコードで作れる計算 [(問いの番号, Tool)]。"""
    asks = (plan or {}).get("asks") or []
    out = []
    for i in list((plan or {}).get("uncovered") or []):
        if not 0 <= i < len(asks) or asks[i].get("kind") != "compute":
            continue
        a = asks[i].get("text", "")
        tool = method_calc(question, plan, a)
        if tool is None and re.search(r"平面", a + question):
            tool = line_to_planes(question)
        if tool is None:
            tool = matrix_equality(question)
        if tool is not None and tool not in [t for _, t in out]:
            out.append((i, tool))
    return out



# ---------------------------------------------------------------------------
# 13. 一般化の文だけを確かめる（check_general、cite_all の軽い版）
# ---------------------------------------------------------------------------

# 「〜場合は」「〜ときは」も条件の言い切り（PoC g1g の i215「揃う場合は、すべての行を1行目に足し合わせます」）。
# 「場合、」「とき、」「すれば」「すると」は数えると多すぎる（g1g の 234 文で 11 → 19・32 文。「この場合、」は条件ではない）ので入れない
_GENERAL_WIDE = re.compile(r"なら|ならば|必ず|常に|いつでも|いつも|でなければ|とは限ら|限り|すべての|どんな|任意の|かならず|場合は|ときは")

GENERAL_SYSTEM = """あなたは、チューターの回答のうち「一般化・条件の言い切り」の文が、教科書の抜粋とシステムの計算結果から言えるかを確かめる係です。
回答のすべての文に id（S1, S2, …）を付けて渡します。各文について次を書きます。
- type：定理の適用／式変形／計算結果／一般化／その他（「〜なら〜」「必ず」「常に」「〜でなければ」「〜とは限らない」は一般化か定理の適用）。
- premise：前提 P（無ければ空）。where：前提のある文（P ⇒ Q）では、抜粋・計算のどこが「P なのに Q でない場合」を排除しているかを短い引用で。
  無ければ空。定理の逆・裏は定理そのものの根拠にならない。
- depends_on：その文が前提にしている、ほかの文の id の一覧。ask：答えている問いの番号（無ければ 0）。
- conic：2 次曲線の分類を λ1, λ2, k = |Ã|/|A| の符号の条件から言う文のときだけ {"conds": [...], "kind": "..."}（それ以外は null）。
  conds：lam_same, lam_opposite, lam_zero, lam_nonzero, k_zero, k_nonzero, k_pos, k_neg, k_same_as_lam, k_opposite_lam（根拠の前提 |A| ≠ 0 なら lam_nonzero も）。
  kind：ellipse, hyperbola, parabola_or_lines, point, empty, two_lines, nondegenerate, has_points。
- verdict：一般化・定理の適用の文だけ判定する。entailed（抜粋・計算に同じ条件で書かれている、またはそこから必ず言える）／not_entailed／unsure。
  あなたの一般知識で正しくても、抜粋・計算から言えなければ not_entailed。ほかの種類の文は "skip"。
最後に JSON {"checks": [{"id": "S1", "type": "...", "premise": "...", "where": "...", "depends_on": [], "ask": 0, "conic": null,
"verdict": "..."}]} を書く（すべての文について）。"""


def _plain_sentences(text: str) -> list[str]:
    out = []
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if not s or s.startswith(("[[", ">", "$$", "|")) or _BOLD_HEAD.match(ln):
            continue
        for p in re.split(r"(?<=[。！？])", ln):
            if p.strip():
                out.append(p.strip())
    return out


def check_general(llm, question: str, context: str, facts: str, text: str, *, effort: str = "low",
                  asks: list[str] | None = None) -> tuple[str, dict]:
    """一般化・条件の言い切りの文（言葉で見つけたもの、または確かめ役が「一般化」とした文）だけを確かめ、言えない文と、
    それを前提にした文を消す。ほかの文は残す。一般化の言葉のある文が無ければ呼び出さない。"""
    from . import thinkcall as TC

    sents = _plain_sentences(text)
    flagged = {i for i, s in enumerate(sents) if _GENERAL_WIDE.search(s)}
    info: dict = {"n": len(sents), "flagged": len(flagged), "dropped": [], "failed": False, "called": False, "empty_asks": []}
    if not flagged:
        return text, info
    info["called"] = True
    lst = "\n".join(f"S{i + 1}: {s}" for i, s in enumerate(sents))
    ask_txt = ("\n\n問いの一覧:\n" + "\n".join(f"{i + 1}. {a}" for i, a in enumerate(asks))) if asks else ""
    user = (f"学生の質問: {question}{ask_txt}\n\n教科書の抜粋:\n{(context or '（なし）')[:6000]}\n\n"
            f"システムの計算結果:\n{facts.strip() or '（なし）'}\n\n回答の文:\n{lst}")
    try:
        data = TC.json_obj(llm, "check_general", GENERAL_SYSTEM, user, effort=effort, max_tokens=8000, temperature=0.0)
    except Exception as exc:  # noqa: BLE001
        from llm_errors import LLMDownAbort, is_llm_unavailable

        if isinstance(exc, LLMDownAbort) or is_llm_unavailable(exc):
            raise
        data = None
    rows: dict[str, dict] = {}
    if isinstance(data, dict):
        for c in data.get("checks") or []:
            if isinstance(c, dict) and c.get("id"):
                rows[str(c["id"]).strip()] = c
    else:
        info["failed"] = True
    drop: dict[str, str] = {}
    for i, s in enumerate(sents):
        sid = f"S{i + 1}"
        c = rows.get(sid) or {}
        general = i in flagged or str(c.get("type") or "") == "一般化"
        if not general:
            continue
        if info["failed"]:
            drop[sid] = "failed_general"
            continue
        if not c:
            drop[sid] = "missing"
            continue
        v = str(c.get("verdict") or "").strip()
        if v != "entailed":
            drop[sid] = v or "missing"
        elif not str(c.get("where") or "").strip() and (i in flagged or str(c.get("premise") or "").strip()):
            drop[sid] = "no_where"
        elif conic_check(c.get("conic")) is False:
            drop[sid] = "conic_table"
    changed = True
    while changed and not info["failed"]:
        changed = False
        for i in range(len(sents)):
            sid = f"S{i + 1}"
            if sid in drop:
                continue
            deps = [str(d).strip() for d in (rows.get(sid) or {}).get("depends_on") or []]
            if any(d in drop for d in deps):
                drop[sid] = "depends_on_dropped"
                changed = True
    for i, s in enumerate(sents):
        sid = f"S{i + 1}"
        if sid in drop:
            row = rows.get(sid) or {}
            info["dropped"].append({"sentence": s, "verdict": drop[sid], "type": row.get("type"), "where": row.get("where")})
            text = text.replace(s, "", 1)
    if asks and not info["failed"] and drop:
        def _ask(r):
            a = str((r or {}).get("ask") or "0")
            return int(a) if a.isdigit() else 0
        left = {_ask(rows.get(f"S{i + 1}")) for i in range(len(sents)) if f"S{i + 1}" not in drop}
        lost = {_ask(rows.get(sid)) for sid in drop}
        info["empty_asks"] = [asks[a - 1] for a in sorted(lost - left) if 1 <= a <= len(asks)]
    text = re.sub(r"(?m)^[ \t]*$\n(?=[ \t]*$)", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip(), info



# ---------------------------------------------------------------------------
# 14. 行の和・列の和と、足す向き（行を足す・列を足す）の取り違えをコードで反証する（PoC g1g の i215、統合案の 5）
#     すべての行を 1 つの行に足すと、その行の成分は各列の和になる。共通因子が出るのは「列の和が等しい」とき。
# ---------------------------------------------------------------------------

_SUM = re.compile(r"(行|列)(?:（または各?(行|列)）|や(?:各)?(行|列))?の和|(行|列)和")
_OP = re.compile(r"(?:すべての|各|残りの|ほかの|他の|全部の)?(行|列)を[^。、]{0,12}?(?:足|加え)")
_SUM_OP_CACHE: dict = {}


def sum_op_ok(sum_kind: str, op_kind: str) -> bool:
    """「{sum_kind}の和が等しい」行列で「すべての{op_kind}を 1 つ目の{op_kind}に足す」と、その{op_kind}の成分がそろう（共通因子が出る）か。
    sympy で、和がそろった 3 次の行列（乱数）を作って確かめる（反例が 1 つでもあれば False）。"""
    import random

    import sympy as sp

    key = (sum_kind, op_kind)
    if key in _SUM_OP_CACHE:
        return _SUM_OP_CACHE[key]
    rng = random.Random(7)
    ok = True
    for _ in range(5):
        M = sp.Matrix(3, 3, lambda i, j: rng.randint(-4, 4))
        total = 6
        if sum_kind == "行":  # 各行の和を 6 にする（最後の列で合わせる）
            for i in range(3):
                M[i, 2] = total - M[i, 0] - M[i, 1]
        else:  # 各列の和を 6 にする（最後の行で合わせる）
            for j in range(3):
                M[2, j] = total - M[0, j] - M[1, j]
        if op_kind == "行":
            first = [M[0, j] + M[1, j] + M[2, j] for j in range(3)]
        else:
            first = [M[i, 0] + M[i, 1] + M[i, 2] for i in range(3)]
        if len(set(first)) != 1:
            ok = False
            break
    _SUM_OP_CACHE[key] = ok
    return ok


def orientation_check(text: str) -> tuple[str, list[str]]:
    """「〜の和が等しい（そろう）」と「〜を足す」を組にした文を、コードの反例で確かめ、取り違えた「足す」の文を消す。
    和の言葉は、同じ文か直前の 2 文から取る（箇条書きで分かれる：i215）。行・列の両方を足すと書いた文は確かめない。"""
    sents: list[tuple[int, str]] = []
    lines = (text or "").split("\n")
    for li, ln in enumerate(lines):
        s = ln.strip()
        if not s or s.startswith(("[[", ">", "$$", "|")):
            continue
        for p in re.split(r"(?<=[。！？])", ln):
            if p.strip():
                sents.append((li, p.strip()))
    removed: list[str] = []
    recent: list[set] = []
    for li, p in sents:
        kinds = set()
        for m in _SUM.finditer(p):
            kinds |= {g for g in m.groups() if g}
        ops = {m.group(1) for m in _OP.finditer(p)}
        ctx_kinds = kinds or (set().union(*recent[-2:]) if recent else set())
        if len(ops) == 1 and ctx_kinds:
            op = next(iter(ops))
            if any(not sum_op_ok(k, op) for k in ctx_kinds):
                removed.append(p)
        recent.append(kinds)
    for p in removed:
        text = text.replace(p, "", 1)
    if removed:
        text = re.sub(r"(?m)^\s*(?:\d+[.．)]|[①-⑳]|[-*・])\s*$\n?", "", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, removed



# ---------------------------------------------------------------------------
# 15. 判定の制限（strict）：学生の結果についての判定、2 次曲線の分類の考え
# ---------------------------------------------------------------------------

_RESULT = re.compile(r"(?:学生|あなた|自分|私)の(?:答え|結果|判定|計算|結論|考え)|答えは.{0,12}(?:だった|になった)|判定(?:は|が)正し")


def about_result(claim: str) -> bool:
    """判定の主張が、学生の（分からない）問題の結果についてのものか（一般の規則の主張ではなく）。"""
    return bool(_RESULT.search(claim or ""))


CONIC_WORDS = re.compile(r"楕円|双曲線|放物線|2\s*次曲線")
CONIC_SYSTEM = """あなたは、2 次曲線の分類についての主張を、符号の条件の形に書き直す係です。真偽は判定しません。JSON だけを書きます。
教科書の定理B.1 の形 λ1X² + λ2Y² + k = 0（λ1, λ2 は A の固有値、k = |Ã|/|A|）で、主張の前提を conds、結論を kind にします。
conds（主張の前提をすべて）：lam_same, lam_opposite, lam_zero, lam_nonzero, k_zero, k_nonzero, k_pos, k_neg, k_same_as_lam, k_opposite_lam。
kind（結論）：ellipse, hyperbola, parabola_or_lines, point, empty, two_lines, nondegenerate（楕円か双曲線）, has_points。
符号の条件の形に書けない主張なら {"conds": [], "kind": ""}。"""
CONIC_SCHEMA = {"type": "object", "properties": {"conds": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                                                 "kind": {"type": "string"}},
                "required": ["conds", "kind"], "additionalProperties": False}


def conic_claim(llm, claim: str) -> dict | None:
    d = llm.json("conic_claim", CONIC_SYSTEM, f"主張: {claim}", schema_name="conic_claim", schema=CONIC_SCHEMA,
                 max_tokens=200, temperature=0.0)
    if not isinstance(d, dict) or not d.get("kind") or not d.get("conds"):
        return None
    return d



# ---------------------------------------------------------------------------
# 16. 信頼の段（tiers）
# ---------------------------------------------------------------------------

TIER_AI_HEAD = "**AIによる説明（教科書・計算では確かめていません）**"
TIER_REF_HEAD = "**関連する教科書の箇所**"
TIER_CALC_REF_HEAD = "**関連する計算（質問の答えとしては確かめていません）**"
MSG_COMPUTED = "教科書の範囲外ですが、システムが計算で確かめました。"
# 問いと引用の塊の言葉の重なりを見るときに数えない、どこにでも出てくる言葉
_GENERIC = {"行列", "ベクトル", "問題", "質問", "説明", "意味", "理由", "方法", "計算", "場合", "定理", "定義", "教科書", "答え",
            "求め", "数値", "成分", "関係", "違い", "どこ", "なぜ", "とき", "こと", "もの", "ため", "次元",
            # 方程式・性質・公式 などは多くの節の名前に出てきて、当てはまらない塊を通した（hv の i050：平面の切片に直線の方程式）
            "方程式", "性質", "公式", "手順", "条件", "一般", "具体", "形", "式", "値", "解", "求め方", "やり方", "使い方"}
_WORD = re.compile(r"[一-龯々ァ-ヶー]{2,}")


def _terms(q: dict) -> set[str]:
    md = q.get("md") or ""
    terms = {re.sub(r"[（(][^）)]*[）)]", "", t).strip() for t in re.findall(r"\*\*([^*\n]{2,24})\*\*", md)}
    terms |= set(_WORD.findall(q.get("where") or ""))
    return {t for t in terms if len(t) >= 2 and t not in _GENERIC}


def quote_relevant(q: dict, ask_text: str, question: str = "") -> bool:
    """引用を「確かめた答え」の段に置いてよいか。学生が番号（定理3.4）を書いた塊か、要の言葉（太字の語・節の名前。証明なら
    その定理の太字の語も）が問い（分解した問いの文。質問全体ではない）と重なる塊だけ。種類（定義・定理・説明・注・証明）を問わない
    （hv の 60 問：i083 で「b/A と書けない理由」にクラメルの公式の証明、i050 で平面の切片に直線の方程式の定義を答えとして引用した）。"""
    a = _norm_math(ask_text or "")
    lab = re.search(r"(定理|定義|系)\s*\d+\.\d+", q.get("where") or "")
    if lab and re.sub(r"\s", "", lab.group(0)).replace("の証明", "") in re.sub(r"\s", "", _norm_math(question or "") + a):
        return True
    terms = _terms(q)
    if q.get("kind") == "証明":
        terms |= _terms({"md": theorem_text_for(q), "where": ""})
    words = {w for w in _WORD.findall(a) if w not in _GENERIC}
    blob = " ".join(terms)
    return any(t in a for t in terms) or any(w in blob for w in words)


def split_model(text: str, quotes: dict, relevant: set[str], keep_connective: bool = True) -> tuple[list[dict], str, list[str]]:
    """本文を、確かめた段の部品（引用・図・つなぎの言葉だけの文）と、モデルの説明（数学の文・式・見出し）と、参考の引用に分ける。
    順番は本文のまま。keep_connective=False：つなぎの言葉だけの文もモデルの説明に入れる（説明を隠す教科書外の回答。
    つなぐ相手が無く、モデルの説明の一部だけが見えてしまう）。"""
    verified: list[dict] = []
    model: list[str] = []
    reference: list[str] = []
    for ln in (text or "").split("\n"):
        s = ln.strip()
        if not s:
            model.append("")
            continue
        m = _BOUND.fullmatch(s)
        if m:
            if m.group(1) in relevant:
                verified.append({"kind": "quote", "qid": m.group(1)})
            elif m.group(1) in (quotes or {}):
                reference.append(m.group(1))
            continue
        if re.fullmatch(r"\[\[\s*fig\s*:[^\]]*\]\]", s):
            verified.append({"kind": "figure", "md": s})
            continue
        if s.startswith(("$$", ">", "|")) or _BOLD_HEAD.match(ln):
            model.append(ln)
            continue
        rest = []
        for p in re.split(r"(?<=[。！？])", ln):
            if not p.strip():
                continue
            if keep_connective and connective(p):
                verified.append({"kind": "connective", "md": p.strip()})
            else:
                rest.append(p)
        if rest:
            model.append("".join(rest).strip())
    model_md = re.sub(r"\n{3,}", "\n\n", "\n".join(model)).strip()
    # 見出しだけ・番号だけが残った行は出さない
    model_md = re.sub(r"(?m)^\s*(?:\*\*[^*\n]{1,40}\*\*\s*[:：]?|\d+[.．)]|[①-⑳])\s*$\n?(?=\s*(?:\*\*|$))", "", model_md).strip()
    return verified, model_md, reference


def verdict_md(rows: list[dict]) -> str:
    """コードが決めたはい・いいえ（反例・符号の表）。strict の判定は反証だけ（正しい側はコードで言わない）。"""
    out = []
    for r in rows or []:
        if r.get("by") in ("code", "code_table") and r.get("verdict") == "false":
            line = _counter_line(r["claim"], r.get("counter") or {}, (r.get("test") or {}).get("setup"))
            if line:
                out.append(line)
                continue
            why = r.get("reason") or "具体的な例で成り立たない組がある"
            out.append(f"いいえ。「{r['claim']}」は正しくありません（システムが確かめました：{why.rstrip('。')}）。")
    return "\n\n".join(out)


def assemble(verified: list[dict], quotes: dict, *, calc_md: str = "", code_md: str = "", extra_md: str = "",
             model_md: str = "", reference: list[str] | None = None, hide_model: bool = False, note: str = "",
             lead: str = "", reference_notes: dict | None = None) -> tuple[str, list[dict]]:
    """確かめた段 → AIによる説明 → 関連する教科書の箇所 の順の本文と、出どころつきの部品（blocks）。
    hide_model：モデルの説明を本文に入れない（教科書の範囲外。呼び出し側が unverified_explanation で返す）。"""
    blocks: list[dict] = []
    parts: list[str] = []
    if lead:
        parts.append(lead)
        blocks.append({"kind": "system", "md": lead, "verified": True})
    if note:
        parts.append(note)
        blocks.append({"kind": "system", "md": note, "verified": True})
    if code_md:
        parts.append(code_md)
        blocks.append({"kind": "verdict_code", "md": code_md, "verified": True})
    run: list[str] = []
    for v in verified:
        if v["kind"] == "connective":
            run.append(v["md"])
            continue
        if run:
            parts.append("".join(run))
            blocks.append({"kind": "connective", "md": "".join(run), "verified": True})
            run = []
        if v["kind"] == "premise":
            parts.append(v["md"])
            blocks.append({"kind": "premise", "md": v["md"], "verified": True})
            continue
        if v["kind"] == "quote":
            q = quotes[v["qid"]]
            parts.append(f"[[quote:{v['qid']}]]")
            blocks.append({"kind": "quote", "md": quote_md(q), "uid": q.get("uid"), "where": q.get("where"),
                           "errata": bool(q.get("errata")), "verified": True})
        else:
            parts.append(v["md"])
            blocks.append({"kind": "figure", "md": v["md"], "verified": True})
    if run:
        parts.append("".join(run))
        blocks.append({"kind": "connective", "md": "".join(run), "verified": True})
    if calc_md and calc_md.strip():
        parts.append(calc_md.strip())
        blocks.append({"kind": "calc", "md": calc_md.strip(), "verified": True})
    if model_md and not hide_model:
        parts.append(TIER_AI_HEAD + "\n\n" + model_md)
        blocks.append({"kind": "model", "md": model_md, "verified": False})
    if extra_md and extra_md.strip():
        # 問いの答えとして確かめていない計算（説明の根拠として残した計算・対比の例）：正しい計算だが、答えの段には置かない
        parts.append(TIER_CALC_REF_HEAD + "\n\n" + extra_md.strip())
        blocks.append({"kind": "reference_calc", "md": extra_md.strip(), "verified": False})
    refs = [r for r in reference or [] if r in (quotes or {})]
    notes = reference_notes or {}
    if refs:
        body = []
        for r in refs:
            if notes.get(r):
                body.append(f"（この行列には当てはまりません：{notes[r]}）")
            body.append(f"[[quote:{r}]]")
        parts.append(TIER_REF_HEAD + "\n\n" + "\n\n".join(body))
        for r in refs:
            blocks.append({"kind": "reference", "md": quote_md(quotes[r]), "uid": quotes[r].get("uid"), "verified": False,
                           **({"note": notes[r]} if notes.get(r) else {})})
    return "\n\n".join(p for p in parts if p and p.strip()).strip(), blocks


def tier_of(mode: str, verified: list[dict], *, has_code: bool) -> str:
    if mode != "none" and any(v["kind"] == "quote" for v in verified):
        return "textbook"
    if has_code:
        return "computed"
    return "outside" if mode == "none" else "unverified"


# ---------------------------------------------------------------------------
# 17. 引用の前提を、質問の行列でコードが確かめる（tiers。hv の i076：A=[[1,2],[0,1]] の Aⁿ に、
#     「正則行列 P で対角化できるとき」の定理と証明を答えとして引用した。この A は対角化できない）
# ---------------------------------------------------------------------------

# 前提の言い方（教科書の文の「〜とき」「〜ならば」「〜の場合」の前の部分）→ コードで決められる前提の種類
_PREMISES = [
    ("diagonalizable", re.compile(r"対角化(?:でき|可能)[^。]{0,12}?(?:とき|ならば|場合)")),
    ("distinct", re.compile(r"(?:相異なる|異なる)[^。]{0,8}固有値[^。]{0,20}?(?:とき|ならば|場合|をもつ|を持つ)")),
    ("invertible", re.compile(r"正則(?:行列)?(?:である|な|の)?(?:とき|ならば|場合)|\|\s*A\s*\|\s*(?:\\ne|≠|\\neq)\s*0\s*(?:の)?(?:とき|ならば|場合)")),
    ("symmetric", re.compile(r"対称行列[^。]{0,6}?(?:とき|ならば|場合|は)")),
    ("orthogonal", re.compile(r"直交行列[^。]{0,6}?(?:とき|ならば|場合)")),
    ("independent", re.compile(r"1\s*次独立[^。]{0,6}?(?:とき|ならば|場合)")),
    ("square", re.compile(r"正方行列[^。]{0,6}?(?:とき|ならば|場合)")),
]
_CHECK_ASK = {"diagonalizable": re.compile(r"対角化(?:でき|可能)?(?:る|な)?かどうか"),
              "invertible": re.compile(r"正則(?:である|な)?かどうか"),
              "symmetric": re.compile(r"対称(?:行列)?(?:である|な)?かどうか"),
              "orthogonal": re.compile(r"直交行列(?:である|な)?かどうか"),
              "independent": re.compile(r"1\s*次独立(?:である|な)?かどうか"),
              "distinct": re.compile(r"異なる[^。]{0,6}固有値[^。]{0,10}かどうか")}


def premises_of(md: str) -> list[str]:
    out = []
    t = re.sub(r"\*\*|&emsp;|\s+", "", _norm_math(md or ""))  # 太字の印・空白を外して読む（「**対角化**できるとき」）
    for kind, rx in _PREMISES:
        if rx.search(t) and kind not in out:
            out.append(kind)
    return out


def question_matrix(question: str):
    """質問に書かれた行列がちょうど 1 つで、成分がすべて数なら、その sympy の行列（それ以外は None：前提は決めない）。"""
    import sympy as sp

    from calc.parse_text import is_number, scan

    try:
        mats = [m.matrix for m in scan(question).matrices if not m.augmented]
    except Exception:  # noqa: BLE001
        return None
    if len(mats) != 1 or not all(is_number(c) for r in mats[0] for c in r):
        return None
    try:
        return sp.Matrix([[sp.nsimplify(c) for c in r] for r in mats[0]])
    except Exception:  # noqa: BLE001
        return None


def decide_premise(kind: str, M) -> tuple[bool | None, str]:
    """前提が質問の行列で成り立つか（True / False / None：決められない）と、コードの計算の説明の文。"""
    import sympy as sp

    if M is None:
        return None, ""
    sq = M.rows == M.cols
    if kind == "square":
        return sq, ("" if sq else f"この行列は正方行列ではありません（システムが計算：{M.rows}×{M.cols} 行列）。")
    if not sq:
        return None, ""
    if kind == "invertible":
        d = M.det()
        return (d != 0), (f"この行列は正則です（システムが計算：|A| = {sp.sstr(d)}）。" if d != 0
                          else "この行列は正則ではありません（システムが計算：|A| = 0）。")
    if kind == "symmetric":
        ok = M == M.T
        return ok, ("この行列は対称行列です（システムが計算）。" if ok else "この行列は対称行列ではありません（システムが計算：ᵗA ≠ A）。")
    if kind == "orthogonal":
        ok = sp.simplify(M.T * M - sp.eye(M.rows)) == sp.zeros(M.rows)
        return ok, ("この行列は直交行列です（システムが計算）。" if ok else "この行列は直交行列ではありません（システムが計算：ᵗAA ≠ E）。")
    if kind == "independent":
        r = M.rank()
        return (r == M.cols), (f"この行列の列ベクトルは 1 次独立です（システムが計算：階数 {r}）。" if r == M.cols
                               else f"この行列の列ベクトルは 1 次独立ではありません（システムが計算：階数 {r}）。")
    ev = M.eigenvals()
    if any(not sp.sympify(v).is_real for v in ev):
        return None, ""  # 複素数の固有値：教科書の対角化（実数の範囲）で決めない
    if kind == "distinct":
        ok = len(ev) == M.rows
        vals = "、".join(sp.sstr(v) + (f"（{m} 重）" if m > 1 else "") for v, m in ev.items())
        return ok, (f"この行列の固有値は {M.rows} 個の異なる値です（システムが計算：{vals}）。" if ok
                    else f"この行列の固有値は {M.rows} 個の異なる値ではありません（システムが計算：{vals}）。")
    if kind == "diagonalizable":
        for v, m in ev.items():
            g = M.rows - (M - v * sp.eye(M.rows)).rank()
            if g < m:
                return False, (f"この行列は対角化できません（システムが計算：固有値 {sp.sstr(v)} が {m} 重解で、"
                               f"1 次独立な固有ベクトルが {g} 本しかとれません）。")
        return True, "この行列は対角化できます（システムが計算：どの固有値でも、固有空間の次元が重複度と等しい）。"
    return None, ""


def theorem_text_for(q: dict) -> str:
    """引用の前提を読む文。証明の塊なら、その定理（直前の塊）の文（定理の前提が成り立たなければ証明もいっしょに外す）。"""
    from . import units as UN

    if q.get("kind") == "証明" and q.get("uid"):
        try:
            d = UN.data()
            i = d["order"].index(q["uid"])
            prev = d["order"][i - 1] if i > 0 else None
            if prev and d["by"][prev].get("kind") == "定理":
                return d["by"][prev].get("text", "")
        except Exception:  # noqa: BLE001
            pass
    return q.get("md") or ""


def premise_failures(quotes: dict, qids: list[str], M) -> dict[str, str]:
    """確かめた段の引用のうち、前提が質問の行列で成り立たないもの {qid: コードの説明の文}。決められない前提は外さない。"""
    out: dict[str, str] = {}
    for qid in qids:
        for kind in premises_of(theorem_text_for(quotes[qid])):
            ok, why = decide_premise(kind, M)
            if ok is False:
                out[qid] = why
                break
    return out



def premise_asks(model_md: str, M) -> list[str]:
    """AI の説明が「対角化できるかどうかは確かめてください」のように、コードで決められる前提を学生に確かめさせているとき、
    コードの判定の文（確かめた段に置く）。"""
    out = []
    for kind, rx in _CHECK_ASK.items():
        if rx.search(model_md or ""):
            ok, why = decide_premise(kind, M)
            if ok is not None and why and why not in out:
                out.append(why)
    return out
