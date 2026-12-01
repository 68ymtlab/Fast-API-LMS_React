"""説明の回答に入れる数値の例を、計算エンジン（sympy）で作る（検算 1）。

教科書外（none）や一部だけ教科書にある（partial）回答では、モデルが自分で数値の例を計算すると誤る
（rag/reports/tutor_v2_think_vs_nothink/：ランクの説明で |1 2; 1 1| = 1 など）。そこで:
  1. モデルには「どの計算を、どんな小さな行列で例にするか」だけを決めさせる（plan）
  2. 計算エンジンで計算する（途中の段・答え・本文に使ってよい数）
  3. 説明はプレースホルダ（{{S1.after}} など）で例を参照して書かせ、システムが値を入れる
  4. 本文の数が計算結果と合うか確かめる（check）。合わなければ1回書き直し、それでもだめなら定型の例に差し替える
"""
from __future__ import annotations

import math

import re
from typing import get_args

from calc.schema import ExtractedProblem, Operation

from . import generate as G
from .verify import allowed_set, check_numbers, numbers_in_text

# 操作ごとの日本語名と、入力の決まり（計算エンジンの契約と同じ）
OPS_DESC = {
    "det": ("行列式", "matrices.A（正方行列）"),
    "inverse": ("逆行列", "matrices.A（正方行列）"),
    "solve": ("連立1次方程式", "matrices.A（係数）と vectors.b（右辺）"),
    "rank": ("階数（ランク）", "matrices.A"),
    "rref": ("掃き出して階段形にする", "matrices.A"),
    "eigen": ("固有値・固有ベクトル", "matrices.A（正方行列）"),
    "diagonalize": ("対角化", "matrices.A（正方行列）"),
    "power": ("行列の n 乗", "matrices.A と params.n（2〜10）"),
    "product": ("行列の積", "matrices.A と matrices.B"),
    "transpose": ("転置", "matrices.A"),
    "independence": ("1次独立かどうか", "matrices.vectors（各行が1本のベクトル）"),
    "inner": ("内積", "vectors.a と vectors.b"),
    "cross": ("外積", "vectors.a と vectors.b（3次元）"),
    "norm": ("ベクトルの大きさ", "vectors.a"),
    "lu": ("LU 分解", "matrices.A（正方行列）"),
    "gram_schmidt": ("グラム・シュミットの直交化", "matrices.vectors（各行が1本のベクトル）"),
    "cayley_hamilton": ("ケイリー・ハミルトンの定理の確かめ", "matrices.A（正方行列）"),
    "jordan": ("ジョルダン標準形", "matrices.A（正方行列）"),
}
MAX_ENTRY = 9
MAX_SIZE = 3
SMALL_OK = ["0", "1", "2", "3"]


def available_ops() -> list[str]:
    """計算エンジンが受け付ける操作のうち、説明のある操作（エンジンに足されたら自動で使える）。"""
    return [op for op in get_args(Operation) if op in OPS_DESC]


PLAN_SYSTEM = """あなたは、線形代数の質問への説明に「数値の例」を入れるかを決め、例の中身を選ぶ係です。計算はしません。
- 説明に具体的な数値の例があると分かりやすく、下の一覧の計算で例が作れるときだけ use_example を true にする。
  定義だけで足りる質問、一覧に無い計算が要る質問は false。
- 例は、その考え方の要点が見える小さな例にする。成分は -9〜9 の整数、行列は 2×2 か 3×3（ベクトルは3次元まで）。
  例：ランクの例なら、ランクが行数より小さくなる行列。
- すでに答えの形になっている行列（対角行列、三角行列、ジョルダン標準形そのもの、単位行列）は例に選ばない。
- 入力は一覧の「入力」の決まりどおりに書く。成分は文字列で書く（例 "2"）。"""


def _plan_schema(ops: list[str]) -> dict:
    return {"type": "object", "properties": {
        "use_example": {"type": "boolean"},
        "operation": {"type": "string", "enum": ops + ["none"]},
        "matrices": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}},
        "vectors": {"type": "object", "additionalProperties": {"type": "array", "items": {"type": "string"}}},
        "params": {"type": "object", "additionalProperties": {"type": "string"}},
        "reason": {"type": "string", "maxLength": 80}},
        "required": ["use_example", "operation", "matrices", "vectors", "params", "reason"], "additionalProperties": False}


