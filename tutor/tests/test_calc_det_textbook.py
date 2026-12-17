"""行列式の既定の手順＝教科書の計算法（「行列式の計算法」例題3.2 の解き方）のテスト。"""
import json
import random
import sys
import unittest
from pathlib import Path

import sympy as sp

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc.engine import compute, compute_direct, normalize_value, shutdown_workers  # noqa: E402
from calc.schema import ExtractedProblem  # noqa: E402


def det(A, **kw):
    return compute_direct(ExtractedProblem(operation="det", matrices={"A": [[str(x) for x in r] for r in A]}, **kw))


def ints(A):
    return sp.Matrix([[sp.Rational(str(x)) for x in r] for r in A])


class DetTextbookTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutdown_workers()

    def assertSound(self, res, A):
        self.assertEqual(res.structured["det"], str(ints(A).det()))
        self.assertTrue(res.checks)
        for c in res.checks:
            self.assertTrue(c.ok, f"{c.method}: {c.detail}")
        n_low = len(res.structured["lowered"])
        self.assertEqual([c.method for c in res.checks].count("running_factor"), n_low)
        allowed = set(res.allowed_values)
        for st in res.steps:
            for row in (st.after or []):
                for x in row:
                    self.assertIn(normalize_value(x), allowed)
            if st.value is not None:
                self.assertIn(normalize_value(st.value), allowed)
        for low in res.structured["lowered"]:
            self.assertIn(low["factor"], allowed)
            self.assertIn(low["det"], allowed)
        json.dumps(res.structured)

    def test_example_3_2_1(self):
        A = [[1, 1, 1, 1], [1, 3, 3, 3], [1, 3, 5, 5], [1, 3, 5, 7]]
        res = det(A)
        self.assertSound(res, A)
        self.assertEqual(res.structured["det"], "8")
        self.assertEqual(res.structured["method"], "textbook")
        labels = [s.label for s in res.steps]
        self.assertEqual(labels, [
            "1列目の (1,1) 以外を0にする（Ⅰ）",
            "a₁₁ã₁₁ で次数を下げる（定理3.4）",
            "1行・2行・3行から共通因子 2 をくくり出す",
            "1列目の (1,1) 以外を0にする（Ⅰ）",
            "a₁₁ã₁₁ で次数を下げる（定理3.4）",
            "2次の行列式 ad − bc を計算する",
            "前に出した数を掛ける",
        ])
        s = res.steps
        self.assertEqual(s[0].ops, ["2行 + 1行 × (−1)", "3行 + 1行 × (−1)", "4行 + 1行 × (−1)"])
        self.assertEqual(s[1].after, [["2", "2", "2"], ["2", "4", "4"], ["2", "4", "6"]])
        self.assertEqual(s[2].ops[:3], ["1行から 2 をくくり出す（2 ↶ 1行）", "2行から 2 をくくり出す（2 ↶ 2行）", "3行から 2 をくくり出す（2 ↶ 3行）"])
        self.assertIn("2 × 2 × 2 = 8", s[2].ops[3])
        self.assertEqual(s[2].value, "8")
        self.assertEqual(s[2].after, [["1", "1", "1"], ["1", "2", "2"], ["1", "2", "3"]])
        self.assertEqual(s[3].ops, ["2行 + 1行 × (−1)", "3行 + 1行 × (−1)"])
        self.assertEqual(s[4].after, [["1", "1"], ["1", "2"]])
        self.assertEqual(s[4].value, "8")
        self.assertEqual(s[5].value, "1")
        self.assertEqual(s[6].ops, ["8 × 1 = 8"])
        self.assertEqual(res.structured["lowered"], [{"factor": "1", "size": 3, "det": "8"},
                                                     {"factor": "8", "size": 2, "det": "1"}])

    def test_3x3_minus_one(self):
        A = [[1, 2, 3], [2, 5, 3], [1, 0, 8]]
        res = det(A)
        self.assertSound(res, A)
        self.assertEqual(res.structured["det"], "-1")
        self.assertEqual([s.label for s in res.steps], [
            "1列目の (1,1) 以外を0にする（Ⅰ）", "a₁₁ã₁₁ で次数を下げる（定理3.4）", "2次の行列式 ad − bc を計算する"])
        self.assertEqual(res.steps[2].ops, ["1×5 − (−3)×(−2) = −1"])

    def test_zero_at_1_1_swaps_row_starting_with_1(self):
        A = [[0, 1, 2, 3], [3, 0, 1, 2], [2, 3, 0, 1], [1, 2, 3, 0]]        # 例題3.2 (2)
        res = det(A)
        self.assertSound(res, A)
        self.assertEqual(res.structured["det"], "-96")
        s0 = res.steps[0]
        self.assertEqual(s0.label, "(1,1) 成分を1にする（Ⅲ）。行列式の符号が変わる")
        self.assertEqual(s0.ops[0], "1行 ↔ 4行")
        self.assertEqual(s0.value, "-1")

    def test_singular(self):
        for A in ([[1, 2, 3], [4, 5, 6], [7, 8, 9]], [[1, 2, 3], [2, 4, 6], [1, 0, 1]],
                  [[1, 2, 0, 1], [0, 0, 0, 0], [2, 1, 1, 0], [1, 1, 1, 1]]):
            res = det(A)
            self.assertSound(res, A)
            self.assertEqual(res.structured["det"], "0")
            self.assertEqual(res.steps[-1].value, "0")

    def test_integer_route_without_fractions(self):
        A = [[2, 1, 3], [3, 4, 1], [5, 2, 6]]                 # (1,1)=2：2行 − 1行 で (2,1)=1 にしてから入れかえ
        res = det(A)
        self.assertSound(res, A)
        self.assertEqual(res.steps[0].ops, ["2行 + 1行 × (−1)"])
        self.assertIn("（Ⅲ）", res.steps[1].label)
        A = [[3, 1, 2], [6, 2, 5], [9, 4, 1]]                 # a₁₁=3 が1列目を割り切る：そのまま掃き出す
        res = det(A)
        self.assertSound(res, A)
        self.assertIn("(1,1) 成分 3 を前に出し", res.steps[1].ops[0])
        rng = random.Random(7)
        for _ in range(60):
            n = rng.choice([3, 4])
            A = [[rng.randint(-9, 9) for _ in range(n)] for _ in range(n)]
            res = det(A)
            self.assertSound(res, A)
            for st in res.steps:
                for row in st.after or []:
                    for x in row:
                        self.assertNotIn("/", x, f"{A}: 分数が出た（{st.label}）")

    def test_fractions_input(self):
        A = [["1/2", "1/3", "1"], ["2", "1", "0"], ["1", "1", "1"]]
        res = det(A)
        self.assertSound(res, A)
        self.assertEqual(res.structured["det"], "5/6")

    def test_hints_keep_old_methods(self):
        A = [[1, 2, 3], [2, 5, 3], [1, 0, 8]]
        for hint in ("triangular", "row_reduction"):
            res = det(A, method_hint=hint)
            self.assertEqual(res.structured["method"], "row_reduction")
            self.assertEqual(res.steps[0].ops, ["2行 − 2×1行", "3行 − 1行"])
            self.assertEqual(res.steps[-1].label, "対角成分を掛ける")
        self.assertEqual(det(A, method_hint="sarrus").structured["method"], "sarrus")
        self.assertEqual(det(A, method_hint="cofactor").structured["method"], "cofactor")
        self.assertEqual(det([[1, 2], [3, 4]]).structured["method"], "formula")

    def test_subprocess_matches(self):
        p = ExtractedProblem(operation="det", matrices={"A": [["1", "1", "1", "1"], ["1", "3", "3", "3"],
                                                              ["1", "3", "5", "5"], ["1", "3", "5", "7"]]})
        a = compute_direct(p).model_dump(exclude={"elapsed_ms"})
        b = compute(p, timeout_s=30.0).model_dump(exclude={"elapsed_ms"})
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
