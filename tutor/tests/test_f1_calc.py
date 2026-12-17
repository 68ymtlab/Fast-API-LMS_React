"""F1：計算の欄の重大な誤り（7 つ目の 300 問 i030・i204・i280）の種類ごとの直しと、「確かめられなかった」67 件の原因の直し。
LLM はすべて偽物（task ごとに決まった JSON を返す）。期待値は質問の数からの手計算（bank_hold7 の expected と同じ値）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import calc_inputs as CI  # noqa: E402
from v2 import calc_program as CP  # noqa: E402
from v2 import calc_tools as CTL  # noqa: E402
from v2 import plan as PL  # noqa: E402


def run(tool, **args):
    r = CTL.run({"tool": tool, "args": args})
    assert r.ok, (tool, args)
    return r


def done(tool, **args):
    return {"tool": tool, "args": args, "result": run(tool, **args)}


class FakeJSON:
    def __init__(self, **out):
        self.out, self.calls = out, []

    def json(self, name, system, user, **kw):
        self.calls.append(name)
        v = self.out.get(name, {})
        return v(user) if callable(v) else v

    def text(self, name, system, user, **kw):
        self.calls.append(name)
        return self.out.get(name, "")


def all_text(t) -> str:
    return "\n".join([t.answer] + [st["label"] + " " + " ".join(st["ops"]) + " " + (st.get("after_latex") or "") for st in t.steps])


# ---------------------------------------------------------------------------
# 重大 1（i030）：成分の無いベクトルに成分を作らない
# ---------------------------------------------------------------------------

Q030 = "|a|=3, |b|=5, a・b=−6 のとき |2a−b| と |a+b| を出して"


class NoInventedComponentsTests(unittest.TestCase):
    def test_invented_components_are_rejected(self):
        bad = CI.check("vector_expr", {"vectors": {"a": [3, 0], "b": [-6, 0]}, "expr": "2a-b", "norm": True}, Q030)
        self.assertIn("vector_invented:vectors.a", bad)
        self.assertIn("vector_invented:vectors.b", bad)

    def test_written_components_still_pass(self):
        self.assertEqual(CI.check("vector_expr", {"vectors": {"a": [3, 4], "b": [5, 0]}, "expr": "a+b"},
                                  "|a|=|b| のとき a+b と a−b が直交するって？a=(3,4), b=(5,0) で確かめたい"), [])
        # i, j, k の形・式の係数を読んだベクトル（名前の付いた組が無い）は、ここでは止めない
        self.assertEqual(CI.check("vector_expr", {"vectors": {"a": [2, -1, 3], "b": [-1, 4, -2]}, "expr": "2a-3b"},
                                  "a=2i−j+3k, b=−i+4j−2k のとき 2a−3b を"), [])

    def test_mistranscribed_named_vector_is_rejected(self):
        self.assertEqual(CI.check("vector_expr", {"vectors": {"a": [3, 4], "b": [5, 1]}, "expr": "a+b"}, "a=(3,4), b=(5,0) のとき a+b は？"),
                         ["vector_not_in_question:vectors.b"])

    def test_norm_from_dot_values(self):
        self.assertIn("\\sqrt{85}", run("norm_from_dot", norm_a=3, norm_b=5, dot=-6, expr="2a-b").answer)
        self.assertIn("\\sqrt{22}", run("norm_from_dot", norm_a=3, norm_b=5, dot=-6, expr="a+b").answer)
        self.assertIn("= -35", run("norm_from_dot", norm_a=3, norm_b=5, dot=-6, expr="(a+b)·(a-2b)").answer)
        self.assertIn("= 46", run("norm_from_dot", norm_a=3, norm_b=5, dot=-6, expr="|a-b|^2").answer)
        with self.assertRaises(ValueError):  # |a·b| > |a||b| のベクトルは無い
            CTL.norm_from_dot(1, 1, 5, "a+b")

    def test_plan_rewrites_invented_components_to_norm_from_dot(self):
        bad_plan = {"asks": [{"text": "|2a−b| の値", "kind": "compute"}, {"text": "|a+b| の値", "kind": "compute"}],
                    "calcs": [{"tool": "vector_expr", "args": {"vectors": {"a": [3, 0], "b": [-6, 0]}, "expr": "2a-b", "norm": True}},
                              {"tool": "vector_expr", "args": {"vectors": {"a": [3, 0], "b": [-6, 0]}, "expr": "a+b", "norm": True}}]}
        fixed = {"asks": bad_plan["asks"],
                 "calcs": [{"tool": "norm_from_dot", "args": {"norm_a": 3, "norm_b": 5, "dot": -6, "expr": "2a-b"}},
                           {"tool": "norm_from_dot", "args": {"norm_a": 3, "norm_b": 5, "dot": -6, "expr": "a+b"}}]}
        seen = {}

        def fix(user):
            seen["user"] = user
            return fixed

        llm = FakeJSON(plan=bad_plan, plan_fix=fix)
        plan = PL.refix(llm, Q030, PL.execute(PL.make(llm, Q030), Q030))
        self.assertTrue(all(r["why"].startswith("derived_input:vector_invented") for r in plan["rejected"][:2]))
        self.assertIn("norm_from_dot", seen["user"])
        self.assertEqual([d["tool"] for d in plan["done"]], ["norm_from_dot", "norm_from_dot"])
        self.assertIn("\\sqrt{85}", PL.blocks(plan))
        self.assertNotIn("12", PL.blocks(plan).split("（検算")[0].replace("\\frac{1}{2}", ""))

    def test_prompt_tells_the_rule(self):
        self.assertIn("norm_from_dot", PL.SYSTEM)
        self.assertIn("成分を作らない", PL.SYSTEM)


# ---------------------------------------------------------------------------
# 重大 2（i204）：別の量の計算を「答え」として付けない
# ---------------------------------------------------------------------------

class OtherQuantityTests(unittest.TestCase):
    ASKS = [{"text": "|A−λE| の縦棒は行列式か", "kind": "yesno"}, {"text": "A のときの |A−λE| の式", "kind": "compute"}]

    def test_other_quantity_is_not_kept_as_evidence(self):
        llm = FakeJSON(plan_match={"checks": [{"asked": "|A−λE| の式", "calc": 1, "computed": "行列 A の行列式", "skipped": False,
                                               "same": False, "part": False}]})
        plan = PL.verify(llm, "A=[[2,1],[−1,4]] だと |A−λE| は？", {"asks": self.ASKS, "done": [done("matrix_op", operation="det", A=[[2, 1], [-1, 4]])]})
        self.assertEqual(plan["done"], [])
        self.assertEqual(plan["uncovered"], [1])
        self.assertEqual(plan["rejected"][0]["why"], "not_the_asked_quantity")
        self.assertEqual(PL.blocks(plan), "")

    def test_missing_part_field_fails_closed(self):
        llm = FakeJSON(plan_match={"checks": [{"asked": "|A−λE| の式", "calc": 1, "computed": "|A|", "skipped": False, "same": False}]})
        plan = PL.verify(llm, "A=[[2,1],[−1,4]]", {"asks": self.ASKS, "done": [done("matrix_op", operation="det", A=[[2, 1], [-1, 4]])]})
        self.assertEqual(plan["done"], [])

    def test_unnominated_calc_still_supports_the_yesno(self):
        llm = FakeJSON(plan_match={"checks": [{"asked": "|A−λE| の式", "calc": 0, "computed": "", "skipped": False, "same": False}]})
        plan = PL.verify(llm, "A=[[2,1],[−1,4]]", {"asks": self.ASKS, "done": [done("matrix_op", operation="det", A=[[2, 1], [-1, 4]])]})
        self.assertEqual(len(plan["done"]), 1)  # 判定がどの問いにも選ばなかった計算は、はい・いいえの根拠として残す（前のまま）

    def test_characteristic_polynomial_is_computable(self):
        r = run("matrix_expr", matrices={"A": [[2, 1], [-1, 4]]}, expr="|A - λE|")
        self.assertIn("\\lambda ^{2} - 6 \\lambda  + 9", r.answer)
        self.assertIn("\\left(\\lambda  - 3\\right)^{2}", r.answer)
        self.assertIn("λ の式", CTL.describe({"tool": "matrix_expr", "args": {"expr": "|A - λE|"}}))
        self.assertEqual(CI.check("matrix_expr", {"matrices": {"A": [[2, 1], [-1, 4]]}, "expr": "|A - λE|"},
                                  "A=[[2,1],[−1,4]] だと |A−λE| は λ のどんな式になる？"), [])

    def test_matrix_written_without_bars_becomes_its_determinant(self):
        q = "|A−λE| の縦棒って行列式のことだよね？A=[[2,1],[−1,4]] だと |A−λE| は λ のどんな式になる？"
        c = PL.with_det_bars({"tool": "matrix_expr", "args": {"matrices": {"A": [[2, 1], [-1, 4]]}, "expr": "A - λE"}}, q)
        self.assertEqual(c["args"]["expr"], "|A - λE|")
        same = {"tool": "matrix_expr", "args": {"matrices": {"A": [[2, 1], [-1, 4]]}, "expr": "A^2"}}
        self.assertIs(PL.with_det_bars(same, q), same)

    def test_determinant_of_products(self):  # i149：AB・BA だけで |AB| を答えなかった
        r = run("matrix_expr", matrices={"A": [[2, 1], [-1, 3]], "B": [[4, -2], [1, 5]]}, expr="|AB|, |BA|")
        self.assertEqual(r.answer.count("= 154"), 2)


# ---------------------------------------------------------------------------
# 重大 3（i280）：回転・平行移動した座標は X, Y と書き、中心はもとの座標で
# ---------------------------------------------------------------------------

EQ280 = "2x^2+2xy+3y^2-6x-8y+1=0"


class ConicCoordinateTests(unittest.TestCase):
    def test_center_in_original_coordinates(self):
        r = run("conic_equation", equation=EQ280, what="center")
        self.assertIn("(x_0, y_0) = (1, 1)", r.answer)
        self.assertIn("もとの", r.extra["what"])

    def test_rotated_standard_form_uses_capital_letters(self):
        r = run("conic_equation", equation=EQ280, what="diagonalize")
        self.assertIn("(x_0, y_0) = (1, 1)", r.answer)
        self.assertIn("(x, y) = P(X, Y) + (x_0, y_0)", r.answer)
        last = r.steps[-1]["after_latex"]
        self.assertIn("X^2", last)
        self.assertNotRegex(last, r"(?<![A-Za-z\\])[xy](?![A-Za-z])")  # 標準形に小文字の x, y を書かない
        for st in r.steps[-3:]:
            self.assertNotRegex(st.get("after_latex") or "", r"\(x -|\(y -")

    def test_parabola_after_rotation_keeps_capital_letters(self):
        r = run("conic_equation", equation="x^2-2xy+y^2-4x-4y=0", what="diagonalize")
        tail = " ".join(" ".join(st["ops"]) + (st.get("after_latex") or "") for st in r.steps[5:])
        self.assertNotRegex(tail, r"(?<![A-Za-z\\])[xy](?![A-Za-z])")
        self.assertIn("X, Y", r.answer)

    def test_rotation_angle_is_shown(self):  # i284「何度回転すればいい？」
        r = run("conic_equation", equation="x^2+4xy+y^2=3", what="diagonalize")
        self.assertIn("45°", r.answer)

    def test_foci(self):  # i271・i273
        self.assertIn("c = 4", run("conic_equation", equation="x^2/36+y^2/20=1", what="foci").answer)
        r = run("conic_equation", equation="x²/4 − y²/5 = 1", what="foci")
        self.assertIn("(3, 0)", r.answer)
        self.assertIn("(-3, 0)", r.answer)
        self.assertIn("(2, 0)", run("conic_equation", equation="y^2=8x", what="foci").answer)

    def test_existing_diagonalize_is_unchanged(self):
        r = run("conic_equation", equation="5x²+4xy+2y²=6", what="diagonalize")
        self.assertIn("\\frac{X^2}{6} + Y^2 = 1", r.answer)


# ---------------------------------------------------------------------------
# 「確かめられなかった」の原因：道具の不具合・読めない入力
# ---------------------------------------------------------------------------

class ToolBugTests(unittest.TestCase):
    def test_cross_and_dot_products(self):  # i026・i027・i038
        self.assertIn(CTL._vl([-6, 8, 13]), run("vector_expr", vectors={"a": [3, -1, 2], "b": [1, 4, -2]}, expr="a × b").answer)
        self.assertIn("= -9", run("vector_expr", vectors={"a": [2, 3, -1], "b": [1, -2, 5]}, expr="a·b").answer)
        self.assertIn(CTL._vl([1, -5, 1]), run("vector_expr", vectors={"a": [1, 0, -1], "b": [3, 1, 2]}, expr="a×b").answer)
        r = run("vector_expr", vectors={"a": [1, 0, 2], "b": [3, 1, 0]}, expr="a × b")
        self.assertIn("y 成分：2×3 − 1×0 = 6", " ".join(r.steps[0]["ops"]))  # i022：y 成分の計算を見せる

    def test_triangle_area_and_orthogonality(self):  # i029・i023
        r = run("vector_expr", vectors={"a": [1, 0, 2], "b": [2, 3, 1], "c": [0, 1, 4]}, expr="|(b-a)×(c-a)|/2")
        self.assertIn("\\frac{\\sqrt{66}}{2}", r.answer)
        self.assertIn("= 0", run("vector_expr", vectors={"a": [3, 4], "b": [5, 0]}, expr="(a+b)·(a-b)").answer)

    def test_vector_products_are_not_matrix_products(self):
        with self.assertRaises(ValueError):
            CTL.vector_expr({"a": [1, 2], "b": [3, 4]}, "a*b")
        with self.assertRaises(ValueError):  # 平面のベクトルの外積は無い
            CTL.vector_expr({"a": [1, 2], "b": [3, 4]}, "a×b")

    def test_point_images_with_a_further_point(self):  # i109・i248
        self.assertIn("(11, -2)", run("matrix_from_point_images", points=[[2, 1], [1, 1]], images=[[4, -1], [3, 0]], point=[5, 3]).answer)
        self.assertIn("(10, 8)", run("matrix_from_point_images", points=[[1, 1], [1, -1]], images=[[3, 1], [1, 5]], point=[4, 2]).answer)

    def test_transform_without_sequence_and_many_points(self):  # i113・i118
        self.assertIn("(-6, 14)", run("transform", matrix=[[1, -2], [3, 2]], point=[2, 4]).answer)
        r = run("transform", matrix=[[3, 1], [0, 2]], points=[[0, 0], [1, 0], [1, 1], [0, 1]])
        for p in ["(3, 0)", "(4, 2)", "(1, 2)"]:
            self.assertIn(p, r.answer)

    def test_exponential_and_polar_forms(self):  # i258・i266・i263・i256
        self.assertIn("1 + \\sqrt{3} i", run("complex_calc", expr="2e^{iπ/3}").answer)
        self.assertIn("= 1", run("complex_calc", expr="e^(2πi)").answer)
        r = run("complex_calc", expr="√3 - i", polar=True)
        self.assertIn("大きさ $2$", r.answer)
        self.assertIn("-30^\\circ", r.answer)
        self.assertIn("\\frac{1}{2}", run("complex_calc", expr="1/(√3 - i)", polar=True).answer)
        r = run("complex_calc", expr="|-3+3i|", polar=True)
        self.assertIn("3 \\sqrt{2}", r.answer)
        self.assertIn("135^\\circ", r.answer)

    def test_complex_eigenvalue_eigenspace(self):  # i202
        r = run("eigenspace", A=[[1, -5], [1, 3]], value="2+2i")
        self.assertIn("-1 + 2 i", r.answer)

    def test_underdetermined_system(self):  # i093
        r = run("linear_system", equations=["x+y+z=4", "2x+y-z=3"], operation="solve")
        self.assertIn("無数", r.answer)
        self.assertIn("任意定数", r.extra["what"])

    def test_inverse_with_letters(self):  # i137・i178
        r = run("matrix_op", operation="inverse", A=[[1, "t"], ["-t", 1]])
        self.assertIn("どんな実数の $t$ でも逆行列があり", r.answer)
        self.assertIn("\\frac{1}{t^{2} + 1}", r.answer)
        r = run("matrix_op", operation="inverse", A=[[1, "a", 0], [0, 1, "a"], ["a", 0, 1]])
        self.assertIn("a = -1", r.answer)

    def test_inline_matrix_in_expression(self):  # i069
        r = run("matrix_expr", matrices={"A": [[2, 1, 0], [-1, 3, 2], [0, 1, 1]]}, expr="A * [[1], [-2], [4]]")
        self.assertIn(CTL._vl([0, 1, 2]), r.answer)
        q = "A=[[2,1,0],[−1,3,2],[0,1,1]], x=(1,−2,4)（列ベクトル）のとき Ax は？"
        self.assertEqual(CI.check("matrix_expr", {"matrices": {"A": [[2, 1, 0], [-1, 3, 2], [0, 1, 1]]}, "expr": "A * [[1], [-2], [4]]"}, q), [])
        # 式の中に自分で計算した行列を書いたもの（i133）は使わない
        self.assertTrue(CI.check("matrix_expr", {"matrices": {"A": [[4, 3], [3, 2]]}, "expr": "A * [[2,-3],[-3,4]]"}, "[[4,3],[3,2]] で確かめたい"))

    def test_all_cofactors(self):  # i162・i165
        r = run("cofactors", A=[[1, 0, 2], [2, 1, 0], [0, 3, 1]])
        self.assertIn(CTL._ml([[1, 6, -2], [-2, 1, 4], [6, -3, 1]]), r.answer)
        r = run("cofactors", A=[[2, 6], [1, 3]])
        for v in ["\\tilde{a}_{11} = 3", "\\tilde{a}_{12} = -1", "\\tilde{a}_{21} = -6", "\\tilde{a}_{22} = 2"]:
            self.assertIn(v, r.answer)

    def test_lines_in_the_plane(self):  # i043・i049・i056
        self.assertIn("3x + 2y = 5", run("line2d", point=[1, 1], normal=[3, 2]).answer)
        self.assertIn("3x + 2y = -7", run("line_symmetric", point=[-3, 1], direction=[4, -6]).answer)
        self.assertIn("3x + 2y = 10", run("line2d", point=[4, -1], direction=[2, -3]).answer)
        self.assertIn("3x + 2y = 5", run("plane_point_normal", point=[1, 1], normal=[3, 2]).answer)

    def test_determinant_condition_with_three_letters(self):  # i297
        r = run("solve_param", condition="independent", vectors=[[1, "a", "a^2"], [1, "b", "b^2"], [1, "c", "c^2"]], param="a,b,c")
        for c in ["a ≠ b", "a ≠ c", "b ≠ c"]:
            self.assertIn(c, r.answer)


class InputCheckTests(unittest.TestCase):
    def test_letter_value_given_in_the_question(self):  # i290
        q = "A=[[2,k],[3,4]] が逆行列をもたないのは k がいくつのとき？k=1 のときの A⁻¹ も出して"
        self.assertEqual(CI.check("matrix_op", {"operation": "inverse", "A": [[2, 1], [3, 4]]}, q), [])
        self.assertTrue(CI.check("matrix_op", {"operation": "inverse", "A": [[2, 2], [3, 4]]}, q))

    def test_vectors_stacked_for_a_determinant(self):  # i190（行列式・階数だけ）
        q = "R⁴ の4本 (1,0,0,1), (0,1,1,0), (1,1,0,0), (0,0,1,1) って1次独立？4本を並べた行列式はいくつ？"
        A = [[1, 0, 0, 1], [0, 1, 1, 0], [1, 1, 0, 0], [0, 0, 1, 1]]
        self.assertEqual(CI.check("matrix_op", {"operation": "det", "A": A}, q), [])
        self.assertTrue(CI.check("matrix_op", {"operation": "inverse", "A": A}, q))
        # 成分を読む問い（i182：a_32 は行と列で値が変わる）には使わない
        q182 = "a1=(1,4,0), a2=(2,−1,3), a3=(0,5,1) なら a_{32} はいくつ？"
        self.assertTrue(CI.check("matrix_expr", {"matrices": {"A": [[1, 4, 0], [2, -1, 3], [0, 5, 1]]}, "expr": "A"}, q182))

    def test_equations_written_from_reduced_rows(self):  # i081
        q = "掃き出したら (1 0 3 | 2), (0 1 −1 | 4) になった。z=c とおくと解はどう書ける？"
        self.assertEqual(CI.check("linear_system", {"equations": ["x+3z=2", "y-z=4"], "operation": "solve"}, q), [])
        self.assertTrue(CI.check("linear_system", {"equations": ["x+3z=2", "y-z=5"], "operation": "solve"}, q))


class MatchDescriptionTests(unittest.TestCase):
    def test_descriptions_name_everything_the_tool_shows(self):
        d = CTL.describe({"tool": "transform", "args": {"sequence": ["refl_yz"], "point": [2, -1, 5]}})
        self.assertIn("表現行列", d)
        self.assertIn("像", d)
        self.assertIn("成分", CTL.describe({"tool": "vector_expr", "args": {"vectors": {}, "expr": "b-a", "norm": True}}))
        self.assertIn("それぞれ", CTL.describe({"tool": "matrix_expr", "args": {"expr": "BA, AB"}}))
        self.assertIn("偏角", CTL.describe({"tool": "complex_calc", "args": {"expr": "√3-i", "polar": True}}))
        self.assertIn("本数", run("matrix_op", operation="diagonalize", A=[[1, 0, 0], [0, 2, 0], [1, 0, 1]]).extra["what"])

    def test_matrix_entry_question_uses_the_whole_matrix(self):  # i065
        asks = [{"text": "Aᵀ の (3,1) 成分の値", "kind": "compute"}]
        llm = FakeJSON(plan_match={"checks": [{"asked": "Aᵀ の (3,1) 成分", "calc": 1, "computed": "A の転置行列", "skipped": False,
                                               "same": False, "part": False}]})
        plan = PL.verify(llm, "A=[[1,4,−2],[0,3,5]] のとき ᵗA の (3,1) 成分はいくつ？",
                         {"asks": asks, "done": [done("matrix_op", operation="transpose", A=[[1, 4, -2], [0, 3, 5]])]})
        self.assertEqual(len(plan["done"]), 1)
        self.assertEqual(plan["uncovered"], [])
        self.assertTrue(plan["match"]["checks"][0]["entry"])
        # 行列の大きさの外の成分（a_32 が無い 2×3 の行列の (4,1) 成分）は使わない
        self.assertFalse(PL.entry_of("A の (4,1) 成分", {"tool": "matrix_op", "args": {"operation": "transpose", "A": [[1, 4, -2], [0, 3, 5]]}}))

    def test_vector_component_question_uses_the_whole_vector(self):  # i022「外積の y 成分」
        d = done("vector_expr", vectors={"a": [1, 0, 2], "b": [3, 1, 0]}, expr="a × b")
        self.assertTrue(PL.entry_of("a=(1,0,2), b=(3,1,0) のときの外積の y 成分", d))
        self.assertFalse(PL.entry_of("外積の大きさ", d))
        n = done("vector_expr", vectors={"a": [1, 0, 2], "b": [3, 1, 0]}, expr="a-b", norm=True)
        self.assertFalse(PL.entry_of("a − b の y 成分", n))  # 大きさだけを答える計算は成分の答えにしない

    def test_match_schema_has_part(self):
        self.assertIn("part", PL.MATCH_SCHEMA["properties"]["checks"]["items"]["required"])


class ProgramPromptTests(unittest.TestCase):
    def test_conventions_seen_in_wrong_agreed_answers(self):
        # 2 回とも同じ読み違いをしたもの（一致では防げない）：余因子行列の向き（i162）、ベクトルを並べる向き（i182）
        self.assertIn("余因子行列」Ã（ã_ij を (j, i) 成分に置いたもの", CP.SYSTEM)
        self.assertIn("列に並べる", CP.SYSTEM)

    def test_program_is_on_by_default(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TUTOR_CALC_PROGRAM", None)
            self.assertTrue(PL.program_enabled())
        with mock.patch.dict(os.environ, {"TUTOR_CALC_PROGRAM": "0"}):
            self.assertFalse(PL.program_enabled())


class NoNumbersTests(unittest.TestCase):
    def test_general_question_without_numbers_has_no_notice(self):  # i073・i125
        asks = [{"text": "理由", "kind": "explain"}, {"text": "A Aᵀ と Aᵀ A はそれぞれ何次の正方行列か", "kind": "compute"}]
        plan = PL.verify(FakeJSON(), "A が m×n 行列なら A ᵗA も ᵗA A も必ず計算できるのはなんで？それぞれ何次の正方行列になるの？",
                         {"asks": asks, "calcs": [], "done": []})
        self.assertEqual(plan["uncovered"], [])
        self.assertEqual(plan["no_numbers"], ["A Aᵀ と Aᵀ A はそれぞれ何次の正方行列か"])
        self.assertFalse(PL.numbers_in("定理3.1 の左辺の大きい行列式で、左上が n 次"))

    def test_question_with_numbers_keeps_the_notice(self):
        asks = [{"text": "何次の行列式がいくつ出るか", "kind": "compute"}]
        plan = PL.verify(FakeJSON(), "4次の行列式を1つの行で展開すると、何次の行列式がいくつ出てくる？", {"asks": asks, "calcs": [], "done": []})
        self.assertEqual(plan["uncovered"], [0])


if __name__ == "__main__":
    unittest.main()
