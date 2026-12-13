"""重大な誤りを無くす作業 A（2026-12-02 の計画）：計算の答えの確かめ（止め方）、数の防火壁、「一部だけ」の扱い、道具の直し。
例は 5 つ目の 60 問（g002・g005・g013・g021・g023・g036・g055・g057 など）と 4 つ目の問題 24 問（f005・f047）。
偽の LLM を使う（ネットワーク不要）。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from v2 import calc_tools as CTL  # noqa: E402
from v2 import plan as PL  # noqa: E402
from v2 import turn as T  # noqa: E402
from v2 import worked_example as WE  # noqa: E402


def run(tool, **args):
    r = CTL.run({"tool": tool, "args": args})
    assert r.ok, (tool, args)
    return r


class ToolFixTests(unittest.TestCase):
    def test_unit_vector_inside_expression(self):  # g002：A から AB→ の向きに長さ 6 進んだ点
        r = run("vector_expr", vectors={"a": [1, -1, 3], "b": [3, -3, 2]}, expr="a + 6 * unit(b - a)")
        self.assertIn("\\begin{pmatrix}5 \\\\ -5 \\\\ 1\\end{pmatrix}", r.answer)
        self.assertIn("|b-a| = 3", r.steps[0]["ops"])
        self.assertIn("|\\boldsymbol{b}-\\boldsymbol{a}| = 3", run("vector_expr", vectors={"a": [1, -1, 3], "b": [3, -3, 2]}, expr="|b-a|").answer)
        self.assertIn("= 2", run("vector_expr", vectors={"a": [-1, "√3"]}, expr="|a|", norm=True).answer)  # g001

    def test_surds_written_as_decimals_are_exact(self):  # g021：√2 を小数で書いて捨てていた
        r = run("transform", sequence=["rot:45"], preimage=[1.4142135623730951, 4.242640687119285])
        self.assertIn("(4, 2)", r.answer)
        self.assertEqual(CTL.numbers_from_question({"preimage": [1.4142135623730951, 4.242640687119285]}, "点 (√2, 3√2)"), [])
        self.assertIn("(4, 2)", run("transform", sequence=["rot:45"], preimage=["√2", "3√2"]).answer)
        # 桁の少ない小数は √2 と決めない（分数 707/500 になり、質問に無い数として計算を使わない）
        self.assertEqual(CTL.numbers_from_question({"preimage": [1.414, 4.243]}, "点 (√2, 3√2)"), ["707/500", "4243/1000"])

    def test_matrix_from_two_point_images(self):  # g023
        r = run("matrix_from_point_images", points=[[1, 3], [2, 1]], images=[[0, 7], [5, 4]])
        self.assertIn("\\begin{pmatrix}3 & -1 \\\\ 1 & 2\\end{pmatrix}", r.answer)

    def test_hyperbola_with_foci_on_y_axis(self):  # g055：頂点 (2, 0) と書いていた
        r = run("conic_from_foci", kind="hyperbola", c="√13", value=4, axis="y")
        self.assertIn("\\frac{y^2}{4} - \\frac{x^2}{9} = 1", r.answer)
        self.assertIn("頂点 (0, 2)", r.check)
        self.assertIn("(0, ±√13)", r.why)

    def test_identity_E_in_matrix_expression(self):  # g013：A² − 5A + 7E
        r = run("matrix_expr", matrices={"A": [[2, -1], [1, 3]]}, expr="A^2-5A+7E")
        self.assertIn("\\begin{pmatrix}0 & 0 \\\\ 0 & 0\\end{pmatrix}", r.answer)

    def test_abs_squared_of_complex(self):  # g054：|z|² と z² の取り違え
        r = run("complex_calc", expr="|3-i|^2")
        self.assertIn("= 10", r.answer)
        self.assertIn("3² + (−1)² = 10", r.steps[1]["ops"])

    def test_image_of_a_point_after_building_the_matrix(self):  # g050：f(3,1,−1)
        r = run("matrix_from_images", images=[[1, 4], [-1, 0], [2, 3]], point=[3, 1, -1])
        self.assertIn("f(3, 1, -1) = \\begin{pmatrix}0 \\\\ 9\\end{pmatrix}", r.answer)

    def test_conic_3x3_matrix(self):  # g056：x² + 2xy − y² + 4x − 2y + 1 = 0 の Ã
        r = run("conic_matrix", x2=1, xy=2, y2=-1, x=4, y=-2, c=1)
        self.assertIn("\\begin{pmatrix}1 & 1 & 2 \\\\ 1 & -1 & -1 \\\\ 2 & -1 & 1\\end{pmatrix}", r.answer)

    def test_dot_and_angle_from_norms(self):  # g005：|a|=2, |b|=3, |a−b|=√7
        r = run("angle_from_norms", norm_a=2, norm_b=3, norm_expr="√7", expr="a-b")
        self.assertIn("= 3", r.answer)
        self.assertIn("60^\\circ", r.answer)


class FakeJSON:
    """task ごとに JSON（dict）か文字列を返す偽の LLM（v2.llm.LLM と同じ呼び方）。"""

    def __init__(self, **out):
        self.out, self.calls = out, []

    def json(self, name, system, user, **kw):
        self.calls.append(name)
        v = self.out.get(name, {})
        return v(user) if callable(v) else v

    def text(self, name, system, user, **kw):
        self.calls.append(name)
        return self.out.get(name, "")


def done(tool, **args):
    return {"tool": tool, "args": args, "result": run(tool, **args)}


class CalcMatchTests(unittest.TestCase):
    ASKS = [{"text": "A² − 5A + 7E の計算", "kind": "compute"}]

    def test_other_quantity_is_not_shown_and_ask_is_uncovered(self):  # g013：A² だけを答えにしない
        llm = FakeJSON(plan_match={"checks": [{"asked": "A²−5A+7E", "calc": 1, "computed": "A²", "same": False}]})
        plan = PL.verify(llm, "q", {"asks": self.ASKS, "done": [done("matrix_expr", matrices={"A": [[2, -1], [1, 3]]}, expr="A^2")]})
        self.assertEqual(plan["done"], [])
        self.assertEqual(plan["uncovered"], [0])
        self.assertEqual(plan["rejected"][0]["why"], "not_the_asked_quantity")

    def test_same_quantity_is_kept(self):
        llm = FakeJSON(plan_match={"checks": [{"asked": "A²−5A+7E", "calc": 1, "computed": "A²−5A+7E", "same": True}]})
        plan = PL.verify(llm, "q", {"asks": self.ASKS, "done": [done("matrix_expr", matrices={"A": [[2, -1], [1, 3]]}, expr="A^2-5A+7E")]})
        self.assertEqual(len(plan["done"]), 1)
        self.assertEqual(plan["uncovered"], [])

    def test_unreadable_judgement_fails_closed(self):
        llm = FakeJSON(plan_match={"_parse_error": "no_json"})
        plan = PL.verify(llm, "q", {"asks": self.ASKS, "done": [done("matrix_expr", matrices={"A": [[2, -1], [1, 3]]}, expr="A^2")]})
        self.assertEqual((plan["done"], plan["uncovered"]), ([], [0]))

    def test_support_for_talk_asks_is_kept_without_judgement(self):
        llm = FakeJSON()
        asks = [{"text": "A³ は各成分を 3 乗すればよいか", "kind": "yesno"}]
        plan = PL.verify(llm, "q", {"asks": asks, "done": [done("matrix_expr", matrices={"A": [[2, 1], [1, 2]]}, expr="A^3")]})
        self.assertEqual(len(plan["done"]), 1)
        self.assertNotIn("plan_match", llm.calls)  # 計算の問いが無ければ判定しない

    def test_unverified_ask_goes_into_the_prompt(self):
        block = PL.prompt_block({"asks": self.ASKS, "done": [], "uncovered": [0]})
        self.assertIn("確かめられなかった", block)
        self.assertIn("A² − 5A + 7E", block)


class FirewallTests(unittest.TestCase):
    def test_canon_matches_latex_and_plain(self):
        self.assertEqual(WE.canon("$\\boldsymbol{a} \\cdot \\boldsymbol{b} = \\frac{1}{2}$"), WE.canon("a・b = 1/2"))
        self.assertEqual(WE.canon("\\begin{pmatrix}1 & 2 \\\\ 3 & 4\\end{pmatrix}"), WE.canon("[[1,2],[3,4]]"))
        self.assertEqual(WE.canon("$x_3$"), WE.canon("x₃"))

    def test_untraced_value_claims_are_removed(self):  # g005・g021・g057
        q = "|a|=2, |b|=3, |a−b|=√7 のとき a・b はいくつ？"
        text = ("**① 内積を求める**\n$\\boldsymbol{a} \\cdot \\boldsymbol{b} = 4$ です。$|\\boldsymbol{a}| = 2$ を使います。\n\n"
                "**② なす角**\n$\\cos\\theta = \\frac{\\boldsymbol{a}\\cdot\\boldsymbol{b}}{|\\boldsymbol{a}||\\boldsymbol{b}|}$ で求めます。")
        out, removed = WE.firewall(text, q, "")
        self.assertNotIn("= 4", out)
        self.assertIn("|\\boldsymbol{a}| = 2", out)  # 質問の数の書き直しは残す
        self.assertIn("\\cos\\theta", out)  # 一般の公式は残す
        self.assertEqual(len(removed), 1)
        out, _ = WE.firewall("つまり、元の点は $(2, 1)$ です。回転の逆変換を使います。", "45° 回転したら (√2, 3√2) に移った", "")
        self.assertEqual(out, "回転の逆変換を使います。")
        out, _ = WE.firewall("したがって $$ xy = 2 $$ となります。\n\n$$ xy = 2 $$\n\n倍角の公式 $2\\sin\\theta\\cos\\theta = \\sin 2\\theta$ を使います。",
                             "双曲線 X²−Y²=2 を 45° 回転したら？", "")
        self.assertNotIn("xy = 2", out)
        self.assertIn("2\\sin\\theta\\cos\\theta", out)

    def test_values_computed_by_code_survive(self):
        out, removed = WE.firewall("$\\boldsymbol{a}\\cdot\\boldsymbol{b} = 3$ なので、なす角は $60^\\circ$ です。",
                                   "|a|=2, |b|=3, |a−b|=√7", "a·b = 3\nθ = 60°")
        self.assertEqual(removed, [])
        self.assertFalse(WE.firewall("$k = \\frac{2}{3}$ です。", "b=(1,4,k)", "k = 2/3")[1])

    def test_removed_display_takes_its_lead_in_and_lead_out(self):  # g057 の再実行：「分母を払うと、となります。」
        text = "代入します。分母の $2$ を払うと、\n$$ xy = -1 $$\nとなります。この形は双曲線です。"
        out, _ = WE.firewall(text, "双曲線 X²−Y²=2 を 45° 回転したら？", "", [{"quote": "xy = -1", "value": "xy = -1"}])
        self.assertEqual(out, "代入します。\nこの形は双曲線です。")

    def test_array_matrix_and_empty_heading(self):  # g019：掃き出しの途中の行列（array 環境）
        text = ("**① 拡大係数行列をつくる**\n$$\\left(\\begin{array}{cc|cc}1&0&0&0 \\\\ 0&1&0&1\\end{array}\\right)$$\n\n"
                "**② 右半分を読む**\n右半分が逆行列です。")
        self.assertTrue(WE.numeric_structures(text))
        out, removed = WE.firewall(text, "[[3,1],[5,2]] の逆行列", "")
        self.assertNotIn("array", out)
        self.assertNotIn("拡大係数行列をつくる", out)  # 中身を消した見出しも消す
        self.assertIn("**① 右半分を読む**", out)  # 番号を振り直す
        # 質問の行列と同じ行列は残す
        self.assertFalse(WE.firewall("$$\\begin{pmatrix}3 & 1 \\\\ 5 & 2\\end{pmatrix}$$", "[[3,1],[5,2]] の逆行列", "",
                                     allowed=WE.matrix_keys("[[3,1],[5,2]]"))[1])

    def test_llm_claims_catch_entries_and_variables(self):  # g036・f047：右辺が 0 の主張は正規表現の網で見ない
        q = "|[[1,3,2],[0,2,0],[4,1,5]]| を2行目で余因子展開したら +6 になった"
        text = "この行列では $a_{22}$ と $a_{23}$ が 0 なので、残る項は 1 つです。2 行目で展開します。"
        claims = [{"quote": "$a_{22}$ と $a_{23}$ が 0", "value": "a22 = 0, a23 = 0"}]
        out, removed = WE.firewall(text, q, "", claims)
        self.assertEqual(out, "2 行目で展開します。")
        ok = [{"quote": "$a_{21}$ と $a_{23}$ が 0", "value": "a21 = 0, a23 = 0"}]
        self.assertFalse(WE.firewall("$a_{21}$ と $a_{23}$ が 0 です。", q, "", ok)[1])
        text = "$\\lambda = 2$ のとき $x_3 = 0$ となり、$x_1, x_2$ は自由です。固有空間を調べます。"
        out, _ = WE.firewall(text, "[[2,0,0],[0,2,0],[0,1,3]] の対角化", "式にすると x₂ + x₃ = 0",
                             [{"quote": "$x_3 = 0$ となり", "value": "x_3 = 0"}])
        self.assertEqual(out, "固有空間を調べます。")
        # 記号だけの左辺の主張は、右辺が −1 でも照らす（g057 の再実行：xy = −1 を通していた）
        out, _ = WE.firewall("したがって、求める式は $xy = -1$ です。回転の式を代入します。", "双曲線 X²−Y²=2 を 45° 回転したら？",
                             "標準形は x^2/2 - y^2/2 = 1", [{"quote": "求める式は $xy = -1$", "value": "xy = -1"}])
        self.assertEqual(out, "回転の式を代入します。")
        # k ≠ −2 は k = −2 と同じ数の主張として照らす（f037 の再実行で正しい文を消していた）
        self.assertFalse(WE.firewall("$k = -2$ のとき 1 次従属、それ以外のとき 1 次独立です。", "(1,2,−1) と (2,4,k)", "k = -2 のとき 1 次従属",
                                     [{"quote": "$k = -2$ のとき 1 次従属", "value": "k = -2"},
                                      {"quote": "それ以外のとき 1 次独立", "value": "k ≠ -2"}])[1])
        # 文字を含む式は、出てくる数が質問か計算結果にあれば残す（f011：垂線のパラメータ表示）
        self.assertFalse(WE.firewall("垂線は $(x, y, z) = (3 + t, 1 + t, 2 + t)$ です。", "点 A(3,1,2) から平面 x+y+z=3", "",
                                     [{"quote": "(3 + t, 1 + t, 2 + t)", "value": "(x, y, z) = (3 + t, 1 + t, 2 + t)"}])[1])
        self.assertFalse(WE.firewall("垂線は $(x, y, z) = (3, 1, 2) + t(1, 1, 1)$ です。", "点 A(3,1,2) から平面 x+y+z=3", "",
                                     [{"quote": "(3, 1, 2) + t(1, 1, 1)", "value": "(x, y, z) = (3, 1, 2) + t(1, 1, 1)"}])[1])
        # 言い方がまちまちな主張（次元・個数）は、その数が計算結果にあれば残す
        self.assertFalse(WE.firewall("固有空間の次元は 2 です。", "[[2,0,1],[0,3,0],[1,0,2]]", "λ = 3, 1 次独立な固有ベクトル 2 本",
                                     [{"quote": "固有空間の次元は 2", "value": "dim W = 2"}])[1])


class PartialTests(unittest.TestCase):
    PLAN = {"asks": [{"text": "r と θ", "kind": "compute"}], "done": [{"result": None}], "uncovered": []}

    def test_only_numbers_missing_and_computed(self):
        self.assertTrue(T._partial_is_only_numbers("a=(-1,√3)の具体的なr,θの値", self.PLAN))
        self.assertTrue(T._partial_is_only_numbers("45°回転の逆変換を適用して元の座標を計算する手順や結果", self.PLAN))
        self.assertFalse(T._partial_is_only_numbers("2点の対応から行列の成分を特定する手順", self.PLAN))
        self.assertFalse(T._partial_is_only_numbers("結合法則が成り立つ理由（証明）", self.PLAN))
        self.assertFalse(T._partial_is_only_numbers("a=(-1,√3)の具体的なr,θの値", {**self.PLAN, "uncovered": [0]}))
        self.assertFalse(T._partial_is_only_numbers("a=(-1,√3)の具体的なr,θの値", {**self.PLAN, "done": []}))

    def test_supplement_is_cut_to_two_sentences(self):
        text = ("教科書の説明です。\n\n**ここからは、教科書で見つからなかった部分の補足です。**\n"
                "一つ目の文です。二つ目の文です。\n$$ x = 1 $$\n三つ目の文です。")
        out = T._trim_supplement(text)
        self.assertTrue(out.endswith("一つ目の文です。二つ目の文です。"))
        self.assertNotIn("$$", out)
        with mock.patch.dict(os.environ, {"TUTOR_PARTIAL_NARROW": "0"}):
            self.assertFalse(T._partial_is_only_numbers("具体的な値", self.PLAN))


class FailClosedTurnTests(unittest.TestCase):
    """計算の問いに答える計算が無いとき、行列の計算エンジン・別の道具に落とさず、数なしの説明＋注意書きにする（g002）。"""

    def test_no_engine_fallback_and_notice(self):
        from test_v2_turn import FakeLLM, classify_json, deps

        q = "A(1,−1,3), B(3,−3,2) のとき、A から AB→ の向きにちょうど長さ 6 だけ進んだ点の座標は？"
        plan = {"asks": [{"text": "A から AB の向きに長さ 6 進んだ点の座標", "kind": "compute"}],
                "calcs": [{"tool": "vector_expr", "args": {"vectors": {"a": [1, -1, 3]}, "expr": "a·a"}}]}
        answer = ("**① 向きの単位ベクトルをつくる**\n$\\overrightarrow{AB}$ をその大きさで割ります。\n\n"
                  "**② 長さ 6 だけ進む**\n答えは $(5, -5, 1)$ です。")
        llm = FakeLLM(plan=json.dumps(plan, ensure_ascii=False), classify=classify_json(goal="procedure", search_query="ベクトル 大きさ"),
                      answer_procedure=answer, num_claims='{"claims": []}', ground_check='{"errors": []}', **{"*": "{}"})
        with mock.patch.dict(os.environ, {"TUTOR_PLAN": "1", "TUTOR_CONTRAST": "0"}):
            resp, _ = T.handle_turn({}, {"text": q, "prefs": {"inline_figures": False}}, deps(llm))
        tasks = llm.tasks()
        self.assertNotIn("extract", tasks)  # 行列の計算エンジンの書き出しに落とさない
        self.assertNotIn("calc_tool", tasks)
        self.assertIn(T.MSG_CALC_UNVERIFIED, resp["notice"] or "")
        self.assertNotIn("(5, -5, 1)", resp["text_md"])  # 確かめていない答えの座標は出さない
        self.assertIn("単位ベクトル", resp["text_md"])
        self.assertEqual(resp["debug"]["calc_unverified"], ["A から AB の向きに長さ 6 進んだ点の座標"])



# ---------------------------------------------------------------------------
# 最後の直し（2026-12-02 の 2 回目）：防火壁の後の書き直し（g046）、変換をしない計算（g057）、注意書き、式で計算する道具
# ---------------------------------------------------------------------------

class AfterFirewallRewriteTests(unittest.TestCase):
    """g046：本文の正しい P⁻¹AP = [[0,0],[0,2]] を、回答を返す直前の書き直しが「AP」の積と読んで [[0,2],[0,2]] にした。"""
    A = "$A = \\begin{pmatrix} 1 & 1 \\\\ 1 & 1 \\end{pmatrix}$、$P = \\begin{pmatrix} 1 & 1 \\\\ -1 & 1 \\end{pmatrix}$ とおく。"
    D = "\\begin{pmatrix} 0 & 0 \\\\ 0 & 2 \\end{pmatrix}"

    def test_part_of_a_longer_product_is_not_rewritten(self):
        from v2 import mathtext as MT

        for lhs in ("P^{-1}AP", "P^{-1} A P", "\\boldsymbol{x}^{T}AP"):
            t = self.A + f"すると ${lhs} = {self.D}$ です。"
            log: list = []
            self.assertEqual(MT.fix_named(t, log), t, lhs)
            self.assertEqual(log, [])
        # 3 つの行列の積の後ろ 2 つだけを計算し直さない
        t3 = ("$$\\begin{pmatrix}1&1\\\\1&1\\end{pmatrix}\\begin{pmatrix}1&1\\\\-1&1\\end{pmatrix}"
              "\\begin{pmatrix}2&0\\\\0&2\\end{pmatrix} = \\begin{pmatrix}0&4\\\\0&4\\end{pmatrix}$$")
        self.assertEqual(MT.fix_products(t3), t3)

    def test_whole_product_claims_are_still_fixed(self):
        from v2 import mathtext as MT

        log: list = []
        out = MT.fix_named(self.A + f"$AP = {self.D}$", log)
        self.assertIn("\\begin{pmatrix}0 & 2 \\\\ 0 & 2\\end{pmatrix}", out)  # 積 AP そのものの主張は直す
        self.assertEqual(log[0]["claim"], "AP")
        t2 = "$$\\begin{pmatrix}1&1\\\\1&1\\end{pmatrix}\\begin{pmatrix}1&1\\\\-1&1\\end{pmatrix} = \\begin{pmatrix}0&3\\\\0&2\\end{pmatrix}$$"
        self.assertIn("0 & 2 \\\\ 0 & 2", MT.fix_products(t2))

    def test_values_the_firewall_passed_are_not_rewritten(self):
        from v2 import mathtext as MT

        keys = WE.matrix_keys(self.D)
        keep = lambda body: WE._mat_key(body) in keys  # noqa: E731
        t = self.A + f"$AP = {self.D}$"
        self.assertEqual(MT.fix_named(t, [], keep), t)

    def test_finish_uses_the_firewall_keys(self):
        ctx = T.Ctx(T.new_state(), T.Deps())
        ctx.verified_keys = WE.matrix_keys(self.D)
        t = self.A + f"$AP = {self.D}$"
        resp, _ = T._finish(ctx, ctx.response("answer", t), {"text": "q"})
        self.assertIn("0 & 0 \\\\ 0 & 2", resp["text_md"])
        self.assertNotIn("fixed_products", ctx.debug)

    def test_firewall_still_removes_an_untraced_diagonal(self):
        q = "[[1,1],[1,1]] は対角化できる？"
        res = "P = \\begin{pmatrix}1 & 1\\\\-1 & 1\\end{pmatrix},\\quad P^{-1}AP = \\begin{pmatrix}0 & 0\\\\0 & 2\\end{pmatrix}"
        keys = WE.matrix_keys(res) | WE.matrix_keys(q)
        out, removed = WE.firewall("対角化できます。\n$P^{-1}AP = \\begin{pmatrix}0 & 2 \\\\ 0 & 2\\end{pmatrix}$ となります。", q, res, None, keys)
        self.assertTrue(removed)
        self.assertNotIn("0 & 2 \\\\ 0 & 2", out)


class PiValueTests(unittest.TestCase):
    """開発用の再実行 g001：「θ = 2π/3」は π を数と見ず「θ = 2」と読まれ、|a| = 2 に照らされて残った。"""

    def test_pi_values_are_value_claims(self):
        s = "つまり、$r = 2, \\theta = \\frac{2\\pi}{3}$ となります。"
        self.assertIn(("θ", "2π/3"), WE.candidates(s))
        self.assertTrue(WE.firewall(s, "a=(−1,√3) だと r と θ はいくつ？", "|a| = 2", None, set())[1])
        kept = WE.firewall(s, "a=(−1,√3) だと r と θ はいくつ？", "$r = 2$、$\\theta = \\frac{2 \\pi}{3}$", None, set())
        self.assertEqual(kept[1], [])  # コードの結果にあれば残る


class SkippedOperationTests(unittest.TestCase):
    """g057：「45° 回転したら x, y の式は？求め方は？」に、回転前の双曲線の標準形を「この問題の計算」として付けた。"""
    ASKS = [{"text": "45° 回転したあとの x, y の式", "kind": "compute"}, {"text": "求め方", "kind": "explain"}]

    def conic(self):
        return done("conic", x2=1, xy=0, y2=-1, x=0, y=0, c=-2)

    def test_calculation_without_the_asked_rotation_is_not_shown(self):
        llm = FakeJSON(plan_match={"checks": [{"asked": "回転後の式", "calc": 1, "computed": "回転前の双曲線の標準形",
                                               "skipped": True, "same": False}]})
        plan = PL.verify(llm, "q", {"asks": self.ASKS, "done": [self.conic()]})
        self.assertEqual(plan["done"], [])
        self.assertEqual(plan["uncovered"], [0])
        self.assertEqual(plan["rejected"][0]["why"], "operation_not_performed")
        self.assertEqual(PL.blocks(plan), "")

    def test_part_of_the_asked_quantity_still_supports_the_explanation(self):  # g001：r と θ に |a| = 2（正しい一部）
        asks = [{"text": "式の意味", "kind": "explain"}, {"text": "r と θ の値", "kind": "compute"}]
        # F1：判定に part（問いの量の一部そのものか）を足した。一部なら説明の根拠として残す
        llm = FakeJSON(plan_match={"checks": [{"asked": "r と θ", "calc": 1, "computed": "a の大きさ (r)", "skipped": False, "same": False,
                                               "part": True}]})
        plan = PL.verify(llm, "q", {"asks": asks, "done": [done("vector_expr", vectors={"a": [-1, "√3"]}, expr="|a|")]})
        self.assertEqual(len(plan["done"]), 1)
        self.assertEqual(plan["uncovered"], [1])

    def test_skipped_and_same_together_is_not_an_answer(self):
        llm = FakeJSON(plan_match={"checks": [{"asked": "a", "calc": 1, "computed": "b", "skipped": True, "same": True}]})
        plan = PL.verify(llm, "q", {"asks": self.ASKS[:1], "done": [self.conic()]})
        self.assertEqual((plan["done"], plan["uncovered"]), ([], [0]))

    def test_prompt_and_schema_ask_for_the_skipped_operation(self):
        self.assertIn("skipped", PL.MATCH_SCHEMA["properties"]["checks"]["items"]["required"])
        self.assertIn("回転", PL.MATCH_SYSTEM)


class NoticeTests(unittest.TestCase):
    """注意書きに引く判定の文（「…」についての説明は見つかりませんでした）に、判定のモデルの誤った数学が出た。"""

    def test_annotations_are_dropped_and_value_claims_fall_back(self):
        q = "a1=(1,0,−1), a2=(0,1,−2) が張る集合は？"
        self.assertEqual(T._notice_missing("与えられたベクトルが張る集合（直線）の導出", q, []), "与えられたベクトルが張る集合の導出")
        self.assertEqual(T._notice_missing("具体的な数値計算結果（5）", "A=[[1,2],[3,4]] のとき |tAA| は？", []), "具体的な数値計算結果")
        k = "(1,2,−1) と (2,4,k) が1次独立になるのは k がどんなとき？"
        self.assertEqual(T._notice_missing("k は 4 になる理由", k, []), "")
        self.assertEqual(T._notice_missing("焦点の具体的な座標(±4,0)と距離の和(10)の計算結果", "楕円 x²/25+y²/9=1 の焦点は？", []), "")
        self.assertEqual(T._notice_missing("y²=8xにおける焦点座標(2,0)と準線x=-2", "放物線 y²=8x の焦点と準線は？", []), "")

    def test_what_the_question_says_is_kept(self):
        self.assertEqual(T._notice_missing("点(-2,5)とベクトル(4,1)への適用", "点 (−2,5) を通ってベクトル (4,1) に垂直な直線の式は？", []),
                         "点(-2,5)とベクトル(4,1)への適用")
        self.assertEqual(T._notice_missing("連立方程式での対応操作、k=0禁止の理由", "「i 行を k 倍」で k=0 はダメなの？", []),
                         "連立方程式での対応操作、k=0禁止の理由")
        self.assertEqual(T._notice_missing("双曲線X²−Y²=2への具体的な適用", "双曲線 X²−Y²=2 を 45° 回転したら？", []), "双曲線X²−Y²=2への具体的な適用")
        self.assertEqual(T._notice_missing("(AB)²の展開式(ABAB)や理由", "(AB)²=A²B² だよね？", []), "(AB)²の展開式や理由")

    def test_turn_notice_is_generic_and_gap_log_keeps_the_raw_text(self):
        from test_v2_turn import FakeLLM, classify_json, deps

        q = "(1,2,−1) と (2,4,k) が1次独立になるのは k がどんなとき？"
        miss = "k は 4 になる理由と平面の式"
        llm = FakeLLM(plan=json.dumps({"asks": [{"text": "1 次独立になる k", "kind": "explain"}], "calcs": []}, ensure_ascii=False),
                      classify=classify_json(goal="reason", search_query="1次独立"),
                      answerable=json.dumps({"verdict": "partial", "support": [1], "missing": miss}, ensure_ascii=False),
                      answer_reason="2 本のベクトルが平行でなければ 1 次独立です。", num_claims='{"claims": []}',
                      ground_check='{"errors": []}', **{"*": "{}"})
        with mock.patch.dict(os.environ, {"TUTOR_PLAN": "1", "TUTOR_CONTRAST": "0"}):
            resp, st = T.handle_turn({}, {"text": q, "prefs": {"inline_figures": False}}, deps(llm))
        self.assertTrue((resp["notice"] or "").startswith(T.MSG_PARTIAL_GENERIC), resp["notice"])
        self.assertNotIn("k は 4", resp["notice"])
        self.assertEqual(st["gaps"][-1]["missing"], miss)


P_A = {"quantity": "A²−5A+7E", "steps": [{"label": "行列 A", "name": "A", "expr": "Matrix([[2, -1], [1, 3]])"},
                                          {"label": "A² − 5A + 7E", "name": "R", "expr": "A**2 - 5*A + 7*eye(2)"}], "answer": "R"}
P_B = {"quantity": "A²−5A+7E", "steps": [{"label": "行列 A", "name": "A", "expr": "Matrix([[2, -1], [1, 3]])"},
                                          {"label": "まとめて", "name": "R", "expr": "A*A - 5*A + 7*eye(2)"}], "answer": "R"}
P_WRONG = {"quantity": "A²", "steps": [{"label": "行列 A", "name": "A", "expr": "Matrix([[2, -1], [1, 3]])"},
                                        {"label": "A²", "name": "R", "expr": "A**2"}], "answer": "R"}
SAME_MATCH = {"checks": [{"asked": "A²−5A+7E", "calc": 1, "computed": "A²−5A+7E", "skipped": False, "same": True}]}


class ProgramWiringTests(unittest.TestCase):
    """TUTOR_CALC_PROGRAM=1：決まった道具で答えられなかった計算の問いだけを、式で計算する道具で解く。"""
    Q = "A=[[2,−1],[1,3]] のとき A²−5A+7E を計算して"
    PLAN = {"asks": [{"text": "A²−5A+7E", "kind": "compute"}], "calcs": []}

    def run_plan(self, env="1", q=None, plan=None, **out):
        llm = FakeJSON(plan=plan or self.PLAN, **out)
        with mock.patch.dict(os.environ, {"TUTOR_CALC_PROGRAM": env, "TUTOR_CALC_STRICT": "1"}):
            p, exc = PL.take(PL.start(llm, q or self.Q))
        self.assertIsNone(exc)
        return p, llm

    def test_on_by_default_and_switch_off(self):
        # F1：7 つ目の 300 問で、一致して使う答えの誤り 1/138（0.7%）だったので既定で使う（f1_program_score）
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TUTOR_CALC_PROGRAM", None)
            self.assertTrue(PL.program_enabled())
        p, llm = self.run_plan(env="0", calc_program_1=P_A, calc_program_2=P_B, plan_match=SAME_MATCH)
        self.assertNotIn("calc_program_1", llm.calls)
        self.assertEqual(p["uncovered"], [0])
        self.assertIsNone(PL.public(p)["program"])

    def test_agreeing_programs_that_pass_the_match_become_a_tool(self):
        p, llm = self.run_plan(calc_program_1=P_A, calc_program_2=P_B, plan_match=SAME_MATCH)
        self.assertEqual(p["uncovered"], [])
        self.assertEqual([d["tool"] for d in p["done"]], [PL.PROGRAM_TOOL])
        self.assertIn("plan_match", llm.calls)  # ほかの計算と同じ確かめを通す
        pub = PL.public(p)
        self.assertEqual(pub["done"], ["calc_program"])
        self.assertTrue(pub["program"][0]["used"])
        json.dumps(pub, ensure_ascii=False)  # 記録に書ける
        self.assertIn("\\begin{pmatrix}0 & 0 \\\\ 0 & 0\\end{pmatrix}", PL.blocks(p))

    def test_failed_match_disagreement_or_no_data_keeps_the_notice(self):
        bad = {"checks": [{"asked": "A²−5A+7E", "calc": 1, "computed": "A²", "skipped": False, "same": False}]}
        p, _ = self.run_plan(calc_program_1=P_A, calc_program_2=P_B, plan_match=bad)
        self.assertEqual((p["done"], p["uncovered"]), ([], [0]))
        self.assertFalse(p["program"][0]["used"])
        p, _ = self.run_plan(calc_program_1=P_A, calc_program_2=P_WRONG, plan_match=SAME_MATCH)
        self.assertEqual((p["uncovered"], p["program"][0]["why"]), ([0], "disagree"))
        p, llm = self.run_plan(q="行列 A の A²−5A+7E ってどう計算するの？", calc_program_1=P_A, calc_program_2=P_B, plan_match=SAME_MATCH)
        self.assertNotIn("calc_program_1", llm.calls)  # 質問に具体的な数が無い

    def test_not_used_when_a_fixed_tool_covers_the_ask(self):
        plan = {"asks": self.PLAN["asks"], "calcs": [{"tool": "matrix_expr", "args": {"matrices": {"A": [[2, -1], [1, 3]]}, "expr": "A^2-5A+7E"}}]}
        p, llm = self.run_plan(plan=plan, calc_program_1=P_A, calc_program_2=P_B, plan_match=SAME_MATCH)
        self.assertEqual([d["tool"] for d in p["done"]], ["matrix_expr"])
        self.assertNotIn("calc_program_1", llm.calls)

    def test_turn_shows_the_program_and_its_values_pass_the_firewall(self):
        from test_v2_turn import FakeLLM, classify_json, deps

        q = "A=[[2,−1],[1,3]] のとき A²−5A+7E を計算して。なんでそうなるの？"
        plan = {"asks": [{"text": "A²−5A+7E", "kind": "compute"}, {"text": "なぜそうなるか", "kind": "explain"}], "calcs": []}
        answer = ("ケイリー・ハミルトンの定理から、結果は $\\begin{pmatrix}0 & 0 \\\\ 0 & 0\\end{pmatrix}$ です。\n"
                  "途中の $A^2$ は $\\begin{pmatrix}9 & 9 \\\\ 9 & 9\\end{pmatrix}$ です。")
        llm = FakeLLM(plan=json.dumps(plan, ensure_ascii=False), classify=classify_json(goal="reason", search_query="ケイリー・ハミルトン"),
                      calc_program_1=json.dumps(P_A, ensure_ascii=False), calc_program_2=json.dumps(P_B, ensure_ascii=False),
                      plan_match=json.dumps(SAME_MATCH, ensure_ascii=False), answer_reason=answer,
                      num_claims='{"claims": []}', ground_check='{"errors": []}', **{"*": "{}"})
        with mock.patch.dict(os.environ, {"TUTOR_PLAN": "1", "TUTOR_CONTRAST": "0", "TUTOR_CALC_PROGRAM": "1"}):
            resp, _ = T.handle_turn({}, {"text": q, "prefs": {"inline_figures": False}}, deps(llm))
        text = resp["text_md"]
        self.assertIn("**この問題の計算**", text)
        self.assertIn("ケイリー・ハミルトンの定理から、結果は", text)  # コードの値と同じ行列は残る
        self.assertNotIn("9 & 9", text)  # コードに無い行列は消える
        self.assertNotIn(T.MSG_CALC_UNVERIFIED, resp["notice"] or "")
        self.assertEqual(resp["debug"]["plan"]["done"], ["calc_program"])
        self.assertTrue(resp["debug"]["plan"]["program"][0]["used"])


if __name__ == "__main__":
    unittest.main()
