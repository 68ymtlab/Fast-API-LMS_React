"""手書きOCRのLaTeXを安全にSymPyの式へ直し、同値を確かめる部品。
方針: 読めないもの・怪しいものは None を返す(=「判定不能」)。誤って読んで成功、を避ける。"""
from __future__ import annotations
import cmath, re, random
import sympy as sp
from sympy.parsing.sympy_parser import (standard_transformations,
    implicit_multiplication, convert_xor, split_symbols)
from .safe_expr import parse_safe, simplify_limited, det_limited, matrix_simplify_limited   # 文字列を eval せずに、安全に式にする(危険・巨大な式は ValueError)

_TRANS = standard_transformations + (implicit_multiplication, convert_xor)
_LETTERS = {c: sp.Symbol(c) for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"}
_FUNCS = {"sin": sp.sin, "cos": sp.cos, "tan": sp.tan, "exp": sp.exp, "log": sp.log,
          "ln": sp.log, "arcsin": sp.asin, "arccos": sp.acos, "arctan": sp.atan, "sqrt": sp.sqrt, "Abs": sp.Abs, "pi": sp.pi, "e": sp.E}

def _brace_arg(s: str, i: int):
    """s[i]=='{' から対応する '}' までの中身と、次の位置を返す"""
    d = 0
    for j in range(i, len(s)):
        if s[j] == "{": d += 1
        elif s[j] == "}":
            d -= 1
            if d == 0: return s[i+1:j], j+1
    raise ValueError("括弧が閉じていない")

def _replace_cmd2(s, cmd, fmt):
    while True:
        k = s.find(cmd + "{")
        if k < 0: return s
        a, p = _brace_arg(s, k+len(cmd))
        if p >= len(s) or s[p] != "{": raise ValueError(cmd)
        b, q = _brace_arg(s, p)
        s = s[:k] + fmt.format(a, b) + s[q:]

def _replace_cmd1(s, cmd, fmt):
    while True:
        k = s.find(cmd + "{")
        if k < 0: return s
        a, q = _brace_arg(s, k+len(cmd))
        s = s[:k] + fmt.format(a) + s[q:]


_FN_RE = re.compile(r"\\(arcsin|arccos|arctan|sin|cos|tan|log|ln|exp)")
_POW_RE = re.compile(r"\^\s*(?:\{\s*(-?\d+)\s*\}|(\d))")
# 「\d*\.?\d*」は数字を2つの \d* が取り合うので、同じ意味で取り合わない「(?:\d+(?:\.\d*)?|\.\d*)?」にする
_TOK_RE = re.compile(r"(?:\d+(?:\.\d*)?|\.\d*)?\s*(?:\\pi|[a-zA-Z](?![a-zA-Z]))")

def _wrap_funcs(s: str) -> str:
    """\\sin x / \\sin 2x / \\sin^2 x / \\ln x を sin(x) 等に直す。曖昧なものは ValueError(=判定不能)。"""
    out, i = [], 0
    while True:
        m = _FN_RE.search(s, i)
        if not m:
            out.append(s[i:]); return "".join(out)
        out.append(s[i:m.start()]); name = m.group(1); j = m.end()
        if j < len(s) and s[j].isalpha():
            raise ValueError("sinh 等")
        power = None
        pm = _POW_RE.match(s, j)
        if pm:
            power = pm.group(1) or pm.group(2)
            if power.startswith("-"):
                raise ValueError("逆関数(sin^{-1})は別扱い")
            j = pm.end()
        while j < len(s) and s[j] == " ":
            j += 1
        if j < len(s) and s[j] == "{":
            a, j = _brace_arg(s, j); arg = "(" + a + ")"
        elif j < len(s) and s[j] == "(":
            d = 0
            for k in range(j, len(s)):
                if s[k] == "(": d += 1
                elif s[k] == ")":
                    d -= 1
                    if d == 0: break
            else:
                raise ValueError("括弧が閉じていない")
            arg = s[j:k+1]; j = k + 1
        else:
            tm = _TOK_RE.match(s, j)
            if not tm or not tm.group(0).strip():
                raise ValueError("引数が読めない")
            arg = "(" + tm.group(0) + ")"; j = tm.end()
            if "\\pi" in tm.group(0) and s[j:].lstrip()[:1].isalnum():
                raise ValueError("\\pi の後ろに続きがあり曖昧")
            if j < len(s) and s[j] in "^_":
                raise ValueError("引数の範囲が曖昧")
        # 前の文字とくっついて別の名前(2x\ln → 2xln)にならないよう、前に空白を入れる
        out.append(" " + name + arg + (f"**{power}" if power else ""))
        i = j

def latex_to_expr(text: str):
    """1つの式を返す。読めない/怪しい場合は None。"""
    try:
        s = text.strip().strip("$").strip()
        s = s.lstrip("=").strip()           # 途中式の行頭の "="
        if "=" in s or "'" in s or "\\begin" in s:   # 等式・微分記号・行列は別扱い
            return None
        if re.search(r"\|[^|]*[A-Z][^|]*\|", s):     # |A| は行列式かもしれない(絶対値と区別できない)
            return None
        s = s.replace("\\left", "").replace("\\right", "")
        s = s.replace("\\cdot", "*").replace("\\times", "*").replace("・", "*").replace("\\,", "")
        s = _replace_cmd2(s, "\\frac", "(({0})/({1}))")
        s = _replace_cmd2(s, "\\dfrac", "(({0})/({1}))")
        s = _replace_cmd1(s, "\\sqrt", "sqrt({0})")
        s = _wrap_funcs(s)
        # 直前の文字とくっついて別の名前(例: x\ln → xln)にならないよう、前に空白を入れる
        s = re.sub(r"\\(arcsin|arccos|arctan|sin|cos|tan|log|ln|exp)", r" \1", s)
        s = s.replace("\\pi", " pi")
        s = re.sub(r"\|([^|]+)\|", r"Abs(\1)", s)
        s = re.sub(r"\^\{([^{}]*)\}", r"**(\1)", s)
        s = s.replace("^", "**")
        s = s.replace("{", "(").replace("}", ")")
        if "\\" in s or re.search(r"[^\x00-\x7f]", s):
            return None                     # 読めない記号が残った
        ld = dict(_LETTERS); ld.update(_FUNCS)
        e = parse_safe(s, local_dict=ld, transformations=_TRANS)
        return e if isinstance(e, sp.Basic) else None
    except Exception:
        return None

def same_value(a, b, trials=12) -> bool | None:
    """True=同じ / False=違う / None=判定不能。記号計算+数値代入の二重確認。"""
    if a is None or b is None: return None
    try:
        if simplify_limited(a - b) == 0: return True   # 重い式は時間で打ち切り(None→下の数値確認へ)
    except Exception:
        pass
    syms = sorted((a.free_symbols | b.free_symbols), key=str)
    rng = random.Random(0); ok = tot = 0
    for _ in range(trials):
        sub = {s: sp.Rational(rng.randint(-40, 40), rng.randint(1, 9)) + sp.Rational(1, 7) for s in syms}
        try:
            va, vb = complex(a.subs(sub)), complex(b.subs(sub))
        except Exception:
            continue
        # 値が無限大・NaN になる点では比べない(10**400 と 1 が、どちらも inf 扱いで「同じ」にならないように)
        if not (cmath.isfinite(va) and cmath.isfinite(vb)):
            continue
        tot += 1
        if abs(va - vb) <= 1e-9 * max(1, abs(va), abs(vb)): ok += 1
        else: return False
    return True if tot >= 5 and ok == tot else None


# ---------- 行列(型B) ----------
_PM = re.compile(r"\\begin\{pmatrix\}(.*?)\\end\{pmatrix\}", re.S)

def _cell_expr(c: str):
    """行列の1成分を式にする。成分の末尾の「,」「;」(展開式を「2·1+1·4, …」と書いたとき)は外す"""
    return latex_to_expr(re.sub(r"(?<!\\)[,;，、]\s*$", "", c.strip()).strip())   # 「\,」(空白)の「,」は外さない

def parse_matrix(text: str):
    ms = list(_PM.finditer(text))
    if not ms: return None
    m = ms[-1]
    rows = []
    for row in [r for r in m.group(1).split("\\\\") if r.strip()]:
        cells = [_cell_expr(c) for c in row.split("&")]
        if any(c is None for c in cells): return None
        rows.append(cells)
    if not rows or len({len(r) for r in rows}) != 1: return None
    return sp.Matrix(rows)

def matrix_definitions(setup_text: str) -> dict:
    """「A=(…) B=(…)」から行列の定義を集める"""
    defs = {}
    for m in re.finditer(r"([A-Z])\s*=\s*\$?\s*(\\begin\{pmatrix\}.*?\\end\{pmatrix\})", setup_text, re.S):
        M = parse_matrix(m.group(2))
        if M is not None: defs[m.group(1)] = M
    return defs

def matrix_expected(question_text: str, defs: dict):
    """「$A+B$ を求めよ」→ 行列の正解。読めなければ None"""
    if not defs: return None
    last = question_text.strip().split("\n")[-1]
    m = re.search(r"\$([^$]+)\$", last) or re.search(r"^\s*[（(]?\d+[）)]\s*(\S(?:.*?\S)??)\s*を求め", last)   # (.+?)\s* は空白を取り合って遅いので、空白で始まり・終わらない形
    if not m: return None
    s = m.group(1).replace("\\times", "*").replace("\\cdot", "*")
    if re.search(r"[^A-Z0-9+\-*() ]", s): return None
    try:
        r = parse_safe(s, local_dict=dict(defs), transformations=standard_transformations + (split_symbols, implicit_multiplication, convert_xor))
        return sp.Matrix(r)
    except Exception:
        return None

def matrix_value(text: str):
    """行の最後の「=」の右側が「行列」か「数 × 行列」なら、その値(係数を掛けたもの)。
    行列の外に、演算子・文字・別の行列などが残っているときは None(判定不能)。
    (行列だけを取り出すと、「2 (2I)」を 2I と読んで ○ にし、正しい「2 (I)」を × にしてしまう)"""
    rhs = text.strip().strip("$").strip().split("=")[-1].strip().strip("$").strip()
    ms = list(_PM.finditer(rhs))
    if len(ms) != 1 or rhs[ms[0].end():].strip(): return None
    M = parse_matrix(ms[0].group(0))
    if M is None: return None
    head = re.sub(r"(\\cdot|\\times)\s*$", "", rhs[:ms[0].start()]).strip()
    if not head: return M
    if head == "-": return -M
    c = latex_to_expr(head)
    if c is None or c.free_symbols: return None
    return c * M

# ---------- 答えが複数ある行列の問題(「積 AB と BA を求めよ」) ----------
# 方針: 求めるものと、その答えを、確実に読めたときだけ ○ / × を出す。
#       少しでも読めないとき(書き方が想定外・最後の答えが読めない・名前のない行列が残る)は、判定不能(AI へ)にする。
_TARGET = re.compile(r"^[0-9]*[A-Z](?:[+\-]?[0-9]*[A-Z])*$")
_ASK = re.compile(r"([^。]*?)を(?:それぞれ|各々|おのおの)?求め")
_LIST_SEP = r"と|、|,|，|および|及び"

def _norm_names(t: str) -> str:
    """名前の書き方の揺れをそろえる: 「A B」「A\\cdot B」→「AB」、「A + B」→「A+B」"""
    t = re.sub(r"(?<=[A-Z])\s*(?:\\cdot|\\times|[*×・·⋅])?\s*(?=[A-Z](?![a-z]))", "", t)
    t = re.sub(r"(?<=[A-Z0-9])\s*([+\-])\s*(?=[0-9]*[A-Z](?![a-z]))", r"\1", t)
    return t

def _ask_segment(question_text: str):
    """問題文の最後の行の「…を求め」の部分と、「求め」の数。なければ (None, 0)"""
    last = question_text.strip().split("\n")[-1].replace("$", "")
    m = _ASK.search(last)
    if not m: return None, 0
    seg = re.split(r"のとき|とき|について|に対して", m.group(1))[-1]
    # 「行列 A と B の積 AB」の「A と B」は、求めるものではない。「の」より後ろ(「積 AB」)だけを見る
    seg = re.sub(r"の値|の成分", "", seg).split("の")[-1]
    return seg, len(re.findall(r"求め", last))

def asked_part(question_text: str) -> str | None:
    """問題文の最後の行の「…を求め」の部分(「のとき」より後ろ)。行列の定義の部分は含まない。なければ None"""
    seg, _ = _ask_segment(question_text)
    return seg

def matrix_targets(question_text: str, defs: dict, min_parts: int = 2) -> list[str]:
    """「積 AB と BA を求めよ」→ ["AB", "BA"]。「と」「、」で並んだ求めるものを、問題文の最後の行から取り出す。
    2つ以上そろわない(1つだけ、読めないものが混じる、行列の名前が定義にない、「を求め」が2つ以上ある)ときは []。
    「AB = BA かどうか答えよ」のような、行列を求めない問いは含めない"""
    if not defs: return []
    seg, n_ask = _ask_segment(question_text)
    if seg is None or n_ask != 1: return []
    seg = re.sub(r"\\(?:times|cdot)", " ", seg)
    seg = re.sub(r"次の|以下の|積|和|差|行列|それぞれ|の値", " ", seg).strip(" 、,，")
    seg = re.sub(r"^\s*[（(]?\d+[）)]\s*", "", seg)   # 先頭の「(1)」は外す
    parts = [x.replace(" ", "") for x in re.split(_LIST_SEP, _norm_names(seg))]
    parts = [x for x in parts if x]
    if len(parts) < min_parts or len(parts) > 6: return []
    if not valid_matrix_targets(parts, defs): return []
    return list(dict.fromkeys(parts))

def normalize_target(t: str) -> str:
    """求めるものの書き方をそろえる(「A B」「A\\cdot B」→「AB」、$ と空白を外す)"""
    return _norm_names((t or "").replace("$", "")).replace(" ", "")

def valid_matrix_targets(targets, defs: dict) -> bool:
    """求めるものが、問題文で定義された行列の名前だけでできた式(AB、2A-3B など)か"""
    if not targets or not defs or len(targets) > 6: return False
    return all(isinstance(x, str) and _TARGET.match(x) and set(re.findall(r"[A-Z]", x)) <= set(defs) for x in targets)

def matrix_asks_several(question_text: str) -> bool:
    """答えが複数ありそうな問題文か(「を求め」が2つ以上、「それぞれ」、名前が「と」「、」で並ぶ)。
    これに当てはまるのに matrix_targets が読めない問題は、答えが1つの問題として判定しない(判定不能にする)"""
    last = question_text.strip().split("\n")[-1].replace("$", "")
    seg, n_ask = _ask_segment(question_text)
    if n_ask >= 2 or "それぞれ" in last: return True
    if seg is None: return False
    return bool(re.search(r"[A-Z]\s*(?:" + _LIST_SEP + r")\s*[0-9]*[A-Z]", _norm_names(seg)))

_NEGATION = re.compile(r"ではない|でない|とは限らない|成り立たない|ではありません|でありません|等しくない")
_READ_FAIL = object()      # 名前はあるが、答えの行列が読めなかった

def _matrix_answer(piece: str):
    """「AB = … = (行列)」の最後の値。bmatrix などは pmatrix に直して読む。読めなければ None"""
    t = re.sub(r"\\(begin|end)\{(?:bmatrix|Bmatrix|matrix)\}", r"\\\1{pmatrix}", piece)
    t = re.sub(r"\\left\s*[(\[]\s*(\\begin\{pmatrix\})", r"\1", t)
    t = re.sub(r"(\\end\{pmatrix\})\s*\\right\s*[)\]]", r"\1", t)
    return matrix_value(t.strip().rstrip(" ,，、。.;；").strip())

_LEAD_OK = re.compile(r"[\s、,，;；:：。]*(?:[(（]\d+[)）]|[①-⑳]|問\d+)?[\s、:：]*"
                      r"(?:答え|答|よって|ゆえに|したがって|以上より|訂正|修正|正しくは|∴|\\therefore)?[\s:：]*")
_LABEL_HEAD = re.compile(r"^\s*([(（]\d+[)）]|[①-⑳]|問\d+)")

def matrix_answers_by_target(student_steps: list[str], targets: list[str], defined: set | None = None):
    """学生の解答から、求めるものごとの答えを探す。(答えの辞書, 名前のない行列が答えのあとに残ったか) を返す。
    ・「=」の左辺全体が名前と一致するときだけ、その名前の答えにする(「2BA =」「-BA =」は拾わない)
    ・名前で始まる計算の流れの最後の値を答えにする(「= …」で始まる行は、直前の名前の続き)
    ・1行に「答え AB = (…), BA = (…)」のように複数あってもよい
    ・最後に書いた値が読めないときは、前の値に戻らず「読めない」にする"""
    found: dict = {}
    current = None
    last_named = -1          # 名前の付いた答えを最後に書いた行
    unnamed_after = False    # その後ろに、名前のない行列がある
    names = "|".join(re.escape(t) for t in sorted(targets, key=len, reverse=True))
    pat = re.compile(r"(?<![A-Za-z0-9\\\-+*/^_)}\].])(" + names + r")\s*=(?!=)")
    for i, st in enumerate(student_steps):
        t = _norm_names(st.replace("$", "").strip())
        t = _LABEL_HEAD.sub(r"\1 ", t)        # 「(1)AB =」の番号と名前を離す
        hits, pos = [], 0
        for h in pat.finditer(t):
            if _LEAD_OK.fullmatch(t[pos:h.start()]) is None and pos == 0:
                break        # 名前の前に式がある(「2 BA =」「(AB)^T =」など)。この行は名前の答えとして読まない
            hits.append(h)
            pos = h.end()
        if not hits:
            if t.startswith("=") and current is not None:
                v = _matrix_answer(t)
                found[current] = v if v is not None else _READ_FAIL
                last_named = i
            else:
                current = None
                # 名前のない行列。ただし「A = (…)」のように、定義された行列を書き写した行は数えない
                restated = defined and re.match(r"^\s*([A-Z])\s*=", t) and re.match(r"^\s*([A-Z])", t).group(1) in defined
                if "\\begin{" in t and last_named >= 0 and not restated:
                    unnamed_after = True
            continue
        for k, h in enumerate(hits):
            end = hits[k + 1].start() if k + 1 < len(hits) else len(t)
            current = h.group(1)
            piece = t[h.start():end]
            v = _matrix_answer(piece)
            if (v is None and "\\begin{" not in piece and re.search(names, piece[h.end() - h.start():])
                    and _NEGATION.search(piece)):
                continue     # 「AB = BA ではない」のような否定の文。答えではないので、前の値を残す
            found[current] = v if v is not None else _READ_FAIL
        last_named = i            # 名前のない行列の印(unnamed_after)は、一度立ったら戻さない
    return found, unnamed_after

def check_matrix_multi(question_text: str, student_steps: list[str]):
    """答えが複数ある行列の問題の判定。答えが1つの問題(対象外)なら None。
    戻り値: ("正", []) / ("誤", 違っていた名前) / ("判定不能", [])
    答えが見つからない・読めないときは、「書いていない」と断定せず、判定不能にする"""
    defs = matrix_definitions(question_text)
    targets = matrix_targets(question_text, defs)
    if not targets:
        return ("判定不能", []) if defs and matrix_asks_several(question_text) else None
    return check_matrix_targets(question_text, student_steps, targets)

def check_matrix_targets(question_text: str, student_steps: list[str], targets: list[str]):
    """求めるもの(targets)が決まっているときの判定。戻り値は check_matrix_multi と同じ。
    求めるものが1つで、名前を付けた答えが見つからないときは、前からの判定(行列のある最後の行)で確かめる"""
    defs = matrix_definitions(question_text)
    targets = [normalize_target(t) for t in targets]
    if not valid_matrix_targets(targets, defs): return ("判定不能", [])
    expected = {t: eval_matrix_expr(t, defs) for t in targets}
    if any(v is None for v in expected.values()): return ("判定不能", [])
    answers, unnamed_after = matrix_answers_by_target(student_steps, targets, set(defs))
    if len(targets) == 1 and answers.get(targets[0]) is None:
        # 名前を付けずに答えた(「= (行列)」で終わる)ときは、前からの判定と同じく、行列のある最後の行で確かめる
        for st in reversed(student_steps):
            if _PM.search(st.replace("bmatrix", "pmatrix")):
                v = _matrix_answer(st.replace("$", ""))
                answers = {targets[0]: v if v is not None else _READ_FAIL}
                break
        unnamed_after = False
    if unnamed_after: return ("判定不能", [])
    if any(answers.get(t) is None or answers.get(t) is _READ_FAIL for t in targets): return ("判定不能", [])
    wrong = []
    for t in targets:
        if answers[t].shape != expected[t].shape:
            wrong.append(t); continue
        z = (answers[t] - expected[t]).is_zero_matrix
        if z is None: return ("判定不能", [])     # 文字が残っていて、等しいか決められない(× にしない)
        if not z: wrong.append(t)
    if wrong: return ("誤", wrong)
    return ("正", [])

def matrix_multi_reference(question_text: str, targets: list[str] | None = None) -> str | None:
    """×のときのヒント用に、求めるものごとの正しい答えを「AB = …, BA = …」の形で返す(学生には見せない)"""
    defs = matrix_definitions(question_text)
    targets = [normalize_target(t) for t in targets] if targets else matrix_targets(question_text, defs)
    if not targets or not valid_matrix_targets(targets, defs): return None
    out = []
    for t in targets:
        M = eval_matrix_expr(t, defs)
        if M is None: return None
        out.append(f"{t} = {sp.latex(M)}")
    return ", ".join(out)

def check_matrix(setup_text, question_text, student_steps):
    exp = matrix_expected(question_text, matrix_definitions(setup_text + "\n" + question_text))
    ans = None
    for st in reversed(student_steps):
        if _PM.search(st):
            ans = matrix_value(st)   # 行列のある最後の行で判定する(読めない形なら、前の行には戻らず判定不能)
            break
    if exp is None or ans is None: return "判定不能"
    if exp.shape != ans.shape: return "誤"
    return "正" if (exp - ans).is_zero_matrix else "誤"


# ---------- 偶関数・奇関数(型C) ----------
def parity(f, var):
    """'偶関数' / '奇関数' / 'どちらでもない' / None(判定不能)"""
    if f is None: return None
    g = f.subs(var, -var)
    if same_value(g, f) is True: return "偶関数"
    if same_value(g, -f) is True: return "奇関数"
    if same_value(g, f) is False and same_value(g, -f) is False: return "どちらでもない"
    return None

def domain_text(f, var):
    try:
        from sympy.calculus.util import continuous_domain
        return str(continuous_domain(f, var, sp.S.Reals))
    except Exception:
        return None

def check_parity(func_latex, var_name, student_answer, student_domain=None):
    """戻り値: '正' / '誤' / '一部正' / '判定不能'"""
    f = latex_to_expr(func_latex); v = sp.Symbol(var_name)
    p = parity(f, v)
    if p is None: return "判定不能"
    norm = student_answer.replace(" ", "").replace("どっちでもない", "どちらでもない")
    if p not in norm: return "誤"
    if "どちらでもない" in norm and p != "どちらでもない": return "誤"
    return "正" if student_domain else "一部正"


# ---------- 行列式・逆行列(型B/線形代数) ----------
def eval_matrix_expr(s: str, defs: dict):
    """「2A」「A+B」「AB」のような式を、行列の定義から計算する。読めなければ None"""
    if not defs: return None
    s = s.replace("\\times", "*").replace("\\cdot", "*")
    if re.search(r"[^A-Z0-9+\-*() ]", s): return None
    try:
        r = parse_safe(s, local_dict=dict(defs), transformations=standard_transformations + (split_symbols, implicit_multiplication, convert_xor))
        return sp.Matrix(r)
    except Exception:
        return None

def bare_matrix(text: str):
    """行の最後の「=」の右側が、係数などの付いていない行列そのものなら、その行列。そうでなければ None
    (「(1/2) (行列)」のような形を、行列だけ取り出して誤判定しないため)"""
    s = text.strip().strip("$").strip()
    rhs = s.split("=")[-1].strip().strip("$").strip()
    # 行列が1つだけのとき(「(行列)(行列)」の積を、まとめて1つの行列とみなさないため)
    if len(_PM.findall(rhs)) == 1 and re.fullmatch(r"\\begin\{pmatrix\}.*?\\end\{pmatrix\}", rhs, re.S):
        return parse_matrix(rhs)
    return None

def last_number(steps):
    """解答の最後の行の「=」の右側の、数(文字を含まない値)。読めなければ None"""
    for st in reversed(steps):
        v = latex_to_expr(st.strip().strip("$").strip().split("=")[-1])
        if v is not None and not v.free_symbols:
            return v
        return None
    return None


# ---------- ベクトル ----------
_VEC_MARK = re.compile(r"\\(?:vec|mathbf|boldsymbol|overrightarrow|bm)\s*\{\s*([A-Za-z])\s*\}")

def strip_vec_marks(s: str) -> str:
    """\vec{a} や \mathbf{a} を a に直す"""
    return _VEC_MARK.sub(r"\1", s)

def split_top(s: str, seps: str = ",，") -> list[str]:
    """括弧の外にある区切り文字だけで分ける"""
    parts, d, cur = [], 0, ""
    for ch in s:
        if ch in "([{": d += 1
        elif ch in ")]}": d -= 1
        if ch in seps and d == 0:
            parts.append(cur); cur = ""
        else:
            cur += ch
    parts.append(cur)
    return parts

def _cells_of_vec(text: str):
    s = text.strip().strip("$").strip().replace("\\left", "").replace("\\right", "")
    if s.startswith("\\begin{pmatrix}"):
        m = _PM.fullmatch(s)
        if not m: return None
        rows = [r for r in m.group(1).split("\\\\") if r.strip()]
        if len(rows) > 1 and all("&" not in r for r in rows): return rows            # 縦ベクトル
        if len(rows) == 1: return rows[0].split("&")                                 # 横ベクトル
        return None
    if not (s.startswith("(") and s.endswith(")")): return None
    d = 0
    for i, ch in enumerate(s):                                                       # 外側の括弧が全体を囲むか
        if ch == "(": d += 1
        elif ch == ")":
            d -= 1
            if d == 0 and i < len(s) - 1: return None
    return split_top(s[1:-1])

def parse_vec(text: str):
    """(1, 2, 3) / 縦・横の pmatrix を列ベクトル(sp.Matrix)へ。読めなければ None"""
    cells = _cells_of_vec(text)
    if cells is None or len(cells) < 2: return None
    vals = [latex_to_expr(c) for c in cells]
    if any(v is None for v in vals): return None
    return sp.Matrix(vals)

def vec_is_simple(text: str) -> bool:
    """各成分が、計算の残っていない数(整数・小数・分数)か"""
    cells = _cells_of_vec(text)
    if not cells: return False
    pat = re.compile(r"-?\s*(?:\d+(?:\.\d+)?|\d+\s*/\s*\d+|\\frac\{\s*\d+\s*\}\{\s*\d+\s*\})")
    return all(pat.fullmatch(c.strip()) for c in cells)

def vector_definitions(text: str) -> dict:
    """「a = (1, 2, 3)」「\\vec{b} = 縦ベクトル」から、小文字の名前のベクトルを集める"""
    text = strip_vec_marks(text)
    defs = {}
    for m in re.finditer(r"(?<![A-Za-z\\])([a-z])\s*=\s*\$?\s*", text):
        rest = text[m.end():]
        if rest.startswith("\\begin{pmatrix}"):
            k = rest.find("\\end{pmatrix}")
            if k < 0: continue
            cand = rest[:k + len("\\end{pmatrix}")]
        elif rest.startswith("("):
            d, end = 0, None
            for i, ch in enumerate(rest):
                if ch == "(": d += 1
                elif ch == ")":
                    d -= 1
                    if d == 0: end = i; break
            if end is None: continue
            cand = rest[:end + 1]
        else:
            continue
        v = parse_vec(cand)
        if v is not None: defs[m.group(1)] = v
    return defs

def eval_vector_expr(expr: str, defs: dict):
    """名前つきベクトルの式を計算する。("vec", 列ベクトル) / ("num", 値) / 読めなければ None。
    対応: 和・差・スカラー倍(線形結合)、内積 a・b、外積 a×b(3次元)"""
    if not defs: return None
    s = strip_vec_marks(expr).strip().strip("$").strip().replace("\\left", "").replace("\\right", "")
    m = re.fullmatch(r"([A-Za-z])\s*(?:\\cdot|[・·⋅])\s*([A-Za-z])", s)
    if m:
        a, b = defs.get(m.group(1)), defs.get(m.group(2))
        if a is None or b is None or a.shape != b.shape: return None
        v = simplify_limited(a.dot(b))
        return None if v is None else ("num", v)         # 時間切れは None(判定不能)
    m = re.fullmatch(r"([A-Za-z])\s*(?:\\times|×)\s*([A-Za-z])", s)
    if m:
        a, b = defs.get(m.group(1)), defs.get(m.group(2))
        if a is None or b is None or a.shape != (3, 1) or b.shape != (3, 1): return None
        return ("vec", a.cross(b))
    e = latex_to_expr(s)
    if e is None or not e.free_symbols: return None
    if not {str(x) for x in e.free_symbols} <= set(defs): return None
    if e.subs({x: 0 for x in e.free_symbols}) != 0: return None          # 定数項があると線形結合ではない
    shapes = {defs[str(x)].shape for x in e.free_symbols}
    if len(shapes) != 1: return None
    total = None
    for x in e.free_symbols:
        c = sp.diff(e, x)
        if c.free_symbols: return None                                    # 係数が文字 → 線形結合ではない
        total = c * defs[str(x)] if total is None else total + c * defs[str(x)]
    v = matrix_simplify_limited(total)
    return None if v is None else ("vec", v)

_PLACE = "PQRSTUVWXYZ"

def eval_step_value(text: str, defs: dict):
    """途中式の1つの部分を、("vec", Matrix) / ("num", 値) として読む。読めなければ None。
    (1,2,3) のようなベクトルの書き込みや、2(1,2,3) - 3(4,-1,2) のような式も計算する"""
    s = strip_vec_marks(text.strip().strip("$").strip())
    if not s: return None
    v = parse_vec(s)
    if v is not None: return ("vec", v)
    # 式の中のベクトルの書き込みを、使われていない文字に置き換えて線形結合として計算する
    d, start, groups = 0, None, []
    for i, ch in enumerate(s):
        if ch == "(":
            if d == 0: start = i
            d += 1
        elif ch == ")":
            d -= 1
            if d == 0 and start is not None:
                inner = s[start + 1:i]
                if len(split_top(inner)) >= 2: groups.append((start, i + 1))
                start = None
    local = dict(defs)
    if groups:
        free = [c for c in _PLACE if c not in s and c not in local]
        if len(free) < len(groups): return None
        out, pos = "", 0
        for (a, b), ch in zip(groups, free):
            vv = parse_vec(s[a:b])
            if vv is None: return None
            local[ch] = vv
            out += s[pos:a] + ch; pos = b
        s = out + s[pos:]
    r = eval_vector_expr(s, local)
    if r is not None: return r
    if groups: return None
    e = latex_to_expr(s)
    return ("num", e) if e is not None and not e.free_symbols else None

def last_vector(steps):
    """解答の最後の行の「=」の右側が、ベクトルなら (Matrix, 計算が残っていないか)。そうでなければ None"""
    if not steps: return None
    segs = [x.strip() for x in split_top(steps[-1].strip().strip("$").strip(), seps="=") if x.strip()]
    if not segs: return None
    v = parse_vec(segs[-1])
    return None if v is None else (v, vec_is_simple(segs[-1]))


# ---------- 行列を含む途中式(行列式 |A|、逆行列 A^{-1}、行列の書き込み) ----------
_MATBLK = re.compile(r"\\begin\{(pmatrix|bmatrix|vmatrix|matrix)\}(.*?)\\end\{\1\}", re.S)
_MAT_TRANS = standard_transformations + (split_symbols, implicit_multiplication, convert_xor)


def _matrix_body(body: str):
    rows = []
    for row in [r for r in body.split("\\\\") if r.strip()]:
        cells = [_cell_expr(c) for c in row.split("&")]
        if any(c is None for c in cells): return None
        rows.append(cells)
    if not rows or len({len(r) for r in rows}) != 1: return None
    return sp.Matrix(rows)


def _mat_py(s: str) -> str:
    """LaTeX の残りを、Python の式の文字列にする。読めない記号が残れば ValueError"""
    s = s.replace("\\cdot", "*").replace("\\times", "*").replace("・", "*").replace("\\,", "")
    s = _replace_cmd2(s, "\\frac", "(({0})/({1}))")
    s = _replace_cmd2(s, "\\dfrac", "(({0})/({1}))")
    s = re.sub(r"\^\{([^{}]*)\}", r"**(\1)", s).replace("^", "**")
    s = s.replace("{", "(").replace("}", ")")
    if re.search(r"[^A-Z0-9+\-*/(). ]", s):
        raise ValueError("読めない記号")
    return s


def _mat_parse(s: str, local: dict):
    return parse_safe(_mat_py(s), local_dict=dict(local), transformations=_MAT_TRANS)


def eval_matrix_step(text: str, mdefs: dict):
    """行列を含む途中式の部分を ("mat", Matrix) / ("num", 値) として読む。読めなければ None。
    |A|・|2A|・縦棒の行列 → 行列式、A^{-1} → 逆行列、(行列の書き込み) → 行列 として計算する。
    使える文字は、問題文で定義された行列の名前だけ(小文字や関数が残れば None)。"""
    try:
        s = text.strip().strip("$").strip()
        if not s: return None
        s = s.replace("\\left", "").replace("\\right", "")
        free = [c for c in "PQRSTUVWXYZKLMN" if c not in s and c not in mdefs]
        local = dict(mdefs)

        def blk(m):
            M = _matrix_body(m.group(2))
            if M is None: raise ValueError("行列が読めない")
            if m.group(1) == "vmatrix":
                if not M.is_square: raise ValueError
                d = det_limited(M, nsimplify=True)
                if d is None: raise ValueError("行列式を計算できない(時間切れなど)")
                return "(" + str(d) + ")"
            if not free: raise ValueError
            name = free.pop(0); local[name] = M
            return " " + name + " "
        s = _MATBLK.sub(blk, s)

        def det(m):
            M = _mat_parse(m.group(1), local)
            if not isinstance(M, sp.MatrixBase) or not M.is_square: raise ValueError("行列式ではない")
            d = det_limited(M, nsimplify=True)
            if d is None: raise ValueError("行列式を計算できない(時間切れなど)")
            return "(" + str(d) + ")"
        s = re.sub(r"\|([^|]+)\|", det, s)
        r = _mat_parse(s, local)
        if isinstance(r, sp.MatrixBase):
            return ("mat", sp.Matrix(r))
        if isinstance(r, sp.Basic) and not r.free_symbols:
            return ("num", r)
        return None
    except Exception:
        return None