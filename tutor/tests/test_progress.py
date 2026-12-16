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
SAME_STEP = "同じ段の残りの「3行 − 1行」"                      # 行列全体が見えたとき（言い切る）
COND = "学生が「3行 − 1行」をまだしていなければ、それが次の一手"   # 一部だけ見えたとき（条件をつける）


class NextStepNoteTests(unittest.TestCase):
    def note(self, q, tools=None):
        return PR.next_step_note(q, [TOOL] if tools is None else tools)

    def test_row_after_the_first_operation(self):
        for q in (SYS + "2行目から1行目の3倍を引いたら (0 -5 4 | -1) になった。次は何をすればいい？",
                  SYS + "2行目が [0, -5, 4, -1] になりました。このあとどうすれば？",
                  SYS + "(0, −5, 4 | −1) になった。次は？"):
            with self.subTest(q):
                n = self.note(q)
                self.assertIn("学生が書いた「2行 − 3×1行」は", n)
                self.assertIn(COND, n)
                self.assertNotIn(SAME_STEP, n)

    def test_operation_without_the_row(self):
        for q in (SYS + "2行目から1行目の3倍を引いた。次は何をすればいい？", SYS + "R2-3R1 をした。次は？",
                  SYS + "２行目から１行目の３倍を引きました。この後は？"):
            with self.subTest(q):
                self.assertIn(COND, self.note(q))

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

    def test_full_width_rows(self):
        self.assertEqual(PR.student_rows("(2,1) 成分を0にしたら (０ －５ ４ | －１) になった"), [[0, -5, 4, -1]])


def ls(eqs):
    return CTL.run({"tool": "linear_system", "args": {"equations": eqs, "operation": "solve", "method": "row_reduction"}})


def mop(op, A):
    return CTL.run({"tool": "matrix_op", "args": {"operation": op, "A": A}})


