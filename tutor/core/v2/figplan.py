"""テンプレートで描く図（アニメーションつき）を、いつ・どの行列で・どう前後の文と合わせて出すか（図の計画）。

方針（使う場面が限られる図ほど、モデルに任せるとタイミングを間違える）:
  - 図を使うかどうかは、このコードが条件で決める。モデルには「使ってよい図」として渡し、前後の文だけを書かせる。
  - 「見るポイント」と「分かること」は、図のデータからコードが作る（数は計算エンジンの結果）。
  - モデルの前後の文は確かめる：図の前の文に見るポイント、後の文に分かること、数は図のデータの数だけ。
    だめなら1回書き直し、それでもだめならコードの定型文に差し替える。

図の種類と使う条件:
  eigen  … 2×2・実数の固有値。固有値・固有ベクトルの意味や求め方（固有多項式の展開の細部だけを聞く質問は除く）
  linmap … 2×2。行列・行列式の意味、符号（負・0）、面積、1次変換（行列式の計算手順だけを聞く質問は除く）
  solve  … 未知数2つ。解の個数（1つ・なし・無数）、掃き出しで何をしているか（3元以上・逆行列・クラメルは除く）
"""
from __future__ import annotations

import re
from fractions import Fraction

from calc import parse_text as PT
from calc.engine import compute_direct
from calc.schema import ExtractedProblem

from . import figtemplates as FT
from .verify import allowed_set, check_numbers

TOKEN_ID = "T1"
# 教科書の例題の行列（計算済みの例が無いときに使う）
DEFAULTS = {
    "eigen": ([["1", "1"], ["4", "1"]], "教科書 例題4.1 の行列"),
    "linmap": ([["2", "1"], ["1", "2"]], "例の行列"),
    "linmap_neg": ([["1", "2"], ["2", "1"]], "例の行列（det が負）"),
    "linmap_zero": ([["1", "2"], ["2", "4"]], "例の行列（det が 0）"),
    "linmap_rot": ([["0", "-1"], ["1", "0"]], "例の行列（90° の回転）"),
    "solve": ([["1", "1", "3"], ["1", "-1", "1"]], "例の連立方程式"),
    "solve_none": ([["1", "1", "1"], ["2", "2", "3"]], "例の連立方程式（解なし）"),
    "solve_inf": ([["1", "1", "1"], ["2", "2", "2"]], "例の連立方程式（解が無数）"),
}

# 話題の見分け（質問の文から）
_EIGEN = re.compile(r"固有値|固有ベクトル|固有空間|固有方程式|eigen|[AＡ]\s*[−\-ー－]\s*λ\s*[EＥ]")  # 「なぜ det(A−λE)=0？」は固有値の図（比較 4 回目：変換の図だと本文と食い違った）
_EIGEN_NO = re.compile(r"展開|因数分解|固有多項式の(計算|求め)|3\s*次|３次|3\s*×\s*3|重複度|複素")
_DET = re.compile(r"行列式|det")
_DET_MEANING = re.compile(r"意味|符号|負|マイナス|ゼロ|[=＝]\s*0|0\s*に(なる|なっ)|0だと|0の|面積|向き|裏返|つぶ|なぜ|どういう|何を表")
# 「零行列って」「単位行列とは」などの名前の質問は除く（名前の前に漢字が付くもの）
_ROTATE = re.compile(r"回転(行列|移動|変換|の行列|させる行列|を表す)")
_LINMAP = re.compile(r"1\s*次変換|一次変換|線形変換|線形写像|回転(行列|移動|変換|の行列|させる行列|を表す)|(?<![零単位対称転置正方逆拡大係数三角対角])行列(って(?!こと)|とは|の意味|は何|が表|で何|をかけ)|"
                     r"行列の列|変換(って|とは)")
