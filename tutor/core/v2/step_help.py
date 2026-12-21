"""手順の段ごとの「ここが分からない」（2026-12-21）。

手順を見出しと結果だけで並べていて、できない学生には、どこで分からなくなったかを言うことも、次に何を書けばよいかも
分からなかった（2026-12-21 の手元の確認、問 1・問 4）。astra6.3 との相談で、次の順にした：
1. まず「一緒に一手」：その段の最初の小さな段（成分 1 つの式）を、学生に計算させる。値はシステムが持っていて、正誤だけを返す。
2. 「言葉で説明して」：その段だけをモデルが説明する。材料は画面に出ている段の中身だけ（伏せた値・後の段・答えは渡さない）。
   具体的な数を書いたら、その説明は使わず、決まった文に戻す（間違ったことを教えない側に倒す）。

段の中身は、手順を出した回答のときに state["step_view"] に残す（shown：画面に出した形、full：値を伏せる前の形）。
"""
from __future__ import annotations

import re
import unicodedata
from fractions import Fraction

HELP = "step_help:"        # step_help:<段>        その段の「一緒に一手」
NEXT = "step_next:"        # step_next:<段>:<k>    その段の k 番目の小さな段
EXPLAIN = "step_explain:"  # step_explain:<段>     その段を言葉で説明する

# 文全体がこの形のときだけ「ここが分からない」とみる（文の一部に当てると「ここは難しくない」「3 段階の違いが分からない」を
# 拾った：2026-12-21 astra6.3 のレビュー。足りない言い方は、ふつうの質問として答える側に倒す）
_WHERE = r"(?:ここ|この段|この手順|この計算|この式|この成分|(\d+)\s*段目)"
_STUCK = re.compile(
    _WHERE + r"(?:の(?:計算|意味|ところ|やり方))?(?:が|は|も)?(?:よく|全然|ぜんぜん|まったく)?"
    r"(?:(?:分から|わから)(?:ない|なかった|ん)|(?:分かり|わかり)ません|分かんない|わかんない|(?:むずかしい|難しい))"
    r"(?:です)?(?:ね|よ|でした)?"
    r"|(?:もっと)?細かく(?:して|教えて|見せて)?(?:ください)?"
    r"|(?:ここ|この段|この手順|(\d+)\s*段目)を?(?:もっと)?(?:教えて|おしえて)(?:ください)?")  # ボタン「この段を教えて」を打った
_STEP_CHOICE = re.compile(r"step_(help|next|explain):(\d+)(?::(\d+))?")


def record(st: dict, shown: list[dict] | None, full: list[dict] | None = None, echo=None) -> None:
    """手順を出した回答の段の中身を残す（次の「ここが分からない」で使う）。"""
    if not shown:
        return
    # hint：ヒントとして一部だけ見せた手順（答えはまだ見せていない）。説明をモデルに書かせない（見えている段の説明でも
    # 「答えは 0 です」と書けば答えが出る：2026-12-21 astra6.3 の再レビュー）
    st["step_view"] = {"shown": list(shown), "full": list(full or shown), "echo": echo, "hint": full is not None,
                       "gen": int(st.get("turn") or 0)}
    st["step_q"] = None
    st["step_offer"] = None


def explain_label(st: dict) -> str:
    """説明のボタンの名前。ヒントの途中はモデルに文を書かせず数の例だけなので「例で見る」（「言葉で説明して」を押しても
    説明の文が出なかった：2026-12-21 の画面の確認）。"""
    return "例で見る" if (st.get("step_view") or {}).get("hint") else "言葉で説明して"


def box_id(st: dict, i, k) -> str:
    """「やってみよう」の欄の id。手順を出したターンの番号を入れる（AB の手順の step0_0 と、次に出した BA の手順の step0_0 が
    同じ id になり、前の欄の答えを今の欄で採点した：2026-12-21 astra6.3 の再レビュー）。"""
    return f"step{(st.get('step_view') or {}).get('gen', 0)}-{i}_{k}"


