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