_DET_PROC = re.compile(r"計算|求め方|求める|サラス|余因子|展開|手順|やり方")
# 「平行」は、直線・グラフの話のときだけ連立方程式の図にする。語だけで見ると、外積の質問の「平行四辺形」「a と b が平行に近い」で
# 解なしの連立方程式の図が確かめた段に出た（2026-12-15 の確かめ直しの j021：監査で確かめた段の重大）
_PARALLEL_LINES = r"(?:直線|グラフ|[2２二]\s*本)[^。？?]{0,15}平行(?!四辺形|移動|六面体)|平行(?!四辺形|移動|六面体)[^。？?]{0,10}(?:直線|[2２二]\s*本)"
_SOLVE = re.compile(r"連立|解(なし|が?ない|が無い|が?無数|が?無限|の個数|がいくつ|が1つ|が一つ|がただ)|一意|" + _PARALLEL_LINES
                    + r"|掃き出し法(って|で|は)|0\s*=\s*[01]|解って.*グラフ")
_SOLVE_NO = re.compile(r"3\s*元|３元|未知数が?3|3\s*つの未知数|逆行列(で|を使)|クラメル")


def _topic(question: str, results: list[dict] | None) -> str | None:
    q = question or ""
    secs = {(r.get("sec_no") or "") for r in (results or [])[:3]}
    if _EIGEN.search(q) and _ROTATE.search(q):  # 回転の固有値（実数の固有ベクトルがない）に例の行列の図は合わない
        return None
    if _EIGEN.search(q) and not _EIGEN_NO.search(q):
        return "eigen"
    if _SOLVE.search(q) and not _SOLVE_NO.search(q):
        return "solve"
    if _LINMAP.search(q):
        return "linmap"
    if _DET.search(q) and _DET_MEANING.search(q) and not (_DET_PROC.search(q) and not re.search(r"意味|なぜ|どういう", q)):
        return "linmap"
    if "4.2" in secs and re.search(r"意味|とは|って何|なぜ|どういう|求め方", q) and not _EIGEN_NO.search(q):
        return "eigen"
    return None


# ---------------------------------------------------------------------------
# 図ごとのデータ・見るポイント・分かること
# ---------------------------------------------------------------------------

def _num(s) -> str:
    return FT._num(s)


def _mtext(A) -> str:
    return f"A = ({_num(A[0][0])} {_num(A[0][1])} / {_num(A[1][0])} {_num(A[1][1])})"


def eigen_plan(A: list[list[str]], where: str) -> dict | None:
    if len(A) != 2 or len(A[0]) != 2:
        return None
    r = compute_direct(ExtractedProblem(operation="eigen", matrices={"A": A}))
    if r.special_case != "none" or not isinstance(r.structured, dict) or not r.structured.get("eigenvectors"):
        return None
    eigs = []  # 計算の手順と同じ順（小さい順）
    for lam, vecs in sorted(r.structured["eigenvectors"].items(), key=lambda kv: float(Fraction(kv[0]))):
        eigs.append({"lambda": lam, "v": list(vecs[0])})
    lams = "、".join(f"λ = {_num(e['lambda'])}" for e in eigs)
    n = len(eigs)
    look = (f"x を回して、x と Ax が同じ直線に乗るところを探す（乗るのは {lams} の{n}か所）" if n > 1
            else f"x を回して、x と Ax が同じ直線に乗るところを探す（{lams}）")
    learn = f"同じ直線に乗る方向が固有ベクトルで、そのときの伸び縮みの倍率が固有値（{lams}）"
    fig = FT.eigen(A, [(e["lambda"], tuple(e["v"])) for e in eigs], "minimal")
    nums = [x for row in A for x in row] + [e["lambda"] for e in eigs] + [x for e in eigs for x in e["v"]]
    cap = f"{_mtext(A)}。x を円の上で回して、x と Ax が同じ直線に乗る方向（固有ベクトル）を探す図。"
    return {"template": "eigen", "data": {"A": A, "eigs": eigs}, "svg": fig["svg"], "caption": cap,
            "look": look, "learn": learn, "where": f"システムが描いた図（{where}）",
            "keys_look": ["同じ直線", "向き"], "keys_learn": ["固有値", "固有ベクトル", "λ"], "nums": nums,
            "default_before": f"下の図で x を回して、x と Ax が同じ直線に乗るところを探してみてください（{lams}）。",
            "default_after": f"{learn}です。"}


