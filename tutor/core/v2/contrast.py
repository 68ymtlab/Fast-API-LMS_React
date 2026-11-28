"""意味・理由・手順の回答の最後に、計算エンジンで計算した「対比の例」を付ける。

生成AIとの比較（8 回目）で、強い生成AIに負ける理由のひとつは、当てはまる例と当てはまらない例を並べて見せることだった
（重解でも対角化できる 2E とできない (1 1 / 0 1)、行列式が負の折り返しと正の回転 など）。
モデルに数の例を書かせると計算を誤るので、よく出る対比は決まった行列をコードで計算して、文もコードが書く。
"""
from __future__ import annotations

import re

from calc.engine import compute
from calc.schema import ExtractedProblem

from .generate import latex_matrix, latex_vector


def _det(M):
    return compute(ExtractedProblem(operation="det", matrices={"A": M})).structured["det"]


def _m(M) -> str:
    return latex_matrix(M)


def _num(s: str) -> str:
    return str(s).replace("-", "−")


def _sign():
    R, T = [["1", "0"], ["0", "-1"]], [["0", "-1"], ["1", "0"]]
    return [
        f"- 折り返し（$x$ 軸で裏返す）$A = {_m(R)}$：$|A| = {_det(R)}$。図形は裏返る",
        f"- 回転（90° 回す）$B = {_m(T)}$：$|B| = {_det(T)}$。向きはそのまま",
    ], "どちらも面積は変わらない（絶対値は 1）が、符号で裏返るかどうかが分かれます。"


def _diag():
    J, D = [["1", "1"], ["0", "1"]], [["2", "0"], ["0", "2"]]
    rj = compute(ExtractedProblem(operation="diagonalize", matrices={"A": J})).structured
    rd = compute(ExtractedProblem(operation="eigen", matrices={"A": D})).structured
    (lj, mj), = rj["eigenvalues"].items()
    (ld, md), = rd["eigenvalues"].items()
    return [
        f"- $A = {_m(J)}$：固有値 $\\lambda = {lj}$（重複度 {mj}）、固有空間の次元 {rj['geometric'][lj]}。"
        "1 次独立な固有ベクトルが 1 本しかないので、対角化できない",
        f"- $B = {_m(D)}$：固有値 $\\lambda = {ld}$（重複度 {md}）、固有空間の次元 {rd['geometric'][ld]}。"
        "0 でないベクトルはすべて固有ベクトルで、対角化できる（もともと対角行列）",
    ], "重解かどうかではなく、固有空間の次元が重複度と等しいかで決まります。"


def _regular():
    A, B = [["1", "2"], ["3", "4"]], [["1", "2"], ["2", "4"]]
    return [
        f"- $A = {_m(A)}$：$|A| = {_det(A)}$ なので正則（逆行列がある）",
        f"- $B = {_m(B)}$：$|B| = {_det(B)}$ なので正則でない（2 行目が 1 行目の 2 倍）",
    ], "行列式が 0 かどうかで、逆行列があるかが分かれます。"


def _solutions():
    A, b1, b2 = [["1", "2"], ["2", "4"]], ["3", "6"], ["3", "5"]
    A3, b3 = [["1", "2"], ["3", "4"]], ["5", "6"]
    r1 = compute(ExtractedProblem(operation="solve", matrices={"A": A}, vectors={"b": b1}))
    r2 = compute(ExtractedProblem(operation="solve", matrices={"A": A}, vectors={"b": b2}))
    r3 = compute(ExtractedProblem(operation="solve", matrices={"A": A3}, vectors={"b": b3}))
    if (r1.special_case, r2.special_case, r3.special_case) != ("infinite_solutions", "no_solution", "none"):
        return None
    return [
        f"- $x + 2y = 5,\\ 3x + 4y = 6$：係数行列の階数 2 = 未知数の個数 2。解はただ 1 つ（${r3.answer_latex}$）",
        "- $x + 2y = 3,\\ 2x + 4y = 6$：係数行列と拡大係数行列の階数がどちらも 1 で、未知数の個数 2 より小さい。解は無数",
        "- $x + 2y = 3,\\ 2x + 4y = 5$：係数行列の階数 1、拡大係数行列の階数 2 で等しくない。解なし（掃き出すと $0 = -1$）",
    ], "同じ左辺でも、右辺によって「無数」か「なし」かが変わります。"


