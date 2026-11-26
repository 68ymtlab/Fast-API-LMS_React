"""Tests for the calculation evaluation set and runner (tutor/evaluation/calc)."""
from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

TUTOR_ROOT = Path(__file__).resolve().parents[1]
for _p in (TUTOR_ROOT / "core", TUTOR_ROOT / "evaluation", TUTOR_ROOT / "evaluation" / "calc"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sympy as sp  # noqa: E402

import compare  # noqa: E402
from build_dataset import build_generated_items, dataset_stats, finalize, textbook_check  # noqa: E402
from calc_gold import classify, gold_answer  # noqa: E402
from calc_latex import matrices_in, numbers_in_latex, systems_in, tuples_in  # noqa: E402
from formats import FORMATS, render  # noqa: E402
from variants import make_variants  # noqa: E402

try:  # the runner's parse methods need the engine written by another worker
    import calc.engine  # noqa: F401

    HAVE_ENGINE = True
except Exception:  # noqa: BLE001
    HAVE_ENGINE = False


def _item(op: str, problem_objs: dict, item_id: str = "t-1", **extra) -> dict:
    problem = {"operation": op, "matrices": {}, "vectors": {}, "params": {}, **problem_objs}
    props = classify(problem)
    return {"id": item_id, "base_id": item_id, "variant": 0, "source": "generated", "section": "test",
            "operation": op, "size": props["shape"], "size_bucket": "3", "props": props, "tags": [],
            "gold_problem": problem, "gold_answer": gold_answer(problem), **extra}


class LatexParsingTests(unittest.TestCase):
    def test_textbook_style_matrices(self):
        # escaped row separators (\\\\ and \\\), braces around negatives, fractions, vmatrix
        text = (r"$A = \begin{pmatrix}1&{ - 2} \\\\3&4\end{pmatrix}$ と "
                r"$\begin{vmatrix}0&1&2\\\\3&0&1\\\2&\frac{1}{{2}}&0\end{vmatrix}$")
        ms = matrices_in(text)
        self.assertEqual(ms[0], [["1", "-2"], ["3", "4"]])
        self.assertEqual(ms[1], [["0", "1", "2"], ["3", "0", "1"], ["2", "1/2", "0"]])

    def test_array_with_bar_and_symbolic_matrix_skipped(self):
        text = (r"\left( \begin{array}{cc|c} 1&2&1 \\\\0&3&-3 \end{array} \right) "
                r"\begin{pmatrix}a&b \\\\c&d\end{pmatrix}")
        ms = matrices_in(text)
        self.assertEqual(ms, [[["1", "2", "1"], ["0", "3", "-3"]]])

    def test_cases_system_and_unknown_order(self):
        text = r"\begin{cases}{x + 3y+ 5z = 6} \\\\{ - x + 4y + 7z = - 3}\end{cases}"
        coeffs, rhs, names = systems_in(text)[0]
        self.assertEqual(coeffs, [["1", "3", "5"], ["-1", "4", "7"]])
        self.assertEqual(rhs, ["6", "-3"])
        self.assertEqual(names, ["x", "y", "z"])
        coeffs, rhs, names = systems_in(r"\begin{cases}{c + 2b + 4a = - 3} \\\\{c + 3b = 3}\end{cases}")[0]
        self.assertEqual(names, ["c", "b", "a"])
        self.assertEqual(coeffs[1], ["1", "3", "0"])

    def test_tuples_and_numbers(self):
        self.assertEqual(tuples_in(r"= (2, 4, 4) \times (4, 2, 4)"), [["2", "4", "4"], ["4", "2", "4"]])
        nums = numbers_in_latex(r"x = - \frac{2}{5}, \sqrt{17}")
        self.assertIn(sp.Rational(2, 5), {sp.Rational(n.numerator, n.denominator) for n in nums})

    def test_textbook_check_flags_disagreement(self):
        gold = {"det": "-2"}
        self.assertEqual(textbook_check("det", gold, r"= 1 \times 4 - 2 \times 3 = - 2", None)["status"], "agree")
        self.assertEqual(textbook_check("det", {"det": "-7"}, r"= 1 \times 4 - 2 \times 3 = - 2", None)["status"], "disagree")


class VariantTests(unittest.TestCase):
    def assertVariantsKeep(self, item: dict):
        vs = make_variants(item, seed=7)
        self.assertEqual(len(vs), 2)
        for v in vs:
            self.assertEqual(classify(v["gold_problem"]), item["props"])
            self.assertNotEqual(v["gold_problem"], item["gold_problem"])
        return vs

    def test_singular_stays_singular(self):
        item = _item("det", {"matrices": {"A": [["1", "2", "3"], ["2", "4", "6"], ["1", "0", "1"]]}})
        self.assertTrue(item["props"]["singular"])
        for v in self.assertVariantsKeep(item):
            self.assertEqual(v["gold_answer"]["det"], "0")

    def test_integer_eigenvalues_and_diagonalizability_kept(self):
        item = _item("eigen", {"matrices": {"A": [["2", "1", "1"], ["1", "2", "1"], ["1", "1", "2"]]}})
        self.assertEqual(item["props"]["eig_class"], "int")
        self.assertTrue(item["props"]["repeated"])
        for v in self.assertVariantsKeep(item):
            for lam in v["gold_answer"]["eigenvalues"]:
                self.assertTrue(sp.sympify(lam).is_integer)
        defective = _item("diagonalize", {"matrices": {"A": [["3", "1"], ["-1", "1"]]}})
        self.assertFalse(defective["props"]["diagonalizable"])
        for v in self.assertVariantsKeep(defective):
            self.assertFalse(v["gold_answer"]["diagonalizable"])

    def test_solution_type_kept(self):
        for b, kind in ((["2", "5", "7"], "none"), (["2", "5", "8"], "infinite"), (["2", "5", "9"], "none")):
            item = _item("solve", {"matrices": {"A": [["1", "1", "1"], ["1", "2", "3"], ["1", "3", "5"]]}, "vectors": {"b": b}})
            self.assertEqual(item["props"]["solution_type"], kind)
            for v in self.assertVariantsKeep(item):
                self.assertEqual(v["gold_answer"]["solution"]["type"], kind)
        unique = _item("solve", {"matrices": {"A": [["1", "2"], ["2", "7"]]}, "vectors": {"b": ["1", "-1"]}})
        self.assertVariantsKeep(unique)

    def test_generated_fill_is_deterministic_and_balanced(self):
        a = finalize(build_generated_items([], seed=3))
        b = finalize(build_generated_items([], seed=3))
        self.assertEqual([x["gold_problem"] for x in a], [x["gold_problem"] for x in b])
        stats = dataset_stats(a)
        self.assertGreaterEqual(stats["n_items"], 150)
        self.assertEqual(set(stats["by_operation"]), {
            "det", "inverse", "solve", "rank", "rref", "independence", "eigen", "diagonalize", "power",
            "product", "transpose", "inner", "cross", "norm"})
        self.assertEqual(set(stats["by_size_bucket"]), {"2", "3", "4"})


class FormatTests(unittest.TestCase):
    def test_three_formats(self):
        item = _item("det", {"matrices": {"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "-8"]]}})
        latex = render(item, "latex", seed=1)
        self.assertIn(r"\begin{pmatrix}", latex)
        self.assertIn("行列式", latex)
        plain = render(item, "ja_plain", seed=1)
        self.assertIn("1行目が 1, 2, 3", plain)
        self.assertIn("3行目が 1, 0, -8", plain)
        self.assertNotIn("\\", plain)
        messy = render(item, "messy", seed=1)
        self.assertNotIn("\\", messy)
        # deterministic
        self.assertEqual(messy, render(item, "messy", seed=1))

    def test_messy_never_glues_entries_and_keeps_digits(self):
        item = _item("det", {"matrices": {"A": [["-1", "12", "3"], ["4", "-5", "6"], ["7", "8", "-9"]]}})
        for seed in range(40):
            t = render(item, "messy", seed=seed)
            t = t.translate(str.maketrans("０１２３４５６７８９ー", "0123456789-"))
            nums = [int(x) for x in __import__("re").findall(r"-?\d+", t)]
            self.assertEqual(sorted(abs(n) for n in nums), [1, 3, 4, 5, 6, 7, 8, 9, 12])

    def test_solve_ja_plain_and_messy(self):
        item = _item("solve", {"matrices": {"A": [["2", "-3", "1"], ["3", "2", "-3"]]}, "vectors": {"b": ["1", "-2"]}})
        for fmt in FORMATS:
            q = render(item, fmt, seed=5)
            self.assertTrue(q)
            self.assertIn("x", q)
        self.assertIn("つ目の式", render(item, "ja_plain", seed=5))


class CompareTests(unittest.TestCase):
    def test_scalars(self):
        self.assertTrue(compare.scalars_equal("-2/5", "-0.4"))
        self.assertTrue(compare.scalars_equal("4√17", "4*sqrt(17)"))
        self.assertTrue(compare.scalars_equal(r"\frac{3}{2}", "3/2"))
        self.assertTrue(compare.scalars_equal("ー３", "-3"))
        self.assertFalse(compare.scalars_equal("2.236", "sqrt(5)"))
        with self.assertRaises(compare.ParseError):
            compare.parse_scalar("__import__('os')")

    def test_span_equality(self):
        v = lambda *xs: sp.Matrix(xs)  # noqa: E731
        self.assertTrue(compare.span_equal([v(1, -1, 0), v(1, 0, -1)], [v(0, 1, -1), v(2, -1, -1)]))
        self.assertFalse(compare.span_equal([v(1, -1, 0), v(1, 0, -1)], [v(1, 1, 1), v(1, -1, 0)]))
        self.assertFalse(compare.span_equal([v(1, -1, 0), v(1, 0, -1)], [v(1, -1, 0)]))

    def test_eigen_multiset_and_eigenspaces(self):
        item = _item("eigen", {"matrices": {"A": [["2", "1", "1"], ["1", "2", "1"], ["1", "1", "2"]]}})
        gold = item["gold_answer"]
        good = {"eigenvalues": {"4": 1, "1": 2}, "eigenvectors": {"4": [["2", "2", "2"]], "1": [["0", "1", "-1"], ["1", "1", "-2"]]}}
        self.assertTrue(compare.compare_answer("eigen", gold, good).correct)
        self.assertTrue(compare.compare_answer("eigen", gold, {"eigenvalues": ["1", "1", "4"], "eigenvectors": good["eigenvectors"]}).correct)
        wrong_mult = {"eigenvalues": {"4": 2, "1": 1}, "eigenvectors": good["eigenvectors"]}
        self.assertFalse(compare.compare_answer("eigen", gold, wrong_mult).correct)
        short_space = {"eigenvalues": {"4": 1, "1": 2}, "eigenvectors": {"4": [["1", "1", "1"]], "1": [["1", "-1", "0"]]}}
        self.assertFalse(compare.compare_answer("eigen", gold, short_space).correct)
        cpx = _item("eigen", {"matrices": {"A": [["1", "-2"], ["2", "1"]]}})
        ans = {"eigenvalues": {"1+2i": 1, "1-2i": 1}, "eigenvectors": {"1+2*I": [["1", "-I"]], "1-2*I": [["1", "I"]]}}
        self.assertTrue(compare.compare_answer("eigen", cpx["gold_answer"], ans).correct)

    def test_solution_set_equality(self):
        item = _item("solve", {"matrices": {"A": [["1", "1", "1"], ["1", "2", "3"], ["1", "3", "5"]]}, "vectors": {"b": ["2", "5", "8"]}})
        gold = item["gold_answer"]
        # another particular solution and a scaled basis describe the same set
        other = {"solution": {"type": "infinite", "particular": ["0", "1", "1"], "basis": [["-2", "4", "-2"]]}}
        self.assertTrue(compare.compare_answer("solve", gold, other).correct)
        off_set = {"solution": {"type": "infinite", "particular": ["0", "1", "2"], "basis": [["1", "-2", "1"]]}}
        self.assertFalse(compare.compare_answer("solve", gold, off_set).correct)
        self.assertFalse(compare.compare_answer("solve", gold, {"solution": {"type": "unique", "particular": ["-1", "3", "0"]}}).correct)
        none_item = _item("solve", {"matrices": {"A": [["1", "1", "1"], ["1", "2", "3"], ["1", "3", "5"]]}, "vectors": {"b": ["2", "5", "7"]}})
        self.assertTrue(compare.compare_answer("solve", none_item["gold_answer"],
                                               {"solution": {"type": "none", "particular": None, "basis": []}}).correct)
        uniq = _item("solve", {"matrices": {"A": [["1", "2"], ["2", "7"]]}, "vectors": {"b": ["1", "-1"]}})
        self.assertTrue(compare.compare_answer("solve", uniq["gold_answer"], {"solution": {"type": "unique", "particular": ["3", "-1"]}}).correct)

    def test_diagonalization_check(self):
        item = _item("diagonalize", {"matrices": {"A": [["1", "1"], ["4", "1"]]}})
        gold, prob = item["gold_answer"], item["gold_problem"]
        swapped = {"diagonalizable": True, "P": [["1", "1"], ["2", "-2"]], "D": [["3", "0"], ["0", "-1"]]}
        self.assertTrue(compare.compare_answer("diagonalize", gold, swapped, prob).correct)
        mismatch = {"diagonalizable": True, "P": [["1", "1"], ["2", "-2"]], "D": [["-1", "0"], ["0", "3"]]}
        self.assertFalse(compare.compare_answer("diagonalize", gold, mismatch, prob).correct)
        defective = _item("diagonalize", {"matrices": {"A": [["3", "1"], ["-1", "1"]]}})
        self.assertTrue(compare.compare_answer("diagonalize", defective["gold_answer"], {"diagonalizable": False},
                                               defective["gold_problem"]).correct)
        self.assertFalse(compare.compare_answer("diagonalize", defective["gold_answer"], swapped, defective["gold_problem"]).correct)

    def test_inverse_none_and_matrix(self):
        sing = _item("inverse", {"matrices": {"A": [["1", "2"], ["2", "4"]]}})
        self.assertTrue(compare.compare_answer("inverse", sing["gold_answer"], {"inverse": None, "det": "0"}).correct)
        self.assertTrue(compare.compare_answer("inverse", sing["gold_answer"], {"inverse": None}).correct)
        inv = _item("inverse", {"matrices": {"A": [["2", "3"], ["4", "5"]]}})
        self.assertTrue(compare.compare_answer("inverse", inv["gold_answer"], {"inverse": [["-5/2", "1.5"], ["2", "-1"]]}).correct)
        self.assertFalse(compare.compare_answer("inverse", inv["gold_answer"], {"inverse": None}).correct)

    def test_final_answer_parser(self):
        text = "途中の計算…\n|A| = -2\n最終答え: {\"det\": \"-2\"}"
        self.assertEqual(compare.parse_final_answer(text), {"det": "-2"})
        text2 = "<think>{\"det\": \"5\"}</think>答え\n最終答え：{'independent': True,}"
        self.assertEqual(compare.parse_final_answer(text2), {"independent": True})
        self.assertIsNone(compare.parse_final_answer("答えは -2 です"))

    def test_unsupported_numbers_and_extraction_match(self):
        self.assertEqual(compare.unsupported_numbers("det A = -2 (1×4-2×3)", ["1", "2", "3", "4", "-2"]), [])
        self.assertEqual(compare.unsupported_numbers({"det": "-7"}, ["1", "2", "3", "4", "-2"]), ["7"])
        gold = {"operation": "det", "matrices": {"A": [["1", "2"], ["3", "4"]]}}
        self.assertEqual(compare.compare_extraction(gold, {"operation": "det", "matrices": {"A": [["1", "2"], ["3", "4"]]}}), (True, ""))
        self.assertEqual(compare.compare_extraction(gold, {"operation": "det", "matrices": {"A": [["1", "3"], ["2", "4"]]}})[1], "transpose")
        self.assertEqual(compare.compare_extraction(gold, {"operation": "det", "matrices": {"A": [["1", "-2"], ["3", "4"]]}})[1], "sign")
        self.assertEqual(compare.compare_extraction(gold, {"operation": "rank", "matrices": {"A": [["1", "2"], ["3", "4"]]}})[1], "operation")
        sol = {"operation": "solve", "matrices": {"A": [["1", "2"], ["2", "7"]]}, "vectors": {"b": ["1", "-1"]}}
        self.assertTrue(compare.compare_extraction(sol, {"operation": "solve", "matrices": {"Ab": [["1", "2", "1"], ["2", "7", "-1"]]}})[0])


class DryRunTests(unittest.TestCase):
    def test_runner_dry_run_on_five_generated_items(self):
        import run_calc_eval
        from build_dataset import write_jsonl

        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            rng = random.Random(11)
            items = []
            for i, (op, objs) in enumerate([
                ("det", {"matrices": {"A": [["1", "2"], ["3", "4"]]}}),
                ("solve", {"matrices": {"A": [["1", "1", "1"], ["1", "2", "3"], ["1", "3", "5"]]}, "vectors": {"b": ["2", "5", "8"]}}),
                ("eigen", {"matrices": {"A": [["1", "1"], ["4", "1"]]}}),
                ("diagonalize", {"matrices": {"A": [["1", "2"], ["2", "1"]]}}),
                ("inverse", {"matrices": {"A": [["1", "2"], ["2", "4"]]}}),
            ]):
                it = _item(op, objs, item_id=f"gen-test-{i}")
                it.pop("base_id"), it.pop("variant")
                items.append(it)
            write_jsonl(data / "items.jsonl", items)
            from variants import build_variants

            write_jsonl(data / "variants.jsonl", build_variants(items, seed=rng.randint(0, 99)))
            methods = ["direct_nothink", "direct_think", "tir"] + (["parse_compute", "parse_compute_vote3"] if HAVE_ENGINE else [])
            out = Path(tmp) / "run"
            rc = run_calc_eval.main(["--dry-run", "--data", str(data), "--out", str(out), "--limit", "5",
                                     "--methods", ",".join(methods), "--quiet"])
            self.assertEqual(rc, 0)
            recs = [json.loads(line) for line in (out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(recs), 5 * 3 * len(FORMATS) * len(methods))
            bad = [(r["method"], r["item_id"], r["reason"], r["error"]) for r in recs if not r["correct"]]
            self.assertEqual(bad, [])
            self.assertTrue(all(not r["unsupported_values"] for r in recs))
            summary = (out / "summary.md").read_text(encoding="utf-8")
            self.assertIn("EAcc", summary)
            self.assertIn("100.0%", summary)
            # resume skips everything already done
            rc = run_calc_eval.main(["--dry-run", "--data", str(data), "--out", str(out), "--limit", "5",
                                     "--methods", ",".join(methods), "--resume", "--quiet"])
            self.assertEqual(rc, 0)
            recs2 = (out / "results.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(recs2), len(recs))


if __name__ == "__main__":
    unittest.main()
