"""計算の回答の本文を、モデルを通さずにコードで組み立てる。

比較 8 回目で、計算の説明の誤りはモデルが書いた「なぜその操作をするか」の文から出ていた
（「(2,1) 成分を 0 にするのは未知数を減らすため」「単位行列を引いた行列」など）。
手順と数はもともとコード（sympy）が出しているので、本文も操作ごとに決まった文で組み立てる。
本文は「答え → 方針となぜこの手順か → 答えの意味 → 検算」の短い形にし、細かい段は画面の計算手順に任せる。
「もっと詳しく」「短く」の書き直しは、これまでどおりモデルが書く（generate.explain_calc）。
"""
from __future__ import annotations

import re

# 操作（と方法）ごとの (方針, なぜこの手順か, 答えの意味)。意味は無ければ ""
POLICY: dict[tuple[str, str | None], tuple[str, str, str]] = {
    ("det", "formula"): (
        "2 次の行列式は、公式 $ad - bc$ で計算します。",
        "",
        "行列式の絶対値は、この行列で図形を移したときの面積の倍率を表し、行列式が負なら向きが裏返ります。",
    ),
    ("det", "textbook"): (
        "教科書の方法で、1 列目の (1,1) 成分以外を 0 にして次数を下げることを繰り返し、2 次まで下げて計算します。",
        "行基本変形 Ⅰ（ある行に別の行の k 倍を加える）では行列式の値は変わらないので、1 列目を 0 にしてから"
        " $a_{11}\\tilde{a}_{11}$ で展開すると、次数が 1 つ下がります。共通因子をくくり出したときと、"
        "行を入れ替えたとき（−1 倍）は、前に出た数を最後に掛けます。",
        "",
    ),
    ("det", "row_reduction"): (
        "行基本変形で上三角行列にして、対角成分の積を求めます。",
        "行基本変形 Ⅰ では値が変わらず、入れ替え（Ⅲ）では −1 倍、行の k 倍（Ⅱ、k ≠ 0）では k 倍になるので、その分を最後に戻します。",
        "",
    ),
    ("det", "sarrus"): ("3 次の行列式を、サラスの方法で計算します。", "", ""),
    ("det", "cofactor"): (
        "0 がいちばん多い行（または列）で余因子展開して計算します。0 の成分の項は計算しなくてよいからです。",
        "(i, j) 成分に、その余因子（小行列式に符号 $(-1)^{i+j}$ を付けたもの）を掛けて足すと、行列式になります。",
        "",
    ),
    ("inverse", None): (
        "$(A \\mid E)$ に行基本変形をして、左半分を $E$ にします。そのとき右半分が $A^{-1}$ です。",
        "行基本変形は、左から基本行列を掛けることと同じです。左半分を $E$ にした基本行列の積は $A^{-1}$ なので、"
        "同じ積を掛けた右半分の $E$ が $A^{-1}$ になります。",
        "",
    ),
    ("solve", None): (
        "拡大係数行列 $(A \\mid \\boldsymbol{b})$ を、掃き出し法で簡約化します。",
        # 「左下を 0 にしていくと、下の式から順に未知数が決まる」は外した：手順は左下だけでなく上も 0 にする（簡約化）ので
        # 手順と合わず、解が無数のときは未知数が決まらない（astra6.3 の見直し、会話 h5・a6）
        "行基本変形は、式どうしを足したり定数倍したりすることと同じなので、解は変わりません。",
        "",
    ),
    ("solve", "cramer"): (
        "クラメルの公式で解きます。$x_j = |A_j| / |A|$（$A_j$ は $A$ の $j$ 列目を右辺に置きかえた行列）。",
        "係数行列が正則（$|A| \\neq 0$）なら解はただ 1 つで、クラメルの公式で各未知数を行列式の比として求められます。",
        "",
    ),
    ("solve", "inverse_method"): (
        "係数行列 $A$ の逆行列を求め、$\\boldsymbol{x} = A^{-1}\\boldsymbol{b}$ で解きます。",
        "$A\\boldsymbol{x} = \\boldsymbol{b}$ の両辺に左から $A^{-1}$ を掛けると、$A^{-1}A = E$ なので $\\boldsymbol{x} = A^{-1}\\boldsymbol{b}$ になります（$|A| \\neq 0$ のときだけ使えます）。",
        "",
    ),
    ("inverse", "formula"): (
        "2 次の公式 $A^{-1} = \\frac{1}{ad-bc}\\begin{pmatrix}d&-b\\\\-c&a\\end{pmatrix}$ で求めます（$ad-bc \\neq 0$ のときだけ使えます）。",
        "",
        "",
    ),
    ("inverse", "cofactor"): (
        "余因子 $\\tilde{a}_{ij}$ をすべて求め、転置の位置に並べて $|A|$ で割ります：$A^{-1} = \\frac{1}{|A|}(\\tilde{a}_{ji})$（定理3.10）。",
        "余因子を (i, j) の位置ではなく (j, i) の位置に並べるのは、$A$ とその行列の積が $|A|E$ になるように並べるためです。",
        "",
    ),
    ("rank", None): (
        "行基本変形で階段形にして、0 でない行（成分が 1 つでも 0 でない行）の数を数えます。",
        "行基本変形をしても階数は変わらないので、変形したあとの行列で数えてかまいません。",
        "階数は、行列の中で本当に独立な行の数です。",
    ),
    ("rref", None): (
        "掃き出し法で、各行の先頭を 1 にし、その列のほかの成分を 0 にします。",
        "行基本変形を繰り返しても、行列が表す連立方程式の解は変わりません。",
        "",
    ),
    ("eigen", None): (
        "固有方程式 $|A - \\lambda E| = 0$ を解いて固有値を求め、固有値ごとに $(A - \\lambda E)\\boldsymbol{x} = \\boldsymbol{0}$ を解きます。",
        "固有ベクトルは $(A - \\lambda E)\\boldsymbol{x} = \\boldsymbol{0}$ の $\\boldsymbol{0}$ でない解です。"
        "そのような解があるのは $|A - \\lambda E| = 0$ のときだけなので、まずこの式から $\\lambda$ を決めます。"
        "次に、変形した行列を式に直すと（上の手順の「式にすると」）、固有ベクトルが読み取れます。",
        "固有値は、固有ベクトルの方向にどれだけ伸び縮みするか（負なら逆向き）を表す倍率です。",
    ),
    ("diagonalize", None): (
        "固有値と固有ベクトルを求め、固有ベクトルを列に並べた行列 $P$ をつくります。",
        "1 次独立な固有ベクトルが $n$ 本そろえば $P$ は正則で、$P^{-1}AP$ は対角成分が固有値の対角行列になります。"
        "$P$ の列の順と、対角成分の固有値の順はそろえます。",
        "",
    ),
    ("power", "diagonalize"): (
        "対角化 $P^{-1}AP = D$ を使い、$A^n = PD^nP^{-1}$ で計算します（$D^n$ は対角成分を n 乗するだけ）。",
        "$A = PDP^{-1}$ なので、$A^n = PDP^{-1}PDP^{-1}\\cdots = PD^nP^{-1}$ となり、間の $P^{-1}P$ が $E$ になって消えます。",
        "",
    ),
    ("power", None): (
        "前の結果に $A$ を右から掛けることを繰り返します。",
        "",
        "",
    ),
    ("product", None): (
        "積 $AB$ の (i, j) 成分は、$A$ の i 行目と $B$ の j 列目の成分を順に掛けて足したものです。",
        "",
        "",
    ),
    ("product", "matvec"): (
        "1 次変換で点が移る先は、表現行列に点の位置ベクトル（列ベクトル）を掛けて求めます。",
        "行列とベクトルの積の i 番目の成分は、行列の i 行目とベクトルの成分を順に掛けて足したものです。",
        "",
    ),
    ("transpose", None): ("行と列を入れ替えます（(i, j) 成分を (j, i) 成分にする）。", "", ""),
    # LU 分解（2026-12-15）：方針の文が無く、モデルが説明を書いて L・U を「[(1, 0, 0), …]」の文字列のまま出していた
    ("lu", None): (
        "対角成分より下の成分を、上の行の何倍かを引く行基本変形で 0 にしていきます。残った上三角行列が $U$、引いた倍率を並べた下三角行列が $L$ です。",
        "$L$ の (i, j) 成分（i > j）は、j 列目を掃き出すときに i 行から引いた j 行の倍率で、対角成分は 1 です。",
        "",
    ),
    ("independence", None): (
        "ベクトルを列に並べた行列の階数を求め、ベクトルの個数と比べます。",
        "階数がベクトルの個数と等しければ 1 次独立、小さければ 1 次従属です。"
        "1 次従属のときは、$c_1\\boldsymbol{a}_1 + \\dots = \\boldsymbol{0}$ となる 0 でない係数の組が 1 つ見つかります。",
        "",
    ),
}

