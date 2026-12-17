"""掃き出しの途中で「次は何をすればいい？」と聞かれたとき、学生がどこまで済ませたかを、システムの手順と照らし合わせて決める。

なぜ：セット A の確かめで、連立方程式を掃き出す途中（2 行目だけ 1 行目で消した）の学生に、「同じ要領で 3 列目に進みます」
「次は (2,2) 成分を 1 にする」と、同じ列の残りの一手（3 行目を消す）を飛ばす案内が 6 回中 5 回出た。小問に分ける段で
学生の今の位置が落ち、教科書の一般の順番（1 列ずつ）から答えていた。システムの手順には正しい操作が入っているので、
学生の書いた行・操作がその手順のどこに当たるかをコードで決め、次の操作を答えの材料の先頭に置く。

決め方（少しでも合わなければ何も言わない。誤った位置を言うと、答えのモデルがその操作を次の一手として書くため。
push 前の Opus のレビューで、緩い照らし合わせが元の行・0 の行・入れかえの段で誤った位置を言った）：
- 対象は、連立方程式・逆行列・階数・簡約化の掃き出しで、手順が初めから行の操作として読める段だけ。読めない段に当たったら何も言わない。
- 学生が次の一手を聞いていて（「次は」「どうすれば」）、自分のした操作・結果を書いている（「〜した」「〜になった」）ときだけ。
- 根拠にする行：学生が書いた行のうち、元の行列の行・0 だけの行でないもの。それが、ある段（行の入れかえの段を除く）で変わった行の、
  変わったあとの値と同じなら、その行への操作は済んでいる。済んだ行がある一番あとの段を、学生のいる段とする。
- 学生が書いたほかの行はすべて、その位置での行列（段の前の行列の、済んだ行だけ段のあとの値にしたもの）の行と同じでなければならない。
  学生が書いた操作も、その位置までに済んだ操作と同じでなければならない。
- 行が無ければ、学生が書いた操作（「2 行目から 1 行目の 3 倍を引いた」「R2-3R1」）が、ある段の操作（対象の行・使う行・倍数）と同じなら済んでいる。
- 学生のいる段の残りの操作が次の一手。その段の操作が全部済んでいれば、次の段の操作。学生の行列全体が見えていないとき（行を
  一部だけ・操作だけ書いた）は、書かれていない操作をもうしているかもしれないので、「まだしていなければ」と条件をつけて渡す。
- 再レビューで足した：読めた操作の外に、行への言及・操作の言葉が残る（省略した並べ方・漢数字・入れかえ）、根拠の行が 2 つの段に当たる、
  その位置より前の行の何倍か・入れかえの段の行を学生が書いていない、ときも何も言わない。「〜たら」は、したことに数えない。
  行列全体（行の数がそろう）を書いたときは、同じ位置の行どうしで比べる。
"""
from __future__ import annotations

import re

import sympy as sp

# 次の一手を聞いている言い回し（「次に〜したら」のような話の流れの「次」は含めない）
_ASKS_NEXT = re.compile(r"次(?:は|の(?:操作|手順|一手|ステップ))|この(?:後|あと)(?:は|どう|何|なに)|続きは|どう(?:すれば|したら)|何をすれば|なにをすれば")
# 学生が自分のした操作・結果を書いている言い回し
# （「引いたら？」のような仮定の言い方は含めない：Opus の再レビュー）
_DID = re.compile(r"(?:(?:に|と)なった|引いた|足した|加えた|かけた|掛けた|をした|やった)(?!ら)"
                  r"|(?:に|と)なりました|引きました|足しました|加えました|かけました|掛けました|をしました|やりました")