class ReviewCasesTests(unittest.TestCase):
    """push 前の Opus のレビューで、誤った位置・誤った次の操作を言った入力（どれも何も言わないか、正しい位置を言う）。"""

    def silent(self, q, tool):
        self.assertEqual(PR.next_step_note(q, [tool]), "", q)

    def test_rows_of_the_problem_itself_are_not_progress(self):
        t = ls(["y+2z=1", "x+y+z=2", "2x+y+3z=3"])   # 最初の段が行の入れかえ
        self.silent("(0 1 2 | 1), (1 1 1 | 2), (2 1 3 | 3) を書き写しました。まず何をすれば？どうすればいい？", t)
        self.silent("(0 1 2 | 1), (1 1 1 | 2), (2 1 3 | 3) になった。次は？", t)

    def test_zero_row_is_not_evidence(self):
        self.silent("2行目から1行目の2倍を引いたら (0 0 0) になった。次は？", mop("rank", [[1, 2, 3], [2, 4, 6], [1, 3, 5]]))

    def test_other_rows_must_fit_the_position(self):
        self.silent(SYS + "(1 2 -1 | 3), (0 1 -4/5 | 1/5), (1 -1 2 | 2) になった。次は？", TOOL)   # 3 行目がまだ元のまま
        self.silent(SYS + "3行目から2行目の3/5倍を引いて (0 0 3/5 | -2/5) になった。2行目は (0 -5 4 | -1) のまま。次は？", TOOL)

    def test_operation_written_with_the_rows_must_be_done(self):
        self.silent(SYS + "(0 -5 4 | -1) と (0 -3 3 | -1) になって、さらに3行目に2行目の3倍を足しました。次は？", TOOL)

    def test_narrative_next_and_check_questions(self):
        self.silent(SYS + "次に3行目から1行目を引いたら (0 -3 3 | -1)。合っていますか？", TOOL)
        self.silent(SYS + "2行目から1行目の3倍を引いて、そのあと3行目からも引きました。合っていますか？", TOOL)

    def test_steps_that_cannot_be_read_stop_the_note(self):
        self.silent("2行目から1行目を引きました。次は？", ls(["x+y=1", "x+a*y=2"]))

    def test_determinant_and_lu_are_not_used(self):
        self.silent("2行目から1行目の2倍を引いたら (0 -1 1) になった。次は？", mop("det", [[1, 2, 3], [2, 3, 7], [1, 1, 1]]))

    def test_r_notation_with_other_coefficients_is_not_read(self):
        for q in ("2R2-R1 をしました。次は？", "R2-R1×3 をしました。次は？", "R3+R2*3 をしました。次は？"):
            with self.subTest(q):
                self.assertEqual(PR.student_ops(q), [])

    def test_abbreviated_or_unread_operations(self):
        # 省略した並べ方：読めた片方だけを済んだとして、もう片方（済んだ操作）を次の一手と言っていた（再レビュー）
        for q in ("2行目から1行目の3倍、3行目から1行目を引きました。次は？", "2行目から1行目の3倍を、3行目から1行目を引きました。次は？",
                  "2行目から1行目の3倍を引き、3行目からも1行目を引きました。次は？", "2行目から1行目の3倍を引きました。3行目も消しました。次は？",
                  "2行目と3行目を入れかえてから消して、(0 -3 3 | -1) になりました。次は？",
                  # 数字 + 行でない書き方（再々レビュー）
                  "2行目から1行目の3倍を引いて、三行目からも一行目を引きました。次は？",
                  "2行目から1行目の3倍を引いて、3番目の行からも引きました。次は？",
                  "2行目から1行目の3倍を引いて、3つ目の式からも1つ目の式を引きました。次は？",
                  "1列目は全部消しました。2行目から1行目の3倍を引いたので。次は？"):
            with self.subTest(q):
                self.silent(SYS + q, TOOL)
        self.assertEqual(PR.unread_row_mentions("2行目から1行目の3倍を引いたら (0 -5 4 | -1) になった"), 0)
        self.assertEqual(PR.unread_row_mentions("2行目が [0, -5, 4, -1] になりました"), 0)

    def test_whole_matrix_is_compared_row_by_row(self):
        n = PR.next_step_note(SYS + "(1 2 -1 | 3), (0 -5 4 | -1), (1 -1 2 | 2) になった。次は？", [TOOL])
        self.assertIn(SAME_STEP, n)
        self.silent(SYS + "(0 -5 4 | -1), (1 2 -1 | 3), (1 -1 2 | 2) になった。次は？", TOOL)   # 行の順が違う

    def test_ops_inside_brackets_and_other_wordings(self):
        # 括弧の中に書いた操作は確かめに残す（4 回目のレビュー：数の並びの括弧と一緒に取り除いていた）
        for q in ("2行目から1行目の3倍を引きました（3行目からも1行目を引きました）。次は？", "2行目から1行目の3倍を引きました（三行目も同様）。次は？",
                  "R2-3R1 をしました。R3 も同様です。次は？"):
            with self.subTest(q):
                self.silent(SYS + q, TOOL)
        # 一覧に無い言い回しで、ほかの操作をもうしていても、言い切らずに条件をつける
        for q in ("2行目から1行目の3倍を引きました。下の行も同様にしました。次は？", "2行目から1行目の3倍を引きました。1列目はもう全部0です。次は？"):
            with self.subTest(q):
                n = PR.next_step_note(SYS + q, [TOOL])
                self.assertIn(COND, n)
                self.assertNotIn(SAME_STEP, n)

    def test_later_step_from_one_row_is_conditional(self):
        # 3 行目を消していなくても同じ値になる行（5 回目のレビュー）：前の段が済んでいれば、と条件をつける
        n = PR.next_step_note(SYS + "2行目が (0 1 -4/5 | 1/5) になりました。次は？", [TOOL])
        self.assertIn("それより前の段の操作もすべて済んでいれば", n)
        n = PR.next_step_note(SYS + "1行目が (1 0 3/5 | 13/5)、2行目が (0 1 -4/5 | 1/5) になりました。次は？", [TOOL])
        self.assertIn("それより前の段の操作もすべて済んでいて、学生が「3行 + 3×2行」をまだしていなければ", n)
        self.assertNotIn("それより前の段", PR.next_step_note(SYS + "(0 -5 4 | -1) になった。次は？", [TOOL]))   # 最初の段
        n = PR.next_step_note(SYS + "(1 2 -1 | 3), (0 1 -4/5 | 1/5), (0 -3 3 | -1) になりました。次は？", [TOOL])
        self.assertNotIn("それより前の段", n)
        self.assertIn("次の段の「2列目の (1,2)・(3,2) 成分を0にする（Ⅰ）」", n)

    def test_hypothetical_is_not_done(self):
        self.silent(SYS + "2行目から1行目の3倍を引いたらどうなりますか？次は？", TOOL)

    def test_earlier_scaling_must_be_shown(self):
        t = ls(["2x+y+z=1", "x+3y+2z=2", "3x+y+4z=3"])   # 最初に 1 行を 1/2 倍する
        self.silent("2行目が (0 5/2 3/2 | 3/2) になりました。次はどうすれば？", t)
        n = PR.next_step_note("(1 1/2 1/2 | 1/2) と (0 5/2 3/2 | 3/2) になりました。次はどうすれば？", [t])
        self.assertIn("学生が「3行 − 3×1行」をまだしていなければ", n)

    def test_coordinates_are_not_rows(self):
        self.silent("(1,2)の所はこの後どうなりますか？1行目を3で割りました", mop("rref", [[3, 6], [1, 4]]))
        self.assertEqual(PR.student_rows("(2,1) の成分と (1,2)要素"), [])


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
        self.assertIn(COND, seen["qa_answer"][1])
        self.assertIn(COND, seen["qa_compose"][1])
        self.assertIn("学生の今の位置", seen["qa_compose"][0])   # 使い方の決まりも届く
        self.assertIn(COND, resp["debug"]["qa"]["next_step"])
        self.assertIn("3 行目から 1 行目を引きます", resp["text_md"])


if __name__ == "__main__":
    unittest.main()