def box(st: dict, i, k) -> dict:
    return {"id": box_id(st, i, k), "text_md": "", "answer_format": "number", "title": "やってみよう"}


def open_box_id(st: dict) -> str:
    q = st.get("step_q") or {}
    return box_id(st, q.get("i"), q.get("k")) if q else ""


def stale_response(ctx, buttons=None) -> dict:
    """終わった・前の「やってみよう」の欄への答え。採点せず、今開いている問いがあれば、その式と欄をもう一度出す
    （欄の無い案内で、次に打った数が見えない問いに採点された：再レビュー）。"""
    st = ctx.state
    q = st.get("step_q") or {}
    full = (st.get("step_view") or {}).get("full") or []
    d = None
    if q and q.get("i") is not None and q["i"] < len(full):
        items = _items(full[q["i"]])
        d = items[q["k"]] if q.get("k") is not None and q["k"] < len(items) else None
    ctx.debug["route"] = "step_stale"  # 今開いている問いは消さない（_finish は step_ の経路で残す）
    if not d:
        return ctx.response("answer", "その「やってみよう」はもう終わっています。続けるなら、手順の段の「この段を教えて」を押してください。",
                            options=list(buttons or []))
    return ctx.response("answer", f"その欄は前の「やってみよう」のものなので、採点していません。いまの問いはこちらです：$${d['expr']}$$",
                        check_question=box(st, q["i"], q["k"]),
                        options=[{"id": f"{EXPLAIN}{q['i']}", "label": explain_label(st)}] + list(buttons or []))


def which_answer_response(ctx, buttons=None) -> dict:
    """「やってみよう」の欄が開いているときに、数だけでない答えらしい文が来た：どの問いへの答えか決めず、今の問いと欄を出し直す。"""
    st = ctx.state
    q = st.get("step_q") or {}
    full = (st.get("step_view") or {}).get("full") or []
    d = None
    if q and q.get("i") is not None and q["i"] < len(full):
        items = _items(full[q["i"]])
        d = items[q["k"]] if q.get("k") is not None and q["k"] < len(items) else None
    ctx.debug["route"] = "step_stale"  # 今開いている問いは消さない
    if not d:
        return ctx.response("answer", "どの問いへの答えか分からなかったので、採点していません。", options=list(buttons or []))
    return ctx.response("answer", "どの問いへの答えか分からなかったので、採点していません。"
                        f"いまの「やってみよう」の答えなら、数だけを下の欄に入れてください：$${d['expr']}$$",
                        check_question=box(st, q["i"], q["k"]),
                        options=[{"id": f"{EXPLAIN}{q['i']}", "label": explain_label(st)}] + list(buttons or []))


def stuck_step(st: dict, text: str) -> int | None:
    """「ここが分からない」「2 段目が分からない」「もっと細かく」と打った：どの段のことか（無ければ None）。
    段の番号が無ければ、値を伏せた段があればその最初、無ければ最後の段。"""
    view = st.get("step_view") or {}
    shown = view.get("shown") or []
    t = (text or "").strip()
    t = re.sub(r"\s+", "", re.sub(r"[\s。．.!！?？…]+$", "", unicodedata.normalize("NFKC", t)))
    if not shown or len(t) > 40:
        return None
    m = _STUCK.fullmatch(t)
    if not m:
        return None
    num = m.group(1) or m.group(2)
    if num:
        i = int(num) - 1
        return i if 0 <= i < len(shown) else None
    hidden = [i for i, s in enumerate(shown) if s.get("hidden")]
    return hidden[0] if hidden else len(shown) - 1


