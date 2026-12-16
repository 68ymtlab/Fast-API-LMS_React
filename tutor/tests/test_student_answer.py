"""解が無数にある連立方程式に、学生が解の 1 つだけを答えとして見せたときの確かめ（student_answer.py）。

セット A の確かめで「はい、解の一つとしては正しいです」で始め、一般解を任意のように書いた回答が出た。数はセット A と別のものを使う。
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
from v2 import student_answer as SAN  # noqa: E402
from v2 import turn as T  # noqa: E402

EQS = ["x+y+2z=3", "2x+3y+z=4", "3x+4y+3z=7"]   # 一般解 x = 5 − 5t, y = −2 + 3t, z = t
SYS = "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 を解いたら "


def solve(eqs):
    return CTL.run({"tool": "linear_system", "args": {"equations": eqs, "operation": "solve", "method": "row_reduction"}})


TOOL = solve(EQS)


class PartialSolutionNoteTests(unittest.TestCase):
    def note(self, q, tools=None):
        return SAN.partial_solution_note(q, [TOOL] if tools is None else tools)

    def test_one_solution_is_called_incomplete(self):
        for q, at in ((SYS + "x=5, y=-2, z=0 になった。これで答えになってる？", "t = 0"),
                      (SYS + "x = 0, y = 1, z = 1 になりました。合っていますか？", "t = 1"),
                      (SYS + "(x, y, z) = (10, -5, -1) が出た。これが答え？", "t = -1"),
                      ("x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 を解いたら ｘ＝５，ｙ＝－２，ｚ＝０ になった。これでいい？".replace("ｘ", "x").replace("ｙ", "y").replace("ｚ", "z"),
                       "t = 0")):
            with self.subTest(q):
                n = self.note(q)
                self.assertIn("解の 1 つ（" + at + " のとき）", n)
                self.assertIn("答えとしては不完全", n)
                self.assertIn("x = 5 − 5t", n)

    def test_says_nothing_otherwise(self):
        for q in (SYS + "x=5-5t, y=-2+3t, z=t になった。これで答えになってる？",   # 一般解を書いた
                  SYS + "x=5, y=-2, z=1 になった。これで答えになってる？",          # 方程式を満たさない（ふつうの誤答）
                  SYS + "x=5, y=-2 になった。これで答えになってる？",               # z が無い
                  SYS + "x=5, y=-2, z=0, x=0 になった。合ってる？",                 # 同じ未知数に違う数
                  SYS + "x=5, y=-2, z=0 になった。次はどうすれば？"):              # 正誤を聞いていない
            with self.subTest(q):
                self.assertEqual(self.note(q), "")
        # Opus のレビューの例：特殊解を求める問題・条件の値・空白入りの一般解・数の読み違え・正誤以外の問い・空白入りの式
        for q in ("x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 の z = 0 のときの解を求めよ。x = 5, y = -2 になった。合ってる？",
                  "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 の解を 1 つ求めよ。解いたら x = 5, y = -2, z = 0 になった。合ってる？",
                  SYS + "x = 5 − 5z, y = −2 + 3z になった。たとえば z=0 なら x=5, y=-2。これで答えになってる？",
                  SYS + "x=5, y=-2, z=0．5 になった。これで答えになってる？",
                  SYS + "x=5／3, y=-2, z=0 になった。これで答えになってる？",
                  "解が無数にあって、x=5, y=-2, z=0 を見つけた。一般解はどう書く？",
                  SYS + "x=5, y=-2, z=0 を見つけた。次はどうすればいいですか？",
                  "x = 5, y = -2, z = 0 は x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 の解として正しい？",
                  "固有ベクトルを求めたら (x, y, z) = (5, -2, 0) になった。これで答えになってる？",
                  # 再レビュー：ベクトルの形の一般解・解を 1 つ求める言い回し
                  SYS + "(x, y, z) = (5, -2, 0) + t(-5, 3, 1) になった（t は実数）。これで答えになってる？",
                  "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 の z = 0 となる解を求めよ。解いたら x = 5, y = -2, z = 0 になった。合ってる？",
                  "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 の解の一例を挙げよ。解いたら x = 5, y = -2, z = 0 になった。合ってる？",
                  "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 の解を1つ見つけよ。解いたら x = 5, y = -2, z = 0 になった。合ってる？"):
            with self.subTest(q):
                self.assertEqual(self.note(q), "")
        self.assertEqual(self.note(SYS + "x=5, y=-2, z=0 になった。これで答えになってる？", [TOOL, solve(["x+y+z=0", "2x+2y+2z=0"])]), "")
        one = solve(["x+y=3", "x-y=1"])
        self.assertEqual(self.note("x+y=3, x-y=1 を解いたら x=2, y=1 になった。合ってる？", [one]), "")   # 解が 1 つ

    def test_parts_of_the_equations_are_not_student_values(self):
        self.assertEqual(SAN.student_values("x+2y-z=3, 2x+y=0 を解いて", ["x", "y", "z"]), None)
        self.assertEqual(SAN.student_values("x+2y-z=3 を解いたら x=1, y=1, z=0", ["x", "y", "z"]), {"x": 1, "y": 1, "z": 0})
        self.assertEqual(SAN.student_values("x + 2y - z = 3, 2x + y + z = 4 を解いたら x = 1, y = 1, z = 0", ["x", "y", "z"]),
                         {"x": 1, "y": 1, "z": 0})   # 空白入りの式の「+ z = 4」は読まない
        self.assertIsNone(SAN.student_values("x + y − z = 0, 2x ＋ 2y − 2z = 0 を解いたら x = 1, y = −1 になった", ["x", "y", "z"]))
        n = SAN.partial_solution_note("x + y + 2z = 3, 2x + 3y + z = 4, 3x + 4y + 3z = 7 を解いたら x = 5, y = -2, z = 0 になった。"
                                      "これで答えになってる？", [TOOL])
        self.assertIn("t = 0 のとき", n)


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "1", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0", "TUTOR_CALC_PROGRAM": "0"})
class PartialSolutionInTheAnswerTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_note_reaches_the_answer_and_compose_models(self):
        q = SYS + "x=5, y=-2, z=0 になった。これで答えになってる？"
        plan = {"asks": [{"text": "x=5, y=-2, z=0 がこの連立方程式の答えか", "kind": "yesno"}],
                "calcs": [{"tool": "linear_system", "args": {"equations": EQS, "operation": "solve", "method": "row_reduction"}}]}
        seen = {}

        def answers(llm, task, system, user, **kw):
            seen.setdefault(task, (system, user))
            return {"answers": [{"id": "Q1", "answer": "BBB です。", "cite": ["Q1-2"], "calc": False, "silent": False}]}

        def compose(llm, task, system, user, **kw):
            seen.setdefault(task, (system, user))
            return "解の 1 つではありますが、それだけでは答えになっていません。"

        llm = FakeLLM(plan=json.dumps(plan, ensure_ascii=False), classify=classify_json(goal="procedure", search_query="テスト"),
                      answerable=_aj("full"), qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False),
                      concept_terms='{"terms": []}', **{"*": "{}"})
        with mock.patch("v2.thinkcall.json_obj", side_effect=answers), mock.patch("v2.thinkcall.text", side_effect=compose):
            resp, _ = T.handle_turn({}, {"text": q, "prefs": {"inline_figures": False}}, deps(llm, Searcher()))
        for task in ("qa_answer", "qa_compose"):
            self.assertIn("答えとしては不完全", seen[task][1])
        self.assertIn("学生の答えの確かめ", seen["qa_compose"][0])   # 使い方の決まりも届く
        self.assertIn("t = 0", resp["debug"]["qa"]["partial_solution"])

    def test_rewritten_follow_up_is_judged_on_the_student_words(self):
        """会話の途中で書き直した発言でも、学生の答えの確かめは学生の発言そのもので判定する（r17：書き直しが「〜を満たす解として」
        と言いかえると、解を 1 つ求める問いに見えて注記が出なくなった）。"""
        hist = [{"role": "user", "text": "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 を解いて"},
                {"role": "assistant", "kind": "answer", "text": "解は無数にあります。"}]
        said = "x=5, y=-2, z=0 になった。これで答えになってる？"
        rewritten = "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 を満たす解として x=5, y=-2, z=0 になった。これで答えになっていますか？"
        plan = {"asks": [{"text": "x=5, y=-2, z=0 がこの連立方程式の答えか", "kind": "yesno"}],
                "calcs": [{"tool": "linear_system", "args": {"equations": EQS, "operation": "solve", "method": "row_reduction"}}]}
        self.assertEqual(SAN.partial_solution_note(rewritten, [TOOL]), "")  # 書き直した文で判定すると出ない
        seen = {}

        def answers(llm, task, system, user, **kw):
            seen.setdefault(task, (system, user))
            return {"answers": [{"id": "Q1", "answer": "BBB です。", "cite": ["Q1-2"], "calc": False, "silent": False}]}

        def compose(llm, task, system, user, **kw):
            seen.setdefault(task, (system, user))
            return "解の 1 つではありますが、それだけでは答えになっていません。"

        llm = FakeLLM(plan=json.dumps(plan, ensure_ascii=False), classify=classify_json(goal="procedure", search_query="テスト"),
                      answerable=_aj("full"), qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False),
                      followup=json.dumps({"standalone": rewritten}, ensure_ascii=False),
                      concept_terms='{"terms": []}', **{"*": "{}"})
        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch("v2.thinkcall.json_obj", side_effect=answers), mock.patch("v2.thinkcall.text", side_effect=compose):
            resp, _ = T.handle_turn({"history": hist}, {"text": said, "prefs": {"inline_figures": False}}, deps(llm, Searcher()))
        self.assertEqual(resp["debug"]["followup"]["to"], rewritten)
        self.assertIn("t = 0", resp["debug"]["qa"]["partial_solution"])
        self.assertIn("答えとしては不完全", seen["qa_compose"][1])

    def test_values_in_the_previous_message(self):
        """答えを前の発言に書き、今は「これで答えになってる？」だけのとき（r18）。今の発言に値があれば、前の発言の言葉
        （「任意になるのはなぜ」）で黙らない（r19）。"""
        prev = "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 を解いたら x=5, y=-2, z=0 になった"
        ctx = T.Ctx({}, deps(FakeLLM()))
        ctx.said, ctx.said_prev = "これで答えになってる？", prev
        words = T._student_words(ctx)
        self.assertEqual(SAN.partial_solution_note(words[0], [TOOL]), "")
        self.assertIn("t = 0", SAN.partial_solution_note(words[1], [TOOL]))
        ctx.said, ctx.said_prev = "x=5, y=-2, z=0 は答えになってる？", "z が任意になるのはなぜ？"
        words = T._student_words(ctx)
        self.assertEqual(len(words), 1)
        self.assertIn("t = 0", SAN.partial_solution_note(words[0], [TOOL]))


if __name__ == "__main__":
    unittest.main()