def linmap_plan(A: list[list[str]], where: str, rot_deg: int | None = None) -> dict | None:
    if len(A) != 2 or len(A[0]) != 2:
        return None
    r = compute_direct(ExtractedProblem(operation="det", matrices={"A": A}))
    if r.special_case != "none":
        return None
    d = Fraction(str((r.structured or {}).get("det", "0")).replace("−", "-"))
    # 図の行列を「A」と呼ばない。本文で別の行列を A と呼ぶと、「|A| = 3」が本文の A の値に読めた（116 問の監査：|A| = 0 の行列の話の中で）
    M = "図の行列 (" + " / ".join(" ".join(_num(x) for x in row) for row in A) + ")"
    if d > 0:
        look = f"E から{M}へ変わるとき、正方形がどう変形して、面積が何倍になるか"
        learn = f"{M}の行列式は {_num(d)} で、面積は {_num(d)} 倍、F の字の向きはそのまま"
    elif d < 0:
        look = f"E から{M}へ変わる途中で、面積が 0 を通って F の字が裏返るところ"
        learn = f"{M}の行列式 {_num(d)} の負の符号は、図形が裏返ることを表し、面積の倍率は絶対値の {_num(abs(d))}"
    else:
        look = f"E から{M}へ変わるとき、正方形が最後に線につぶれるところ"
        learn = f"{M}の行列式は 0 で、図形は線につぶれ、面積が 0 になる（もとに戻せないので逆行列がない）"
    if rot_deg is not None:  # 回転の行列（DEFAULTS の値だけ。cos・sin の値はここで確かめる）
        import math
        c, s_ = round(math.cos(math.radians(rot_deg))), round(math.sin(math.radians(rot_deg)))
        if [[Fraction(x) for x in row] for row in A] != [[c, -s_], [s_, c]] or d != 1:
            return None
        look = f"{M}で、正方形と F の字が原点のまわりに左回りに {rot_deg}° 回るところ"
        learn = f"{M}は原点のまわりの {rot_deg}° の回転を表す行列で、回しても形と面積は変わらず、行列式は 1"
    fig = FT.linmap(A, "minimal")
    nums = [x for row in A for x in row] + [str(d), str(abs(d))]
    cap = f"{_mtext(A)}、det A = {_num(d)}。E から A へ少しずつ変えて、正方形の形と det（符号付きの面積の倍率）の変化を見る図。"
    if rot_deg is not None:
        cap = f"{_mtext(A)}、det A = 1。回す角度を 0° から {rot_deg}° まで少しずつ増やして、正方形と F の字が回る様子を見る図。"
    data = {"A": A, "det": str(d)} | ({"rot_deg": rot_deg} if rot_deg is not None else {})
    return {"template": "linmap", "data": data, "svg": fig["svg"], "caption": cap,
            "look": look, "learn": learn, "where": f"システムが描いた図（{where}）",
            "keys_look": ["面積", "変形", "裏返", "つぶ", "F"], "keys_learn": ["det", "行列式", "面積"], "nums": nums,
            "default_before": f"下の図では、{look}を見てください。",
            "default_after": f"{learn}です。"}