# 行への言及（「3 行目」「2 行から」）と、行の結果を書いた言及（「2 行目が (0 -5 4 | -1)」）
_MENTION = re.compile(r"\d\s*行目|\d\s*行(?=\s*(?:から|に|を|も|と|が|は|の))|[RrＲ]\s*_?\s*\d")
_REPORT = re.compile(r"\d\s*(?:行目|行)\s*(?:が|は|を|も)?\s*(?:=\s*)?[(（\[［]")
_GROUP = re.compile(r"[(（\[［]([^()（）\[\]［］]{3,120})[)）\]］](?!\s*(?:の\s*)?(?:成分|要素|所|ところ|位置))")
_NUM = re.compile(r"^[-−]?\d+(?:\.\d+)?(?:/\d+)?$")
_OP_ADD = re.compile(r"^(\d+)行 ([−+]) (?:\(?([^()×]+)\)?×)?(\d+)行$")
_OP_SCALE = re.compile(r"^(\d+)行 × \(?([^()]+)\)?$")
_OP_SWAP = re.compile(r"^(\d+)行 ↔ (\d+)行$")
_ROW = r"(\d)\s*(?:行目|行)"
_COEF = r"(?:の\s*([0-9/]+)\s*倍)?"
_STU_SUB = re.compile(_ROW + r"\s*から\s*" + _ROW + _COEF + r"\s*を\s*引")
_STU_ADD = re.compile(_ROW + r"\s*に\s*" + _ROW + _COEF + r"\s*を\s*(?:足|加え|たし|くわえ)")
# R2-3R1・R2+R1。対象の行の前に倍数がある（2R2-R1）・使う行の後ろに倍数がある（R2-R1×3）書き方は読まない
_STU_R = re.compile(r"(?<![0-9/*×.])[RrＲ]\s*(\d)\s*([−\-+])\s*([0-9/]*)\s*\*?\s*[RrＲ]\s*(\d)(?!\s*[*×0-9/])")
_FULL = str.maketrans("０１２３４５６７８９－／", "0123456789-/")
_OPS_OK = ("solve", "inverse", "rank", "rref")


def _num(s: str):
    try:
        return sp.nsimplify(sp.sympify(str(s).replace("−", "-").replace("／", "/")))
    except (sp.SympifyError, TypeError, ValueError, SyntaxError):
        return None


def student_rows(text: str) -> list[list]:
    """質問に書かれた数の並び（3 つ以上の数だけでできた括弧の中身）。"""
    out = []
    for m in _GROUP.finditer((text or "").translate(_FULL)):
        toks = [t for t in re.split(r"[\s,，、|｜:：]+", m.group(1).replace("\\,", " ")) if t]
        if len(toks) >= 3 and all(_NUM.match(t) for t in toks):  # 2 つだけの並びは座標（「(1,2)」）と分けられない
            vals = [_num(t) for t in toks]
            if all(v is not None for v in vals):
                out.append(vals)
    return out


def student_ops(text: str) -> list[tuple[int, int, object]]:
    """学生が書いた「i 行 + c × j 行」の操作 [(i, j, c)]（行は 1 から）。倍数が書かれていなければ 1。"""
    t = (text or "").translate(_FULL)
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


# 操作を表す言葉・行の別の言い方（漢数字の行、「3 番目の行」「3 つ目の式」）。読めた操作の外にこれが残れば、した操作を読み落としている
_OP_WORD = re.compile(r"引|足し|足す|足せ|加え|消|[0０]\s*に(?:し|な)|ゼロに|入れ(?:か|替|換)|割|倍(?:し|に)|掛け|かけ"
                      r"|番目|つ目|[一二三四五六七八九]\s*行")


def unread_row_mentions(text: str) -> int:
    """読めた操作・行の結果・数の並びのどれにも入らない、行への言及と操作の言葉の数。省略した並べ方（「2 行目から 1 行目の 3 倍、
    3 行目から 1 行目を引いた」「3 行目も消した」「三行目からも」「1 列目は全部消しました」「2 行目と 3 行目を入れかえて」）で、
    した操作の一部しか読めないと、済んだ操作を次の一手と言う（Opus の再レビュー・再々レビュー）。"""
    t = (text or "").translate(_FULL)
    # 取り除く括弧は、行として読める数の並びだけ（括弧の中に書いた操作「（3 行目からも引きました）」は残す：Opus の 4 回目のレビュー）
    spans = sorted([m.span() for rx in (_STU_SUB, _STU_ADD, _STU_R, _REPORT) for m in rx.finditer(t)]
                   + [m.span() for m in _GROUP.finditer(t) if student_rows(m.group(0))])
    rest, at = [], 0
    for a, b in spans:
        if a > at:
            rest.append(t[at:a])
        at = max(at, b)
    rest.append(t[at:])
    left = " ".join(rest)
    return len(_MENTION.findall(left)) + len(_OP_WORD.findall(left))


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


