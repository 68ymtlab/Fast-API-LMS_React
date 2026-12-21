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
  やり方・手順を説明する例は、手順が何段か見える大きさにする（余因子展開・掃き出し法・逆行列の行基本変形は 3×3 か、手順が 2 段以上ある 2×2）。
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
    "rref": [["1", "2", "1"], ["2", "5", "3"], ["1", "3", "4"]],  # RANGE_DEFAULTS と同じ（列を飛ばさない）
}
# 行列式の例は、符号ごとに形の見やすい行列（列の向きが十分ちがう）
DEFAULT_DET = {1: [["2", "1"], ["1", "2"]], -1: [["1", "2"], ["2", "1"]]}
# 選んだ操作は使えるが、数が大きすぎる（MAX_ENTRY を超える）・ベクトルの形が悪いときに使う、操作ごとの定番の入力。
# 2026-12-17 の再現：掃き出し法の続きの質問で、選んだ 3 次の行列に 10 が入っていて例が出なかった。上限を広げても同じことが
# 起き、選び直させると数秒遅くなる（Codex の意見）。数はすべて手で作った小さな整数（解が 1 つ・逆行列がある）
RANGE_DEFAULTS = {
    "rref": {"A": DEFAULT_EXAMPLES["rref"]},
    "solve": {"Ab": [["2", "1", "5"], ["1", "3", "5"]]},
    "inverse": {"A": [["2", "1"], ["1", "1"]]},
    "det": {"A": DEFAULT_DET[1]},
}


# 「別の例で」「教科書以外の例で」と頼まれたときに使う、操作ごとの例の候補（まだ見せていないものを前から使う）。
# 数はすべて手で作った小さな整数（教科書の例の数ではない）。どれも計算エンジンで解き、特別な場合・手順の無いものは使わない
ALT_EXAMPLES = {
    "inverse": [{"A": [["2", "1"], ["1", "1"]]}, {"A": [["3", "1"], ["5", "2"]]}, {"A": [["3", "2"], ["1", "1"]]},
                {"A": [["2", "3"], ["1", "2"]]}],
    "det": [{"A": [["3", "1"], ["2", "4"]]}, {"A": [["1", "2", "0"], ["0", "1", "3"], ["2", "0", "1"]]}],
    "solve": [{"Ab": [["2", "1", "5"], ["1", "3", "5"]]}, {"Ab": [["1", "1", "3"], ["2", "-1", "0"]]},
              {"Ab": [["1", "2", "5"], ["3", "1", "5"]]},
              {"Ab": [["1", "1", "1", "2"], ["2", "1", "3", "5"], ["3", "2", "4", "8"]]},    # 解なし（3 行目 = 1 行目 + 2 行目、右辺だけ違う）
              {"Ab": [["1", "1", "1", "2"], ["2", "1", "3", "5"], ["3", "2", "4", "7"]]}],   # 解が無数
    "rref": [{"A": DEFAULT_EXAMPLES["rref"]}, {"A": [["1", "1", "2"], ["2", "3", "5"], ["1", "2", "4"]]}],
    # 階数：0 になる行が出る例（行の数と階数が違う）。学生の行列を例に使えないときの代わり（2026-12-18 の会話 h4：候補が無く例が出なかった）
    "rank": [{"A": [["1", "1", "2", "1"], ["2", "3", "5", "4"], ["1", "2", "3", "3"]]},    # 階数 2
             {"A": [["1", "2", "0", "1"], ["2", "5", "1", "3"], ["1", "3", "2", "2"]]},    # 階数 3
             {"A": [["1", "2", "3"], ["2", "5", "7"], ["1", "3", "4"]]}],                  # 階数 2
    # 固有値・対角化・積：前は教科書の例の行列（例題の [[1,1],[4,1]]、積の例の [[1,2],[3,4]] など）が入っていて、「教科書にない数の例」
    # と書いて教科書の行列を出した（2026-12-19 Opus のレビュー）。教科書の行列に無いことを確かめた数に替えた
    "eigen": [{"A": [["5", "-2"], ["1", "2"]]}, {"A": [["4", "1"], ["2", "3"]]}, {"A": [["6", "-1"], ["2", "3"]]}],
    "diagonalize": [{"A": [["5", "-2"], ["1", "2"]]}, {"A": [["4", "1"], ["2", "3"]]}, {"A": [["6", "-1"], ["2", "3"]]}],
    "product": [{"A": [["2", "-1"], ["1", "3"]], "B": [["4", "1"], ["-2", "1"]]},
                {"A": [["2", "0"], ["1", "3"]], "B": [["3", "1"], ["0", "2"]]}],
}


def _shape(matrices: dict) -> tuple | None:
    M = next(iter((matrices or {}).values()), None)
    return (len(M), len(M[0])) if M and isinstance(M, list) and isinstance(M[0], list) else None


