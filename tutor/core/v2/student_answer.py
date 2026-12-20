"""学生が連立方程式の答えとして解の 1 つ（特殊解）だけを書き、「これで答えになってる？」と聞いたときの確かめ。

なぜ：セット A の確かめで、解が無数にある連立方程式に、学生が解の 1 つだけを答えとして見せた問いに、
「はい、解の一つとしては正しいです」で始め、一般解を書くかどうかを任意のように言った回答が出た（10 回中 7 回は「はい」で始まった）。
システムの計算は一般解を正しく出していたが、学生の答えがその解とどういう関係か（解の 1 つだが、答えとしては足りない）を
誰も確かめていなかった。そこでコードで照らし合わせ、事実を答えの材料の先頭に置く。

決め方（少しでも合わなければ何も言わない）：
- 対象は、連立方程式を解く計算で、解が無数にある（文字の入った一般解）ものだけ。
- 学生が答えの正誤を聞いていて（「合ってる？」「答えになってる？」）、すべての未知数に数を 1 つずつ書いているときだけ
  （「x = 7, y = −2, z = 0」「(x, y, z) = (7, −2, 0)」）。式の一部（「x + 2y − z = 3」の「z = 3」）は学生の値と読まない。
  同じ未知数に違う数を書いている、文字を含む値を書いている（一般解を書いた）ときは何も言わない。
- その値が一般解の文字に数を入れたものと同じなら、「解の 1 つだが、答えとしては不完全」と書く。方程式を満たさない値は、
  ここでは扱わない（ふつうの誤答として今までどおり）。
"""
from __future__ import annotations

import re

import sympy as sp

# 学生が、自分の値を「この問題の答え」として正誤を聞いている言い回し（「解として正しい？」（解かどうか）だけでは使わない。
# 「であって」「次はどうすればいいですか」にも当たらないように狭くする：Opus のレビュー）
_ASKS_ANSWER = re.compile(r"答えになって|答えに(?:なる|なり)|これが答え|答えは(?:これ|この)|答えとして|これで(?:いい|よい|OK|ok|大丈夫|合って)")
_ASKS_RIGHT = re.compile(r"合って(?:る|い)|あって(?:る|います)")
_SOLVED = re.compile(r"解いた|解くと|解いて|求めた|計算した|やった")
# 問題が解の 1 つ（特殊解・条件つきの解）を求めている、または斉次の系の別の問い（固有ベクトル・核・基底）
_ONE_ASKED = re.compile(r"(?:1|一|ひと)\s*(?:つ|組)(?:の解)?(?:を|だけ)?\s*(?:求め|答え|示|あげ|挙げ|書|見つけ|探)|特殊解|のときの解|を満たす解|"
                        r"(?:となる|である|になる|となるような)解|一例|解の例|"
                        r"固有|核|基底|部分空間|[Kk]er|零空間")
# 値の後ろの条件（「z = 0 のとき」「z = 0 とおく」）
_COND_AFTER = re.compile(r"\s*(?:の\s*)?(?:とき|時|場合|として|とおく|とおいて|と置|なら|とする|とすると)")
# 値：数（分数・小数）。後ろに式の続き（+ − × ÷ 文字）があれば値ではない
_VAL = r"([-−]?\s*\d+(?:\.\d+)?(?:\s*/\s*\d+)?)(?!\s*[0-9.+\-−*/^×÷a-zA-Z(（])"
_FULL = str.maketrans("０１２３４５６７８９－＝，（）．／−＋", "0123456789-=,()./-+")
# 式の区切り（ここから未知数までの間に項があれば、式の一部）
_DELIM = re.compile(r"[,，、。:：;；\n(（]|[\u3040-\u30ff\u4e00-\u9fff]")   # 区切りの記号と、かな・漢字（− などの記号は含めない）


def _num(s: str):
    try:
        return sp.nsimplify(sp.sympify(s.replace("−", "-").replace(" ", "")))
    except (sp.SympifyError, TypeError, ValueError, SyntaxError):
        return None