# 特別な場合の「なぜそうなるか」
SPECIAL: dict[str, str] = {
    "no_inverse": "逆行列があるかどうかは、掃き出しをする前に行列式で確かめられます。"
                  "行列式が 0 の行列は、0 でないベクトルを零ベクトルに移すものがあるので、もとに戻す行列（逆行列）がありません。",
    "no_solution": "変形の途中で $0 = c$（$c$ は 0 でない数）の行が出ると、どんな値を入れても成り立たないので、解はありません。",
    "infinite_solutions": "係数行列と拡大係数行列の階数が等しく、未知数の個数より小さいので、自由に選べる未知数が残ります。"
                          "その未知数を $t$ とおくと、解は $t$ を使って無数に表せます。",
    "not_diagonalizable": "ある固有値で、固有空間の次元（1 次独立な固有ベクトルの本数）が重複度より小さいと、"
                          "固有ベクトルが $n$ 本そろわないので対角化できません。",
    "complex_eigen": "固有方程式が実数の範囲ですべては解けないので、実数でない（複素数の）固有値を含みます。",
}

# 特別な場合に、ふつうの方針の文の代わりに使う方針
SPECIAL_POLICY: dict[tuple[str, str], str] = {
    ("diagonalize", "not_diagonalizable"): "固有値と固有ベクトルを求め、1 次独立な固有ベクトルが $n$ 本（行列の次数だけ）あるかを確かめます。",
}

