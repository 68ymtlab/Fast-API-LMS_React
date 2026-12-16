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


def _h(*pairs):
    """(学生の発言, チューターの答え) の組から会話の記録を作る。"""
    out = []
    for u, a in pairs:
        out += [{"role": "user", "text": u}, {"role": "assistant", "kind": "answer", "text": a}]
    return out


class CheckTests(unittest.TestCase):
    """書き直しの数・行列・点・式は、学生が書いたものと同じでなければ使わない（書き直しの文がそのまま質問になり、計算の入力の
    確かめもこの文と照らすため）。数の集まりだけ比べると、符号の入れかえ・並べかえ・転置が通る（r17）。"""
    H = _h(("A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB は？", "AB = [[25,22],[29,44]]"))

    def test_carried_problem_is_ok(self):
        q = "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] のとき AB の (1,2) 成分をもう一回"
        self.assertEqual(FU.check("(1,2)だけもう一回", q, self.H), "")

    def test_spacing_and_minus_signs_do_not_matter(self):
        q = "A = [[4, 7], [2, 9]], B = [[1, −5], [3, 6]] の BA は？"
        self.assertEqual(FU.check("じゃあBAは？", q, self.H), "")

    def test_tutor_values_are_not_carried(self):
        # チューターの答えにしかない値（確かめていないこともある）は、質問に書かれた数として計算の入力にさせない
        q = "AB = [[25,22],[29,44]] の行列式は？"
        self.assertTrue(FU.check("その行列式は？", q, self.H).startswith("new_numbers"))

    def test_lost_student_number(self):
        self.assertTrue(FU.check("x = 3, y = 8 で合ってる？", "前の連立方程式の解で合ってる？", self.H).startswith("lost_numbers"))

    def test_sign_of_student_number(self):
        h = _h(("x + y = 1, x - y = 7 を解いて", "x = 4, y = -3"))
        self.assertTrue(FU.check("x = 4, y = -3 で合ってる？", "x + y = 1, x - y = 7 の解は x = 4, y = 3 で合ってる？", h)
                        .startswith("lost_numbers"))
        self.assertEqual(FU.check("x = 4, y = －3 で合ってる？", "x + y = 1, x - y = 7 の解は x = 4, y = -3 で合ってる？", h), "")

    def test_new_number(self):
        q = "A = [[4,7],[2,8]], B = [[1,-5],[3,6]] のとき AB の (1,2) 成分"
        self.assertTrue(FU.check("(1,2)だけもう一回", q, self.H).startswith("new_numbers"))

    def test_sign_flip_in_matrix(self):
        q = "A = [[4,7],[2,9]], B = [[1,5],[3,6]] の BA は？"
        self.assertNotEqual(FU.check("じゃあBAは？", q, self.H), "")

    def test_transposed_or_reordered_matrix(self):
        for q in ["A = [[4,2],[7,9]] の逆行列は？", "A = [[2,9],[4,7]] の逆行列は？", "A = [[7,4],[2,9]] の逆行列は？"]:
            self.assertTrue(FU.check("Aの逆行列は？", q, self.H).startswith("matrix_not_from_student"), q)

    def test_latex_matrix_from_the_student(self):
        h = _h((r"A = \begin{pmatrix}4 & 7 \\ 2 & 9\end{pmatrix} の行列式は？", "22"))
        self.assertEqual(FU.check("逆行列も", "A = [[4,7],[2,9]] の逆行列は？", h), "")

    def test_edited_row(self):
        h = _h(("A = [[1,2,0],[2,4,1],[3,6,1]] のrankは？", "2"))
        q = "A = [[1,2,0],[2,4,1],[3,6,2]] のrankは？"
        self.assertEqual(FU.check("3行目を[3,6,2]にしたら？", q, h), "")
        # 書きかえた行が今の発言に無い
        self.assertTrue(FU.check("じゃあ逆行列は？", "A = [[2,4,1],[1,2,0],[3,6,1]] の逆行列は？", h)
                        .startswith("matrix_not_from_student"))

    def test_swapped_names(self):
        # A と B の中身を入れかえた書き直し（BA を聞かれて AB を計算することになる）
        q = "A = [[1,-5],[3,6]], B = [[4,7],[2,9]] の BA は？"
        self.assertEqual(FU.check("じゃあBAは？", q, self.H), "name_swapped:A")
        self.assertEqual(FU.check("Aの逆行列は？", "A = [[1,-5],[3,6]] の逆行列は？", self.H), "name_swapped:A")
        # 名前の無い書き方・同じ名前は通す
        self.assertEqual(FU.check("じゃあBAは？", "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] の BA は？", self.H), "")
        self.assertEqual(FU.check("Bの行列式は？", "[[1,-5],[3,6]] の行列式は？", self.H), "")

    def test_edited_row_must_stay_in_place(self):
        h = _h(("A = [[1,2,0],[2,4,1],[3,6,1]] のrankは？", "2"))
        for q in ["A = [[3,6,2],[2,4,1],[1,2,0]] のrankは？",   # 行の入れかえ
                  "A = [[1,2,0],[3,6,2]] のrankは？",             # 行を落とす
                  "A = [[1,2,0],[3,6,2],[3,6,1]] のrankは？"]:    # 別の行を書きかえる
            self.assertNotEqual(FU.check("3行目を[3,6,2]にしたら？", q, h), "", q)

    def test_other_ways_of_naming(self):
        for q in ["A = （[[1,-5],[3,6]]）、B = （[[4,7],[2,9]]）の BA は？", "A：[[1,-5],[3,6]] と B：[[4,7],[2,9]] の BA は？",
                  "A（[[1,-5],[3,6]]）と B（[[4,7],[2,9]]）の BA は？", "A := [[1,-5],[3,6]], B := [[4,7],[2,9]] の BA は？"]:
            self.assertTrue(FU.check("じゃあBAは？", q, self.H).startswith("name_swapped"), q)

    def test_edited_rows_need_a_change_word(self):
        # 今の発言の別の行列の行を混ぜたもの（発言は書きかえを言っていない）
        h = _h(("A = [[5,6],[7,8]] の行列式は？", "-2"))
        self.assertNotEqual(FU.check("B = [[1,2],[3,4]] のとき AB は？", "A = [[1,2],[7,8]], B = [[1,2],[3,4]] の AB は？", h), "")
        self.assertEqual(FU.check("1行目を[1,2]にしたら？", "A = [[1,2],[7,8]] の行列式は？", h), "")

    def test_upper_matrix_is_not_a_row(self):
        self.assertEqual(FU._row_positions("上の行列の3行目", 3), {2})

    def test_points(self):
        h = _h(("A = [[4,7],[2,9]] で点(2,-1)を移すと？", "(1,-5)"))
        self.assertEqual(FU.check("2回移すと？", "A = [[4,7],[2,9]] で点 (2, −1) を 2 回移すと？", h), "")
        self.assertNotEqual(FU.check("2回移すと？", "A = [[4,7],[2,9]] で点 (2,1) を 2 回移すと？", h), "")
        self.assertTrue(FU.check("2回移すと？", "A = [[4,7],[2,9]] で点 (-1,2) を 2 回移すと？", h)
                        .startswith("tuple_not_from_student"))

    def test_equations(self):
        h = _h(("x + 2y - z = 4, 3x - y + z = 2, x + y + z = 6 を解いて", "解は…"))
        ok = "x + 2y − z = 4, 3x − y + z = 2, x + y + z = 7 （右辺の6を7にした）を解いて"
        self.assertEqual(FU.check("右辺の6を7にしたら？", ok, h), "")
        flipped = "x + 2y + z = 4, 3x - y + z = 2, x + y + z = 6 で z = 1 のときは？"
        self.assertTrue(FU.check("z=1のときは？", flipped, h).startswith("equation_not_from_student"))

    def test_powers(self):
        h = _h(("A = [[4,7],[2,9]] で点(3,5)を移すと？", "(47,51)"))
        self.assertEqual(FU.check("Aで2回移したら？", "A² = AA で、A = [[4,7],[2,9]] で点 (3,5) を移すと？", h), "")
        self.assertTrue(FU.check("もう一回やると？", "A = [[4,7],[2,9]] のとき A³ で点 (3,5) を移すと？", h)
                        .startswith("power_not_from_student"))
        self.assertEqual(FU.check("逆行列は？", "A = [[4,7],[2,9]] の逆行列 A^{-1} は？", h), "")

    def test_full_width_digits(self):
        q = "A = [[4,7],[2,9]], B = [[1,-5],[3,6]] の AB の (1,2) 成分"
        self.assertEqual(FU.check("（１，２）だけもう一回", q, self.H), "")


