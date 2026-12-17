"""E1：計算の欄の誤りを 0 にする。モデルに書き写し・暗算をさせず、行列はコードが作る。
例は 6 つ目の 120 問と考える量の測定で計算の欄が誤った質問（h065, h071, h079, h087, h102, h113, h114, h116, h119, h028）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import sympy as sp  # noqa: E402

from v2 import calc_inputs as CI  # noqa: E402
from v2 import calc_tools as CTL  # noqa: E402
from v2 import plan as PL  # noqa: E402

Q065 = "(i,j) 余因子と、ただ i 行と j 列を除いた行列式って何が違うの？[[4,−1,2],[0,3,1],[5,2,−2]] の (3,2) だとそれぞれいくつ？"
Q071 = "ax+y=1, x+ay=2 をクラメルの公式で解くとき、どう進めればいい？a がいくつのときは使えない？"
Q079 = "(3,1,0), (1,−2,1), (5,−3,2) が1次従属なのはわかった。関係式 c1a1+c2a2+c3a3=0 の c はどうやって出せばいい？"
Q087 = "(1,−1) が [[a,1],[2,3]] の固有ベクトルになるように a を決めたい。どう考えればいい？"
Q102 = "f(x,y,z)=(x+y, y−z) が線形写像かどうか、定義の2つの条件でどう確かめればいい？表現行列も知りたい"
Q113 = "|Ã|/|A| って、変形したあとの式で何の役をしてるの？x²+y²−2x+4y−4=0 だと値はいくつ？"
Q114 = "5x²+4xy+2y²=6 がどんな曲線か、A=[[a,b],[b,c]] の対角化で調べる手順を教えて"
Q116 = "[[1,−√3],[√3,1]] の固有値を出して、それを極形式で書いて"


def run(tool, **args):
    r = CTL.run({"tool": tool, "args": args})
    assert r.ok, (tool, args)
    return r


def M(rows):
    return CTL._ml(sp.Matrix(rows))


class TransposeNotationTests(unittest.TestCase):
    def test_left_t_is_the_transpose_of_the_next_symbol(self):
        self.assertEqual(CI.normalize_transpose("A ᵗA を計算して"), "A Aᵀ を計算して")
        self.assertEqual(CI.normalize_transpose("${}^t\\!A A$"), "$Aᵀ A$")
        self.assertEqual(CI.normalize_transpose("(x y 1) Ã ᵗ(x y 1)"), "(x y 1) Ã (x y 1)ᵀ")
        self.assertEqual(CI.normalize_transpose("e^t と A^2"), "e^t と A^2")  # 前に文字がある ^t は変えない

    def test_matrix_expr_reads_every_transpose_spelling(self):
        A = {"A": [[0, 2, -1], [3, 1, 5]]}
        want = M([[5, -3], [-3, 35]])
        for e in ["A ᵗA", "A Aᵀ", "AA^T", "A*transpose(A)", "A {}^tA"]:
            self.assertIn(want, run("matrix_expr", matrices=A, expr=e).answer, e)
        self.assertIn(M([[9, 3, 15], [3, 5, 3], [15, 3, 26]]), run("matrix_expr", matrices=A, expr="ᵗA A").answer)
        self.assertIn("{}^{t}\\!A", run("matrix_expr", matrices=A, expr="A ᵗA").answer)  # 表示は教科書の左肩の t

    def test_inverse_and_lowercase_names(self):
        self.assertIn(M([[sp.Rational(1, 4), 0], [0, sp.Rational(1, 9)]]),
                      run("matrix_expr", matrices={"A": [[2, 0], [0, 3]]}, expr="(A^2)^(-1)").answer)
        self.assertIn("13", run("matrix_expr", matrices={"a": [[2, 5]], "b": [[-1, 3]]}, expr="a bᵀ").answer)


class InputCheckTests(unittest.TestCase):
    def test_submatrix_built_by_the_model_is_rejected(self):
        self.assertTrue(CI.check("matrix_op", {"operation": "det", "A": [[4, -1], [0, 3]]}, Q065))
        self.assertEqual(CI.check("cofactor", {"A": [[4, -1, 2], [0, 3, 1], [5, 2, -2]], "i": 3, "j": 2}, Q065), [])

    def test_coefficient_matrix_must_come_from_the_equations(self):
        self.assertTrue(CI.check("matrix_op", {"operation": "solve", "A": [[1, 1], [1, "a"]], "b": [1, 2]}, Q071))
        self.assertEqual(CI.check("linear_system", {"equations": ["ax+y=1", "x + a y = 2"]}, Q071), [])
        self.assertTrue(CI.check("linear_system", {"equations": ["x+y=1", "x+ay=2"]}, Q071))  # ax+y=1 の一部ではない

    def test_vectors_as_rows_images_and_conic_matrix_are_rejected(self):
        self.assertTrue(CI.check("matrix_op", {"operation": "solve", "A": [[3, 1, 0], [1, -2, 1], [5, -3, 2]], "b": [0, 0, 0]}, Q079))
        self.assertEqual(CI.check("linear_relation", {"vectors": [[3, 1, 0], [1, -2, 1], [5, -3, 2]]}, Q079), [])
        self.assertTrue(CI.check("matrix_from_images", {"images": [[1, 0], [1, 1], [0, -1]]}, Q102))
        self.assertEqual(CI.check("linear_map", {"formula": "f(x,y,z)=(x+y,y-z)"}, Q102), [])
        self.assertTrue(CI.check("linear_map", {"formula": "f(x,y,z)=(x+y,y+z)"}, Q102))
        self.assertTrue(CI.check("matrix_op", {"operation": "diagonalize", "A": [[5, 2], [2, 1]]}, Q114))
        self.assertEqual(CI.check("conic_equation", {"equation": "5x^2 + 4xy + 2y^2 = 6"}, Q114), [])

    def test_decimals_for_roots_are_rejected(self):
        bad = CI.check("matrix_op", {"operation": "eigen", "A": [[1, -1.7320508075688772], [1.7320508075688772, 1]]}, Q116)
        self.assertTrue(any(b.startswith("inexact") for b in bad))
        self.assertEqual(CI.check("matrix_op", {"operation": "eigen", "A": [[1, "-√3"], ["√3", 1]]}, Q116), [])
        self.assertEqual(CI.check("line_point", {"point": [0.5, 1], "direction": [1, 1], "t": 2}, "点 (0.5, 1) を通る直線"), [])

    def test_complex_numbers_must_be_written_in_the_question(self):
        self.assertTrue(CI.check("complex_calc", {"expr": "1+√3i", "polar": True}, Q116))  # 自分で求めた固有値
        q = "z=4−3i だと z+z̄ と z−z̄ はそれぞれいくつ？"
        self.assertTrue(CI.check("complex_calc", {"expr": "(4-3i)+(4+3i)"}, q))  # 自分で求めた共役
        self.assertEqual(CI.check("complex_calc", {"expr": "(4-3i)+conj(4-3i)"}, q), [])
        self.assertIn("= 8", run("complex_calc", expr="(4-3i)+conj(4-3i)").answer)
        with self.assertRaises(ValueError):  # 度かラジアンか決まらない角
            CTL.run({"tool": "complex_calc", "args": {"expr": "2(cos 30 + i sin 30)"}})

    def test_plane_and_subspace_from_equation_strings(self):
        r = run("line_plane_intersection", point=[1, 0, 2], direction=[1, 1, 1], plane="x+y+z+1=0")
        self.assertIn("\\frac{1}{3}", r.answer)
        self.assertIn("次元は 2", run("subspace_basis", equations=["x-y+2z=0"], n=3).answer)

    def test_literal_forms(self):
        q = "掃き出したら (1 0 2 | 3), (0 1 −1 | 1), (0 0 0 | 0) になった。解は？"
        self.assertEqual(CI.check("matrix_op", {"operation": "solve", "A": [[1, 0, 2], [0, 1, -1]], "b": [3, 1]}, q), [])
        q = "横1列の行列（1 2 3）と縦1列の (4,5,6) をかけると？"
        self.assertEqual(CI.check("matrix_expr", {"matrices": {"A": [[1, 2, 3]], "B": [[4], [5], [6]]}, "expr": "AB"}, q), [])
        self.assertEqual(CI.check("eigen_param", {"matrix": [["a", 1], [2, 3]], "vector": [1, -1], "param": "a"}, Q087), [])
        self.assertEqual(CI.check("matrix_expr", {"matrices": {"A": [[1, 2], [3, 4]], "E": [[1, 0], [0, 1]]}, "expr": "A-E"},
                                  "A=[[1,2],[3,4]] の A−E は？"), [])

    def test_pick_drops_derived_inputs(self):
        class LLM:
            def json(self, *a, **k):
                return {"tool": "transform", "args": {"sequence": [], "matrix": [[1, 1], [1, 2]], "point": [1, 0]}}

        self.assertIsNone(CTL.pick(LLM(), "[[1,2],[3,4]] で (1,0) はどこに移る？"))


class NewToolTests(unittest.TestCase):
    def test_minor_and_cofactor_from_the_full_matrix(self):
        r = run("minor", A=[[4, -1, 2], [0, 3, 1], [5, 2, -2]], i=3, j=2)
        self.assertIn("|M_{32}| = 4", r.answer)
        self.assertIn("\\tilde{a}_{32} = -4", r.answer)
        self.assertIn(M([[4, 2], [0, 1]]), r.steps[0]["after_latex"])
        self.assertNotIn("|A| = 12", CTL.block(r))
        r4 = run("cofactor", A=[[1, 2, 3, 4], [0, 1, 2, 3], [1, 0, 1, 2], [2, 1, 0, 1]], i=1, j=1)
        self.assertIn("\\tilde{a}_{11} = 2", r4.answer)
        self.assertTrue(any("|M₁₁|" in " ".join(s["ops"]) for s in r4.steps))  # エンジンの手順も小行列の名前で

    def test_linear_system_cramer_with_a_letter(self):
        r = run("linear_system", equations=["ax+y=1", "x+ay=2"], operation="solve", method="cramer")
        self.assertIn("(a − 2)/(a² − 1)", r.answer)
        self.assertIn("a \\neq -1,\\ 1", r.answer)
        self.assertIn(M([["a", 1], [1, "a"]]).replace(" ", ""), r.steps[0]["after_latex"].replace(" ", ""))
        self.assertTrue(any("(a − 2) / (a² − 1)" in o for s in r.steps for o in s["ops"]))  # 分子に括弧
        z = run("linear_system", equations=["ax+y=1", "x+ay=2"], operation="det_zero")
        self.assertIn("a = -1,\\ 1", z.answer)
        n = run("linear_system", equations=["x-y+2z=5", "2x+y-z=1", "x+3y+z=10"], operation="solve", method="cramer")
        self.assertIn("x = 1, y = 2, z = 3", n.answer)

    def test_linear_map(self):
        r = run("linear_map", formula="f(x,y,z)=(x+y, y−z)")
        self.assertIn(M([[1, 1, 0], [0, 1, -1]]), r.answer)
        self.assertIn("f(e2) = (1, 1)", " ".join(o for s in r.steps for o in s["ops"]))
        self.assertIn("ではありません", run("linear_map", formula="f(x,y)=(x+1, y)").answer)
        self.assertIn("ではありません", run("linear_map", formula="f(x,y)=(xy, y)").answer)
        p = run("linear_map", formula="g(x, y) = (2x - y, x)", point=[3, 1])
        self.assertIn(CTL._vl([5, 3]), p.answer)

    def test_conic_matrix_names_the_3x3_matrix(self):
        r = run("conic_equation", equation="x²+y²−2x+4y−4=0", what="matrix")
        self.assertIn("|\\tilde{A}| = -9", r.answer)
        self.assertIn("|A| = 1", r.answer)
        self.assertTrue(any("|Ã|" in o for s in r.steps for o in s["ops"]))

    def test_conic_diagonalize(self):
        r = run("conic_equation", equation="5x²+4xy+2y²=6", what="diagonalize")
        self.assertIn("楕円", r.answer)
        self.assertIn("\\frac{X^2}{6} + Y^2 = 1", r.answer)
        self.assertIn(M([[5, 2], [2, 2]]), r.steps[0]["after_latex"])
        c = run("conic_equation", equation="x^2 + 4y^2 - 2x + 8y + 1 = 0")
        self.assertIn("楕円", c.answer)

    def test_eigen_param(self):
        r = run("eigen_param", matrix=[["a", 1], [2, 3]], param="a", vector=[1, -1])
        self.assertIn("a = 2", r.answer)
        self.assertIn("\\lambda = 1", r.answer)
        v = run("eigen_param", matrix=[[2, "k"], [1, 3]], param="k", value=1)
        self.assertIn("k = 2", v.answer)

    def test_linear_relation_and_combination(self):
        r = run("linear_relation", vectors=[[3, 1, 0], [1, -2, 1], [5, -3, 2]])
        self.assertIn("\\boldsymbol{a}_{1} + 2\\boldsymbol{a}_{2} - \\boldsymbol{a}_{3} = \\boldsymbol{0}", r.answer)
        self.assertIn("1 次独立", run("linear_relation", vectors=[[1, 0], [0, 1]]).answer)
        c = run("linear_combination", vectors=[[1, -1, 0], [0, 2, 1], [1, 0, 3]], target=[3, 1, 7])
        self.assertIn("(3, 1, 7) = \\boldsymbol{a}_{1} + \\boldsymbol{a}_{2} + 2\\boldsymbol{a}_{3}", c.answer)

    def test_eigenspace_and_det_zero_with_two_letters(self):
        r = run("eigenspace", A=[[3, -1, 1], [-1, 3, -1], [1, -1, 3]], value=2)
        self.assertIn("次元は 2", r.answer)
        self.assertIn("平面", r.answer)
        self.assertIn(M([[1, -1, 1], [-1, 1, -1], [1, -1, 1]]), r.steps[0]["after_latex"])
        self.assertIn("次元は 2", run("eigenspace", A=[[3, 0, 0], [0, 3, 0], [0, 0, 1]], value=3).answer)
        z = run("linear_system", equations=["x+y+z=1", "x+2y+3z=2", "2x+3y+az=b"], operation="det_zero")
        self.assertIn("a = 4", z.answer)
        self.assertIn("b = 3 なら", z.answer)
        self.assertNotIn("なりません", z.answer)
        self.assertTrue(PL.conflict("固有値 3 の固有空間", {"tool": "kernel_image", "args": {}}))

    def test_reflection_about_a_line(self):
        want = M([[sp.Rational(-3, 5), sp.Rational(4, 5)], [sp.Rational(4, 5), sp.Rational(3, 5)]])
        self.assertIn(want, run("line_reflection", line="y=2x", via="diagonalize").answer)
        self.assertIn(want, run("line_reflection", line="2x - y = 0").answer)
        proj = run("line_reflection", line="y = 2x", kind="projection")
        self.assertIn(M([[sp.Rational(1, 5), sp.Rational(2, 5)], [sp.Rational(2, 5), sp.Rational(4, 5)]]), proj.answer)


class AngleUnitTests(unittest.TestCase):
    def test_radian_expressions_are_not_read_as_degrees(self):
        r = run("transform", sequence=["rot:-atan(2)", "refl_x", "rot:atan(2)"])
        self.assertIn(M([[sp.Rational(-3, 5), sp.Rational(4, 5)], [sp.Rational(4, 5), sp.Rational(3, 5)]]), r.answer)
        self.assertIn("arctan 2", r.steps[2]["label"])
        self.assertIn(M([[0, -1], [1, 0]]), run("transform", sequence=["rot:π/2"]).answer)
        self.assertIn(M([[0, -1], [1, 0]]), run("transform", sequence=["rot:90"]).answer)
        self.assertIn(M([[0, -1], [1, 0]]), run("transform", sequence=["rot:90°"]).answer)

    def test_ambiguous_or_symbolic_angles_are_rejected(self):
        for bad in ["π/2°", "θ"]:
            with self.assertRaises(ValueError):
                CTL.run({"tool": "transform", "args": {"sequence": [f"rot:{bad}"]}})

    def test_norm_from_angle_in_radians(self):
        self.assertIn("\\sqrt{21}", run("norm_from_angle", norm_a=1, norm_b=2, angle_deg="π/3", expr="a+2b").answer)
        self.assertIn("\\sqrt{21}", run("norm_from_angle", norm_a=1, norm_b=2, angle_deg=60, expr="a+2b").answer)


class NamingTests(unittest.TestCase):
    def test_engine_uses_the_question_name(self):
        r = run("matrix_op", operation="det", A=[[1, 0, -1], [0, 1, 2], [-1, 2, -4]], name="B")
        self.assertIn("|B| = -9", r.answer)
        self.assertNotIn("|A|", CTL.block(r))
        named = CTL.with_names({"tool": "matrix_op", "args": {"operation": "det", "A": [[1, 2], [3, 4]]}},
                               "B=[[1,2],[3,4]] と A=[[0,1],[1,0]] がある。B の行列式は？")
        self.assertEqual(named["args"]["name"], "B")
        other = CTL.with_names({"tool": "matrix_op", "args": {"operation": "det", "A": [[1, 2], [3, 4]]}},
                               "A=[[0,1],[1,0]] と [[1,2],[3,4]] がある。後ろの行列の行列式は？")
        self.assertEqual(other["args"]["name"], "M")

    def test_complex_eigenvalues_in_polar_form(self):
        r = run("matrix_op", operation="eigen", A=[[1, "-√3"], ["√3", 1]], polar=True)
        self.assertIn("λ = 1 + √3i = 2(cos 60° + i sin 60°)", r.answer)
        self.assertIn("2(cos (−60°) + i sin (−60°))", r.extra["result"].answer)  # 計算だけの回答はエンジンの結果から作り直す
        self.assertNotIn(" I ", " ".join(s.get("after_latex") or "" for s in r.steps))

    def test_roots_in_the_matrix_do_not_ask_for_confirmation(self):
        from calc.extract_check import validate_extraction

        r = run("matrix_op", operation="eigen", A=[[1, "−√3"], ["√3", 1]], polar=True)
        self.assertFalse(validate_extraction(r.extra["problem"], Q116).needs_confirmation)
        bad = run("matrix_op", operation="eigen", A=[[1, "−√2"], ["√3", 1]])
        self.assertTrue(validate_extraction(bad.extra["problem"], Q116).needs_confirmation)

    def test_numbered_calc_blocks_are_not_rewritten(self):
        from v2 import mathtext as MT

        text = ("本文。\n\n**この問題の計算（1）**（数はシステムが計算）\n\n$A = \\begin{pmatrix}1 & 0 \\\\ 0 & 1\\end{pmatrix}$\n\n"
                "**この問題の計算（2）**（数はシステムが計算）\n\n答えは $|A| = -9$ です。")
        log = []
        self.assertEqual(MT.fix_named(text, log), text)
        self.assertEqual(log, [])


class FakePlanLLM:
    def __init__(self, plan=None, fix=None, match=None):
        self.plan, self.fix, self.match_ = plan, fix, match
        self.calls, self.users = [], {}

    def json(self, name, system, user, **kw):
        self.calls.append(name)
        self.users[name] = user
        return {"plan": self.plan, "plan_fix": self.fix, "plan_match": self.match_}.get(name) or {}


class PlanTests(unittest.TestCase):
    def test_derived_input_is_rejected_and_rewritten_once(self):
        llm = FakePlanLLM(
            plan={"asks": [{"text": "(3,2) 余因子と 3 行 2 列を除いた行列式", "kind": "compute"}],
                  "calcs": [{"tool": "matrix_op", "args": {"operation": "det", "A": [[4, -1], [0, 3]]}}]},
            fix={"asks": [], "calcs": [{"tool": "minor", "args": {"A": [[4, -1, 2], [0, 3, 1], [5, 2, -2]], "i": 3, "j": 2}}]})
        p = PL.execute(PL.make(llm, Q065), Q065)
        self.assertEqual(p["done"], [])
        self.assertTrue(p["rejected"][0]["why"].startswith("derived_input:matrix_not_in_question"))
        p = PL.refix(llm, Q065, p)
        self.assertEqual([d["tool"] for d in p["done"]], ["minor"])
        self.assertIn("[[4, -1], [0, 3]]", llm.users["plan_fix"])
        self.assertIn("matrix_not_in_question", llm.users["plan_fix"])
        self.assertEqual(PL.public(p)["fix"]["done"], ["minor"])

    def test_question_is_normalized_before_the_model_sees_it(self):
        llm = FakePlanLLM(plan={"asks": [], "calcs": []})
        PL.make(llm, "A=[[0,2,−1],[3,1,5]] のとき A ᵗA を計算して")
        self.assertIn("A Aᵀ", llm.users["plan"])

    def test_match_rejects_an_unrelated_condition_and_shows_what_code_computed(self):
        asks = [{"text": "(1,−1) が固有ベクトルになる a", "kind": "compute"}]
        c = {"tool": "solve_param", "args": {"condition": "dependent", "vectors": [["a", 1], [2, 3]], "param": "a"}}
        done = [{**c, "result": CTL.run(c)}]
        llm = FakePlanLLM(match={"checks": [{"asked": "a", "calc": 1, "computed": "a", "skipped": False, "same": True}]})
        got = PL.match(llm, Q087, asks, done)
        self.assertEqual(got["answers"], [0])
        self.assertIn("1 次従属になる a の値", llm.users["plan_match"])
        e = {"tool": "eigen_param", "args": {"matrix": [["a", 1], [2, 3]], "param": "a", "vector": [1, -1]}}
        ok = PL.match(llm, Q087, asks, [{**e, "result": CTL.run(e)}])
        self.assertEqual(ok["answers"], [1])

    def test_match_sees_the_transpose_in_one_notation(self):
        q = "A=[[0,2,−1],[3,1,5]] のとき A ᵗA を計算して"
        c = {"tool": "matrix_expr", "args": {"matrices": {"A": [[0, 2, -1], [3, 1, 5]]}, "expr": "A Aᵀ"}}
        llm = FakePlanLLM(match={"checks": [{"asked": "A Aᵀ", "calc": 1, "computed": "A Aᵀ", "skipped": False, "same": True}]})
        PL.match(llm, q, [{"text": "A Aᵀ", "kind": "compute"}], [{**c, "result": CTL.run(c)}])
        self.assertIn("A Aᵀ を計算して", llm.users["plan_match"])
        self.assertIn("AAᵀ = [5 , -3 ; -3 , 35]", llm.users["plan_match"])
        self.assertNotIn("ᵗ", llm.users["plan_match"])

    def test_conflict_rules(self):
        self.assertTrue(PL.conflict("3 行 2 列を除いた行列式", {"tool": "matrix_op", "args": {"operation": "det"}}))
        self.assertFalse(PL.conflict("A の行列式", {"tool": "matrix_op", "args": {"operation": "det"}}))
        self.assertFalse(PL.conflict("余因子展開で行列式を出す", {"tool": "matrix_op", "args": {"operation": "det", "method": "cofactor"}}))
        self.assertTrue(PL.conflict("(3,2) 余因子の値", {"tool": "matrix_op", "args": {"operation": "det"}}))
        self.assertTrue(PL.conflict("垂直になる k", {"tool": "solve_param", "args": {"condition": "parallel"}}))
        self.assertFalse(PL.conflict("平行になる k", {"tool": "solve_param", "args": {"condition": "parallel"}}))


if __name__ == "__main__":
    unittest.main()
