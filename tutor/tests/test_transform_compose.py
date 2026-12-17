"""行列で与えた 1 次変換が 2 つ続くとき（f のあと g）、両方の行列で計算する（2026-12-15 の実験問題 4）。

以前は transform に行列を 1 つしか渡せず、分解のモデルが g の行列 B だけを渡して P = B⁻¹Q と答えた（正しくは (BA)⁻¹Q）。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import calc_tools as T  # noqa: E402

A = [[1, 2], [1, 3]]  # 先に行う f
B = [[2, 0], [1, 1]]  # 続けて行う g


def run(**args):
    ch = {"tool": "transform", "args": args}
    return ch, T.run(ch)


class TestTransformCompose(unittest.TestCase):
    def test_preimage_of_composition_uses_both_matrices(self):
        _, t = run(sequence=[], matrix=[A, B], preimage=[-2, -3])
        self.assertTrue(t.ok)
        self.assertIn("(1, -1)", t.answer)  # (BA)⁻¹Q。B だけなら (-1, -2)
        labels = [s["label"] for s in t.steps]
        self.assertTrue(any("合成の表現行列" in x for x in labels), labels)

    def test_single_matrix_unchanged(self):
        _, t = run(sequence=[], matrix=B, preimage=[-2, -3])
        self.assertIn("(-1, -2)", t.answer)

    def test_composition_matrix_and_point(self):
        _, t = run(sequence=[], matrix=[A, B], point=[1, -1])
        self.assertIn("(-2, -3)", t.answer)
        self.assertIn("2 & 4", t.answer)  # BA = [[2,4],[2,5]]

    def test_describe_names_the_matrices(self):
        # 確かめ（plan_match）が「行列を 1 つ落とした計算」を見分けられるよう、使った行列を書く
        ch, t = run(sequence=[], matrix=B, preimage=[-2, -3])
        d = T.describe(ch, t)
        self.assertIn("[[2, 0], [1, 1]]", d)
        self.assertIn("だけ", d)
        ch, t = run(sequence=[], matrix=[A, B], preimage=[-2, -3])
        d = T.describe(ch, t)
        self.assertIn("[[1, 2], [1, 3]]", d)
        self.assertIn("合成", d)

    def test_numbers_check_accepts_nested_matrices(self):
        bad = T.numbers_from_question({"matrix": [A, B], "preimage": [-2, -3]}, "A=(1 2 / 1 3)、B=(2 0 / 1 1)、Q(-2,-3)")
        self.assertEqual(bad, [])


class TestTransformComposeInputs(unittest.TestCase):
    """複数の行列を渡した transform も、それぞれの行列が質問に書かれていれば通す。"""

    Q = ("行列 A = [[1, 2], [1, 3]] で表される 1 次変換 f で移し、続けて行列 B = [[2, 0], [1, 1]] で表される"
         " 1 次変換 g で移すと点 Q(-2, -3) になる点 P を求めよ。")

    def test_both_matrices_in_question_pass(self):
        from v2 import calc_inputs as CI
        self.assertEqual(CI.check("transform", {"matrix": [A, B], "preimage": [-2, -3]}, self.Q), [])

    def test_invented_matrix_rejected(self):
        from v2 import calc_inputs as CI
        bad = CI.check("transform", {"matrix": [A, [[2, 4], [2, 5]]], "preimage": [-2, -3]}, self.Q)
        self.assertIn("matrix_not_in_question:matrix[1]", bad)

    def test_single_matrix_still_checked(self):
        from v2 import calc_inputs as CI
        self.assertEqual(CI.check("transform", {"matrix": B, "preimage": [-2, -3]}, self.Q), [])
        self.assertTrue(CI.check("transform", {"matrix": [[2, 4], [2, 5]], "preimage": [-2, -3]}, self.Q))


class ProgramInverseAliasTests(unittest.TestCase):
    """計算プログラムで M.inverse() を M.inv() として読む（問題 4 の確認で計算プログラムが「attribute inverse」で落ちた）。"""

    def test_inverse_method_is_read_as_inv(self):
        from v2 import calc_program as C
        from tests.test_v2_calc_program import FakeLLM, prog
        q = "行列 A = [[1, 2], [1, 3]]、B = [[2, 0], [1, 1]] で表される 1 次変換を f, g とする。P を f で移し、続けて g で移すと Q(-2, -3)。P を求めよ。"
        p1 = prog(("A", "A", "Matrix([[1, 2], [1, 3]])"), ("B", "B", "Matrix([[2, 0], [1, 1]])"),
                  ("Q", "Q", "Matrix([-2, -3])"), ("P = (BA)^{-1}Q", "P", "(B*A).inverse()*Q"), quantity="点 P")
        p2 = prog(("A", "A", "Matrix([[1, 2], [1, 3]])"), ("B", "B", "Matrix([[2, 0], [1, 1]])"),
                  ("Q", "Q", "Matrix([-2, -3])"), ("P", "P", "A.inv()*B.inv()*Q"), quantity="点 P")
        t = C.solve_question(FakeLLM(p1, p2), q)
        self.assertTrue(t.ok, t.extra.get("why"))

    def test_other_dunder_attributes_are_still_refused(self):
        from v2 import calc_program as C
        self.assertNotIn("__class__", C.METHODS)


if __name__ == "__main__":
    unittest.main()
