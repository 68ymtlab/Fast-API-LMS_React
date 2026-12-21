"""手順の段ごとの「ここが分からない」（2026-12-21）：一緒に一手（小さな計算を 1 つさせて正誤だけ返す）と、言葉の説明
（材料に無い数を書いた説明は使わない）。ヒントで値を伏せた段は、答える前に値を出さない。"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")

from test_v2_turn import DET_TEXT, GOOD_DET_EXPLAIN, FakeLLM, deps  # noqa: E402
from v2 import step_help as SH  # noqa: E402
from v2.turn import handle_turn  # noqa: E402


def _d(**kw):
    return deps(FakeLLM(calc_explain=GOOD_DET_EXPLAIN, **kw))


class StepHelpTest(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("TUTOR_ASK_REVEAL")
        os.environ["TUTOR_ASK_REVEAL"] = "1"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("TUTOR_ASK_REVEAL", None)
        else:
            os.environ["TUTOR_ASK_REVEAL"] = self._old

    def _answered(self):
        resp, st = handle_turn({"reveal_pref": "answer"}, {"text": DET_TEXT}, _d())
        self.assertTrue(resp["steps"][0].get("detail"))
        self.assertTrue(st["step_view"]["shown"])
        return st

    def test_try_one_then_grade_without_telling_the_value(self):
        st = self._answered()
        resp, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        self.assertEqual(resp["check_question"]["title"], "やってみよう")
        self.assertIn("step_explain:0", [o["id"] for o in resp["options"]])
        value = st["step_q"]["value"]
        wrong = str(int(value) + 5)
        resp, st = handle_turn(st, {"answer": wrong}, _d())
        self.assertIn("もう一度", resp["text_md"])
        self.assertIsNotNone(st["step_q"])  # まだ答えを待つ
        resp, st = handle_turn(st, {"answer": value}, _d())
        self.assertIn("正解", resp["text_md"])
        self.assertIsNone(st["step_q"])
        self.assertTrue(any(o["id"].startswith("step_next:0:") for o in resp["options"]))

    def test_typed_stuck_message_points_to_the_step(self):
        st = self._answered()
        self.assertEqual(SH.stuck_step(st, "1段目が分からない"), 0)
        self.assertEqual(SH.stuck_step(st, "ここがわからない"), len(st["step_view"]["shown"]) - 1)
        self.assertIsNone(SH.stuck_step(st, "行列式って何？"))
        resp, st = handle_turn(st, {"text": "1段目が分からない"}, _d())
        self.assertEqual((resp.get("check_question") or {}).get("title"), "やってみよう")

    def test_explain_falls_back_when_the_model_writes_new_numbers(self):
        st = self._answered()
        resp, st = handle_turn(st, {"choice_id": "step_explain:0"}, _d(step_explain="1 列目を 0 にします。答えは 987 です。"))
        self.assertNotIn("987", resp["text_md"])
        self.assertIn("数の例で見てみます", resp["text_md"])  # モデルの文を捨てて、決まった 1 文と数の例
        self.assertIn("**1 段目：", resp["text_md"])
        good = "1 列目の (1,1) より下を 0 にする段です。下の行から上の行の何倍かを引くと、1 列目が 0 になります。"
        resp, st = handle_turn(st, {"choice_id": "step_explain:0"}, _d(step_explain=good))
        body = resp["text_md"]
        self.assertIn("1 列目の (1,1) より下を 0 にする段です。\n\n下の行から", body)  # 1 文ずつの段落
        self.assertIn("**数で見ると**", body)  # 行の操作は順に進む段：番号付きで全部
        self.assertTrue(body.index("段です。") < body.index("**数で見ると**"))

    def test_parallel_example_shows_one_cell_and_hides_values_in_hints(self):
        from v2 import calc_tools as C
        from v2.turn import hint_view_steps

        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"P": [[3, 1], [2, -1]], "R": [[1, 4], [0, 2]]}, "expr": "PR, RP"}})
        block = SH._example_block(t.steps[0])
        self.assertIn("1 つだけ見てみる：(1, 1) 成分", block)
        self.assertIn("残りの 3 つも同じやり方です。", block)
        self.assertIn("= 3", block)
        hidden = SH._example_block(hint_view_steps(t.steps, 1)[0])
        self.assertNotIn("= 3", hidden)
        self.assertIn("自分で計算", hidden)

    def test_hidden_step_value_is_not_shown_before_answering(self):
        from v2 import calc_tools as C
        from v2.turn import hint_view_steps

        t = C.run({"tool": "matrix_expr", "args": {"matrices": {"P": [[3, 1], [2, -1]], "R": [[1, 4], [0, 2]]}, "expr": "PR, RP"}})
        view = hint_view_steps(t.steps, 1)
        self.assertTrue(view[0]["hidden"])
        st = {"step_view": {"shown": view, "full": [x for x in t.steps if x.get("detail")], "echo": None}}
        resp, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        self.assertEqual(st["step_q"]["value"], "3")  # PR の (1,1) 成分 3×1 + 1×0
        self.assertIn("3 \\times 1 + 1 \\times 0", resp["text_md"])  # 式は見せる
        self.assertNotIn("= 3", resp["text_md"])  # 値は答える前に出さない


class StepHelpReviewTest(unittest.TestCase):
    """2026-12-21 astra6.3 のレビューの指摘：数の読み方を 1 つに、古いボタン・別の段の数を受けない、文全体で「分からない」を見る、
    説明に数を書かせない、確認問題の答えのターンで段を消さない。"""

    def setUp(self):
        self._old = os.environ.get("TUTOR_ASK_REVEAL")
        os.environ["TUTOR_ASK_REVEAL"] = "1"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("TUTOR_ASK_REVEAL", None)
        else:
            os.environ["TUTOR_ASK_REVEAL"] = self._old

    def _answered(self):
        resp, st = handle_turn({"reveal_pref": "answer"}, {"text": DET_TEXT}, _d())
        return st

    def test_number_parser_reads_only_one_number(self):
        from fractions import Fraction

        for text, want in [("−5", -5), ("８", 8), ("(-2)", -2), ("\\frac{5}{3}", Fraction(5, 3)), ("- \\frac{1}{4}", Fraction(-1, 4)),
                           ("1.5", Fraction(3, 2)), ("9/4", Fraction(9, 4))]:
            self.assertEqual(SH.parse_number(text), want, text)
        for text in ["(1,2)", "2+6", "x", "__import__('os')", "1e3", "\\sqrt{2}", "三", "1 2", "3\n4", "2²", "½"]:
            self.assertIsNone(SH.parse_number(text), text)

    def test_expression_answer_is_not_graded(self):
        st = self._answered()
        resp, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        gold = int(st["step_q"]["value"])
        resp, st = handle_turn(st, {"answer": f"{gold - 1}+1"}, _d())
        self.assertIn("読み取れません", resp["text_md"])  # 式は採点しない（正解とも誤りとも言わない）
        self.assertIsNotNone(st["step_q"])

    def test_only_issued_step_buttons_are_taken(self):
        st = self._answered()
        resp, st2 = handle_turn(st, {"choice_id": "step_help:-1"}, _d())
        self.assertIn("どの段のことか", resp["text_md"])
        resp, st2 = handle_turn(st, {"choice_id": "step_next:0:2"}, _d())  # 出していない「次の 1 つ」
        self.assertIn("どの段のことか", resp["text_md"])
        self.assertIsNone(st2.get("step_q"))

    def test_explaining_another_step_drops_the_pending_number(self):
        st = self._answered()
        resp, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        resp, st_same = handle_turn(st, {"choice_id": "step_explain:0"}, _d(step_explain="下の行から上の行を引く段です。"))
        self.assertIsNotNone(st_same["step_q"])  # 同じ段の説明を読んでから答えてよい
        if len(st["step_view"]["shown"]) > 1:
            resp, st_other = handle_turn(st, {"choice_id": "step_explain:1"}, _d(step_explain="行を入れかえる段です。"))
            self.assertIsNone(st_other["step_q"])

    def test_stuck_needs_the_whole_message(self):
        st = self._answered()
        self.assertEqual(SH.stuck_step(st, "1段目がよく分からないです。"), 0)
        self.assertIsNotNone(SH.stuck_step(st, "もっと細かく"))
        for text in ["ここは難しくない", "3段階の違いが分からない", "ここが分からないけど、行列式の定義は？"]:
            self.assertIsNone(SH.stuck_step(st, text), text)

    def test_explanation_must_not_carry_values(self):
        self.assertEqual(SH.stray_numbers("1 行目と 2 列目を見ます。(1, 2) 成分を 0 にします。", ""), [])
        self.assertEqual(SH.stray_numbers("2A と 3B を足します。", "2A-3B を計算する"), [])
        self.assertEqual(SH.stray_numbers("1 行目から 2 行目の 5 倍を引きます。", "2列目を0にする 1行 − 5×2行"), [])
        self.assertTrue(SH.stray_numbers("答えは -6 です。", ""))
        self.assertTrue(SH.stray_numbers("結果は七です。", ""))

    def test_step_view_survives_a_check_answer_turn(self):
        st = self._answered()
        resp, st = handle_turn(st, {"answer": "12345"}, _d())
        self.assertTrue(st.get("step_view"))
        resp, st = handle_turn(st, {"choice_id": "step_explain:0"}, _d(step_explain="下の行から上の行を引く段です。"))
        self.assertNotIn("どの段のことか", resp["text_md"])


class AnswerRoutingTest(unittest.TestCase):
    """欄の答えの行き先は、直前のターンで出した欄（last_cq）で決める。「やってみよう」の途中でも、そのあと確認問題の欄を
    出したなら、確認問題として採点する（2026-12-21 astra6.3 のレビュー：画面は欄の id を送らない）。"""

    def test_check_question_box_after_step_box(self):
        st = StepHelpTest._answered(StepHelpTest())
        resp, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        self.assertTrue(st["last_cq"].startswith("step"))
        self.assertIsNotNone(st["step_q"])
        st = dict(st, last_cq="cq_other")  # 確認問題の欄が出ている
        resp, st2 = handle_turn(st, {"answer": "7"}, _d())
        self.assertNotEqual(resp["debug"].get("route"), "step_help_answer")
        st = dict(st, last_cq="step0_0", step_q=None)
        resp, _ = handle_turn(st, {"answer": "7"}, _d())
        self.assertIn("もう終わっています", resp["text_md"])


    def test_stale_step_box_id(self):
        st = StepHelpTest._answered(StepHelpTest())
        _, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        _, st = handle_turn(st, {"answer": st["step_q"]["value"]}, _d())
        self.assertTrue(st["step_offer"])
        i, k = st["step_offer"]
        _, st = handle_turn(st, {"choice_id": f"step_next:{i}:{k}"}, _d())
        old_box = SH.box_id(st, 0, 0)
        resp, st2 = handle_turn(st, {"answer": "0", "answer_to": old_box}, _d())
        self.assertIn("採点していません", resp["text_md"])
        self.assertEqual(resp["check_question"]["id"], SH.open_box_id(st2))  # 今の問いの欄をもう一度出す
        self.assertEqual(st2["step_q"]["attempts"], 0)

    def test_button_wording_and_check_box(self):
        st = StepHelpTest._answered(StepHelpTest())
        self.assertEqual(SH.stuck_step(st, "2段目を教えて"), 1)
        self.assertIsNotNone(SH.stuck_step(st, "この段を教えてください"))
        st["check_q"] = {"id": "cq_w", "text_md": "問い", "answer_format": "number", "gold": {"type": "number", "value": "5"}}
        resp, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        self.assertIn("言葉で説明して", [o["label"] for o in resp["options"]])
        value = int(st["step_q"]["value"])
        resp, st = handle_turn(st, {"answer": str(value + 7)}, _d())
        self.assertTrue(resp["text_md"].startswith("違います"))
        resp, st = handle_turn(st, {"answer": str(-value) if value else "1"}, _d())
        if value:
            self.assertTrue(resp["text_md"].startswith("惜しいです"))
        resp, st = handle_turn(st, {"choice_id": "step_explain:0"}, _d())
        self.assertEqual((resp.get("check_question") or {}).get("title"), "やってみよう")  # やりかけの問いが先
        st["step_q"] = None
        resp, st = handle_turn(st, {"choice_id": "step_explain:0"}, _d())
        self.assertEqual(resp["check_question"]["id"], "cq_w")  # 確認問題の欄を付け直す
        st["step_view"]["hint"] = True
        self.assertEqual(SH.explain_label(st), "例で見る")

    def test_box_ids_differ_between_step_views(self):
        st = StepHelpTest._answered(StepHelpTest())
        a = SH.box_id(st, 0, 0)
        st["turn"] = int(st.get("turn") or 0) + 3
        SH.record(st, st["step_view"]["shown"], None)
        self.assertNotEqual(a, SH.box_id(st, 0, 0))

    def test_wrong_check_answer_closes_step_item(self):
        st = StepHelpTest._answered(StepHelpTest())
        _, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        st["check_q"] = {"id": "cq_t", "text_md": "問い", "answer_format": "number", "gold": {"type": "number", "value": "5"}}
        st["last_cq"] = "cq_t"
        resp, st = handle_turn(st, {"answer": "4"}, _d())
        self.assertEqual(resp["debug"]["route"], "check_answer")
        self.assertIsNone(st["step_q"])
        resp, _ = handle_turn(st, {"text": "5"}, _d())
        self.assertNotEqual(resp["debug"]["route"], "step_help_answer")

    def test_answer_to_old_check_question(self):
        st = StepHelpTest._answered(StepHelpTest())
        st["check_q"] = {"id": "cq_now", "text_md": "問い", "answer_format": "number", "gold": {"type": "number", "value": "5"}}
        resp, _ = handle_turn(st, {"answer": "5", "answer_to": "cq_before"}, _d())
        self.assertEqual(resp["debug"]["route"], "check_stale")
        self.assertEqual(resp["check_question"]["id"], "cq_now")

    def test_bare_number_after_offer_reshows_check_box(self):
        st = StepHelpTest._answered(StepHelpTest())
        _, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        _, st = handle_turn(st, {"answer": st["step_q"]["value"]}, _d())
        self.assertTrue(st["step_offer"])
        st["check_q"] = {"id": "cq_test", "text_md": "問い", "answer_format": "number", "gold": {"type": "number", "value": "5"}}
        resp, st2 = handle_turn(st, {"text": "9"}, _d())
        self.assertEqual((resp.get("check_question") or {}).get("id"), "cq_test")
        self.assertEqual(st2["last_cq"], "cq_test")
        resp, _ = handle_turn(st2, {"answer": "5"}, _d())
        self.assertEqual(resp["debug"].get("route"), "check_answer")

    def test_wrapped_number_in_chat_grades_the_step(self):
        # 「0です」と文で打つと数と読めず、前の確認問題の「値が違います」になった（2026-12-21 astra6.3 のレビュー）
        st = StepHelpTest._answered(StepHelpTest())
        _, st = handle_turn(st, {"choice_id": "step_help:0"}, _d())
        st["check_q"] = {"id": "cq_w2", "text_md": "問い", "answer_format": "number", "gold": {"type": "number", "value": "5"}}
        value = st["step_q"]["value"]
        resp, st2 = handle_turn(st, {"text": f"{value}です"}, _d())
        self.assertNotEqual(resp["debug"]["route"], "check_answer")
        self.assertIn("正解", resp["text_md"])
        for text in ["たぶん 5 です", "5 か 6 です"]:
            resp, st3 = handle_turn(st, {"text": text}, _d())
            self.assertNotEqual(resp["debug"]["route"], "check_answer", text)
            self.assertIsNotNone(st3["step_q"], text)

    def test_wrapped_number_parser(self):
        for text, want in [("0です", 0), ("答えは 3", 3), ("-1 かな？", -1), ("7/2 だと思います。", 3.5)]:
            self.assertEqual(SH.parse_number(text), want, text)
        for text in ["です", "3 と 4 です", "x です"]:
            self.assertIsNone(SH.parse_number(text), text)

    def test_hint_view_explanations_are_not_written_by_the_model(self):
        st = StepHelpTest._answered(StepHelpTest())
        st["step_view"]["hint"] = True
        resp, _ = handle_turn(st, {"choice_id": "step_explain:0"}, _d(step_explain="1 列目を 0 にします。答えは 987 です。"))
        self.assertNotIn("987", resp["text_md"])
        self.assertEqual(resp["debug"]["step_explain"]["fallback"], "hint")


if __name__ == "__main__":
    unittest.main()