class NameClashTests(unittest.TestCase):
    """書き直しが 1 つの名前に違う行列を 2 つ書き、どちらがどれか決まらなければ使わない（答えの段が古い行列を取りちがえる）。"""
    H = _h(("A = [[4,7],[2,9]], B = [[1,5],[3,6]] のとき AB は？", "AB = …"),
           ("次は別の問題。A = [[2,8],[1,3]] の行列式は？", "行列式は …"))

    def test_same_name_two_matrices(self):
        q = "A = [[2,8],[1,3]] と、A = [[4,7],[2,9]], B = [[1,5],[3,6]] のときの B の積 BA は？"
        self.assertEqual(FU.check("このAと最初のBの積BAは？", q, self.H), "name_clash:A")

    def test_only_one_named(self):
        q = "A = [[2,8],[1,3]] と 最初の A = [[4,7],[2,9]] の積 A は？"
        self.assertEqual(FU.check("このAと最初のAの積は？", q, self.H), "name_clash:A")

    def test_latex_and_full_width_equals(self):
        q = r"A ＝ \begin{pmatrix}2 & 8 \\ 1 & 3\end{pmatrix} と A = [[4,7],[2,9]] の積は？"
        self.assertEqual(FU.check("このAと最初のAの積は？", q, self.H), "name_clash:A")

    def test_named_apart_is_ok(self):
        q = "新しい A = [[2,8],[1,3]] と、最初の B = [[1,5],[3,6]] の積 BA は？"
        self.assertEqual(FU.check("このAと最初のBの積BAは？", q, self.H), "")
        q = "最初の問題の行列 A = [[4,7],[2,9]] と 新しい A = [[2,8],[1,3]] の積は？"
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