# 全角の数字・記号だけを半角に（NFKC は ①→1、²→2 に変えて「①②」を 12、「2²」を 22 と読んだ：2026-12-21 astra6.3）
_HALF = str.maketrans("０１２３４５６７８９＋－．／（）＄−–", "0123456789+-./()$--")
_NUMBER = re.compile(r"([+-]?)(?:\\frac\{(\d+)\}\{(\d+)\}|(\d+(?:\.\d+)?|\.\d+)(?:/([+-]?\d+))?)")


_WRAP_HEAD = re.compile(r"^(?:答えは|こたえは|答え\s*[:：]|値は)\s*")
_WRAP_TAIL = re.compile(r"\s*(?:です|でした|だと思います|だと思う|と思います|かな|かも|だよ|だ|になります|になる)\s*[。．!！?？]*$")


def parse_number(text) -> Fraction | None:
    """数 1 つ（-3、2.5、.5、7/2、4/-2、\\frac{7}{2}、(-3)、$-3$、全角の数字）だけを読む。それ以外（式・文字・行列・数の並び）は None。
    学生の答えと、システムが持つ値の両方をこれで読む（読み方が 2 通りあると「1+7」が正解・「2+5」が誤りになった）。
    文字を消してつなげない（「2\\left(3\\right)」「2$3」を 23 と読んだ：2026-12-21 astra6.3 のレビュー）。外側の括弧・$ だけを外す。"""
    t = str(text or "").translate(_HALF).strip().rstrip("。")
    # 数に添えた言葉（「0です」「答えは 3」「-1 かな」）は外す。チャットで「0です」と打つと数と読めず、
    # 前の確認問題の答えとして採点された（2026-12-21 astra6.3 のレビュー）
    t = _WRAP_HEAD.sub("", t)
    t = _WRAP_TAIL.sub("", t)
    if len(t) > 40:
        return None
    for _ in range(2):
        t = t.strip()
        m = (re.fullmatch(r"\$(.*)\$", t, re.S) or re.fullmatch(r"\\left\((.*)\\right\)", t, re.S)
             or re.fullmatch(r"\((.*)\)", t, re.S))
        if m:
            t = m.group(1)
    t = re.sub(r"^([+-])\s+", r"\1", t.strip())
    t = re.sub(r"(?<=\d)\s*/\s*(?=[+-]?\d)", "/", t)
    m = _NUMBER.fullmatch(t)
    if not m:
        return None
    sign, fn, fd, num, den = m.groups()
    try:
        v = Fraction(int(fn), int(fd)) if fn is not None else Fraction(num) / Fraction(int(den) if den is not None else 1)
    except (ValueError, ZeroDivisionError):
        return None
    return -v if sign == "-" else v


def _items(full: dict) -> list[dict]:
    """その段で学生にやらせられる小さな計算（式と、数 1 つの値）。行の操作は成分 1 つずつ（cells）。"""
    out = []
    for d in full.get("detail") or []:
        if d.get("cells"):
            for c in d["cells"]:
                if c.get("expr") and parse_number(c.get("value")) is not None:
                    out.append({"text": f"{d.get('text', '')}。そのうち {c['col']} 列目の成分", "expr": c["expr"], "value": c["value"]})
        elif d.get("expr") and parse_number(d.get("value")) is not None:
            out.append({"text": d.get("text", ""), "expr": d["expr"], "value": d["value"]})
    return out


def _expr_count(full: dict) -> int:
    """その段の小さな計算の数（cells があれば成分ごと）。"""
    return sum(len([c for c in d["cells"] if c.get("expr")]) if d.get("cells") else (1 if d.get("expr") else 0)
               for d in full.get("detail") or [])


def _tries(full: dict) -> list[int]:
    return list(range(len(_items(full))))


def _ordinal(i: int) -> str:
    return f"{i + 1} 段目"


