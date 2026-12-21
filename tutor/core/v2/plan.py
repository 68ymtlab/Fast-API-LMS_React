"""質問を「答えるべき問い」に分け、計算の問いはコードで解き、最後に問いごとに答えたかを確かめる（問いの分解）。

4 つ目の 60 問で答えきれなかった・誤った 24 回答を Opus に原因で分けさせると、計算の選び違い・途中で止まる 14、
振り分けの失敗 9、指定された方法を使わない 8、問いの一部に答えない 6、はい・いいえに答えない 2 だった。
いまの仕組みは質問を 1 つの経路に振り分け、計算も 1 回だけ選ぶので、問いが複数ある・計算が 2 段階要る・
方法の指定がある質問に答えきれなかった。

流れ：
1. 質問を読んだときに、問いの一覧（はい・いいえ／計算／説明）と、質問の数でできる計算（0〜3 個、方法の指定つき）を
   1 回の JSON で書き出させる（教科書の検索・質問の分類と同時に動かす）。
2. 計算はコード（calc_tools・計算エンジン）で実行する。質問に無い数を入れた計算・検算に通らない計算は使わない。
3. 計算だけの質問は計算の回答、説明やはい・いいえの問いがあれば説明の回答に計算を付ける（問いの順に答えさせる）。
4. 説明の回答は、問いごとに答えているかを確かめ、答えていない問いだけ短く書き足す。

TUTOR_PLAN=0 で止める（前の振り分けに戻る）。

計算の答えの確かめ（TUTOR_CALC_STRICT=0 で止める）：5 つ目の 60 問の計算の回答の重大 2 問は、分解が選んだ計算が使えなかった
あと、前の経路が別の量（|OA|、A² だけ）を計算して「答え」として出したもの。計算の結果ごとに「問いが求めた量そのものか」を
モデルに判定させ、違う計算は出さない。計算で答えられない計算の問いが残れば、別の計算に落とさず「確かめられなかった」と言う。
"""
from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import calc_tools as CTL
from . import prompts_v2 as P

KINDS = ("yesno", "compute", "explain")
KIND_JA = {"yesno": "はい・いいえ", "compute": "計算", "explain": "説明"}
MAX_CALCS = 3

