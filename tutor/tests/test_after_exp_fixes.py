"""2026-12-17 の実験のあとの直し（拡大係数行列の読み方・話題の切りかえ・自由変数の図・続きの発言の話題）。
行列・文は実験の会話とは別に作ったもの。"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import figplan as FP  # noqa: E402
from v2 import followup as FU  # noqa: E402
from v2 import plan as PL  # noqa: E402
from v2 import qa_flow as QA  # noqa: E402
from v2 import turn as T  # noqa: E402


def _solve(A, b=None):
    args = {"operation": "solve", "A": A}
    if b is not None:
        args["b"] = b
    return {"tool": "matrix_op", "args": args}


class AugmentedAsSystemTest(unittest.TestCase):
    AB = [[2, 1, -1, 3], [1, 3, 2, 7], [1, -1, 1, 2]]

    def test_n_by_n_plus_1_without_rhs_is_split(self):
        c = PL.augmented_as_system(_solve(self.AB), "A = [[2,1,-1,3],[1,3,2,7],[1,-1,1,2]] を掃き出し法で解いて")
        self.assertTrue(c.get("augmented_as_system"))
        self.assertEqual(c["args"]["A"], [[2, 1, -1], [1, 3, 2], [1, -1, 1]])
        self.assertEqual(c["args"]["b"], [3, 7, 2])

    def test_rhs_given_is_kept(self):
        c = _solve([[2, 1], [1, 3]], [3, 5])
        self.assertIs(PL.augmented_as_system(c, "Ax=b を解いて"), c)

    def test_homogeneous_is_kept(self):
        c = _solve([[1, 2, 3], [2, 4, 5]])
        self.assertIs(PL.augmented_as_system(c, "A = [[1,2,3],[2,4,5]] のとき Ax = 0 を解いて"), c)
        c2 = _solve([[1, 2, 3], [2, 1, 1]])
        self.assertIs(PL.augmented_as_system(c2, "同次連立方程式として解いて"), c2)

    def test_fullwidth_homogeneous_is_kept(self):
        c = _solve([[1, 2, 3], [2, 1, 1]])
        self.assertIs(PL.augmented_as_system(c, "A = [[1,2,3],[2,1,1]] で Ａx＝０ を解いて"), c)

    def test_numbers_outside_the_matrix_are_kept(self):
        # 右辺を別に書いた（抽出が b を落とした）：2 式 3 未知数の係数行列を拡大係数行列と読まない
        c = _solve([[1, 2, 3], [2, 1, 1]])
        self.assertIs(PL.augmented_as_system(c, "A = [[1,2,3],[2,1,1]]、b = (4, 5) で Ax = b を解いて"), c)

    def test_words_with_digits_are_not_data(self):
        c = PL.augmented_as_system(_solve(self.AB), "A = [[2,1,-1,3],[1,3,2,7],[1,-1,1,2]] の連立1次方程式を3行4列のまま解いて")
        self.assertTrue(c.get("augmented_as_system"))

    def test_other_shapes_and_tools_are_kept(self):
        for A in ([[1, 2], [3, 4]], [[1, 2, 3, 4], [5, 6, 7, 8]], [[1, 2]]):
            c = _solve(A)
            self.assertIs(PL.augmented_as_system(c, "解いて"), c)
        c = {"tool": "matrix_op", "args": {"operation": "det", "A": [[1, 2, 3], [4, 5, 6]]}}
        self.assertIs(PL.augmented_as_system(c, "行列式"), c)

    def test_execute_solves_augmented(self):
        q = "A = [[2,1,-1,3],[1,3,2,7],[1,-1,1,2]] を掃き出し法で解いて"
        plan = PL.execute({"asks": [{"text": "解く", "kind": "compute"}], "calcs": [_solve(self.AB)]}, q)
        self.assertEqual(plan["rejected"], [])
        self.assertEqual(len(plan["done"]), 1)
        self.assertTrue(plan["done"][0].get("augmented_as_system"))
        self.assertTrue(plan["done"][0]["result"].ok)


class TopicSwitchTest(unittest.TestCase):
    PREV = ["A = [[2,1,-1,3],[1,3,2,7],[1,-1,1,2]] を掃き出し法で解いて"]

    def test_new_topic_general_question_is_not_joined(self):
        self.assertTrue(FU.topic_switch("線形変換ってどうやるんだっけ、Aのあとに Bみたいなの", self.PREV))
        self.assertTrue(FU.topic_switch("1次変換の合成の求め方は？", self.PREV))

    def test_short_question_about_same_object_is_joined(self):
        self.assertFalse(FU.topic_switch("固有値は？", ["A = [[3,1],[1,3]] の行列式"]))

    def test_pointing_words_keep_join(self):
        self.assertFalse(FU.topic_switch("その行列の逆行列の求め方は？", ["A = [[3,1],[1,3]] の行列式"]))

    def test_shared_topic_keeps_join(self):
        self.assertFalse(FU.topic_switch("掃き出し法ってどうやるんだっけ", self.PREV))

    def test_no_topic_word_keeps_join(self):
        self.assertFalse(FU.topic_switch("もっと具体的に見せて", self.PREV))


class FreeVariableFigureTest(unittest.TestCase):
    def test_free_variable_question_has_no_unique_solution_figure(self):
        for q in ("連立方程式で z を勝手に 2 にしてもいいの？", "掃き出し法で z=t とおくのはなぜ", "自由変数ってなに？"):
            self.assertIsNotNone(FP._FREE_VAR.search(q), q)

    def test_plain_procedure_question_is_not_free_variable(self):
        for q in ("掃き出し法の手順を教えて", "連立方程式の解き方", "x+y=3 を解いて"):
            self.assertIsNone(FP._FREE_VAR.search(q), q)


class ExampleFigureTest(unittest.TestCase):
    def _ex(self, A, b):
        from calc.schema import ExtractedProblem
        return {"problem": ExtractedProblem(operation="solve", matrices={"A": A}, vectors={"b": b})}

    def test_two_unknown_example_is_drawn(self):  # 下の 2 つが意味を持つための対照
        ex = self._ex([["1", "1"], ["1", "-1"]], ["3", "1"])
        self.assertIsNotNone(FP.select("連立方程式を掃き出し法で解く手順を教えて", [], ex))

    def test_free_variable_question_gets_no_figure_even_with_example(self):
        ex = self._ex([["1", "1"], ["1", "-1"]], ["3", "1"])
        self.assertIsNone(FP.select("連立方程式で z を勝手に 1 にしてもいいの？", [], ex))

    def test_example_that_cannot_be_drawn_gives_no_other_figure(self):
        ex = self._ex([["1", "1", "1"], ["1", "-1", "2"], ["2", "1", "-1"]], ["1", "2", "3"])
        self.assertIsNone(FP.select("連立方程式を掃き出し法で解く手順を教えて", [], ex))
        self.assertIsNotNone(FP.select("連立方程式を掃き出し法で解く手順を教えて", [], None))


class WantsExampleTest(unittest.TestCase):
    def test_procedure_and_explicit_asks(self):
        self.assertTrue(T._wants_example("procedure", "掃き出し法を教えて"))
        self.assertTrue(T._wants_example("concept", "逆行列の具体的な求め方"))
        self.assertFalse(T._wants_example("concept", "行列式とは何ですか"))

    def test_not_for_free_variables_or_other_routes(self):
        self.assertFalse(T._wants_example("procedure", "z=t とおくのはなぜ？手順で"))
        self.assertFalse(T._wants_example("procedure", "解が無数にあるときの手順"))
        self.assertFalse(T._wants_example("calc", "手順を教えて"))


class _Ctx:
    def __init__(self, history, followup):
        self.state = {"history": history}
        self.debug = {"followup": followup} if followup else {}


class PrevTopicTest(unittest.TestCase):
    HIST = [{"role": "user", "text": "掃き出し法の手順は？", "topic": "掃き出し法 手順"},
            {"role": "assistant", "kind": "answer", "text": "まず 1 列目を…"}]

    def test_joined_followup_gets_previous_topic(self):
        ctx = _Ctx(self.HIST, {"from": "過程を出して", "to": "過程を出して（続き）…"})
        self.assertEqual(T._prev_topic(ctx), "掃き出し法 手順")

    def test_not_joined_gets_nothing(self):
        ctx = _Ctx(self.HIST, None)
        self.assertEqual(T._prev_topic(ctx), "")


class PrevTopicSearchQueryTest(unittest.TestCase):
    """線形代数と判定されても話題の語が無い続きの発言は、前の話題を検索語に足す。"""
    HIST = PrevTopicTest.HIST

    class _RCtx:
        def __init__(self, history, followup):
            self.state = {"history": history}
            self.debug = {"followup": followup} if followup else {}
            self.llm = None

        @staticmethod
        def timer(_name):
            from contextlib import nullcontext
            return nullcontext()

        def short(self, msg, reason):
            return {"kind": "short", "reason": reason}

    def _route(self, tj, followup):
        from unittest import mock
        got = {}

        def fake_answer(ctx, route, question, search_query, plan_job=None):
            got["q"] = search_query
            return {"kind": "answer"}

        ctx = self._RCtx(list(self.HIST), followup)
        with mock.patch.object(T, "rule_route", lambda t: None), \
                mock.patch.object(T.PL, "enabled", lambda: False), \
                mock.patch.object(T.CTL, "looks_like", lambda t: False), \
                mock.patch.object(T, "classify", lambda *a, **k: dict(tj)), \
                mock.patch.object(T.CL, "gate", lambda *a, **k: (False, "test")), \
                mock.patch.object(T, "_answer", fake_answer):
            T._route_text(ctx, "途中の式を出して")
        return got["q"], ctx.debug

    TJ = {"goal": "procedure", "is_linear_algebra": True, "social": False, "topic": "",
          "search_query": "解答 書き方 過程"}

    def test_joined_followup_without_topic_gets_previous_topic(self):
        q, dbg = self._route(self.TJ, {"from": "途中の式を出して", "to": "途中の式を出して（続き）…"})
        self.assertEqual(q, "掃き出し法 手順 解答 書き方 過程")
        self.assertEqual(dbg.get("followup_prev_topic"), "掃き出し法 手順")

    def test_with_topic_is_kept(self):
        q, _ = self._route({**self.TJ, "topic": "逆行列", "search_query": "逆行列 求め方"},
                           {"from": "x", "to": "x（続き）"})
        self.assertEqual(q, "逆行列 求め方")

    def test_not_joined_is_kept(self):
        q, _ = self._route(self.TJ, None)
        self.assertEqual(q, "解答 書き方 過程")


class QaExampleSwitchTest(unittest.TestCase):
    def test_default_on_and_can_be_turned_off(self):
        old = os.environ.pop("TUTOR_QA_EXAMPLE", None)
        try:
            self.assertTrue(QA.example_enabled())
            os.environ["TUTOR_QA_EXAMPLE"] = "0"
            self.assertFalse(QA.example_enabled())
        finally:
            os.environ.pop("TUTOR_QA_EXAMPLE", None)
            if old is not None:
                os.environ["TUTOR_QA_EXAMPLE"] = old


class CheckQuestionJoinTest(unittest.TestCase):
    HIST = [{"role": "user", "text": "A = [[2,1,-1,3],[1,3,2,7],[1,-1,1,2]] を掃き出し法で解いて"},
            {"role": "assistant", "kind": "answer", "text": "x = 1, y = …"}]
    CQ = "B = [[1,2],[3,4]], b = (5, 6) のとき、解を答えてください。"

    class _LLM:
        def __init__(self, use):
            self.use = use

        def json(self, *a, **k):
            return {"use": self.use}

    def test_asking_for_the_answer_goes_to_the_last_question_not_the_check_question(self):
        info = {}
        q = FU.rewrite(self._LLM([0]), "で、答えは??", self.HIST, info, check_q=self.CQ)
        self.assertIsNotNone(q)
        self.assertIn("[[2,1,-1,3]", q)
        self.assertNotIn("[[1,2],[3,4]]", q)
        self.assertTrue(info.get("ask_answer_to_last"))

    def test_an_answer_with_a_value_still_joins_the_check_question(self):
        q = FU.rewrite(self._LLM([0]), "答えは x=1, y=2 で合ってる？", self.HIST, {}, check_q=self.CQ)
        self.assertIsNotNone(q)
        self.assertIn(FU.SEP_CQ.strip(), q)

    def test_new_named_matrix_question_is_not_an_answer(self):
        from v2 import check_question as CQ
        cq = {"gold": {"type": "matrix", "value": [["1", "2"], ["3", "4"]]}}
        self.assertFalse(CQ.looks_like_answer(cq, "A = [[3,5],[1,2]]、の逆行列は"))
        self.assertFalse(CQ.looks_like_answer(cq, "P = [[3,1],[1,4]], Q = [[2,0],[5,1]] のとき PQ を求めて"))  # 新しい問題
        self.assertFalse(CQ.looks_like_answer(cq, "[[2,7],[1,3]] の逆行列を計算して"))


if __name__ == "__main__":
    unittest.main()


from v2 import book_example as BX  # noqa: E402
from v2 import units as UN  # noqa: E402


def _u(uid, kind, text, sub="小見出しA", sec="第2章 2.1 節の名前"):
    return {"uid": uid, "kind": kind, "chapter": "2", "section": sec, "subsection": sub, "text": text}


class BookExampleTest(unittest.TestCase):
    """教科書の例の選び方（塊は合成したもの）。"""
    UNITS = [
        _u("X001", "定義", "合成の定義の文。"),
        _u("X002", "説明", "合成の説明の文。"),
        _u("X003", "例", "合成の例の文 $1+1=2$。"),
        _u("X004", "定義", "別の定義の文。"),
        _u("X005", "例題", "例題9.9 合成の例題の文。"),
        _u("X006", "解答", "合成の解答の文。"),
        _u("X007", "定理", "別の小見出しの定理。", sub="小見出しB"),
        _u("X008", "定義", "次の定義。", sub="小見出しB"),
        _u("X009", "例", "次の定義の例。", sub="小見出しB"),
        _u("X010", "説明", "長い例の前の説明。", sub="小見出しC"),
        _u("X011", "例", "長" * (BX.MAX_CHARS + 1), sub="小見出しC"),
    ]

    def setUp(self):
        UN.set_data(self.UNITS, [])

    def tearDown(self):
        UN.set_data(None)

    def test_definition_gets_the_example_after_it(self):
        self.assertEqual(BX.pick(["X001"]), ["X003"])

    def test_stops_at_the_next_definition(self):
        # X004 の後は例題＋解答、X007（定理）の後は次の定義 X008 が先に来るので例は付けない
        self.assertEqual(BX.pick(["X004"]), ["X005", "X006"])
        self.assertIsNone(BX.pick(["X007"]))

    def test_answer_unit_gives_the_pair(self):
        self.assertEqual(BX.pick(["X006"]), ["X005", "X006"])

    def test_shown_and_too_long_are_skipped(self):
        self.assertEqual(BX.pick(["X001", "X004"], shown=["X003"]), ["X005", "X006"])
        self.assertIsNone(BX.pick(["X010"]))

    def test_render_is_a_quote_under_its_own_heading(self):
        md = BX.render(["X005", "X006"])
        self.assertTrue(md.startswith(BX.HEAD + "\n\n> "))
        self.assertIn("> **解答**", md)
        self.assertIn("> 合成の解答の文。", md)

    def test_answer_head_in_the_source_is_not_doubled(self):
        # 解答の原文が「解答」「**解答**」「解答&emsp;」で始まっていても、見出しの「解答」は 1 回だけ
        for head in ("解答\n\n", "**解答**\n\n", "解答 &emsp; ", "解答\u3000"):
            UN.set_data([_u("Z001", "例題", "例題1.1 問いの文。"), _u("Z002", "解答", head + "答えの文。")], [])
            md = BX.render(["Z001", "Z002"])
            self.assertEqual(md.count("解答"), 1, (head, md))
            self.assertIn("> 答えの文。", md)

    def test_wants_book_example(self):
        self.assertTrue(T._wants_book_example("concept", "合成とは"))
        self.assertTrue(T._wants_book_example("procedure", "逆行列の求め方"))
        self.assertFalse(T._wants_book_example("reason", "なぜ成り立つ"))
        self.assertTrue(T._wants_book_example("reason", "なぜ成り立つか例で"))
        self.assertFalse(T._wants_book_example("procedure", "自由変数はどう決める"))
        self.assertFalse(T._wants_book_example("concept", "A = [[1,2],[3,4]] の階数とは"))


class LayoutTest(unittest.TestCase):
    def test_long_inline_math_gets_its_own_line(self):
        t = "行列 $A=\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}$ の行列式は $-2$ です。"
        out = QA.layout(t)
        self.assertIn("\n$$A=\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}$$\n", out)
        self.assertIn("$-2$ です。", out)
        self.assertNotIn("\n\n", out)  # 同じ段落のまま

    def test_steps_are_split_into_paragraphs(self):
        t = "やり方です。まず 1 列目を整えます。次に 2 列目を整えます。最後に読み取ります。"
        self.assertEqual(QA.layout(t).split("\n\n"),
                         ["やり方です。", "まず 1 列目を整えます。", "次に 2 列目を整えます。", "最後に読み取ります。"])

    def test_single_step_word_is_left_alone(self):
        t = "まず定義を見ます。これが基本です。"
        self.assertEqual(QA.layout(t), t)

    def test_period_inside_math_does_not_split(self):
        t = "まず $a。b$ を見ます。次に終わります。"
        self.assertEqual(QA.layout(t).split("\n\n"), ["まず $a。b$ を見ます。", "次に終わります。"])

    def test_headings_quotes_and_display_math_are_kept(self):
        t = "**計算の例**\n\n$$x=1$$\n\n> まず引用。次に引用。"
        self.assertEqual(QA.layout(t), t)


class OwnFormulaTest(unittest.TestCase):
    def test_own_formula_check(self):
        self.assertTrue(T._own_formula_check("Px=c なら x=P^-1c?"))
        self.assertTrue(T._own_formula_check("PQx=結果"))
        self.assertFalse(T._own_formula_check("Ax=b の解き方を教えて"))
        self.assertFalse(T._own_formula_check("逆行列の求め方"))


class BookExampleChoiceTest(unittest.TestCase):
    """候補が複数あるときの選び方・根拠の薄い例・図が要る例（塊は合成したもの）。"""
    UNITS = [
        _u("Y001", "定義", "本文の定義。", sub="小見出しP", sec="第1章 1.1 節"),
        _u("Y002", "例", "本文の例。", sub="小見出しP", sec="第1章 1.1 節"),
        _u("Y003", "定義", "付録の定義。", sub="小見出しQ", sec="付録A A.1 節"),
        _u("Y004", "例", "付録の例。", sub="小見出しQ", sec="付録A A.1 節"),
        _u("Y005", "説明", "図の前の説明。", sub="小見出しR", sec="第1章 1.2 節"),
        _u("Y006", "例", "下図のように置く例。", sub="小見出しR", sec="第1章 1.2 節"),
    ]

    def setUp(self):
        units = [dict(u) for u in self.UNITS]
        units[2]["chapter"] = units[3]["chapter"] = "付録A"
        self.figs = [{"id": "F99", "uid": "Y006", "path": "images/f99.png", "caption": "図", "inline_ok": True}]
        UN.set_data(units, self.figs)

    def tearDown(self):
        UN.set_data(None)

    def test_main_answer_and_ranking_come_first(self):
        self.assertEqual(BX.pick(["Y003", "Y001"], main={"Y001"}), ["Y002"])
        self.assertEqual(BX.pick(["Y003", "Y001"], ranking=["Y001", "Y003"]), ["Y002"])

    def test_appendix_loses_only_on_a_tie(self):
        self.assertEqual(BX.pick(["Y003", "Y001"], main={"Y001", "Y003"}, ranking=["Y003", "Y001"]), ["Y004"])
        self.assertEqual(BX.pick(["Y003", "Y001"], main={"Y001", "Y003"}), ["Y002"])

    def test_weak_candidate_is_not_shown(self):
        self.assertIsNone(BX.pick(["Y003"], main={"Y001"}, ranking=["Y001"]))

    def test_example_that_needs_a_figure(self):
        self.assertIsNone(BX.pick(["Y005"]))  # 図を出さない
        self.assertIsNone(BX.pick(["Y005"], figures=True, hidden={"F99"}))  # 学生が隠した図
        self.assertIsNone(BX.pick(["Y005"], figures=True, fig_out=[{"id": "A"}, {"id": "B"}]))  # 図の枠が残っていない
        self.assertEqual(BX.pick(["Y005"], figures=True), ["Y006"])
        out = []
        md = BX.render(["Y006"], figures=True, fig_out=out)
        self.assertIn("[[fig:F99]]", md)
        self.assertEqual([f["id"] for f in out], ["F99"])


class NoExampleReasonTest(unittest.TestCase):
    class _C:
        def __init__(self, said=None, check=False):
            self.said = said
            self.debug = {"check_like": True} if check else {}

    def test_reasons(self):
        self.assertEqual(T._no_example_reason(self._C(check=True), "掃き出し法のやり方", None), "check_work")
        plan = {"asks": [{"text": "積は可換か", "kind": "yesno"}]}
        self.assertEqual(T._no_example_reason(self._C(), "積は可換？", plan), "yesno")
        self.assertEqual(T._no_example_reason(self._C(said="PQx=結果"), "PQx=結果（続き）", None), "own_formula")
        self.assertEqual(T._no_example_reason(self._C(), "逆行列の求め方", {"asks": [{"kind": "explain"}]}), "")


class ImitationHeadingTest(unittest.TestCase):
    def test_model_written_section_headings_are_cut(self):
        for head in ("**教科書の例**", "**計算の例**", "**教科書の該当箇所**", "**✓ システムが計算して確かめた結果**"):
            self.assertEqual(T._cut_imitation(f"説明の文。\n\n{head}\n\nモデルが書いた例。"), "説明の文。")


class RangeDefaultExampleTest(unittest.TestCase):
    """選んだ操作は使えるが数が大きすぎるとき、操作ごとの定番の入力で例を作る。"""

    def _build(self, plan):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_v2_turn import compute_direct  # noqa: E402
        from v2 import worked_example as WE

        class _LLM:
            def json(self, *a, **k):
                return plan

        class _Deps:
            compute = staticmethod(compute_direct)

        class _C:
            llm, deps, debug = _LLM(), _Deps(), {}

        c = _C()
        return WE.build(c, "掃き出し法の具体的な書き方"), c.debug["worked_example"]

    def test_too_large_entry_uses_the_default(self):
        from v2 import worked_example as WE
        for op in WE.RANGE_DEFAULTS:
            plan = {"use_example": True, "operation": op, "matrices": {"A": [["1", "2", "3"], ["2", "4", "7"], ["3", "6", "10"]]},
                    "vectors": {}, "params": {}}
            ex, info = self._build(plan)
            self.assertIsNotNone(ex, (op, info))
            self.assertTrue(info["validate"].startswith("range_default(not_small_int"), info)
            self.assertEqual(ex["result"].special_case, "none")

    def test_other_ops_are_still_dropped(self):
        plan = {"use_example": True, "operation": "eigen", "matrices": {"A": [["10", "1"], ["1", "1"]]},
                "vectors": {}, "params": {}}
        ex, info = self._build(plan)
        self.assertIsNone(ex)
        self.assertEqual(info["validate"], "not_small_int:A")

    def test_rref_example_that_skips_a_column_is_replaced(self):
        from v2 import worked_example as WE
        plan = {"use_example": True, "operation": "rref", "matrices": {"A": [["1", "2", "3"], ["2", "4", "7"], ["1", "2", "1"]]},
                "vectors": {}, "params": {}}
        ex, info = self._build(plan)
        self.assertIsNotNone(ex)
        self.assertEqual(info.get("rejected"), "列を飛ばす（階数が落ちる）")
        self.assertEqual(ex["problem"].matrices["A"], WE.DEFAULT_EXAMPLES["rref"])


class OpusReviewFixesTest(unittest.TestCase):
    """Opus のレビューの指摘（行列・文は合成したもの）。"""

    def test_named_matrix_answer_to_check_question_is_still_an_answer(self):
        from v2 import check_question as CQ
        cq = {"gold": {"type": "matrix"}}
        self.assertTrue(CQ.looks_like_answer(cq, "逆行列は C = [[3,-1],[-2,1]] になりました"))
        self.assertFalse(CQ.looks_like_answer(cq, "C = [[4,3],[1,1]]、の逆行列は"))

    def test_more_homogeneous_wordings_are_kept(self):
        for q in ("Ax=o を解いて", "右辺が零ベクトルの連立方程式を解いて", "自明でない解を求めて", "解空間を求めて"):
            c = _solve([[1, 2, 3], [2, 1, 1]])
            self.assertIs(PL.augmented_as_system(c, "A = [[1,2,3],[2,1,1]] で " + q), c, q)

    def test_wide_rref_that_skips_a_column(self):
        from calc.schema import ExtractedProblem
        from v2 import worked_example as WE
        p = ExtractedProblem(operation="rref", matrices={"A": [["1", "3", "2"], ["2", "6", "5"]]})
        self.assertEqual(WE.trivial_reason(p), "列を飛ばす（階数が落ちる）")
        ok = ExtractedProblem(operation="rref", matrices={"A": [["1", "3", "2"], ["2", "5", "5"]]})
        self.assertIsNone(WE.trivial_reason(ok))

    def test_related_terms_are_the_same_topic(self):
        self.assertFalse(FU.topic_switch("固有ベクトルの求め方は？", ["B = [[3,1],[1,3]] の固有値を求めて"]))
        self.assertFalse(FU.topic_switch("逆行列の求め方は？", ["行列式を計算して"]))
        self.assertTrue(FU.topic_switch("一次変換の合成ってどうするんだっけ", ["連立方程式を解いて"]))

    def test_ax_eq_b_is_not_a_free_variable(self):
        self.assertFalse(FP._FREE_VAR.search("Ax=b の解き方を教えて"))
        self.assertTrue(FP._FREE_VAR.search("z = t とおいていいの？"))

    def test_asking_about_a_formula_is_not_a_self_check(self):
        self.assertFalse(T._own_formula_check("Ax=b ってどういう意味？"))
        self.assertFalse(T._own_formula_check("|PQ|=|P||Q| はなぜ？"))
        self.assertTrue(T._own_formula_check("PQx=結果"))


class RedoRequestTest(unittest.TestCase):
    """直前の説明への注文（別の例で・やさしく…）の判定と材料（2026-12-18、会話 48。データは作ったもの）。"""

    HIST = [{"role": "user", "text": "合成の求め方を教えて"},
            {"role": "assistant", "kind": "answer", "text": "合成は…"}]

    class _LLM:
        def __init__(self, data):
            self.data = data

        def json(self, *a, **k):
            return self.data

    def test_followup_records_redo_act_even_without_join(self):
        info = {}
        FU.rewrite(self._LLM({"use": [], "act": "redo", "kind": "simpler"}), "もっとわかりやすく", self.HIST, info)
        self.assertEqual((info.get("act"), info.get("redo_kind")), ("redo", "simpler"))

    def test_followup_ignores_unknown_or_ask(self):
        for data in ({"use": [1], "act": "ask", "kind": "none"}, {"use": [1], "act": "redo", "kind": "proof"}, {"use": [1]}):
            info = {}
            FU.rewrite(self._LLM(data), "なんで？", self.HIST, info)
            self.assertNotIn("act", info, data)

    def _ctx(self, followup, base=True):
        class C:
            pass
        c = C()
        c.debug = {"followup": followup}
        c.state = {"qa_base": {"question": "合成の求め方を教えて", "answers": []}} if base else {}
        return c

    def test_redo_needs_a_base_and_no_new_data(self):
        fu = {"act": "redo", "redo_kind": "example"}
        self.assertEqual(T._redo_request(self._ctx(fu), "別の例で"), "example")
        self.assertIsNone(T._redo_request(self._ctx(fu, base=False), "別の例で"))
        self.assertIsNone(T._redo_request(self._ctx(fu), "A = [[1,2],[3,4]] で別の例を"))
        self.assertIsNone(T._redo_request(self._ctx({"act": "ask"}), "別の例で"))

    def test_base_keeps_only_answered_subquestions_and_their_units(self):
        answers = [{"q": "q1", "answer": "a1", "cite": ["X001-1"], "silent": False},
                   {"q": "q2", "answer": "", "cite": [], "silent": True}]
        sents = [("X001-1", "文1", {}), ("X001-2", "文2", {}), ("X009-1", "別の塊", {})]
        b = T._qa_base("質問", "procedure", answers, sents, [], {"operation": "inverse"})
        self.assertEqual([a["q"] for a in b["answers"]], ["q1"])
        self.assertEqual([x[0] for x in b["sents"]], ["X001-1", "X001-2"])

    def test_redo_rows_are_not_join_targets(self):
        hist = [{"role": "user", "text": "合成の求め方を教えて"}, {"role": "assistant", "text": "…"},
                {"role": "user", "text": "もっとわかりやすく", "redo": True}, {"role": "assistant", "text": "…"}]
        listing, items = FU._listing(hist)
        self.assertEqual(items, ["合成の求め方を教えて"])
        self.assertNotIn("もっとわかりやすく", listing)

    def test_redo_lead_is_stripped_from_history(self):
        self.assertEqual(FU.strip_lead("（前の「合成の求め方」の説明を、やさしく書き直します）\n\n本文"), "本文")

    def test_not_book_wording(self):
        for t in ("教科書の例以外で説明して", "教科書に載ってない例で", "別の例で見せて"):
            self.assertTrue(T._NOT_BOOK.search(t), t)
        self.assertFalse(T._NOT_BOOK.search("教科書の例を見せて"))


class VariantExampleTest(unittest.TestCase):
    """「別の例で」：この会話でまだ見せていない入力で例を作る。"""

    def _ctx(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_v2_turn import compute_direct  # noqa: E402

        class _Deps:
            compute = staticmethod(compute_direct)

        class _C:
            deps = _Deps()

        return _C()

    def test_avoids_shown_inputs_and_tries_first(self):
        from v2 import worked_example as WE
        c = self._ctx()
        first = {"matrices": {"A": [["2", "1"], ["1", "1"]]}, "vectors": {}}
        ex1 = WE.variant(c, "inverse", first=first)
        self.assertEqual(ex1["problem"].matrices["A"], [["2", "1"], ["1", "1"]])
        shown = {WE.example_key("inverse", ex1["problem"].matrices, ex1["problem"].vectors)}
        ex2 = WE.variant(c, "inverse", avoid=shown, first=first)
        self.assertNotEqual(ex2["problem"].matrices, ex1["problem"].matrices)

    def test_every_candidate_computes(self):
        from v2 import worked_example as WE
        c = self._ctx()
        for op, cands in WE.ALT_EXAMPLES.items():
            if op not in WE.available_ops():
                continue
            shown: set = set()
            for _ in cands:
                ex = WE.variant(c, op, avoid=shown)
                self.assertIsNotNone(ex, (op, shown))
                shown.add(WE.example_key(op, ex["problem"].matrices, ex["problem"].vectors))


class RedoWordsTest(unittest.TestCase):
    """注文の言葉を除いて残る内容の語が前の説明・質問に無ければ、注文ではなく新しい質問（作ったデータ）。"""

    BASE = {"question": "合成の求め方を教えて", "said": "合成の求め方を教えて", "expl": "合成は、写像を続けて行うことです。余因子展開とは別の話。"}

    def test_pure_requests_pass(self):
        for t in ("もっとわかりやすく解説して", "教科書の例以外で説明してくれたりする？", "本に載っていない数で見せて",
                  "もう一組", "もっと詳しく", "その展開を一段ずつ", "別の例で"):
            self.assertTrue(T._redo_words_ok(t, self.BASE), t)

    def test_new_content_words_fail(self):
        for t in ("もっと丁寧に、転置との違いも", "固有値の場合も見せて", "行列式でも例を"):
            self.assertFalse(T._redo_words_ok(t, self.BASE), t)

    def test_variant_prefers_same_size(self):
        from v2 import worked_example as WE
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_v2_turn import compute_direct  # noqa: E402

        class _Deps:
            compute = staticmethod(compute_direct)

        class _C:
            deps = _Deps()

        first = {"matrices": {"A": [["2", "1", "3"], ["0", "4", "1"], ["1", "2", "0"]]}, "vectors": {}}
        shown = {WE.example_key("det", first["matrices"], {})}
        ex = WE.variant(_C(), "det", avoid=shown, first=first)
        self.assertEqual(len(ex["problem"].matrices["A"]), 3)


class ExampleWovenTest(unittest.TestCase):
    """教科書の例を説明に織り込む（2026-12-18 利用者の要望）：数・行列は例の原文から書き写したものだけ残す（作ったデータ）。"""

    SRC = r"例． $A = \begin{pmatrix}2&5 \\ 1&3\end{pmatrix}$ のとき $2\times3-5\times1=1$ であるから逆行列は $\begin{pmatrix}3&-5 \\ -1&2\end{pmatrix}$ となる．"

    def test_copied_values_stay(self):
        expl = (r"逆行列は公式で求めます。" "\n\n"
                r"教科書の例では、$A=\begin{pmatrix}2&5\\1&3\end{pmatrix}$ について $2\times3-5\times1=1$ です。"
                r"逆行列は $\begin{pmatrix}3&-5\\-1&2\end{pmatrix}$ です。")
        out, dropped = QA.check_example_values(expl, self.SRC)
        self.assertEqual(dropped, [])
        self.assertEqual(out, expl)

    def test_invented_or_miscomputed_values_go(self):
        expl = (r"教科書の例では、$2\times3-5\times1=7$ です。"
                r"逆行列は $\begin{pmatrix}3&-5\\-1&4\end{pmatrix}$ です。公式は覚えておきましょう。")
        out, dropped = QA.check_example_values(expl, self.SRC)
        self.assertEqual(len(dropped), 2)
        self.assertEqual(out, "公式は覚えておきましょう。")

    def test_display_matrix_not_in_source_goes(self):
        expl = "教科書の例の行列です。\n$$\\begin{pmatrix}9&8\\\\7&6\\end{pmatrix}$$\n公式を使います。"
        out, dropped = QA.check_example_values(expl, self.SRC)
        self.assertEqual(len(dropped), 1)
        self.assertNotIn("9&8", out)

    def test_source_and_head(self):
        UN.set_data([_u("Z001", "例題", "例題1.1 問いの文 ![](images/x.png)"), _u("Z002", "解答", "**解答**\n\n答えの文。")], [])
        try:
            src = BX.source(["Z001", "Z002"])
            self.assertNotIn("images/", src)
            self.assertEqual(src.count("解答"), 1)
            self.assertTrue(BX.render(["Z001", "Z002"], head=BX.HEAD_SRC).startswith(BX.HEAD_SRC))
        finally:
            UN.set_data(None)


class ExampleWalkTest(unittest.TestCase):
    """教科書の例をたどる段の確かめ（作ったデータ）：数は例の原文と質問だけ。半分以上消えたら段ごと使わない。"""

    EX = r"例． $A=\begin{pmatrix}2&5 \\ 1&3\end{pmatrix}$ に「2行+1行×(-3)」を行うと 3 行目が $0=-7$ となる．"

    def test_copied_walk_stays(self):
        walk = (r"この例では、行列 $A=\begin{pmatrix}2&5 \\ 1&3\end{pmatrix}$ を使います。"
                r"まず「2行+1行×(-3)」を行います。最後に $0=-7$ となります。")
        out, dropped = QA.check_walk(walk, self.EX, "掃き出し法の手順")
        self.assertEqual(dropped, [])
        self.assertTrue(out)

    def test_mostly_invented_walk_is_dropped(self):
        walk = "この例では、まず「2行+1行×(-4)」を行います。すると $0=-9$ です。答えは 8 です。"
        out, dropped = QA.check_walk(walk, self.EX, "掃き出し法の手順")
        self.assertEqual(out, "")
        self.assertTrue(dropped)

    def test_place(self):
        UN.set_data([_u("Z001", "例", "例の文。")], [])
        try:
            self.assertIsInstance(BX.place(["Z001"]), str)
        finally:
            UN.set_data(None)



class WalkFitsTest(unittest.TestCase):
    """例をたどる段の判定の行（1 行目）を読む。無い・読めない・合わないなら例を使わない。"""

    def _walk(self, raw):
        orig = QA.TC.text
        QA.TC.text = lambda *a, **k: raw
        try:
            return QA.walk_example(None, "q", [{"q": "q", "answer": "a"}], "例の文", kind="calc")
        finally:
            QA.TC.text = orig

    def test_fits(self):
        self.assertEqual(self._walk("判定：合う\nこの例では…。"), (True, "この例では…。"))
        self.assertEqual(self._walk("**判定: 合う**\n\nこの例では…。"), (True, "この例では…。"))

    def test_unfit_or_missing(self):
        self.assertEqual(self._walk("判定：合わない"), (False, ""))
        self.assertEqual(self._walk("この例では…。"), (False, ""))

    def test_diagonal_examples_are_trivial(self):
        from calc.schema import ExtractedProblem
        from v2 import worked_example as WE
        p = ExtractedProblem(operation="solve", matrices={"A": [["1", "0"], ["0", "1"]]}, vectors={"b": ["2", "3"]})
        self.assertTrue(WE.trivial_reason(p))


class SetAConvFixesTest(unittest.TestCase):
    """セット A の会話の確かめ（2026-12-18）で見つけた点の直し（作ったデータ）。"""

    def _c(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_v2_turn import compute_direct  # noqa: E402

        class _Deps:
            compute = staticmethod(compute_direct)

        class _C:
            deps = _Deps()

        return _C()

    def test_variant_avoids_the_students_numbers(self):
        from v2 import worked_example as WE
        ex = WE.variant(self._c(), "inverse", not_in="(2 1 / 1 1) の逆行列は？")
        self.assertNotEqual(ex["problem"].matrices["A"], [["2", "1"], ["1", "1"]])

    def test_variant_prefers_the_special_case_asked(self):
        from v2 import worked_example as WE
        for prefer in ("no_solution", "infinite_solutions"):
            ex = WE.variant(self._c(), "solve", prefer=prefer)
            self.assertEqual(ex["result"].special_case, prefer)
        self.assertEqual(WE.variant(self._c(), "solve")["result"].special_case, "none")