def help_response(ctx, i: int, k: int | None = None, buttons=None) -> dict:
    """その段の「一緒に一手」。やらせられる小さな段が無ければ、言葉の説明にする。"""
    st = ctx.state
    view = st.get("step_view") or {}
    shown, full = view.get("shown") or [], view.get("full") or []
    ctx.debug["route"] = "step_help"
    if not (0 <= i < len(shown)) or i >= len(full):
        return ctx.short("どの段のことか分かりませんでした。「2 段目を教えて」のように、段の番号を書いて送ってください。")
    ks = [x for x in _tries(full[i]) if k is None or x >= k]
    if not ks:
        return explain_response(ctx, i, buttons=buttons)
    k = ks[0]
    d = _items(full[i])[k]
    total = len(_tries(full[i]))
    pos = k + 1
    head = f"**{_ordinal(i)}「{shown[i].get('label', '')}」を、1 つずつやってみましょう**" + (f"（{pos}/{total}）" if total > 1 else "")
    body = f"{head}\n\n{d.get('text', '')}\n\n$${d['expr']}$$\n\nこの式を計算すると、いくつになりますか？下の欄に数を入れてください。"
    st["step_q"] = {"i": i, "k": k, "value": str(parse_number(d["value"])), "attempts": 0}
    st["step_offer"] = None
    ctx.debug["step_help"] = {"step": i, "detail": k}
    cq = box(st, i, k)
    opts = [{"id": f"{EXPLAIN}{i}", "label": explain_label(st)}] + list(buttons or [])
    return ctx.response("answer", body, check_question=cq, options=opts)


def choice_response(ctx, choice: str, buttons=None) -> dict | None:
    """手順の段のボタン（step_help:<段>、step_next:<段>:<k>、step_explain:<段>）。それ以外は None。
    step_next は、直前の「正解です」で出した (段, k) だけを受ける（古いボタン・作った番号で先の段の値を引き出させない）。"""
    if not choice.startswith((HELP, NEXT, EXPLAIN)):
        return None
    m = _STEP_CHOICE.fullmatch(choice)
    if m:
        kind, i, k = m.group(1), int(m.group(2)), m.group(3)
        if kind == "explain" and k is None:
            return explain_response(ctx, i, buttons=buttons)
        if kind == "help" and k is None:
            return help_response(ctx, i, buttons=buttons)
        if kind == "next" and k is not None and ctx.state.get("step_offer") == [i, int(k)]:
            return help_response(ctx, i, int(k), buttons=buttons)
    ctx.debug["route"] = "step_help"
    return ctx.short("どの段のことか分かりませんでした。「2 段目を教えて」のように、段の番号を書いて送ってください。")