def _row_step(st) -> bool:
    return bool(st.ops and st.before and st.after and all(_op_parts(o) for o in st.ops))


def _row_steps(tool) -> tuple[list, bool]:
    """掃き出しの初めから続く、行の操作として読める段と、そのあとに読めない操作の段が続くか。
    対象でない計算・初めの段から読めない計算は ([], False)。"""
    res = (getattr(tool, "extra", None) or {}).get("result")
    if getattr(res, "operation", None) not in _OPS_OK:
        return [], False
    steps = list(getattr(res, "steps", None) or [])
    out = []
    for st in steps:
        if not st.ops and not out:      # 初めの、操作の無い段（拡大係数行列をつくる）
            continue
        if not _row_step(st):
            return out, bool(st.ops)   # 操作のある段が読めない（文字の式の倍数など）：その先は言わない
        out.append(st)
    return out, False


def _same(a, b) -> bool:
    return len(a) == len(b) and all(x is not None and y is not None and sp.simplify(x - y) == 0 for x, y in zip(a, b))


def _is_swap(st) -> bool:
    return all((_op_parts(o) or (0, 0, None))[2] == "swap" for o in st.ops)


def _now(mats, k, hit):
    """段 k の途中（済んだ行だけ段のあとの値）の行列。"""
    before, after = mats[k]
    return [after[i] if (i + 1) in hit else before[i] for i in range(len(before))]


def _position(rows, sops, steps):
    """(学生のいる段の番号, 済んだ行, 行列全体で確かめられたか) か None。"""
    mats = [(_mat(st.before), _mat(st.after)) for st in steps]
    if any(b is None or a is None for b, a in mats):
        return None
    certain = False   # 学生の行列全体が、その位置の行列と行ごとに同じ（したことをすべて見られた）
    start = mats[0][0]
    if rows:
        evidence = [r for r in rows if not any(_same(r, x) for x in start) and not all(v == 0 for v in r)]
        if not evidence:
            return None
        best = None
        where = [set() for _ in evidence]   # 根拠の行ごとに、当たった段
        for k, (st, (before, after)) in enumerate(zip(steps, mats)):
            if _is_swap(st):
                continue
            changed = {i + 1 for i, (b, a) in enumerate(zip(before, after)) if not _same(b, a)}
            hit = set()
            for e, r in enumerate(evidence):
                for i in changed:
                    if _same(r, after[i - 1]):
                        hit.add(i)
                        where[e].add(k)
            if hit:
                best = (k, hit)
        if best is None or any(len(w) > 1 for w in where):   # 同じ値の行が 2 つの段に出る：どちらにいるか決められない
            return None
        k, hit = best
        now = _now(mats, k, hit)
        if len(rows) == len(now):   # 行列全体を書いた：同じ位置の行どうしで比べる（再々レビュー：位置を見ずに別の段と取り違えた）
            if not all(_same(r, x) for r, x in zip(rows, now)):
                return None
            certain = True
        elif not all(any(_same(r, x) for x in now) for r in rows):   # 学生が書いたほかの行が、その位置の行列と合わない
            return None
    else:
        k, hit = None, set()
        for i, j, c in sops:
            found = None
            for kk, st in enumerate(steps):
                for o in st.ops:
                    p = _op_parts(o)
                    if p and p[2] not in (None, "swap") and p[1] is not None and (p[0], p[1]) == (i, j) and sp.simplify(c - p[2]) == 0:
                        found = kk
            if found is None:
                return None
            if k is None or found > k:
                k, hit = found, set()
            if found == k:
                hit.add(i)
    # その位置より前に、行の何倍か・入れかえの段があるなら、学生がその行の今の値を書いていなければならない（(1,1) を 1 にしないで
    # 消した学生に、システムの倍数で次の操作を言った：Opus の再レビュー）
    for kk in range(k):
        for o in steps[kk].ops:
            p = _op_parts(o)
            if p and (p[1] is None or p[2] == "swap"):
                if not rows:
                    return None
                now = _now(mats, k, hit)
                if not all(any(_same(r, now[t - 1]) for r in rows) for t in _targets(o)):
                    return None
    # 学生が書いた操作は、その位置までに済んだ操作でなければならない
    for i, j, c in sops:
        ok = False
        for kk in range(k + 1):
            for o in steps[kk].ops:
                p = _op_parts(o)
                if p and p[2] not in (None, "swap") and (p[0], p[1]) == (i, j) and sp.simplify(c - p[2]) == 0 and (kk < k or i in hit):
                    ok = True
        if not ok:
            return None
    return k, hit, certain


