"""calc.parse_text: LLM を使わない行列・操作の読み取りのテスト（ネットワーク不要）。"""
from __future__ import annotations

import os
os.environ.setdefault("TUTOR_ASK_REVEAL", "0")  # 計算の答えをすぐ出す前の流れを確かめる（答えの前の確認は専用のテスト）
import sys
import unittest
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc.parse_text import (  # noqa: E402
    detect_method_hint,
    detect_operation,
    normalize_entry,
    normalize_text,
    parse_equations,
    parse_matrices,
    parse_vectors,
    try_parse,
)

M3 = [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]


class NormalizeTests(unittest.TestCase):
    def test_fullwidth_and_minus_variants(self):
        self.assertEqual(normalize_text("１２３ −４ －５ ‐６"), "123 -4 -5 -6")
        self.assertEqual(normalize_text("ー2 と データー"), "-2 と データー")

    def test_entries(self):
        self.assertEqual(normalize_entry(r"-\frac{3}{4}"), "-3/4")
        self.assertEqual(normalize_entry(r"\dfrac{1}{2}"), "1/2")
        self.assertEqual(normalize_entry("+5"), "5")
        self.assertEqual(normalize_entry("２/４"), "2/4")   # 約分しない
        self.assertEqual(normalize_entry("0.50"), "0.50")   # 書かれたまま


