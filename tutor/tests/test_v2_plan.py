"""問いの分解（plan）：2 段階の計算の道具・方法の指定・振り分け・モデルが書いた計算の削除・問いの確かめ。
例は 4 つ目の 60 問で答えきれなかった質問（計算が途中で止まる・方法を使わない・はい・いいえに答えない）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from calc.parse_text import detect_method_hint  # noqa: E402
from v2 import calc_tools as CTL  # noqa: E402
from v2 import plan as PL  # noqa: E402
from v2 import turn as T  # noqa: E402


def run(tool, **args):
    r = CTL.run({"tool": tool, "args": args})
    assert r.ok, (tool, args)
    return r


class TwoStepToolTests(unittest.TestCase):
    def test_plane_through_two_directions_goes_to_the_equation(self):
        r = run("plane_two_directions", point=[0, 0, 0], u=[1, 1, 0], v=[0, 1, 1])
        self.assertIn("x - y + z = 0", r.answer)  # 外積 (1,−1,1) で止めない
        self.assertIn("外積", r.steps[0]["label"])

    def test_point_on_line(self):
        self.assertIn("(7, -2, 4)", run("line_point", point=[1, 0, 2], direction=[3, -1, 1], t=2).answer)

    def test_image_of_line(self):
        self.assertIn("y = \\frac{2}{3}x", run("line_image", matrix=[[1, 1], [2, 0]], point=[0, 0], direction=[1, 2]).answer)
        self.assertIn("1 点", run("line_image", matrix=[[1, 2], [2, 4]], point=[0, 0], direction=[2, -1]).answer)

    def test_inverse_entry_uses_swapped_cofactor(self):
        r = run("inverse_entry", A=[[1, 1, 0], [0, 1, 1], [1, 0, 1]], i=1, j=3)
        self.assertIn("\\tilde{a}_{31}", r.answer)
        self.assertIn("\\frac{1}{2}", r.answer)

    def test_reconstruct_from_diagonal(self):
        r = run("reconstruct", P=[[1, 1], [1, 2]], D=[[2, 0], [0, -1]])
        self.assertIn("\\begin{pmatrix}5 & -3 \\\\ 6 & -4\\end{pmatrix}", r.answer)  # P⁻¹ ではなく A

    def test_letters_independence_and_det_zero(self):
        self.assertIn("それ以外のとき 1 次独立", run("solve_param", condition="independent", vectors=[[1, 2, -1], [2, 4, "k"]], param="k").answer)
        r = run("solve_param", condition="det_zero", vectors=[["a+1", 2], [3, "a"]], param="a")
        self.assertIn("a = -3,\\ 2", r.answer)
        self.assertIn("|A| = 0", r.answer)

    def test_polar_division_in_degrees(self):
        r = run("complex_calc", expr="(4(cos70°+i sin70°))/(2(cos40°+i sin40°))", polar=True)
        self.assertIn("\\cos 30^\\circ", r.answer)
        self.assertIn("θ = 70° − 40° = 30°", r.steps[-1]["ops"])

    def test_engine_methods(self):
        sarrus = run("matrix_op", operation="det", A=[[2, 1, 0], [1, 3, 1], [0, 1, 2]], method="sarrus")
        self.assertIn("サラス", sarrus.steps[0]["label"])
        self.assertIn("8", sarrus.answer)
        factor = run("matrix_op", operation="det", A=[[2, 4, 6], [1, 3, 5], [1, 1, 2]], method="textbook")
        self.assertIn("くくり出す", factor.steps[0]["label"])
        diag = run("matrix_op", operation="diagonalize", A=[[2, 0, 0], [0, 2, 0], [0, 1, 3]])
        self.assertIn("P =", diag.answer)


class MethodHintTests(unittest.TestCase):
    def test_textbook_method(self):
        self.assertEqual(detect_method_hint("[[2,4,6],[1,3,5],[1,1,2]] の行列式を、くくり出しと基本変形で出して"), "textbook")
        self.assertEqual(detect_method_hint("余因子展開と基本変形を組み合わせて行列式を出すってどうやるの？"), "textbook")
        self.assertEqual(detect_method_hint("余因子で逆行列を出して"), "cofactor")
        self.assertEqual(detect_method_hint("サラスの方法で"), "sarrus")


class RoutingHelpersTests(unittest.TestCase):
    def test_plain_requests_skip_the_plan(self):
        for t in ["1 2 / 2 4 の逆行列", "A=[[1,2],[3,4]] の行列式を求めて", "[[2,1],[1,3]] の固有値は？", "逆行列を求めて"]:
            self.assertTrue(T._plain_request(t), t)
        for t in ["A=[[1,2],[3,0]] の A² って、各成分を2乗して [[1,4],[9,0]] でいいよね？",
                  "[[2,4,6],[1,3,5],[1,1,2]] の行列式を、くくり出しと基本変形で出して",
                  "|[[a+1,2],[3,a]]| = 0 になる a を求めて"]:
            self.assertFalse(T._plain_request(t), t)

    def test_model_written_calculation_is_cut(self):
        text = ("内積が 0 になる条件を使います。\n\nこの問題の計算\n答え: $k = -\\frac{1}{4}$\n\n"
                "先ほどの思考で $k = -1/4$ と書いていましたが、これは誤りです。")
        self.assertEqual(T._cut_imitation(text), "内積が 0 になる条件を使います。")
        self.assertIn("下の「この問題の計算」", T._cut_imitation("下の「この問題の計算」で確かめられます。"))


class FakeLLM:
    def __init__(self, plan=None, cover=None, fill="いいえ。成分ごとの 2 乗ではありません。"):
        self.plan, self._cover, self._fill = plan, cover, fill
        self.calls = []

    def json(self, name, system, user, **kw):
        self.calls.append(name)
        return {"plan": self.plan, "plan_cover": self._cover}.get(name) or {}

    def text(self, name, system, user, **kw):
        self.calls.append(name)
        return self._fill


class PlanTests(unittest.TestCase):
    def test_make_execute_and_reject_invented_numbers(self):
        q = "A=[[1,2],[3,0]] の A² って、各成分を2乗して [[1,4],[9,0]] でいいよね？"
        llm = FakeLLM(plan={"asks": [{"text": "成分ごとの 2 乗でよいか", "kind": "yesno"}, {"text": "x", "kind": "bogus"}],
                            "calcs": [{"tool": "matrix_expr", "args": {"matrices": {"A": [[1, 2], [3, 0]]}, "expr": "A^2"}},
                                      {"tool": "vector_expr", "args": {"vectors": {"a": [7, 77]}, "expr": "a"}}]})
        p = PL.execute(PL.make(llm, q), q)
        self.assertEqual([a["kind"] for a in p["asks"]], ["yesno"])
        self.assertEqual([d["tool"] for d in p["done"]], ["matrix_expr"])
        self.assertIn("numbers_not_in_question", p["rejected"][0]["why"])
        self.assertTrue(PL.talk_asks(p))
        block = PL.prompt_block(p)
        self.assertIn("はい・いいえ", block)
        self.assertIn("7,2;3,6", block.replace(" ", ""))  # 計算の結果を結論の根拠に渡す

    def test_cover_fills_only_unanswered_talk_asks(self):
        os.environ["TUTOR_PLAN"] = "1"
        llm = FakeLLM(cover={"answered": [False, True]})
        ctx = T.Ctx(T.new_state(), T.Deps())
        ctx.llm = llm
        plan = {"asks": [{"text": "成分ごとの 2 乗でよいか", "kind": "yesno"}, {"text": "A²", "kind": "compute"}], "done": []}
        out = T._cover(ctx, "q", plan, "A² は A と A の積です。", "", "")
        self.assertTrue(out.startswith("いいえ。"))  # はい・いいえの問いが最初なら、答えを先頭に置く
        self.assertEqual(llm.calls, ["plan_cover", "plan_fill"])

    def test_cover_mismatch_does_not_fill(self):
        llm = FakeLLM(cover={"answered": [False]})
        self.assertEqual(PL.cover(llm, "q", [{"text": "a", "kind": "yesno"}, {"text": "b", "kind": "explain"}], "x"), [True, True])


class RenumberTests(unittest.TestCase):
    def test_removed_section_does_not_leave_a_gap(self):
        from v2 import worked_example as WE

        t = "**① 条件**\nあ\n\n**② 計算**\n$$\\begin{pmatrix}1 & 2 \\\\ 3 & 7\\end{pmatrix}$$\n\n**③ 結論**\nう"
        out, removed = WE.strip_unchecked(t)
        self.assertTrue(removed)
        self.assertIn("**② 結論**", out)


class GroundCheckTests(unittest.TestCase):
    def test_fixes_only_the_flagged_sentence(self):
        from v2 import ground as GR

        text = "基本行列は単位行列に行基本変形を 1 回したものです。基本行列を掛けると面積の倍率が必ず変わります。"

        class LLM:
            def json(self, name, system, user, **kw):
                self.user = user
                return {"errors": [{"quote": "基本行列を掛けると面積の倍率が必ず変わります", "why": "Ⅰ型の行列式は 1"}]}

            def text(self, name, system, user, **kw):
                return "Ⅰ型の基本行列は行列式が 1 なので、掛けても面積の倍率は変わりません。"

        llm = LLM()
        out, info = GR.check_and_fix(llm, "基本行列ってなに？", "教科書", text, facts="- A² = [[7,2],[3,6]]")
        self.assertIn("基本行列は単位行列に", out)
        self.assertIn("Ⅰ型の基本行列は行列式が 1", out)
        self.assertNotIn("必ず変わります", out)
        self.assertEqual(len(info["fixed"]), 1)
        self.assertIn("システムが計算した結果", llm.user)

    def test_unlocatable_quote_is_left_alone(self):
        from v2 import ground as GR

        self.assertIsNone(GR.locate("行列の積は順番で変わります。", "固有値は必ず実数"))


class ReviseThinkingDraftTests(unittest.TestCase):
    def test_rewrite_does_not_think_again(self):
        os.environ["TUTOR_THINK_ANSWER"] = "nonfull"
        calls = []

        class LLM:
            def text(self, name, system, user, **kw):
                calls.append({"name": name, "thinking": kw.get("thinking"), "user": user})
                if len(calls) == 1:
                    return "行列は $\\begin{pmatrix}1 & 2 \\\\ 3 & 5\\end{pmatrix}$ のように書けます。"
                return "行列は記号で $A$ と書けます。"

        ctx = T.Ctx(T.new_state(), T.Deps())
        ctx.llm = LLM()
        ctx.thinking = True
        try:
            text, ginfo, *_ = T._generate_checked(ctx, "concept", "行列ってなに？", "", [], "", "partial", "", [], None,
                                                 no_numbers=True)
        finally:
            os.environ["TUTOR_THINK_ANSWER"] = "0"
        self.assertEqual([c["thinking"] for c in calls], [True, False])
        self.assertIn("前に書いた下書き", calls[1]["user"])
        self.assertTrue(ginfo.get("revised_from_thinking"))


class ReasoningFieldTests(unittest.TestCase):
    """思考を reasoning_content で返すサーバーでは、本文が出始めたら打ち切らない。"""

    def _stream(self, chunks):
        from types import SimpleNamespace as NS

        class Client:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kw):
                        Client.kw = kw
                        for rc, c in chunks:
                            yield NS(choices=[NS(delta=NS(content=c, reasoning_content=rc, model_extra={}))])
        return Client

    def test_answer_in_content_is_not_cut_and_effort_is_sent(self):
        import time as _t
        from v2 import llm as L

        os.environ["TUTOR_REASONING_EFFORT"] = "low"
        try:
            client = self._stream([("考え", None), (None, "通ります。")] + [(None, "代入すると 0。")])
            llm = L.LLM(client, "m")
            orig = _t.monotonic
            seq = iter([0.0, 0.1, 0.2] + [100.0] * 50)  # 本文が出始めたあとに締め切り（1 秒）を過ぎる
            L.time.monotonic = lambda: next(seq)
            try:
                out = llm.text("t", "s", "u", thinking=True, think_deadline_s=1.0)
            finally:
                L.time.monotonic = orig
        finally:
            os.environ.pop("TUTOR_REASONING_EFFORT", None)
        self.assertIn("通ります", out)
        self.assertEqual(client.kw["extra_body"]["chat_template_kwargs"]["reasoning_effort"], "low")


if __name__ == "__main__":
    unittest.main()