def _q(ops) -> str:
    return "、".join(f"「{o}」" for o in ops)


def next_step_note(question: str, tools: list) -> str:
    """学生の今の位置と次の操作の 1 文（答えのモデルへの材料）。決められなければ ""。"""
    q = question or ""
    if not (_ASKS_NEXT.search(q) and _DID.search(q)) or unread_row_mentions(q):
        return ""
    rows = student_rows(q)
    sops = student_ops(q)
    if not rows and not sops:
        return ""
    for tool in tools:
        steps, blocked = _row_steps(tool)
        if not steps:
            continue
        pos = _position(rows, sops, steps)
        if pos is None:
            continue
        k, done, certain = pos
        st = steps[k]
        did = [o for o in st.ops if _targets(o) & done]
        rest = [o for o in st.ops if not (_targets(o) & done)]
        after = f"「{steps[k + 1].label}」（{'、'.join(steps[k + 1].ops)}）" if k + 1 < len(steps) else ""
        head = "学生の今の位置（学生が書いた行・操作を、システムの掃き出しの手順と照らし合わせた）："
        if rest and certain:
            return (head + f"手順の「{st.label}」のうち、{_q(did)}は済んでいる。学生の次の一手は、同じ段の残りの{_q(rest)}。"
                    + (f"そのあとは{after}。" if after else ""))
        if rest:
            # 学生の行列全体は見えていない（書かれていない操作をもうしているかもしれない）：同じ段の残りを、条件をつけて渡す
            # （Opus の 4 回目のレビュー：言い回しの一覧で読み落としを塞ぐと漏れが続いた）
            return (head + f"学生が書いた{_q(did)}は、手順の「{st.label}」の段の操作。この段の操作は{_q(st.ops)}で、"
                    f"この段の操作をすべて済ませてから次の段に進む。{'それより前の段の操作もすべて済んでいて、' if k > 0 else ''}"
                    f"学生が{_q(rest)}をまだしていなければ、それが次の一手"
                    "（学生がもうしたと書いていれば、その次）。" + (f"この段が済んだあとは{after}。" if after else ""))
        if after and not certain and k > 0:
            # 行を一部だけ書いた学生は、それより前の段の操作を飛ばしていても同じ行になることがある（5 回目のレビュー）
            return (head + f"手順の「{st.label}」は済んでいる（{_q(did)}）。それより前の段の操作もすべて済んでいれば、"
                    f"学生の次の一手は、次の段の{after}。")
        if after:
            return head + f"手順の「{st.label}」は済んでいる（{_q(did)}）。学生の次の一手は、次の段の{after}。"
        if blocked:
            return ""
        return head + f"手順の「{st.label}」は済んでいる（{_q(did)}）。掃き出しの行の操作はこれで終わり。"
    return ""
