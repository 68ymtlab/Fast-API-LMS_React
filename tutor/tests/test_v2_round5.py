"""生成AIとの比較 4 回目で見つかった弱点（固有ベクトルの読み取り・検算の文・見えない例題の参照など）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.engine import compute  # noqa: E402
from calc.schema import ExtractedProblem  # noqa: E402
from v2 import generate as G  # noqa: E402
from v2 import rules as RL  # noqa: E402
from v2 import worked_example as WE  # noqa: E402


def rules_of(text: str) -> set[str]:
    return {v["rule"] for v in RL.check(text)}


class EigenStepTests(unittest.TestCase):
    def setUp(self):
        self.res = compute(ExtractedProblem(operation="eigen", matrices={"A": [["2", "1"], ["1", "2"]]}))

    def test_eigenvector_step_shows_equation_and_reading(self):
        st = self.res.steps[3]
        self.assertIn("式にすると x₁ + x₂ = 0", st.ops)
        self.assertIn("よって x = t(1, −1)（t ≠ 0）", st.ops)

    def test_check_is_something_a_student_can_verify(self):
        d = [c.detail for c in self.res.checks]
        self.assertIn("A(1, 1) = (3, 3) = 3 × (1, 1) が成り立つ", d)
        self.assertTrue(G.placeholders(ExtractedProblem(operation="eigen", matrices={"A": [["2", "1"], ["1", "2"]]}),
                                       self.res)["check"][0].startswith("（検算：A(1, −1)"))

    def test_diagonalize_answer_says_yes_and_why_first(self):
        r = compute(ExtractedProblem(operation="diagonalize", matrices={"A": [["2", "1"], ["1", "2"]]}))
        self.assertTrue(r.answer.startswith("固有値がすべて異なるので対角化できます。"))

    def test_det_answer_uses_textbook_notation(self):
        r = compute(ExtractedProblem(operation="det", matrices={"A": [["1", "2"], ["2", "1"]]}))
        self.assertEqual(r.answer_latex, "|A| = -3")


class ExampleSkeletonTests(unittest.TestCase):
    def test_no_repeated_answer_after_last_value(self):
        p = ExtractedProblem(operation="det", matrices={"A": [["1", "2"], ["2", "1"]]})
        res = compute(p)
        lines = WE._skeleton(p, res, G.placeholders(p, res))
        self.assertFalse(any("{{answer}}" in x for x in lines), lines)
        self.assertFalse(any(x.startswith("答えは") for x in lines))


class RenderTests(unittest.TestCase):
    def test_restating_sentence_removed(self):
        out, _ = G.render("固有値は {{answer}}。これは行列 {{A}} の固有値と固有ベクトルを求めた結果です。まず、", {
            "answer": ("\\lambda = 1", "math"), "A": ("\\begin{pmatrix}1\\end{pmatrix}", "matrix")})
        self.assertNotIn("結果です", out)
        self.assertIn("まず、", out)


class RuleTests(unittest.TestCase):
    def test_invisible_reference(self):
        self.assertIn("invisible_ref", rules_of("詳しくは抜粋の証明参照。"))
        self.assertIn("invisible_ref", rules_of("例題 2.4 の解答を見ると、3行目が 0 になります。"))
        self.assertNotIn("invisible_ref", rules_of("行列式の値は −1 倍になります（定理3.6 (3)）。"))

    def test_eigenspace_dimension_not_greater_than_multiplicity(self):
        self.assertIn("eigenspace_mult", rules_of("固有空間の次元が、その固有値の重複度以上である必要があります。"))
        self.assertNotIn("eigenspace_mult", rules_of("固有空間の次元が重複度と等しいとき対角化できます。"))

    def test_singular_term(self):
        self.assertIn("singular_term", rules_of("特異行列は逆行列をもちません。"))


if __name__ == "__main__":
    unittest.main()


class ProductFixTests(unittest.TestCase):
    def test_wrong_product_is_corrected(self):
        from v2 import mathtext as MT
        t = ("$$ \\begin{pmatrix}5&6 \\\\7&8\\end{pmatrix}\\begin{pmatrix}1&2 \\\\3&4\\end{pmatrix} = "
             "\\begin{pmatrix}5\\cdot1+6\\cdot3 & 5\\cdot2+6\\cdot4 \\\\ 7\\cdot1+8\\cdot3 & 7\\cdot2+8\\cdot4\\end{pmatrix} = "
             "\\begin{pmatrix}23&29 \\\\31&42\\end{pmatrix} $$")
        log = []
        out = MT.fix_products(t, log)
        self.assertIn("\\begin{pmatrix}23 & 34 \\\\ 31 & 46\\end{pmatrix}", out)
        self.assertEqual(len(log), 1)

    def test_correct_product_is_kept(self):
        from v2 import mathtext as MT
        t = "$\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}\\begin{pmatrix}5&6\\\\7&8\\end{pmatrix} = \\begin{pmatrix}19&22\\\\43&50\\end{pmatrix}$"
        self.assertEqual(MT.fix_products(t), t)

    def test_rules_round6(self):
        self.assertIn("infinite_condition", rules_of("解が無数にあるのは、左側に零行が現れ、右辺も 0 になって「$0=0$」が残るときです。"))
        self.assertIn("eigenspace_check", rules_of("固有空間の次元が、その固有値の重複度以下であることを確認する必要があります。"))
        self.assertIn("misconception_form", rules_of("よくある誤解として、行列式が0なら正則でないという判定は一般のn次でも成り立ちます。"))
        self.assertNotIn("misconception_form", rules_of("よくある誤解は、AB = BA だと思ってしまうことです。"))

    def test_self_correction(self):
        t = "解が無数にあるのは、0 = 0 の行が出る場合です。\n\n**ここからは、教科書で見つからなかった部分の補足です。**\n厳密には、0 = 0 の行が出ただけでは解が無数とは限りません。"
        self.assertIn("self_correction", rules_of(t))
        self.assertNotIn("self_correction", rules_of("係数行列と拡大係数行列の階数が等しく、未知数の個数より小さいとき無数です。"))


class ComposedCalcTextTests(unittest.TestCase):
    def _text(self, p):
        res = compute(p)
        text, info, _ = G.explain_calc(None, p, res)  # モデルを呼ばない（llm=None でも動く）
        return text, info

    def test_eigen_text_is_composed_without_model(self):
        text, info = self._text(ExtractedProblem(operation="eigen", matrices={"A": [["2", "1"], ["1", "2"]]}))
        self.assertTrue(info.get("composed"))
        self.assertTrue(text.startswith("固有値 λ = 1, 3。"))
        self.assertIn("A(1, 1) = (3, 3) = 3 × (1, 1)", text)
        self.assertNotIn("単位行列を引", text)

    def test_steps_come_right_after_the_method(self):
        text, _ = self._text(ExtractedProblem(operation="eigen", matrices={"A": [["2", "1"], ["1", "2"]]}))
        paras = text.split("\n\n")
        self.assertEqual(paras[2], "<!-- steps -->")          # 答え → 方針 → 手順 → なぜ …
        self.assertTrue(paras[1].startswith("固有方程式"))
        self.assertTrue(paras[-1].startswith("（検算："))

    def test_matrix_answer_is_displayed_as_matrix(self):
        text, _ = self._text(ExtractedProblem(operation="inverse", matrices={"A": [["1", "2"], ["3", "4"]]}))
        self.assertTrue(text.startswith("$$A^{-1} = \\begin{pmatrix}"))
        self.assertNotIn("[(", text)

    def test_no_inverse_has_no_sweep_policy(self):
        text, _ = self._text(ExtractedProblem(operation="inverse", matrices={"A": [["1", "2"], ["2", "4"]]}))
        self.assertNotIn("左半分を", text)
        self.assertIn("逆行列はありません", text)

    def test_no_solution_does_not_claim_unknowns_are_determined(self):
        text, _ = self._text(ExtractedProblem(operation="solve", matrices={"A": [["1", "2"], ["2", "4"]]}, vectors={"b": ["3", "5"]}))
        self.assertNotIn("未知数が決まります", text)
        self.assertIn("解はありません", text)

    def test_llm_mode_still_available(self):
        import os
        from unittest import mock
        p = ExtractedProblem(operation="det", matrices={"A": [["1", "2"], ["3", "4"]]})
        with mock.patch.dict(os.environ, {"TUTOR_CALC_TEXT": "llm"}):
            with self.assertRaises(AttributeError):  # llm=None なのでモデルを呼びに行く
                G.explain_calc(None, p, compute(p))


class RefTests(unittest.TestCase):
    def tearDown(self):
        from v2 import units as UN
        UN.set_data(None)

    def test_refs_point_to_textbook_units(self):
        from v2 import units as UN
        UN.set_data([
            {"uid": "U1", "kind": "例題", "section": "2.3 連立1次方程式", "subsection": "", "text": "例題2.4 次の連立方程式を解け。"},
            {"uid": "U2", "kind": "解答", "section": "2.3 連立1次方程式", "subsection": "", "text": "解答 拡大係数行列を…", "parent": "U1"},
            {"uid": "U3", "kind": "定理", "section": "3.2 行列式の性質", "subsection": "", "text": "定理3.6 行列式は…"},
        ])
        out = UN.refs_in("例題 2.4 の解答を見ると 0 = −1 の行が出ます。定理３．６ より。例題 9.9 は無い。")
        self.assertEqual(out, [{"label": "例題2.4", "uid": "U1"}, {"label": "定理3.6", "uid": "U3"}])


class ContrastTests(unittest.TestCase):
    def test_topics(self):
        from v2 import contrast as CTR
        self.assertEqual(CTR.pick("固有値が重解のときはどうすればいい？")["topic"], "重解のときの対角化")
        self.assertEqual(CTR.pick("行列式が負ってどういうこと？")["topic"], "行列式の符号")
        self.assertEqual(CTR.pick("連立方程式の解が無数にあるのはどんなとき？")["topic"], "解の個数")
        self.assertIsNone(CTR.pick("固有ベクトルって何？"))

    def test_numbers_are_computed(self):
        from v2 import contrast as CTR
        md = CTR.pick("行列の積って順番を変えてもいいの？")["md"]
        self.assertIn("AB = \\begin{pmatrix}2 & 1 \\\\ 4 & 3\\end{pmatrix}", md)
        self.assertIn("BA = \\begin{pmatrix}3 & 4 \\\\ 1 & 2\\end{pmatrix}", md)
        md = CTR.pick("重解のとき対角化できる？")["md"]
        self.assertIn("固有空間の次元 1", md)
        self.assertIn("固有空間の次元 2", md)

    def test_skipped_when_matrix_is_an_exercise(self):
        from unittest import mock
        from v2 import contrast as CTR
        with mock.patch("v2.exercise_hint.match", return_value={"id": "E1"}):
            self.assertIsNone(CTR.pick("正則ってどういう意味？"))


class AuditRuleTests(unittest.TestCase):
    """教科書全体 116 問の監査で見つかった、教科書と逆のことを言う文。"""

    def test_contradictions(self):
        cases = {
            "product_order": "AB で「先に A、次に B」と作用したなら、戻すときは逆になります。",
            "equal_in_sweep": "はい、= でつないで書いてよいです。",
            "single_vector": "単独のベクトルが1次従属であるとは言いません。",
            "one_eigenvalue_diag": "固有値が 1 つしかない行列は、対角化できません。",
            "asymptote": "双曲線は漸近線を超えて外側へ伸びていきます。",
            "all_nonzero": "すべての $c_i$ が 0 ではない解をもつとき 1 次従属です。",
        }
        for rule, text in cases.items():
            self.assertIn(rule, rules_of(text), text)
        self.assertEqual(rules_of("掃き出しの途中の行列は = でつながず、→ で結びます。"), set())
        self.assertEqual(rules_of("固有値が 1 つしかなくても、対角化できるとは限りません。"), set())

    def test_textbook_terms(self):
        from v2 import mathtext as MT
        out = MT.textbook_terms("ランクは 2。$\\det A = 0$、$\\det\\left(A - \\lambda E\\right) = 0$、det B、線形結合、デ・モアブル")
        self.assertEqual(out, "階数は 2。$|A| = 0$、$\\left|A - \\lambda E\\right| = 0$、|B|、1次結合、ド・モアブル")


class NamedClaimTests(unittest.TestCase):
    def test_named_matrix_claims_are_recomputed(self):
        from v2 import mathtext as MT
        t = ("$A = \\begin{pmatrix}1&2 \\\\0&1\\end{pmatrix}$, $B = \\begin{pmatrix}1&0 \\\\3&1\\end{pmatrix}$ とすると "
             "$BA = \\begin{pmatrix}1&2 \\\\3&4\\end{pmatrix}$、$AB = \\begin{pmatrix}7&2\\\\3&1\\end{pmatrix}$。|A| = 3")
        out = MT.fix_named(t)
        self.assertIn("BA = \\begin{pmatrix}1 & 2 \\\\ 3 & 7\\end{pmatrix}", out)
        self.assertIn("AB = \\begin{pmatrix}7&2\\\\3&1\\end{pmatrix}", out)   # 正しい値はそのまま
        self.assertTrue(out.endswith("|A| = 1"))

    def test_conditionals_and_code_blocks_are_left_alone(self):
        from v2 import mathtext as MT
        t = ("一般に |A| = 0 ならクラメルの公式は使えません。\n\n**計算の例**（数はシステムが計算）\n\n"
             "$$A = \\begin{pmatrix}1 & 1 & 1 \\\\ 2 & -1 & 1 \\\\ 1 & 2 & -1\\end{pmatrix}$$\n\n|A| = 7")
        self.assertEqual(MT.fix_named(t), t)
        t2 = "$A = \\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}$ のとき |A| = 0 なら正則でない。"
        self.assertEqual(MT.fix_named(t2), t2)

    def test_ambiguous_name_is_left_alone(self):
        from v2 import mathtext as MT
        t = "$A = \\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}$ と $A = \\begin{pmatrix}2&0\\\\0&2\\end{pmatrix}$ では |A| = 4"
        self.assertEqual(MT.fix_named(t), t)


class NumericClaimTests(unittest.TestCase):
    def test_prose_arithmetic_is_detected_and_removed(self):
        from v2 import worked_example as WE
        self.assertTrue(WE.numeric_claims("$|A| = 6 \\times 3 - 0 \\times 0 = 6$ です。"))
        self.assertTrue(WE.numeric_claims("(54 − 4 + 75i)/25 = 2 + 3i"))
        for ok in ["2×2 行列の行列式は ad − bc です。", "$c_1 = c_2 = 0$ なら 1 次独立。", "0 = 0 の行が出ます。", "λ = 1, 3 です。"]:
            self.assertFalse(WE.numeric_claims(ok), ok)
        text, removed = WE.strip_unchecked("説明です。$|A| = 6 \\times 3 = 18$ です。次の文。")
        self.assertEqual(text, "説明です。次の文。")
        self.assertEqual(len(removed), 1)


class ThinkSwitchTests(unittest.TestCase):
    def test_think_only_when_textbook_lacks_the_answer(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"TUTOR_THINK_ANSWER": "nonfull"}):
            self.assertEqual([G._think_for(m) for m in ("full", "partial", "none")], [False, True, True])
        with mock.patch.dict(os.environ, {"TUTOR_THINK_ANSWER": "none"}):
            self.assertEqual([G._think_for(m) for m in ("full", "partial", "none")], [False, False, True])
        with mock.patch.dict(os.environ, {"TUTOR_THINK_ANSWER": "0"}):
            self.assertFalse(any(G._think_for(m) for m in ("full", "partial", "none")))
        env = {k: v for k, v in os.environ.items() if k != "TUTOR_THINK_ANSWER"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(G._think_for("none"))  # 既定は nonfull


class PromptTextTests(unittest.TestCase):
    def test_no_control_characters_from_bad_escapes(self):
        # "\boldsymbol" や "\tilde" を普通の文字列に書くと、\b（後退）・\t（タブ）になってモデルに壊れた式が届く
        from v2 import prompts_v2 as P
        for name in dir(P):
            v = getattr(P, name)
            vals = v.values() if isinstance(v, dict) else [v]
            for x in vals:
                if isinstance(x, str):
                    self.assertFalse(any(c in x for c in "\x07\x08\x0b\x0c\t"), name)
