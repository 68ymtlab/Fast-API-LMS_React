"""計算エンジンに足した4つの操作（lu・gram_schmidt・cayley_hamilton・jordan）のテスト。"""
import json
import sys
import unittest
from pathlib import Path

import sympy as sp

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc._common import parse_entry  # noqa: E402
from calc.engine import compute, compute_direct, normalize_value, shutdown_workers  # noqa: E402
from calc.schema import CalcResult, ExtractedProblem  # noqa: E402


def P(operation, **kw):
    return ExtractedProblem(operation=operation, **kw)


def M(rows):
    return sp.Matrix([[parse_entry(x) for x in r] for r in rows])


def flat(x):
    if isinstance(x, list):
        for y in x:
            yield from flat(y)
    elif x is not None:
        yield x


class _Base(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        shutdown_workers()

    def run_op(self, op, special="none", **kw) -> CalcResult:
        prob = P(op, **kw)
        res = compute_direct(prob)
        self.assertEqual(res.operation, op)
        self.assertEqual(res.special_case, special, res.answer)
        self.assertTrue(res.checks, "検算がない")
        for c in res.checks:
            self.assertTrue(c.ok, f"{c.method}: {c.detail}")
        json.dumps(res.structured)                       # sympy の値が混ざっていない
        json.dumps(res.model_dump())
        for st in res.steps:
            for mat in (st.before, st.after):
                for x in flat(mat or []):
                    self.assertIsInstance(x, str)
        allowed = set(res.allowed_values)
        for st in res.steps:
            for x in flat(st.after or []):
                self.assertIn(normalize_value(x), allowed, f"手順の成分 {x} が allowed_values に無い")
        # 別プロセスでも同じ結果
        sub = compute(prob, timeout_s=30.0)
        a, b = res.model_dump(exclude={"elapsed_ms"}), sub.model_dump(exclude={"elapsed_ms"})
        self.assertEqual(a, b)
        return res

    def assertAllowed(self, res, values):
        allowed = set(res.allowed_values)
        for v in flat(values):
            self.assertIn(normalize_value(str(v)), allowed, f"{v} が allowed_values に無い")


class LUTest(_Base):
    def test_3x3(self):
        A = [["2", "1", "1"], ["4", "3", "3"], ["8", "7", "9"]]
        res = self.run_op("lu", matrices={"A": A})
        st = res.structured
        self.assertEqual(st["L"], [["1", "0", "0"], ["2", "1", "0"], ["4", "3", "1"]])
        self.assertEqual(st["U"], [["2", "1", "1"], ["0", "1", "1"], ["0", "0", "2"]])
        self.assertEqual(M(st["L"]) * M(st["U"]), M(A))
        s1 = res.steps[0]
        self.assertEqual(s1.label, "1列目の (2,1)・(3,1) 成分を0にする（Ⅰ）")
        self.assertEqual(s1.ops, ["2行 − 2×1行", "3行 − 4×1行"])
        self.assertEqual(s1.after, [["2", "1", "1"], ["0", "1", "1"], ["0", "3", "5"]])
        self.assertEqual(res.steps[1].label, "2列目の (3,2) 成分を0にする（Ⅰ）")
        self.assertEqual(res.steps[-1].label, "倍率を並べて L をつくる")
        self.assertEqual(res.steps[-1].after, st["L"])
        self.assertEqual({c.method for c in res.checks}, {"LU=A", "sympy_LU"})
        self.assertAllowed(res, [st["L"], st["U"]])
        self.assertIn("L = ", res.answer_latex)

    def test_fractions_4x4(self):
        A = [["2", "1", "0", "1"], ["1", "3", "1", "0"], ["0", "1", "4", "2"], ["3", "0", "1", "5"]]
        res = self.run_op("lu", matrices={"A": A})
        L, U = M(res.structured["L"]), M(res.structured["U"])
        self.assertEqual(L * U, M(A))
        self.assertTrue(all(L[i, j] == 0 for i in range(4) for j in range(i + 1, 4)))
        self.assertTrue(all(U[i, j] == 0 for i in range(4) for j in range(i)))
        self.assertIn("1/2", res.allowed_values)
        self.assertAllowed(res, [res.structured["L"], res.structured["U"]])

    def test_singular_still_factors(self):
        res = self.run_op("lu", matrices={"A": [["1", "2"], ["2", "4"]]})
        self.assertEqual(res.structured["U"], [["1", "2"], ["0", "0"]])

    def test_needs_pivoting(self):
        res = self.run_op("lu", special="needs_pivoting", matrices={"A": [["1", "2", "3"], ["2", "4", "7"], ["1", "5", "2"]]})
        self.assertIsNone(res.structured["L"])
        self.assertEqual(res.structured["zero_pivot"], [2, 2])
        self.assertIn("入れかえ", res.answer)
        self.assertEqual(res.steps[0].label, "1列目の (2,1)・(3,1) 成分を0にする（Ⅰ）")

    def test_needs_pivoting_first_column(self):
        res = self.run_op("lu", special="needs_pivoting", matrices={"A": [["0", "1"], ["1", "1"]]})
        self.assertEqual(res.structured["swap_with"], 2)

    def test_limits(self):
        r = compute_direct(P("lu", matrices={"A": [["1"] * 5 for _ in range(5)]}))
        self.assertEqual(r.special_case, "too_large")
        r = compute_direct(P("lu", matrices={"A": [["1", "2", "3"], ["4", "5", "6"]]}))
        self.assertEqual(r.special_case, "not_square")


class GramSchmidtTest(_Base):
    V3 = [["1", "1", "0"], ["1", "0", "1"], ["0", "1", "1"]]

    def test_three_vectors(self):
        res = self.run_op("gram_schmidt", matrices={"vectors": self.V3})
        u = res.structured["u"]
        self.assertEqual(u, [["1", "1", "0"], ["1/2", "-1/2", "1"], ["-2/3", "2/3", "2/3"]])
        labels = [s.label for s in res.steps]
        self.assertEqual(labels[0], "u1 = v1 とおく")
        self.assertIn("u2 をつくるのに使う内積を計算する", labels)
        self.assertIn("v3 から u1・u2 の方向の成分を引いて u3 をつくる", labels)
        ip_step = res.steps[1]
        self.assertIn("(v2, u1) = 1", ip_step.value)
        self.assertIn("(u1, u1) = 2", ip_step.value)
        self.assertEqual({c.method for c in res.checks}, {"orthogonal", "span"})
        self.assertNotIn("e", res.structured)
        self.assertAllowed(res, [u, "1/3", "3/2"])

    def test_normalize(self):
        res = self.run_op("gram_schmidt", matrices={"vectors": self.V3}, params={"normalize": "1"})
        E = [[parse_entry(x) for x in e] for e in res.structured["e"]]
        for i in range(3):
            for j in range(3):
                self.assertEqual(sp.simplify(sum(a * b for a, b in zip(E[i], E[j]))), 1 if i == j else 0)
        self.assertIn("unit_length", {c.method for c in res.checks})
        self.assertIn("正規化", res.steps[-1].label)
        self.assertAllowed(res, [res.structured["e"], res.structured["norms"]])

    def test_two_vectors_in_r4(self):
        res = self.run_op("gram_schmidt", matrices={"vectors": [["1", "0", "1", "0"], ["2", "1", "0", "1"]]})
        self.assertEqual(res.structured["u"][1], ["1", "1", "-1", "1"])

    def test_dependent(self):
        res = self.run_op("gram_schmidt", special="not_independent",
                          matrices={"vectors": [["1", "0", "1"], ["0", "1", "1"], ["1", "1", "2"]]})
        self.assertEqual(res.structured["zero_at"], 3)
        self.assertFalse(res.structured["independent"])
        self.assertIn("u3 が零ベクトル", res.answer)
        self.assertEqual(res.steps[-1].after, [["0", "0", "0"]])

    def test_limits(self):
        r = compute_direct(P("gram_schmidt", matrices={"vectors": [["1", "0", "0", "0", "0"], ["0", "1", "0", "0", "0"]]}))
        self.assertEqual(r.special_case, "too_large")
        r = compute_direct(P("gram_schmidt", matrices={"vectors": [["1", "0"]]}))
        self.assertEqual(r.special_case, "unsupported")


class CayleyHamiltonTest(_Base):
    def _check_poly(self, res, A):
        n = len(A)
        lam = sp.Symbol("λ")
        pol = parse_entry_lambda(res.structured["char_poly"], lam)
        self.assertEqual(sp.expand(pol - (M(A) - lam * sp.eye(n)).det()), 0)
        self.assertTrue(all(x == "0" for x in flat(res.structured["p_of_A"])))
        self.assertTrue(res.structured["is_zero"])
        self.assertEqual({c.method for c in res.checks}, {"sympy_charpoly", "p(A)=O"})

    def test_2x2(self):
        A = [["1", "2"], ["3", "4"]]
        res = self.run_op("cayley_hamilton", matrices={"A": A})
        self._check_poly(res, A)
        self.assertEqual(res.structured["coefficients"], ["1", "-5", "-2"])
        self.assertIn("p(A) = A² − 5A − 2E = O", res.answer)
        labels = [s.label for s in res.steps]
        self.assertIn("A² = AA を計算する", labels)
        self.assertEqual(labels[-1], "すべての項を足すと零行列 O になる")
        self.assertAllowed(res, [res.structured["powers"], "-5", "-2", "22"])

    def test_3x3_odd_sign(self):
        A = [["2", "1", "0"], ["0", "1", "-1"], ["1", "0", "3"]]
        res = self.run_op("cayley_hamilton", matrices={"A": A})
        self._check_poly(res, A)
        self.assertEqual(res.structured["coefficients"][0], "-1")      # |A − λE| は −λ³ から
        self.assertIn("−A³ + 6A² − 11A + 5E", res.answer)
        self.assertIn("A³ = A²A を計算する", [s.label for s in res.steps])
        self.assertAllowed(res, [res.structured["powers"], res.structured["coefficients"]])

    def test_zero_coefficient_terms(self):
        A = [["0", "1"], ["-1", "0"]]
        res = self.run_op("cayley_hamilton", matrices={"A": A})
        self._check_poly(res, A)
        self.assertIn("A² + E", res.answer)

    def test_limits(self):
        r = compute_direct(P("cayley_hamilton", matrices={"A": [["1"] * 4 for _ in range(4)]}))
        self.assertEqual(r.special_case, "too_large")
        r = compute_direct(P("cayley_hamilton", matrices={"A": [["1", "2"]]}))
        self.assertEqual(r.special_case, "not_square")


def parse_entry_lambda(s, lam):
    return sp.sympify(s, locals={"λ": lam})


class JordanTest(_Base):
    def _check(self, res, A):
        Pm, J = M(res.structured["P"]), M(res.structured["J"])
        self.assertNotEqual(Pm.det(), 0)
        self.assertEqual((Pm.inv() * M(A) * Pm).applyfunc(sp.simplify), J)
        self.assertTrue({"det_P", "P^{-1}AP=J", "sympy_jordan_form"} <= {c.method for c in res.checks})
        self.assertAllowed(res, [res.structured["P"], res.structured["J"]])

    def test_2x2_one_block(self):
        A = [["3", "1"], ["-1", "1"]]
        res = self.run_op("jordan", matrices={"A": A})
        self._check(res, A)
        self.assertEqual(res.structured["J"], [["2", "1"], ["0", "2"]])
        self.assertFalse(res.structured["diagonalizable"])
        self.assertEqual(res.structured["blocks"], [{"value": "2", "size": 2}])
        labels = [s.label for s in res.steps]
        self.assertIn("(A − 2E)x = (1, −1) を解いて一般化固有ベクトルを求める", labels)

    def test_3x3_block_2_plus_distinct(self):
        A = [["1", "1", "0"], ["0", "1", "0"], ["0", "0", "2"]]
        res = self.run_op("jordan", matrices={"A": A})
        self._check(res, A)
        self.assertEqual(res.structured["J"], [["1", "1", "0"], ["0", "1", "0"], ["0", "0", "2"]])

    def test_3x3_single_block_of_3(self):
        A = [["2", "1", "0"], ["0", "2", "1"], ["0", "0", "2"]]
        res = self.run_op("jordan", matrices={"A": A})
        self._check(res, A)
        self.assertEqual(res.structured["blocks"], [{"value": "2", "size": 3}])
        self.assertEqual(sum(s.label.endswith("を解いて一般化固有ベクトルを求める") for s in res.steps), 2)

    def test_3x3_blocks_2_and_1(self):
        A = [["4", "-1", "1"], ["1", "2", "1"], ["0", "0", "3"]]
        res = self.run_op("jordan", matrices={"A": A})
        self._check(res, A)
        self.assertEqual(res.structured["blocks"], [{"value": "3", "size": 2}, {"value": "3", "size": 1}])

    def test_diagonalizable(self):
        A = [["1", "2"], ["2", "1"]]
        res = self.run_op("jordan", matrices={"A": A})
        self._check(res, A)
        self.assertTrue(res.structured["diagonalizable"])
        self.assertEqual(res.structured["J"], [["-1", "0"], ["0", "3"]])
        self.assertTrue(any("対角" in s.label for s in res.steps))

    def test_complex(self):
        res = self.run_op("jordan", special="complex_eigen", matrices={"A": [["0", "-1"], ["1", "0"]]})
        self.assertNotIn("J", res.structured)
        self.assertIn("複素数", res.answer)

    def test_limits(self):
        r = compute_direct(P("jordan", matrices={"A": [["1"] * 4 for _ in range(4)]}))
        self.assertEqual(r.special_case, "too_large")
        r = compute_direct(P("jordan", matrices={"A": [["1", "2"], ["3", "4"], ["5", "6"]]}))
        self.assertEqual(r.special_case, "not_square")


if __name__ == "__main__":
    unittest.main()
