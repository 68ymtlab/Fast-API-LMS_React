"""掃き出しの途中で「次は何をすればいい？」と聞かれたとき、学生がどこまで済ませたかを、システムの手順と照らし合わせて決める。

なぜ：セット A の確かめで、連立方程式を掃き出す途中（2 行目だけ 1 行目で消した）の学生に、「同じ要領で 3 列目に進みます」
「次は (2,2) 成分を 1 にする」と、同じ列の残りの一手（3 行目を消す）を飛ばす案内が 6 回中 5 回出た。小問に分ける段で
学生の今の位置が落ち、教科書の一般の順番（1 列ずつ）から答えていた。システムの手順には正しい操作が入っているので、
学生の書いた行・操作がその手順のどこに当たるかをコードで決め、次の操作を答えの材料の先頭に置く。

決め方（合わなければ何も言わない。学生が別の順で進めているときに、誤った位置を言わないため）：
- 学生が書いた行（「(0 -3 -1 | 0)」「[0, -3, -1, 0]」）が、ある段で変わった行の、変わったあとの値と同じなら、その行への操作は済んでいる。
- 行が書かれていなければ、学生が書いた操作（「2 行目から 1 行目の 2 倍を引いた」）が、ある段の操作（対象の行・使う行・倍数）と同じなら済んでいる。
- 済んだ操作がある一番あとの段の、残りの操作が次の一手。その段の操作が全部済んでいれば、次の段の操作。
"""
from __future__ import annotations

import re

import sympy as sp

# 次の一手を聞いている言い回し
_ASKS_NEXT = re.compile(r"次(?:は|に|の(?:操作|手順|一手|ステップ))|この(?:後|あと)|そのあと|その後|続き|どう(?:すれば|したら)|何をすれば|なにをすれば")
_GROUP = re.compile(r"[(（\[［]([^()（）\[\]［］]{3,120})[)）\]］](?!\s*成分)")
_NUM = re.compile(r"^[-−]?\d+(?:\.\d+)?(?:/\d+)?$")
_OP_ADD = re.compile(r"^(\d+)行 ([−+]) (?:\(?([^()×]+)\)?×)?(\d+)行$")
_OP_SCALE = re.compile(r"^(\d+)行 × \(?([^()]+)\)?$")
_OP_SWAP = re.compile(r"^(\d+)行 ↔ (\d+)行$")
_ROW = r"(\d)\s*(?:行目|行)"
_COEF = r"(?:の\s*([0-9０-９/／]+)\s*倍)?"
_STU_SUB = re.compile(_ROW + r"\s*から\s*" + _ROW + _COEF + r"\s*を\s*引")
_STU_ADD = re.compile(_ROW + r"\s*に\s*" + _ROW + _COEF + r"\s*を\s*(?:足|加え|たし|くわえ)")
_STU_R = re.compile(r"[RrＲ]\s*(\d)\s*([−\-+])\s*([0-9/]*)\s*\*?\s*[RrＲ]\s*(\d)")


def _num(s: str):
    try:
        return sp.nsimplify(sp.sympify(str(s).replace("−", "-").replace("／", "/")))
    except (sp.SympifyError, TypeError, ValueError, SyntaxError):
        return None


def student_rows(text: str) -> list[list]:
    """質問に書かれた数の並び（2 つ以上の数だけでできた括弧の中身）。"""
    out = []
    for m in _GROUP.finditer(text or ""):
        toks = [t for t in re.split(r"[\s,，、|｜:：]+", m.group(1).replace("\\,", " ")) if t]
        if len(toks) >= 2 and all(_NUM.match(t) for t in toks):
            vals = [_num(t) for t in toks]
            if all(v is not None for v in vals):
                out.append(vals)
    return out


def student_ops(text: str) -> list[tuple[int, int, object]]:
    """学生が書いた「i 行 + c × j 行」の操作 [(i, j, c)]（行は 1 から）。倍数が書かれていなければ 1。"""
    t = (text or "").translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    out = []
    for m in _STU_SUB.finditer(t):
        c = _num(m.group(3)) if m.group(3) else sp.Integer(1)
        if c is not None:
            out.append((int(m.group(1)), int(m.group(2)), -c))
    for m in _STU_ADD.finditer(t):
        c = _num(m.group(3)) if m.group(3) else sp.Integer(1)
        if c is not None:
            out.append((int(m.group(1)), int(m.group(2)), c))
    for m in _STU_R.finditer(t):
        c = _num(m.group(3)) if m.group(3) else sp.Integer(1)
        if c is not None:
            out.append((int(m.group(1)), int(m.group(4)), -c if m.group(2) in "−-" else c))
    return out