def plan_user(question: str, ops: list[str]) -> str:
    lines = [f"- {op}: {OPS_DESC[op][0]}（入力: {OPS_DESC[op][1]}）" for op in ops]
    return f"学生の質問: {question}\n\n作れる計算の一覧:\n" + "\n".join(lines)


_INT_RE = re.compile(r"^-?\d+$")


def validate(d: dict) -> tuple[ExtractedProblem | None, str]:
    """小さな整数の例だけを通す。"""
    if not isinstance(d, dict) or not d.get("use_example") or d.get("operation") in (None, "none"):
        return None, "no_example"
    op = d["operation"]
    if op not in available_ops():
        return None, f"unsupported_op:{op}"
    mats = {k: v for k, v in (d.get("matrices") or {}).items() if v}
    vecs = {k: v for k, v in (d.get("vectors") or {}).items() if v}
    for name, M in mats.items():
        if not isinstance(M, list) or not all(isinstance(r, list) and r for r in M):
            return None, f"bad_matrix:{name}"
        if len({len(r) for r in M}) != 1 or len(M) > MAX_SIZE + (1 if name in ("vectors", "Ab") else 0) or len(M[0]) > MAX_SIZE + 1:
            return None, f"bad_shape:{name}"
        for r in M:
            for x in r:
                if not _INT_RE.match(str(x).strip()) or abs(int(x)) > MAX_ENTRY:
                    return None, f"not_small_int:{name}"
    for name, v in vecs.items():
        if not isinstance(v, list) or len(v) > MAX_SIZE + 1 or not all(_INT_RE.match(str(x).strip()) and abs(int(x)) <= MAX_ENTRY for x in v):
            return None, f"bad_vector:{name}"
    params = {k: str(v) for k, v in (d.get("params") or {}).items()}
    if op == "power" and not (params.get("n", "").isdigit() and 2 <= int(params["n"]) <= 10):
        return None, "bad_power_n"
    try:
        p = ExtractedProblem(operation=op, matrices={k: [[str(x).strip() for x in r] for r in M] for k, M in mats.items()},
                             vectors={k: [str(x).strip() for x in v] for k, v in vecs.items()}, params=params,
                             source_text_span="worked_example")
    except Exception as exc:  # noqa: BLE001
        return None, f"schema:{type(exc).__name__}"
    return p, "ok"


# すでに答えの形の例を選んだときに使う、操作ごとの定番の例（要点が見える小さな行列）
DEFAULT_EXAMPLES = {
    "jordan": [["3", "1"], ["-1", "1"]],          # 固有値 2 が重なり、固有ベクトルが1本だけ
    "diagonalize": [["1", "1"], ["4", "1"]],      # 教科書の例題4.1・4.3 と同じ行列
    "eigen": [["1", "1"], ["4", "1"]],
    "lu": [["2", "1", "1"], ["4", "3", "3"], ["8", "7", "9"]],
}
# 行列式の例は、符号ごとに形の見やすい行列（列の向きが十分ちがう）
DEFAULT_DET = {1: [["2", "1"], ["1", "2"]], -1: [["1", "2"], ["2", "1"]]}


def trivial_reason(p: ExtractedProblem) -> str | None:
    """すでに答えの形になっている行列（例として意味が薄い）なら、その理由。"""
    A = p.matrices.get("A")
    if not A or len(A) != len(A[0]):
        return None
    n = len(A)
    v = [[int(x) for x in r] for r in A]
    lower_zero = all(v[i][j] == 0 for i in range(n) for j in range(i))
    upper_zero = all(v[i][j] == 0 for i in range(n) for j in range(i + 1, n))
    if p.operation in ("diagonalize", "eigen", "jordan") and lower_zero and upper_zero:
        return "すでに対角行列"
    if p.operation == "jordan" and lower_zero and all(
            v[i][j] == 0 for i in range(n) for j in range(i + 2, n)) and all(
            v[i][i + 1] in (0, 1) and (v[i][i + 1] == 0 or v[i][i] == v[i + 1][i + 1]) for i in range(n - 1)):
        return "すでにジョルダン標準形"
    if p.operation == "lu" and (lower_zero or upper_zero):
        return "すでに三角行列"
    if p.operation == "det" and n == 2 and _thin_2x2(v):
        return "2本の列がほぼ同じ向き（面積の図が細い線になる）"
    return None