def solve_plan(Ab: list[list[str]], where: str) -> dict | None:
    if len(Ab) != 2 or len(Ab[0]) != 3:
        return None
    r = compute_direct(ExtractedProblem(operation="solve", matrices={"Ab": Ab}))
    sol = (r.structured or {}).get("solution") or {}
    case = {"unique": "unique", "none": "none", "infinite": "infinite"}.get(sol.get("type"))
    if not case:
        return None
    steps = [{"label": "もとの式", "rows": Ab, "text": " ／ ".join(FT.eq_text(*row) for row in Ab)}]
    for st in r.steps:
        if st.after and len(st.after) == 2 and len(st.after[0]) == 3:
            if [[Fraction(str(x)) for x in r] for r in st.after] == [[Fraction(str(x)) for x in r] for r in steps[-1]["rows"]]:
                continue  # 直線が動かない段（拡大係数行列をつくる など）は図では飛ばす
            steps.append({"label": "、".join(st.ops) or st.label, "rows": st.after,
                          "text": " ／ ".join(FT.eq_text(*row) for row in st.after)})
    solution = list(sol.get("particular") or []) if case == "unique" else None
    if case == "unique":
        look = "行基本変形で直線が動いても、交点が動かないところ"
        learn = f"交点 ({_num(solution[0])}, {_num(solution[1])}) が、ただ1つの解"
    elif case == "none":
        last = steps[-1]["rows"]
        zrow = next((r for r in last if Fraction(str(r[0])) == 0 and Fraction(str(r[1])) == 0), None)
        c = _num(zrow[2]) if zrow else "c"
        # 「(0でない数)」のような書き方はモデルが数式の中に写して読みにくくなるので、図の実際の式で書く
        look = f"掃き出すと2本目の式が 0x + 0y = {c} になって（左辺が 0、右辺が 0 でない）、直線が消えるところ"
        learn = "2本の直線は平行で、両方を満たす点がないので解なし"
    else:
        look = "掃き出すと2本目の式が 0 = 0 になって、直線が1本だけ残るところ"
        learn = "2本の直線は重なっていて、その直線上の点がすべて解（解が無数）"
    fig = FT.solve_lines([tuple(x) for x in Ab], case, tuple(solution) if solution else None,
                         "minimal" if case == "unique" else "contrast")
    nums = [x for row in Ab for x in row] + [x for s in steps for row in s["rows"] for x in row] + (solution or [])
    cap = f"{' ／ '.join(FT.eq_text(*row) for row in Ab)}。掃き出しの段ごとに、2本の直線がどう動くかを見る図。"
    return {"template": "solve", "data": {"case": case, "solution": solution, "steps": steps}, "svg": fig["svg"],
            "caption": cap, "look": look, "learn": learn, "where": f"システムが描いた図（{where}）",
            "keys_look": ["交点", "動か", "消え", "0 = 0", "0x", "1本", "残る"],
            "keys_learn": ["解"], "nums": nums,
            "default_before": f"下の図で、{look}を見てください。", "default_after": f"{learn}です。"}


def _from_example(topic: str, ex: dict | None):
    """計算済みの例があれば、その行列で描く（同じ操作のときだけ）。"""
    if not ex:
        return None
    p = ex["problem"]
    A = p.matrices.get("A")
    if topic == "eigen" and p.operation in ("eigen", "diagonalize") and A and len(A) == 2:
        return eigen_plan(A, "例の行列")
    if topic == "linmap" and p.operation == "det" and A and len(A) == 2:
        return linmap_plan(A, "例の行列")
    if topic == "solve" and p.operation == "solve":
        Ab = p.matrices.get("Ab")
        if Ab is None and A and p.vectors.get("b"):
            Ab = [row + [b] for row, b in zip(A, p.vectors["b"])]
        if Ab and len(Ab) == 2:
            return solve_plan(Ab, "例の連立方程式")
    return None


# 質問に具体的な式・数がある（「2x+3y=0」「1+i」「c1a1+…=0」「[[2,5],[…]]」）。例の行列の図は、学生の式と別物になる
_CONCRETE = re.compile(r"\d\s*[a-zA-Z]\s*[+\-−=]|[a-zA-Z\d]\s*=\s*[−\-]?\d|\[\[|\d\s*[+\-−]\s*\d*\s*i(?![a-zA-Z])")
# 点の座標「Q(-2,-3)」「(1, 0)」。行列を (1 2 / 1 3) や LaTeX で書いた質問は _CONCRETE に掛からないので、行列の読み取りと合わせて見る
# （2026-12-15 の実験問題 4 の確認：2 つの行列と点を書いた質問に、例の行列 (2 1 / 1 2) の図が 12/30 回付いた）
_POINT = re.compile(r"\(\s*[−\-]?\d+(?:\.\d+)?\s*[,，]\s*[−\-]?\d+(?:\.\d+)?\s*\)")