OPS = {op for op, _ in POLICY}


def supported(res) -> bool:
    return res.operation in OPS and bool(res.steps) and res.special_case not in ("not_square", "too_large", "timeout", "unsupported")


def _method(res) -> str | None:
    return (res.structured or {}).get("method") if isinstance(res.structured, dict) else None


def _policy(res) -> tuple[str, str, str] | None:
    return POLICY.get((res.operation, _method(res))) or POLICY.get((res.operation, None))


def _answer_block(res) -> str:
    latex = res.answer_latex or ""
    if res.special_case == "none" and "matrix" in latex:
        # 行列の答えは表示した行列で見せる（「[(1/2, −1/2), …]」の文字列は読みにくい：比較 8 回目）
        head = res.answer.split("。")[0] + "。" if res.operation == "diagonalize" and "対角化できます" in res.answer else ""
        return (head + "\n\n" if head else "") + f"$${latex}$$"
    if res.special_case == "none" and latex and res.operation in ("det", "rank"):
        note = res.answer[res.answer.find("（"):] if "（" in res.answer else ""
        return f"答えは ${latex}$ です。{note}"
    ans = res.answer.strip()
    return ans if ans.endswith(("。", "）")) else ans + "。"


STEPS_MARK = "<!-- steps -->"  # 画面はここに計算手順を入れる（LMS の画面もプレイグラウンドも対応）


def compose(problem, res, ph: dict) -> str:
    """答え → 方針 →（画面の計算手順）→ なぜこの手順か → 意味 → 検算。
    比較 10 回目で「答えのあとに一般論と検算が来て、手順がいちばん最後なので読みにくい」と言われた。
    方針の 1 文のすぐあとに手順を置き、理由と検算は手順を見たあとに読む形にする。"""
    pol = _policy(res)
    if pol and res.operation == "power":
        # 「右から A を掛けることを繰り返す」は 2 ≤ n ≤ 5 のときだけ。負の n は A⁻¹ を掛け、0 乗と大きい n は繰り返さない
        # （2026-12-21 の定型文の洗い出し）
        try:
            n = int(str((res.structured or {}).get("n")))
        except (TypeError, ValueError):
            n = None
        if n is not None and n < 0:
            pol = ("$A^{-1}$ を求めて、前の結果に $A^{-1}$ を掛けることを繰り返します。", "", "") if n <= -2 else None
        elif n is not None and not 2 <= n <= 5:
            pol = None
    if pol and (res.operation, res.special_case) in SPECIAL_POLICY:
        pol = (SPECIAL_POLICY[(res.operation, res.special_case)], "", "")
    before = [_answer_block(res)]
    after = []
    if pol and res.special_case != "no_inverse":  # 逆行列がないときは、掃き出しの方針は要らない
        before.append(pol[0])
        if pol[1] and res.special_case in ("none", "infinite_solutions"):
            after.append(pol[1])
    sp = SPECIAL.get(res.special_case)
    if sp:
        after.append(sp)
    if pol and pol[2] and res.special_case == "none":
        after.append(pol[2])
    check = (ph.get("check") or ("", ""))[0]
    if check:
        after.append(check)
    parts = [p for p in before if p] + ([STEPS_MARK] if res.steps else []) + [p for p in after if p]
    text = "\n\n".join(parts)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