def _thin_2x2(v) -> bool:
    """2×2 で、列ベクトルの間の角が小さい（sin < 0.3）。det が 0 の行列はわざと選んだ例なので除く。
    例 (1 2 / 3 4) は列 (1,3) と (2,4) の角が約8°で、行列式の意味の図にすると平行四辺形が線にしか見えない。"""
    d = v[0][0] * v[1][1] - v[0][1] * v[1][0]
    n1 = math.hypot(v[0][0], v[1][0])
    n2 = math.hypot(v[0][1], v[1][1])
    return d != 0 and n1 > 0 and n2 > 0 and abs(d) / (n1 * n2) < 0.3


def build(ctx, question: str) -> dict | None:
    """例を決めて計算する。使える例ができなければ None（理由は debug に残す）。"""
    ops = available_ops()
    info: dict = {"ops": len(ops)}
    ctx.debug["worked_example"] = info
    d = ctx.llm.json("example_plan", PLAN_SYSTEM, plan_user(question, ops), schema_name="example_plan",
                     schema=_plan_schema(ops), max_tokens=300, temperature=0.0)
    info["plan"] = d
    p, why = validate(d)
    info["validate"] = why
    if p is None:
        return None
    triv = trivial_reason(p)
    if triv:
        # 指示だけでは守られず（ジョルダン標準形の例にジョルダン標準形そのものを選ぶ）、選び直させても同じ行列を選んだ。
        # そこで、操作ごとの定番の例に差しかえる（計算はエンジンがするので、例の正しさは変わらない）
        info["rejected"] = triv
        default = DEFAULT_EXAMPLES.get(p.operation)
        if p.operation == "det":
            A0 = p.matrices["A"]
            sign = 1 if int(A0[0][0]) * int(A0[1][1]) - int(A0[0][1]) * int(A0[1][0]) > 0 else -1
            default = DEFAULT_DET[sign]
        if default is None:
            info["validate"] = "trivial"
            return None
        p = ExtractedProblem(operation=p.operation, matrices={"A": default}, source_text_span="worked_example_default")
        info["validate"] = "default_example"
    from . import exercise_hint as EH
    if EH.match(p):  # 演習の行列を説明の例に使うと答えが見えてしまう
        info["rejected"] = "exercise_matrix"
        default = DEFAULT_EXAMPLES.get(p.operation)
        if default is None or EH.match(ExtractedProblem(operation=p.operation, matrices={"A": default})):
            info["validate"] = "exercise_matrix"
            return None
        p = ExtractedProblem(operation=p.operation, matrices={"A": default}, source_text_span="worked_example_default")
    res = ctx.deps.compute(p)
    info["special_case"] = res.special_case
    info["answer"] = res.answer
    if res.special_case != "none" or not res.steps:
        info["skip"] = "special_or_no_steps"
        return None
    ph = G.placeholders(p, res)
    allowed = G.calc_allowed(p, res) | allowed_set(numbers_in_text(question)) | allowed_set(SMALL_OK)
    names = sorted(ph)
    op_ja = OPS_DESC[p.operation][0]
    block = "\n".join([
        "計算済みの例（計算はシステムが sympy で済ませた。説明の中の数値の例は、これだけを使う）:",
        f"計算: {op_ja}" + (f" ／ 例の入力: {{{{{_main_name(p)}}}}}" if _main_name(p) in ph else ""),
        "手順:", *G._step_lines(res, ph),
        f"答え: {{{{answer}}}}（中身: {res.answer}）",
        "使えるプレースホルダ: " + "、".join(f"{{{{{n}}}}}" for n in names),
        "例の部分の書き方の見本（この形で、プレースホルダを使って書く）:",
        *_skeleton(p, res, ph),
        "例の書き方:",
        "- 数値の例はこの計算済みの例だけを使う。別の数値の例を作らない。数を自分で計算して書かない。",
        "- 数の入った行列やベクトルを自分で書かない（\\begin{pmatrix} の中に数字を書かない）。行列は必ずプレースホルダで書く。",
        "- 例の行列・途中の行列・答えはプレースホルダで書く（そのまま書けば、システムが正しい値に置きかえる。$ で囲まなくてよい）。",
        "- 手順の段の名前（何をする段か）と行基本変形の番号は、上の手順に書いたものをそのまま使う。",
    ])
    info.update(used=True, operation=p.operation, problem=p.model_dump(), steps=len(res.steps), placeholders=names)
    return {"problem": p, "result": res, "ph": ph, "allowed": allowed, "block": block}