def _op_parts(op: str):
    """手順の操作の文字列 → (対象の行, 使う行, 倍数)。入れかえは (i, j, "swap")、スカラー倍は (i, None, 倍数)。"""
    op = op.strip()
    m = _OP_ADD.match(op)
    if m:
        c = _num(m.group(3)) if m.group(3) else sp.Integer(1)
        return int(m.group(1)), int(m.group(4)), (None if c is None else (-c if m.group(2) == "−" else c))
    m = _OP_SCALE.match(op)
    if m:
        return int(m.group(1)), None, _num(m.group(2))
    m = _OP_SWAP.match(op)
    if m:
        return int(m.group(1)), int(m.group(2)), "swap"
    return None


def _targets(op: str) -> set[int]:
    p = _op_parts(op)
    if p is None:
        return set()
    return {p[0], p[1]} if p[2] == "swap" else {p[0]}


def _mat(m) -> list[list] | None:
    if not m:
        return None
    try:
        return [[_num(x) for x in row] for row in m]
    except Exception:  # noqa: BLE001 - 読めない行列の段は使わない
        return None


def _row_steps(tool) -> list:
    """行基本変形の段（前後の行列があり、操作がすべて行の操作として読めるもの）。"""
    res = (getattr(tool, "extra", None) or {}).get("result")
    out = []
    for st in getattr(res, "steps", None) or []:
        if st.ops and st.before and st.after and all(_op_parts(o) for o in st.ops):
            out.append(st)
    return out


def _same(a, b) -> bool:
    return len(a) == len(b) and all(x is not None and y is not None and sp.simplify(x - y) == 0 for x, y in zip(a, b))


def next_step_note(question: str, tools: list) -> str:
    """学生の今の位置と次の操作の 1 文（答えのモデルへの材料）。決められなければ ""。"""
    if not _ASKS_NEXT.search(question or ""):
        return ""
    rows = student_rows(question)
    sops = student_ops(question)
    if not rows and not sops:
        return ""
    for tool in tools:
        steps = _row_steps(tool)
        if not steps:
            continue
        done: dict[int, set[int]] = {}  # 段の番号 → 済んだ行
        for k, st in enumerate(steps):
            before, after = _mat(st.before), _mat(st.after)
            if not before or not after:
                continue
            changed = {i + 1 for i, (b, a) in enumerate(zip(before, after)) if not _same(b, a)}
            if rows:
                hit = {i for i in changed if any(_same(r, after[i - 1]) for r in rows)}
            else:
                hit = set()
                for o in st.ops:
                    p = _op_parts(o)
                    if p and p[2] != "swap" and p[1] is not None and any(
                            (i, j) == (p[0], p[1]) and p[2] is not None and sp.simplify(c - p[2]) == 0 for i, j, c in sops):
                        hit.add(p[0])
            if hit:
                done[k] = hit
        if not done:
            continue
        k = max(done)
        st = steps[k]
        did = [o for o in st.ops if _targets(o) & done[k]]
        rest = [o for o in st.ops if not (_targets(o) & done[k])]
        head = (f"学生の今の位置（学生が書いた行・操作を、システムの掃き出しの手順と照らし合わせた）：手順の「{st.label}」のうち、"
                f"{'、'.join(f'「{o}」' for o in did)}は済んでいる。")
        if rest:
            nxt = f"学生の次の一手は、同じ段の残りの{'、'.join(f'「{o}」' for o in rest)}。"
            if k + 1 < len(steps):
                nxt += f"そのあとは「{steps[k + 1].label}」（{'、'.join(steps[k + 1].ops)}）。"
        elif k + 1 < len(steps):
            nxt = f"学生の次の一手は、次の段の「{steps[k + 1].label}」（{'、'.join(steps[k + 1].ops)}）。"
        else:
            nxt = "掃き出しの操作はこれで終わり。あとは簡約化した行列から答えを読む。"
        return head + nxt
    return ""