def grade_response(ctx, text: str, buttons=None) -> dict:
    """「一緒に一手」の答え：正誤と、違うときの手がかりだけ（値は言わない）。"""
    st = ctx.state
    q = st.get("step_q") or {}
    view = st.get("step_view") or {}
    i, k = q.get("i"), q.get("k")
    ctx.debug["route"] = "step_help_answer"
    gold, got = parse_number(q.get("value")), parse_number(text)
    correct = None if gold is None or got is None else got == gold
    ctx.debug["step_help"] = {"step": i, "detail": k, "correct": correct}
    full = (view.get("full") or [])[i] if i is not None and i < len(view.get("full") or []) else {}
    opts = list(buttons or [])
    if correct is None:
        return ctx.response("answer", "答えを読み取れませんでした。計算した結果の数を 1 つ入れてください（例：-3、5/2）。",
                            check_question=box(st, i, k),
                            options=[{"id": f"{EXPLAIN}{i}", "label": explain_label(st)}] + opts)
    q["attempts"] = int(q.get("attempts") or 0) + 1
    if correct:
        st["step_q"] = None
        rest = [x for x in _tries(full) if x > k]
        d = _items(full)[k]
        body = f"**正解です。** $${d['expr']} = {d['value']}$$"
        if rest:
            body += "\n\n同じやり方で、次の 1 つもやってみますか？"
            opts = [{"id": f"{NEXT}{i}:{rest[0]}", "label": "次の 1 つもやる"}] + opts
            st["step_offer"] = [i, rest[0]]
        elif len(_items(full)) < _expr_count(full):
            # √ や文字を含む値は数 1 つで答えられないので、やらせていない。「全部です」とは言わない（astra6.3 のレビュー）
            body += "\n\n数 1 つで答えられる計算は、これで終わりです。残りの計算は、手順の式を見ながら自分で進めてみてください。"
        else:
            body += "\n\nこの段の計算は、これで全部です。"
        return ctx.response("answer", body, options=opts)
    # 「惜しい」は符号だけ違うときだけ（9 に 5 と答えても「惜しいです」と出ていた：2026-12-21 の画面の確認）
    # 掛け算の順序の注意は、式に掛け算と足し算・引き算の両方があるときだけ（「1 - 1」にも「掛け算を先に」と言っていた：
    # 2026-12-21 の定型文の洗い出し）
    items = _items(full) if full else []
    e = str(items[k].get("expr") or "") if k is not None and k < len(items) else ""
    mixed = re.search(r"\\times|\\cdot", e) and re.search(r"[^\s(\[{^_]\s*[+\-−]", e)
    body = ("惜しいです。符号を確かめてみてください。" if got == -gold else
            "違います。式の掛け算を先にして、そのあと足し算・引き算をしてみてください。" if mixed else
            "違います。式をもう一度計算してみてください。") + "\nもう一度入れてみてください。"
    return ctx.response("answer", body, check_question=box(st, i, k),
                        options=[{"id": f"{EXPLAIN}{i}", "label": explain_label(st)}] + opts)


# ---------------------------------------------------------------------------
# 言葉で説明する（モデル）
# ---------------------------------------------------------------------------

EXPLAIN_SYSTEM = (
    "あなたは大学 1 年の線形代数のチューターです。学生が、計算の手順の 1 段が分からないと言っています。"
    "その段について、つまずいている学生に向けて、短い文を 2〜3 文だけ書いてください。\n"
    "- 1 文目：この段で何をするか。2 文目（と 3 文目）：なぜそうするのか、どこを見ればよいか。\n"
    "- 1 文は 50 字くらいまで。1 文ごとに改行します。\n"
    "- 具体的な数・式・行列は書きません（数の例はシステムが下に付けます）。記号（A、B、行、列など）は使ってかまいません。\n"
    "- 後の段や最終的な答えには触れません。見出し・箇条書き・前置きは書きません。"
)


def _material(view: dict, i: int) -> str:
    shown = view.get("shown") or []
    st = shown[i]
    hidden = bool(st.get("hidden"))
    lines = []
    echo = view.get("echo")
    if isinstance(echo, dict) and echo.get("latex"):
        lines.append(f"問題に書かれたもの: ${echo['latex']}$")
    if i > 0:
        prev = shown[i - 1]
        lines.append(f"前の段: {prev.get('label', '')}" + (f"（結果 ${prev['after_latex']}$）" if prev.get("after_latex") and not prev.get("hidden") else ""))
    lines.append(f"説明する段（{i + 1} 段目）: {st.get('label', '')}")
    if st.get("ops") and not hidden:
        lines.append("操作: " + "、".join(st["ops"]))
    if st.get("after_latex") and not hidden:
        lines.append(f"この段の結果: ${st['after_latex']}$")
    if hidden:
        lines.append("（この段の値は伏せてある。値は書かない）")
    for d in st.get("detail") or []:
        v = d.get("value") if not hidden else ""
        lines.append(f"小さな段: {d.get('text', '')}" + (f" 式 ${d['expr']}$" if d.get("expr") else "") + (f" = ${v}$" if v else ""))
    return "\n".join(lines)


