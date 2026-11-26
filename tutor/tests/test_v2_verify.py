"""core/v2 の数値照合・字数・プレースホルダの描画のテスト。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc.engine import compute_direct  # noqa: E402
from calc.schema import ExtractedProblem  # noqa: E402
from v2.generate import calc_allowed, deterministic_calc_text, placeholders, render  # noqa: E402
from v2.verify import allowed_set, char_count, check_numbers, cut_to_limit, numbers_in_text  # noqa: E402


class NumbersTests(unittest.TestCase):
    def test_positions_and_ordinals_are_exempt(self):
        t = "① 1列目の (2,1)・(3,1) 成分を0にする。3×3 の行列。教科書 3.1節 例題3.1、(4.2)式、S1、a_{12}、A^{-1}"
        self.assertEqual(numbers_in_text(t), ["0"])

    def test_values_are_checked(self):
        chk = check_numbers("答えは −1 で、途中で 7 が出ます。$\\frac{1}{2}$", allowed_set(["-1", "1/2"]))
        self.assertEqual(chk["not_allowed"], ["7"])
        self.assertFalse(chk["ok"])

    def test_placeholders_are_not_counted(self):
        chk = check_numbers("{{S1.after}} と {{answer}}", allowed_set([]))
        self.assertTrue(chk["ok"])

    def test_char_count_excludes_math(self):
        self.assertEqual(char_count("固有値 $\\lambda=3$ です。\n$$\\begin{pmatrix}1&2\\end{pmatrix}$$"), 6)

    def test_cut_to_limit_paragraphs(self):
        text = "あ" * 300 + "\n\n" + "い" * 300 + "\n\n" + "う" * 300
        out = cut_to_limit(text, 800)
        self.assertEqual(char_count(out), 600)


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.p = ExtractedProblem(operation="det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]})
        self.res = compute_direct(self.p)
        self.ph = placeholders(self.p, self.res)

    def test_math_mode_aware(self):
        out, unknown = render("行列 {{A}} を変形。\n{{S1.after}}\n答え $\\det A = {{S3.value}}$、{{S1.ops}}", self.ph)
        self.assertEqual(unknown, [])
        self.assertIn("行列 $\\begin{pmatrix}", out)          # 文中は $…$
        self.assertIn("\n$$\\begin{pmatrix}1 & 2 & 3", out)     # 1行に単独なら $$…$$
        self.assertIn("$\\det A = -1$", out)                    # 数式の中は値だけ
        self.assertIn("2行 + 1行 × (−2)", out)

    def test_unknown_placeholder(self):
        _, unknown = render("{{S9.after}}", self.ph)
        self.assertEqual(unknown, ["S9.after"])

    def test_deterministic_template_passes_its_own_check(self):
        text = deterministic_calc_text(self.p, self.res)
        self.assertTrue(check_numbers(text, calc_allowed(self.p, self.res))["ok"], text)


class ClarifyLatexTests(unittest.TestCase):
    def test_unjson_latex(self):
        from v2.clarify import unjson_latex
        self.assertEqual(unjson_latex("$\x08oldsymbol{x}$ \text{a} \neq 0\nあ"), "$\\boldsymbol{x}$ \\text{a} \\neq 0\nあ")


if __name__ == "__main__":
    unittest.main()
