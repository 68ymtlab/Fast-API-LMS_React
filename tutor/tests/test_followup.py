"""会話の続きの短い発言を、前のやりとりから 1 つで読める質問に書き直す（core/v2/followup.py）。
LMS の画面の確認：「固有値ってなに？」→「もっと簡単に言って」で、話題が引き継がれず「教科書に無い」と答えた。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from v2 import followup as FU  # noqa: E402
from v2 import turn as TT  # noqa: E402
from test_v2_turn import FakeLLM, deps  # noqa: E402

HIST = [{"role": "user", "text": "固有値ってなに？"}, {"role": "assistant", "kind": "answer", "text": "固有値とは…"}]


class NeedsShortOnlyTests(unittest.TestCase):
    """TUTOR_FOLLOWUP=short：前の決め方（短く、前を指す言葉がある発言だけ）。"""

    def setUp(self):
        p = mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "short"})
        p.start()
        self.addCleanup(p.stop)

    def test_followups(self):
        for t in ["もっと簡単に言って", "じゃあ固有ベクトルは？", "なんで？具体例で見せて", "例を1つ出して", "その行列の行列式は？"]:
            self.assertTrue(FU.needs(t, HIST), t)

    def test_not_followups(self):
        self.assertFalse(FU.needs("もっと簡単に言って", []))  # 会話の最初
        self.assertFalse(FU.needs("行列式ってそもそも何？", HIST))  # 前を指す言葉が無い
        self.assertFalse(FU.needs("A=[[1,2],[3,4]] の逆行列を余因子を使って出して、そのあと検算のやり方も教えてほしい。", HIST))  # 長い


class NeedsTests(unittest.TestCase):
    """既定：会話の途中の発言はすべて書き直しにかける（前を指す言葉が無い「(2,2)だけもう一回」も）。"""

    def setUp(self):
        p = mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"})
        p.start()
        self.addCleanup(p.stop)

    def test_every_message_in_a_conversation(self):
        for t in ["もっと簡単に言って", "(1,2)だけもう一回", "行列式ってそもそも何？",
                  "A=[[1,2],[3,4]] の逆行列を余因子を使って出して、そのあと検算のやり方も教えてほしい。"]:
            self.assertTrue(FU.needs(t, HIST), t)

    def test_not_at_the_start_or_empty(self):
        self.assertFalse(FU.needs("もっと簡単に言って", []))
        self.assertFalse(FU.needs("もっと簡単に言って", None))
        self.assertFalse(FU.needs("  ", HIST))
        self.assertFalse(FU.needs("もっと簡単に言って", [{"role": "assistant", "text": "こんにちは"}]))

    def test_off(self):
        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "0"}):
            self.assertFalse(FU.enabled())


class CheckTests(unittest.TestCase):
    """書き直しが学生の数を落とす・会話に無い数を足すなら使わない。"""
    H = "学生: A = [[4,7],[2,9]], B = [[1,5],[3,6]] のとき AB は？\nチューター: AB = [[25,62],[29,64]]"

    def test_carried_numbers_are_ok(self):
        self.assertEqual(FU.check("(1,2)だけもう一回", "A = [[4,7],[2,9]], B = [[1,5],[3,6]] のとき AB の (1,2) 成分をもう一回", self.H), "")

    def test_tutor_result_numbers_are_ok(self):
        self.assertEqual(FU.check("その行列式は？", "A = [[4,7],[2,9]], B = [[1,5],[3,6]] の積 AB = [[25,62],[29,64]] の行列式は？", self.H), "")

    def test_lost_student_number(self):
        self.assertTrue(FU.check("x = 3, y = 8 で合ってる？", "前の連立方程式の解で合ってる？", self.H).startswith("lost_numbers"))

    def test_new_number(self):
        self.assertTrue(FU.check("(1,2)だけもう一回", "A = [[4,7],[2,8]], B = [[1,5],[3,6]] のとき AB の (1,2) 成分", self.H).startswith("new_numbers"))

    def test_full_width_digits(self):
        self.assertEqual(FU.check("（１，２）だけもう一回", "A = [[4,7],[2,9]], B = [[1,5],[3,6]] の AB の (1,2) 成分", self.H), "")


class NameClashTests(unittest.TestCase):
    """書き直しが 1 つの名前に違う行列を 2 つ書いたら使わない（答えの段が古い行列を取りちがえる）。"""
    H = ("学生: A = [[4,7],[2,9]], B = [[1,5],[3,6]] のとき AB は？\nチューター: AB = [[25,62],[29,64]]\n"
         "学生: 次は別の問題。A = [[2,8],[1,3]] の行列式は？\nチューター: 行列式は -2")

    def test_same_name_two_matrices(self):
        q = "A = [[2,8],[1,3]] と、A = [[4,7],[2,9]], B = [[1,5],[3,6]] のときの B の積 BA は？"
        self.assertEqual(FU.check("このAと最初のBの積BAは？", q, self.H), "name_clash:A")

    def test_named_apart_is_ok(self):
        q = "新しい A = [[2,8],[1,3]] と、最初の B = [[1,5],[3,6]] の積 BA は？"
        self.assertEqual(FU.check("このAと最初のBの積BAは？", q, self.H), "")
        q = "最初の A = [[4,7],[2,9]] と 新しい A = [[2,8],[1,3]] の積は？"
        self.assertEqual(FU.check("最初のAと今のAの積は？", q, self.H), "")

    def test_same_matrix_twice_is_ok(self):
        q = "A = [[2,8],[1,3]] の逆行列を求め、A = [[2, 8], [1, 3]] に掛けて確かめて"
        self.assertEqual(FU.check("それで確かめて", q, self.H), "")


class HistoryTextTests(unittest.TestCase):
    def test_rewritten_question_is_shown_with_the_message(self):
        hist = [{"role": "user", "text": "A = [[4,7],[2,9]] の逆行列は？"}, {"role": "assistant", "text": "逆行列は…"},
                {"role": "user", "text": "その行列式は？", "asked": "A = [[4,7],[2,9]] の行列式は？"},
                {"role": "assistant", "text": "行列式は 22 です。"}]
        t = FU._history_text(hist)
        self.assertIn("学生: その行列式は？（＝A = [[4,7],[2,9]] の行列式は？）", t)
        self.assertIn("学生: A = [[4,7],[2,9]] の逆行列は？", t)

    def test_six_exchanges(self):
        hist = []
        for i in range(7):
            hist += [{"role": "user", "text": f"質問{i}"}, {"role": "assistant", "text": f"答え{i}"}]
        t = FU._history_text(hist)
        self.assertNotIn("質問0", t)
        self.assertIn("質問1", t)
        self.assertIn("答え6", t)

    def test_strip_lead(self):
        self.assertEqual(FU.strip_lead("（「A の (1,2) 成分は？」として答えます）\n\n答えは 3 です。"), "答えは 3 です。")
        self.assertEqual(FU.strip_lead("答えは 3 です。"), "答えは 3 です。")


class RewriteInTurnTests(unittest.TestCase):
    def test_rewritten_question_is_answered_and_shown(self):
        seen = []

        def fake_route(ctx, text):
            seen.append(text)
            return ctx.response("answer", "説明です。")

        llm = FakeLLM(followup=json.dumps({"standalone": "固有値とは何かを、もっと簡単な言葉で説明して"}, ensure_ascii=False))
        with mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, st = TT.handle_turn({"history": HIST}, {"text": "もっと簡単に言って"}, deps(llm))
        self.assertEqual(seen, ["固有値とは何かを、もっと簡単な言葉で説明して"])
        self.assertTrue(resp["text_md"].startswith("（「固有値とは何かを、もっと簡単な言葉で説明して」として答えます）"))
        self.assertEqual(resp["debug"]["followup"]["from"], "もっと簡単に言って")
        self.assertEqual(st["history"][-2]["text"], "もっと簡単に言って")  # 会話の記録は学生の発言のまま
        # 前のやりとりがモデルに渡る
        user = llm.calls[0]["kwargs"]["messages"][1]["content"]
        self.assertIn("固有値ってなに？", user)

    def test_failure_falls_back_to_text(self):
        seen = []

        def fake_route(ctx, text):
            seen.append(text)
            return ctx.response("answer", "説明です。")

        llm = FakeLLM(followup=RuntimeError("bad"))
        with mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, _ = TT.handle_turn({"history": HIST}, {"text": "もっと簡単に言って"}, deps(llm))
        self.assertEqual(seen, ["もっと簡単に言って"])
        self.assertEqual(resp["text_md"], "説明です。")

    def test_rejected_rewrite_falls_back_to_text(self):
        seen = []

        def fake_route(ctx, text):
            seen.append(text)
            return ctx.response("answer", "説明です。")

        hist = [{"role": "user", "text": "A = [[4,7],[2,9]] の逆行列は？"}, {"role": "assistant", "kind": "answer", "text": "逆行列は…"}]
        llm = FakeLLM(followup=json.dumps({"standalone": "A = [[4,7],[2,8]] の行列式は？"}, ensure_ascii=False))  # 9 を 8 に
        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, _ = TT.handle_turn({"history": hist}, {"text": "その行列式は？"}, deps(llm))
        self.assertEqual(seen, ["その行列式は？"])
        self.assertEqual(resp["text_md"], "説明です。")
        self.assertTrue(resp["debug"]["followup"]["rejected"].startswith("new_numbers"))

    def test_message_without_pointing_words_is_rewritten(self):
        seen = []

        def fake_route(ctx, text):
            seen.append(text)
            return ctx.response("answer", "答えは 62 です。")

        hist = [{"role": "user", "text": "A = [[4,7],[2,9]], B = [[1,5],[3,6]] のとき AB は？"},
                {"role": "assistant", "kind": "answer", "text": "AB = [[25,62],[29,64]]"}]
        q = "A = [[4,7],[2,9]], B = [[1,5],[3,6]] のとき AB の (1,2) 成分だけもう一回"
        llm = FakeLLM(followup=json.dumps({"standalone": q}, ensure_ascii=False))
        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch.object(TT, "_route_text", side_effect=fake_route):
            _, st = TT.handle_turn({"history": hist}, {"text": "(1,2)だけもう一回"}, deps(llm))
        self.assertEqual(seen, [q])
        # 会話の記録：学生の発言のまま＋書き直した質問。答えは受け取り方の 1 行を外して残す
        self.assertEqual(st["history"][-2], {"role": "user", "text": "(1,2)だけもう一回", "asked": q})
        self.assertEqual(st["history"][-1]["text"], "答えは 62 です。")


if __name__ == "__main__":
    unittest.main()
