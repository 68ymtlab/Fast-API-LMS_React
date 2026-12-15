"""2026-12-15 の 150 問の確かめ直しで見つかった誤りの直し。

- 双曲線：焦点と漸近線の傾きから式を出す道具が無く、モデルが組み立てた計算が a² と b² を取り違えた式を確かめた欄に出した
- 列ベクトル × 行ベクトル：括弧で書かれたベクトルを 1×3 と決めて「計算できません」と答えた
- 正方でない行列どうしの合成：道具が落ちて、合成の表現行列が回答に載らなかった
- 図：「平行四辺形」「平行に近い」で、外積の質問に連立方程式（解なし）の図が出た。回転・f(0)=0・空間の変換に合わない例の図が出た
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import sympy as sp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import calc_tools as CTL  # noqa: E402
from v2 import figplan as FP  # noqa: E402
from v2 import plan as PL  # noqa: E402


def run(tool, **args):
    return CTL.run({"tool": tool, "args": args})


class HyperbolaFromSlopeTests(unittest.TestCase):
    def test_foci_on_y_axis(self):
        r = run("conic_from_foci", kind="hyperbola", c=5, value=None, axis="y", slope="4/3")
        self.assertTrue(r.ok)
        self.assertIn("\\frac{x^2}{9} - \\frac{y^2}{16} = -1", r.answer)
        # 式そのものから確かめる：漸近線 y = ±(4/3)x、焦点 (0, ±5)
        x, y = sp.symbols("x y")
        curve = x ** 2 / 9 - y ** 2 / 16 + 1
        self.assertEqual(sp.simplify(curve.subs({x: 0, y: 4})), 0)              # 頂点 (0, 4)
        self.assertEqual(sp.Rational(16, 9), sp.Rational(4, 3) ** 2)            # 傾き² = b²/a²
        self.assertEqual(9 + 16, 5 ** 2)                                         # c² = a² + b²

    def test_foci_on_x_axis(self):
        r = run("conic_from_foci", kind="hyperbola", c="√13", axis="x", slope="3/2")
        self.assertTrue(r.ok)
        self.assertIn("\\frac{x^2}{4} - \\frac{y^2}{9} = 1", r.answer)

    def test_distance_difference_still_works(self):
        r = run("conic_from_foci", kind="hyperbola", c=5, value=6, axis="x")
        self.assertIn("\\frac{x^2}{9} - \\frac{y^2}{16} = 1", r.answer)

    def test_tool_description_mentions_the_slope(self):
        self.assertIn("slope", CTL.LISTED_TOOLS["conic_from_foci"][1])


class NonSquareCompositionTests(unittest.TestCase):
    A, B = [[1, 3], [0, -2], [2, 1]], [[2, 1, -1], [1, 0, 3]]  # A: ℝ²→ℝ³、B: ℝ³→ℝ²

    def test_composite_matrix(self):
        r = run("transform", sequence=[], matrix=[self.A, self.B])
        self.assertTrue(r.ok)
        self.assertIn("\\begin{pmatrix}0 & 3 \\\\ 7 & 6\\end{pmatrix}", r.answer)
        self.assertEqual(sp.Matrix(self.B) * sp.Matrix(self.A), sp.Matrix([[0, 3], [7, 6]]))

    def test_points_and_reverse_order(self):
        self.assertIn("(3, 13)", run("transform", sequence=[], matrix=[self.A, self.B], point=[1, 1]).answer)
        self.assertTrue(run("transform", sequence=[], matrix=[self.A, self.B], points=[[1, 0], [0, 1]]).ok)
        r = run("transform", sequence=[], matrix=[self.B, self.A])  # AB は 3 次
        self.assertIn(sp.latex(sp.Matrix(self.A) * sp.Matrix(self.B)).replace("\\left[", "").replace("\\right]", "")
                      .replace("matrix", "pmatrix").replace("\\\\", " \\\\ ").replace("  ", " "), r.answer.replace("  ", " "))

    def test_sizes_that_do_not_fit_still_fail(self):
        with self.assertRaises(Exception):
            run("transform", sequence=[], matrix=[self.A, self.A])

    def test_order_check_handles_non_square(self):
        self.assertTrue(PL._order_matters({"matrix": [self.A, self.B]}))


class VectorOrientationTests(unittest.TestCase):
    Q = "列ベクトル (−1,5,2) に行ベクトル (1 4) を右からかけると？"

    def test_cannot_compute_from_a_guessed_orientation_is_not_used(self):
        c = {"tool": "matrix_expr", "args": {"matrices": {"A": [[-1, 5, 2]], "B": [[1, 4]]}, "expr": "AB"}}
        self.assertTrue(any(b.startswith("vector_orientation_guessed") for b in CTL.check_inputs(c, self.Q)))
        plan = PL.execute({"calcs": [c]}, self.Q)
        self.assertEqual(plan["done"], [])
        self.assertIn("vector_orientation_guessed", plan["rejected"][0]["why"])

    def test_right_orientation_is_computed(self):
        c = {"tool": "matrix_expr", "args": {"matrices": {"A": [[-1], [5], [2]], "B": [[1, 4]]}, "expr": "AB"}}
        self.assertEqual(CTL.check_inputs(c, self.Q), [])
        self.assertIn("-1 & -4 \\\\ 5 & 20 \\\\ 2 & 8", CTL.run(c).answer)

    def test_cannot_compute_stands_when_the_question_writes_the_shapes(self):
        for q, mats, expr in (("A=[[1,2,3]] と B=[[1],[2]] の積 AB は？", {"A": [[1, 2, 3]], "B": [[1], [2]]}, "AB"),
                              ("A=[[1,2],[3,4]]、B=[[1,2,3],[4,5,6]] のとき BA は計算できる？",
                               {"A": [[1, 2], [3, 4]], "B": [[1, 2, 3], [4, 5, 6]]}, "BA")):
            c = {"tool": "matrix_expr", "args": {"matrices": mats, "expr": expr}}
            self.assertEqual(CTL.check_inputs(c, q), [], q)
            self.assertIn("計算できません", CTL.run(c).answer)


class FigureChoiceTests(unittest.TestCase):
    def template(self, q):
        p = FP.select(q, None)
        return None if p is None else (p["template"], (p.get("data") or {}).get("A"))

    def test_parallel_as_a_word_is_not_a_system_of_equations(self):
        for q in ("外積 a×b の大きさって a, b を2辺とする平行四辺形の面積だから、a と b が平行に近いほど外積は小さくなるってことだよね？",
                  "(1,0,2), (0,1,1), (1,1,0) が作る平行六面体の体積は？",
                  "2次曲線を平行移動するってどういうこと？"):
            self.assertIsNone(self.template(q), q)

    def test_parallel_lines_still_get_the_figure(self):
        for q in ("2本の直線が平行だと解はどうなるの？", "グラフが平行になるときって解なし？"):
            self.assertEqual((self.template(q) or [None])[0], "solve", q)

    def test_rotation_question_gets_the_rotation_example(self):
        t = self.template("原点のまわりの θ 回転って、線形性 (1)(2) をみたす線形写像で、その表現行列が R_θ ってことだよね？")
        self.assertEqual(t, ("linmap", [["0", "-1"], ["1", "0"]]))

    def test_f_of_zero_is_not_a_zero_determinant(self):
        t = self.template("線形写像なら f(0)=0 が必ず成り立つのはなんで？")
        self.assertEqual(t, ("linmap", [["2", "1"], ["1", "2"]]))

    def test_no_flat_example_for_transforms_in_space(self):
        for q in ("空間で x 軸のまわりに回転する1次変換ってどういうもの？行列はどうなるの？",
                  "線形写像と1次変換ってなにが違うの？ℝ³ から ℝ² への写像でも1次変換って呼んでいい？"):
            self.assertIsNone(self.template(q), q)


if __name__ == "__main__":
    unittest.main()
