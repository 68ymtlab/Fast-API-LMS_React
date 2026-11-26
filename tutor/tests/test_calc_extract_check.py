import sys
import unittest
from collections import Counter
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc.extract_check import text_numbers, validate_extraction, vote  # noqa: E402
from calc.schema import ExtractedProblem  # noqa: E402

A6 = [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]


def P(operation, **kw):
    return ExtractedProblem(operation=operation, **kw)


def codes(check):
    return [i.code for i in check.issues]


class TextNumbersTest(unittest.TestCase):
    def test_ignores_sizes_indices_and_handles_variants(self):
        got, _ = text_numbers("３×３行列 1 2 3 / 2 5 3 / 1 0 8 の行列式。例題3.2(1) の 1行目と2列目")
        self.assertEqual(got, Counter({"1": 2, "2": 2, "3": 2, "5": 1, "0": 1, "8": 1}))
        got, _ = text_numbers("(−1, ー2, 1/2, 0.5, －３)")
        self.assertEqual(got, Counter({"-1": 1, "-2": 1, "1/2": 2, "-3": 1}))
        got, exps = text_numbers("A^{5} と A² を求めよ")
        self.assertEqual(got, Counter())
        self.assertEqual(exps, ["5", "2"])


class ValidateTest(unittest.TestCase):
    def test_match(self):
        check = validate_extraction(P("det", matrices={"A": A6}), "1 2 3 / 2 5 3 / 1 0 8 の行列式")
        self.assertTrue(check.ok)
        self.assertFalse(check.needs_confirmation)

    def test_latex_input(self):
        text = r"$\begin{pmatrix}1&2&3\\2&5&3\\1&0&8\end{pmatrix}$ の行列式"
        self.assertTrue(validate_extraction(P("det", matrices={"A": A6}), text).ok)

    def test_digits_mismatch_names_row(self):
        wrong = [["1", "2", "3"], ["2", "5", "3"], ["2", "1", "4"]]
        check = validate_extraction(P("det", matrices={"A": wrong}), "1 2 3 / 2 5 3 / 2 −1 4 の行列式")
        self.assertFalse(check.ok)
        self.assertIn("digits_mismatch", codes(check))
        self.assertTrue(check.needs_confirmation)
        self.assertEqual(check.confirmation_hint, "3行目は (2, 1, 4) で合っていますか？")

    def test_grid_input_skips_digits(self):
        check = validate_extraction(P("det", matrices={"A": A6}), None)
        self.assertTrue(check.ok)
        self.assertEqual(check.issues, [])

    def test_not_square_is_answer_not_confirmation(self):
        check = validate_extraction(P("det", matrices={"A": [["1", "2", "3"], ["4", "5", "6"]]}),
                                    "2×3 行列 1 2 3 / 4 5 6 の行列式")
        self.assertFalse(check.ok)
        self.assertEqual(codes(check), ["not_square"])
        self.assertFalse(check.needs_confirmation)

    def test_equations(self):
        p = P("solve", matrices={"A": [["1", "1"], ["2", "2"]]}, vectors={"b": ["1", "3"]})
        self.assertTrue(validate_extraction(p, "x+y=1, 2x+2y=3 を解いて").ok)
        bad = validate_extraction(p, "x+y=1, 2x−2y=3 を解いて")
        self.assertIn("digits_mismatch", codes(bad))
        self.assertEqual(bad.confirmation_hint, "2つ目の式は 2x + 2y = 3 で合っていますか？")
        p3 = P("solve", matrices={"A": [["1", "3", "5"], ["3", "7", "11"], ["-1", "4", "7"]]},
               vectors={"b": ["6", "16", "-3"]})
        self.assertTrue(validate_extraction(p3, "x+3y+5z=6、3x+7y+11z=16、−x+4y+7z=−3").ok)

    def test_power_exponent_not_entry(self):
        p = P("power", matrices={"A": [["1", "1"], ["4", "1"]]}, params={"n": "5"})
        self.assertTrue(validate_extraction(p, "A=(1 1 / 4 1) のとき A^5 を求めよ").ok)

    def test_schema_missing_size(self):
        self.assertIn("schema", codes(validate_extraction(P("det", matrices={"A": [["1", "2"], ["3"]]}), None)))
        self.assertIn("schema", codes(validate_extraction(P("det", matrices={"A": [["1", "foo"], ["3", "4"]]}), None)))
        self.assertIn("missing_object", codes(validate_extraction(P("inverse"), "逆行列を求めて")))
        self.assertIn("missing_object", codes(validate_extraction(P("solve", matrices={"A": [["1"]]}), None)))
        self.assertIn("size_mismatch", codes(validate_extraction(
            P("product", matrices={"A": [["1", "2"]], "B": [["1", "2"]]}), None)))
        self.assertIn("size_mismatch", codes(validate_extraction(
            P("solve", matrices={"A": [["1", "2"], ["3", "4"]]}, vectors={"b": ["1"]}), None)))
        big = [["1"] * 7 for _ in range(7)]
        check = validate_extraction(P("eigen", matrices={"A": big}), None)
        self.assertIn("too_large", codes(check))
        self.assertFalse(check.needs_confirmation)


class VoteTest(unittest.TestCase):
    def test_majority_after_normalization(self):
        a = P("det", matrices={"A": [["0.5", "1"], ["2", "3"]]})
        b = P("det", matrices={"A": [["1/2", "1"], ["2", "3"]]})
        c = P("det", matrices={"A": [["1/2", "1"], ["2", "-3"]]})
        winner, check = vote([a, b, c])
        self.assertIs(winner, a)
        self.assertTrue(check.ok)
        self.assertFalse(check.needs_confirmation)

    def test_disagreement_points_at_row(self):
        r1 = P("det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["2", "-1", "4"]]})
        r2 = P("det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["2", "1", "4"]]})
        r3 = P("det", matrices={"A": A6})
        winner, check = vote([r1, r2, r3])
        self.assertIs(winner, r1)
        self.assertFalse(check.ok)
        self.assertEqual(codes(check), ["votes_disagree"])
        self.assertTrue(check.needs_confirmation)
        self.assertEqual(check.confirmation_hint, "3行目は (2, −1, 4) で合っていますか？")

    def test_operation_disagreement_and_empty(self):
        _, check = vote([P("det", matrices={"A": A6}), P("inverse", matrices={"A": A6})])
        self.assertIn("行列式", check.confirmation_hint)
        winner, check = vote([])
        self.assertIsNone(winner)
        self.assertFalse(check.ok)


if __name__ == "__main__":
    unittest.main()
