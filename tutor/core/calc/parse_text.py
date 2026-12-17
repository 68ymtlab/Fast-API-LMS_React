"""学生の文から行列・ベクトル・連立方程式・操作を、LLM を使わずに読み取る（設計書 3.1 M0・13章）。

LLM（extract_llm.py）より先に呼ぶ。迷う形（行か列か決まらない、行列が多すぎる、操作が2つ以上ある など）は
読み取らずに None を返し、LLM に任せる。ここでも数値の計算はしない（成分は書かれたとおりの文字列）。

受け付ける形:
- LaTeX: pmatrix / bmatrix / vmatrix / Vmatrix / matrix / array（`{cc|c}` は拡大係数行列）、\\frac{1}{2}
- Python 風: [[1,2],[3,4]]、MATLAB 風: [1 2; 3 4]
- 平文: 「1 2 3 / 4 5 6」「1 2 3; 4 5 6」、改行で区切った行
- 日本語: 「1行目が 1, 2, 3、2行目が 4, 5, 6」
- ベクトル: (1, 2, 3)
- 連立方程式: 「2x + 3y = 5, x - y = 1」（変数は x, y, z, w または x1…xn）
- 全角数字、マイナスの異体（− ー － ‐ – —）、分数 1/2、小数 0.5
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .schema import ExtractedProblem, Matrix, Operation, Vector

# ---------------------------------------------------------------------------
# 正規化
# ---------------------------------------------------------------------------

# NFKC の前に置きかえる文字（NFKC だと「²」が「2」になり、A² が A2 になってしまう など）
_PRE_MAP = {
    "²": "^2", "³": "^3", "ⁿ": "^n", "ᵀ": "^T",
    "−": "-", "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "⁄": "/", "∕": "/",
}
_KATAKANA = "\u30a0-\u30ff"


def normalize_text(text: str) -> str:
    """全角英数・記号を半角にそろえ、マイナスの異体を「-」にする。1文字ずつ置きかえるので長さはほぼ保たれる。"""
    s = text or ""
    s = s.replace("⁻¹", "^-1")
    s = "".join(_PRE_MAP.get(ch, ch) for ch in s)
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("−", "-")
    # 長音「ー」をマイナスに使う学生がいる（「ー2」）。カタカナの直後（「データー」）は長音のまま
    s = re.sub(rf"(?<![{_KATAKANA}])ー(?=\s*\d)", "-", s)
    s = s.replace("\u3000", " ")
    return s


# 数（符号つき整数・小数・分数）。"3/4" は1つの数。"-1/2" も1つ
_NUM = r"[-+]?\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?"
_NUM_RE = re.compile(rf"^{_NUM}$")
_FRAC_RE = re.compile(r"\\[dt]?frac\s*\{\s*([^{}]*?)\s*\}\s*\{\s*([^{}]*?)\s*\}")


def normalize_entry(raw: str) -> str:
    """成分の文字列を整える（書かれた値は変えない）。「−2」→「-2」、「\\frac{3}{4}」→「3/4」、「+5」→「5」。"""
    s = normalize_text(str(raw)).strip()
    s = s.strip("$")
    for _ in range(3):
        s2 = _FRAC_RE.sub(lambda m: f"{m.group(1)}/{m.group(2)}", s)
        if s2 == s:
            break
        s = s2
    s = re.sub(r"\\[,;:!]|\\quad|\\qquad", "", s)  # LaTeX の空白
    s = re.sub(r"\s+", "", s)
    s = s.replace("{", "").replace("}", "") if re.fullmatch(r"[-+]?\{?[\d./]+\}?", s) else s
    if s.startswith("+") and len(s) > 1:
        s = s[1:]
    if s.startswith("--"):
        s = s[2:]
    return s


def is_number(entry: str) -> bool:
    return bool(_NUM_RE.match(entry))


# ---------------------------------------------------------------------------
# 行列の検出
# ---------------------------------------------------------------------------


@dataclass
class FoundMatrix:
    matrix: Matrix
    start: int
    end: int
    kind: str                      # "latex" / "python" / "matlab" / "rows_ja" / "slash" / "lines"
    augmented: bool = False        # array{cc|c} のように縦線がある
    bars: bool = False             # vmatrix、または行列をじかに囲む縦棒（|[[1,2],[3,4]]|）
    name: str | None = None        # 直前の「A =」


@dataclass
class FoundVector:
    vector: Vector
    start: int
    end: int
    name: str | None = None


@dataclass
class Scan:
    """parse の中間結果（正規化した文の上での位置つき）。"""

    text: str
    matrices: list[FoundMatrix] = field(default_factory=list)
    vectors: list[FoundVector] = field(default_factory=list)
    leftover_numbers: list[str] = field(default_factory=list)


_LATEX_ENV_RE = re.compile(
    r"\\begin\{(pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|matrix|smallmatrix|array)\}"
    r"(\{[^{}]*\})?(.*?)\\end\{\1\}",
    re.S,
)
_NAME_BEFORE_RE = re.compile(r"([A-Za-z])(?:_\{?\w+\}?)?\s*=\s*(?:\\left\s*[(\[|]\s*)?$")


def _rect(rows: list[list[str]]) -> bool:
    return len(rows) >= 1 and all(rows) and len({len(r) for r in rows}) == 1


def _name_before(text: str, start: int) -> str | None:
    m = _NAME_BEFORE_RE.search(text[max(0, start - 20):start])
    return m.group(1) if m else None


def _mask(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def _find_latex(text: str, out: list[FoundMatrix]) -> str:
    for m in _LATEX_ENV_RE.finditer(text):
        env, spec, body = m.group(1), m.group(2) or "", m.group(3)
        body = re.sub(r"\\hline|\\cline\{[^}]*\}", "", body)
        rows = []
        for line in re.split(r"\\\\", body):
            if not line.strip():
                continue
            rows.append([normalize_entry(c) for c in line.split("&")])
        if not _rect(rows) or any(e == "" for r in rows for e in r):
            continue
        out.append(FoundMatrix(
            matrix=rows, start=m.start(), end=m.end(), kind="latex",
            augmented=(env == "array" and "|" in spec),
            bars=env == "vmatrix",     # Vmatrix（二重の縦棒）はノルムなので含めない
            name=_name_before(text, m.start()),
        ))
        text = _mask(text, m.start(), m.end())
    return text


_PY_RE = re.compile(r"\[\s*(\[[^\[\]]*\](?:\s*,\s*\[[^\[\]]*\])*)\s*,?\s*\]")
_PY_ROW_RE = re.compile(r"\[([^\[\]]*)\]")
_MATLAB_RE = re.compile(r"\[([^\[\]]*;[^\[\]]*)\]")


def _split_entries(s: str) -> list[str]:
    parts = [p for p in re.split(r"[,、\s]+", s.strip()) if p]
    return [normalize_entry(p) for p in parts]


def _find_bracketed(text: str, out: list[FoundMatrix]) -> str:
    for m in _PY_RE.finditer(text):
        rows = [_split_entries(r.group(1)) for r in _PY_ROW_RE.finditer(m.group(1))]
        if not _rect(rows):
            continue
        out.append(FoundMatrix(rows, m.start(), m.end(), "python", name=_name_before(text, m.start())))
        text = _mask(text, m.start(), m.end())
    for m in _MATLAB_RE.finditer(text):
        rows = [_split_entries(r) for r in m.group(1).split(";") if r.strip()]
        if not _rect(rows) or not all(is_number(e) for r in rows for e in r):
            continue
        out.append(FoundMatrix(rows, m.start(), m.end(), "matlab", name=_name_before(text, m.start())))
        text = _mask(text, m.start(), m.end())
    return text


# 次の「2行目」の 2 を前の行の成分として食べないよう、「行目・列目」が続く数は除く
_NUM_JA = rf"{_NUM}(?![\d./]|\s*(?:行目|列目|行|列))"
_ROW_NUMS = rf"{_NUM_JA}(?:\s*[,、]?\s*{_NUM_JA})*"
_JA_ROW_RE = re.compile(
    rf"(?:第\s*(\d+)\s*行(?:目)?|(\d+)\s*行目)\s*(?:は|が|:|=)?\s*[(\[]?\s*({_ROW_NUMS})\s*[)\]]?"
)


def _find_ja_rows(text: str, out: list[FoundMatrix]) -> str:
    hits = list(_JA_ROW_RE.finditer(text))
    if len(hits) < 2:
        return text
    # 1行目から順に続くまとまりごとに1つの行列にする
    groups: list[list[re.Match]] = []
    for h in hits:
        idx = int(h.group(1) or h.group(2))
        if idx == 1 or not groups:
            groups.append([h])
        else:
            groups[-1].append(h)
    for g in groups:
        idxs = [int(h.group(1) or h.group(2)) for h in g]
        if idxs != list(range(1, len(g) + 1)) or len(g) < 2:
            continue
        rows = [_split_entries(h.group(3)) for h in g]
        if not _rect(rows):
            continue
        start, end = g[0].start(), g[-1].end()
        out.append(FoundMatrix(rows, start, end, "rows_ja", name=_name_before(text, start)))
        text = _mask(text, start, end)
    return text


_ROW_SP = rf"{_NUM}(?:[ \t]*,?[ \t]*{_NUM})*"
_SLASH_SEP = r"(?:[ \t]+/[ \t]*|[ \t]*/[ \t]+|[ \t]*;[ \t]*)"
_SLASH_RE = re.compile(rf"(?<![\w./]){_ROW_SP}(?:{_SLASH_SEP}{_ROW_SP})+(?![\w./])")


def _find_slash_rows(text: str, out: list[FoundMatrix]) -> str:
    for m in _SLASH_RE.finditer(text):
        rows = [_split_entries(r) for r in re.split(_SLASH_SEP, m.group(0)) if r.strip()]
        if len(rows) < 2 or not _rect(rows):
            continue
        out.append(FoundMatrix(rows, m.start(), m.end(), "slash", name=_name_before(text, m.start())))
        text = _mask(text, m.start(), m.end())
    return text


_LINE_ROW_RE = re.compile(rf"^[ \t]*[(\[|]?[ \t]*({_ROW_SP})[ \t]*[)\]|]?[ \t]*$")


def _find_line_rows(text: str, out: list[FoundMatrix]) -> str:
    pos = 0
    block: list[tuple[int, int, list[str]]] = []

    def flush():
        nonlocal text
        if len(block) >= 2:
            rows = [b[2] for b in block]
            if _rect(rows) and len(rows[0]) >= 2:
                start, end = block[0][0], block[-1][1]
                out.append(FoundMatrix(rows, start, end, "lines", name=_name_before(text, start)))
                text = _mask(text, start, end)
        block.clear()

    for line in text.split("\n"):
        m = _LINE_ROW_RE.match(line)
        if m and line.strip():
            entries = _split_entries(m.group(1))
            if block and len(entries) != len(block[-1][2]):
                flush()
            block.append((pos + m.start(1), pos + m.end(1), entries))
        else:
            flush()
        pos += len(line) + 1
    flush()
    return text


_TUPLE_RE = re.compile(rf"\(\s*({_NUM}(?:\s*,\s*{_NUM})+)\s*\)(?:\s*\^\s*\{{?T\}}?)?")


def _find_tuples(text: str, out: list[FoundVector]) -> str:
    for m in _TUPLE_RE.finditer(text):
        vec = [normalize_entry(p) for p in m.group(1).split(",")]
        out.append(FoundVector(vec, m.start(), m.end(), name=_name_before(text, m.start())))
        text = _mask(text, m.start(), m.end())
    return text


_BAR_LEFT_RE = re.compile(r"(?<![|\\])(?:\\left\s*)?\|\s*$")
_BAR_RIGHT_RE = re.compile(r"\s*(?:\\right\s*)?\|(?!\|)")


def _bar_span(text: str, f: FoundMatrix) -> tuple[int, int] | None:
    """行列の中身をじかに囲む 1 本ずつの縦棒を含めた範囲。片側だけ・二重の縦棒（ノルム）なら None。"""
    left, right = _BAR_LEFT_RE.search(text[:f.start]), _BAR_RIGHT_RE.match(text, f.end)
    return (left.start(), right.end()) if left and right else None


# 縦棒で囲んだ行列のほかに書いてあってよい言葉。「の 1 行目を 2 倍すると」「^2」などがあれば、行列式そのものの問いではない
_BAR_REST_RE = re.compile(
    r"(?:の?(?:値|答え))?\s*(?:は|を|って)?\s*(?:いくつ|いくら|何|なに)?\s*(?:になる|になりますか|ですか)?\s*"
    r"(?:(?:計算|展開)(?:して|せよ|すると)?|求めて|求めよ|出して|教えて)?\s*(?:ください|下さい)?\s*[=?。\s]*")


_BAR_SYMBOLIC_RE = re.compile(r"(?!.*(?:sin|cos|tan|log|exp|sqrt|frac))[A-Za-z0-9+\-*/^(){}.\s]+")


def bar_determinant(text: str, sc: Scan | None = None, *, symbols: bool = False) -> bool:
    """「|[[1,2],[3,4]]| は？」のように、縦棒で囲んだ数の正方行列 1 つだけを聞いているか（＝行列式）。

    操作の言葉が無いので、前はモデルに道具を選ばせ、聞き返したり答えたりで揺れていた（2026-12-15 の j150）。
    symbols=True なら、成分が文字の式（a、b+c、x^2）のものも含める（計算エンジンは数だけなので、呼ぶ側が道具を選ぶ）。
    """
    sc = sc or scan(text)
    if len(sc.matrices) != 1 or sc.vectors:
        return False
    f = sc.matrices[0]
    n = len(f.matrix)
    if not f.bars or f.augmented or n < 2 or len(f.matrix[0]) != n:
        return False
    if not (all(_BAR_SYMBOLIC_RE.fullmatch(e) for r in f.matrix for e in r) if symbols else _numeric(f.matrix)):
        return False
    start, end = _bar_span(sc.text, f) or (f.start, f.end)
    before, after = (re.sub(r"\$|\\displaystyle|\\[()\[\]]", " ", t).strip() for t in (sc.text[:start], sc.text[end:]))
    return not before and _BAR_REST_RE.fullmatch(after) is not None


def scan(text: str) -> Scan:
    """行列・ベクトルを位置つきで探す。見つけた所は空白で消してから次の形を探す（二重に数えない）。"""
    norm = normalize_text(text)
    work = norm
    found: list[FoundMatrix] = []
    work = _find_latex(work, found)
    work = _find_bracketed(work, found)
    work = _find_ja_rows(work, found)
    work = _find_slash_rows(work, found)
    work = _find_line_rows(work, found)
    vecs: list[FoundVector] = []
    work = _find_tuples(work, vecs)
    for f in found:
        if f.kind in ("latex", "python", "matlab") and not f.augmented and _bar_span(norm, f):
            f.bars = True
    found.sort(key=lambda f: f.start)
    vecs.sort(key=lambda v: v.start)
    # 行列・ベクトルの外に残った数（「5乗」の 5 や、行列の外の数字）
    rest = re.sub(
        r"[A-Za-z]\w*\d|\d+\s*[×x*]\s*\d+|\d+\s*(?:行目|列目|行|列|次|乗|個|本)|\^\s*\{?-?\w+\}?"
        r"|問\s*\d+|(?m:^\s*\(?\d+[).]\s)",
        " ", work)
    leftover = re.findall(_NUM, rest)
    return Scan(text=norm, matrices=found, vectors=vecs, leftover_numbers=leftover)


def parse_matrices(text: str) -> list[Matrix]:
    """文の中の行列を、現れた順に返す。成分は整えた文字列（"-2"、"3/4"）。"""
    return [f.matrix for f in scan(text).matrices]


def parse_vectors(text: str) -> list[Vector]:
    """(1, 2, 3) の形のベクトルを、現れた順に返す。"""
    return [v.vector for v in scan(text).vectors]


# ---------------------------------------------------------------------------
# 連立方程式
# ---------------------------------------------------------------------------

_VAR = r"(?:x_?\{?\d+\}?|[xyzw])"
_COEF = r"(?:\d+(?:\.\d+)?(?:/\d+)?|\\[dt]?frac\{\d+\}\{\d+\})"
_TERM_RE = re.compile(rf"([+-]?)\s*({_COEF})?\s*\*?\s*({_VAR})(?![A-Za-z\d])")
_EQ_RE = re.compile(
    rf"(?<![\w^])((?:[+-]?\s*{_COEF}?\s*\*?\s*{_VAR}\s*)(?:[+-]\s*{_COEF}?\s*\*?\s*{_VAR}\s*)*)"
    rf"=\s*({_NUM}|[-+]?\\[dt]?frac\{{\d+\}}\{{\d+\}})(?![\w./])"
)


def _var_key(v: str) -> tuple[int, int]:
    v = v.replace("_", "").replace("{", "").replace("}", "")
    if v in "xyzw" and len(v) == 1:
        return (0, "xyzw".index(v))
    return (1, int(v[1:]))


def parse_equations(text: str) -> tuple[Matrix, Vector, list[str]] | None:
    """連立1次方程式を A・b・変数の順に書き出す。2本以上で、どの式も「文字の項 = 定数」の形のときだけ。

    係数の省略は 1（「- y」は -1）、現れない変数は 0 とする。移項や約分はしない。
    """
    norm = normalize_text(text)
    eqs = []
    for m in _EQ_RE.finditer(norm):
        lhs, rhs = m.group(1), m.group(2)
        terms: dict[str, str] = {}
        consumed = 0
        for t in _TERM_RE.finditer(lhs):
            if lhs[consumed:t.start()].strip():
                return None   # 定数項など、読めない所がある
            sign, coef, var = t.group(1), t.group(2), t.group(3)
            key = var.replace("_", "").replace("{", "").replace("}", "")
            if key in terms:
                return None   # 同じ変数が2回（まとめるには計算が要る）
            c = normalize_entry(coef) if coef else "1"
            terms[key] = ("-" + c) if sign == "-" else c
            consumed = t.end()
        if lhs[consumed:].strip() or not terms:
            return None
        eqs.append((terms, normalize_entry(rhs), m.start(), m.end()))
    if len(eqs) < 2 or len(eqs) != norm.count("="):
        return None   # 読めなかった式がある（「x + y - 3 = 0」など）
    variables = sorted({v for t, *_ in eqs for v in t}, key=_var_key)
    kinds = {_var_key(v)[0] for v in variables}
    if len(kinds) != 1:
        return None   # x と x1 が混ざっている
    A = [[t.get(v, "0") for v in variables] for t, *_ in eqs]
    b = [rhs for _, rhs, *_ in eqs]
    return A, b, variables


def equations_span(text: str) -> str:
    norm = normalize_text(text)
    ms = list(_EQ_RE.finditer(norm))
    return norm[ms[0].start():ms[-1].end()].strip() if ms else ""


# ---------------------------------------------------------------------------
# 操作の判定
# ---------------------------------------------------------------------------

# (操作, 強いキーワード, 弱いキーワード)。弱いキーワードは、強いキーワードが1つも無いときだけ数える
_OP_RULES: list[tuple[Operation, str, str | None]] = [
    ("diagonalize", r"対角化|diagonali[sz]", None),
    ("eigen", r"固有値|固有ベクトル|固有多項式|固有方程式|eigen", None),
    ("independence", r"[1一]次独立|[1一]次従属|線形独立|線形従属|linearly\s+(?:in)?dependent|independen", None),
    ("inverse", r"逆行列|逆変換|inverse|\^\s*\{?\s*-\s*1\s*\}?", None),
    ("det", r"行列式|determinant|(?<![a-z])det(?![a-z])", None),
    ("rank", r"階数|ランク|(?<![a-z])rank(?![a-z])", None),
    ("rref", r"簡約化|簡約形|簡約な階段|階段行列|(?<![a-z])rref(?![a-z])|reduced\s+row", r"掃き?出"),
    ("solve", r"連立|(?<![a-z])solve(?![a-z])|拡大係数行列",
     r"解け|解いて|解きなさい|解き方|(?<!分)解を求め|解く|(?<![分理])解は|(?<![分理])解を教え"),
    ("transpose", r"転置|transpose|\^\s*\{?\s*T\s*\}?(?![a-z])", None),
    ("inner", r"内積|inner\s+product|dot\s+product", None),
    ("cross", r"外積|cross\s+product|ベクトル積", None),
    ("norm", r"大きさ|ノルム|(?<![a-z])norm(?![a-z])|長さ", None),
    ("power", r"\d+\s*乗|[nｎ]\s*乗|累乗|べき乗|\^\s*\{?\s*(?:\d+|n)\s*\}?", r"べき"),
    ("product", r"(?<![内外量面体ー])積(?!分)|(?<![a-z])product(?![a-z])|掛け|(?:右|左)から\s*かけ|をかけ(?:ると|て|た)",
     r"どこに移|に移される|に移る|写される|の像"),  # 「1次変換で点 (1, −2) はどこに移る？」は行列とベクトルの積
    ("lu", r"(?<![a-z])lu\s*(?:分解|decomposition|factori[sz]ation)", None),
    ("gram_schmidt", r"グラム|シュミット|gram|schmidt|直交化", None),
    ("cayley_hamilton", r"ケイリー|ケーリー|ハミルトン|cayley|hamilton", None),
    ("jordan", r"ジョルダン|jordan", None),
]
# 一緒に出たとき、前の操作が後の操作を含む（対角化の問題には「固有値」も出てくる など）
_SUBSUMES: list[tuple[Operation, Operation]] = [
    ("diagonalize", "eigen"),
    ("power", "diagonalize"),
    ("power", "eigen"),
    ("power", "product"),
    ("inverse", "det"),       # 「行列式を使って逆行列を」→ 逆行列
    ("solve", "rref"),
    ("inverse", "rref"),
    ("rank", "rref"),
    ("independence", "rank"),
    ("independence", "det"),
    ("cross", "product"),
    ("inner", "product"),
    ("jordan", "eigen"),
    ("jordan", "diagonalize"),
    ("cayley_hamilton", "eigen"),
    ("cayley_hamilton", "power"),
    ("gram_schmidt", "independence"),
    ("gram_schmidt", "inner"),
    ("lu", "det"),
]


# 数の空間の右肩（ℝ³・ℝⁿ・\mathbb{R}^3・x ∈ R^3）は累乗ではない。正規化（NFKC）で ℝ が R に、³ が ^3 になる前に外す。
# hv の i296「W={x∈ℝ³ | …} の基底と次元を、係数行列 [[1,1,2],[2,1,3]] の掃き出し法で」を、2×3 の行列の 3 乗にしていた
_SPACE_POW = re.compile(r"(?:[ℝℂ]|\\mathbb\s*\{\s*[RCK]\s*\}|(?<=∈)\s*[RCK]|(?<=∈ )[RCK]|(?<=\\in )[RCK])"
                        r"\s*(?:\^\s*\{?\s*[0-9nm]+\s*\}?|[²³ⁿ])")


def strip_space_powers(text: str) -> str:
    return _SPACE_POW.sub(" ", text or "")


def detect_operations(text: str) -> list[Operation]:
    """当てはまる操作を、包含関係で整理して返す（1つなら判定がはっきりしている）。"""
    text = strip_space_powers(text)
    norm = normalize_text(text)
    low = norm.lower()
    # LaTeX の \begin{array}{cc|c} などの中のキーワード誤検出を避ける
    low = re.sub(r"\\(?:begin|end)\{[a-z]+\}(\{[^{}]*\})?", " ", low)
    # 縦ベクトルの書き方「(1, 2, 3)^T」は転置の問題ではない
    norm = re.sub(r"\)\s*\^\s*\{?\s*T\s*\}?", ")", norm)
    strong: list[Operation] = []
    weak: list[Operation] = []
    for op, s_pat, w_pat in _OP_RULES:
        pat_text = norm if op in ("transpose", "power", "inverse") else low
        if re.search(s_pat, pat_text, re.I if op not in ("transpose",) else 0):
            strong.append(op)
        elif w_pat and re.search(w_pat, low):
            weak.append(op)
    ops = strong or weak
    for big, small in _SUBSUMES:
        if big in ops and small in ops:
            ops.remove(small)
    return ops


def detect_operation(text: str) -> Operation | None:
    """文のキーワードから操作を1つ選ぶ。複数あるときは優先順の先頭、無ければ None。"""
    ops = detect_operations(text)
    return ops[0] if ops else None


def detect_method_hint(text: str) -> str | None:
    norm = normalize_text(text)
    if re.search(r"サラス|sarrus", norm, re.I):
        return "sarrus"
    if re.search(r"クラメル|cramer", norm, re.I):             # 「クラメルの公式で解いて」
        return "cramer"
    if re.search(r"逆行列\s*(?:を|で)?\s*(?:使|用|利用)|逆行列\s*で\s*解", norm):  # 「逆行列を使って解いて」
        return "inverse_method"
    # 「くくり出しと基本変形で」「余因子展開と基本変形を組み合わせて」は、教科書の計算法（共通因子をくくり出し、
    # 基本変形で 1 列目に 0 を作り、余因子展開で次数を下げる）。余因子だけ・掃き出しだけに読むと、指定の方法を使わなかった（4 つ目の 60 問）
    if re.search(r"くくり出|くくりだ|括り出|次数を?下げ", norm) or (
            re.search(r"余因子|cofactor", norm, re.I) and re.search(r"基本変形|掃き?出|組み?合わ", norm)):
        return "textbook"
    if re.search(r"余因子|cofactor", norm, re.I):
        return "cofactor"
    if re.search(r"三角|triangular", norm, re.I):          # 「上三角にして」→ 上三角にして対角成分を掛ける方法
        return "triangular"
    if re.search(r"掃き?出|基本変形|row\s*reduc|gauss", norm, re.I):
        return "row_reduction"
    if re.search(r"公式|formula", norm, re.I):
        return "formula"
    return None


def detect_power_n(text: str) -> str | None:
    norm = normalize_text(strip_space_powers(text))
    ms = set(re.findall(r"\^\s*\{?\s*(\d+|n)\s*\}?", norm)) | set(re.findall(r"(\d+|n)\s*乗", norm))
    return ms.pop() if len(ms) == 1 else None


# ---------------------------------------------------------------------------
# LLM を使わない書き出し
# ---------------------------------------------------------------------------

_SINGLE_MATRIX_OPS = {"det", "inverse", "rank", "rref", "eigen", "diagonalize", "power", "transpose"}


def _numeric(rows: list[list[str]]) -> bool:
    return all(is_number(e) for r in rows for e in r)


def _as_vector(f: FoundMatrix) -> Vector | None:
    rows = f.matrix
    if len(rows) == 1:
        return list(rows[0])
    if all(len(r) == 1 for r in rows):
        return [r[0] for r in rows]
    return None


def try_parse(text: str) -> ExtractedProblem | None:
    """必要な行列・ベクトルが過不足なく、操作もはっきりしているときだけ、LLM を使わずに書き出す。迷えば None。"""
    if not text or not text.strip():
        return None
    sc = scan(text)
    ops = detect_operations(text)
    mats = sc.matrices
    if not ops and bar_determinant(text, sc):
        ops = ["det"]   # |A| の形だけで操作の言葉が無い
    if len(ops) != 1:
        return None
    op = ops[0]
    hint = detect_method_hint(text)

    def span(start: int, end: int) -> str:
        return sc.text[start:end].strip()

    if op in _SINGLE_MATRIX_OPS:
        if len(mats) != 1 or sc.vectors or not _numeric(mats[0].matrix) or mats[0].augmented:
            return None
        params: dict[str, str] = {}
        if op == "power":
            n = detect_power_n(text)
            if n is None:
                return None
            if len(mats[0].matrix) != len(mats[0].matrix[0]):
                return None  # 累乗は正方行列だけ（2×3 の行列の 3 乗を「読み取りの確認」に回していた：hv の i296）
            params["n"] = n
        if sc.leftover_numbers and op != "power":
            return None   # 行列の外に数がある（別の行列の一部かもしれない）
        f = mats[0]
        return ExtractedProblem(
            operation=op, matrices={"A": f.matrix}, params=params,
            method_hint=hint, source_text_span=span(f.start, f.end),
        )

    if op == "solve":
        if len(mats) == 1 and not sc.vectors and _numeric(mats[0].matrix) and not sc.leftover_numbers:
            f = mats[0]
            if f.augmented or re.search(r"拡大係数", sc.text):
                return ExtractedProblem(operation="solve", matrices={"Ab": f.matrix},
                                        method_hint=hint, source_text_span=span(f.start, f.end))
            return None   # 係数行列だけか拡大係数行列か決まらない
        if not mats and not sc.vectors:
            eq = parse_equations(text)
            if eq is None:
                return None
            A, b, _vars = eq
            if not _numeric(A) or not all(is_number(x) for x in b):
                return None
            return ExtractedProblem(operation="solve", matrices={"A": A}, vectors={"b": b},
                                    method_hint=hint, source_text_span=equations_span(text))
        return None

    if op == "product":
        if len(mats) != 2 or sc.vectors or sc.leftover_numbers or not all(_numeric(f.matrix) for f in mats):
            return None
        names = [f.name for f in mats]
        if not (names[0] and names[1] and names[0] != names[1]):
            names = ["A", "B"]
        return ExtractedProblem(
            operation="product",
            matrices={names[0]: mats[0].matrix, names[1]: mats[1].matrix},
            method_hint=hint, source_text_span=span(mats[0].start, mats[1].end),
        )

    if op in ("inner", "cross", "norm", "independence"):
        items: list[tuple[int, int, Vector, str | None]] = [(v.start, v.end, v.vector, v.name) for v in sc.vectors]
        for f in mats:
            vec = _as_vector(f)
            if vec is None:
                return None
            items.append((f.start, f.end, vec, f.name))
        items.sort(key=lambda x: x[0])
        if sc.leftover_numbers or not all(is_number(e) for it in items for e in it[2]):
            return None
        need = {"inner": 2, "cross": 2, "norm": 1}.get(op)
        if need is not None and len(items) != need:
            return None
        if op == "independence" and len(items) < 2:
            return None
        src = span(items[0][0], items[-1][1])
        if op == "independence":
            return ExtractedProblem(operation="independence",
                                    matrices={"vectors": [it[2] for it in items]},
                                    method_hint=hint, source_text_span=src)
        names = [it[3] for it in items]
        if len(set(names)) != len(names) or not all(names):
            names = ["a", "b"][: len(items)]
        return ExtractedProblem(operation=op, vectors={n: it[2] for n, it in zip(names, items)},
                                method_hint=hint, source_text_span=src)

    return None
