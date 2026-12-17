"""縦棒で囲んだ行列（|[[1,2],[3,4]]| は？）は、聞き返さずに行列式として計算する。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.parse_text import bar_determinant, scan, try_parse  # noqa: E402
from v2.router import rule_route  # noqa: E402

M = "[[1,2],[3,4]]"


class BarDeterminantTests(unittest.TestCase):
    def test_bars_alone_is_determinant(self):
        for q in (f"|{M}| は？", f"|{M}|", f"| {M} | の値は？", f"|{M}| を計算して", f"|{M}| を求めてください。",
                  f"|{M}| っていくつ？", f"$|{M}|$ は？", f"|{M}| = ?", f"｜{M}｜ は？", "|[1 2; 3 4]| は？",
                  r"$\begin{vmatrix}1&2\\3&4\end{vmatrix}$ は？", r"\left|\begin{array}{cc}1&2\\3&4\end{array}\right| は？"):
            with self.subTest(q):
                self.assertEqual(rule_route(q), {"route": "calc", "reason": "bar_determinant", "operations": ["det"]})
                p = try_parse(q)
                self.assertEqual((p.operation, list(p.matrices.values())), ("det", [[["1", "2"], ["3", "4"]]]))

    def test_other_bars_are_not(self):
        for q in (f"{M} は？", "|a| は？", "a = (1,2) のとき |a| は？", "|A| は？", f"A = {M} のとき |A| は？",
                  f"||{M}|| は？", rf"\|{M}\| は？", r"\begin{Vmatrix}1&2\\3&4\end{Vmatrix} は？",
                  f"{{x | {M}x = 0}} は？", f"|{M} は？", f"|{M}{M}| は？"):
            with self.subTest(q):
                self.assertFalse(bar_determinant(q))
                self.assertNotEqual((rule_route(q) or {}).get("reason"), "bar_determinant")

    def test_other_question_about_the_determinant(self):
        """元の行列式を答えると誤りになる問い・説明の問いは、これまでどおりの経路へ。"""
        for q in (f"|{M}| の 1 行目を 2 倍すると？", f"3|{M}| は？", f"|{M}|^2 は？", f"|{M}|² は？", f"|{M}| + 1 は？",
                  f"|{M}| はなぜ −2？", f"|{M}| と |[[3,4],[1,2]]| は同じ？", f"|{M}| は 0 ？", f"|{M}| = −2 ？",
                  f"-|{M}| は？", f"|{M}| の転置は？", f"|{M}| の意味は？"):
            with self.subTest(q):
                self.assertFalse(bar_determinant(q))

    def test_shape_and_entries(self):
        for q in ("|[[1,2,3],[4,5,6]]| は？", "|[[5]]| は？", "|[[a,b],[c,d]]| は？"):
            with self.subTest(q):
                self.assertFalse(bar_determinant(q))

    def test_letters_go_to_the_expression_tool(self):
        from v2 import calc_tools as CTL
        for q, want in (("|[[1,a,b+c],[1,b,c+a],[1,c,a+b]]| を求めて", "= 0"), ("|[[a,b],[c,d]]| は？", "a d - b c"),
                        ("|[[x,1],[1,x]]| を計算して", "x^{2} - 1")):
            with self.subTest(q):
                rr = rule_route(q)
                self.assertEqual(rr["reason"], "bar_determinant_symbolic")
                out = CTL.run({"tool": "matrix_expr", "args": {"matrices": {"A": rr["matrix"]}, "expr": "|A|"}})
                self.assertTrue(out.ok)
                self.assertIn(want, out.text())
        for q in ("|[[a+1,2],[3,a]]| = 0 になる a を求めて", "|[[a,b],[c,d]]| を因数分解した形で求めて",
                  "|[[cosθ,−sinθ],[sinθ,cosθ]]| は？", "[[a,b],[c,d]] は？"):
            with self.subTest(q):
                self.assertNotEqual((rule_route(q) or {}).get("reason"), "bar_determinant_symbolic")

    def test_j150(self):
        q = "|[[1,2,0,5,1],[0,1,3,2,0],[2,0,1,−1,4],[0,0,0,2,3],[0,0,0,1,4]]| は？"
        self.assertTrue(scan(q).matrices[0].bars)
        self.assertEqual(rule_route(q)["operations"], ["det"])
        from calc.engine import compute
        self.assertEqual(str(compute(try_parse(q)).structured["det"]), "65")


if __name__ == "__main__":
    unittest.main()