def _skeleton(p: ExtractedProblem, res, ph: dict) -> list[str]:
    """例の部分の見本（段ごとに、操作と結果をプレースホルダで書いた文）。"""
    from .generate import CIRCLED

    main = _main_name(p)
    lines = [f"例として {{{{{main}}}}} を考えます。" if main in ph else "例を考えます。"]
    for i, st in enumerate(res.steps):
        mark = CIRCLED[i] if i < len(CIRCLED) else f"({i + 1})"
        parts = [f"{mark} {st.label}："]
        if f"{st.id}.ops" in ph:
            parts.append(f"{{{{{st.id}.ops}}}}。")
        if f"{st.id}.value" in ph and st.label.endswith("を解く"):
            # 固有ベクトルの段の結果は変形後の行列ではなく、読み取ったベクトル（「結果は (0 1 / 0 0)」で混乱した）。
            # 操作の中に「よって x = …」があれば、それで足りる
            if _norm_minus(st.value) not in _norm_minus("".join(st.ops)):
                parts.append(f"結果は {{{{{st.id}.value}}}} です。")
        elif f"{st.id}.after" in ph:
            parts.append(f"結果は {{{{{st.id}.after}}}} です。")
        elif f"{st.id}.value" in ph and _norm_minus(st.value) not in _norm_minus("".join(st.ops)):
            parts.append(f"結果は {{{{{st.id}.value}}}} です。")
        lines.append(" ".join(parts))
    # 説明用の例は「答え」ではない（意味を聞く質問に「答えは det A = −3 です」と入って焦点がぼけた：比較 4 回目）。
    # 最後の段で値が出ているなら、結果をくり返さない
    last = res.steps[-1] if res.steps else None
    if not (last and last.value):
        lines.append("この例では {{answer}} となります。")
    return lines


def _norm_minus(s: str | None) -> str:
    return re.sub(r"\s+", "", (s or "").replace("−", "-").replace("－", "-"))


def _main_name(p: ExtractedProblem) -> str:
    if p.matrices:
        return "A" if "A" in p.matrices else sorted(p.matrices)[0]
    if "a" in p.vectors:  # generate.placeholders と同じ名前（行列にも a があるときだけ vec_a）
        return "vec_a" if "a" in p.matrices else "a"
    return "answer"


# ---------------------------------------------------------------------------
# 検算：数だけでなく、本文の行列・ベクトルが計算結果のものと一致するか
# （数だけを見ると、使ってよい数を並べ替えた作り話の行列が通ってしまった：ランクの例で実際に起きた）
# ---------------------------------------------------------------------------

_MAT_RE = re.compile(r"\\begin\{([pvbB]?matrix)\}(.*?)\\end\{\1\}", re.S)
_TUPLE_RE = re.compile(r"\(\s*([^()]*?\d[^()]*?(?:,\s*[^()]*?){1,5})\s*\)")
_FRAC_IN = re.compile(r"\\[dt]?frac\s*\{\s*(-?\d+)\s*\}\s*\{\s*(\d+)\s*\}")