SYSTEM = """あなたは、線形代数の学生の質問を読み、(1) 答えるべき問いを書き出し、(2) 質問に書かれた具体的な数でコードが計算できる部分を、
下の計算の道具で書き出す係です。自分では計算しません。

(1) asks：質問の中の問いを、書かれた順に 1〜4 個。kind は次のどれか。
- "yesno"：はい・いいえ（どちらか・同じかどうか・正しいか）で答える問い。「〜でいいよね？」「同じこと？」「使えないよね？」「〜って正しい？」
- "compute"：質問の数で求める値・式・図形。「D は？」「行列式を出して」「平面の式」「どんな図形になる？」「k はいくつ？」
- "explain"：意味・理由・やり方・違いの説明。「ってなに？」「なんで？」「どうやるの？」「どれ？」「どういうこと？」
text は、その問いを質問の言葉で短く言い直した文。

(2) calcs：質問に具体的な数（ベクトル・行列・式）があり、計算で答えられる部分があれば、その計算を 0〜3 個。
- 問いが求めるところまで計算する。途中で止めない（「平面の式」なら外積ではなく plane_two_directions、
  「元の A に戻す」なら reconstruct、「t=2 の点」なら line_point、「逆行列の (1,3) 成分だけ」なら inverse_entry、
  「点から平面への垂線の足」なら line_plane_intersection）。
- 「どうやって出すの？」「求め方は？」でも、質問に具体的な数があれば、その数での計算を入れる（やり方の説明と一緒に答えを見せる）。
- 方法が指定されていれば、method に必ず入れる（サラス・余因子・くくり出し・クラメル など）。
- 比べる問い（「同じこと？」「順番で変わる？」）は、比べる両方を計算する（2 つの transform、"AB, BA" など）。
- 学生の考えを確かめる問い（「成分ごとに 2 乗でいいよね？」）は、正しい計算（A^2）を入れる。
- 学生が自分の計算の結果を見せて「これが〜？」「合ってる？」と聞く問いは、学生の式の計算だけで終わらせず、問いが求めるもの（表現行列・解・逆行列など）を正しく求める計算も入れる（学生の式の値が合っていても、その式が求め方として正しいとは限らない）。
- 「やって見せて」「〜で見せて」は、質問の行列でその計算をする。
- 入力の数は質問に書かれた数だけを使い、自分で計算した数を入れない（y = 2x を point [0,0]・direction [1,2] にするような書き換えはよい）。
- √2 などの無理数は小数にせず、質問のとおり "√2"、"−√3"、"3√2" のような文字列で書く（小数で書いた計算は使われない）。
- 行列・ベクトルは、質問に書かれたものをそのまま写す（成分の順も、行と列もそのまま）。自分で作った行列・ベクトルは入れない
  （行・列を取り除いた行列、式から書き出した係数行列、写像の像、2 次曲線の行列、ベクトルを並べた行列、転置した行列、
  自分で求めた固有値）。質問に無い行列・ベクトルを入れた計算は使われない。かわりに次の道具に、番号や式の文字列を渡す：
  - 小行列式（i 行と j 列を除いた行列式）・余因子 → minor / cofactor（A は質問の行列全体、i, j は行と列の番号）
  - 式で書かれた連立 1 次方程式 → linear_system（式の文字列のまま。クラメルが使えない文字の値は operation: "det_zero"）
  - 写像の式 f(x, y, …) = (…) → linear_map（式の文字列のまま）
  - 2 次曲線の式 → conic_equation（式の文字列のまま。行列 Ã・A・行列式は what: "matrix"、A の対角化は what: "diagonalize"）
  - 「v が固有ベクトルになる文字」「λ が固有値になる文字」→ eigen_param
  - 1 次関係式 c1a1 + c2a2 + … = 0 の係数 → linear_relation、b を a1, a2, … の 1 次結合で表す → linear_combination（ベクトルを質問の順に）
  - 原点を通る直線に関する折り返し・正射影 → line_reflection（直線の式のまま）
  - 固有値を極形式でも → matrix_op の eigen に polar: true
  - ある固有値 λ の固有ベクトル・固有空間（(A − λE)x = 0）→ eigenspace（A は質問の行列のまま、value に λ）
  - すべての余因子・余因子行列 → cofactors（A は質問の行列全体）
  - |A − λE|（固有多項式）や |AB| のような行列の式の行列式 → matrix_expr の expr に "|A - λE|"、"|AB|, |BA|"
  - Aⁿ（n は文字のまま）→ matrix_op の power に n: "n"
- 成分が書かれていないベクトル（|a|=3, |b|=5, a·b=−6 のように大きさ・内積しか無い）は、成分を作らない。
  |2a − b| や (a+b)·(a−2b) は norm_from_dot（なす角が書かれていれば norm_from_angle）。vector_expr の vectors には質問に書かれた成分だけを入れる。
- 外積は vector_expr の "a × b"、内積は "a·b"、三角形の面積は "|(b - a) × (c - a)|/2"（2 本の辺のベクトルを自分で計算して書かない）。
- 座標平面（2 成分）の直線の式は line2d（直線 ax+by=c に平行なら normal: [a, b]、垂直なら direction: [a, b]）。
- 2 次曲線の中心 (x₀, y₀) は conic_equation の what: "center"、焦点・c の値は what: "foci"。
- 複数の点の像（図形の頂点）は transform の points にまとめて 1 つの計算にする。
- 2 つの平面の交線は linear_system（2 つの平面の式のまま、operation: "solve"。解の t の式が交線）。
- 合成の逆変換・積の逆行列は matrix_expr の "(BA)^(-1)" のように式で書く（途中の積を自分で計算して数で書かない）。
- 転置は、質問では後ろに ᵀ を付けた形（A Aᵀ）に書き直してある。matrix_expr の expr もその順のまま "A Aᵀ" と書く。
- 文字（a, k など）を含むベクトル・行列の条件は solve_param（行列式 = 0 になる文字は det_zero、1 次独立になる条件は independent）。
- 数が書かれていない質問、計算の無い質問、教科書の例題・問の番号だけの質問は、calcs を空にする。
- 1 つの計算は 1 つの道具。道具の args に無い名前は書かない。

使える計算の道具:
""" + "\n".join(f"- {k}: {v[1]}" for k, v in CTL.LISTED_TOOLS.items()) + """

例：
質問「A=[[2,1],[1,2]] の A³ って各成分を 3 乗すればいいよね？」
→ {"asks": [{"text": "A³ は各成分を 3 乗すればよいか", "kind": "yesno"}],
   "calcs": [{"tool": "matrix_expr", "args": {"matrices": {"A": [[2,1],[1,2]]}, "expr": "A^3"}}]}
質問「点 (1,2,0) を通って (1,0,1) と (0,2,1) を含む平面の式を出して」
→ {"asks": [{"text": "平面の式", "kind": "compute"}],
   "calcs": [{"tool": "plane_two_directions", "args": {"point": [1,2,0], "u": [1,0,1], "v": [0,2,1]}}]}
質問「x 軸で折り返してから y 軸で折り返すのは、180° 回転と同じ？それぞれの行列は？」
→ {"asks": [{"text": "x 軸・y 軸の順の対称移動は 180° 回転と同じか", "kind": "yesno"}, {"text": "それぞれの表現行列", "kind": "compute"}],
   "calcs": [{"tool": "transform", "args": {"sequence": ["refl_x", "refl_y"]}}, {"tool": "transform", "args": {"sequence": ["rot:180"]}}]}
質問「[[3,6,9],[1,2,4],[2,1,1]] の行列式をサラスの方法で出して。なんでその 6 本なの？」
→ {"asks": [{"text": "サラスの方法で行列式", "kind": "compute"}, {"text": "なぜその 6 本の積なのか", "kind": "explain"}],
   "calcs": [{"tool": "matrix_op", "args": {"operation": "det", "A": [[3,6,9],[1,2,4],[2,1,1]], "method": "sarrus"}}]}
質問「Q=[[1,2],[0,1]] で Q⁻¹BQ=[[3,0],[0,1]] になった。B は？」
→ {"asks": [{"text": "元の行列 B", "kind": "compute"}],
   "calcs": [{"tool": "reconstruct", "args": {"P": [[1,2],[0,1]], "D": [[3,0],[0,1]], "form": "PinvAP"}}]}
質問「[[2,1,3],[0,−1,4],[1,2,5]] の (2,3) 余因子と、2 行 3 列を除いた行列式はそれぞれいくつ？」
→ {"asks": [{"text": "(2,3) 余因子と、2 行 3 列を除いた行列式", "kind": "compute"}],
   "calcs": [{"tool": "cofactor", "args": {"A": [[2,1,3],[0,-1,4],[1,2,5]], "i": 2, "j": 3}}]}
質問「2x+ky=3, kx+8y=6 をクラメルの公式で解いて。k がいくつだと使えない？」
→ {"asks": [{"text": "クラメルの公式で解く", "kind": "compute"}, {"text": "クラメルの公式が使えない k", "kind": "compute"}],
   "calcs": [{"tool": "linear_system", "args": {"equations": ["2x+ky=3", "kx+8y=6"], "operation": "solve", "method": "cramer"}},
             {"tool": "linear_system", "args": {"equations": ["2x+ky=3", "kx+8y=6"], "operation": "det_zero"}}]}
質問「(2,1) が [[3,k],[1,2]] の固有ベクトルになる k を求めたい」
→ {"asks": [{"text": "(2,1) が固有ベクトルになる k", "kind": "compute"}],
   "calcs": [{"tool": "eigen_param", "args": {"matrix": [[3,"k"],[1,2]], "param": "k", "vector": [2,1]}}]}
質問「|a|=2, |b|=4, a·b=3 のとき |a−2b| は？」
→ {"asks": [{"text": "|a−2b| の値", "kind": "compute"}],
   "calcs": [{"tool": "norm_from_dot", "args": {"norm_a": 2, "norm_b": 4, "dot": 3, "expr": "a-2b"}}]}
質問「固有値ってなに？なんで固有方程式を解くと出てくるの？」
→ {"asks": [{"text": "固有値とは何か", "kind": "explain"}, {"text": "なぜ固有方程式を解くと固有値が出るのか", "kind": "explain"}], "calcs": []}
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "asks": {"type": "array", "items": {"type": "object", "properties": {
            "text": {"type": "string"}, "kind": {"type": "string", "enum": list(KINDS)}},
            "required": ["text", "kind"]}},
        "calcs": {"type": "array", "items": {"type": "object", "properties": {
            "tool": {"type": "string", "enum": list(CTL.LISTED_TOOLS)}, "args": {"type": "object"}},
            "required": ["tool", "args"]}},
    },
    "required": ["asks", "calcs"],
}

_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tutor-plan")


def enabled() -> bool:
    return os.environ.get("TUTOR_PLAN", "1") != "0"


def strict() -> bool:
    return os.environ.get("TUTOR_CALC_STRICT", "1") != "0"


def program_enabled() -> bool:
    """決まった道具で答えられなかった計算の問いを、式で計算する道具（calc_program）で解くか。既定で使う（TUTOR_CALC_PROGRAM=0 で止める）。
    F1 の測定（reports/tutor_eval/f1_program_*、Flash-Next）：7 つ目の 300 問の expected のある 217 問の計算の問い 233 個で、
    2 回の書き出しが一致 153（66%）、一致して確かめ（match）にも通った＝本番で使う 138（59%）、そのうち誤り 1（0.7%：余因子行列を
    転置しない並びで答えた i162。書き方の説明を直した）。「確かめられなかった」67 件の問い 72 個では、使える答え 38（53%）・誤り 1。
    問い 1 つにつき中央値 23 秒（サーバーが混んだ状態）。前の測定（銀行 2〜5・bank116）でも一致した答えの誤りは 0〜1 件。"""
    return os.environ.get("TUTOR_CALC_PROGRAM", "1") != "0"


def make(llm, text: str) -> dict:
    """{asks: [{text, kind}], calcs: [{tool, args}]}（形を整えたもの）。
    質問は、教科書の転置の書き方（A ᵗA：後ろの文字の転置）を後ろに付く形（A Aᵀ）に直してから渡す
    （h026・h028 で「a ᵗb」「A ᵗA」を "a^T b"・"A^T A" と前の文字の転置に読み違え、本文まで伝わった）。"""
    from .calc_inputs import normalize_transpose

    data = llm.json("plan", SYSTEM, f"質問: {normalize_transpose(text)}", schema_name="plan", schema=SCHEMA,
                    max_tokens=900) or {}
    asks = []
    for a in (data.get("asks") or [])[:4]:
        t, k = str((a or {}).get("text") or "").strip(), (a or {}).get("kind")
        if t and k in KINDS:
            asks.append({"text": t[:120], "kind": k})
    calcs = []
    for c in (data.get("calcs") or [])[:MAX_CALCS]:
        if (c or {}).get("tool") in CTL.ALL_TOOLS and isinstance(c.get("args"), dict):
            calcs.append({"tool": c["tool"], "args": c["args"]})
    return {"asks": asks, "calcs": calcs}


def execute(plan: dict, text: str, uses_exercise=None) -> dict:
    """計算を実行して plan に done（使える計算）と rejected（使わない理由）を足す。"""
    done, rejected = [], []
    for c in plan.get("calcs") or []:
        bad = CTL.numbers_from_question(c["args"], text)
        if bad:  # 質問に無い数（自分で計算した数）：信用しない
            rejected.append({**c, "why": f"numbers_not_in_question:{bad}"})
            continue
        derived = CTL.check_inputs(c, text)
        if derived:  # 質問に無い行列・ベクトル・式（モデルが作った小行列・係数行列・像、小数の √3）：信用しない
            rejected.append({**c, "why": "derived_input:" + ",".join(derived)[:120]})
            continue
        c = with_det_bars(CTL.with_names(c, text), text)
        c = point_as_preimage(c, text)
        c = augmented_as_system(c, text)
        if uses_exercise and uses_exercise(c):
            rejected.append({**c, "why": "exercise"})
            plan["exercise"] = True
            continue
        try:
            tool = CTL.run(c)
        except Exception as exc:  # noqa: BLE001 - 入力が足りない・形が合わない：その計算は付けない
            rejected.append({**c, "why": f"{type(exc).__name__}: {exc}"[:160]})
            continue
        if not tool.ok:  # 検算に通らない計算は出さない
            rejected.append({**c, "why": "check_failed"})
            continue
        d = {**c, "result": tool}
        if restates_claim(d, text):
            d["student_claim"] = True
        done.append(d)
    plan["done"], plan["rejected"] = done, rejected
    return plan


def restates_claim(d: dict, text: str) -> bool:
    """計算が、学生が質問に書いた式をそのままなぞって、学生が書いた結果の行列を出し直しただけか。
    次の 3 つがそろうとき：行列 2 つ以上を使う 1 つの行列の式（matrix_expr、コンマ区切りの比べる式は含めない）、
    その式が質問に書かれている（学生の式）、答えの行列が、質問にある入力でない行列（学生が書いた結果）と同じ。
    この計算は値（掛け算）を確かめただけで、その式が問いの答えを求める方法として正しいかは確かめていない
    （2026-12-16、セット A の 7 の答え合わせ：学生が順の逆な式とその結果を書いて「これが f の行列？」と聞き、計画がその式だけを
    計算した。確かめた欄に出たその値に引っぱられて「はい」と答えた。21 回中 3 回）。
    計画が自分で足した正しい式（質問に無い式）・点の行き先から直接求めた計算・行列 1 つの式には付けない。"""
    if d.get("tool") != "matrix_expr":
        return False
    args = d.get("args") or {}
    mats = args.get("matrices") or {}
    expr = str(args.get("expr") or "")
    if not expr or "," in expr:
        return False
    if sum(1 for n in mats if re.search(r"(?<![a-z])" + re.escape(str(n)) + r"(?![a-z])", expr)) < 2:
        return False
    from .calc_inputs import normalize_transpose

    # 学生が自分で計算した結果を書いている（「計算したら」「になった」）。「P⁻¹AP = D を確かめよ」のような問いには付けない
    if not _DID.search(_flat(text)):
        return False
    # 計画には転置を A^T の形に直した質問を渡している（ᵗA ᵗB → Aᵀ Bᵀ）ので、同じ形にして比べる
    if _expr_key(expr) not in _expr_key(normalize_transpose(text)):
        return False
    try:
        from calc.parse_text import scan

        inputs = [m for v in mats.values() for m in CTL._given_mats(v)]
        outs = [m for x in scan(getattr(d.get("result"), "answer", "") or "").matrices
                for m in CTL._given_mats([[_unlatex(v) for v in r] for r in x.matrix])]
        claims = [m for x in scan(text).matrices for m in CTL._given_mats(x.matrix) if not any(m == i for i in inputs)]
    except Exception:  # noqa: BLE001 - 読めなければ、ふつうの計算として扱う
        return False
    return any(o.shape == c.shape and (o - c).applyfunc(lambda v: v.simplify()).is_zero_matrix for o in outs for c in claims)


# 学生が自分で計算・変形した結果を書いている言い回し
_DID = re.compile(r"(?:計算し|求め|出し|解い|やっ|かけ|掛け|変形し)(?:たら|てみたら|た結果|たところ)"
                  r"|(?:に|と)なった|(?:に|と)なりました|だった|でした|が出た|と出た|が出ました")


def _unlatex(v) -> str:
    """計算の答えの成分の LaTeX（3\\sqrt{2}・\\frac{1}{2}）を、質問の書き方（3√(2)・(1)/(2)）にする。"""
    v = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", str(v))   # √ を先に（\\frac{\\sqrt{2}}{2} の入れ子）
    return re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", v).replace(" ", "")


def _expr_key(t: str) -> str:
    """式の書き方の違いをならす（空白・$・*・·・波かっこ、逆行列の ^{-1}・^(-1)・⁻¹、転置の ^T・^{T}・ᵀ）。"""
    t = re.sub(r"\\(?:left|right|cdot|,)|[\s$*·{}]", "", str(t or ""))
    t = t.replace("^(-1)", "⁻¹").replace("^-1", "⁻¹").replace("^(T)", "ᵀ").replace("^T", "ᵀ").replace("^t", "ᵀ")
    return t.replace("−", "-")


def point_as_preimage(c: dict, text: str) -> dict:
    """1 次変換の計算が、移したあとの点を point（移す前の点）に入れたら preimage に直す。
    行列が正方でなく、点の成分の数が行列の列の数と合わず行の数と合う（積 A·p が定義されない）ときで、
    質問が「〜に移る点」のように書いているときだけ（2026-12-16：3×2 の行列で「(2,3,5) に移る点は？」に、
    point に (2,3,5) を入れて形が合わず計算が落ち、「積は定義されない」という確かめていない説明を出した）。"""
    a = c.get("args") or {}
    if c.get("tool") != "transform" or a.get("preimage") is not None or a.get("points") or a.get("point") is None:
        return c
    if not _after_point(text, a["point"]):
        return c
    try:
        import sympy as sp

        mats = [sp.Matrix(CTL.TRANSFORMS[str(x).partition(":")[0].strip()][1](str(x).partition(":")[2] or "0"))
                for x in a.get("sequence") or []] + CTL._given_mats(a.get("matrix"))
        total = sp.eye(mats[0].cols)
        for M in mats:
            total = M * total
        n = len(a["point"])
    except Exception:  # noqa: BLE001 - 行列を作れないときはそのまま（計算側で落ちる）
        return c
    if total.cols == n or total.rows != n:
        return c
    return {**c, "args": {**a, "point": None, "preimage": a["point"]}, "point_as_preimage": True}


def augmented_as_system(c: dict, text: str) -> dict:
    """連立方程式を解く計算で、右辺 b が無く、行列が n 行 n+1 列なら、最後の列を右辺（拡大係数行列）と読む。
    2026-12-17 の実験：学生が 3 行 4 列の拡大係数行列を A と名付けて、連立方程式として掃き出し法で解くよう頼み、計算エンジンが
    「右辺が無い」で断った。説明の回答は手順を繰り返すだけで解を出さず、学生に答えを聞き直させた。質問が「= 0」「同次」を書いているとき（右辺が 0 の連立方程式）は読みかえない。"""
    a = c.get("args") or {}
    if c.get("tool") != "matrix_op" or a.get("operation") != "solve" or a.get("b") or a.get("vectors"):
        return c
    A = a.get("A")
    if not (isinstance(A, list) and A and all(isinstance(r, list) for r in A)):
        return c
    n = len(A)
    if n < 2 or any(len(r) != n + 1 for r in A):
        return c
    if _HOMOGENEOUS_RE.search(text):
        return c
    if _extra_numbers(text, A):
        # 質問に行列の外の数（別に書いた右辺など）がある：右辺の読み落としかもしれないので読みかえない（3 未知数 2 式の係数行列を
        # 2 未知数の拡大係数行列と読むと、確かめた答えとして別の問題の解を出す：Codex の指摘）
        return c
    return {**c, "args": {**a, "A": [list(r[:-1]) for r in A], "b": [r[-1] for r in A]}, "augmented_as_system": True}


_NUM = re.compile(r"[-−]?\d+(?:[./]\d+)?")
# 数ではない数字（「連立1次方程式」「3行4列」「2元」「1列目」）
_NOT_DATA = re.compile(r"\d+\s*(?:次|行|列|元|番|つ|個|回|問|×\s*\d+)")


def _extra_numbers(text: str, A: list) -> bool:
    """質問の中の数が、行列 A の成分で数えきれないか（A の外に数がある）。"""
    from collections import Counter

    norm = lambda x: str(x).replace("−", "-").strip()  # noqa: E731
    have = Counter(norm(x) for r in A for x in r)
    rest = _NOT_DATA.sub(" ", text or "")
    for m in _NUM.finditer(rest):
        k = norm(m.group())
        if have[k] > 0:
            have[k] -= 1
        else:
            return True
    return False


# 右辺が 0 の連立方程式（同次）を書いている言い回し。「Ax = 0」「=0」「同次」「斉次」
# 右辺が 0 の連立方程式（同次）。「Ax=o」「零ベクトル」「自明な解」「解空間」「核」も（Opus のレビュー：「Ax=o を解いて」を
# 拡大係数行列と読み、別の問題を解いた）
_HOMOGENEOUS_RE = re.compile(r"[=＝]\s*(?:\\(?:bm|mathbf|boldsymbol)\{?)?\s*[0０oｏ𝟎](?![0-9０-９.,/A-Za-z])|同次|斉次|"
                             r"零ベクトル|ゼロベクトル|自明|解空間|核|[Kk]er")


# 「(2,3,5) に移る点」「移すと Q になる」「像が (4,1)」「元の点」：質問がその座標を移したあとの点として書いている言い回し
_AFTER_RE = re.compile(r"(に|へ)(移る|移され|写る|写され|うつる|うつされ)|移すと.{0,30}になる|像が|元の点|もとの点")


# 移す点の行き先（像）を聞く言い回し。質問のどこにあっても、座標を移したあとの点とは読まない（「点 (2,3,5) は A によってどこに移るか」：
# push 前の Opus の再々レビュー）。読み違えると、積が定義されない問いに「元の点は …」の計算を確かめた欄に出す
_IMAGE_ASK = re.compile(r"(?:どこ|何|なに|どの点|どんな点)に(?:移る|移され|写る|写され|うつる|うつされ)|の行き先(?:は|を)|移すと(?:何|どこ|どんな)"
                        r"|の像は[?？]|の像を求め")


def _after_point(text: str, point) -> bool:
    """質問が、その座標を「移したあとの点」として書いているか。言い回しは質問のどこにあってもよい（行列入力の [[2],[3],[5]]・
    縦の pmatrix・\\left( の座標でも読めるように）。ただし、その座標を「移す点」として聞いているとき（「(2,3,5) は何に移る？」
    「(2,3,5) はどこに移る」「(2,3,5) を移すと」）は除く（push 前の Opus のレビュー 2 回）。"""
    flat = _flat(text).replace("$", "")

    def num(x):
        return str(int(x)) if isinstance(x, float) and x.is_integer() else _flat(str(x))

    try:
        pt = r"[(（]" + r"[,，、]".join(re.escape(num(x)) for x in point) + r"[)）](?:\^\{?T\}?|ᵀ)?"
    except TypeError:
        pt = None
    if pt and re.search(r"像は" + pt, flat):   # 「像は (2,3,5)」（「(2,3,5) の像は？」は像を聞いている）
        return True
    if not _AFTER_RE.search(flat) or _IMAGE_ASK.search(flat):
        return False
    return not (pt and re.search(pt + r"(?:は|が)(?:何|どこ|どんな|どの)|" + pt + r"を(?:[^。？?]{0,20}?)移す(?:と|とき)|"
                                 + pt + r"の像", flat))


def _flat(t: str) -> str:
    return re.sub(r"\s+", "", str(t or "")).replace("−", "-").replace("ー", "-")


def with_det_bars(c: dict, text: str) -> dict:
    """質問が |A − λE| のように縦棒で行列式を聞いているのに、行列の式 A − λE だけを書き出したら、その式の行列式にする
    （7 つ目の 300 問 i204：「A - λE」を計算しても問いの |A − λE| にならず、別の量 |A| を答えにした）。"""
    if c.get("tool") != "matrix_expr":
        return c
    args = dict(c.get("args") or {})
    q = _flat(text)
    parts = [x.strip() for x in re.split(r"[,、，]", str(args.get("expr") or "")) if x.strip()]
    out, changed = [], False
    for x in parts:
        fx = _flat(x)
        if not fx.startswith("|") and not fx.startswith("det(") and f"|{fx}|" in q:
            out.append(f"|{x}|")
            changed = True
        else:
            out.append(x)
    return {**c, "args": {**args, "expr": ", ".join(out)}} if changed else c


FIX_USER = """質問: {q}

前の書き出しの次の計算は、質問に書かれていない行列・ベクトル・式（自分で作った行列・書き写しを変えた式・小数にした数）を
入れていたので使えなかった：
{bad}

質問の行列・ベクトル・式をそのまま写し、番号や式の文字列を受け取る道具（minor / cofactor / cofactors / linear_system / linear_map /
conic_equation / eigen_param / eigenspace / linear_relation / linear_combination / line_reflection）を使って書き直す。
成分が書かれていないベクトル（大きさ・内積だけ）は成分を作らず norm_from_dot を使う。asks は前と同じ。同じ計算が質問の数だけで
書けなければ、calcs を空にする。"""


def refix(llm, text: str, plan: dict, uses_exercise=None) -> dict:
    """モデルが作った入力で捨てた計算があれば、1 回だけ書き直させる（理由を添えて）。
    考える量を増やしても、分解は h065 の小行列を同じように誤って作った（effort_xhigh_full）。捨てるだけだと「確かめられなかった」が
    増えるので、どの入力が質問に無かったかを伝えて、番号・式の文字列で渡す道具に書き直させる。"""
    import json as _json

    from .calc_inputs import normalize_transpose

    bad = [r for r in plan.get("rejected") or [] if str(r.get("why", "")).startswith("derived_input")]
    if not bad or plan.get("exercise"):
        return plan
    lines = "\n".join(f"- {r['tool']} {_json.dumps(r.get('args'), ensure_ascii=False)[:240]}（{r['why'][len('derived_input:'):]}）"
                      for r in bad)
    data = llm.json("plan_fix", SYSTEM, FIX_USER.format(q=normalize_transpose(text), bad=lines), schema_name="plan",
                    schema=SCHEMA, max_tokens=900) or {}
    calcs = []
    for c in (data.get("calcs") or [])[:MAX_CALCS]:
        if (c or {}).get("tool") in CTL.ALL_TOOLS and isinstance(c.get("args"), dict):
            calcs.append({"tool": c["tool"], "args": c["args"]})
    seen = {(d["tool"], repr(d["args"])) for d in plan.get("done") or []}
    calcs = [c for c in calcs if (c["tool"], repr(c["args"])) not in seen]
    if not calcs:
        plan["fix"] = {"calcs": [], "done": []}
        return plan
    sub = execute({"calcs": calcs}, text, uses_exercise)
    room = MAX_CALCS - len(plan.get("done") or [])
    plan["done"] = (plan.get("done") or []) + sub["done"][:max(room, 0)]
    plan["rejected"] = (plan.get("rejected") or []) + [{**r, "why": "fix:" + str(r.get("why"))} for r in sub["rejected"]]
    plan["fix"] = {"calcs": calcs, "done": [d["tool"] for d in sub["done"]]}
    return plan


def start(llm, text: str, uses_exercise=None):
    """書き出しと計算を別スレッドで始める（検索・分類と同時に）。"""
    t0 = time.monotonic()

    def run():
        try:
            plan = execute(make(llm, text), text, uses_exercise)
            if strict():
                try:
                    plan = refix(llm, text, plan, uses_exercise)
                except Exception as exc:  # noqa: BLE001 - 書き直せなくても、前の計算で続ける
                    plan["fix_error"] = f"{type(exc).__name__}: {exc}"[:160]
            if strict() and not plan.get("exercise"):
                plan = verify(llm, text, plan)
                if program_enabled():
                    plan = add_programs(llm, text, plan)
            plan["ms"] = int((time.monotonic() - t0) * 1000)
            return plan, None
        except Exception as exc:  # noqa: BLE001 - 分解できなくても、前の振り分けで答える
            return None, exc

    return _POOL.submit(run)


def take(job, timeout: float | None = None):
    """(plan, 例外)。job が None なら (None, None)。"""
    if job is None:
        return None, None
    if timeout is None:  # 式の計算は 2 回の書き出し・実行・確かめで最大 60 秒ほど延びる（待ちきれず分解なしに落ちないように）
        # 質問に無い入力を書き直させる 1 回（refix）の分も待つ。TUTOR_PLAN_TIMEOUT で変えられる
        timeout = float(os.environ.get("TUTOR_PLAN_TIMEOUT") or (150.0 if program_enabled() else 90.0))
    try:
        return job.result(timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return None, exc


def public(plan: dict | None) -> dict | None:
    """記録用（Tool を外す）。"""
    if not plan:
        return None
    return {"asks": plan.get("asks"), "calcs": plan.get("calcs"), "ms": plan.get("ms"),
            "done": [d["tool"] for d in plan.get("done") or []],
            "rejected": [{"tool": r["tool"], "why": r.get("why")} for r in plan.get("rejected") or []],
            "exercise": plan.get("exercise", False), "match": plan.get("match"), "uncovered": plan.get("uncovered"),
            "program": plan.get("program"), "fix": plan.get("fix"), "setup": plan.get("setup"),
            "done_args": [{"tool": d["tool"], "args": d.get("args")} for d in plan.get("done") or []]}


def talk_asks(plan: dict | None) -> list[dict]:
    return [a for a in (plan or {}).get("asks") or [] if a["kind"] != "compute"]


def tools(plan: dict | None) -> list:
    return [d["result"] for d in (plan or {}).get("done") or []]


def uncovered(plan: dict | None) -> list[int]:
    """確かめた計算で答えられない計算の問い（asks の添字）。確かめをしていなければ空。"""
    return list((plan or {}).get("uncovered") or [])


# ---------------------------------------------------------------------------
# 計算の結果が、問いの求めた量そのものかの確かめ
# ---------------------------------------------------------------------------

MATCH_SYSTEM = """あなたは採点者です。学生の質問の「計算の問い」の一覧と、システムが質問の数で計算した結果を渡します。
計算の問いごとに、次を書きます。
- asked：その問いが求めている量（何の、どんな量か）を短く。
- calc：その量が書いてある計算の結果の番号。無ければ 0。
- computed：calc の計算が実際に求めた量（何の、どんな量か）を短く（calc が 0 なら空）。
- skipped：asked が質問の図形・点・行列に変換や操作（回転・対称移動・1 次変換で移す・逆変換・平行移動・式への代入 など）を
  したあとの量を求めているのに、calc の計算がその変換・操作をしないまま、移す前の元のもの（元の式・元の点・元の行列）を
  計算しているなら true（「45° 回転したあとの x, y の式」に回転する前の式の標準形、「移った先の点」に元の点の大きさ、
  「折り返した直線の式」に元の直線の式 は true）。変換をしたが途中で止まった・変換の無い問い・calc が 0 なら false。
- same：computed が asked と同じ量なら true。表し方の違いはよい（「D は？」に D の位置ベクトル、「どんな集合？」に基底と次元、
  行列の 1 成分を聞かれて行列全体、「〜の方法でやるとどうなる？」にその計算の値）。途中までの量・別の量なら false
  （「A から AB の向きに長さ 6 進んだ点」に |a|、「A² − 5A + 7E」に A²、「回転したあとの x, y の式」に回転する前の式の標準形、
  「表現行列」に元の点を並べた行列の逆行列 は false）。skipped が true なら same は false。
  求める量の「条件」や「対象」が違えば、値の形が同じでも false（「(2,1) が固有ベクトルになる k」に「ベクトル（行）が 1 次従属になる k」、
  「垂直になる k」に「平行になる k」、「A の行列式」に別の行列（小行列・転置・係数行列）の行列式、「3 行 2 列を除いた行列式」に
  別の行・列を除いた行列式 は false）。質問が 2 つ以上の変換・行列を続けて行う（「f で移し、続けて g で移す」）のに、
  計算がその一部の変換・行列だけを使っていれば false（「f（行列 A）のあと g（行列 B）で移すと Q になる元の点」に「行列 B だけの変換で像が Q になる元の点」）。
  変換を行う順が質問と逆の合成も false（「f（行列 A）のあと g（行列 B）」に「行列 B の変換→行列 A の変換（この順に行う合成）」）。転置は後ろに ᵀ を付けて書いてある（A Aᵀ は A に A の転置を右から掛けた積、Aᵀ A とは別）。計算の結果には、システムが書いた「この計算が求めたもの」が付いている。computed はそれに合わせて書く。
  「この計算が求めたもの」に書いてある量が、問いの量を含んでいれば true（「表現行列と点の像」は表現行列の問いにも点の像の問いにも true、
  「BA と AB（それぞれ）」は「A のあと B の合成」「B のあと A の合成」の両方に true）。
- part：same が false のとき、computed が asked の一部そのもの（「r と θ」に r、「|z| と arg z」に |z|）なら true。
  別の量（「|A − λE| の式」に |A|、「中心 (x0, y0)」に回転した座標での中心、「Aⁿ」に P と D）なら false。same が true なら false。
JSON {"checks": [{"asked": "...", "calc": 番号, "computed": "...", "skipped": false, "same": true, "part": false}, ...]}（計算の問いと同じ順・同じ個数）だけを書く。"""
MATCH_SCHEMA = {"type": "object", "properties": {"checks": {"type": "array", "items": {"type": "object", "properties": {
    "asked": {"type": "string"}, "calc": {"type": "integer"}, "computed": {"type": "string"}, "skipped": {"type": "boolean"},
    "same": {"type": "boolean"}, "part": {"type": "boolean"}},
    "required": ["asked", "calc", "computed", "skipped", "same", "part"]}}}, "required": ["checks"]}


def match(llm, question: str, asks: list[dict], done: list[dict]) -> dict | None:
    """{"answers": 計算の問いごとに、答えている計算の番号（1 から。0 は無い）, "checks": 判定の記録}。判定できなければ None。"""
    comp = [a for a in asks if a["kind"] == "compute"]
    if not comp:
        return {"answers": [], "checks": []}
    from .calc_inputs import normalize_transpose as _nt

    lst = "\n".join(f"{i + 1}. {_nt(a['text'])}" for i, a in enumerate(comp))
    res = "\n".join(f"{j + 1}. この計算が求めたもの：{CTL.describe(d, d['result'])}\n   結果：{_plain(d['result'].answer)}"
                    for j, d in enumerate(done))
    from .calc_inputs import normalize_transpose

    # 質問の「A ᵗA」も A Aᵀ の形にして渡す（分解は A Aᵀ と正しく計算したのに、確かめが元の ᵗ の書き方を AᵗA と読んで
    # 「別の量」と判定し、h028 の計算を捨てた：e1_plan_only の 1 回目）
    data = llm.json("plan_match", MATCH_SYSTEM, f"質問: {normalize_transpose(question)}\n\n計算の問い:\n{lst}\n\n計算の結果:\n{res}",
                    schema_name="plan_match", schema=MATCH_SCHEMA, max_tokens=400) or {}
    checks = data.get("checks")
    if not isinstance(checks, list) or len(checks) != len(comp) or not all(isinstance(c, dict) for c in checks):
        return None
    ans = [int(c.get("calc") or 0) if c.get("same") is True and c.get("skipped") is not True and isinstance(c.get("calc"), int)
           else 0 for c in checks]
    # 問いの条件と道具の条件が食い違う組は、判定が同じと言っても使わない（h087：「固有ベクトルになる a」を
    # 「行が 1 次従属になる a」で答えたのを、確かめが same=true で通した）
    for k, (a, n) in enumerate(zip(comp, ans)):
        if 1 <= n <= len(done) and conflict(a["text"], done[n - 1]):
            ans[k] = 0
            checks[k] = {**checks[k], "conflict": True}
    # 行列の 1 成分を聞かれて、その行列全体を計算したもの（判定のモデルは決まりに書いても same=false にした：7 つ目の 300 問 i065
    # 「ᵗA の (3,1) 成分」に ᵗA）。成分の番号が行列の大きさの中にあれば答えとして使う
    for k, (a, c) in enumerate(zip(comp, checks)):
        n = c.get("calc")
        if ans[k] == 0 and isinstance(n, int) and 1 <= n <= len(done) and c.get("skipped") is not True and entry_of(a["text"], done[n - 1]):
            ans[k] = n
            checks[k] = {**c, "entry": True}
    # 移したあとの点として計算し直した計算（point_as_preimage）も、ほかの計算と同じく判定にまかせる。
    # 判定の「別の量」を言い回しの決まりで上書きする作りは外した（2026-12-16：合成の変換などを言い回しで見分けきれず、
    # Opus のレビュー 5 回で毎回取りこぼしが出た。取りこぼすと、行列 1 つの計算を合成の問いの確かめた答えとして出す）
    # 問いが求めた変換・操作をしていない計算（回転したあとの式を聞かれて、回転前の式の標準形）。説明の問いがあっても出さない
    skipped = sorted({int(c["calc"]) for c in checks if c.get("skipped") is True and isinstance(c.get("calc"), int)
                      and int(c["calc"]) not in ans})
    # 問いのために選ばれたが、別の量を計算したもの（一部でもない）。説明の問いがあっても根拠として出さない
    # （7 つ目の 300 問 i204：「|A − λE| の式」に |A| を計算し、説明の回答に「答えは |A| = 9」と付いた。i280：中心 (x0, y0) に
    # 回転した座標の標準形と中心を付けた。どちらも same=false と判定できていたが、説明の問いがあるので根拠として残していた）
    other = sorted({int(c["calc"]) for c in checks if isinstance(c.get("calc"), int) and 1 <= int(c["calc"]) <= len(done)
                    and c.get("same") is not True and c.get("part") is not True and c.get("skipped") is not True}
                   - set(ans) - set(skipped))
    return {"answers": ans, "checks": checks, "skipped": skipped, "other": other}


_ENTRY = re.compile(r"[(（]\s*(\d)\s*[,，]\s*(\d)\s*[)）]\s*成分")


_VCOMP = re.compile(r"(?<![A-Za-z])([xyz])\s*成分")


def entry_of(ask: str, d: dict) -> bool:
    """問いが行列の (i, j) 成分・ベクトルの x, y, z 成分で、計算がその行列・ベクトル全体（転置・逆行列・積・外積など）を出しているか。
    i022「外積の y 成分は？」に外積 a × b のベクトルを計算したのを、判定が別の量とした（F1 の分解だけの確認）。"""
    tool, args = d.get("tool"), d.get("args") or {}
    v = _VCOMP.search(ask or "")
    if v and tool == "vector_expr" and not args.get("norm"):
        res = d.get("result")
        n = (getattr(res, "answer", "") or "").count("\\") + 1 if "pmatrix" in (getattr(res, "answer", "") or "") else 0
        return n >= "xyz".index(v.group(1)) + 1
    m = _ENTRY.search(ask or "")
    if not m:
        return False
    if not (tool == "matrix_expr" or (tool == "matrix_op" and args.get("operation") in ("transpose", "inverse", "power"))):
        return False
    i, j = int(m.group(1)), int(m.group(2))
    A = args.get("A") if tool == "matrix_op" else None
    if A is not None:
        rows, cols = (len(A[0]), len(A)) if args.get("operation") == "transpose" else (len(A), len(A[0]))
        return 1 <= i <= rows and 1 <= j <= cols
    return "," not in str(args.get("expr") or "") and "pmatrix" in (getattr(d.get("result"), "answer", "") or "")


_EIGEN = re.compile(r"固有")
_PERP = re.compile(r"垂直|直交")
_PARA = re.compile(r"平行|従属|独立")
_REMOVED = re.compile(r"除い|取り除|小行列")
_COFACTOR_VALUE = re.compile(r"^(?!.*展開).*余因子")  # 「余因子展開で行列式」は行列全体の行列式でよい（g027・g033・h070 を誤って止めた）


def conflict(ask: str, d: dict) -> bool:
    """問いの言葉と、計算の道具・条件がはっきり食い違うか（判定のモデルが見落とした組を、コードで止める）。"""
    tool, args = d.get("tool"), d.get("args") or {}
    cond = str(args.get("condition") or "")
    if tool == "solve_param":
        if _EIGEN.search(ask):
            return True  # 固有ベクトル・固有値の条件を、1 次従属・垂直などの条件で答えない（h087）
        if _PERP.search(ask) and cond != "perpendicular":
            return True
        if _PARA.search(ask) and not _PERP.search(ask) and cond == "perpendicular":
            return True
    if tool in ("kernel_image", "span_basis", "subspace_basis") and _EIGEN.search(ask):
        return True  # 固有空間の問いに、行列そのものの核を答えない（e1_plan_only_cover の h082 で確かめが通した）
    if tool == "matrix_op" and args.get("operation") == "det" and (_REMOVED.search(ask) or _COFACTOR_VALUE.search(ask)):
        return True  # 小行列式・余因子の問いに、行列全体（または自分で作った行列）の行列式（h065）
    return False


# ---------------------------------------------------------------------------
# 根拠として残す 1 次変換の計算が、質問の設定（行う順・点の役割）どおりかの確かめ
# ---------------------------------------------------------------------------
# 計算の問いの答えは match が量を照合するが、はい・いいえ・説明の問いの根拠として残す計算は照合していなかった。
# 実験用の 8 問の p4_check_wrong（「f のあと g で移すと Q。AB の逆行列を Q に掛けたら … 合ってる？」）で、g を先・f を後にした
# 合成で Q そのものを移した計算（質問では Q は移したあとの点）が「計算（説明の根拠）」として確かめた欄に出た（3 回中 2 回）。
# 値は正しいが、質問と順が逆で、点の役割も逆。順と点の役割がある 1 次変換の計算だけ、質問の設定と比べる

SETUP_SYSTEM = """あなたは採点者です。学生の質問と、システムが質問の数で行った 1 次変換の計算（行った変換の順と、使った点）を渡します。
計算の設定が、質問に書かれた設定と食い違っていないかだけを判定します（値が正しいか・役に立つかは見ない）。次の順に書きます。
- q_first：質問が「先に行う」と決めている変換を、質問での名前と中身で短く（「g（行列 [[2,0],[0,1]]）」「x 軸の折り返し」）。
  「f で移してから g」「f のあと g」「g∘f」「g の前に f」は、どれも f が先。質問が順を決めていなければ ""。
- calc_first：計算が 1 番目に行った変換を、そのまま短く。
- q_steps：質問が、その点（図形）に続けて行うと決めている変換の数。「f で移してから g で移す」「f のあと g」「g∘f で移す」は 2、
  「A で移す」「A の表す 1 次変換」は 1。続けて行う変換を決めていない・比べるだけ（「A で移した点と B で移した点」）なら 0。
- order：計算が 2 つ以上の変換を続けて行っているとき、その順を質問と比べる。
  "same"：q_first と calc_first が同じ変換（質問が決めた順と同じ）。
  "reversed"：q_first が、計算では後に行われている（質問が決めた順と逆）。
  "free"：質問が順を決めていない（「A と B の積」「2 つを合成する」のように、どちらを先に行うかを書いていない）、
  質問が両方の順を比べている（「順番を逆にすると変わる？」）、計算の変換が 1 つだけ。
- q_point：「点」に書いた座標について、質問が書いていることを短く（「これから移す点」「移した結果の点 Q」）。質問に無い座標なら ""。
- point：その座標が、質問ではどちらの点か。
  "before"：変換で移す前の点（「点 (1,2) を移すと」「(1,2) の行き先」「頂点 (0,0),(1,0),(1,1) を移す」「最初の点は (1,2)？」）。
  "after"：変換で移したあとの点（「移すと Q(−2,−3) になる」「(−2,−3) に移る点」「像が (4,1)」「点が (4,1) に来た」）。
  "unknown"：質問に無い座標、どちらとも読めない、「点」が（なし）。
JSON {"q_first": "...", "calc_first": "...", "q_steps": 0, "order": "...", "q_point": "...", "point": "..."} だけを書く。"""
SETUP_SCHEMA = {"type": "object", "properties": {
    "q_first": {"type": "string"}, "calc_first": {"type": "string"}, "q_steps": {"type": "integer"},
    "order": {"type": "string", "enum": ["same", "reversed", "free"]},
    "q_point": {"type": "string"},
    "point": {"type": "string", "enum": ["before", "after", "unknown"]}},
    "required": ["q_first", "calc_first", "q_steps", "order", "q_point", "point"]}


def _transform_steps(args: dict) -> int:
    gm = args.get("matrix")
    nested = bool(gm) and isinstance(gm[0], list) and bool(gm[0]) and isinstance(gm[0][0], list)
    return len(args.get("sequence") or []) + (len(gm) if nested else (1 if gm else 0))


def has_setup(d: dict) -> bool:
    """行う順（2 つ以上の変換）か、点の役割（移す前の点・移したあとの点）がある 1 次変換の計算か。"""
    a = d.get("args") or {}
    return d.get("tool") == "transform" and (
        _transform_steps(a) >= 2 or a.get("point") is not None or bool(a.get("points")) or a.get("preimage") is not None)


def _order_matters(args: dict) -> bool:
    """行う順を逆にすると、合成の表現行列が変わるか。原点のまわりの回転どうしのように、どちらの順でも同じ行列になる合成は
    順を問わない（「R_45° と R_30° の積から R_75°」を、判定が 3 回中 2 回「逆」とした：setup_pairs_r1）。"""
    try:
        import sympy as sp

        mats = [sp.Matrix(CTL.TRANSFORMS[str(x).partition(":")[0].strip()][1](str(x).partition(":")[2] or "0"))
                for x in args.get("sequence") or []] + CTL._given_mats(args.get("matrix"))
        fwd, rev = sp.eye(mats[0].cols), sp.eye(mats[-1].cols)
        for M in mats:
            fwd = M * fwd
        for M in reversed(mats):
            rev = M * rev
        return fwd.shape != rev.shape or any(sp.simplify(x) != 0 for x in (fwd - rev))
    except Exception:  # noqa: BLE001 - 行列を作れないときは、順を確かめる側に倒す
        return True


def _setup_steps(args: dict) -> list[str]:
    """計算が行った変換を、行った順に（判定に見せる書き方。点をどう使ったかは書かない：書くと、判定が点の役割を計算に合わせて読む）。"""
    out = []
    for x in args.get("sequence") or []:
        key, _, arg = str(x).partition(":")
        ja = (CTL.TRANSFORMS.get(key.strip()) or (str(x),))[0]
        out.append(ja.replace("{a}", arg.strip()) if arg else ja.replace(" {a}°", "").replace("{a} ", ""))
    gm = args.get("matrix")
    nested = bool(gm) and isinstance(gm[0], list) and bool(gm[0]) and isinstance(gm[0][0], list)
    out += [f"行列 {M} で表される変換" for M in (gm if nested else ([gm] if gm else []))]
    return out


def setup_check(llm, question: str, d: dict) -> dict:
    """{"ok": 質問の設定どおりか, "order": …, "point": …}。順が質問と逆、または点の役割が質問と逆なら ok は False。
    判定できないときも False（確かめた欄には、確かめられた計算だけを出す）。"""
    a = d.get("args") or {}
    # 計算（calc_tools.transform）と同じ順で読む：points があれば各点の像、なければ preimage（元の点）、なければ point
    as_image = not a.get("points") and a.get("preimage") is not None  # 計算がその点を「移したあとの点」として使ったか
    used = a.get("points") or (a.get("preimage") if as_image else a.get("point"))
    steps = _setup_steps(a)
    from .calc_inputs import normalize_transpose

    lst = "\n".join(f"{i + 1} 番目に行った変換：{t}" for i, t in enumerate(steps))
    data = llm.json("plan_setup", SETUP_SYSTEM,
                    f"質問: {normalize_transpose(question)}\n\n計算:\n{lst}\n点: {used if used is not None else '（なし）'}",
                    schema_name="plan_setup", schema=SETUP_SCHEMA, max_tokens=200) or {}
    order, point = data.get("order"), data.get("point")
    if order not in ("same", "reversed", "free") or point not in ("before", "after", "unknown"):
        return {"ok": False, "why": "no_verdict"}
    wrong_role = used is not None and ((as_image and point == "before") or (not as_image and point == "after"))
    wrong_order = len(steps) >= 2 and order == "reversed" and _order_matters(a)
    # 質問が続けて行う変換のうち、計算が一部しか行っていない（実験用の問いの確認：f のあと g の問いに、g の行列だけで
    # 逆算した計算が説明の根拠として確かめた欄に出た。1 回）。判定が多く数えても、根拠の計算が 1 つ出なくなるだけ（合成を 1 つの行列にした計算も出なくなる）
    q_steps = data.get("q_steps") if isinstance(data.get("q_steps"), int) else 0
    missing = q_steps >= 2 and len(steps) < q_steps
    return {"ok": not (wrong_role or wrong_order or missing), "order": order, "point": point, "q_steps": q_steps,
            "q_first": str(data.get("q_first") or "")[:60], "q_point": str(data.get("q_point") or "")[:60]}


def verify(llm, question: str, plan: dict) -> dict:
    """計算の問いに答えている計算と、説明・はい・いいえの根拠の計算だけを done に残し（ほかは rejected へ）、
    確かめた計算で答えられない計算の問いを uncovered に入れる。判定できないときは、計算を出さない側に倒す
    （誤った答えより、答えていないほうがよい）。"""
    asks, done = plan.get("asks") or [], plan.get("done") or []
    comp = [i for i, a in enumerate(asks) if a["kind"] == "compute"]
    got = None
    if done:
        try:
            got = match(llm, question, asks, done)
        except Exception as exc:  # noqa: BLE001 - 確かめられない計算は出さない
            plan["match_error"] = f"{type(exc).__name__}: {exc}"[:160]
    plan["match"] = got
    used = {k - 1 for k in (got or {}).get("answers", []) if 1 <= k <= len(done)}
    skipped = {k - 1 for k in (got or {}).get("skipped", [])}
    other = {k - 1 for k in (got or {}).get("other", [])} - used
    talk = len(comp) < len(asks)
    keep = []
    for j, d in enumerate(done):
        # 計算の問いの答えと、説明・はい・いいえの問いの根拠になりうる計算を出す。計算だけの質問の余分な計算は出さない
        # （「答えのように見せると誤解させる計算」もモデルに挙げさせたが、比べる両方の計算・はい・いいえの根拠を 6 件誤って挙げた）。
        # ただし、問いが求めた変換・操作をしないまま元の図形を計算したもの（skipped）は、根拠としても出さない
        # （5 つ目の 60 問の再実行 g057：「45° 回転したら x, y の式は？求め方は？」に、回転前の双曲線の標準形を
        # 「この問題の計算」として付けた。判定は same=false と言えていたが、説明の問いがあるので根拠として残していた）
        if got is not None and (j in used or (talk and j not in skipped and j not in other)):
            if j not in used and has_setup(d):
                # 根拠として残す 1 次変換の計算：行う順・点の役割が質問と逆なら出さない（上の SETUP_SYSTEM の説明）
                try:
                    chk = setup_check(llm, question, d)
                except Exception as exc:  # noqa: BLE001 - 確かめられない計算は出さない
                    chk = {"ok": False, "why": f"{type(exc).__name__}: {exc}"[:160]}
                plan.setdefault("setup", []).append({"calc": j + 1, **chk})
                if not chk["ok"]:
                    plan.setdefault("rejected", []).append(
                        {k2: v for k2, v in d.items() if k2 != "result"} | {"why": "setup_differs_from_question"})
                    continue
            # matched：計算の問いの答えと確かめた計算（説明・はい・いいえの根拠として残した計算と分ける。strict の信頼の段で使う）
            keep.append({**d, "matched": j in used})
        else:
            why = "operation_not_performed" if got is not None and j in skipped else "not_the_asked_quantity"
            plan.setdefault("rejected", []).append({k2: v for k2, v in d.items() if k2 != "result"} | {"why": why})
    plan["done"] = keep
    ans = (got or {}).get("answers") or [0] * len(comp)
    plan["uncovered"] = [i for i, k in zip(comp, ans) if not (1 <= k <= len(done))]
    if plan["uncovered"] and not done and not plan.get("calcs") and not plan.get("rejected") and not numbers_in(question):
        # 質問に具体的な数が無く、計算も書き出されていない（「m×n 行列の A ᵗA は何次？」）：確かめる「この問題の数」が無いので、
        # 注意書きを出さない（7 つ目の 300 問 i073・i125 で「この問題の数での計算は確かめられなかった」と出していた）
        plan["no_numbers"] = [asks[i]["text"] for i in plan["uncovered"]]
        plan["uncovered"] = []
    return plan


_REFS = re.compile(r"(?:定理|系|命題|補題|例題|例|問題?|問|式|節|章|図|表)\s*[(（]?\s*[A-Z]?\d+(?:\.\d+)*\s*[)）]?")


def numbers_in(question: str) -> bool:
    """質問に、計算に使う数（定理・例題の番号を除く）があるか。"""
    t = _REFS.sub(" ", question or "")
    return bool(re.search(r"\d|[０-９]|[²³⁴]", t))


# ---------------------------------------------------------------------------
# 決まった道具で答えられなかった計算の問いを、式で計算する道具で解く（TUTOR_CALC_PROGRAM=1）
# ---------------------------------------------------------------------------

PROGRAM_TOOL = "calc_program"
MAX_PROGRAM_ASKS = 2  # 1 問に 2 回の書き出し＋確かめ。問いが多いと待ち時間が延びすぎる


def add_programs(llm, question: str, plan: dict) -> dict:
    """確かめた道具の計算で答えられない計算の問い（uncovered）だけを、calc_program で解く。2 回の書き出しの答えが一致し、
    ほかの計算と同じ「問いが求めた量か」の確かめ（match）に通ったときだけ done に足す（画面では「この問題の計算」、
    値は数の防火壁で書いてよい値になる）。決まった道具が答えた問いには使わない。失敗・不一致・確かめに落ちたら、
    いままでどおり「確かめられなかった」の注意書き。質問に具体的な数が無ければ使わない（解く対象が無い）。"""
    unc = uncovered(plan)
    if not unc or plan.get("exercise") or not CTL.has_data(question):
        return plan
    from . import calc_program as CP

    asks = plan.get("asks") or []

    def one(i):
        ask = asks[i]
        rec = {"ask": ask["text"], "ok": False, "used": False}
        t0 = time.monotonic()
        try:
            tool = CP.solve_question(llm, question, ask=ask["text"])
            rec.update(ok=bool(tool.ok), why=str(tool.extra.get("why") or "")[:160])
            if tool.ok:
                got = match(llm, question, [ask], [{"result": tool}])
                rec["match"] = (got or {}).get("checks")
                rec["used"] = bool(got) and got["answers"] == [1]
        except Exception as exc:  # noqa: BLE001 - 式の計算・確かめに失敗：いままでどおり注意書き
            tool, rec["why"] = None, f"{type(exc).__name__}: {exc}"[:160]
        rec["ms"] = int((time.monotonic() - t0) * 1000)
        return i, (tool if rec["used"] else None), rec

    with ThreadPoolExecutor(max_workers=MAX_PROGRAM_ASKS, thread_name_prefix="tutor-prog") as ex:
        res = list(ex.map(one, unc[:MAX_PROGRAM_ASKS]))
    covered = set()
    for i, tool, _rec in res:
        if tool is not None:
            plan.setdefault("done", []).append({"tool": PROGRAM_TOOL, "args": {"ask": asks[i]["text"]}, "result": tool})
            covered.add(i)
    plan["uncovered"] = [i for i in unc if i not in covered]
    plan["program"] = [r for _, _, r in res]
    return plan


# ---------------------------------------------------------------------------
# 説明の回答への指示
# ---------------------------------------------------------------------------

def _plain(md: str) -> str:
    t = re.sub(r"\{\}\^\{?t\}?\\!\s*([A-Za-z])", r"\1ᵀ", md or "")  # 教科書の ᵗA は、確かめの係には Aᵀ で見せる（質問もそう直す）
    t = re.sub(r"\$\$?", "", t)
    t = re.sub(r"\\begin\{pmatrix\}(.*?)\\end\{pmatrix\}", lambda m: "[" + m.group(1).replace("\\\\", ";").replace("&", ",") + "]", t, flags=re.S)
    return re.sub(r"\s+", " ", t).strip()[:300]


def prompt_block(plan: dict | None) -> str:
    """問いの一覧と、システムが計算した結果（本文の答えの根拠に使い、数は書かせない）。"""
    asks = (plan or {}).get("asks") or []
    done = (plan or {}).get("done") or []
    unc = uncovered(plan)
    if len(asks) < 2 and not any(a["kind"] == "yesno" for a in asks) and not done and not unc:
        return ""
    lines = []
    if asks:
        lines.append("この質問の問い（この順に、すべてに答える。はい・いいえの問いは、その問いに答える段落の最初の文で「はい」か「いいえ」をはっきり書く。"
                     "1 つ目の問いがはい・いいえなら、回答の最初の文で答える）：")
        lines += [f"{i + 1}. {a['text']}（{KIND_JA[a['kind']]}）"
                  for i, a in enumerate(asks)]
    if done:
        lines.append("システムが質問の数で計算した結果（回答の最後に「この問題の計算」として付く。本文に数や数の入った式は書かず「下の計算」と触れる。"
                     "はい・いいえや「同じかどうか」の結論は、この結果に合わせて本文で言い切る。「この問題の計算」という見出しを自分で書かない）：")
        lines += [f"- {_plain(d['result'].answer)}" for d in done]
    if unc:
        # 確かめられなかった計算の問い：本文で答えの数を書かせない（書くと誤りやすく、画面には注意書きを出す）
        lines.append("次の問いの、質問の数での答えはシステムで確かめられなかった。答えの数・座標・式・行列は本文に書かず、"
                     "求め方の手順と考え方だけを書く（「この数での計算は確かめられなかった」とは書かなくてよい。システムが注意書きを出す）："
                     + "、".join(asks[i]["text"] for i in unc))
    return "\n".join(lines)


def blocks(plan: dict | None) -> str:
    done = (plan or {}).get("done") or []
    if len(done) == 1:
        return CTL.block(done[0]["result"])
    return "\n\n".join(CTL.block(d["result"], title=f"この問題の計算（{i + 1}）") for i, d in enumerate(done))


# ---------------------------------------------------------------------------
# 問いごとに答えたかを確かめ、答えていない問いだけ書き足す
# ---------------------------------------------------------------------------

COVER_SYSTEM = """あなたは採点者です。学生の質問を問いに分けた一覧と、チューターの回答を渡します。
各問いについて、回答がその問いにはっきり答えているかを判定します。
- はい・いいえの問い：回答が「はい」「いいえ」（同じ・違う、正しい・正しくない、使える・使えない など）を言い切っているときだけ true。
- 計算の問い：回答（最後の「この問題の計算」を含む）に、求めた値・式・図形が書いてあれば true。途中（外積だけ、一般の式だけ）で止まっていれば false。
- 説明の問い：その問いの内容に触れて説明していれば true（説明の正しさは判定しない）。
JSON {"answered": [true, false, ...]}（問いと同じ順・同じ個数）だけを書く。"""
COVER_SCHEMA = {"type": "object", "properties": {"answered": {"type": "array", "items": {"type": "boolean"}}},
                "required": ["answered"]}

FILL_SYSTEM = """あなたは大学 1 年の線形代数のチューターです。回答の中で、学生の問いの 1 つに答えていませんでした。
その問いだけに答える短い段落（2〜4 文）を書きます。
- はい・いいえの問いは、最初の文で「はい」か「いいえ」をはっきり書き、理由を 1〜2 文で添える。
- 数や数の入った式・行列は書かない。質問の数での計算の結果は「下の計算」と触れる（下の計算の結果と矛盾することを書かない）。
- 教科書の抜粋と用語表に合わせ、確かでないことは書かない。見出しは付けない。段落だけを出力する。

""" + P.GLOSSARY


def needs_cover(plan: dict | None) -> bool:
    asks = (plan or {}).get("asks") or []
    return len(asks) >= 2 or any(a["kind"] == "yesno" for a in asks)


def cover(llm, question: str, asks: list[dict], answer: str) -> list[bool]:
    lst = "\n".join(f"{i + 1}. {a['text']}（{KIND_JA[a['kind']]}）"
                    for i, a in enumerate(asks))
    data = llm.json("plan_cover", COVER_SYSTEM, f"質問: {question}\n\n問い:\n{lst}\n\n回答:\n{answer[:6000]}",
                    schema_name="plan_cover", schema=COVER_SCHEMA, max_tokens=200) or {}
    got = [bool(x) for x in (data.get("answered") or [])]
    if len(got) != len(asks):  # 個数が合わない判定は使わない（書き足さない）
        return [True] * len(asks)
    return got


def fill(llm, question: str, ask: dict, context: str, answer: str, results: str) -> str:
    user = (f"質問: {question}\n\n答えていない問い: {ask['text']}\n\n"
            + (f"システムが計算した結果（数は本文に書かない）:\n{results}\n\n" if results else "")
            + (f"教科書の抜粋:\n{context[:3000]}\n\n" if context else "")
            + f"いまの回答:\n{answer[:4000]}")
    out = llm.text("plan_fill", FILL_SYSTEM, user, max_tokens=500, temperature=0.2).strip()
    out = re.sub(r"^\s*#+\s*.*\n", "", out)
    return out.strip()
