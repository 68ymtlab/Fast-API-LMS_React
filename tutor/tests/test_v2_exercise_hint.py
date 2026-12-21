"""演習の問題は答えを出さずにヒントにとどめる（exercise_hint）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.schema import ExtractedProblem  # noqa: E402
from test_v2_turn import FakeLLM, deps  # noqa: E402
from v2 import exercise_hint as EH  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

EXERCISES = {"exercises": [
    {"id": "E1", "label": "演習1", "matrices": {"A": [["2", "1", "1"], ["4", "3", "3"], ["8", "7", "9"]]}},
    {"id": "E2", "label": "演習2", "matrices": {"A": [["1", "1"], ["1", "-1"]]}, "vectors": {"b": ["3", "1"]}},
]}


class ExerciseHintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        json.dump(EXERCISES, self.tmp)
        self.tmp.close()
        self.old = os.environ.get("TUTOR_EXERCISES_FILE")
        os.environ["TUTOR_EXERCISES_FILE"] = self.tmp.name
        self.llm = FakeLLM(calc_explain="{{A}} を計算します。答えは {{answer}} です。")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("TUTOR_EXERCISES_FILE", None)
        else:
            os.environ["TUTOR_EXERCISES_FILE"] = self.old
        os.unlink(self.tmp.name)

    def _det(self, rows, state=None):
        return handle_turn(state or {}, {"matrix": {"name": "A", "rows": rows, "operation": "det"}}, deps(self.llm))

    def test_match_ignores_operation_and_number_format(self):
        p = ExtractedProblem(operation="eigen", matrices={"A": [["2", "1", "1"], ["4", "3.0", "3"], ["8", "7", "18/2"]]})
        self.assertEqual(EH.match(p)["id"], "E1")
        p = ExtractedProblem(operation="det", matrices={"A": [["2", "1"], ["1", "2"]]})
        self.assertIsNone(EH.match(p))
        # 連立方程式は拡大係数行列でも一致する
        p = ExtractedProblem(operation="solve", matrices={"Ab": [["1", "1", "3"], ["1", "-1", "1"]]})
        self.assertEqual(EH.match(p)["id"], "E2")

    def test_exercise_gives_hint_not_answer(self):
        resp, st = self._det([["2", "1", "1"], ["4", "3", "3"], ["8", "7", "9"]])
        n_steps = len(resp["debug"]["calc_result"]["steps"])
        answer = resp["debug"]["calc_result"]["answer"]
        self.assertEqual(resp["kind"], "answer")
        self.assertIn("答えは出さずにヒント", resp["text_md"])
        self.assertEqual(len(resp["steps"]), 1)
        self.assertNotIn(answer, resp["text_md"])
        self.assertIsNotNone(resp["check_question"])
        self.assertEqual(resp["figures"], [])
        self.assertEqual([c["id"] for c in resp["chips"]], ["next_hint"])
        # 次のヒントで 1 段ずつ増えるが、最後の段は出さない
        for _ in range(n_steps + 2):
            resp, st = handle_turn(st, {"choice_id": "next_hint"}, deps(self.llm))
        self.assertLessEqual(len(resp["steps"]), n_steps - 1)  # 2 次の行列式の値の段も出さない（2026-12-21）
        self.assertGreaterEqual(len(resp["steps"]), 2)
        self.assertEqual(resp["chips"], [])
        # 「解き方を見る」でも答えは出ない
        resp, st = handle_turn(st, {"choice_id": "show_solution"}, deps(self.llm))
        self.assertLessEqual(len(resp["steps"]), n_steps - 1)

    def test_answer_is_checked_without_revealing(self):
        _, st = self._det([["2", "1", "1"], ["4", "3", "3"], ["8", "7", "9"]])
        resp, st = handle_turn(st, {"answer": "5"}, deps(self.llm))
        self.assertEqual(resp["kind"], "check_result")
        self.assertNotIn("解き方を見る", [c["label"] for c in resp["chips"]])
        resp, st = handle_turn(st, {"answer": "4"}, deps(self.llm))  # 2*(27-21) - 1*(36-24) + 1*(28-24) = 4
        self.assertIn("正解", resp["text_md"])

    def test_other_matrices_still_get_full_answer(self):
        resp, _ = self._det([["2", "1"], ["1", "2"]])
        self.assertNotIn("ヒント", resp["text_md"])
        self.assertGreaterEqual(len(resp["steps"]), 1)

    def test_no_file_means_feature_off(self):
        os.environ["TUTOR_EXERCISES_FILE"] = self.tmp.name + ".missing"
        resp, _ = self._det([["2", "1", "1"], ["4", "3", "3"], ["8", "7", "9"]])
        self.assertNotIn("答えは出さずにヒント", resp["text_md"])


if __name__ == "__main__":
    unittest.main()
