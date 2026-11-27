import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import mathtext as MT  # noqa: E402


class TestMathText(unittest.TestCase):
    def test_japanese_in_inline_math(self):
        self.assertEqual(MT.tidy("式が $0x + 0y = (0でない数)$ になる"), r"式が $0x + 0y = (0\text{でない数})$ になる")

    def test_existing_text_kept(self):
        s = r"$c \ne 0 \text{ のとき}$"
        self.assertEqual(MT.tidy(s), s)

    def test_no_math_unchanged(self):
        self.assertEqual(MT.tidy("日本語だけの文。"), "日本語だけの文。")

    def test_display_math(self):
        self.assertIn(r"\text{解なし}", MT.tidy("$$x = 解なし$$"))

    def test_thin_det_example_replaced(self):
        from calc.schema import ExtractedProblem
        from v2 import worked_example as WE
        p = ExtractedProblem(operation="det", matrices={"A": [["1", "2"], ["3", "4"]]})
        self.assertIsNotNone(WE.trivial_reason(p))
        p = ExtractedProblem(operation="det", matrices={"A": [["1", "2"], ["2", "1"]]})
        self.assertIsNone(WE.trivial_reason(p))
        p = ExtractedProblem(operation="det", matrices={"A": [["1", "2"], ["2", "4"]]})
        self.assertIsNone(WE.trivial_reason(p))

    def test_plain_math(self):
        self.assertEqual(MT.tidy("$Ax = \\lambda x$ です"), "$Ax = \\lambda x$ です")


if __name__ == "__main__":
    unittest.main()
