"""用語表と食い違う書き方の検査（実際の誤りと、正しい書き方の両方で）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from v2.rules import check, feedback  # noqa: E402

BAD = {
    "row_op_label": ["行の入れ替え（Ⅰ）や、ある行に別の行の定数倍を加える操作（Ⅲ）を行い", "行基本変形 Ⅰ（行の入れ替え）を行うと符号が反転します。",
                     "行の入れ替えや、1 行に他の行の倍数を加える操作（Ⅱ）"],
    "swap_det": ["行基本変形 Ⅰ と Ⅲ（行の入れ替え）を用いて並べます。\n\n$$A$$\nこの変形では行列式の値は変わりませんが、ランクは不変です。",
                 "行列式の値が変わらない操作（定理3.6(1),(3)）を用いて計算を楽にします。"],
    "triangular_def": ["行列を三角行列（対角成分以外が0）に変形し、対角成分の積を求めます。"],
    "pivot_direction": ["ピボットの位置が左下がりになっていることも確認します。"],
}
OK = [
    "行基本変形 Ⅰ（$i$ 行に $j$ 行の $k$ 倍を加える）は行列式の値を変えません。行基本変形 Ⅱ（$i$ 行を $k$ 倍する）は行列式を $k$ 倍にし、Ⅲ（行の入れ替え）は $-1$ 倍にします。",
    "1. Ⅰ: 2行 + 1行 $\\times (-2)$ を行うと",
    "行の入れ替え（Ⅲ）を行うたびに符号が $-1$ 倍になり、行を $k$ 倍（Ⅱ）すると行列式も $k$ 倍になります。",
    "2. **行の入れ替え（操作Ⅲ）** 3. **行の倍加（操作Ⅰ）**",
    "行を入れ替えると符号が変わります。他の行の定数倍を加えても行列式の値は変わりません。",
    "行の入れ替えや、ある行に別の行の定数倍を加える操作を行います。\n$$X$$\nこの操作で行列式の値は変わりません（定理3.6(1)）。",
    "三角行列は対角成分より下がすべて 0 の行列です。",
]


class RulesTests(unittest.TestCase):
    def test_bad_are_found(self):
        for rule, texts in BAD.items():
            for t in texts:
                self.assertIn(rule, [v["rule"] for v in check(t)], t)

    def test_ok_are_not_found(self):
        for t in OK:
            self.assertEqual(check(t), [], t)

    def test_feedback_lists_fix(self):
        fb = feedback(check(BAD["triangular_def"][0]))
        self.assertIn("対角行列", fb)


if __name__ == "__main__":
    unittest.main()