def _has_own_numbers(question: str) -> bool:
    """質問に、学生の式・行列・点が書いてある（例の行列の図を出すと、質問の数と別物になる）。"""
    q = re.sub(r"(?<![\w.])0\s*[=＝]\s*[01](?![\w.])", " ", question or "")  # 「0 = 0」「0 = 1」は話題の言葉
    return bool(_CONCRETE.search(q) or _POINT.search(q) or PT.parse_matrices(q))


# 「x=y=0 以外に解がない」は解が1つの話（「解がない」で解なしの図を出していた：hv60 の i134）
# 解が無数・解なしをはっきり書いた質問（その図は出してよい）
_MANY_OR_NONE = re.compile(r"0\s*[=＝]\s*0|無数|無限|重な|解(なし|が?ない|が無い)|平行")
# 未知数に値を置く・自由変数・一般解の話
_FREE_VAR = re.compile(r"自由変数|任意|パラメータ|媒介変数|一般解|とお(く|いて|いた)|と置|に(して|おいて|置いて)(も)?(いい|よい|良い|大丈夫)|"
                       # 「z = t」のように未知数を媒介変数で置く書き方だけ（「Ax=b」の x=b は当てない：Opus のレビュー）
                       r"[w-zｗ-ｚ]\s*[=＝]\s*[c-ks-uｃ-ｋｓ-ｕ](?![a-zａ-ｚ])")
_ONLY_SOL = re.compile(r"以外(に|の)解(が|は)?(ない|無い|存在しない|をもたない|を持たない)")


def _own_example(topic: str, question: str):
    """質問に書かれた式・行列で描く（2×2 の行列、未知数 x・y の式 2 本のときだけ）。描けなければ None。"""
    q = question or ""
    if topic == "solve":
        norm = PT.normalize_text(q)
        ms = list(PT._EQ_RE.finditer(norm))
        if len(ms) < 2 or norm[ms[0].end():ms[1].start()].strip(" ,，、と及びおよび　") != "":
            return None
        got = PT.parse_equations(norm[ms[0].start():ms[1].end()])
        if not got or got[2] != ["x", "y"]:
            return None
        A, b, _v = got
        return solve_plan([row + [bb] for row, bb in zip(A, b)], "質問の連立方程式")
    mats = PT.parse_matrices(q)
    if len(mats) == 1 and len(mats[0]) == 2 and all(len(r) == 2 for r in mats[0]):
        return eigen_plan(mats[0], "質問の行列") if topic == "eigen" else linmap_plan(mats[0], "質問の行列")
    return None


def _is_exercise(plan: dict) -> bool:
    from . import exercise_hint as EH

    d = plan.get("data") or {}
    if d.get("A"):
        return EH.match(ExtractedProblem(operation="det", matrices={"A": d["A"]})) is not None
    rows = (d.get("steps") or [{}])[0].get("rows")
    return bool(rows) and EH.match(ExtractedProblem(operation="solve", matrices={"Ab": rows})) is not None


