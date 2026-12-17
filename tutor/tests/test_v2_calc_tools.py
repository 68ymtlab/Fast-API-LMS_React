"""行列の計算エンジンが扱わない計算（calc_tools）：値・検算・振り分け。期待値は教科書全体 116 問の正解。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import calc_tools as T  # noqa: E402


def run(tool, **args):
    r = T.run({"tool": tool, "args": args})
    assert r.ok, (tool, args)
    return r


class ValueTests(unittest.TestCase):
    def test_vectors(self):
        self.assertIn("\\begin{pmatrix}1 \\\\ -14 \\\\ 12\\end{pmatrix}", run("vector_expr", vectors={"a": [2, -1, 3], "b": [1, 4, -2]}, expr="2a-3b").answer)
        self.assertIn("2 \\sqrt{3}", run("vector_expr", vectors={"a": [1, 2, 2], "b": [3, 0, 4]}, expr="b-a", norm=True).answer)
        self.assertIn("60^\\circ", run("angle", a=[1, 0, 1], b=[0, 1, 1]).answer)

    def test_planes_and_lines(self):
        self.assertIn("2x + y - z = -3", run("plane_point_normal", point=[1, -2, 3], normal=[2, 1, -1]).answer)
        self.assertIn("x + y + z = 1", run("plane_three_points", p1=[1, 0, 0], p2=[0, 1, 0], p3=[0, 0, 1]).answer)
        self.assertIn("(3, -1, 5)", run("line_plane_intersection", point=[1, 0, 2], direction=[2, -1, 3], plane=[1, 1, 1, 7]).answer)
        self.assertIn("平行", run("line_plane_intersection", point=[0, 0, 0], direction=[1, -1, 0], plane=[1, 1, 1, 7]).answer)

    def test_transforms_keep_the_order(self):
        # 90° 回転してから x 軸に関して対称移動：S R = [[0, −1], [−1, 0]]（逆順の R S = [[0, 1], [1, 0]] は誤り）
        r = run("transform", sequence=["rot:90", "refl_x"])
        self.assertIn("\\begin{pmatrix}0 & -1 \\\\ -1 & 0\\end{pmatrix}", r.answer)
        self.assertIn("(1, 2, -3)", run("transform", sequence=["refl_xy"], point=[1, 2, 3]).answer)
        self.assertIn("(0, -5)", run("transform", sequence=[], matrix=[[2, 1], [1, 3]], point=[1, -2]).answer)

    def test_cofactor_complex_subspace(self):
        self.assertIn("\\tilde{a}_{12} = 2", run("cofactor", A=[[1, 2, 3], [4, 5, 6], [7, 8, 10]], i=1, j=2).answer)
        self.assertIn("= - 8 i", run("complex_calc", expr="(1+i)^6").answer)
        self.assertIn("5 + i", run("complex_calc", expr="(2+3i)(1-i)").answer)
        r = run("subspace_basis", equations=[[1, -1, 2]], n=3)
        self.assertIn("次元は 2", r.answer)

    def test_conics(self):
        r = run("conic", x2=1, xy=0, y2=4, x=-2, y=8, c=1)
        self.assertTrue(r.answer.startswith("楕円"))
        self.assertIn("(y + 1)^2", r.answer)
        self.assertTrue(run("conic", x2=1, y2=-4, c=-4).answer.startswith("双曲線"))
        self.assertIn("X^2 + 6Y^2 = 6", run("conic", x2=5, xy=4, y2=2, c=-6).answer)
        self.assertIn("\\frac{x^2}{25} + \\frac{y^2}{16} = 1", run("conic_from_foci", kind="ellipse", c=3, value=10).answer)
        self.assertIn("y^2 = 8x", run("conic_from_foci", kind="parabola", c=2).answer)

    def test_steps_and_check_in_text(self):
        t = run("angle", a=[1, 0, 1], b=[0, 1, 1]).text()
        self.assertIn("<!-- steps -->", t)
        self.assertIn("（検算：", t)


class HeldOutToolTests(unittest.TestCase):
    """新しい 60 問で答えられなかった計算。"""

    def test_kernel_image(self):
        r = run("kernel_image", A=[[1, 2, 3], [2, 4, 6]])
        self.assertIn("\\dim \\mathrm{Ker}\\, f = 2", r.answer)
        self.assertIn("\\dim \\mathrm{Im}\\, f = 1", r.answer)

    def test_unit_vector_and_parameters(self):
        self.assertIn("\\frac{3}{5}", run("unit_vector", a=[3, -4]).answer)
        self.assertIn("k = 6", run("solve_param", condition="dependent", vectors=[[1, 2], [3, "k"]], param="k").answer)
        self.assertIn("k = 3", run("solve_param", condition="dependent", vectors=[[1, 2, 1], [2, "k", 1], [0, 1, 1]], param="k").answer)
        self.assertIn("t = \\frac{2}{3}", run("solve_param", condition="perpendicular", vectors=[[2, -1, 3], [1, 4, "t"]], param="t").answer)


class MethodTests(unittest.TestCase):
    def test_requested_methods(self):
        from calc.engine import compute
        from calc.schema import ExtractedProblem as E
        r = compute(E(operation="solve", matrices={"A": [["2", "3"], ["1", "-1"]]}, vectors={"b": ["1", "3"]}, method_hint="cramer"))
        self.assertEqual((r.structured["method"], r.answer), ("cramer", "x = 2, y = −1"))
        r = compute(E(operation="solve", matrices={"A": [["3", "1"], ["5", "2"]]}, vectors={"b": ["5", "8"]}, method_hint="inverse_method"))
        self.assertEqual((r.structured["method"], r.answer), ("inverse_method", "x = 2, y = −1"))
        r = compute(E(operation="inverse", matrices={"A": [["1", "3", "-2"], ["2", "1", "1"], ["1", "0", "2"]]}, method_hint="cofactor"))
        self.assertEqual(r.structured["method"], "cofactor")
        self.assertTrue(all(c.ok for c in r.checks))

    def test_method_words(self):
        from calc.parse_text import detect_method_hint
        self.assertEqual(detect_method_hint("クラメルの公式で解いて"), "cramer")
        self.assertEqual(detect_method_hint("逆行列を使って解いて"), "inverse_method")


class RouteTests(unittest.TestCase):
    def test_routes(self):
        from v2.router import rule_route
        self.assertEqual(rule_route("[[1,2,3],[4,5,6]] に [[1,0],[2,1],[0,3]] を右からかけると？")["operations"], ["product"])
        self.assertIsNone(rule_route("対角化したあと答えが合ってるか確かめたい。P⁻¹ を毎回計算しないとだめ？"))
        self.assertEqual(rule_route("[[1,2],[3,4]] の逆行列を計算して")["operations"], ["inverse"])


class ComplexAndCofactorTests(unittest.TestCase):
    def test_complex_parsing_and_polar(self):
        self.assertIn("2 \\sqrt{2}\\left(\\cos \\frac{5 \\pi}{12}", run("complex_calc", expr="(1+i)(√3+i)", polar=True).answer)
        self.assertIn("2 \\sqrt{3} + i", run("complex_calc", expr="2√3+i").answer)

    def test_complex_question_is_not_a_matrix_product(self):
        from v2.router import rule_route
        self.assertIsNone(rule_route("z=1+i, w=√3+i の積 zw を極形式で求めて"))

    def test_cofactor_expansion_uses_line_with_most_zeros(self):
        from calc.engine import compute
        from calc.schema import ExtractedProblem as E
        r = compute(E(operation="det", matrices={"A": [["1", "0", "2"], ["3", "5", "1"], ["2", "0", "4"]]}, method_hint="cofactor"))
        self.assertTrue(r.steps[0].label.startswith("2列目で余因子展開する（0 が 2 個"))
        self.assertEqual(r.answer, "|A| = 0")


class HeldOut2Tests(unittest.TestCase):
    """新しい 60 問（2 回目）で答えなかった問題。"""

    def test_digits_that_are_not_entries(self):
        from calc.extract_check import validate_extraction
        from calc.schema import ExtractedProblem as E
        A = [["2", "0", "0", "0"], ["1", "3", "0", "0"], ["4", "5", "1", "0"], ["7", "8", "9", "2"]]
        q = "定理3.1 みたいに右上が全部0のブロックの行列式ってどう計算するの？[[2,0,0,0],[1,3,0,0],[4,5,1,0],[7,8,9,2]] とか"
        self.assertFalse(validate_extraction(E(operation="det", matrices={"A": A}), q).needs_confirmation)
        B = [["3", "0", "2"], ["1", "0", "4"], ["5", "6", "7"]]
        q2 = "[[3,0,2],[1,0,4],[5,6,7]] の行列式、0が多い列で余因子展開して"
        self.assertFalse(validate_extraction(E(operation="det", matrices={"A": B}), q2).needs_confirmation)

    def test_matrix_times_vector_is_valid(self):
        from calc.extract_check import validate_extraction
        from calc.schema import ExtractedProblem as E
        p = E(operation="product", matrices={"A": [["1", "2", "0"], ["0", "1", "3"]]}, vectors={"b": ["2", "-1", "1"]})
        self.assertTrue(validate_extraction(p, "[[1,2,0],[0,1,3]] に列ベクトル (2,−1,1) をかけると？").ok)

    def test_unit_vector_is_not_just_a_norm(self):
        from v2.router import rule_route
        self.assertIsNone(rule_route("a=(2,−2,1) と同じ向きで大きさ1のベクトルってどうなる？"))


class HeldOut2ToolTests(unittest.TestCase):
    def test_new_tools(self):
        self.assertIn("|\\boldsymbol{a}+2\\boldsymbol{b}| = \\sqrt{21}", run("norm_from_angle", norm_a=1, norm_b=2, angle_deg=60, expr="a+2b").answer)
        self.assertIn("\\frac{x - 1}{2} = \\frac{y}{-1} = \\frac{z - 3}{1}", run("line_symmetric", point=[1, 0, 3], direction=[2, -1, 1]).answer)
        self.assertIn("拡大係数行列", run("system_matrix_form", coefficients=[[1, 2], [3, -1]], rhs=[5, 1]).answer)
        self.assertIn("1 次独立", run("cross_independence", a=[1, 2, 0], b=[0, 1, 1]).answer)


class HeldOut2bTests(unittest.TestCase):
    def test_routes_and_span(self):
        from v2.router import rule_route
        self.assertEqual(rule_route("x+y+z=6, 2x−y+z=3, x+2y−z=2 で、クラメルの公式で z だけ出して")["operations"], ["solve"])
        self.assertIsNone(rule_route("z=1+i, w=√3+i の積 zw を極形式で求めて"))
        self.assertTrue(T.looks_like("⟨(1,2,1), (2,4,2), (0,1,1)⟩ の基底と次元ってどうやって出すの？"))
        self.assertFalse(T.looks_like("3点を通る平面の方程式ってどうやって求めるの？"))
        self.assertIn("次元は 2", run("span_basis", vectors=[[1, 2, 1], [2, 4, 2], [0, 1, 1]]).answer)


class HeldOut3Tests(unittest.TestCase):
    """3 つ目の 60 問で答えなかった・取り違えた計算。"""

    def test_tools(self):
        self.assertIn("(3, -2)", run("transform", sequence=[], matrix=[[2, 1], [1, 1]], preimage=[4, 1]).answer)
        self.assertIn("\\begin{pmatrix}2 & -3 & 1 \\\\ -8 & 6 & 5\\end{pmatrix}",
                      run("matrix_expr", matrices={"A": [[1, 0, 2], [-1, 3, 1]], "B": [[0, 1, 1], [2, 0, -1]]}, expr="2A-3B").answer)
        self.assertIn("\\begin{pmatrix}2 & -1 \\\\ 1 & 3\\end{pmatrix}", run("matrix_from_images", images=[[2, 1], [-1, 3]]).answer)
        self.assertIn("= 5", run("triple_product", a=[1, 0, 1], b=[2, 1, 0], c=[0, 1, 3]).answer)

    def test_extra_numbers_in_question_do_not_force_confirmation(self):
        from calc.extract_check import validate_extraction
        from calc.schema import ExtractedProblem as E
        p = E(operation="inner", vectors={"a": ["1", "2"], "b": ["-3", "1"]})
        self.assertFalse(validate_extraction(p, "a=(1,2), b=(−3,1) で内積を出したら −1 になった。負ってどういうこと？").needs_confirmation)


class HeldOut4Tests(unittest.TestCase):
    """4 つ目の 60 問：質問の数に当てはめない・文字の条件・行列の積の式。"""

    def test_matrix_products_and_powers(self):
        self.assertIn("\\begin{pmatrix}4 & -2 \\\\ -4 & -4\\end{pmatrix}",
                      run("matrix_expr", matrices={"A": [[1, 2], [0, -1]], "B": [[3, 1], [2, 1]]}, expr="AB-BA").answer)
        self.assertIn("\\begin{pmatrix}7 & 2 \\\\ 3 & 6\\end{pmatrix}", run("matrix_expr", matrices={"A": [[1, 2], [3, 0]]}, expr="A^2").answer)
        both = run("matrix_expr", matrices={"R": [[1, 2, 3]], "C": [[4], [5], [6]]}, expr="RC, CR").answer
        self.assertIn("\\begin{pmatrix}32\\end{pmatrix}", both)
        self.assertIn("4 & 8 & 12", both)

    def test_parameter_conditions(self):
        self.assertIn("k = -2", run("solve_param", condition="dependent", vectors=[[1, 2, -1], [2, 4, "k"]], param="k").answer)
        self.assertIn("a = -3,\\ 2", run("solve_param", condition="dependent", vectors=[["a+1", 2], [3, "a"]], param="a").answer)

    def test_problem_calc_block(self):
        b = T.block(run("unit_vector", a=[3, -4]))
        self.assertTrue(b.startswith("**この問題の計算**（数はシステムが計算）"))
        self.assertIn("（検算：", b)
        self.assertTrue(T.has_data("a=(4,−1) だと −a はどうなる？"))
        self.assertTrue(T.has_data("z=1+2i のとき z²−2z+5 は？"))
        self.assertFalse(T.has_data("逆ベクトルってなに？"))


class GeneralExprTests(unittest.TestCase):
    def test_vector_expressions(self):
        self.assertIn("\\frac{5}{2} \\\\ \\frac{1}{2} \\\\ - \\frac{5}{2}", run("vector_expr", vectors={"a": [1, -1, 2], "b": [2, 0, -1]}, expr="(3b-a)/2").answer)
        self.assertIn("\\begin{pmatrix}2 \\\\ 5\\end{pmatrix}", run("vector_expr", vectors={"A": [1, 2], "B": [4, 3], "C": [5, 6]}, expr="A + (C - B)").answer)

    def test_polar_with_degrees(self):
        self.assertIn("\\sqrt{3} + i", run("complex_calc", expr="4(cos70°+i sin70°)/(2(cos40°+i sin40°))").answer)

    def test_mixed_question_picker_prompt(self):
        self.assertIn("意味や理由を聞く質問でも", T.SYSTEM_PART)
        self.assertNotIn("意味や理由を聞く質問でも", T.SYSTEM)


class PickGuardTests(unittest.TestCase):
    def test_looks_like(self):
        self.assertTrue(T.looks_like("a=(1,0,1), b=(0,1,1) のなす角は？"))
        self.assertTrue(T.looks_like("(1+i)⁶ を計算して"))
        self.assertFalse(T.looks_like("3点を通る平面の方程式ってどうやって求めるの？"))
        self.assertFalse(T.looks_like("なんで (AB)⁻¹ は B⁻¹A⁻¹ なの？"))

    def test_numbers_must_come_from_the_question(self):
        q = "a=(1,2,2), b=(3,0,4) のとき |b−a| はいくつ？"
        self.assertEqual(T.numbers_from_question({"vectors": {"a": [1, 2, 2], "b": [3, 0, 4]}, "expr": "b-a"}, q), [])
        self.assertEqual(T.numbers_from_question({"vectors": {"a": [1, 2, 2], "b": [3, 0, 7]}, "expr": "b-a"}, q), ["7"])
        self.assertEqual(T.numbers_from_question({"expr": "(1+i)^6"}, "(1+i)⁶ を計算して"), [])  # 上付きの数字も質問の数



class CannotComputeTests(unittest.TestCase):
    """LMS の確認：2×3 と 2×2 の積に英語のエラー文と「（または逆行列が無い）」、計算していないのに検算の行が出た。
    複素数の固有ベクトルの手順の行列に、虚数単位が大文字の I で出た。"""

    def test_size_mismatch_in_japanese(self):
        t = T.matrix_expr({"A": [[1, 2, 3], [4, 5, 6]], "B": [[1, 2], [3, 4]]}, "AB")
        self.assertIn("A は 2×3、B は 2×2", t.answer)
        self.assertIn("A の列は 3、B の行は 2", t.answer)
        self.assertNotIn("逆行列", t.answer)
        self.assertNotIn("mismatch", str(t.steps))
        self.assertEqual(t.check, "")

    def test_singular_inverse(self):
        t = T.matrix_expr({"A": [[1, 2], [2, 4]]}, "A^(-1)")
        self.assertIn("逆行列が無い（行列式が 0）", t.answer)
        self.assertNotIn("大きさ", t.answer)

    def test_imaginary_unit_is_lowercase(self):
        from v2 import generate as G

        self.assertEqual(G.latex_entry("-I"), "- i")
        self.assertEqual(G.latex_entry("x"), "x")

if __name__ == "__main__":
    unittest.main()