def example_key(op: str, matrices: dict, vectors: dict | None = None) -> str:
    """同じ会話で見せた例を覚えておく鍵（shown_figs に入れる）。"""
    return f"ex|{op}|{sorted((matrices or {}).items())}|{sorted((vectors or {}).items())}"


def _in_text(M: list, text: str) -> bool:
    """行列の成分の並び（行ごとに続けて読んだ数の列）が、文の中の数の並びにそのまま出てくるか（書き方 [[..]]・(a b / c d) によらない）。"""
    # 成分も文と同じく数ごとに区切る（分数の成分 1/2 は文の中では 1 と 2 に分かれる）
    seq = [n for r in M for x in (r if isinstance(r, list) else [r]) for n in re.findall(r"-?\d+", str(x).replace("−", "-"))]
    nums = re.findall(r"-?\d+", (text or "").replace("−", "-"))
    return len(seq) >= 2 and any(nums[i:i + len(seq)] == seq for i in range(len(nums) - len(seq) + 1))


def variant(ctx, op: str, avoid: set | frozenset = frozenset(), first: dict | None = None, not_in: str = "",
            prefer: str = "none", avoid_answers: tuple = ()) -> dict | None:
    """この会話でまだ見せていない入力で、op の計算の例を作る（数はすべて計算エンジン）。first（前に決めた入力）を先に試す。
    not_in（学生の問題の文）に出てくる行列は使わない。連立方程式は prefer（no_solution・infinite_solutions）の例を先に使う。
    答えが avoid_answers（伏せている学生の問題の答え）と同じ例は使わない。使える候補が無ければ None。"""
    from . import exercise_hint as EH

    if op not in available_ops():
        return None
    alts = [{"matrices": m, "vectors": {}} for m in ALT_EXAMPLES.get(op, [])]
    if op in DEFAULT_EXAMPLES and op not in ("eigen", "diagonalize"):  # この 2 つの定番は教科書の例題の行列
        alts.append({"matrices": {"A": DEFAULT_EXAMPLES[op]}, "vectors": {}})
    if first:  # 前の例と同じ大きさの行列を先に（3 次の余因子展開の話に 2 次の例を出すと、展開の手順が出ない）
        size = _shape((first.get("matrices") or {}))
        alts.sort(key=lambda c: _shape(c["matrices"]) != size)
    cands = ([first] if first else []) + alts
    seen: set = set()
    ok: list[dict] = []
    for c in cands:
        mats, vecs = c.get("matrices") or {}, c.get("vectors") or {}
        key = example_key(op, mats, vecs)
        if key in avoid or key in seen or any(_in_text(M, not_in) for M in mats.values()):
            continue
        seen.add(key)
        try:
            p = ExtractedProblem(operation=op, matrices=mats, vectors=vecs, source_text_span="worked_example_variant")
        except Exception:  # noqa: BLE001
            continue
        try:  # 文字・分数の成分は trivial_reason が読めない：その候補を飛ばす（Opus のレビュー：例が 1 つも出なかった）
            if trivial_reason(p) or EH.match(p):
                continue
        except Exception:  # noqa: BLE001
            continue
        try:
            res = ctx.deps.compute(p)
        except Exception:  # noqa: BLE001 - 解けない候補は飛ばす
            continue
        special_ok = op == "solve" and res.special_case in ("no_solution", "infinite_solutions")
        if (res.special_case != "none" and not special_ok) or not res.steps:
            continue
        if avoid_answers and answer_key(res.answer) in {answer_key(a) for a in avoid_answers}:
            # 伏せている答えと同じ答えの例は使わない（前は後に回すだけで、残りの候補がそれだけだと、例の答えから学生の
            # 答えが読めた：会話 h4、2026-12-19 Opus のレビュー：解 x=1, y=2 の例）
            continue
        ok.append({"problem": p, "result": res})
    if not ok:
        return None
    # 連立方程式の解なし・無数の例は、説明がその場合のときだけ先に使う（ふつうは解が 1 つの例を先に）
    ok.sort(key=lambda e: e["result"].special_case != prefer)
    return ok[0]


def answer_key(answer: str) -> str:
    """答えの文字列を、行列の名前によらず比べられる形にする（「rank B = 2」と例の「rank A = 2」を同じにする：Opus の再レビュー
    2026-12-21。例の行列はいつも A だが、学生の行列の名前はいろいろ）。大文字はすべて（添え字・ダッシュも）A にする：積の PQ と
    例の AB も同じにする。違う答えを同じとみなしても、例を 1 つ飛ばすだけ（見せてはいけない答えは見せない）。"""
    return re.sub(r"\s+", "", re.sub(r"[A-Z](?:_?\{?\d+\}?|[ʹ′'])?", "A", str(answer or "")))


