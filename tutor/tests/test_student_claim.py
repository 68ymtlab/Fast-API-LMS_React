"""学生が自分の式と結果を見せて「これが〜？」と聞いたとき、その式をなぞっただけの計算を「確かめた結果」として出さない。
2026-12-16、セット A の 7 の答え合わせ（P⁻¹Q を計算したら … これが f の行列？）で、計画が学生の式 P⁻¹Q だけを計算し、
確かめた欄に出たその値に引っぱられて「はい」と答えた（21 回中 3 回）。数はセット A と別のものを使う。
あわせて、移る点の言い回しは座標のすぐ後ろだけを見る（push 前の最後の Opus のレビュー）。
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
from v2 import plan as PL  # noqa: E402
from v2 import qa_flow as QA  # noqa: E402
from v2 import turn as T  # noqa: E402

A, B = [[2, 1], [1, 1]], [[3, 1], [4, 2]]
Q = "A=[[2,1],[1,1]]、B=[[3,1],[4,2]] で、XA = B の X を A^(-1)B で計算したら [[-1,-1],[5,3]] になった。これが X？"


def done(expr, matrices=None):
    c = {"tool": "matrix_expr", "args": {"matrices": matrices or {"A": A, "B": B}, "expr": expr}}
    return {**c, "result": CTL.run(c)}


class RestatesClaimTests(unittest.TestCase):
    def test_student_expression_with_the_student_result(self):
        self.assertTrue(PL.restates_claim(done("A^(-1)B"), Q))

    def test_other_calcs_are_not_claims(self):
        self.assertFalse(PL.restates_claim(done("B A^(-1)"), Q))                       # 正しい式（答えが学生の行列と違う）
        self.assertFalse(PL.restates_claim(done("A^(-1)B"), Q.replace("[[-1,-1],[5,3]] になった。", "")))  # 学生の結果が無い
        self.assertFalse(PL.restates_claim(done("A^(-1)", {"A": A}), "A=[[2,1],[1,1]] の逆行列は [[1,-1],[-1,2]] で合ってる？"))  # 行列 1 つ
        pts = {"tool": "matrix_from_point_images", "args": {"points": [[1, 0], [1, 1]], "images": [[2, 1], [3, 2]]}}
        q = "(1,0) を (2,1) に、(1,1) を (3,2) に移す 1 次変換の行列は [[2,1],[1,1]] で合ってる？"
        self.assertFalse(PL.restates_claim({**pts, "result": CTL.run(pts)}, q))        # 直接求めた計算

    def test_review_cases(self):
        # 名前を続けて書いた式（AB）、√ の成分（Opus のレビュー）
        q = "A=[[2,1],[1,1]]、B=[[3,1],[4,2]] で AB を計算したら [[10,4],[7,3]] になった。これが BA？"
        self.assertTrue(PL.restates_claim(done("AB"), q))
        self.assertTrue(PL.restates_claim(done("A B"), q))
        sq = {"A": [["√2", 0], [0, 1]], "B": [[3, 1], [0, 1]]}
        self.assertTrue(PL.restates_claim(done("AB", sq), "A=[[√2,0],[0,1]]、B=[[3,1],[0,1]] で AB を計算したら [[3√2, √2],[0,1]] になった。合ってる？"))
        # 質問に無い式（計画が自分で足した正しい式・目標の行列を確かめる計算）、比べる式、学生の結果が無い式には付けない
        self.assertFalse(PL.restates_claim(done("B A^(-1)"), "A=[[2,1],[1,1]]、B=[[3,1],[4,2]] で X=[[2,-1],[2,0]] が XA = B をみたすか確かめて"))
        self.assertFalse(PL.restates_claim(done("AB, BA"), q))
        self.assertFalse(PL.restates_claim(done("AB"), "A=[[2,1],[1,1]]、B=[[3,1],[4,2]] の AB と BA は同じ？"))

    def test_second_review_cases(self):
        # √ が分数の中にある成分、教科書の転置の書き方（ᵗA）、確かめる問い・学生の結果の言い回しが無い問い（Opus の再レビュー）
        r2 = {"A": [["√2", 0], [0, 2]], "B": [[1, 0], [0, 1]]}
        self.assertTrue(PL.restates_claim(done("A^(-1)B", r2), "A=[[√2,0],[0,2]]、B=[[1,0],[0,1]] で A^(-1)B を計算したら [[√2/2,0],[0,1/2]] になった。これが X？"))
        t = done("A^T B^T")
        self.assertTrue(PL.restates_claim(t, "A=[[2,1],[1,1]]、B=[[3,1],[4,2]] で ᵗA ᵗB を計算したら [[7,10],[4,6]] になった。これが ᵗ(AB)？"))
        self.assertFalse(PL.restates_claim(done("A^(-1)B"), "A=[[2,1],[1,1]]、B=[[3,1],[4,2]] のとき A^(-1)B = [[-1,-1],[5,3]] を確かめよ"))

    def test_did_wording(self):
        # 「計算したら」が拾えていなかった（Opus の再々レビュー）
        for t in ("AB を計算したら [[1,2],[3,4]]", "AB を計算してみたら [[1,2],[3,4]]", "AB は [[1,2],[3,4]] となった",
                  "AB が [[1,2],[3,4]] と出た", "AB は [[1,2],[3,4]] だった", "AB は [[1,2],[3,4]] でした"):
            with self.subTest(t):
                self.assertTrue(PL._DID.search(PL._flat(t)))
        # 「計算して … か確かめて」の依頼は学生が見せた結果ではない（Opus のレビュー：「て」を足すと拾った）
        for t in ("AB を計算せよ", "AB を計算して [[1,2],[3,4]] になるか確かめて", "AB を求めて [[1,2],[3,4]] と一致するか確認して"):
            with self.subTest(t):
                self.assertFalse(PL._DID.search(PL._flat(t)))

    def test_execute_marks_the_claim(self):
        plan = PL.execute({"calcs": [{"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": e}}
                                     for e in ("B A^(-1)", "A^(-1)B")]}, Q)
        self.assertEqual([bool(d.get("student_claim")) for d in plan["done"]], [False, True])


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "1", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0", "TUTOR_CALC_PROGRAM": "0"})
class ClaimLayoutTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def run_turn(self, exprs, compose="BBB です。"):
        plan = {"asks": [{"text": "A^(-1)B が X か", "kind": "yesno"}],
                "calcs": [{"tool": "matrix_expr", "args": {"matrices": {"A": A, "B": B}, "expr": e}} for e in exprs]}
        seen = {}

        def answers(llm, task, system, user, **kw):
            seen.setdefault(task, user)
            return {"answers": [{"id": "Q1", "answer": "BBB です。", "cite": ["Q1-2"], "calc": False, "silent": False}]}

        llm = FakeLLM(plan=json.dumps(plan, ensure_ascii=False), classify=classify_json(goal="reason", search_query="テスト"),
                      answerable=_aj("full"), qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False),
                      concept_terms='{"terms": []}', **{"*": "{}"})
        with mock.patch("v2.thinkcall.json_obj", side_effect=answers), mock.patch("v2.thinkcall.text", return_value=compose):
            resp, _ = T.handle_turn({}, {"text": Q, "prefs": {"inline_figures": False}}, deps(llm, Searcher()))
        return resp, seen

    def test_claim_is_not_under_the_verified_heading(self):
        resp, seen = self.run_turn(["A^(-1)B"])
        t = resp["text_md"]
        self.assertIn("**" + T.CLAIM_TITLE + "**", t)
        self.assertNotIn(QA.HEAD_CALC, t)                      # 確かめた欄は作らない
        self.assertIn("calc_student", [b["kind"] for b in resp["blocks"]])
        self.assertNotIn("calc", [b["kind"] for b in resp["blocks"]])
        self.assertIn(T.CLAIM_NOTE, "\n".join(seen.values()))  # 答えのモデルに断り書きが届く

    def test_sentence_pointing_at_the_claim_calc_is_kept(self):
        # 学生の式の計算しか無くても、それを指す文（「下の計算」）は消さない（Opus のレビュー：はい・いいえの文が消えた）
        resp, _ = self.run_turn(["A^(-1)B"], compose="下の計算のとおり値は合っていますが、XA = B の X は右から A⁻¹ を掛けて求めます。")
        self.assertIn("下の計算のとおり値は合っています", resp["text_md"])

    def test_correct_calc_stays_verified_and_claim_is_outside(self):
        resp, _ = self.run_turn(["B A^(-1)", "A^(-1)B"])
        t = resp["text_md"]
        verified = t.split(QA.HEAD_CALC, 1)[1].split(QA.HEAD_REF, 1)[0]
        self.assertIn("2 & -1", verified)                     # 正しい X = B A⁻¹ = [[2,-1],[2,0]] は確かめた欄に
        self.assertNotIn(T.CLAIM_TITLE, verified)
        self.assertLess(t.index(T.CLAIM_TITLE), t.index(QA.HEAD_CALC))


class AfterPointTests(unittest.TestCase):
    def calc(self, point):
        return {"tool": "transform", "args": {"sequence": [], "point": point, "points": None,
                                               "matrix": [[1, 0], [0, 1], [1, 1]], "preimage": None}}

    def test_wording_must_be_next_to_the_point(self):
        c = self.calc([2, 3, 5])
        self.assertTrue(PL.point_as_preimage(self.calc([2.0, 3.0, 5.0]), "A = [[1,0],[0,1],[1,1]] で (2,3,5) に移る点").get("point_as_preimage"))
        for q in ("A = [[1,0],[0,1],[1,1]] で点 (2,3,5) は何に移る？", "A = [[1,0],[0,1],[1,1]] で (2,3,5) はどこに移る？",
                  "A = [[1,0],[0,1],[1,1]] で (2,3,5) を移すと何になる？"):
            with self.subTest(q):
                self.assertIs(PL.point_as_preimage(c, q), c)
        for q in ("A = [[1,0],[0,1],[1,1]] で (2,3,5) に移る点は？", "A = [[1,0],[0,1],[1,1]] で移すと Q(2, 3, 5) になる点",
                  "A = [[1,0],[0,1],[1,1]] による像が (2,3,5) になる元の点", "A = [[1,0],[0,1],[1,1]] で $(2,3,5)$ に移る点",
                  "A = [[1,0],[0,1],[1,1]] で (2,3,5)^T に移る点", "A = [[1,0],[0,1],[1,1]] による像は (2,3,5) である。元の点は？",
                  # 行列入力の形・縦の pmatrix・\left( の座標、「元の点」（Opus の再レビュー：狭めすぎた）
                  "A = [[1,0],[0,1],[1,1]]、b = [[2],[3],[5]] とする。A で b に移る点", "A = [[1,0],[0,1],[1,1]] で \\begin{pmatrix}2\\\\3\\\\5\\end{pmatrix} に移る点",
                  "A = [[1,0],[0,1],[1,1]] で \\left(2,3,5\\right) に移る点", "A = [[1,0],[0,1],[1,1]] で (2,3,5) の元の点"):
            with self.subTest(q):
                self.assertTrue(PL.point_as_preimage(c, q).get("point_as_preimage"))

    def test_image_question_with_wording_apart_from_the_point(self):
        # 行き先を聞く言い回しが座標から離れていても移す点のまま（Opus の再々レビュー）
        c = self.calc([2, 3, 5])
        for q in ("A = [[1,0],[0,1],[1,1]] とする。点 (2,3,5) は A によってどこに移るか。A で移される点の集合も述べよ",
                  "A = [[1,0],[0,1],[1,1]]、x = (2,3,5) とする。x は A でどこに移る？元の点と比べて",
                  "A = [[1,0],[0,1],[1,1]]、b = [[2],[3],[5]] は A で何に移る？像が平面になるか",
                  "A = [[1,0],[0,1],[1,1]] による (2,3,5) の行き先は？"):
            with self.subTest(q):
                self.assertIs(PL.point_as_preimage(c, q), c)


if __name__ == "__main__":
    unittest.main()
