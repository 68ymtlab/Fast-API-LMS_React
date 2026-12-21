"""学生に見える定型文が、出る場面で外れないこと（2026-12-21 の定型文の洗い出し）。値だけを見る採点で手順をほめない・
引き算だけの式に「掛け算を先に」と言わない・反例になっていない数を反例として見せない・0 ベクトルを基底と言わない など。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.engine import compute, compute_direct  # noqa: E402
from calc.schema import ExtractedProblem as EP  # noqa: E402
from v2 import calc_tools as T  # noqa: E402
from v2 import check_question as CQ  # noqa: E402


def _cq(op, mats=None, vecs=None):
    p = EP(operation=op, matrices=mats or {}, vectors=vecs or {})
    return CQ.make_check_question(p, compute(p))


class CheckFeedbackTest(unittest.TestCase):
    def test_det_2x2_feedback_does_not_name_steps(self):
        cq = _cq("det", {"A": [["1", "2"], ["3", "4"]]})
        gold = cq["gold"]["value"]
        ok = CQ.grade(cq, gold)
        self.assertTrue(ok["correct"])
        self.assertNotIn("1列目", ok.get("why", ""))
        wrong = CQ.grade(cq, str(int(gold) + 1))
        self.assertNotIn("1列目", wrong["point"])
        if int(gold):
            sign = CQ.grade(cq, str(-int(gold)))
            self.assertNotIn("行の入れかえ", sign["point"])

    def test_rank_hint_follows_direction(self):
        cq = _cq("rank", {"A": [["1", "2", "3"], ["2", "4", "6"], ["1", "0", "1"]]})
        gold = int(cq["gold"]["value"])
        self.assertIn("多すぎ", CQ.grade(cq, str(gold + 1))["point"])
        if gold > 1:
            self.assertIn("少なすぎ", CQ.grade(cq, str(gold - 1))["point"])


class CheckParsingTest(unittest.TestCase):
    """採点の読み取り（2026-12-21 astra6.3 の深い洗い出し）。"""

    def test_number_answer_must_be_one_number(self):
        cq = {"gold": {"type": "number", "value": "5"}}
        for text in ["5", "5です", "答えは 5", "|B| = 5", "$5$", "10/2"]:
            self.assertEqual(CQ.parse_answer(cq, text), 5, text)
        for text in ["2+5", "99,5", "1 2 5"]:
            self.assertIsNone(CQ.parse_answer(cq, text), text)
        self.assertEqual(CQ.parse_answer(cq, "3 / 2"), CQ._val("3/2"))

    def test_yes_no_reads_negation_and_doubt(self):
        cq = {"gold": {"type": "yesno", "value": True}}
        self.assertTrue(CQ.parse_answer(cq, "1次独立"))
        self.assertFalse(CQ.parse_answer(cq, "1次独立でない"))
        self.assertFalse(CQ.parse_answer(cq, "独立ではない"))
        self.assertIsNone(CQ.parse_answer(cq, "自信がない"))
        self.assertTrue(CQ.parse_answer(cq, "はい、0 でないので"))
        # 理由の中の「ない」で「いいえ」にしない（Opus のレビュー）
        for text in ["もちます。行列式が0でないから", "1次独立です。detが0でないので", "独立です。行列式が0ではないため",
                     "できます。固有値が重複しないので"]:
            self.assertTrue(CQ.parse_answer(cq, text), text)
        for text in ["1次独立ではありません", "独立じゃない", "独立していない", "持たない", "対角化できない"]:
            self.assertFalse(CQ.parse_answer(cq, text), text)

    def test_number_answer_wrappers(self):
        cq = {"gold": {"type": "number", "value": "-3"}}
        for text in ["-3.", "|B|は-3", "-3 になりました", "−3", "x = -3"]:
            self.assertEqual(CQ.parse_answer(cq, text), -3, text)

    def test_no_check_for_symbolic_gold(self):
        p = EP(operation="det", matrices={"A": [["a", "0"], ["0", "2"]]})
        self.assertIsNone(CQ.same_problem(p, compute(p)))

    def test_question_names_match_objects(self):
        cq = _cq("det", {"C": [["1", "2"], ["3", "4"]]})
        self.assertIn("$|C|$", cq["text_md"])
        cq = _cq("product", {"A": [["1", "2"], ["3", "4"]]}, {"x": ["1", "2"]})
        self.assertIn("A\\boldsymbol{x}", cq["text_md"])
        self.assertNotIn("$AB$", cq["text_md"])

    def test_doubt_and_double_negation_are_not_graded(self):
        cq = {"gold": {"type": "yesno", "value": False}}
        for text in ["わかりません", "知らない", "分からない", "独立かもしれません", "1次従属ではない", "従属でない"]:
            self.assertIsNone(CQ.parse_answer(cq, text), text)
        self.assertFalse(CQ.parse_answer(cq, "1次従属"))
        self.assertFalse(CQ.parse_answer(cq, "独立だと思いません"))
        g = CQ.grade(cq, "1次従属ではない")
        self.assertIsNone(g["correct"])

    def test_number_answer_rejects_other_equations(self):
        cq = {"gold": {"type": "number", "value": "5"}}
        for text in ["1=5", "5=5=5", "1²", "(5", "5$", "5()", "間違いは5"]:
            self.assertIsNone(CQ.parse_answer(cq, text), text)
        for text in ["3かも", "5かな"]:
            self.assertIsNone(CQ.parse_answer(cq, text), text)
        for text in ["+5", "|B|は5", "(5)", "内積は5", "ノルムは5", "Aのランクは5", "rank A は 5", "det A は 5"]:
            self.assertEqual(CQ.parse_answer(cq, text), 5, text)

    def test_product_question_follows_engine_order(self):
        mats = {"B": [["0", "1"], ["1", "0"]], "A": [["1", "2"], ["3", "4"]]}  # 書いた順は B, A
        p = EP(operation="product", matrices=mats)
        r = compute(p)
        cq = CQ.make_check_question(p, r)
        self.assertIn("$AB$", cq["text_md"])
        import sympy as sp
        m = {k: sp.Matrix(v).applyfunc(sp.sympify) for k, v in cq["problem"]["matrices"].items()}
        ab, ba = m["A"] * m["B"], m["B"] * m["A"]
        fmt = lambda M: " / ".join(" ".join(str(x) for x in M.row(i)) for i in range(M.rows))  # noqa: E731
        self.assertTrue(CQ.grade(cq, fmt(ab))["correct"])  # 問題文で聞いた AB が正解
        if ab != ba:
            self.assertFalse(CQ.grade(cq, fmt(ba))["correct"])

    def test_eigen_question_says_distinct(self):
        cq = _cq("eigen", {"A": [["2", "1"], ["1", "2"]]})
        if cq:
            self.assertIn("異なる固有値", cq["text_md"])


class LinearSystemNamesTest(unittest.TestCase):
    def test_unknown_names_are_mapped(self):
        t = T.linear_system(["y+z=3", "y-z=1"])
        self.assertIn("未知数 y, z を順に x, y", t.answer)
        t = T.linear_system(["x+y=3", "x-y=1"])
        self.assertNotIn("順に", t.answer)


class CalcToolTextTest(unittest.TestCase):
    def test_nonlinear_example_really_differs(self):
        for f in ["f(x, y) = (xy, x)", "f(x, y) = (x, y^2)", "f(x, y) = (x + 1, y)"]:
            t = T.linear_map(f)
            ex = [s for s in t.steps if s["label"].startswith("数で確かめる")]
            self.assertEqual(len(ex), 1, f)
            a, b = ex[0]["ops"][0].split(" = ", 1)[1], ex[0]["ops"][1].split(" = ", 1)[1]
            self.assertNotEqual(a, b, f)

    def test_no_undefined_counterexample(self):
        t = T.linear_map("f(x, y) = (x/y, y)")
        self.assertFalse(any("zoo" in o for st in t.steps for o in (st.get("ops") or [])))

    def test_no_real_root_answers(self):
        t = T.solve_param(condition="dependent", vectors=[[1, "k"], ["-k", 1]], param="k")
        self.assertIn("1 次独立", t.answer)

    def test_zero_kernel_has_no_basis(self):
        t = T.kernel_image([[1, 2], [3, 4]])
        self.assertIn("基底に並べるベクトルは 0 本", t.answer)
        self.assertNotIn("\\boldsymbol{0}$$", t.answer)

    def test_lambda_sign_in_label(self):
        t = T.eigen_param(matrix=[["a", 1], [2, 3]], param="a", value=-1)
        self.assertFalse(any("− −" in s["label"] for s in t.steps))
        self.assertTrue(any("A + E" in s["label"] for s in t.steps))

    def test_real_parameter_values_only(self):
        t = T.solve_param(condition="det_zero", vectors=[["k", 1], [-1, "k"]], param="k")  # k² + 1 = 0 の実数解は無い
        self.assertIn("どんな実数", t.answer)
        self.assertNotIn("$k = ", t.answer)

    def test_symbolic_transform_does_not_say_collapse(self):
        t = T.transform(matrix=[["a", 0], [0, 1]], points=[[0, 0], [1, 0], [0, 1]])
        self.assertNotIn("|A| = 0 なので", t.why or "")
        t = T.transform(matrix=[[1, 2], [2, 4]], points=[[0, 0], [1, 0], [0, 1]])
        self.assertIn("|A| = 0 なので", t.why or "")

    def test_always_dependent(self):
        t = T.solve_param(condition="independent", vectors=[[1, 2, 3], ["k", "2*k", "3*k"]], param="k")
        self.assertIn("1 次従属", t.answer)


class EngineTextTest(unittest.TestCase):
    def test_symbolic_inconsistent_row_is_conditional(self):
        r = compute_direct(EP(operation="solve", matrices={"A": [["1", "1"], ["2", "2"]]}, vectors={"b": ["1", "a"]}))
        self.assertTrue(any("≠ 0 なら成り立たない" in s.label for s in r.steps))

    def test_dependence_relation_has_no_leading_plus(self):
        r = compute_direct(EP(operation="independence", matrices={"vectors": [["1", "2", "3"], ["1", "1", "1"], ["2", "2", "2"]]}))
        self.assertNotIn("例えば +", r.answer)

    def test_negative_power_labels(self):
        r = compute_direct(EP(operation="power", matrices={"A": [["1", "2"], ["3", "4"]]}, params={"n": "-2"}))
        self.assertFalse(any(s.label.startswith("A^2") for s in r.steps))
        r = compute_direct(EP(operation="power", matrices={"A": [["1", "2"], ["3", "4"]]}, params={"n": "-1"}))
        self.assertFalse(any(s.label == "A¹ = A" for s in r.steps))

    def test_complex_coefficient_sign(self):
        r = compute_direct(EP(operation="eigen", matrices={"A": [["0", "-1"], ["1", "0"]]}))
        self.assertFalse(any("+ (−" in o for s in r.steps for o in (s.ops or [])))

    def test_symbolic_cramer_states_condition(self):
        r = compute_direct(EP(operation="solve", matrices={"A": [["a", "1"], ["1", "a"]]}, vectors={"b": ["1", "1"]},
                              method_hint="cramer"))
        self.assertIn("≠ 0 のとき", r.answer)


if __name__ == "__main__":
    unittest.main()