def trivial_reason(p: ExtractedProblem) -> str | None:
    """すでに答えの形になっている行列（例として意味が薄い）なら、その理由。"""
    A = p.matrices.get("A")
    if p.operation == "rref" and A:
        # 掃き出しの例で、途中で列を飛ばす（階数が行・列の少ないほうより小さい）行列は、説明の「(k, k) 成分を 1 にして
        # その列の他を 0 にする」と形が合わない（2026-12-17 の再現：(2,2) 成分が 0 になり 3 列目へ飛ぶ例が付いた）
        import sympy as sp

        M = sp.Matrix([[sp.Integer(int(x)) for x in r] for r in A])
        pivots = M.rref()[1]
        if pivots != tuple(range(min(M.shape))):  # 横長の行列でも、主成分が 1 列目から順に並ばなければ列を飛ばす（Opus のレビュー）
            return "列を飛ばす（階数が落ちる）"
    if not A or len(A) != len(A[0]):
        return None
    n = len(A)
    vv = [[int(x) for x in r] for r in A]
    if p.operation in ("solve", "inverse", "det", "rref", "rank") and all(
            vv[i][j] == 0 for i in range(n) for j in range(n) if i != j):
        # 単位行列・対角行列では手順が見えない（2026-12-18 セット A の確かめ：2 点から表現行列の質問に、単位行列の連立方程式の例が付いた）
        return "対角行列（手順が見えない）"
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
    if p is None and why.startswith(("not_small_int", "bad_vector")) and d.get("operation") in RANGE_DEFAULTS \
            and d["operation"] in ops:
        p = ExtractedProblem(operation=d["operation"], matrices=RANGE_DEFAULTS[d["operation"]],
                             source_text_span="worked_example_default")
        info["validate"] = f"range_default({why})"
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


def strip_unchecked(text: str, allowed: set | None = None) -> tuple[str, list[str]]:
    """確かめていない数の行列・数の計算を含む文と別行の数式を消す（書き直しても残ったとき）。"""
    removed = []
    paras = []
    for para in (text or "").split("\n\n"):
        if re.fullmatch(r"\s*\$\$.*\$\$\s*", para, re.S) and (numeric_structures(para, allowed) or numeric_claims(para)):
            removed.append(para.strip()[:80])
            continue
        if para.lstrip().startswith(("[[fig:", "**比べてみる**", "（検算：", "<!--")):
            paras.append(para)
            continue
        keep = []
        for sent in re.split(r"(?<=。)", para):
            if sent.strip() and (numeric_structures(sent, allowed) or numeric_claims(sent)):
                removed.append(sent.strip()[:80])
                continue
            keep.append(sent)
        if "".join(keep).strip():
            paras.append("".join(keep))
    out = "\n\n".join(paras)
    return (renumber(out) if removed else out), removed


def _mat_key(body: str) -> tuple | None:
    rows = [r for r in re.split(r"\\\\", re.sub(r"\\hline", "", body)) if r.strip()]
    cells = [[_cell(c) for c in r.split("&")] for r in rows]
    if not cells or any(c is None for r in cells for c in r):
        return None
    return tuple(tuple(r) for r in cells)


# 拡大係数行列などの array 環境（\left(\begin{array}{cc|cc} … \end{array}\right)）。pmatrix しか見ておらず、
# 掃き出しの途中の誤った行列が本文に残った（5 つ目の 60 問：右半分が [[0,0],[0,1]] の「逆行列」）
_ARRAY_RE = re.compile(r"\\begin\{(array)\}\{[^}]*\}(.*?)\\end\{array\}", re.S)


def _all_mats(text: str):
    yield from _MAT_RE.finditer(text or "")
    yield from _ARRAY_RE.finditer(text or "")


def matrix_keys(md: str) -> set:
    """コードが計算した結果（質問の数の計算）に出てくる、数の行列の集合。本文に同じ行列を書くのは確かめ済みとして許す。
    質問に [[1,2],[3,4]] の形で書かれた行列も入れる。"""
    keys = {k for k in (_mat_key(m.group(2)) for m in _all_mats(md)) if k is not None}
    for m in re.finditer(r"\[\s*\[(.*?)\]\s*\]", (md or "").replace("−", "-")):
        k = _mat_key(" \\\\ ".join(r.replace(",", " & ") for r in re.split(r"\]\s*,\s*\[", m.group(1))))
        if k is not None:
            keys.add(k)
    return keys


_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
_HEAD_NUM = re.compile(r"^(\*\*\s*)([①-⑩]|\d+\.)(?=\s)", re.M)