def student_values(text: str, names: list[str]) -> dict[str, object] | None:
    """未知数ごとに学生が書いた数。すべての未知数に 1 つずつ決まらなければ None。"""
    t = (text or "").translate(_FULL)
    got: dict[str, set] = {n: set() for n in names}
    # (x, y, z) = (7, -2, 0)
    tup = re.compile(r"\(\s*" + r"\s*,\s*".join(map(re.escape, names)) + r"\s*\)\s*=\s*\(([^()]*)\)")
    for m in tup.finditer(t):
        if re.match(r"\s*(?:[+\-*]|[a-zA-Z]|\()", t[m.end():]):
            return None   # ベクトルの形の一般解（「(x, y, z) = (5, -2, 0) + t(-5, 3, 1)」）
        parts = [p.strip() for p in re.split(r"[,、]", m.group(1))]
        if len(parts) == len(names):
            for n, p in zip(names, parts):
                v = _num(p) if re.fullmatch(r"[-−]?\s*\d+(?:\.\d+)?(?:\s*/\s*\d+)?", p) else None
                if v is None:
                    return None
                got[n].add(v)
    # x = 7（区切りから未知数までの間に項があれば式の一部：「x + y + 2z = 3」の「z = 3」。空白入りの式も）
    for n in names:
        for m in re.finditer(r"(?<![A-Za-z0-9_])" + re.escape(n) + r"\s*=", t):
            if _in_equation(t, m.start()):
                continue
            rest = t[m.end():]
            if re.match(r"\s*[^,，、。;；\n]*?[a-zA-Z]", rest.split("、")[0].split(",")[0].split("，")[0].split("。")[0]):
                return None   # 文字を含む値（一般解を書いた）：x = 5 − 5z、x = 7 + 7t
            mv = re.match(r"\s*" + _VAL, rest)
            if not mv:
                continue
            if _COND_AFTER.match(rest[mv.end():]):
                return None   # 条件の値（「z = 0 のとき」）
            v = _num(mv.group(1))
            if v is None:
                return None
            got[n].add(v)
    if any(len(v) != 1 for v in got.values()):
        return None
    return {n: next(iter(v)) for n, v in got.items()}


def _in_equation(t: str, i: int) -> bool:
    """t[i] の未知数が、式（「2x + 3y + z = 4」）の途中にあるか。直前の区切りから i までに、空白以外の文字があれば式の一部。"""
    j = i - 1
    while j >= 0 and not _DELIM.match(t[j]):
        j -= 1
    return bool(t[j + 1:i].strip())


def _infinite_solution(tool):
    res = (getattr(tool, "extra", None) or {}).get("result")
    if getattr(res, "operation", None) != "solve":
        return None, None
    st = getattr(res, "structured", None) or {}
    sol = st.get("solution") or {}
    if sol.get("type") != "infinite" or not st.get("variables") or not sol.get("expressions") or not sol.get("params"):
        return None, None
    return res, st


def partial_solution_note(question: str, tools: list, general: bool = True) -> str:
    """学生の答えが解の 1 つだけのときの 1 文（答えのモデルへの材料）。決められなければ ""。
    general=False：一般解そのものは書かない（答えを預けている学生の答え合わせ：turn._check_facts）。"""
    q = question or ""
    if not (_ASKS_ANSWER.search(q) or (_ASKS_RIGHT.search(q) and _SOLVED.search(q))):
        return ""
    if _ONE_ASKED.search(q) or "任意" in q:
        return ""
    cands = [(res, st) for res, st in map(_infinite_solution, tools) if res is not None]
    if len(cands) != 1:   # 解が無数にある計算が 2 つ以上：どちらの答えか決められない
        return ""
    for res, st in cands:
        names = [str(v) for v in st["variables"]]
        sol = st["solution"]
        vals = student_values(q, names)
        if vals is None:
            continue
        params = [sp.Symbol(p) for p in sol["params"]]
        try:
            exprs = {n: sp.sympify(sol["expressions"][n], locals={str(p): p for p in params}) for n in names}
        except (sp.SympifyError, KeyError, TypeError, SyntaxError):
            continue
        eqs = [sp.Eq(exprs[n], vals[n]) for n in names]
        found = sp.solve(eqs, params, dict=True)
        if not found or any(f.free_symbols for d in found for f in d.values()):
            continue   # 方程式を満たさない（ふつうの誤答）・一意に決まらない
        at = "、".join(f"{p} = {sp.sstr(found[0][p])}" for p in params if p in found[0])
        shown = ", ".join(f"{n} = {sp.sstr(vals[n])}" for n in names)
        if not general:
            return (f"学生の答えの確かめ（学生が書いた値を、システムが計算した一般解と照らし合わせた）：学生の答え {shown} は、"
                    "すべての式を満たす解の 1 つ。しかしこの連立方程式の解は無数にあり、答えは文字（任意の数）を含む一般解で書く。"
                    "解の 1 つだけでは、この問題の答えとしては不完全。")
        sol_md = str(getattr(res, "answer", "") or "").replace("解は無数にあります：", "")
        return (f"学生の答えの確かめ（学生が書いた値を、システムが計算した一般解と照らし合わせた）：学生の答え {shown} は、"
                f"すべての式を満たす解の 1 つ（{at} のとき）。しかしこの連立方程式の解は無数にあり、答えは一般解 {sol_md}。"
                "解の 1 つだけでは、この問題の答えとしては不完全。")
    return ""
