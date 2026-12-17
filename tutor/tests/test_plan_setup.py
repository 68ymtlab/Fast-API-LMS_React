"""根拠として残す 1 次変換の計算が、質問の設定（行う順・点の役割）どおりかの確かめ（plan.setup_check）。

実験用の 8 問の確認で、「f のあと g で移すと Q。AB の逆行列を Q に掛けたら … 合ってる？」に、g を先・f を後にした合成で
Q そのものを移した計算が、確かめた欄に「計算（説明の根拠）」として出た。はい・いいえ・説明の問いの根拠として残す計算は、
量の照合（plan_match）を通らないため。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import calc_tools as CTL  # noqa: E402
from v2 import plan as PL  # noqa: E402

A, B = [[1, 2], [1, 3]], [[2, 0], [1, 1]]
YESNO = [{"text": "AB の逆行列を Q に掛けた結果が P になるか", "kind": "yesno"}]
Q_TEXT = "f の行列 A、g の行列 B、P を f で移してから g で移すと Q(-2,-3)。AB の逆行列を Q に掛けたら P=(0,-1)。合ってる？"


class FakeJSON:
    def __init__(self, **out):
        self.out, self.calls, self.users = out, [], {}

    def json(self, name, system, user, **kw):
        self.calls.append(name)
        self.users[name] = user
        v = self.out.get(name, {})
        if isinstance(v, Exception):
            raise v
        return v(user) if callable(v) else v


def done(tool, **args):
    r = CTL.run({"tool": tool, "args": args})
    assert r.ok, (tool, args)
    return {"tool": tool, "args": args, "result": r}


def verdict(order="free", point="unknown", **kw):
    return {"q_first": "", "calc_first": "", "order": order, "q_point": "", "point": point, **kw}


class SupportTransformTests(unittest.TestCase):
    def verify(self, llm, d, asks=YESNO):
        return PL.verify(llm, Q_TEXT, {"asks": asks, "done": [d]})

    def test_reversed_order_is_not_shown(self):
        llm = FakeJSON(plan_setup=verdict("reversed", "after"))
        plan = self.verify(llm, done("transform", sequence=[], matrix=[B, A], preimage=[-2, -3]))
        self.assertEqual(plan["done"], [])
        self.assertEqual(plan["rejected"][0]["why"], "setup_differs_from_question")
        self.assertEqual(plan["setup"][0]["ok"], False)

    def test_calc_using_fewer_transforms_than_the_question_is_not_shown(self):
        # f のあと g の問いに、g の行列だけで逆算した計算（実験用の問いの確認で 1 回、確かめた欄に出た）
        llm = FakeJSON(plan_setup=verdict("free", "after", q_steps=2))
        plan = self.verify(llm, done("transform", sequence=[], matrix=B, preimage=[-2, -3]))
        self.assertEqual(plan["done"], [])
        self.assertEqual(plan["rejected"][0]["why"], "setup_differs_from_question")
        self.assertEqual(plan["setup"][0]["q_steps"], 2)

    def test_calc_with_all_the_transforms_or_unknown_count_is_kept(self):
        for d, kw in ((done("transform", sequence=[], matrix=[A, B], preimage=[-2, -3]), {"q_steps": 2}),
                      (done("transform", sequence=[], matrix=B, preimage=[-2, -3]), {"q_steps": 1}),
                      (done("transform", sequence=[], matrix=B, preimage=[-2, -3]), {"q_steps": "2"}),
                      (done("transform", sequence=[], matrix=B, preimage=[-2, -3]), {})):
            with self.subTest(kw):
                plan = self.verify(FakeJSON(plan_setup=verdict("same", "after", **kw)), d)
                self.assertEqual(len(plan["done"]), 1)

    def test_image_point_used_as_the_point_to_move_is_not_shown(self):
        llm = FakeJSON(plan_setup=verdict("free", "after"))
        plan = self.verify(llm, done("transform", sequence=[], matrix=A, point=[-2, -3]))
        self.assertEqual(plan["done"], [])

    def test_point_to_move_used_as_the_image_is_not_shown(self):
        llm = FakeJSON(plan_setup=verdict("free", "before"))
        plan = self.verify(llm, done("transform", sequence=[], matrix=A, preimage=[1, 1]))
        self.assertEqual(plan["done"], [])

    def test_same_order_and_right_role_is_kept(self):
        llm = FakeJSON(plan_setup=verdict("same", "after"))
        plan = self.verify(llm, done("transform", sequence=[], matrix=[A, B], preimage=[-2, -3]))
        self.assertEqual(len(plan["done"]), 1)
        self.assertFalse(plan["done"][0]["matched"])
        self.assertNotIn("rejected", plan)

    def test_point_not_in_the_question_is_kept(self):
        llm = FakeJSON(plan_setup=verdict("free", "unknown"))
        plan = self.verify(llm, done("transform", sequence=[], matrix=A, point=[1, 2]))
        self.assertEqual(len(plan["done"]), 1)

    def test_no_verdict_and_errors_fail_closed(self):
        for out in ({"_parse_error": "no_json"}, {"order": "maybe", "point": "after"}, RuntimeError("down")):
            llm = FakeJSON(plan_setup=out)
            plan = self.verify(llm, done("transform", sequence=[], matrix=[A, B], preimage=[-2, -3]))
            self.assertEqual(plan["done"], [], out)

    def test_order_is_not_asked_of_transforms_that_commute(self):
        # 原点のまわりの回転どうしは、どちらの順でも同じ行列。判定が「逆」と言っても落とさない
        llm = FakeJSON(plan_setup=verdict("reversed", "unknown"))
        plan = self.verify(llm, done("transform", sequence=["rot:45", "rot:30"]))
        self.assertEqual(len(plan["done"]), 1)
        self.assertTrue(PL._order_matters({"sequence": ["refl_x", "rot:90"]}))
        self.assertFalse(PL._order_matters({"sequence": ["rot:180", "refl_y"]}))

    def test_judge_sees_the_steps_in_order_but_not_how_the_point_was_used(self):
        llm = FakeJSON(plan_setup=verdict("same", "after"))
        self.verify(llm, done("transform", sequence=[], matrix=[A, B], preimage=[-2, -3]))
        user = llm.users["plan_setup"]
        self.assertLess(user.index(str(A)), user.index(str(B)))
        self.assertIn("点: [-2, -3]", user)
        self.assertNotIn("元の点", user)
        self.assertNotIn("の像", user)

    def test_named_steps_are_written_in_words(self):
        self.assertEqual(PL._setup_steps({"sequence": ["refl_x", "rot:90"]}),
                         ["x 軸に関して対称移動", "原点のまわりに 90° 回転"])


class ScopeTests(unittest.TestCase):
    def test_single_transform_without_a_point_is_not_judged(self):
        llm = FakeJSON()
        plan = PL.verify(llm, "q", {"asks": YESNO, "done": [done("transform", sequence=["rot:90"])]})
        self.assertEqual(len(plan["done"]), 1)
        self.assertEqual(llm.calls, [])

    def test_other_tools_are_not_judged(self):
        llm = FakeJSON()
        plan = PL.verify(llm, "q", {"asks": YESNO, "done": [done("matrix_expr", matrices={"A": A, "B": B}, expr="(BA)^(-1)")]})
        self.assertEqual(len(plan["done"]), 1)
        self.assertEqual(llm.calls, [])

    def test_transform_matched_to_a_compute_ask_is_not_judged_again(self):
        asks = [{"text": "元の点 P", "kind": "compute"}]
        llm = FakeJSON(plan_match={"checks": [{"asked": "P", "calc": 1, "computed": "P", "skipped": False, "same": True, "part": False}]})
        plan = PL.verify(llm, "q", {"asks": asks, "done": [done("transform", sequence=[], matrix=[A, B], preimage=[-2, -3])]})
        self.assertTrue(plan["done"][0]["matched"])
        self.assertEqual(llm.calls, ["plan_match"])

    def test_only_the_wrong_one_is_dropped(self):
        llm = FakeJSON(plan_setup=lambda user: verdict("reversed", "after") if user.index(str(B)) < user.index(str(A))
                       else verdict("same", "after"))
        plan = PL.verify(llm, Q_TEXT, {"asks": YESNO, "done": [
            done("matrix_expr", matrices={"A": A, "B": B}, expr="(BA)^(-1)"),
            done("transform", sequence=[], matrix=[B, A], point=[-2, -3]),
            done("transform", sequence=[], matrix=[A, B], preimage=[-2, -3])]})
        self.assertEqual([d["tool"] for d in plan["done"]], ["matrix_expr", "transform"])
        self.assertEqual(plan["done"][1]["args"]["matrix"], [A, B])
        self.assertEqual([s["calc"] for s in plan["setup"]], [2, 3])


if __name__ == "__main__":
    unittest.main()