def select(question: str, results: list[dict] | None, ex: dict | None = None,
           hidden: set[str] | frozenset = frozenset()) -> dict | None:
    """説明の回答に出すテンプレートの図。出さないときは None。"""
    topic = _topic(question, results)
    if not topic or f"T:{topic}" in hidden:
        return None
    if topic == "solve" and _FREE_VAR.search(question or "") and not _MANY_OR_NONE.search(question or ""):
        return None  # 自由変数の話：例の行列があっても、解が 1 つの例の図は回答（解は無数）と食い違う
    plan = _from_example(topic, ex)
    if plan is None and ex is not None:
        return None  # 計算の例があるのに、その行列で描けない：別の行列の図を並べると、例と図が混ざる
    if plan is None and ex is None:
        plan = _own_example(topic, question)
        if plan is None and _has_own_numbers(question):
            return None  # 学生の式と別の例で描くと、取り違える
    if plan is None:
        q = question or ""
        if topic == "eigen":
            plan = eigen_plan(*DEFAULTS["eigen"])
        elif topic == "linmap" and re.search(r"空間|[xyzｘｙｚ]\s*軸の(まわり|周り)|[xyz]{2}\s*平面|3\s*次元|ℝ\s*[³3]|R\^?3", q):
            plan = None  # 空間の変換（x 軸のまわりの回転・xy 平面の対称移動）に、平面の例の図は合わない
        elif topic == "linmap":
            # 回転の質問には回転の例（「θ 回転は線形写像で表現行列が R_θ？」に面積が 3 倍になる例の行列を出した：j287）。
            # 「f(0)=0」の 0 は、行列式が 0 の話ではない（「線形写像なら f(0)=0 はなぜ？」につぶれる例を出した：j249）
            qz = re.sub(r"f\s*[(（]\s*[0０𝟎o]\s*[)）]\s*[=＝]\s*[0０𝟎o]", " ", q)
            key = "linmap_rot" if (_ROTATE.search(q) or "回転" in q) else "linmap_neg" if re.search(r"負|マイナス|裏返|向き", q) else (
                "linmap_zero" if re.search(r"ゼロ|[=＝]\s*0|0\s*に|0だと|0の|つぶ|逆行列が?(ない|無い)", qz) else "linmap")
            plan = linmap_plan(*DEFAULTS[key], rot_deg=90 if key == "linmap_rot" else None)
        elif topic == "solve":
            # 学生の言葉（「解なしだよね？」）より、式の形（0 = 0）と「〜以外に解がない」を先に見る
            key = ("solve_inf" if re.search(r"0\s*[=＝]\s*0|無数|無限|重な", q) else
                   "solve" if _ONLY_SOL.search(q) else
                   "solve_none" if re.search(r"解(なし|が?ない|が無い)|平行", q) else
                   None if _FREE_VAR.search(q) else "solve")
            # 未知数に値を置く・自由変数の話（自由変数に好きな数を入れてよいか、など）は、解が無数にあるかを質問から決められない。
            # 2026-12-17 の実験で、この質問に「交点がただ 1 つの解」の例の図を付け、回答（解は無数）と食い違った。図は付けない
            plan = solve_plan(*DEFAULTS[key]) if key else None
    if plan and _is_exercise(plan):  # 演習の行列の図は出さない（固有値などが見えてしまう）
        plan = None
    if plan:
        plan["topic"] = topic
        plan["id"] = TOKEN_ID
    return plan


def for_calc(problem: ExtractedProblem, res) -> dict | None:
    """計算の回答に付ける図（手順の後ろの決まった位置）。前後の文はコードの定型文。"""
    if res.special_case not in ("none", "no_solution", "infinite_solutions"):
        return None
    A = problem.matrices.get("A")
    plan = None
    if problem.operation in ("eigen", "diagonalize") and A and len(A) == 2 and len(A[0]) == 2:
        plan = eigen_plan(A, "この問題の行列")
    elif problem.operation == "solve":
        Ab = problem.matrices.get("Ab")
        if Ab is None and A and problem.vectors.get("b"):
            Ab = [row + [b] for row, b in zip(A, problem.vectors["b"])]
        if Ab and len(Ab) == 2 and len(Ab[0]) == 3:
            plan = solve_plan(Ab, "この問題の連立方程式")
    if plan:
        plan["id"] = TOKEN_ID
        plan["topic"] = plan["template"]
    return plan


# ---------------------------------------------------------------------------
# モデルへの指示と、前後の文の確かめ
# ---------------------------------------------------------------------------

def _example_desc(plan: dict) -> str:
    d = plan.get("data") or {}
    if d.get("A"):
        A = d["A"]
        return "A = (" + " / ".join(" ".join(_num(x) for x in row) for row in A) + ")"
    steps = d.get("steps") or []
    return steps[0].get("text", "") if steps else ""