def _independence():
    a, b, c = ["1", "2"], ["3", "4"], ["2", "4"]
    r1 = compute(ExtractedProblem(operation="independence", matrices={"vectors": [a, b]}))
    r2 = compute(ExtractedProblem(operation="independence", matrices={"vectors": [a, c]}))
    if "1次独立" not in r1.answer or "1次従属" not in r2.answer:
        return None
    return [
        f"- ${latex_vector(a)}$ と ${latex_vector(b)}$：並べた行列の階数 2 = 本数 2。1 次独立（平行でない）",
        f"- ${latex_vector(a)}$ と ${latex_vector(c)}$：階数 1 < 本数 2。1 次従属（$2\\boldsymbol{{a}}_1 - \\boldsymbol{{a}}_2 = \\boldsymbol{{0}}$）",
    ], "2 本のベクトルなら、1 次独立は「平行でない」と同じです。"


def _commute():
    A, B, E = [["1", "2"], ["3", "4"]], [["0", "1"], ["1", "0"]], [["1", "0"], ["0", "1"]]
    ab = compute(ExtractedProblem(operation="product", matrices={"A": A, "B": B})).structured
    ba = compute(ExtractedProblem(operation="product", matrices={"A": B, "B": A})).structured
    key = next(k for k in ("product", "AB", "result") if k in ab)
    return [
        f"- $A = {_m(A)},\\ B = {_m(B)}$：$AB = {_m(ab[key])}$、$BA = {_m(ba[key])}$。順番で答えが変わる",
        f"- $A$ と $E = {_m(E)}$：$AE = EA = A$。交換できる組もある",
    ], "一般には $AB \\neq BA$ なので、積の順番は入れ替えられません。"


# (質問の言い方, 作る関数, 見出し)
TOPICS = [
    (re.compile(r"重解|重複|対角化でき(?:ない|る|ます)|対角化の条件|対角化可能"), _diag, "重解のときの対角化"),
    (re.compile(r"行列式[^。]{0,8}(?:負|マイナス|符号)|裏返|向きが"), _sign, "行列式の符号"),
    (re.compile(r"正則|逆行列が?(?:ある|存在|ない|無い)|行列式が\s*0|行列式が０"), _regular, "正則かどうか"),
    (re.compile(r"解が?(?:無数|ない|無い|なし)|解の個数|無数の解"), _solutions, "解の個数"),
    (re.compile(r"[1１一]次(?:独立|従属)"), _independence, "1 次独立"),
    (re.compile(r"積[^。]{0,10}(?:順番|順序|交換)|AB\s*[=＝≠]\s*BA|AB\s*と\s*BA"), _commute, "積の順番"),
]


# 対比に使う行列（演習として登録された行列と同じなら、答えが見えるので付けない）
MATRICES = {
    "_sign": [[["1", "0"], ["0", "-1"]], [["0", "-1"], ["1", "0"]]],
    "_diag": [[["1", "1"], ["0", "1"]], [["2", "0"], ["0", "2"]]],
    "_regular": [[["1", "2"], ["3", "4"]], [["1", "2"], ["2", "4"]]],
    "_solutions": [[["1", "2"], ["2", "4"]], [["1", "2"], ["3", "4"]],
                   [["1", "2", "3"], ["2", "4", "6"]], [["1", "2", "3"], ["2", "4", "5"]], [["1", "2", "5"], ["3", "4", "6"]]],
    "_independence": [[["1", "3"], ["2", "4"]], [["1", "2"], ["2", "4"]]],
    "_commute": [[["1", "2"], ["3", "4"]], [["0", "1"], ["1", "0"]]],
}


def _uses_exercise(fn) -> bool:
    from . import exercise_hint as EH

    for M in MATRICES.get(fn.__name__, []):
        if EH.match(ExtractedProblem(operation="det", matrices={"A": M})) is not None:
            return True
        if len(M[0]) == len(M) + 1 and EH.match(ExtractedProblem(operation="solve", matrices={"Ab": M})) is not None:
            return True
    return False


def pick(question: str) -> dict | None:
    """質問に合う対比があれば {topic, md}。"""
    q = question or ""
    for rx, fn, title in TOPICS:
        if rx.search(q):
            if _uses_exercise(fn):
                return None
            try:
                built = fn()
            except Exception:  # noqa: BLE001  計算できなければ付けない
                return None
            if not built:
                return None
            lines, tail = built
            md = "**比べてみる**（数はシステムが計算）\n\n" + "\n".join(lines) + "\n\n" + tail
            return {"topic": title, "md": md}
    return None


PROMPT_NOTE = "回答の最後に、システムが計算した対比の例（{topic}）を付ける。本文で同じ対比を数の例で書かなくてよい。"
