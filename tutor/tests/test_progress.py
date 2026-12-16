"""掃き出しの途中で「次は何をすればいい？」と聞かれたとき、学生がどこまで済ませたかをシステムの手順と照らし合わせる（progress.py）。

セット A の確かめで、2 行目だけ消した学生に、同じ列の残りの一手（3 行目を消す）を飛ばして次の列を案内した（6 回中 5 回）。
数はセット A と別のものを使う。
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "core")]
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")

from test_qa_flow import Searcher, U, _aj  # noqa: E402
from test_v2_turn import FakeLLM, classify_json, deps  # noqa: E402
from v2 import calc_tools as CTL  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2 import progress as PR  # noqa: E402
from v2 import turn as T  # noqa: E402

EQS = ["x+2y-z=3", "3x+y+z=8", "x-y+2z=2"]
SYS = "x+2y-z=3, 3x+y+z=8, x-y+2z=2 を掃き出し法で解いていて、"
TOOL = CTL.run({"tool": "linear_system", "args": {"equations": EQS, "operation": "solve", "method": "row_reduction"}})
SAME_STEP = "同じ段の残りの「3行 − 1行」"


class NextStepNoteTests(unittest.TestCase):
    def note(self, q, tools=None):
        return PR.next_step_note(q, [TOOL] if tools is None else tools)

    def test_row_after_the_first_operation(self):
        for q in (SYS + "2行目から1行目の3倍を引いたら (0 -5 4 | -1) になった。次は何をすればいい？",
                  SYS + "2行目が [0, -5, 4, -1] になりました。このあとどうすれば？",
                  SYS + "(0, −5, 4 | −1) になった。次は？"):
            with self.subTest(q):
                n = self.note(q)
                self.assertIn("「2行 − 3×1行」は済んでいる", n)
                self.assertIn(SAME_STEP, n)

    def test_operation_without_the_row(self):
        for q in (SYS + "2行目から1行目の3倍を引いた。次は何をすればいい？", SYS + "R2-3R1 をした。次は？",
                  SYS + "２行目から１行目の３倍を引きました。この後は？"):
            with self.subTest(q):
                self.assertIn(SAME_STEP, self.note(q))

    def test_whole_column_done_goes_to_the_next_step(self):
        n = self.note(SYS + "(0 -5 4 | -1) と (0 -3 3 | -1) になった。次は？")
        self.assertIn("次の段の「(2,2) 成分を1にする（Ⅱ）」（2行 × (−1/5)）", n)
        self.assertNotIn("同じ段の残り", n)

    def test_says_nothing_when_it_does_not_match(self):
        for q in (SYS + "2行目から1行目の3倍を引いたら (0 -5 2 | -1) になった。次は何をすればいい？",  # 学生の行が誤り
                  SYS + "2行目から1行目の2倍を引いた。次は？",                                           # 倍数が違う
                  SYS + "2行目から1行目の3倍を引いたら (0 -5 4 | -1) になった。合ってる？",              # 次を聞いていない
                  SYS + "どこから始めればいい？"):                                                         # 学生の行・操作が無い
            with self.subTest(q):
                self.assertEqual(self.note(q), "")
        mx = CTL.run({"tool": "matrix_expr", "args": {"matrices": {"A": [[1, 2], [3, 4]]}, "expr": "A^2"}})
        self.assertEqual(self.note("A = [[1,2],[3,4]] の 2 乗を計算して (7 10) になった。次は？", [mx]), "")

    def test_coordinates_next_to_成分_are_not_rows(self):
        self.assertEqual(PR.student_rows("(2,1) 成分を0にしたら (0 -5 4 | -1) になった"), [[0, -5, 4, -1]])


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "1", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0", "TUTOR_CALC_PROGRAM": "0"})
class NextStepInTheAnswerTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_note_reaches_the_answer_and_compose_models(self):
        q = SYS + "2行目から1行目の3倍を引いたら (0 -5 4 | -1) になった。次は何をすればいい？"
        plan = {"asks": [{"text": "連立方程式を解く", "kind": "compute"}, {"text": "次の操作", "kind": "explain"}],
                "calcs": [{"tool": "linear_system", "args": {"equations": EQS, "operation": "solve", "method": "row_reduction"}}]}
        seen = {}

        def answers(llm, task, system, user, **kw):
            seen.setdefault(task, (system, user))
            return {"answers": [{"id": "Q1", "answer": "BBB です。", "cite": ["Q1-2"], "calc": False, "silent": False}]}

        def compose(llm, task, system, user, **kw):
            seen.setdefault(task, (system, user))
            return "次は 3 行目から 1 行目を引きます。"

        llm = FakeLLM(plan=json.dumps(plan, ensure_ascii=False), classify=classify_json(goal="procedure", search_query="テスト"),
                      answerable=_aj("full"), qa_subs=json.dumps({"subs": [{"ask": 2, "q": "小問1"}]}, ensure_ascii=False),
                      plan_match=json.dumps({"checks": [{"asked": "連立方程式の解", "calc": 1, "computed": "連立方程式の解", "skipped": False,
                                                         "same": True, "part": False}]}, ensure_ascii=False),
                      concept_terms='{"terms": []}', **{"*": "{}"})
        with mock.patch("v2.thinkcall.json_obj", side_effect=answers), mock.patch("v2.thinkcall.text", side_effect=compose):
            resp, _ = T.handle_turn({}, {"text": q, "prefs": {"inline_figures": False}}, deps(llm, Searcher()))
        self.assertIn(SAME_STEP, seen["qa_answer"][1])
        self.assertIn(SAME_STEP, seen["qa_compose"][1])
        self.assertIn("学生の今の位置", seen["qa_compose"][0])   # 使い方の決まりも届く
        self.assertIn(SAME_STEP, resp["debug"]["qa"]["next_step"])
        self.assertIn("3 行目から 1 行目を引きます", resp["text_md"])


if __name__ == "__main__":
    unittest.main()
