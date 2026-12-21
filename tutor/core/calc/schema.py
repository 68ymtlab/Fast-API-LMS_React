"""計算エンジン（tutor_v2 の M5）の共通スキーマ。

ここは 3 つの部品が共有する「契約」。変えるときは全員の部品とテストを一緒に直す。
- LLM の書き出し（extract_llm.py）が `ExtractedProblem` を作る
- 書き出しの検証（extract_check.py）が `ExtractionCheck` を返す
- sympy の計算（engine.py）が `CalcResult` を返す
- 評価（tutor/evaluation/calc/）がこれらを使う

設計書: agents/workspace rag/reports/tutor_design_v2.md 5章
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# 5.1 の操作。列挙にない操作は "unsupported" として扱い、計算しない
Operation = Literal[
    "det",            # 行列式
    "inverse",        # 逆行列
    "solve",          # 連立1次方程式（A と b、または拡大係数行列 Ab）
    "rank",           # 階数
    "rref",           # 掃き出し法の結果（簡約化）
    "eigen",          # 固有値・固有ベクトル
    "diagonalize",    # 対角化（P と D）
    "power",          # A^n
    "product",        # 積 AB
    "transpose",      # 転置
    "independence",   # 1次独立か（列ベクトルの組）
    "inner",          # 内積
    "cross",          # 外積
    "norm",           # 大きさ
    "lu",             # LU 分解（行の入れかえなし。matrices["A"]、4次まで）
    "gram_schmidt",   # シュミットの直交化（matrices["vectors"] の各要素が1本のベクトル。2〜3本、4次元まで）
    "cayley_hamilton",  # ケーリー・ハミルトンの定理 p(A) = O の確かめ（3次まで）
    "jordan",         # ジョルダン標準形（P と J。3次まで、固有値が実数で厳密に求まるとき）
    "unsupported",
]

# 成分は文字列で持つ（"1", "-2", "3/4", "0.5", "a" など）。数値化は engine が sympy で行う
Matrix = list[list[str]]
Vector = list[str]


class ExtractedProblem(BaseModel):
    """LLM が学生の入力から書き出す問題（5.2）。画面の行列入力欄からも同じ形で届く。"""

    model_config = ConfigDict(extra="forbid")

    operation: Operation
    # 名前 → 行列（またはベクトルの並び）。よく使う名前：A（主の行列）、B（2つ目）、b（右辺ベクトル）、
    # Ab（拡大係数行列）、vectors（independence 用の列ベクトルの組：各要素がベクトル）
    matrices: dict[str, Matrix] = Field(default_factory=dict)
    vectors: dict[str, Vector] = Field(default_factory=dict)
    # power の n など
    params: dict[str, str] = Field(default_factory=dict)
    # 学生が指定した方法（"sarrus" / "cofactor" / "row_reduction" / "triangular" / "formula"）。無ければ None。
    # 行列式は既定で教科書の計算法（くくり出し・(1,1) を1に・1列目を0に・次数を下げる）。"row_reduction" と
    # "triangular" は上三角にして対角成分を掛ける方法

    method_hint: str | None = None
    # 入力のどこから書き出したか（数字の照合に使う）
    source_text_span: str = ""


IssueCode = Literal[
    "schema",            # 形が不正（行の長さがそろわない、成分が数でも許した文字でもない）
    "digits_mismatch",   # 入力の数字と成分が過不足なく一致しない
    "not_square",        # 正方行列が必要な操作なのに正方でない
    "size_mismatch",     # 積・連立方程式などで大きさが合わない
    "too_large",         # max_matrix_size を超える
    "missing_object",    # 必要な行列・ベクトルが無い
    "votes_disagree",    # 複数回の書き出しが一致しない
]


class ExtractionIssue(BaseModel):
    code: IssueCode
    detail: str = ""


class ExtractionCheck(BaseModel):
    """書き出しの検証の結果（5.3）。ok=False でも、not_square などは『答えとして説明する』ケースがある。"""

    ok: bool
    issues: list[ExtractionIssue] = Field(default_factory=list)
    # 学生に確認すべきか（5.5：多数決が割れた、数字が合わない など）
    needs_confirmation: bool = False
    # 確認するときに見せる文（「3行目は (2, -1, 4) で合っていますか？」）
    confirmation_hint: str = ""


SpecialCase = Literal[
    "none",
    "no_inverse",            # det = 0
    "no_solution",           # 0 = c (c≠0) の行
    "infinite_solutions",    # 自由に選べる文字がある
    "not_square",            # 定義されない
    "not_diagonalizable",    # 固有空間の次元が足りない
    "complex_eigen",         # 固有値が複素数
    "not_factorable",        # 固有多項式が有理数の範囲で因数分解できない（数値近似で答える）
    "too_large",             # 大きすぎて手順を出さない
    "timeout",               # sympy が時間内に終わらない
    "needs_pivoting",        # LU 分解：ピボットが0で行の入れかえが必要（入れかえなしの LU 分解はできない）
    "not_independent",       # シュミットの直交化：入力が1次従属（途中で零ベクトルになる）
    "unsupported",           # 未対応の操作
]


class Step(BaseModel):
    """手順の1段（5.4）。label は目的ラベル（「1列目の (2,1)・(3,1) 成分を0にする」）。"""

    id: str                                  # "S1", "S2", ...
    label: str                               # 目的ラベル（日本語）
    ops: list[str] = Field(default_factory=list)   # 基本変形など（「2行 − 2×1行」「1行 ↔ 2行」「1行 × 1/2」）
    before: Matrix | None = None             # この段の前の行列（文字列の成分）
    after: Matrix | None = None              # この段の後の行列
    value: str | None = None                 # この段で出る値（行列式の積、固有多項式など）
    latex: str | None = None                 # 表示用の LaTeX（任意）
    detail: list[dict] | None = None         # 段の中の小さな段 [{text, expr, value}]（成分ごとの式。expr・value は LaTeX）
    answer: bool = False                     # この段の結果が答え（の一部）。ヒントはこの段の手前で止める（固有値の段など）


class Check(BaseModel):
    """検算（定義に戻る、別の方法で一致）の結果。"""

    method: str        # "A·A^{-1}=E" / "cofactor_expansion" / "substitute" / "Ax=λx" / "P^{-1}AP=D" など
    ok: bool
    detail: str = ""


class CalcResult(BaseModel):
    operation: Operation
    special_case: SpecialCase = "none"
    # 最終的な答え（文字列と LaTeX）。答えが無い（no_inverse など）ときも理由が分かる文字列を入れる
    answer: str = ""
    answer_latex: str = ""
    steps: list[Step] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    # 説明文の数値照合（M7）に使う「出てよい値」の集合（成分・中間値・答えを文字列で）
    allowed_values: list[str] = Field(default_factory=list)
    # 機械が使う構造化された答え（評価用）。例：{"det": "-1"}、{"inverse": [[...]]}、
    # {"eigenvalues": {"-1": 1, "3": 1}, "eigenvectors": {"-1": [["1","-2"]], ...}}
    structured: dict = Field(default_factory=dict)
    elapsed_ms: int = 0
