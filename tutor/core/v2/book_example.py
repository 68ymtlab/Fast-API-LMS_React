"""説明のあとに付ける教科書の例（例・例題と解答を、教科書の原文のまま）。

2026-12-17 の実験で、定義・やり方の質問に言葉の説明だけを返し、学生が具体的な例や計算の途中を見せてほしいと聞き直した。教科書には定義・説明のすぐあとに例・例題（と解答）があるので、答えに使った塊の近くの例を原文のまま出す。
選ぶのも本文もコード（モデルは例を選ばず、例の数を書かない）。合う例が無ければ None（呼び出し側がシステムの計算の例にする）。
"""
from __future__ import annotations

import re

from . import cite
from . import units as UN

HEAD = "**教科書の例**"
HEAD_SRC = "**教科書の例の原文**"  # 説明の中で例を使ったとき（画面は閉じた欄で出す）
MAX_CHARS = 1300  # 例（例題＋解答）の原文の字数の上限。長い例は画面で説明を押し流すので出さない
LOOKAHEAD = 4  # 定義・説明などの塊のあと、いくつ先の塊まで例を探すか
_ANCHOR = ("定義", "説明", "定理", "注")
_EXAMPLE = ("例", "例題")


def _group(d: dict, uid: str) -> list[str]:
    """例ならその塊、例題（解答）なら例題と解答の組。解答の無い例題は使わない（答えの無い問題は例にならない）。"""
    k = d["by"][uid].get("kind")
    if k == "例":
        return [uid]
    a = d["parent"].get(uid, uid)
    if d["by"][a].get("kind") == "例題" and a in d["partner"] and d["by"][d["partner"][a]].get("kind") == "解答":
        return [a, d["partner"][a]]
    return []


def _after(d: dict, uid: str) -> list[str]:
    """定義・説明・定理・注の塊のあと、同じ小見出しの中で最初に出てくる例・例題。次の定義が来たら探すのをやめる（別の概念の例）。"""
    u = d["by"][uid]
    i = d["order"].index(uid)
    for x in d["order"][i + 1:i + 1 + LOOKAHEAD]:
        v = d["by"][x]
        if v.get("section", "") != u.get("section", "") or v.get("subsection", "") != u.get("subsection", ""):
            return []
        if v.get("kind") in _EXAMPLE:
            return _group(d, x)
        if v.get("kind") == "定義":
            return []
    return []


_NEEDS_FIG = re.compile(r"images/|!\[|下図|上図|次の図|右図|左図|図の(?:よう|とおり)")
TOP_N = 8  # 最初の検索の上位いくつまでを「質問の中心に近い」とみるか
_ANSWER_HEAD = re.compile(r"^\s*(?:\*\*)?解答(?:\*\*)?(?:[ \t\u3000]|&emsp;)*")


def _needs_figure(d: dict, grp: list[str]) -> bool:
    return any(_NEEDS_FIG.search(d["by"][x].get("text", "")) for x in grp)


def _showable_figs(d: dict, grp: list[str], hidden, have: set) -> list[dict]:
    return [f for x in grp for f in d["figs_by_uid"].get(x, [])
            if f.get("inline_ok") and f.get("path") and f["id"] not in hidden and f["id"] not in have]