def _cell(x: str) -> str | None:
    """1つの成分を正規化した文字列に。数でないもの（文字・*・\\cdots など）は None。"""
    from calc.engine import normalize_value

    t = _FRAC_IN.sub(lambda m: f"{m.group(1)}/{m.group(2)}", str(x))
    t = re.sub(r"\\left|\\right|\\,|\\;|\\!|\s|\{|\}", "", t).replace("−", "-")
    if not re.fullmatch(r"-?\d+(?:/\d+)?(?:\.\d+)?", t):
        return None
    try:
        return normalize_value(t)
    except Exception:  # noqa: BLE001
        return None


def _rows(M) -> tuple | None:
    rows = []
    for r in M:
        cells = [_cell(c) for c in (r if isinstance(r, (list, tuple)) else [r])]
        if any(c is None for c in cells):
            return None
        rows.append(tuple(cells))
    return tuple(rows) if rows else None


def _known(ex: dict) -> tuple[set, set]:
    """計算結果に出てくる行列とベクトル（行・列も含む）。"""
    p, res = ex["problem"], ex["result"]
    mats: list = list(p.matrices.values())
    vecs: list = list(p.vectors.values())
    for st in res.steps:
        for M in (st.before, st.after):
            if M:
                mats.append(M)

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list) and v and all(isinstance(r, list) for r in v):
            mats.append(v)
        elif isinstance(v, list) and v and all(isinstance(x, (str, int, float)) for x in v):
            vecs.append(v)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(res.structured or {})
    M_ok, V_ok = set(), set()
    for M in mats:
        R = _rows(M)
        if R:
            M_ok.add(R)
            for r in R:
                V_ok.add(r)
            for c in zip(*R):
                V_ok.add(tuple(c))
                M_ok.add(tuple((x,) for x in c))  # 列ベクトルとして書かれた場合
    for v in vecs:
        R = _rows([[x] for x in v])
        if R:
            V_ok.add(tuple(x[0] for x in R))
            M_ok.add(R)
    return M_ok, V_ok


def check_structures(body: str, ex: dict) -> list[str]:
    """本文に自分で書いた数の行列・ベクトルのうち、計算結果に無いもの。"""
    M_ok, V_ok = _known(ex)
    bad = []
    for m in _MAT_RE.finditer(body):
        rows = [r for r in re.split(r"\\\\", m.group(2)) if r.strip()]
        R = _rows([r.split("&") for r in rows])
        if R is None:  # 文字や * を含む一般形の行列は対象外
            continue
        if R not in M_ok:
            bad.append(m.group(0)[:80])
    # 成分の位置「(2,1) 成分」「(2,1)・(3,1)」と、手順の段の名前（計算結果の文をそのまま使う）はベクトルではない
    scan = re.sub(r"\{\{[^}]*\}\}", " ", body)
    for st in ex["result"].steps:
        if st.label:
            scan = scan.replace(st.label, " ")
    scan = re.sub(r"[(（]\s*\d+\s*[,，、]\s*\d+\s*[)）](?=\s*(?:[・、,と]\s*[(（]|成分|の成分|\$?\s*成分))", " ", scan)
    scan = re.sub(r"(?<=[・、と])\s*[(（]\s*\d+\s*[,，、]\s*\d+\s*[)）]", " ", scan)
    for m in _TUPLE_RE.finditer(scan):
        cells = [c for c in m.group(1).split(",")]
        R = _rows([cells])
        if R is None or len(R[0]) < 2:
            continue
        if R[0] not in V_ok:
            bad.append(m.group(0)[:60])
    return bad


def check(text: str, ex: dict) -> dict:
    """本文（プレースホルダを埋める前、図の行を除く）の数と、行列・ベクトルが計算結果と合うか。"""
    from . import figures as FG

    body = FG.strip_tokens(text)
    chk = check_numbers(body, ex["allowed"])
    _, unknown = G.render(body, ex["ph"])
    structs = check_structures(body, ex)
    return {"ok": chk["ok"] and not unknown and not structs, "not_allowed": chk["not_allowed"] + structs,
            "unknown": unknown, "structures_bad": structs, "numbers_found": chk["numbers_found"][:40]}


def render(text: str, ex: dict) -> str:
    out, _ = G.render(text, ex["ph"])
    return out