def prompt_block(plan: dict) -> str:
    ex = _example_desc(plan)
    return "\n".join([
        f"システムが描いた図（必ず1回使う）: [[fig:{plan['id']}]] … {plan['caption']}",
        f"  図の例: {ex}（図の中にも表示される）。図の数（交点・固有値など）を、本文の別の例の答えとして書かない。",
        f"  見るポイント: {plan['look']}",
        f"  分かること: {plan['learn']}",
        "図の使い方:",
        f"- 図の話をする段落の後に [[fig:{plan['id']}]] を単独の行で1回だけ書く。",
        "- 図の直前の1文で、見るポイントを学生に予告する（「下の図で〜を見てください」など）。",
        "- 図の直後の1文で、分かることをまとめ、続きの説明につなげる。",
        "- 図の中の数は、見るポイント・分かることに書いた数だけを使う。図に無いことを図から読み取ったように書かない。",
        "- 図の行列や式を数で書き写さない（図の中に表示される）。「下の図の例で」と触れればよい。",
    ])


def _sentences_around(text: str, token: str) -> tuple[str, str]:
    i = text.find(token)
    if i < 0:
        return "", ""
    before = text[:i].rstrip()
    after = text[i + len(token):].lstrip()
    b = re.split(r"(?<=[。．\n])", before)
    b = [s for s in b if s.strip()]
    a = re.split(r"(?<=[。．\n])", after)
    a = [s for s in a if s.strip()]
    return (b[-1] if b else ""), (a[0] if a else "")


def check(text: str, plan: dict, question: str = "") -> list[str]:
    """前後の文の問題（なければ []）。"""
    token = f"[[fig:{plan['id']}]]"
    n = (text or "").count(token)
    if n == 0:
        return ["図 [[fig:{}]] が本文に無い".format(plan["id"])]
    probs = []
    if n > 1:
        probs.append("図を2回以上書いている")
    before, after = _sentences_around(text, token)
    if not any(k in before for k in plan["keys_look"]):
        probs.append(f"図の直前の文に見るポイント（{plan['look']}）が無い")
    if not any(k in after for k in plan["keys_learn"]):
        probs.append(f"図の直後の文に分かること（{plan['learn']}）が無い")
    allowed = allowed_set(plan["nums"] + ["0", "1", "2"]) | allowed_set(re.findall(r"-?\d+(?:/\d+)?", question or ""))
    for s in (before, after):
        chk = check_numbers(s, allowed)
        if not chk["ok"]:
            probs.append(f"図のまわりの文に図に無い数（{'、'.join(chk['not_allowed'])}）")
    return probs


def ensure(text: str, plan: dict) -> str:
    """確かめに通らなかったとき：図の行と、その直前・直後の段落で図に触れている文を取り除き、
    元の位置に「定型の前の文 → 図 → 定型の後の文」を入れる（図が無ければ最後に足す）。"""
    token = f"[[fig:{plan['id']}]]"
    block = f"{plan['default_before']}\n\n{token}\n\n{plan['default_after']}"
    paras = [x for x in re.split(r"\n\s*\n", text or "") if x.strip()]
    idx = next((i for i, x in enumerate(paras) if token in x), None)
    if idx is None:
        return "\n\n".join(paras + [block])
    rest = paras[idx].replace(token, "").strip()
    paras[idx] = rest
    for j in (idx - 1, idx, idx + 1):
        if 0 <= j < len(paras):
            sents = re.split(r"(?<=[。．])", paras[j])
            paras[j] = "".join(x for x in sents if "図" not in x).strip()
    paras.insert(idx, block)
    return "\n\n".join(x for x in paras if x.strip())


def public(plan: dict) -> dict:
    """画面に渡す形（tutor/playground の図の契約）。"""
    return {"id": plan["id"], "kind": "template", "template": plan["template"], "anim": True,
            "svg": plan["svg"], "caption": plan["caption"], "look": plan["look"], "learn": plan["learn"],
            "where": plan["where"], "data": plan["data"]}
