"""レビューで見つかった誤りの再発防止（入力欄の連立方程式、確認問題の採点、出典番号、聞き返しのチップ、新しい操作の振り分け）。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import sympy as sp  # noqa: E402

from calc.parse_text import detect_operations  # noqa: E402
from calc.schema import ExtractedProblem  # noqa: E402
from test_v2_turn import FakeLLM, deps  # noqa: E402
from v2 import check_question as CQ  # noqa: E402
from v2 import worked_example as WE  # noqa: E402
from v2.cite import split_refs  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

NUM = {"gold": {"type": "number", "value": "-1"}}
YN = {"gold": {"type": "yesno", "value": True}}


class GridSolveTests(unittest.TestCase):
    def test_grid_augmented_matrix_is_solved(self):
        resp, _ = handle_turn({}, {"matrix": {"name": "A", "rows": [["1", "1", "3"], ["1", "-1", "1"]], "operation": "solve"}},
                              deps(FakeLLM(calc_explain="{{A}} を解きます。答えは {{answer}} です。")))
        self.assertEqual(resp["kind"], "answer")
        calc = resp["debug"]["calc_result"]
        self.assertEqual(calc["special_case"], "none")
        self.assertIn("2", calc["answer"])  # x = 2, y = 1


class CheckAnswerTests(unittest.TestCase):
    def test_questions_are_not_answers(self):
        for t in ["4x4の行列式の求め方", "固有値の意味がわからない", "行列式を教えて", "3次の場合も同じ？"]:
            self.assertFalse(CQ.looks_like_answer(NUM, t), t)
        for t in ["固有値の意味がわからない", "逆行列がない場合ってどういうこと"]:
            self.assertFalse(CQ.looks_like_answer(YN, t), t)

    def test_answers_are_answers(self):
        for t in ["-1", "答えは -1 です", "det B = -1"]:
            self.assertTrue(CQ.looks_like_answer(NUM, t), t)
        for t in ["はい", "いいえ", "はい、det B が 0 でないので"]:
            self.assertTrue(CQ.looks_like_answer(YN, t), t)

    def test_yes_with_negation_reason(self):
        self.assertTrue(CQ._yesno("はい、det B が 0 でないので"))
        self.assertFalse(CQ._yesno("いいえ、det B = 0 だから"))
        self.assertFalse(CQ._yesno("逆行列はもたない"))

    def test_irrational_number_answer(self):
        cq = {"gold": {"type": "number", "value": "3*sqrt(2)"}}
        for t in ["3√2", "3*sqrt(2)", "|a| = 3√2"]:
            got = CQ.parse_answer(cq, t)
            self.assertEqual(sp.simplify(got - 3 * sp.sqrt(2)), 0, t)

    def test_yes_no_answer_format(self):
        self.assertEqual(CQ.answer_format({"type": "yesno"}), "yes_no")


class SplitRefsTests(unittest.TestCase):
    def test_math_is_kept(self):
        text, refs = split_refs("立方根は $\\sqrt[3]{8} = 2$ です [2]。\n根拠: [1]")
        self.assertIn("\\sqrt[3]{8}", text)
        self.assertNotIn("[2]", text)
        self.assertEqual(refs, [1])


class WorkedExampleNameTests(unittest.TestCase):
    def test_vector_main_placeholder(self):
        p = ExtractedProblem(operation="inner", vectors={"a": ["1", "2", "3"], "b": ["4", "5", "6"]})
        self.assertEqual(WE._main_name(p), "a")


class NewOpsDetectionTests(unittest.TestCase):
    def test_new_ops(self):
        cases = {"[[2,1],[1,3]] のLU分解を求めて": "lu", "この行列のジョルダン標準形を求めて": "jordan",
                 "(1,1,0),(1,0,1) をグラム・シュミットで直交化して": "gram_schmidt",
                 "ケイリー・ハミルトンの定理で確かめて": "cayley_hamilton"}
        for t, op in cases.items():
            self.assertEqual(detect_operations(t), [op], t)


if __name__ == "__main__":
    unittest.main()
