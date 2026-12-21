import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import sympy as sp

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc import engine  # noqa: E402
from calc.engine import compute, compute_direct, normalize_value  # noqa: E402
from calc.schema import CalcResult, ExtractedProblem  # noqa: E402


def P(operation, **kw):
    return ExtractedProblem(operation=operation, **kw)


def numbers_in_steps(res: CalcResult):
    vals = []
    for st in res.steps:
        for M in (st.before, st.after):
            for row in M or []:
                vals.extend(row)
        if st.value is not None and re.fullmatch(r"-?\d+(/\d+)?", st.value):
            vals.append(st.value)
    return vals


class DetTest(unittest.TestCase):
    def test_textbook_3x3_default(self):
        res = compute_direct(P("det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]}))
        self.assertEqual(res.special_case, "none")
        self.assertEqual(res.structured["det"], "-1")
        self.assertEqual(res.structured["method"], "textbook")
        s1, s2, s3 = res.steps
        self.assertEqual(s1.label, "1列目の (1,1) 以外を0にする（Ⅰ）")
        self.assertEqual(s1.ops, ["2行 + 1行 × (−2)", "3行 + 1行 × (−1)"])
        self.assertEqual(s2.label, "a₁₁ã₁₁ で次数を下げる（定理3.4）")
        self.assertEqual(s2.after, [["1", "-3"], ["-2", "5"]])
        self.assertEqual(s3.value, "-1")
        self.assertTrue(res.checks and all(c.ok for c in res.checks))

    def test_triangular_hint_3x3_row_reduction(self):
        res = compute_direct(P("det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]},
                               method_hint="triangular"))
        self.assertEqual(res.special_case, "none")
        self.assertEqual(res.structured["det"], "-1")
        s1, s2, s3 = res.steps
        self.assertIn("1列目の (2,1)・(3,1) 成分を0にする", s1.label)
        self.assertEqual(s1.ops, ["2行 − 2×1行", "3行 − 1行"])
        self.assertEqual(s1.after[1], ["0", "1", "-3"])
        self.assertEqual(s1.after[2], ["0", "-2", "5"])
        self.assertIn("(3,2) 成分を0にする", s2.label)
        self.assertEqual(s2.ops, ["3行 + 2×2行"])
        self.assertEqual(s2.after[2], ["0", "0", "-1"])
        self.assertEqual(s3.value, "-1")
        self.assertIn("1 × 1 × (−1) = −1", s3.ops[0])
        self.assertTrue(res.checks and all(c.ok for c in res.checks))
        self.assertIn("cofactor_expansion", [c.method for c in res.checks])
        self.assertIn("−1", res.answer)

    def test_similar_problem_det_is_3(self):
        res = compute_direct(P("det", matrices={"A": [["1", "1", "2"], ["2", "3", "5"], ["1", "0", "4"]]}))
        self.assertEqual(res.structured["det"], "3")

    def test_sarrus_and_cofactor_hints(self):
        A = [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]
        sar = compute_direct(P("det", matrices={"A": A}, method_hint="sarrus"))
        self.assertEqual(sar.structured["det"], "-1")
        self.assertEqual(sar.structured["method"], "sarrus")
        self.assertEqual([s.value for s in sar.steps], ["46", "47", "-1"])
        cof = compute_direct(P("det", matrices={"A": A}, method_hint="cofactor"))
        self.assertEqual(cof.structured["det"], "-1")
        self.assertEqual(cof.structured["method"], "cofactor")

    def test_2x2_formula_and_zero_pivot_swap(self):
        res = compute_direct(P("det", matrices={"A": [["0.5", "1/3"], ["-2", "−1"]]}))
        self.assertEqual(res.structured["det"], "1/6")
        self.assertEqual(len(res.steps), 1)
        res = compute_direct(P("det", matrices={"A": [["0", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]}))
        self.assertEqual(res.structured["det"], str(sp.Matrix([[0, 2, 3], [2, 5, 3], [1, 0, 8]]).det()))
        self.assertEqual(res.steps[0].ops[0], "1行 ↔ 3行")      # 先頭が1の行と入れかえる（教科書の計算法）
        self.assertIn("符号", res.steps[0].label)
        res = compute_direct(P("det", matrices={"A": [["0", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]},
                               method_hint="triangular"))
        self.assertEqual(res.steps[0].ops, ["1行 ↔ 2行"])
        self.assertIn("符号", res.steps[0].label)

    def test_4x4_row_reduction(self):
        A = [["1", "2", "0", "1"], ["0", "0", "1", "2"], ["2", "1", "1", "0"], ["1", "1", "1", "1"]]
        res = compute_direct(P("det", matrices={"A": A}))
        self.assertEqual(res.structured["det"], str(sp.Matrix(A).applyfunc(sp.Integer).det()))
        self.assertTrue(all(c.ok for c in res.checks))

    def test_symbolic_det(self):
        res = compute_direct(P("det", matrices={"A": [["1", "a"], ["a", "1"]]}))
        self.assertEqual(sp.simplify(sp.sympify(res.structured["det"]) - (1 - sp.Symbol("a") ** 2)), 0)

    def test_not_square(self):
        res = compute_direct(P("det", matrices={"A": [["1", "2", "3"], ["4", "5", "6"]]}))
        self.assertEqual(res.special_case, "not_square")
        self.assertIn("正方行列ではない", res.answer)
        self.assertEqual(res.steps, [])


class InverseTest(unittest.TestCase):
    def test_no_inverse(self):
        res = compute_direct(P("inverse", matrices={"A": [["1", "2"], ["2", "4"]]}))
        self.assertEqual(res.special_case, "no_inverse")
        self.assertIn("|A| = 0", res.answer)
        self.assertEqual(res.steps[-1].value, "0")
        self.assertIsNone(res.structured["inverse"])

    def test_gauss_jordan_3x3_with_swap(self):
        A = [["0", "1", "2"], ["1", "0", "3"], ["4", "-3", "8"]]
        res = compute_direct(P("inverse", matrices={"A": A}))
        want = sp.Matrix(A).applyfunc(sp.Integer).inv()
        self.assertEqual(res.structured["inverse"], [[str(x) for x in want.row(i)] for i in range(3)])
        self.assertEqual(res.steps[1].ops, ["1行 ↔ 2行"])
        self.assertTrue(res.checks[0].ok)
        self.assertEqual(res.checks[0].method, "A·A^{-1}=E")

    def test_2x2_has_formula_step(self):
        res = compute_direct(P("inverse", matrices={"A": [["1", "2"], ["3", "4"]]}))
        self.assertEqual(res.structured["inverse"], [["-2", "1"], ["3/2", "-1/2"]])
        self.assertIn("公式", res.steps[-1].label)


class SolveTest(unittest.TestCase):
    def test_textbook_system(self):
        A = [["1", "3", "5"], ["3", "7", "11"], ["-1", "4", "7"]]
        b = ["6", "16", "-3"]
        res = compute_direct(P("solve", matrices={"A": A}, vectors={"b": b}))
        x, y, z = sp.symbols("x y z")
        sol = sp.solve([x + 3 * y + 5 * z - 6, 3 * x + 7 * y + 11 * z - 16, -x + 4 * y + 7 * z + 3], [x, y, z])
        self.assertEqual(res.special_case, "none")
        self.assertEqual(res.structured["solution"]["type"], "unique")
        self.assertEqual(res.structured["solution"]["particular"], [str(sol[x]), str(sol[y]), str(sol[z])])
        self.assertTrue(res.checks[0].ok)
        # 掃き出し法の順：(1,1) を使って1列目を0 → (2,2) を1 → 2列目を0 …
        self.assertIn("1列目", res.steps[1].label)
        self.assertIn("(2,2) 成分を1にする", res.steps[2].label)
        # 拡大係数行列での入力も同じ答え
        res2 = compute_direct(P("solve", matrices={"Ab": [r + [c] for r, c in zip(A, b)]}))
        self.assertEqual(res2.structured["solution"], res.structured["solution"])

    def test_no_solution(self):
        res = compute_direct(P("solve", matrices={"A": [["1", "1"], ["2", "2"]]}, vectors={"b": ["1", "3"]}))
        self.assertEqual(res.special_case, "no_solution")
        self.assertEqual(res.structured["solution"]["type"], "none")
        self.assertEqual(res.structured["solution"]["row"], 2)
        self.assertEqual(res.steps[-1].value, "0 = 1")
        self.assertIn("0 = 1", res.answer)

    def test_infinite_solutions(self):
        res = compute_direct(P("solve", matrices={"A": [["1", "1"], ["2", "2"]]}, vectors={"b": ["1", "2"]}))
        self.assertEqual(res.special_case, "infinite_solutions")
        sol = res.structured["solution"]
        self.assertEqual(sol["type"], "infinite")
        self.assertEqual(sol["expressions"], {"x": "1 - t", "y": "t"})
        self.assertEqual(sol["particular"], ["1", "0"])
        self.assertEqual(sol["basis"], [["-1", "1"]])
        self.assertIn("x = 1 − t, y = t", res.answer)
        self.assertTrue(res.checks[0].ok)

    def test_symbolic_cases(self):
        res = compute_direct(P("solve", matrices={"A": [["1", "a"], ["a", "1"]]}, vectors={"b": ["1", "1"]}))
        self.assertEqual(res.structured["cases"]["a = -1"]["type"], "none")
        self.assertEqual(res.structured["cases"]["a = 1"]["type"], "infinite")


class RankTest(unittest.TestCase):
    def test_rank_and_rref(self):
        A = [["1", "2", "3"], ["2", "4", "6"], ["1", "0", "1"]]
        res = compute_direct(P("rank", matrices={"A": A}))
        self.assertEqual(res.structured["rank"], 2)
        rr = compute_direct(P("rref", matrices={"A": A}))
        want, _ = sp.Matrix(A).applyfunc(sp.Integer).rref()
        self.assertEqual(rr.structured["rref"], [[str(x) for x in want.row(i)] for i in range(3)])
        self.assertTrue(all(c.ok for c in rr.checks))

    def test_symbolic_rank_cases(self):
        res = compute_direct(P("rank", matrices={"A": [["1", "a"], ["a", "1"]]}))
        self.assertEqual(res.structured["rank"], 2)
        self.assertEqual(res.structured["cases"], {"a = -1": 1, "a = 1": 1})


class EigenTest(unittest.TestCase):
    def test_textbook_example(self):
        res = compute_direct(P("eigen", matrices={"A": [["1", "1"], ["4", "1"]]}))
        self.assertEqual(res.special_case, "none")
        self.assertEqual(res.structured["eigenvalues"], {"-1": 1, "3": 1})
        self.assertEqual(res.structured["eigenvectors"], {"-1": [["1", "-2"]], "3": [["1", "2"]]})
        self.assertEqual(res.structured["char_poly"], "λ**2 - 2*λ - 3")
        self.assertTrue(all(c.ok for c in res.checks))
        self.assertIn("(A + E)x = 0", res.steps[3].label)
        self.assertIn("(A − 3E)x = 0", res.steps[4].label)

    def test_complex(self):
        res = compute_direct(P("eigen", matrices={"A": [["0", "-1"], ["1", "0"]]}))
        self.assertEqual(res.special_case, "complex_eigen")
        self.assertEqual(set(res.structured["eigenvalues"]), {"I", "-I"})
        self.assertIn("i", res.answer)
        self.assertTrue(all(c.ok for c in res.checks))

    def test_not_factorable(self):
        res = compute_direct(P("eigen", matrices={"A": [["1", "2"], ["3", "4"]]}))
        self.assertEqual(res.special_case, "not_factorable")
        self.assertEqual(sorted(res.structured["approx"].values()), ["-0.3723", "5.3723"])

    def test_repeated_eigenvalue_two_vectors(self):
        res = compute_direct(P("eigen", matrices={"A": [["2", "0", "0"], ["0", "2", "0"], ["0", "0", "3"]]}))
        self.assertEqual(res.structured["eigenvalues"], {"2": 2, "3": 1})
        self.assertEqual(len(res.structured["eigenvectors"]["2"]), 2)


class DiagonalizeTest(unittest.TestCase):
    def test_diagonalize(self):
        res = compute_direct(P("diagonalize", matrices={"A": [["1", "1"], ["4", "1"]]}))
        self.assertEqual(res.structured["P"], [["1", "1"], ["-2", "2"]])
        self.assertEqual(res.structured["D"], [["-1", "0"], ["0", "3"]])
        self.assertTrue(res.checks[-1].ok)
        self.assertEqual(res.checks[-1].method, "P^{-1}AP=D")

    def test_not_diagonalizable(self):
        res = compute_direct(P("diagonalize", matrices={"A": [["1", "1"], ["0", "1"]]}))
        self.assertEqual(res.special_case, "not_diagonalizable")
        self.assertEqual(res.structured["algebraic"], {"1": 2})
        self.assertEqual(res.structured["geometric"], {"1": 1})
        self.assertIn("重複度 2", res.answer)
        self.assertIn("次元は 1", res.answer)


class SmallOpsTest(unittest.TestCase):
    def test_power(self):
        res = compute_direct(P("power", matrices={"A": [["1", "1"], ["0", "1"]]}, params={"n": "3"}))
        self.assertEqual(res.structured["power"], [["1", "3"], ["0", "1"]])
        res = compute_direct(P("power", matrices={"A": [["1", "1"], ["4", "1"]]}, params={"n": "n"}))
        self.assertTrue(res.checks[0].ok)

    def test_product_transpose(self):
        res = compute_direct(P("product", matrices={"A": [["1", "2"], ["3", "4"]], "B": [["5", "6"], ["7", "8"]]}))
        self.assertEqual(res.structured["product"], [["19", "22"], ["43", "50"]])
        # 1 段にまとめ、成分ごとの式は小さな段に（段の ops に (1,1) 成分の値を書くと、ヒントで答えの成分が見えた）
        self.assertEqual(len(res.steps), 1)
        self.assertEqual(res.steps[0].ops, [])
        self.assertEqual([(d["expr"], d["value"]) for d in res.steps[0].detail][:1], [("1 \\times 5 + 2 \\times 7", "19")])
        self.assertEqual(len(res.steps[0].detail), 4)
        bad = compute_direct(P("product", matrices={"A": [["1", "2"]], "B": [["5", "6"]]}))
        self.assertEqual(bad.structured.get("error"), "size_mismatch")
        res = compute_direct(P("transpose", matrices={"A": [["1", "2", "3"], ["4", "5", "6"]]}))
        self.assertEqual(res.structured["transpose"], [["1", "4"], ["2", "5"], ["3", "6"]])

    def test_independence(self):
        res = compute_direct(P("independence", matrices={"vectors": [["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"]]}))
        self.assertFalse(res.structured["independent"])
        self.assertEqual(res.structured["combination"], ["1", "-2", "1"])
        self.assertTrue(all(c.ok for c in res.checks))
        res = compute_direct(P("independence", matrices={"vectors": [["1", "0"], ["1", "1"]]}))
        self.assertTrue(res.structured["independent"])

    def test_inner_cross_norm(self):
        v = {"a": ["1", "2", "3"], "b": ["4", "5", "6"]}
        self.assertEqual(compute_direct(P("inner", vectors=v)).structured["inner"], "32")
        cr = compute_direct(P("cross", vectors=v))
        self.assertEqual(cr.structured["cross"], ["-3", "6", "-3"])
        self.assertTrue(cr.checks[0].ok)
        nm = compute_direct(P("norm", vectors={"a": ["1", "2", "3"]}))
        self.assertEqual(nm.structured["norm"], "sqrt(14)")
        self.assertIn("3.7417", nm.answer)


class SpecialTest(unittest.TestCase):
    def test_too_large(self):
        A = [[str((i * j) % 5 + (1 if i == j else 0)) for j in range(7)] for i in range(7)]
        res = compute_direct(P("det", matrices={"A": A}))
        self.assertEqual(res.special_case, "too_large")
        self.assertEqual(res.steps, [])
        self.assertEqual(res.structured["det"], str(sp.Matrix(A).applyfunc(sp.Integer).det()))
        ev = compute_direct(P("eigen", matrices={"A": A}))
        self.assertEqual(ev.special_case, "too_large")
        self.assertIn("数値近似", ev.answer)
        self.assertEqual(len(ev.structured["eigenvalues_approx"]), 7)

    def test_symbols_rejected_outside_det_rank_solve(self):
        res = compute_direct(P("inverse", matrices={"A": [["1", "a"], ["0", "1"]]}))
        self.assertEqual(res.special_case, "unsupported")
        self.assertIn("文字", res.answer)

    def test_unsupported_and_missing(self):
        self.assertEqual(compute_direct(P("unsupported")).special_case, "unsupported")
        res = compute_direct(P("det"))
        self.assertEqual(res.special_case, "unsupported")
        self.assertEqual(res.structured["error"], "missing_object")

    def test_allowed_values_cover_steps(self):
        problems = [
            P("det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]}),
            P("inverse", matrices={"A": [["0", "1", "2"], ["1", "0", "3"], ["4", "-3", "8"]]}),
            P("solve", matrices={"A": [["1", "3", "5"], ["3", "7", "11"], ["-1", "4", "7"]]}, vectors={"b": ["6", "16", "-3"]}),
            P("eigen", matrices={"A": [["1", "1"], ["4", "1"]]}),
        ]
        for p in problems:
            res = compute_direct(p)
            allowed = set(res.allowed_values)
            self.assertEqual(len(res.allowed_values), len(allowed))
            for v in numbers_in_steps(res):
                self.assertIn(normalize_value(v), allowed, (p.operation, v))
        det = compute_direct(problems[0])
        self.assertIn("-1", det.allowed_values)
        eig = compute_direct(problems[3])
        for v in ("-1", "3", "1", "-2", "2"):
            self.assertIn(v, eig.allowed_values)

    def test_normalize_value(self):
        self.assertEqual(normalize_value("0.50"), "1/2")
        self.assertEqual(normalize_value("−３"), "-3")
        self.assertEqual(normalize_value("6/4"), "3/2")


class SubprocessTest(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        engine.shutdown_workers()

    def test_compute_matches_direct(self):
        p = P("det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]})
        res = compute(p)
        self.assertEqual(res.special_case, "none")
        self.assertEqual(res.structured["det"], "-1")
        self.assertEqual(res.steps, compute_direct(p).steps)

    def test_timeout_kills_worker_and_recovers(self):
        p = P("det", matrices={"A": [["1", "2"], ["3", "4"]]})
        with patch.object(engine, "_TASK", "sleep_for_test"):
            t0 = time.perf_counter()
            res = compute(p, timeout_s=0.5)
            took = time.perf_counter() - t0
        self.assertEqual(res.special_case, "timeout")
        self.assertIn("方針", res.answer)
        self.assertLess(took, 2.5)
        again = compute(p)
        self.assertEqual(again.structured["det"], "-2")


if __name__ == "__main__":
    unittest.main()


class TestEigenRepeatedJson(unittest.TestCase):
    """Repeated eigenvalue: multiplicity must be a plain int so the worker can JSON-serialize it."""

    def test_repeated_eigen_not_timeout(self):
        import json
        from calc.engine import compute
        from calc.schema import ExtractedProblem
        for op in ("eigen", "diagonalize"):
            p = ExtractedProblem(operation=op, matrices={"A": [["0", "-2", "2"], ["1", "-3", "3"], ["1", "-5", "5"]]})
            r = compute(p)
            self.assertNotEqual(r.special_case, "timeout", op)
            json.dumps(r.structured)