# 位置を指す数（1 行目、(1, 2) 成分、2 段目、a_{12}、A^2）は数の値ではないので除く
# 位置を指す数（(1, 2) 成分、1 行目、2 列目、2 段目、2行 − 3×1行 の行の番号、a_{12}、A^2）。数の値ではない
_POSITION = re.compile(r"\(\s*\d+\s*,\s*\d+\s*\)\s*成分|\d+\s*(?:行目|列目|段目|番目|次)|\d+\s*[行列](?![a-zA-Z])|[_^]\{?\d+\}?")
_SIGNED = re.compile(r"([-−]?)\s*(\d+(?:\.\d+)?)")
_KANJI_VALUE = re.compile(r"[〇零一二三四五六七八九十百]+(?:です|になる|となる|に等しい|になります|となります)"
                          r"|(?:は|が|=|＝)\s*(?:マイナス|プラス)?\s*[〇零一二三四五六七八九十百]+(?![\u4e00-\u9fff])")


def stray_numbers(text: str, label: str = "") -> list[str]:
    """モデルの説明に書かれた数の値。位置を指す数（_POSITION）、label（段の見出し・行の操作）にある数（符号も同じもの）、
    「0 にする」「1 にする」の 0・1 は除く。1 つでもあればその説明は使わない。
    前は組（(7, 11)）・符号の付いた 0・1・見出しの数を素通しし、伏せた値を書いた説明が出た（2026-12-21 astra6.3 のレビュー）。"""
    half = str.maketrans("０１２３４５６７８９－−", "0123456789--")
    t = _POSITION.sub(" ", (text or "").translate(half))
    lab = (label or "").translate(half)  # 見出し・操作の数は、指数（A^2 の 2）も含めて画面に出ている
    ok = {sg + n for sg, n in _SIGNED.findall(lab)} | {n for _sg, n in _SIGNED.findall(lab)}
    out = []
    for m in _SIGNED.finditer(t):
        tok = m.group(1) + m.group(2)
        if tok in ok:
            continue
        if not m.group(1) and m.group(2) in ("0", "1") and re.match(r"\s*に(?:する|します|なる|なります|して)", t[m.end():]):
            continue
        out.append(tok)
    return out + _KANJI_VALUE.findall(t)


def _parallel(detail: list[dict]) -> bool:
    """小さな段が「同じやり方のくり返し」（積・和の成分ごと）か。逆行列の公式のような順に進む段は False。"""
    return len(detail) > 1 and all("成分：" in (d.get("text") or "") for d in detail)


def _example_block(st: dict) -> str:
    """説明の下に付ける数の例（コードが作る）。くり返しの段は 1 つだけ、順に進む段は全部を番号付きで。値を伏せた段は値を書かない。"""
    detail = st.get("detail") or []
    if not detail:
        return ""
    hidden = bool(st.get("hidden"))

    def math(d):
        if not d.get("expr"):
            return ""
        v = "" if hidden else (d.get("value") or "")
        return f"$${d['expr']}{' = ' + v if v else ''}$$"

    if _parallel(detail):
        d = detail[0]
        where, _, rest = (d.get("text") or "").partition("：")
        out = [f"**1 つだけ見てみる：{where}**", rest, math(d)]
        out.append(f"残りの {len(detail) - 1} つも同じやり方です。" + ("（値は自分で計算してみてください）" if hidden else ""))
        return "\n\n".join(x for x in out if x)
    marks = "①②③④⑤⑥⑦⑧⑨⑩"
    out = ["**数で見ると**"]
    for k, d in enumerate(detail[:10]):
        out.append(f"{marks[k]} {d.get('text', '')}")
        m = math(d)
        if m:
            out.append(m)
    return "\n\n".join(out)


def _lines(text: str) -> str:
    """モデルの文を 1 文ずつの段落にする（1 段落に詰めると読みにくかった：2026-12-21 利用者）。"""
    t = re.sub(r"\s*\n\s*", "", text or "").strip()
    parts = [x.strip() for x in re.split(r"(?<=。)", t) if x.strip()]
    return "\n\n".join(parts[:4])