class ParseMatricesTests(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(parse_matrices(text), expected, text)

    def test_slash_rows(self):
        self.check("1 2 3 / 2 5 3 / 1 0 8 の行列式", [M3])

    def test_semicolon_rows(self):
        self.check("1, 2, 3; 2, 5, 3; 1, 0, 8", [M3])

    def test_newline_rows(self):
        self.check("A =\n1 2 3\n2 5 3\n1 0 8\nの行列式", [M3])

    def test_python_list(self):
        self.check("[[1, -2], [3/4, 0.5]]", [[["1", "-2"], ["3/4", "0.5"]]])

    def test_matlab(self):
        self.check("A = [1 2; 3 4]", [[["1", "2"], ["3", "4"]]])

    def test_latex_pmatrix(self):
        self.check(r"A=\begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}", [[["1", "2"], ["3", "4"]]])

    def test_latex_bmatrix_trailing_rowsep(self):
        self.check(r"\begin{bmatrix} 1 & 0 \\ 0 & 1 \\ \end{bmatrix}", [[["1", "0"], ["0", "1"]]])

    def test_latex_vmatrix_frac(self):
        self.check(r"\begin{vmatrix} \frac{1}{2} & -\frac{3}{4} \\ 1 & 2 \end{vmatrix}",
                   [[["1/2", "-3/4"], ["1", "2"]]])

    def test_latex_array_augmented(self):
        self.check(r"\left(\begin{array}{cc|c} 1 & 1 & 3 \\ 1 & -1 & 1 \end{array}\right)",
                   [[["1", "1", "3"], ["1", "-1", "1"]]])

    def test_japanese_rows(self):
        self.check("1行目が 1, 2, 3、2行目が 2, 5, 3、3行目が 1, 0, 8 の行列", [M3])

    def test_japanese_rows_fullwidth(self):
        self.check("１行目は１　２　３、２行目は２　５　３、３行目は１　０　８", [M3])

    def test_japanese_dai_gyou(self):
        self.check("第1行: 1 2, 第2行: 3 4", [[["1", "2"], ["3", "4"]]])

    def test_fullwidth_and_choon_minus(self):
        self.check("ー２ ３ ／ ４ －５", [[["-2", "3"], ["4", "-5"]]])

    def test_unicode_minus(self):
        self.check("1 −2 / −3 4", [[["1", "-2"], ["-3", "4"]]])

    def test_fractions_and_decimals_in_rows(self):
        self.check("1/2 0.5 / -3/4 2", [[["1/2", "0.5"], ["-3/4", "2"]]])

    def test_two_matrices_in_order(self):
        got = parse_matrices("A = [[1,2],[3,4]], B = [[0,1],[1,0]]")
        self.assertEqual(got, [[["1", "2"], ["3", "4"]], [["0", "1"], ["1", "0"]]])

    def test_ragged_rows_are_rejected(self):
        self.check("1 2 3 / 4 5", [])

    def test_no_matrix(self):
        self.check("行列式とは何ですか？", [])

    def test_vectors(self):
        self.assertEqual(parse_vectors("(1, 2, 3) と (4, −5, 6)"), [["1", "2", "3"], ["4", "-5", "6"]])


class EquationTests(unittest.TestCase):
    def test_three_unknowns(self):
        A, b, vs = parse_equations("x + 2y − z = 3, 2x − y = 1, 3y + z = −2")
        self.assertEqual(A, [["1", "2", "-1"], ["2", "-1", "0"], ["0", "3", "1"]])
        self.assertEqual(b, ["3", "1", "-2"])
        self.assertEqual(vs, ["x", "y", "z"])

    def test_indexed_variables_and_newlines(self):
        A, b, vs = parse_equations("x1 + x2 = 3\n2x1 - x2 = 0")
        self.assertEqual(A, [["1", "1"], ["2", "-1"]])
        self.assertEqual(b, ["3", "0"])
        self.assertEqual(vs, ["x1", "x2"])

    def test_latex_cases_and_fraction(self):
        A, b, _ = parse_equations(r"\begin{cases} \frac{1}{2}x + y = 1 \\ x - y = \frac{3}{4} \end{cases}")
        self.assertEqual(A, [["1/2", "1"], ["1", "-1"]])
        self.assertEqual(b, ["1", "3/4"])

    def test_constant_on_left_is_not_parsed(self):
        self.assertIsNone(parse_equations("x + y - 3 = 0, x - y = 1"))

    def test_single_equation_is_not_a_system(self):
        self.assertIsNone(parse_equations("2x + 3y = 5"))


class DetectOperationTests(unittest.TestCase):
    CASES = [
        ("この行列の行列式を求めよ", "det"),
        ("det A を計算して", "det"),
        ("逆行列を教えて", "inverse"),
        ("A^{-1} を求めよ", "inverse"),
        ("固有値と固有ベクトルを求めよ", "eigen"),
        ("対角化せよ（固有値も）", "diagonalize"),
        ("階数を求めよ", "rank"),
        ("rank を答えて", "rank"),
        ("簡約化せよ", "rref"),
        ("連立方程式を解け", "solve"),
        ("掃き出し法で解け", "solve"),
        ("1次独立か調べよ", "independence"),
        ("線形従属かどうか", "independence"),
        ("転置行列を書け", "transpose"),
        ("積 AB を求めよ", "product"),
        ("A^5 を求めよ", "power"),
        ("Aのn乗", "power"),
        ("内積を求めよ", "inner"),
        ("外積を計算", "cross"),
        ("ベクトルの大きさ", "norm"),
        ("ジョルダン標準形を求めよ", "jordan"),
        ("特異値分解を求めよ", None),
    ]

    def test_keywords(self):
        for text, op in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(detect_operation(text), op)

    def test_method_hint(self):
        self.assertEqual(detect_method_hint("サラスの方法で"), "sarrus")
        self.assertEqual(detect_method_hint("余因子展開で"), "cofactor")
        self.assertEqual(detect_method_hint("掃き出し法で"), "row_reduction")
        self.assertEqual(detect_method_hint("三角行列にして求めて"), "triangular")
        self.assertEqual(detect_method_hint("基本変形で上三角にして"), "triangular")
        self.assertIsNone(detect_method_hint("求めよ"))


class TryParseTests(unittest.TestCase):
    def test_det_plain(self):
        p = try_parse("1 2 3 / 2 5 3 / 1 0 8 の行列式")
        self.assertEqual(p.operation, "det")
        self.assertEqual(p.matrices, {"A": M3})
        self.assertEqual(p.source_text_span, "1 2 3 / 2 5 3 / 1 0 8")

    def test_eigen_latex(self):
        p = try_parse(r"A=\begin{pmatrix} 2 & 1 \\ 1 & 2 \end{pmatrix} の固有値と固有ベクトルを求めよ")
        self.assertEqual((p.operation, p.matrices), ("eigen", {"A": [["2", "1"], ["1", "2"]]}))

    def test_rank_japanese_fullwidth(self):
        p = try_parse("１行目が １, ２, ３、２行目が ４, ５, ６、３行目が ７, ８, ９ の行列のランク")
        self.assertEqual(p.operation, "rank")
        self.assertEqual(p.matrices["A"][2], ["7", "8", "9"])

    def test_det_with_method_hint(self):
        p = try_parse("1 2\n3 4\nの行列式をサラスで")
        self.assertEqual((p.operation, p.method_hint), ("det", "sarrus"))

    def test_vmatrix_alone_means_det(self):
        p = try_parse(r"\begin{vmatrix} 1 & 2 \\ 3 & 4 \end{vmatrix} を計算")
        self.assertEqual(p.operation, "det")

    def test_solve_equations(self):
        p = try_parse("連立方程式 x + 2y − z = 3, 2x − y = 1, 3y + z = −2 を解け")
        self.assertEqual(p.operation, "solve")
        self.assertEqual(p.matrices["A"], [["1", "2", "-1"], ["2", "-1", "0"], ["0", "3", "1"]])
        self.assertEqual(p.vectors["b"], ["3", "1", "-2"])

    def test_solve_augmented(self):
        p = try_parse(r"\left(\begin{array}{cc|c} 1 & 1 & 3 \\ 1 & -1 & 1 \end{array}\right) を掃き出し法で解け")
        self.assertEqual(p.matrices, {"Ab": [["1", "1", "3"], ["1", "-1", "1"]]})
        self.assertEqual(p.method_hint, "row_reduction")

    def test_solve_matrix_without_augmented_marker_goes_to_llm(self):
        self.assertIsNone(try_parse("1 2 3 / 4 5 6 を解け"))

    def test_power(self):
        p = try_parse("A = 1 1 / 0 1 のとき A^5 を求めよ")
        self.assertEqual((p.operation, p.params), ("power", {"n": "5"}))

    def test_product_named(self):
        p = try_parse("A = [[1,2],[3,4]], B = [[0,1],[1,0]] の積 AB")
        self.assertEqual(list(p.matrices), ["A", "B"])

    def test_inner(self):
        p = try_parse("(1, 2, 3) と (4, 5, 6) の内積")
        self.assertEqual(p.vectors, {"a": ["1", "2", "3"], "b": ["4", "5", "6"]})

    def test_norm_column_vector(self):
        p = try_parse("(1,2,3)^T の大きさ")
        self.assertEqual((p.operation, p.vectors), ("norm", {"a": ["1", "2", "3"]}))

    def test_independence(self):
        p = try_parse("(1,0,1), (0,1,1), (1,1,0) は1次独立か")
        self.assertEqual(p.matrices, {"vectors": [["1", "0", "1"], ["0", "1", "1"], ["1", "1", "0"]]})

    def test_ignores_problem_number_and_size(self):
        p = try_parse("問1 2×2行列 1 2 / 3 4 の行列式")
        self.assertEqual(p.matrices, {"A": [["1", "2"], ["3", "4"]]})

    def test_ambiguous_cases_return_none(self):
        for text in [
            "特異値分解を求めよ 1 1 / 0 1",                 # 対応していない操作
            "1 2 / 3 4 の行列式と逆行列と固有値",            # 操作が2つ以上
            "(1,2),(3,4) の行列式",                         # 行か列か決まらない
            "1 2 / 3 4 と 5 6 / 7 8 の行列式",              # 行列が2つ
            "1 2 / 3 4 の行列式。ただし 5 も足す",           # 行列の外に数
            "A = [[a, b], [c, d]] の行列式",                # 文字
            "連立方程式 x + y - 3 = 0, x - y = 1 を解け",    # 移項が要る
            "",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(try_parse(text))


if __name__ == "__main__":
    unittest.main()