def renumber(text: str) -> str:
    """見出しの番号（**① …**、**1. …**）を出てくる順に振り直す。数の入った段落を消すと「① の次が ③」になった（4 つ目の 60 問）。"""
    count = {"c": 0, "d": 0}

    def sub(m):
        kind = "c" if m.group(2) in _CIRCLED else "d"
        count[kind] += 1
        n = count[kind]
        mark = (_CIRCLED[n - 1] if n <= len(_CIRCLED) else f"{n}.") if kind == "c" else f"{n}."
        return m.group(1) + mark

    return _HEAD_NUM.sub(sub, text or "")


def numeric_structures(text: str, allowed: set | None = None) -> list[str]:
    """数を成分に持つ行列（確かめていない数値の計算）。記号だけの一般形の行列は含めない。
    allowed：コードが計算した行列（質問の行列・計算の結果）。それと同じ行列は確かめ済みなので数えない。"""
    out = []
    for m in _all_mats(text):
        cells = [c for r in re.split(r"\\\\", re.sub(r"\\hline", "", m.group(2))) for c in r.split("&") if c.strip()]
        if cells and sum(1 for c in cells if _cell(c) is not None) >= max(2, len(cells) // 2):
            if allowed and _mat_key(m.group(2)) in allowed:
                continue
            out.append(m.group(0)[:60])
    return out


def fallback_block(ex: dict) -> str:
    """説明の最後に付ける計算の例（計算エンジンの問題・手順・答え・検算をそのまま並べる。数はすべてコード）。"""
    return "**計算の例**（数はシステムが計算）\n\n" + calc_text(ex)


HEAD_EXAMPLE = "**計算の例**"
HEAD_STEPS = "**計算の例の手順**"  # 例をたどる段を説明に入れたとき（画面は閉じた欄で出す）


_EX_NAMES = {"A": "X", "B": "Y", "C": "Z"}


def calc_text(ex: dict) -> str:
    """計算の例の本文（問題・手順・答え・検算。数はすべてコード）。例の行列は質問の行列と別の名前（X, Y, Z）にして、
    別の行列だと書く。質問と同じ A と呼んでいて、質問の行列（階数 2）を計算して階数 3 と間違えたように見えた
    （2026-12-21 の手元の確認）。"""
    t = G.deterministic_calc_text(ex["problem"], ex["result"])
    p = ex["problem"]
    names = set((p.get("matrices") if isinstance(p, dict) else getattr(p, "matrices", None)) or {})
    for a, x in _EX_NAMES.items():
        if a in names:
            t = re.sub(rf"(?<![A-Za-z\\]){a}(?![A-Za-z])", x, t)
    return "質問の行列とは別の、やり方を見るための行列です。\n\n" + t


def qa_block(ex: dict, head: str = HEAD_EXAMPLE) -> str:
    """qa の流れで説明のあとに付ける計算の例。見出しを 1 行に置く（画面が見出しの行で「システムが計算した例」の段に分ける）。"""
    return head + "\n\n" + calc_text(ex)


# 説明の最後に付ける計算の例（fallback_block）は、説明を書く呼び出しが中身を見ずに触れる（EXAMPLE_NOTE で
# 「例が何を示しているかは言い切らない」と指示している）。それでも「下の計算の例で、AB と BA が実際に異なる値になることを
# 確かめられます」と書き、付いた例は B が単位行列（AB = BA、しかも BA は計算していない）だった（7 つ目の i074、重大）。
# 書き手が確かめられない主張なので、例について何かを言い切る文は、例を指すだけの文に置き換える。例を指すだけの文
# （「下の計算の例で、具体的な行列で確かめられます」）は残す。6 つ目（4 本）と 7 つ目の回答で置き換わる文は 7 つで、
# そのうち 4 つは監査で「例が主張を示していない」とされた（i074 重大、h016・h096・h008 軽微。例は AE = A だけ、A²・A³ だけ、
# |a| だけを計算していた）。残りの 3 つ（i031・i234・h054）も、例を指す文になるだけで数学の内容は失われない。
_EX_REF = re.compile(r"(?:下|以下|後)の(?:計算の)?例")
_EX_CLAIM = re.compile(r"\$|こと|様子|とおり|通り|ように|分か|わか|示し|一致|異な|違い|違う|等し|成り立")
_EX_SEEN = re.compile(r"確認でき|確かめられ|分か|わか|見て取れ|示して|示され|一致する|異なる")
_PAREN_REF = re.compile(r"[（(][^（）()]*参照[^（）()]*[）)]")
EXAMPLE_POINTER = "具体的な数での計算は、下の計算の例で確かめられます。"


def neutralize_example_claims(text: str) -> tuple[str, list[str]]:
    """付けた計算の例について言い切った文を、例を指すだけの文に置き換える。見出し・数式の行は触らない。"""
    changed: list[str] = []
    out = []
    for line in (text or "").split("\n"):
        if line.lstrip().startswith(("**", "$$", "|", "<!--", "[[fig:")) or not _EX_REF.search(line):
            out.append(line)
            continue
        parts = re.split(r"(?<=[。！？])", line)
        after_ref = False
        for i, sent in enumerate(parts):
            # 「（下の計算の例も参照）」のような括弧の中の参照は、文の主張が例についてのものではない（i071）
            m = _EX_REF.search(_PAREN_REF.sub("", sent))
            if not m:
                # 例を指した文に続く「〜が確認できます」も、例についての主張（F2 のライブの確かめの i074：
                # 「下の計算の例で確かめられます。BA + CA と AB + AC が異なることが確認できます。」と 2 文に分けて書いた）
                if after_ref and _EX_SEEN.search(sent):
                    changed.append(sent.strip()[:200])
                    parts[i] = ""
                continue
            after_ref = True
            bare = _PAREN_REF.sub("", sent)
            rest = bare[:m.start()] + bare[m.end():]
            if _EX_CLAIM.search(rest):
                changed.append(sent.strip()[:200])
                parts[i] = EXAMPLE_POINTER if EXAMPLE_POINTER not in "".join(out[-1:] + parts[:i]) else ""
        out.append("".join(parts))
    return "\n".join(out), changed


EXAMPLE_NOTE = ("回答の最後に、システムが計算した例（{op}）を手順つきで付ける。本文では数の例や数どうしの計算を書かず、"
                "必要なら「下の計算の例」と触れるだけにする。例の数を本文に書き写さず、例が何を示しているか"
                "（例の行列が可換かどうか、どんな結果になるか など）も本文で言い切らない（例の中身は本文の書き手には確かめられない）。")


# ---------------------------------------------------------------------------
# 数の防火壁：質問に具体的な数があるとき、モデルが本文に書いた「この問題の値の主張」は、コードの計算結果か質問文に
# 同じものがあるときだけ残す。無ければその文（別行の数式）を消す。
# 5 つ目の 60 問と 4 つ目の問題 24 問の重大な指摘 19 件のうち 16 件が、本文に書いた具体的な数・式（a·b = 4、xy = 2、
# 元の点 (2, 1)、掃き出しの途中の行列、x₃ = 0）。数の計算の正規表現（numeric_claims）は等式・座標を見ていなかった。
# 一般の公式（ad − bc、2 sinθ cosθ、|A| ≠ 0）は数の値を主張しないので残る。TUTOR_NUM_FIREWALL=0 で止める。
# ---------------------------------------------------------------------------

_SUP = str.maketrans({"²": "^2", "³": "^3", "⁴": "^4", "⁵": "^5", "⁻": "^-", "¹": "^1"})
_GREEK = {"theta": "θ", "lambda": "λ", "alpha": "α", "beta": "β", "pi": "π", "mu": "μ", "phi": "φ"}
_MATCH = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz·|()^_'θλαβπμφ+-*/√°.×"


def _frac(m) -> str:
    a, b = re.sub(r"\s+", "", m.group(1)), re.sub(r"\s+", "", m.group(2))  # sympy の \frac{2 \pi}{3} の空白
    simple = re.compile(r"-?√?[0-9A-Za-zπ.]+")  # 2π/3 を (2π)/(3) にしない（π の値を値の主張として照らすため）
    return f"{a}/{b}" if simple.fullmatch(a) and simple.fullmatch(b) else f"({a})/({b})"


def _tuple_of(body: str) -> str:
    rows = [[canon(c) for c in r.split("&")] for r in re.split(r"\\\\", re.sub(r"\\hline", "", body)) if r.strip()]
    if len(rows) == 1 or all(len(r) == 1 for r in rows):
        return "(" + ",".join(c for r in rows for c in r) + ")"
    return "(" + ",".join("(" + ",".join(r) + ")" for r in rows) + ")"


def canon(s: str) -> str:
    """値の主張を照らし合わせるための正規の形（LaTeX・全角・空白の違いを消す）。[[1,2],[3,4]] と pmatrix はどちらも ((1,2),(3,4))。"""
    import unicodedata

    t = unicodedata.normalize("NFKC", (s or "").translate(_SUP)).replace("−", "-").replace("–", "-")
    t = _MAT_RE.sub(lambda m: _tuple_of(m.group(2)), t)
    t = _ARRAY_RE.sub(lambda m: _tuple_of(m.group(2)), t)
    for _ in range(3):
        t = re.sub(r"\\(?:boldsymbol|mathbf|bm|vec|overrightarrow|overline|mathrm|text|operatorname)\s*\{([^{}]*)\}", r"\1", t)
    for k, v in _GREEK.items():  # 分数より先に（\frac{2\pi}{3} を 2π/3 にする）
        t = re.sub(rf"\\{k}(?![A-Za-z])", v, t)
    for _ in range(2):
        t = re.sub(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", _frac, t)
    t = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"√\1", t)
    t = re.sub(r"\\sqrt\s*(\w)", r"√\1", t)
    t = re.sub(r"\^\s*\{?\s*\\circ\s*\}?", "°", t)
    t = t.replace("\\cdot", "·").replace("・", "·").replace("\\times", "×").replace("\\ne", "≠").replace("\\neq", "≠")
    t = re.sub(r"\\(?:left|right|,|;|!|quad|qquad| )", "", t)
    t = re.sub(r"\\([A-Za-z]+)", r"\1", t)
    t = t.replace("$", "").replace("{", "").replace("}", "").replace("[", "(").replace("]", ")").replace("_", "")
    return re.sub(r"\s+", "", t)


# π を含む値（θ = 2π/3、π/4）も数の値。π を数と見ていなかったので「θ = 2π/3」がどの網にもかからず、
# 「θ = 2」と読まれて |a| = 2 に照らされていた（2026-12-02 の開発用の再実行 g001。値は正しかったが、コードの結果に無い値）
_NUM = r"-?√?(?:\d+(?:\.\d+)?π?|π)(?:/√?\d+)?°?"
_EQ_RHS = re.compile(r"=(" + _NUM + r")(?![0-9A-Za-z.(√/^_])")
_TUPLE = re.compile(r"(?<![A-Za-z_^])\((" + _NUM + r"(?:," + _NUM + r"){1,3})\)(?!成分|型|行|列|次)")
_TRIVIAL = {"0", "1", "-1"}  # 0 = 0、(−1)^{i+j} = −1、|E| = 1 などは一般の式にも多い（正規表現の網では見ない）


def _has(c: str, hay: str) -> bool:
    """正規の形 c が hay の中に、前後の文字とつながらずに出てくるか（x₃ = 0 が x₂ + x₃ = 0 の中に見つからないように）。"""
    if not c:
        return False
    pre = r"(?<![0-9A-Za-z.√_+\-·*/^|])" if c[0] not in "(=" else ""
    post = r"(?![0-9A-Za-z.√/°^_])" if c[-1] not in ")" else ""
    return re.search(pre + re.escape(c) + post, hay) is not None


def candidates(sentence: str) -> list[tuple[str, str]]:
    """文の中の値の主張（正規表現の網）：等式（a·b = 4、xy = 2。右辺が数）と、数の座標（(2, 1)）。[(左辺, 右辺)]。"""
    c = canon(sentence)
    out = []
    for m in _EQ_RHS.finditer(c):
        rhs = m.group(1)
        if rhs.rstrip("°") in _TRIVIAL:
            continue
        j = m.start()
        while j > 0 and c[j - 1] in _MATCH:
            j -= 1
        lhs = c[j:m.start()]
        while lhs.count("(") > lhs.count(")"):  # 「（3 = 3 のような）」の開き括弧は左辺に入れない
            lhs = lhs[lhs.index("(") + 1:]
        if lhs and not re.fullmatch(r"[0-9.,]+", lhs):  # 「2 + 3 = 5」の数どうしの計算は numeric_claims が見る
            out.append((lhs, rhs))
    for m in _TUPLE.finditer(c):
        out.append(("", f"({m.group(1)})"))
    return out


def traced(lhs: str, rhs: str, q: str, r: str) -> bool:
    """値の主張が、質問文（q）かコードの計算結果（r）にあるか（どちらも正規の形）。
    - 主張そのもの（左辺 = 右辺）がどちらかにある
    - 右辺が座標・行列・文字を含む式なら、右辺がどちらかにある
    - 右辺が数なら、計算結果に「= その数」がある（0・±1 を除く）か、左辺が文字 1 つで質問にその数がある（θ = 45°）"""
    if lhs and _has(f"{lhs}={rhs}", q + "\n" + r):
        return True
    if not re.fullmatch(_NUM, rhs):
        return _has(rhs, q + "\n" + r)
    if rhs.rstrip("°") in _TRIVIAL:
        return False
    # 文字 1 つに質問の数を入れただけ（θ = −90°、r₁ = 4）は、質問の数の書き直し
    return _has("=" + rhs, r) or bool(re.fullmatch(r"[A-Za-zθλαβφ]\d?", lhs or "")
                                      and re.search(r"(?<![0-9.])" + re.escape(rhs) + r"(?![0-9.])", q))


def _entry(question: str, i: int, j: int) -> str | None:
    """質問に [[…]] で書かれた最初の行列の (i, j) 成分（正規の形）。"""
    m = re.search(r"\[\s*\[(.*?)\]\s*\]", (question or "").replace("−", "-"))
    if not m:
        return None
    rows = [[canon(c) for c in r.split(",")] for r in re.split(r"\]\s*,\s*\[", m.group(1))]
    return rows[i - 1][j - 1] if 1 <= i <= len(rows) and 1 <= j <= len(rows[i - 1]) else None


def traced_claim(lhs: str, rhs: str, q: str, r: str, question: str = "") -> bool:
    """モデルが書き出した値の主張の照らし合わせ。数の値を言い切る変数・成分（x₃ = 0、k = −1/4、a₂₂ = 0）と座標は
    厳しく（主張そのもの・座標が質問か計算結果にある）、それ以外（次元・個数・内積など、言い方がまちまちなもの）は
    その数が質問か計算結果のどこかにあればよい（誤りなしの回答 20 問で、厳しく照らすと 7 問の正しい文を消した）。"""
    rhs = re.sub(r"\((?:[^()]*[A-Za-z][^()]*)\)$", "", rhs)  # 「3 (multiplicity 2)」の添え書きを除く
    if not re.search(r"\d", rhs) or re.fullmatch(r"\d+[x×]\d+", rhs):
        return True  # 数を言い切っていない（ã₁₁ = d）・大きさ（2×3）
    if re.search(r"[A-Za-zθλ]", rhs):
        # 文字を含む式（(3 + t, 1 + t, 2 + t)、(3, 1, 2) + t(1, 1, 1)、3/2 v）：式に出てくる数が質問か計算結果にあればよい
        # （垂線のパラメータ表示を消し、「これは…に値を当てはめたもの」だけが残った：4 つ目の問題の再実行）
        return all(re.search(r"(?<![0-9.])" + re.escape(n) + r"(?![0-9.])", q + "\n" + r)
                   for n in re.findall(r"\d+(?:\.\d+)?", rhs) if n not in ("0", "1", "2"))
    m = re.fullmatch(r"[a-z](\d)(\d)", lhs or "")
    if m and re.fullmatch(_NUM, rhs):  # 質問の行列の成分の読み取り
        e = _entry(question, int(m.group(1)), int(m.group(2)))
        if e is not None:
            return e == rhs
    # 記号だけの左辺（xy、x₃、|A|）は厳しく照らす。xy = −1 を「−1 は一般の式にも多い」として通していた（5 つ目の 60 問の再実行）
    symbolic = re.fullmatch(r"[A-Za-z0-9θλαβφ·*^+\-/()|√']+", lhs or "") and not re.search(r"[a-z]{3,}", lhs)
    if not re.fullmatch(_NUM, rhs) or symbolic:
        return traced(lhs, rhs, q, r)
    return rhs.rstrip("°") in _TRIVIAL or _has(rhs, q + "\n" + r)


CLAIMS_SYSTEM = """あなたは、チューターの回答から「この問題についての値の主張」を書き出す係です。正しいかどうかの判定や計算はしません。
値の主張とは、学生の質問に書かれた具体的な数の問題について、回答が言い切っている値です。
- 求めた数・答え（「a·b = 4」「k = 2/3」「行列式は −6」）、座標・ベクトル（「元の点は (2, 1)」）
- 計算や式変形の結果の式（「xy = 2 となる」「x₃ = 0 となる」）、途中の行列
- 質問の行列・ベクトルの成分の読み取り（「a₂₂ と a₂₃ が 0」）
次は書き出しません：文字だけの一般の公式・定義（ad − bc、|A| ≠ 0、2 sinθ cosθ）、数の無い文、
これから解くために立てた条件・方程式（「内積 = 0 とおく」）、「この問題の計算」「計算の例」「比べてみる」のブロックの中。
quote は回答からそのまま写した短い引用（値を含む 10〜50 字）。value はその主張を式の形で（「a·b = 4」「(2, 1)」「xy = 2」「a22 = 0」）。
JSON {"claims": [{"quote": "...", "value": "..."}]} だけを書く（無ければ空の配列）。"""
CLAIMS_SCHEMA = {"type": "object", "properties": {"claims": {"type": "array", "items": {"type": "object", "properties": {
    "quote": {"type": "string"}, "value": {"type": "string"}}, "required": ["quote", "value"]}}}, "required": ["claims"]}


def claims_llm(llm, question: str, text: str) -> list[dict]:
    """モデル（Qwen、JSON）に、本文の「この問題についての値の主張」を書き出させる（正規表現の網に重ねる 2 つ目の網）。"""
    data = llm.json("num_claims", CLAIMS_SYSTEM, f"質問: {question}\n\n回答:\n{text}", schema_name="num_claims",
                    schema=CLAIMS_SCHEMA, max_tokens=700) or {}
    return [c for c in (data.get("claims") or []) if isinstance(c, dict) and str(c.get("value") or "").strip()][:20]


def _claim_parts(value: str) -> list[tuple[str, str]]:
    """「a22 = 0, a23 = 0」「a·b = 4」「(2, 1)」を (左辺, 右辺) の並びに。数の無いものは空。"""
    # k ≠ −2、k < 3 も「k と −2 の関係」として照らす（k ≠ −2 を照らせず、正しい k = −2 の文を消した：4 つ目の問題の再実行）
    c = re.sub(r"[≠<>≤≥≦≧]", "=", canon(value))
    parts = re.split(r"[、,](?=[^,()]*=)", c) if c.count("=") > 1 else [c]
    out = []
    for p in parts:
        if "=" in p:
            lhs, _, rhs = p.rpartition("=")
            out.append((lhs.split("=")[-1], rhs))
        else:
            out.append(("", p))
    return out


def _units(text: str) -> list[list]:
    """本文を行ごとの「単位」（文、または別行の数式のまとまり）に分ける。[[行の単位, …], …]。"""
    lines = (text or "").split("\n")
    out, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("$$") and not (len(ln.strip()) > 2 and ln.strip().endswith("$$")):
            j = i + 1
            while j < len(lines) and "$$" not in lines[j]:
                j += 1
            out.append(["\n".join(lines[i:j + 1])])
            i = j + 1
            continue
        out.append([u for u in re.split(r"(?<=。)", ln) if u] or [""])
        i += 1
    return out


_KEEP = ("[[fig:", "<!--", "（検算：", "**比べてみる**", "**この問題の計算**", "**計算の例**")
_HEAD = re.compile(r"^\s*\*\*[^*]+\*\*\s*$")


def firewall(text: str, question: str, results: str, llm_claims: list[dict] | None = None,
             allowed: set | None = None) -> tuple[str, list[str]]:
    """質問文・コードの計算結果にない値の主張を含む文と別行の数式を消し、見出しの番号を振り直す。(本文, 消した単位)。
    llm_claims：claims_llm の結果（引用で文を探す）。allowed：コードの結果と質問の数の行列（本文に書いてよい行列）。"""
    q, r = canon(question), canon(results)
    bad = []  # 確かめられない主張の引用と、値の式（引用が見つからないときに値の式で文を探す）
    for c in llm_claims or []:
        if any(not traced_claim(lhs, rhs, q, r, question) for lhs, rhs in _claim_parts(str(c.get("value") or ""))):
            bad += [x for x in (canon(str(c.get("quote") or "")), canon(str(c.get("value") or ""))) if len(x) >= 3]
    units = _units(text)
    removed = []
    for line in units:
        for k, u in enumerate(line):
            if not u.strip() or u.lstrip().startswith(_KEEP):
                continue
            cu = canon(u)
            if (any(not traced(lhs, rhs, q, r) for lhs, rhs in candidates(u)) or numeric_structures(u, allowed)
                    or any(b in cu for b in bad)):
                removed.append(u.strip()[:80])
                line[k] = ""
                if u.lstrip().startswith("$$"):
                    _drop_dangling(units, line, k, removed)
    if not removed:
        return text, []
    out_lines = []
    for line, orig in zip(units, _units(text)):
        s = "".join(line)
        if s.strip() or not "".join(orig).strip():
            out_lines.append(s)
    out = "\n".join(out_lines)
    # 中身を全部消した見出し（次が見出しか終わり）を消す
    paras = [p for p in re.split(r"\n{2,}", out)]
    lines = "\n\n".join(paras).split("\n")
    keep = []
    for i, ln in enumerate(lines):
        if _HEAD.match(ln):
            rest = [x for x in lines[i + 1:] if x.strip()]
            if not rest or _HEAD.match(rest[0]):
                continue
        keep.append(ln)
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(keep)).strip()
    return renumber(out), removed