def pick(uids: list[str], shown: list[str] | tuple = (), *, ranking: list[str] | None = None,
         main: list[str] | tuple | set = (), figures: bool = False, hidden: set | frozenset = frozenset(),
         fig_out: list | None = None) -> list[str] | None:
    """答えに使った塊から、教科書の例を 1 つ選ぶ。使った塊そのものが例・例題・解答ならそれ、定義・説明・定理・注なら、
    そのすぐあとの例。
    - shown：この会話でもう出した例の先頭の uid（同じ例を繰り返さない）
    - main：最初の小問（質問の中心）の答えが引いた塊。ranking：最初の検索の順位。どちらにも入らない塊の例は、根拠が
      薄いので出さない（Codex の意見。2026-12-17 の再現で、ベクトルの質問に付録の「ベクトル空間」の例が付いた）
    - 候補が複数あれば、main に入るもの → 検索の順位が高いもの → 付録でないもの → 引いた順、で選ぶ
    - 図を見ないと読めない例（「下図は…」）は、その図を一緒に出せるときだけ（figures・hidden・fig_out は render と同じ）
    ranking も main も渡さなければ、引いた順で最初の例（テスト・前の呼び方）。"""
    if not uids or not UN.available():
        return None
    d = UN.data()
    top = list(ranking or [])[:TOP_N]
    gate = bool(top or main)
    have = {f["id"] for f in fig_out or []}
    from . import qa_flow as QA

    budget = QA.MAX_BOOK_FIGS - len(fig_out or [])  # 教科書の図は回答全体で MAX_BOOK_FIGS 枚まで
    cands = []
    for idx, uid in enumerate(uids):
        if uid not in d["by"]:
            continue
        k = d["by"][uid].get("kind")
        grp = _group(d, uid) if k in (*_EXAMPLE, "解答") else (_after(d, uid) if k in _ANCHOR else [])
        if not grp or grp[0] in shown or any(c[-1] == grp for c in cands):
            continue
        if sum(len(d["by"][x].get("text", "")) for x in grp) > MAX_CHARS:
            continue
        if _needs_figure(d, grp) and not (figures and budget > 0 and _showable_figs(d, grp, hidden, have)):
            continue
        in_main = uid in main or any(x in main for x in grp)
        rank = min([top.index(x) for x in [uid, *grp] if x in top], default=None)
        if gate and not in_main and rank is None:
            continue
        appendix = str(d["by"][grp[0]].get("chapter", "")).startswith("付録")
        cands.append(((0 if in_main else 1, rank if rank is not None else len(top), int(appendix), idx), grp))
    if not cands:
        return None
    return min(cands, key=lambda c: c[0])[1]


def place(grp: list[str]) -> str:
    """例の場所（「2.2「…」 例題2.2」）。"""
    return cite.place(cite.locate(UN.result(grp[0]))) or ""


def source(grp: list[str]) -> str:
    """説明を書くモデルに渡す例の原文（場所・例・解答。図の参照は外す）。"""
    from . import qa_flow as QA

    d = UN.data()
    where = cite.place(cite.locate(UN.result(grp[0])))
    parts = [f"（{where}）" if where else ""]
    for i, x in enumerate(grp):
        text = d["by"][x].get("text", "")
        if i:
            text = "解答: " + _ANSWER_HEAD.sub("", text, count=1)
        parts.append(QA._clean_img_refs(text, {}).strip())
    return "\n".join(p for p in parts if p)


def render(grp: list[str], *, figures: bool = False, hidden: set | frozenset = frozenset(),
           fig_out: list | None = None, head: str = HEAD) -> str:
    """見出し（HEAD）と、例の原文の引用。例題は「解答」の見出しを挟んで解答を続ける。
    figures=True なら、例の塊にある教科書の図（回答に入れてよいもの、2 枚まで）を引用の後に [[fig:..]] で添える。"""
    from . import qa_flow as QA

    d = UN.data()
    figs = []
    if figures:
        have = {f["id"] for f in fig_out or []}
        for x in grp:
            figs += [f for f in d["figs_by_uid"].get(x, []) if f.get("inline_ok") and f.get("path")
                     and f["id"] not in hidden and f["id"] not in have]
        figs = figs[:max(0, QA.MAX_BOOK_FIGS - len(fig_out or []))]  # 教科書の図は回答全体で MAX_BOOK_FIGS まで
    shown = {f["path"]: f["id"] for f in figs}
    where = cite.place(cite.locate(UN.result(grp[0])))
    lines = [f"**{where}**" if where else "**教科書の例**", ""]
    for i, x in enumerate(grp):
        if i:
            lines += ["", "**解答**", ""]
        text = d["by"][x].get("text", "")
        if i:
            text = _ANSWER_HEAD.sub("", text, count=1)  # 解答の原文は多くが「解答」で始まる。見出しは上で付けたので二重にしない
        lines += QA._clean_img_refs(text, shown).strip().split("\n")
    md = head + "\n\n" + "\n".join(("> " + ln) if ln.strip() else ">" for ln in lines)
    if figs:
        md += "\n\n" + "\n\n".join(f"[[fig:{f['id']}]]" for f in figs)
        if fig_out is not None:
            fig_out += [{"id": f["id"], "src": f["path"], "caption": f.get("caption", ""), "uid": grp[0],
                         "where": where} for f in figs]
    return md