class TurnGateTests(unittest.TestCase):
    HIST = _h(("A = [[4,7],[2,9]] の行列式は？", "行列式は 22 です。"))

    def _run(self, state, text, llm):
        seen = []

        def fake_route(ctx, t):
            seen.append(t)
            return ctx.response("answer", "説明です。")

        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, _ = TT.handle_turn(state, {"text": text}, deps(llm))
        return seen, resp

    @staticmethod
    def _looks(cq, t):  # 確かめの問題の答えらしさ（本物と同じく「？」があれば答えとしない）
        return "？" not in t and "22" in t

    def test_question_mark_answer_to_a_check_question_is_not_rewritten(self):
        # 確かめの問題への「？」付きの答えは、長い・前を指さない発言なら書き直さない（書き直しは確かめの問題を知らない）
        llm = FakeLLM(followup=json.dumps({"standalone": "A = [[4,7],[2,9]] の行列式は 22 ですか？"}, ensure_ascii=False))
        with mock.patch.object(TT.CQ, "looks_like_answer", side_effect=self._looks):
            seen, _ = self._run({"history": self.HIST, "check_q": {"q": "確かめの問題"}}, "答えは 22 で合ってますか？", llm)
        self.assertEqual(seen, ["答えは 22 で合ってますか？"])
        self.assertNotIn("followup", llm.tasks())

    def test_other_follow_ups_are_rewritten_while_a_check_question_waits(self):
        # 確かめの問題は計算の答えのたびに出て残る。答えでない続きの質問は、いつもどおり書き直す（r18）
        q = "A = [[4,7],[2,9]] の逆行列は？"
        llm = FakeLLM(followup=json.dumps({"standalone": q}, ensure_ascii=False))
        with mock.patch.object(TT.CQ, "looks_like_answer", side_effect=self._looks):
            seen, _ = self._run({"history": self.HIST, "check_q": {"q": "確かめの問題"}}, "Aの逆行列も出して", llm)
        self.assertEqual(seen, [q])

    def test_slow_rewrite_falls_back_to_the_message(self):
        import httpx
        import openai

        exc = openai.APITimeoutError(request=httpx.Request("POST", "http://x"))
        seen, resp = self._run({"history": self.HIST}, "逆行列も出して", FakeLLM(followup=exc))
        self.assertEqual(seen, ["逆行列も出して"])
        self.assertEqual(resp["text_md"], "説明です。")

    def test_said_is_kept_for_the_answer(self):
        q = "A = [[4,7],[2,9]] の逆行列は？"
        seen_ctx = []

        def fake_route(ctx, t):
            seen_ctx.append((t, ctx.said, ctx.said_prev, TT._student_words(ctx)))
            return ctx.response("answer", "説明です。")

        llm = FakeLLM(followup=json.dumps({"standalone": q}, ensure_ascii=False))
        with mock.patch.dict(os.environ, {"TUTOR_FOLLOWUP": "1"}), \
                mock.patch.object(TT, "_route_text", side_effect=fake_route):
            TT.handle_turn({"history": self.HIST}, {"text": "逆行列も出して"}, deps(llm))
        # 学生の答え・途中を読むコードには、今の発言（書き直した文ではない）。今の発言に数が無いので、直前の学生の発言を
        # つけたものも試す
        prev = "A = [[4,7],[2,9]] の行列式は？"
        self.assertEqual(seen_ctx, [(q, "逆行列も出して", prev, ["逆行列も出して", prev + "\n逆行列も出して"])])

    def test_student_words_skip_the_previous_message_when_this_one_has_values(self):
        ctx = TT.Ctx({}, deps(FakeLLM()))
        ctx.said, ctx.said_prev = "x=3, y=0, z=0 は答えになってる？", "y と z が任意になるのはなぜ？"
        self.assertEqual(TT._student_words(ctx), ["x=3, y=0, z=0 は答えになってる？"])

    def test_check_question_is_shown_to_the_rewriter(self):
        # 確かめの問題の文を書き直しに見せる（会話の記録には残らない）。その数は書き直しに書いてよい
        cq = {"id": "c1", "text_md": "B = [[3,1],[2,5]] の行列式は？", "answer_format": "number", "gold": {"type": "number"}}
        q = "確かめの問題「B = [[3,1],[2,5]] の行列式は？」の答えは 13 で合ってる？"
        llm = FakeLLM(followup=json.dumps({"standalone": q}, ensure_ascii=False))
        with mock.patch.object(TT.CQ, "looks_like_answer", return_value=False):
            seen, _ = self._run({"history": self.HIST, "check_q": cq}, "行列式は 13 で合ってる？", llm)
        self.assertEqual(seen, [q])
        user = llm.calls[0]["kwargs"]["messages"][1]["content"]
        self.assertIn("確かめの問題", user)
        self.assertIn("[[3,1],[2,5]]", user)


class RemarkClaimsTests(unittest.TestCase):
    def test_claim_marks_follow_the_student_words(self):
        ctx = TT.Ctx({}, deps(FakeLLM()))
        plan = {"done": [{"tool": "matrix_expr", "student_claim": False}, {"tool": "matrix_expr", "student_claim": True}]}
        with mock.patch.object(TT.PL, "restates_claim", side_effect=lambda d, t: t == "P^-1 Q を計算したら [[1,0],[0,1]] になった"):
            TT._remark_claims(ctx, plan)  # 書き直していなければ、計画の印のまま
            self.assertEqual([d["student_claim"] for d in plan["done"]], [False, True])
            ctx.said = "P^-1 Q を計算したら [[1,0],[0,1]] になった"
            TT._remark_claims(ctx, plan)
            self.assertEqual([d["student_claim"] for d in plan["done"]], [True, True])
            # 書き直した文で付いた印は、学生の発言で付かなくても外さない（r18）
            plan = {"done": [{"tool": "matrix_expr", "student_claim": True}]}
            ctx.said = "なんで？"
            TT._remark_claims(ctx, plan)
        self.assertEqual([d["student_claim"] for d in plan["done"]], [True])


if __name__ == "__main__":
    unittest.main()