def explain_response(ctx, i: int, buttons=None) -> dict:
    """その段の説明。形はコードが決める：見出し → モデルの短い文（何をするか・なぜか）→ 数の例（コードが作る）。
    前はモデルに 4〜7 文を書かせていて、1 段落に 4 マス分の式が詰まり読みにくかった（2026-12-21 利用者）。"""
    st = ctx.state
    view = st.get("step_view") or {}
    shown = view.get("shown") or []
    ctx.debug["route"] = "step_explain"
    if not (0 <= i < len(shown)):
        return ctx.short("どの段のことか分かりませんでした。「2 段目を教えて」のように、段の番号を書いて送ってください。")
    if (st.get("step_q") or {}).get("i") != i:
        st["step_q"] = None  # 別の段の説明に移った：前の段の「一緒に一手」の数は受けない
    mat = _material(view, i)
    text, why = "", ""
    hidden = bool(shown[i].get("hidden"))
    if hidden or view.get("hint"):
        # 値を伏せた段と、ヒントの途中（答えをまだ見せていない）は、モデルに書かせない（数を書かない指示を破って伏せた値を書いても、数の点検では防ぎきれない：
        # 2026-12-21 astra6.3 のレビューで「答えは (7, 11) です」が通った）。決まった文と、値を伏せた数の例だけ
        why = "hidden" if hidden else "hint"
    else:
        try:
            with ctx.timer("llm_step_explain"):
                text = ctx.llm.text("step_explain", EXPLAIN_SYSTEM, mat + "\n\nこの段について書いてください。", max_tokens=300,
                                    temperature=0.2).strip()
        except Exception as exc:  # noqa: BLE001 - モデルが使えなくても決まった説明は返す
            why = f"llm:{type(exc).__name__}"
    # 見出しと、画面に出ている行の操作（2行 − 3×1行 の 3）の数は書いてよい（値を伏せた段は ops を送っていない）
    extra = stray_numbers(text, " ".join([shown[i].get("label", "")] + list(shown[i].get("ops") or [])))
    if not text or extra:
        why = why or ("empty" if not text else "numbers:" + ",".join(extra[:5]))
        text = ""
    ctx.debug["step_explain"] = {"step": i, "fallback": why or None}
    step = shown[i]
    head = f"**{i + 1} 段目：{step.get('label', '')}**"
    example = _example_block(step)
    words = _lines(text) or ("値を伏せた段です。下の式を、例のとおりに計算してみてください。" if hidden and example else
                             "この段の計算を、数の例で見てみます。" if example else
                             "ヒントの途中なので、説明の文は出していません。手順の見出しと式を見て、分からない言葉があれば、その言葉を質問してください。"
                             if why == "hint" else
                             "この段の説明をうまく作れませんでした。手順の式を見て、分からない言葉があれば、その言葉を質問してください。")
    full = (view.get("full") or [])[i] if i < len(view.get("full") or []) else {}
    q = st.get("step_q") or {}
    cq = None
    if q.get("i") == i:
        # 同じ段の「やってみよう」の途中で説明を開いた：その問いの欄をもう一度出す（欄が無いのに数を待っていた：astra6.3）
        d = _items(full)[q["k"]] if q.get("k") is not None and q["k"] < len(_items(full)) else None
        if d:
            example = "\n\n".join(x for x in (example, f"**やってみよう（続き）**：$${d['expr']}$$ を計算して、下の欄に入れてください。") if x)
            cq = box(st, i, q["k"])
        else:
            st["step_q"] = None
    body = "\n\n".join(x for x in (head, words, example) if x)
    opts = ([{"id": f"{HELP}{i}", "label": "1 つずつやってみる"}] if _tries(full) and not cq else []) + list(buttons or [])
    return ctx.response("answer", body, options=opts, check_question=cq)
