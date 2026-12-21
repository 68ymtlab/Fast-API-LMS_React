"""答えを出す前の確認（2026-12-18）：会話の最初の問題で進め方を聞き、あとは選んだ進め方を続けて使う。"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")

from test_v2_turn import DET_TEXT, GOOD_DET_EXPLAIN, FakeLLM, deps  # noqa: E402
from v2.turn import book_method, drop_answer_sentences, handle_turn, hint_limit  # noqa: E402
from v2 import calc_tools as CT  # noqa: E402


class RevealGateTest(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("TUTOR_ASK_REVEAL")
        os.environ["TUTOR_ASK_REVEAL"] = "1"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("TUTOR_ASK_REVEAL", None)
        else:
            os.environ["TUTOR_ASK_REVEAL"] = self._old

    def _ask(self, st, req):
        return handle_turn(st, req, deps(FakeLLM(calc_explain=GOOD_DET_EXPLAIN)))

    def test_first_problem_asks_then_hint_steps_then_answer(self):
        resp, st = self._ask({}, {"text": DET_TEXT})
        self.assertEqual([o["id"] for o in resp["options"]], ["reveal_answer", "reveal_hint"])
        self.assertEqual(resp["steps"], [])
        self.assertNotIn("-1", resp["text_md"])
        self.assertIn("pmatrix", resp["echo"]["latex"])  # 読み取った問題は見せる
        resp, st = self._ask(st, {"choice_id": "reveal_hint"})
        self.assertEqual(st["reveal_pref"], "hint")
        self.assertEqual(len(resp["steps"]), 1)  # 3 段のうち、答えの段の手前まで 1 段ずつ
        self.assertIsNone(resp["check_question"])
        self.assertEqual([c["id"] for c in resp["options"]], ["next_hint", "show_answer"])  # 枠のあるボタン
        resp, st = self._ask(st, {"choice_id": "next_hint"})
        self.assertEqual(len(resp["steps"]), 2)
        self.assertEqual([c["id"] for c in resp["options"]], ["show_answer"])  # 残りは答えの段だけ
        resp, st = self._ask(st, {"choice_id": "show_answer"})
        self.assertEqual(len(resp["steps"]), 3)
        self.assertTrue("-1" in resp["text_md"] or "−1" in resp["text_md"])  # 預けた答え（行列式 −1）をそのまま出す
        self.assertEqual(st["reveal_pref"], "hint")  # 答えを見ても、進め方の選択は変えない

    def test_later_problems_follow_the_first_choice(self):
        _, st = self._ask({}, {"text": DET_TEXT})
        _, st = self._ask(st, {"choice_id": "reveal_answer"})
        self.assertEqual(st["reveal_pref"], "answer")
        resp, st = self._ask(st, {"text": DET_TEXT})
        self.assertEqual(len(resp["steps"]), 3)
        self.assertFalse(resp["options"])
        st2 = dict(st, reveal_pref="hint", answer_seen=None)
        resp, _ = self._ask(st2, {"text": DET_TEXT})
        self.assertEqual(len(resp["steps"]), 1)

    def test_seen_problem_is_not_hidden_again(self):
        # ヒントで進めて答えを見た問題を、もう一度送った：伏せ直さない（Opus のレビュー 2026-12-19）
        _, st = self._ask({"reveal_pref": "hint"}, {"text": DET_TEXT})
        _, st = self._ask(st, {"choice_id": "show_answer"})
        resp, st = self._ask(st, {"text": DET_TEXT})
        self.assertEqual(len(resp["steps"]), 3)
        self.assertIsNone(st.get("reveal_hold"))

    def test_check_of_own_answer_is_not_a_choice(self):
        # 進め方を聞いているときの「答えは-2ですか？」「答えは不要」などは、「答えを見る」の選択ではない（Opus・astra6.3 の
        # レビュー 2026-12-19）。ボタンと同じ意味の短い言い方だけを選択にする
        for said in ("答えは-2ですか？", "答えは不要", "答えはいらない", "答えは零？"):
            _, st = self._ask({}, {"text": DET_TEXT})
            resp, st = self._ask(st, {"text": said})
            self.assertNotEqual(st.get("reveal_pref"), "answer", said)
            self.assertNotEqual(len(resp.get("steps") or []), 3, said)
        for said, pref in (("答えを見せてください", "answer"), ("答えが見たい", "answer"), ("ヒントをください", "hint"),
                           ("1段ずつ見たい", "hint")):
            _, st = self._ask({}, {"text": DET_TEXT})
            resp, st = self._ask(st, {"text": said})
            self.assertEqual(st.get("reveal_pref"), pref, said)

    def test_text_reply_to_the_question(self):
        _, st = self._ask({}, {"text": DET_TEXT})
        resp, st = self._ask(st, {"text": "ヒントで"})
        self.assertEqual(st["reveal_pref"], "hint")
        self.assertEqual(len(resp["steps"]), 1)

    def test_switch_off(self):
        os.environ["TUTOR_ASK_REVEAL"] = "0"
        resp, _ = self._ask({}, {"text": DET_TEXT})
        self.assertEqual(len(resp["steps"]), 3)


class RevealCarryTest(unittest.TestCase):
    def test_choice_is_carried_to_a_new_conversation(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
        from v2_adapter import restore
        st = restore({"engine": "v2", "v2": {"reveal_pref": "hint", "history": [1]}}, continue_conversation=False)
        self.assertEqual(st, {"reveal_pref": "hint"})


class HintLimitTest(unittest.TestCase):
    """ヒントは、答えが見える段の手前で止める（最後の段だけを隠すと、2 次の逆行列は公式の段の前で答えが見えた）。"""

    def _shown_ok(self, tool):
        lim = hint_limit(tool.steps)
        last = tool.steps[-1]["after_latex"]
        return lim, [s.get("after_latex") or "" for s in tool.steps[:lim]], last

    def test_inverse_2x2_stops_before_the_right_half_is_the_inverse(self):
        t = CT.matrix_op("inverse", A=[[3, 1], [5, 2]])
        lim, shown, last = self._shown_ok(t)
        self.assertGreater(lim, 0)
        self.assertLess(lim, len(t.steps) - 1)
        self.assertNotIn(last, shown)
        self.assertFalse(any("1 & 0 & 2 & -1" in x for x in shown))  # [E | A⁻¹] の行列は出さない

    def test_solve_stops_before_the_reduced_matrix_with_the_solution(self):
        t = CT.matrix_op("solve", A=[[1, 2], [3, 1]], b=[5, 5])  # x = 1, y = 2
        lim, shown, _last = self._shown_ok(t)
        self.assertFalse(any("1 & 0 & 1" in x and "0 & 1 & 2" in x for x in shown))

    def test_fraction_solution_is_matched(self):
        t = CT.matrix_op("solve", A=[[3, 1], [1, 2]], b=[2, 3])  # 分数の解
        lim, shown, _last = self._shown_ok(t)
        self.assertLess(lim, len(t.steps) - 1)

    def test_det_keeps_the_old_rule(self):
        t = CT.matrix_op("det", A=[["2", "1", "0"], ["1", "3", "1"], ["0", "1", "2"]])
        # 2 次の行列式の段（前に出した数を掛ける前の値）で止める（2026-12-21：その値が見えると、あとは掛けるだけだった）
        at = next(i for i, s in enumerate(t.steps) if s.get("answer"))
        self.assertTrue(t.steps[at]["label"].startswith("2次の行列式"))
        self.assertEqual(hint_limit(t.steps), at)

    def test_empty(self):
        self.assertEqual(hint_limit([]), 0)


class BookMethodTest(unittest.TestCase):
    """ヒントの手順は、説明に使った教科書の例のやり方にそろえる（2026-12-18 利用者）。"""

    def test_formula_example(self):
        self.assertEqual(book_method("inverse", 2, r"$ad - bc = 1 \times 4 - 2 \times 3$ であるから"), "formula")

    def test_sweep_example_stays(self):
        self.assertIsNone(book_method("inverse", 2, r"$\begin{pmatrix}A&| & E\end{pmatrix}$ を行基本変形して"))
        self.assertIsNone(book_method("inverse", 3, "ad - bc"))
        self.assertIsNone(book_method("inverse", 2, ""))

    def test_sarrus(self):
        self.assertEqual(book_method("det", 3, "サラスの方法で"), "sarrus")
        self.assertIsNone(book_method("det", 4, "サラスの方法で"))

    def test_formula_steps_hide_the_answer(self):
        t = CT.matrix_op("inverse", A=[[3, 1], [4, 2]], method="formula")  # ad − bc = 2
        self.assertEqual(len(t.steps), 3)
        self.assertEqual(hint_limit(t.steps), 2)  # ad − bc と、入れかえた行列まで（割った答えは出さない）
        t1 = CT.matrix_op("inverse", A=[[3, 1], [5, 2]], method="formula")  # ad − bc = 1：入れかえた行列が答え
        self.assertEqual(hint_limit(t1.steps), 1)
        self.assertNotIn("A \\mid E", t.text())

    def test_scalar_answer_is_not_matched_by_chance(self):
        t = CT.matrix_op("det", A=[[1, 2, 0], [0, 1, 1], [1, 0, 2]], method="sarrus")  # 右下がりの和 = 答え
        self.assertEqual(hint_limit(t.steps), 2)


class DropAnswerTest(unittest.TestCase):
    """答えを預けたとき、本文が学生の数を代入して書いた答えは消す（2026-12-18）。"""

    def test_inverse_written_in_text_is_dropped(self):
        t = CT.matrix_op("inverse", A=[[3, 1], [5, 2]])  # 逆行列 (2, −1 ; −5, 3)
        text = ("まず ad − bc を計算します。a = 3、b = 1 を入れると、"
                "$$A^{-1} = \\frac{1}{1}\\begin{pmatrix}2 & -1 \\\\ -5 & 3\\end{pmatrix}$$ となります。"
                "公式に当てはめて計算してみてください。")
        out, dropped = drop_answer_sentences(text, t.steps)
        self.assertEqual(len(dropped), 1)
        self.assertIn("計算してみてください", out)
        self.assertNotIn("-5 & 3", out)

    def test_other_matrix_is_kept(self):
        t = CT.matrix_op("inverse", A=[[3, 1], [5, 2]])
        text = "例では $\\begin{pmatrix}5 & -3 \\\\ -4 & 2\\end{pmatrix}$ となります。"
        self.assertEqual(drop_answer_sentences(text, t.steps)[1], [])

    def test_solution_pairs(self):
        t = CT.matrix_op("solve", A=[[1, 2], [3, 1]], b=[5, 5])  # x = 1, y = 2
        out, dropped = drop_answer_sentences("掃き出し法で解きます。この連立方程式の解は $x = 1$、$y = 2$ です。", t.steps)
        self.assertEqual(out, "掃き出し法で解きます。")
        self.assertEqual(drop_answer_sentences("例の解は $x = 3$、$y = -1$ です。", t.steps)[1], [])


class HoldContinuityTest(unittest.TestCase):
    """解き途中の問題があるあいだは、ほかの回答からも問題に戻れる。同じ問題を預け直してもヒントの段数を引き継ぐ（2026-12-18）。"""

    def setUp(self):
        self._old = os.environ.get("TUTOR_ASK_REVEAL")
        os.environ["TUTOR_ASK_REVEAL"] = "1"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("TUTOR_ASK_REVEAL", None)
        else:
            os.environ["TUTOR_ASK_REVEAL"] = self._old

    def _ask(self, st, req):
        return handle_turn(st, req, deps(FakeLLM(calc_explain=GOOD_DET_EXPLAIN)))

    def test_back_buttons_on_another_reply(self):
        from types import SimpleNamespace
        from v2 import turn as T
        _, st = self._ask({"reveal_pref": "hint"}, {"text": DET_TEXT})  # 1 段目のヒント
        ctx = SimpleNamespace(state=st)
        resp = T._with_hold_buttons(ctx, {"kind": "answer", "text_md": "理由の説明", "options": [], "chips": []})
        self.assertEqual([(o["id"], o["label"]) for o in resp["options"]],
                         [("next_hint", "問題に戻る：次のヒント"), ("show_answer", "問題に戻る：答えを見る")])
        resp, st = self._ask(st, {"choice_id": "next_hint"})  # 戻るボタンで続きの 2 段目
        self.assertEqual(len(resp["steps"]), 2)
        held_resp = st["reveal_hold"]["resp"]
        resp, st = self._ask(st, {"choice_id": "show_answer"})
        self.assertIsNone(st.get("reveal_hold"))
        # 答えを見せた問題は覚えておき、このあとの同じ問題の答え合わせでは値を伏せ直さない（2026-12-19 の会話 a7）
        self.assertTrue(T._same_problem(st["answer_seen"], held_resp))
        self.assertFalse(T._same_problem(st["answer_seen"], {**held_resp, "echo": {"latex": "B"}}))
        # 読み取った問題の書き方が変わっても、答えの行列が同じなら見た答え。1 つの数の答え（この行列式）は同じ問題のときだけ
        self.assertFalse(T._seen_answer(st["answer_seen"], {**held_resp, "echo": {"latex": "B"}}))
        # 見た答えは同じ問題のときだけ。答えが同じ別の問題（転置・名前を変えた行列。どれも簡約化は単位行列）は見ていない
        # （Opus・astra6.3 のレビュー 2026-12-19〜21）
        eye = [{"label": "a", "after_latex": r"\begin{pmatrix}1 & 0 \\ 0 & 1\end{pmatrix}"}]
        seen_eye = {"parts": [{"echo": {"latex": r"\begin{pmatrix}3 & 5 \\ 1 & 2\end{pmatrix}"}, "steps": eye}]}
        self.assertTrue(T._seen_answer(seen_eye, {"echo": {"latex": r"\begin{pmatrix}3 & 5 \\ 1 & 2\end{pmatrix}"}, "steps": eye}))
        self.assertFalse(T._seen_answer(seen_eye, {"echo": {"latex": r"\begin{pmatrix}3 & 1 \\ 5 & 2\end{pmatrix}"}, "steps": eye}))
        self.assertFalse(T._seen_answer(seen_eye, {"echo": {"latex": r"B = \begin{pmatrix}4 & 1 \\ 3 & 1\end{pmatrix}"}, "steps": eye}))
        ctx = SimpleNamespace(state=st)
        self.assertEqual(T._with_hold_buttons(ctx, {"kind": "answer", "options": [], "chips": []})["options"], [])

    def test_same_problem_keeps_progress(self):
        _, st = self._ask({"reveal_pref": "hint"}, {"text": DET_TEXT})
        _, st = self._ask(st, {"choice_id": "next_hint"})
        self.assertEqual(st["reveal_hold"]["shown"], 2)
        resp, st = self._ask(st, {"text": DET_TEXT})  # 同じ問題をもう一度送った
        self.assertEqual(len(resp["steps"]), 2)

    def test_answer_pref_clears_old_hold(self):
        _, st = self._ask({"reveal_pref": "hint"}, {"text": DET_TEXT})
        st = dict(st, reveal_pref="answer")
        _, st = self._ask(st, {"text": DET_TEXT})
        self.assertIsNone(st.get("reveal_hold"))

    def test_unchosen_student_button_sets_pref(self):
        from v2 import turn as T
        import copy
        hold = {"resp": {"kind": "answer", "text_md": "答え", "steps": [{"label": "a", "after_latex": "1"},
                                                                       {"label": "b", "after_latex": "2"}]},
                "shown": 0, "ask_pref": True}
        _, st2 = self._ask({"reveal_hold": copy.deepcopy(hold)}, {"choice_id": "next_hint"})
        self.assertEqual(st2["reveal_pref"], "hint")
        _, st3 = self._ask({"reveal_hold": copy.deepcopy(hold)}, {"choice_id": "show_answer"})
        self.assertEqual(st3["reveal_pref"], "answer")
        self.assertTrue(T._hold_buttons({}) == [])
        # 2 択を出していない（答えのボタンだけ・「問題に戻る」）ときは、押しても進め方を決めない
        _, st4 = self._ask({"reveal_hold": {**copy.deepcopy(hold), "ask_pref": False}}, {"choice_id": "show_answer"})
        self.assertIsNone(st4.get("reveal_pref"))

    def test_check_question_waits_until_answer_shown(self):
        from v2 import turn as T
        st = {"check_q": {"gold": {"type": "value", "value": "1"}, "text_md": "練習"}}
        resp = {"kind": "answer", "text_md": "答え", "check_question": {"text_md": "練習"},
                "steps": [{"label": "a", "after_latex": "1"}, {"label": "b", "after_latex": "2"}]}
        T._set_hold(st, resp)
        self.assertIsNone(st["check_q"])  # 見えていない確認問題では採点しない
        self.assertFalse(T._check_active(st))
        st["reveal_hold"]["ask_pref"] = False
        _, st2 = self._ask(st, {"choice_id": "show_answer"})
        self.assertEqual((st2.get("check_q") or {}).get("text_md"), "練習")

    def test_shown_is_kept_only_for_the_same_steps(self):
        from v2.turn import _kept_shown
        old = {"shown": 2, "resp": {"steps": [{"label": "a"}, {"label": "b"}, {"label": "c"}]}}
        self.assertEqual(_kept_shown(old, {"steps": [{"label": "a"}, {"label": "b"}, {"label": "d"}]}), 2)
        self.assertEqual(_kept_shown(old, {"steps": [{"label": "x"}, {"label": "b"}]}), 0)


class NextStepAskTest(unittest.TestCase):
    def test_next_step_phrases(self):
        from v2.turn import _NEXT_STEP_ASK
        for t in ["…になった。次は？", "次は何をすればいい？", "次はどうするの", "このあとはどうする？", "次の一手は？"]:
            self.assertTrue(_NEXT_STEP_ASK.search(t), t)
        for t in ["A の逆行列を求めて", "次は B の行列式を求めて"]:
            self.assertFalse(_NEXT_STEP_ASK.search(t), t)


class SameProblemTest(unittest.TestCase):
    def test_solution_pairs_match_reduced_matrix(self):
        from v2.turn import _same_problem
        e = {"latex": "x + y = 1,\\ x - y = 3"}
        a = {"echo": e, "steps": [{"after_latex": "A"}, {"after_latex": r"\text{x = 2, y = −1, z = 3}"}]}
        b = {"echo": e, "steps": [{"after_latex": "A"}, {"after_latex": r"\begin{pmatrix}1 & 0 & 0 & 2 \\ 0 & 1 & 0 & -1 \\ 0 & 0 & 1 & 3\end{pmatrix}"}]}
        self.assertTrue(_same_problem(a, b))
        self.assertTrue(_same_problem(b, a))
        # 答えが同じでも、読み取った問題が違えば別の問題。読み取った問題が無ければ同じとは言わない
        self.assertFalse(_same_problem(a, {**b, "echo": {"latex": "2x + y = 3"}}))
        self.assertFalse(_same_problem({"steps": a["steps"]}, {"steps": b["steps"]}))
        self.assertTrue(_same_problem({"parts": [{"echo": {"latex": "z"}, "steps": []}, a]}, b))

    def test_different_products_differ(self):
        from v2.turn import _same_problem
        a = {"steps": [{"after_latex": r"\begin{pmatrix}8 & -3 \\ 11 & 5\end{pmatrix}"}]}
        b = {"steps": [{"after_latex": r"\begin{pmatrix}4 & -5 \\ 7 & 7\end{pmatrix}"}]}
        self.assertFalse(_same_problem(a, b))


class GateRoutesTest(RevealGateTest):
    """ボタンから出た計算の答え・手順が 1 段の計算も、ヒントの進め方なら預ける（astra6.3 の見直し）。"""

    def _ask(self, st, req):
        return handle_turn(st, req, deps(FakeLLM(calc_explain=GOOD_DET_EXPLAIN)))

    def test_confirm_button_goes_through_the_gate(self):
        st = {"reveal_pref": "hint", "pending": {"type": "confirm_matrix", "problem": {
            "operation": "det", "matrices": {"A": [["2", "1", "0"], ["1", "3", "1"], ["0", "1", "2"]]}}}}
        resp, st2 = self._ask(st, {"choice_id": "confirm_ok"})
        self.assertTrue(st2.get("reveal_hold"))
        self.assertLess(len(resp["steps"]), len(st2["reveal_hold"]["resp"]["steps"]))

    def test_operation_button_goes_through_the_gate(self):
        st = {"reveal_pref": "hint", "pending": {"type": "choose_operation", "name": "A", "matrix": [["2", "1", "0"], ["1", "3", "1"], ["0", "1", "2"]]}}
        resp, st2 = self._ask(st, {"choice_id": "op:det"})
        self.assertTrue(st2.get("reveal_hold"))
        self.assertLess(len(resp["steps"]), len(st2["reveal_hold"]["resp"]["steps"]))

    def test_hint_view_is_not_held_again(self):
        _, st = self._ask({}, {"text": DET_TEXT})
        resp, st = self._ask(st, {"text": "ヒントで"})
        self.assertEqual(st["reveal_hold"]["shown"], len(resp["steps"]))
        self.assertGreater(len(st["reveal_hold"]["resp"]["steps"]), len(resp["steps"]))


class HoldProgressTest(unittest.TestCase):
    """預けた問題の掃き出しの段で、あとの「次は？」の途中の行を照らし合わせる。"""
    EQS = ["2x+y-z=1", "4x+3y+z=9", "-2x+y+4z=5"]

    def tool(self):
        return CT.run({"tool": "linear_system", "args": {"equations": self.EQS, "operation": "solve", "method": "row_reduction"}})

    def test_spec_round_trip_matches_student_row(self):
        import json as _json
        from v2 import progress as PG
        from v2.turn import _progress_spec, _progress_tool
        t = self.tool()
        spec = _json.loads(_json.dumps(_progress_spec([t])))  # 状態に入れても（JSON にしても）読める
        first = next(s for s in spec["steps"] if s["ops"])
        row = next(r for b, r in zip(first["before"], first["after"]) if b != r)
        q = "掃き出し法で解いていて、" + first["ops"][0] + " をしたら (" + " ".join(row) + ") になった。次は？"
        self.assertEqual(PG.next_step_note(q, [_progress_tool(spec)]), PG.next_step_note(q, [t]))
        self.assertTrue(PG.next_step_note(q, [_progress_tool(spec)]))
        self.assertIsNone(_progress_tool(None))

    def test_spec_only_for_row_reduction(self):
        from v2.turn import _progress_spec
        mx = CT.run({"tool": "matrix_expr", "args": {"matrices": {"A": [[1, 2], [3, 4]]}, "expr": "A^2"}})
        self.assertIsNone(_progress_spec([mx]))

    def test_hold_keeps_progress_for_the_same_problem(self):
        from v2.turn import _set_hold
        e = {"latex": "x + y = 1"}
        r = {"echo": e, "steps": [{"label": "a", "after_latex": "x = 1"}]}
        st: dict = {}
        _set_hold(st, r, {"operation": "solve", "steps": []})
        _set_hold(st, dict(r))  # 同じ問題を預け直す（段を渡さない）：前の段を残す
        self.assertEqual(st["reveal_hold"]["progress"], {"operation": "solve", "steps": []})
        _set_hold(st, {"echo": {"latex": "x - y = 3"}, "steps": [{"label": "a", "after_latex": "x = 2"}]})
        self.assertIsNone(st["reveal_hold"]["progress"])  # 別の問題：前の段は使わない


class HoldExampleInputTest(unittest.TestCase):
    def test_same_input_and_fraction_entries(self):
        from v2 import worked_example as WE
        from v2.turn import _same_input
        t = CT.run({"tool": "matrix_op", "args": {"operation": "rank", "A": [["1", "2"], ["3", "4"]]}})
        p = t.extra["problem"]
        self.assertTrue(_same_input(p, [t]))
        other = CT.run({"tool": "matrix_op", "args": {"operation": "rank", "A": [["2", "1"], ["1", "3"]]}})
        self.assertFalse(_same_input(other.extra["problem"], [t]))
        self.assertTrue(WE._in_text([["1/2", "1"], ["0", "3"]], "A = (1/2 1 / 0 3) の階数"))
        self.assertFalse(WE._in_text([["1/2", "1"], ["0", "3"]], "A = (1 2 / 0 3) の階数"))

    def test_rank_example_avoids_student_matrix_and_answer(self):
        from types import SimpleNamespace
        from v2 import worked_example as WE
        A = [["2", "1", "0", "1"], ["4", "3", "1", "3"], ["2", "2", "1", "2"]]  # 階数 2（この試験のために作った行列）
        t = CT.run({"tool": "matrix_op", "args": {"operation": "rank", "A": A}})
        ans = t.extra["result"].answer
        ctx = SimpleNamespace(deps=deps(FakeLLM()))
        ex = WE.variant(ctx, "rank", first={"matrices": {"A": A}, "vectors": {}}, not_in=" ".join(x for r in A for x in r),
                        avoid_answers=(ans,))
        self.assertIsNotNone(ex)
        self.assertNotEqual(ex["problem"].matrices["A"], A)
        self.assertNotEqual(ex["result"].answer, ans)


class GateDirectTest(RevealGateTest):
    """_reveal_gate を直接呼ぶ（計算の経路の回答を作った直後の形）。"""

    def ctx(self, st, multi=False, problem=None):
        from v2.turn import Ctx
        c = Ctx(st, deps(FakeLLM()))
        c.debug["route"] = "calc"
        if multi:
            c.debug["calc_tool"] = {"choice": [{"tool": "matrix_expr"}, {"tool": "matrix_expr"}], "source": "plan"}
        if problem:
            c.debug["extraction"] = {"source": "plan", "problem": problem}
        return c

    def test_multi_calc_answer_is_held(self):
        from v2.turn import _reveal_gate
        st = {"reveal_pref": "hint"}
        c = self.ctx(st, multi=True)
        resp = _reveal_gate(c, c.response("answer", "AB = (1 2 / 3 4)、BA = (5 6 / 7 8)"))
        self.assertNotIn("AB =", resp["text_md"])
        self.assertEqual([o["id"] for o in resp["options"]], ["show_answer"])  # ヒントの段は無く、答えのボタンだけ
        self.assertIn("AB =", st["reveal_hold"]["resp"]["text_md"])

    def test_exercise_hint_ends_on_a_different_problem(self):
        from v2.turn import _reveal_gate
        ex = {"operation": "det", "matrices": {"A": [["1", "2"], ["3", "4"]]}}
        st = {"reveal_pref": "hint", "hint": {"exercise": "x", "problem": ex, "shown": 1}}
        c = self.ctx(st, problem={"operation": "det", "matrices": {"A": [["2", "1"], ["1", "3"]]}})
        resp = _reveal_gate(c, c.response("answer", "det A = 5", steps=[{"label": "a", "after_latex": "5"}]))
        self.assertIsNone(st["hint"])
        self.assertIsNotNone(st["reveal_hold"])
        st = {"reveal_pref": "hint", "hint": {"exercise": "x", "problem": ex, "shown": 1}}
        c = self.ctx(st, problem=ex)  # 同じ演習の問題：演習のヒントのまま
        resp = _reveal_gate(c, c.response("answer", "det A = -2", steps=[{"label": "a", "after_latex": "-2"}]))
        self.assertIn("-2", resp["text_md"])
        self.assertIsNotNone(st["hint"])

    def test_same_problem_rehold_keeps_check_question(self):
        from v2.turn import _set_hold
        e = {"latex": "x + y = 1"}
        st: dict = {}
        _set_hold(st, {"echo": e, "steps": [{"label": "a", "after_latex": "x = 1"}], "check_question": {"id": "q"}})
        _set_hold(st, {"echo": e, "steps": [{"label": "a", "after_latex": "x = 1"}]})
        self.assertEqual(st["reveal_hold"]["resp"]["check_question"], {"id": "q"})


class ReviewFixes1219Test(unittest.TestCase):
    """2026-12-19 の Opus のレビューで見つけた点の直し（作ったデータ）。"""

    def test_hold_example_is_not_the_students_own_system(self):
        # 式で書いた連立方程式：plan の行列に出ないので、文から係数行列を作って外す。伏せた答えと同じ答えの例も使わない
        from v2 import turn as T
        from v2.turn import Ctx
        q = "2x + y = 5、x + 3y = 5 はどうやって解くの？"
        tool = CT.run({"tool": "linear_system", "args": {"equations": ["2x+y=5", "x+3y=5"], "operation": "solve"}})
        plan = {"done": [{"tool": "linear_system", "args": {"equations": ["2x+y=5", "x+3y=5"]}, "result": tool}]}
        from v2 import worked_example as WE
        held = tool.extra["result"].answer
        ex = T._hold_example(Ctx({}, deps(FakeLLM())), plan, q)
        self.assertIsNotNone(ex)
        self.assertNotEqual(ex["problem"].matrices.get("Ab"), [["2", "1", "5"], ["1", "3", "5"]])
        self.assertNotEqual(ex["result"].answer, held)
        # ほかの候補をもう見せていても、学生の連立方程式そのものは出さない（例が無ければ出さない）
        shown = [WE.example_key("solve", c, {}) for c in WE.ALT_EXAMPLES["solve"] if c["Ab"] != [["2", "1", "5"], ["1", "3", "5"]]]
        ex = T._hold_example(Ctx({"shown_figs": shown}, deps(FakeLLM())), plan, q)
        self.assertTrue(ex is None or ex["problem"].matrices.get("Ab") != [["2", "1", "5"], ["1", "3", "5"]])

    def test_redo_example_avoids_the_held_answer(self):
        # 「別の例で」も、預けている答えと同じ答えの例は使わない（Opus の再レビュー 2026-12-21：階数の同じ例から答えが読めた）
        from calc.schema import ExtractedProblem
        from v2 import turn as T
        from v2.turn import Ctx
        ctx = Ctx({}, deps(FakeLLM()))
        rank2 = ctx.deps.compute(ExtractedProblem(operation="rank", matrices={"A": [["1", "3", "1"], ["2", "6", "3"], ["3", "9", "4"]]},
                                                  vectors={}, source_text_span="t")).answer
        base = {"question": "行列 A の階数の求め方は？", "calc_op": "rank"}
        free = T._variant_example(ctx, dict(base))
        self.assertEqual(free["result"].answer, rank2)  # 預けていなければ、同じ階数の例も使う
        ctx.state["reveal_hold"] = {"resp": {"answers": [rank2]}}
        ex = T._variant_example(ctx, dict(base))
        self.assertTrue(ex is None or ex["result"].answer != rank2)
        # 学生の行列の名前が A でなくても同じ答えとみなす（「rank B = 2」と例の「rank A = 2」）
        ctx.state["reveal_hold"] = {"resp": {"answers": [rank2.replace("A", "B")]}}
        self.assertNotEqual(rank2.replace("A", "B"), rank2)
        ex = T._variant_example(ctx, dict(base))
        self.assertTrue(ex is None or ex["result"].answer != rank2)

    def test_calc_route_hold_keeps_the_answer_for_examples(self):
        # 計算だけの経路で預けた問題も、預けた答えの値を持つ（「別の例で」が同じ答えの例を避ける）。画面には送らない
        old = os.environ.get("TUTOR_ASK_REVEAL")
        os.environ["TUTOR_ASK_REVEAL"] = "1"
        try:
            resp, st = handle_turn({"reveal_pref": "hint"}, {"text": DET_TEXT}, deps(FakeLLM(calc_explain=GOOD_DET_EXPLAIN)))
            self.assertTrue(st["reveal_hold"]["resp"].get("answers"))
            self.assertNotIn("answers", resp)
            resp, st = handle_turn(st, {"choice_id": "show_answer"}, deps(FakeLLM(calc_explain=GOOD_DET_EXPLAIN)))
            self.assertNotIn("answers", resp)
        finally:
            if old is None:
                os.environ.pop("TUTOR_ASK_REVEAL", None)
            else:
                os.environ["TUTOR_ASK_REVEAL"] = old

    def test_augmented_matrix_from_the_tool_is_found(self):
        from v2 import turn as T
        from v2 import worked_example as WE
        tool = CT.run({"tool": "linear_system", "args": {"equations": ["2x+y=5", "x+3y=5"], "operation": "solve"}})
        mats = T._student_matrices([tool], "これの解き方は？")
        self.assertTrue(any(WE._in_text(M, r"\begin{pmatrix}2 & 1 & 5 \\ 1 & 3 & 5\end{pmatrix}") for M in mats), mats)

    def test_textbook_example_with_the_students_matrix_is_found(self):
        # 教科書の例題の行列を写した問題：その例題を出すと解答が答えになる（Opus の再レビュー 2026-12-21）。行列で見つける
        from v2 import turn as T
        from v2 import worked_example as WE
        tool = CT.run({"tool": "matrix_op", "args": {"operation": "inverse", "A": [[4, 3], [1, 1]]}})
        mats = T._student_matrices([tool], "A の逆行列の求め方は？")
        self.assertTrue(any(WE._in_text(M, r"例 $A=\begin{pmatrix}4 & 3 \\ 1 & 1\end{pmatrix}$ の逆行列") for M in mats))
        self.assertFalse(any(WE._in_text(M, r"例 $A=\begin{pmatrix}5 & 3 \\ 1 & 1\end{pmatrix}$ の逆行列") for M in mats))
        eq = T._student_matrices([], "2x + y = 5、x + 3y = 5 の解き方は？")
        self.assertTrue(any(WE._in_text(M, r"\begin{pmatrix}2 & 1 & 5 \\ 1 & 3 & 5\end{pmatrix}") for M in eq))

    def test_answer_key_ignores_matrix_names(self):
        from v2 import worked_example as WE
        k = WE.answer_key
        self.assertEqual(k("rank B = 2"), k("rank A = 2"))
        self.assertEqual(k("PQ = [(10, 1), (−2, 4)]"), k("AB = [(10, 1), (−2, 4)]"))
        self.assertEqual(k("rank A_1 = 2"), k("rank A = 2"))
        self.assertNotEqual(k("rank B = 2"), k("rank A = 3"))
        self.assertEqual(k("x = 1, y = 2"), "x=1,y=2")

    def test_no_example_when_only_same_answers_remain(self):
        # 伏せた答えと同じ答えの例しか残らなければ、例は出さない（後に回すだけだと、例の答えから学生の答えが読めた）
        from calc.schema import ExtractedProblem
        from v2 import worked_example as WE
        from v2.turn import Ctx
        ctx = Ctx({}, deps(FakeLLM()))
        answers = tuple({ctx.deps.compute(ExtractedProblem(operation="rank", matrices=c, vectors={},
                                                           source_text_span="t")).answer for c in WE.ALT_EXAMPLES["rank"]})
        self.assertIsNotNone(WE.variant(ctx, "rank"))
        self.assertIsNone(WE.variant(ctx, "rank", avoid_answers=answers))

    def test_other_than_textbook_examples_are_not_textbook_matrices(self):
        import re
        from v2 import worked_example as WE
        book = Path(__file__).resolve().parents[1] / "data" / "book" / "book_merged_fixed.md"
        if not book.exists():
            self.skipTest("教科書のデータが無い")
        text = book.read_text(encoding="utf-8")
        mats = {tuple(re.findall(r"-?\d+", b)) for b in re.findall(r"\\begin\{[pbv]?matrix\}(.*?)\\end\{[pbv]?matrix\}", text, re.S)}
        for op in ("eigen", "diagonalize", "product", "det", "inverse"):
            for c in WE.ALT_EXAMPLES[op]:
                for M in c.values():
                    self.assertFalse(tuple(x for r in M for x in r) in mats, (op, M))

    def test_symbolic_first_candidate_is_skipped(self):
        from v2 import worked_example as WE
        from v2.turn import Ctx
        ex = WE.variant(Ctx({}, deps(FakeLLM())), "inverse", first={"matrices": {"A": [["a", "b"], ["c", "d"]]}, "vectors": {}})
        self.assertIsNotNone(ex)
        self.assertNotEqual(ex["problem"].matrices["A"], [["a", "b"], ["c", "d"]])

    def test_new_headings_written_by_the_model_are_cut(self):
        from v2 import turn as T
        for head in ("**計算の例の手順**", "**教科書の例の原文**"):
            self.assertEqual(T._cut_imitation("説明です。\n\n" + head + "\n\nk = 3 なので").strip(), "説明です。")

    def test_term_answer_joins_the_check_question(self):
        from v2 import followup as FU

        class _LLM:
            def json(self, *a, **k):
                return {"use": [0]}
        hist = [{"role": "user", "text": "u = (1, 2), v = (2, 5) は 1 次独立？"}, {"role": "assistant", "kind": "answer", "text": "…"}]
        q = FU.rewrite(_LLM(), "一次独立かな", hist, {}, check_q="w1 = (1, 3), w2 = (2, 7) は 1 次独立か答えてください。")
        self.assertIsNotNone(q)
        self.assertIn(FU.SEP_CQ.strip(), q)


if __name__ == "__main__":
    unittest.main()


class CheckFactsTest(unittest.TestCase):
    """答えを預けた学生の答え合わせ：モデルには計算の全文を渡さず、確かめた正誤・違う箇所・やり方の段の名前だけを渡す。"""

    def setUp(self):
        from v2 import turn as T
        self.T = T
        self.inv = CT.matrix_op(operation="inverse", A=[[4, 1], [6, 2]])  # 正しい答え [[1, -1/2], [-3, 2]]、|A| = 2
        self.formula = CT.matrix_op(operation="inverse", A=[[4, 1], [6, 2]], method="formula")

    def facts(self, said, tools=None, vrows=None, partial=""):
        return self.T._check_facts(said, [self.inv] if tools is None else tools, vrows or [], partial)

    def test_scaled_answer_gets_position_free_note_without_values(self):
        f = self.facts("A=[[4,1],[6,2]] の逆行列を出したら [[2,-1],[-6,4]] になった。合ってる？", [self.inv, self.formula])
        self.assertIn("すべての成分が違う", f)
        self.assertIn("同じ数倍", f)
        self.assertNotIn("1/2", f)   # 答えの成分・公式の段の「1/2 を掛ける」は渡さない
        self.assertNotIn("-3", f)
        self.assertIn("ad − bc を計算する", f)  # 値の無い段の名前は渡す
        self.assertNotIn(self.inv.answer, f)

    def test_wrong_entries_are_named_by_position(self):
        f = self.facts("A=[[4,1],[6,2]] の逆行列は [[1,-1/2],[3,2]] で合ってる？")
        self.assertIn("(2,1) 成分が違う", f)
        self.assertNotIn("同じ数倍", f)

    def test_right_answer_and_unknown(self):
        self.assertIn("一致する", self.facts("A=[[4,1],[6,2]] の逆行列は [[1,-1/2],[-3,2]] で合ってる？"))
        self.assertIn(self.T.CHECK_UNKNOWN, self.facts("A=[[4,1],[6,2]] の逆行列、公式で出したけど合ってる？"))

    def test_verdicts_from_code_only(self):
        exact = {"claim": "A の行列式は 3", "code": {"result": False}, "test": {"setup": ["A = Matrix([[4,1],[6,2]])"]}}
        right = {"claim": "A の行列式は 2", "code": {"result": True}, "test": {"setup": ["A = Matrix([[4,1],[6,2]])"]}}
        rand = {"claim": "AB = BA", "code": {"result": True}, "test": {"setup": ["A = rand_matrix(2)"]}}
        model = {"claim": "A は正則", "verdict": "true", "by": "model", "code": {}}
        lines = self.T._verdict_lines([exact, right, rand, model])
        # 「成り立つ」は使わない（確かめの式はモデルが書くので、主張と別のことを確かめることがある）
        self.assertEqual(lines, ["学生の主張「A の行列式は 3」は成り立たない（システムが計算して確かめた）。"])

    def test_named_inputs_are_not_the_student_answer(self):
        # 点の行き先から表現行列：A = QP⁻¹ = [[2,3],[1,-1]]。学生は P⁻¹Q = [[10,17],[-5,-9]] を答えにした（作った数）
        tool = CT.matrix_from_point_images([[1, 1], [1, 2]], [[5, 0], [8, -1]])
        f = self.facts("P=[[1,1],[1,2]]、Q=[[5,8],[0,-1]] で P^{-1}Q を出したら [[10,17],[-5,-9]] になった。f の行列はこれ？",
                       [tool])
        self.assertIn("成分が違う", f)
        self.assertNotIn("[[2", f)
        self.assertNotRegex(f, r"2\s*&\s*3")

    def test_partial_solution_note_can_hide_the_general_solution(self):
        tool = CT.run({"tool": "linear_system", "args": {"equations": ["x+y+2z=3", "2x+3y+z=4", "3x+4y+3z=7"],
                                                        "operation": "solve", "method": "row_reduction"}})
        from v2 import student_answer as SAN
        q = "x+y+2z=3, 2x+3y+z=4, 3x+4y+3z=7 を解いたら x=5, y=-2, z=0 になった。これで答えになってる？"
        full, safe = SAN.partial_solution_note(q, [tool]), SAN.partial_solution_note(q, [tool], general=False)
        self.assertIn("5t", full.replace(" ", "").replace("*", ""))
        self.assertIn("解の 1 つ", safe)
        self.assertNotRegex(safe, r"\dt|t\s*=")   # 一般解（文字 t の式）も、文字の値（t = 0 のとき）も書かない


class ExampleNotStudentSystemTest(unittest.TestCase):
    """式の形の問題（係数 1 は書かれない）でも、学生の係数行列・拡大係数行列を「教科書以外の例」に使わない（2026-12-19 の会話 a3）。"""

    def test_coefficient_matrix_of_equations_is_excluded(self):
        from v2 import turn as T
        from v2 import worked_example as WE
        said = "x + y + z = 6、 x - y + 2z = 5、 2x + y - z = 1 を掃き出し法で解け。"
        text = said + T._system_numbers(said)
        self.assertFalse(WE._in_text([["1", "1", "1"], ["1", "-1", "2"], ["2", "1", "-1"]], said))  # 文の数だけでは見分けられない
        self.assertTrue(WE._in_text([["1", "1", "1"], ["1", "-1", "2"], ["2", "1", "-1"]], text))
        self.assertTrue(WE._in_text([["1", "1", "1", "6"], ["1", "-1", "2", "5"], ["2", "1", "-1", "1"]], text))
        self.assertFalse(WE._in_text([["2", "1", "1"], ["1", "3", "2"], ["1", "0", "0"]], text))
        self.assertEqual(T._system_numbers("x + y = 3 のとき"), "")  # 式が 1 本だけ・式でない文は足さない