_LEAD_IN = re.compile(r"[、，,:：]\s*$|(?:は|を|と|が|で|すると|ると|り)\s*$")
_LEAD_OUT = re.compile(r"^\s*(?:と(?:なり|なる|表せ|書け|な)|が得られ|を得|です。|になります|となります)")


def _drop_dangling(units: list[list], line: list, k: int, removed: list) -> None:
    """別行の数式を消したとき、それを前置き・受けるだけの文（「分母を払うと、」「となります。」）も消す
    （数式だけを消すと「分母の 2 を払うと、となります。」のような壊れた文が残った：5 つ目の 60 問の再実行）。"""
    flat = [(ln, j) for ln in units for j in range(len(ln))]
    i = next(n for n, (ln, j) in enumerate(flat) if ln is line and j == k)
    for step, pat in ((-1, _LEAD_IN), (1, _LEAD_OUT)):
        n = i + step
        while 0 <= n < len(flat) and not flat[n][0][flat[n][1]].strip():
            n += step
        if 0 <= n < len(flat):
            ln, j = flat[n]
            u = ln[j]
            if not u.lstrip().startswith(("$$", "**", "[[fig:", "<!--")) and pat.search(u.strip() if step < 0 else u):
                removed.append(u.strip()[:80])
                ln[j] = ""


def enabled_firewall() -> bool:
    import os

    return os.environ.get("TUTOR_NUM_FIREWALL", "1") != "0"