NO_NUMBERS_INSTRUCTION = ("数値の例は書かない（システムが計算を確かめられないため）。具体的な数を成分に持つ行列やベクトル、"
                          "数どうしの計算（「2 × 3 − 1 × 0 = 6」のような式）は書かず、記号（$A$、$\\lambda$、$a_{ij}$ など）と言葉で説明する。"
                          "数の例はシステムが計算して別に付ける。")


# 文の中の数の計算（「6 × 3 − 0 × 0 = 6」「2·3 − 1·0 = 6」「(1+2)/3 = 1」）。2×2 行列の「2×2」は大きさなので除く
_SUBSCRIPT = re.compile(r"_\{?\d+\}?|[₀-₉]+|\^\{?[-−]?\d+\}?")
_ARITH = re.compile(r"(?<![\w.])[-−]?\d+(?:\.\d+)?(?:/\d+)?\s*(?:[×\*·]|\\times|\\cdot)\s*\(?[-−]?\d")
_ARITH_EQ = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*[+\-−]\s*\d+(?:\.\d+)?[^=。\n]{0,24}=\s*[-−]?\d")
_SIZE = re.compile(r"\d\s*(?:[×\*]|\\times)\s*\d\s*(?:の)?(?:行列|型|正方行列|次)")


def numeric_claims(text: str) -> list[str]:
    """文の中で、数どうしを計算している所（確かめていない数の計算）。"""
    out = []
    for seg in re.split(r"(?<=[。\n])", text or ""):
        s = _SUBSCRIPT.sub(" ", _SIZE.sub(" ", seg))
        # {{A}} などのプレースホルダも、本文に数を書こうとしたもの（本文の例はもう埋めない）
        if _ARITH.search(s) or _ARITH_EQ.search(s) or re.search(r"\{\{\s*[A-Za-z_][\w.]*\s*\}\}", seg):
            out.append(seg.strip()[:80])
    return out


def strip_unchecked(text: str) -> tuple[str, list[str]]:
    """確かめていない数の行列・数の計算を含む文と別行の数式を消す（書き直しても残ったとき）。"""
    removed = []
    paras = []
    for para in (text or "").split("\n\n"):
        if re.fullmatch(r"\s*\$\$.*\$\$\s*", para, re.S) and (numeric_structures(para) or numeric_claims(para)):
            removed.append(para.strip()[:80])
            continue
        if para.lstrip().startswith(("[[fig:", "**比べてみる**", "（検算：", "<!--")):
            paras.append(para)
            continue
        keep = []
        for sent in re.split(r"(?<=。)", para):
            if sent.strip() and (numeric_structures(sent) or numeric_claims(sent)):
                removed.append(sent.strip()[:80])
                continue
            keep.append(sent)
        if "".join(keep).strip():
            paras.append("".join(keep))
    return "\n\n".join(paras), removed


def numeric_structures(text: str) -> list[str]:
    """数を成分に持つ行列（確かめていない数値の計算）。記号だけの一般形の行列は含めない。"""
    out = []
    for m in _MAT_RE.finditer(text or ""):
        cells = [c for r in re.split(r"\\\\", m.group(2)) for c in r.split("&") if c.strip()]
        if cells and sum(1 for c in cells if _cell(c) is not None) >= max(2, len(cells) // 2):
            out.append(m.group(0)[:60])
    return out


def fallback_block(ex: dict) -> str:
    """説明の最後に付ける計算の例（計算エンジンの問題・手順・答え・検算をそのまま並べる。数はすべてコード）。"""
    return "**計算の例**（数はシステムが計算）\n\n" + G.deterministic_calc_text(ex["problem"], ex["result"])


EXAMPLE_NOTE = ("回答の最後に、システムが計算した例（{op}）を手順つきで付ける。本文では数の例や数どうしの計算を書かず、"
                "必要なら「下の計算の例」と触れるだけにする。例の数を本文に書き写さず、例が何を示しているか"
                "（例の行列が可換かどうか、どんな結果になるか など）も本文で言い切らない（例の中身は本文の書き手には確かめられない）。")
