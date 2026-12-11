"""F2：書いたあとの確かめ（verify_claims）を強める変更のテスト。偽の LLM（ネットワーク不要）。
- 取り違えに絞った確かめ（focus）と複数の確かめの合わせ方、指摘そのものの確かめ（confirm）
- 書き直したあとの確かめに前の指摘を渡す
- 付けた計算の例について言い切った文を、例を指すだけの文にする（7 つ目の i074）
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import test_v2_turn as TT  # noqa: E402
from test_v2_verdict_verify import ThinkLLM  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2 import verify_claims as VC  # noqa: E402
from v2 import worked_example as WE  # noqa: E402
from v2.llm import LLM  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

NO_ERR = '{"errors": []}'


def _err(quote: str, why: str = "逆") -> str:
    return json.dumps({"errors": [{"quote": quote, "why": why}]}, ensure_ascii=False)


def _user(call) -> str:
    return call["kwargs"]["messages"][1]["content"]


class NeutralizeExampleTests(unittest.TestCase):
    def test_claim_about_example_becomes_pointer(self):
        text = ("積の順は入れ替えられません。\n\n下の計算の例で、$AB$ と $BA$ が実際に異なる値になることを確かめられます。"
                "ほかの行列でも同じです。")
        out, changed = WE.neutralize_example_claims(text)
        self.assertEqual(len(changed), 1)
        self.assertNotIn("異なる値", out)
        self.assertIn(WE.EXAMPLE_POINTER, out)
        self.assertIn("ほかの行列でも同じです。", out)  # 同じ行のほかの文は残る

    def test_pointer_only_and_parenthetical_kept(self):
        for s in ["下の計算の例で、具体的な行列で確かめてみてください。",
                  "教科書の例で $A$ の 1 行と $B$ の 1 列から成分を作る手順と同じです（下の計算の例も参照）。",
                  "**下の計算の例のとおり**", "固有値は $2$ になることが分かります。"]:
            out, changed = WE.neutralize_example_claims(s)
            self.assertEqual((out, changed), (s, []), s)

    def test_follow_up_claim_removed(self):
        # F2 のライブの確かめ（f2_dev の i074）：例を指す文のあとの文で、例が示すことを言い切った
        text = "具体的な数での計算は、下の計算の例で確かめられます。$BA + CA$ と $AB + AC$ が異なることが確認できます。"
        out, changed = WE.neutralize_example_claims(text)
        self.assertEqual(out, "具体的な数での計算は、下の計算の例で確かめられます。")
        self.assertEqual(len(changed), 1)
        keep = "下の計算の例で、具体的な行列で確かめてみてください。積の順は入れ替えられません。"
        self.assertEqual(WE.neutralize_example_claims(keep), (keep, []))

    def test_pointer_not_repeated(self):
        text = "下の例で $|a|$ と $|-a|$ が等しいことが分かります。下の計算の例のように $AB$ が一致します。"
        out, changed = WE.neutralize_example_claims(text)
        self.assertEqual(len(changed), 2)
        self.assertEqual(out.count(WE.EXAMPLE_POINTER), 1)


class MergeConfirmTests(unittest.TestCase):
    def test_merge(self):
        a = [{"quote": "各行の成分の和が一致するため", "why": "列"}]
        b = [{"quote": "行の成分の和が一致するため", "why": "列の和"}, {"quote": "別の主張です", "why": "x"}]
        self.assertEqual([f["quote"] for f in VC.merge(a, b)], ["各行の成分の和が一致するため", "別の主張です"])
        self.assertIsNone(VC.merge(None, None))
        self.assertEqual(VC.merge(None, []), [])

    def test_confirm_drops_rejected_flags(self):
        flags = [{"quote": "j がベクトルの番号", "why": "逆"}, {"quote": "符号を反転させる", "why": "入れ替えが抜けている"}]
        client = ThinkLLM(verify_confirm=json.dumps({"checks": [{"n": 1, "error": False, "why": "抜粋と合う"},
                                                                {"n": 2, "error": True, "why": "抜け"}]}, ensure_ascii=False))
        kept = VC.confirm(LLM(client, "fake"), "q", "ctx", "", "下書き", flags)
        self.assertEqual([f["quote"] for f in kept], ["符号を反転させる"])
        self.assertIn("j がベクトルの番号", _user(client.calls[0]))
        # 読めなければ None（呼ぶ側は指摘をそのまま使う）
        self.assertIsNone(VC.confirm(LLM(ThinkLLM(verify_confirm="わかりません"), "fake"), "q", "", "", "t", flags))
        self.assertEqual(VC.confirm(LLM(ThinkLLM(), "fake"), "q", "", "", "t", []), [])

    def test_check_all_runs_passes_and_merges(self):
        client = ThinkLLM(verify_claims=_err("どんな行列でも対角化できます"), verify_focus=_err("各行の和が等しいから"))
        env = {"TUTOR_VERIFY_PASSES": "base,focus", "TUTOR_VERIFY_CONFIRM": "0"}
        with mock.patch.dict(os.environ, env):
            flags, info = VC.check_all(LLM(client, "fake"), "q", "ctx", "", "下書き")
        self.assertEqual(sorted(f["quote"] for f in flags), ["どんな行列でも対角化できます", "各行の和が等しいから"])
        self.assertEqual(sorted(c["task"] for c in client.calls), ["verify_claims", "verify_focus"])
        self.assertEqual(info["passes"], ["base", "focus"])
        self.assertIn("取り違え", client.calls[[c["task"] for c in client.calls].index("verify_focus")]["kwargs"]["messages"][0]["content"])

    def test_check_all_confirm_and_one_pass_failing(self):
        client = ThinkLLM(verify_claims=_err("どんな行列でも対角化できます"), verify_focus="まとまりませんでした",
                          verify_confirm='{"checks": [{"n": 1, "error": false, "why": "正しい"}]}')
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_PASSES": "base,focus", "TUTOR_VERIFY_CONFIRM": "1"}):
            flags, info = VC.check_all(LLM(client, "fake"), "q", "ctx", "", "下書き")
        self.assertEqual(flags, [])
        self.assertEqual(len(info["rejected"]), 1)
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_PASSES": "base,focus"}):
            flags, _ = VC.check_all(LLM(ThinkLLM(verify_claims="?", verify_focus="?"), "fake"), "q", "", "", "t")
        self.assertIsNone(flags)  # どれも読めない：確かめられなかった

    def test_default_is_two_independent_base_passes(self):
        client = ThinkLLM(verify_claims=[_err("どんな行列でも対角化できます"), NO_ERR])
        env = {k: v for k, v in os.environ.items() if k not in ("TUTOR_VERIFY_PASSES", "TUTOR_VERIFY_CONFIRM")}
        with mock.patch.dict(os.environ, env, clear=True):
            flags, info = VC.check_all(LLM(client, "fake"), "q", "ctx", "", "下書き")
        self.assertEqual(info["passes"], ["base", "base"])
        self.assertEqual([c["task"] for c in client.calls], ["verify_claims", "verify_claims"])
        self.assertEqual([f["quote"] for f in flags], ["どんな行列でも対角化できます"])  # 片方だけの指摘も使う

    def test_passes_setting(self):
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_PASSES": "base, focus ,bogus"}):
            self.assertEqual(VC.passes(), ["base", "focus"])
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_PASSES": "bogus"}):
            self.assertEqual(VC.passes(), ["base"])
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_PASSES": "base,base"}):
            self.assertEqual(VC.passes(), ["base", "base"])

    def test_prior_flags_in_user_text(self):
        prior = [{"quote": "符号を反転させる", "why": "a と d の入れ替えが抜けている"}]
        u = VC.user_text("q", "ctx", "", "下書き", prior)
        self.assertIn("前の下書きへの指摘", u)
        self.assertIn("a と d の入れ替えが抜けている", u)
        self.assertNotIn("前の下書きへの指摘", VC.user_text("q", "ctx", "", "下書き"))


YESNO_Q = "P⁻¹AP=D なら Aⁿ=P⁻¹DⁿP だよね？"
RIGHT = "いいえ、正しくは $A^n = PD^nP^{-1}$ です。どんな行列でも対角化できます。"
FIXED = "いいえ、正しくは $A^n = PD^nP^{-1}$ です。対角化できる行列のときに使えます。"


@mock.patch.dict(os.environ, {"TUTOR_VERDICT": "0", "TUTOR_VERIFY": "1", "TUTOR_PLAN": "0", "TUTOR_CONTRAST": "0",
                              "TUTOR_VERIFY_PASSES": "base", "TUTOR_VERIFY_CONFIRM": "0"})
class TurnVerifyTests(unittest.TestCase):
    def test_second_check_gets_prior_flags(self):
        flag = _err("どんな行列でも対角化できます", "対角化できない行列もある")
        client = ThinkLLM(classify=TT.classify_json(goal="reason", search_query="対角化 累乗"),
                          answer_reason=[RIGHT, FIXED], verify_claims=[flag, NO_ERR])
        resp, _ = handle_turn({}, {"text": YESNO_Q, "prefs": TT.NOFIG}, TT.deps(client, TT.FakeSearcher(split=False)))
        calls = [c for c in client.calls if c["task"] == "verify_claims"]
        self.assertEqual(len(calls), 2)
        self.assertNotIn("前の下書きへの指摘", _user(calls[0]))
        self.assertIn("前の下書きへの指摘", _user(calls[1]))
        self.assertIn("対角化できない行列もある", _user(calls[1]))
        self.assertIn("対角化できる行列のときに使えます", resp["text_md"])
        d = resp["debug"]["verify_claims"]
        self.assertEqual((d["passes"], d["confirm"], d["second"]), (["base"], False, []))

    def test_confirm_rejects_wrong_flag_and_keeps_text(self):
        # 正しい文を確かめが誤って挙げた（i182 の形）：指摘の確かめで退けられれば、書き直さない
        client = ThinkLLM(classify=TT.classify_json(goal="reason", search_query="対角化 累乗"), answer_reason=[FIXED],
                          verify_claims=_err("対角化できる行列のときに使えます", "逆"),
                          verify_confirm='{"checks": [{"n": 1, "error": false, "why": "正しい"}]}')
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_CONFIRM": "1"}):
            resp, _ = handle_turn({}, {"text": YESNO_Q, "prefs": TT.NOFIG}, TT.deps(client, TT.FakeSearcher(split=False)))
        self.assertEqual(client.tasks().count("answer_reason"), 1)
        self.assertEqual(resp["debug"]["verify_claims"]["first"], [])
        self.assertIn("対角化できる行列のときに使えます", resp["text_md"])


PLAN_RANK = json.dumps({"use_example": True, "operation": "rank", "matrices": {"A": [["1", "2", "3"], ["2", "4", "6"], ["1", "1", "1"]]},
                        "vectors": {}, "params": {}, "reason": "ランクが行数より小さい例"}, ensure_ascii=False)
NONE = json.dumps({"verdict": "none", "support": [], "missing": ""})


@mock.patch.dict(os.environ, {"TUTOR_VERIFY": "1", "TUTOR_VERIFY_PASSES": "base", "TUTOR_VERIFY_CONFIRM": "0",
                              "TUTOR_PLAN": "0", "TUTOR_CONTRAST": "0", "TUTOR_VERDICT": "0"})
class AttachedExampleTests(unittest.TestCase):
    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})
        units.set_data([])

    def tearDown(self):
        cite.set_index(None)
        units.set_data(None)

    def test_example_given_to_verify_and_claim_neutralized(self):
        seen = []

        def verify(kwargs):
            seen.append(kwargs["messages"][1]["content"])
            return NO_ERR

        body = "ランクは階段形の 0 でない行の数です。\n\n下の計算の例で、ランクが行の数より小さくなることが分かります。"
        client = ThinkLLM(classify=TT.classify_json(goal="procedure", topic="ランク", search_query="ランク 求め方"),
                          answerable=NONE, example_plan=PLAN_RANK, answer_procedure=body, verify_claims=verify)
        resp, _ = handle_turn({}, {"text": "行列のランクの求め方を教えて"}, TT.deps(client, TT.FakeSearcher(split=False)))
        self.assertTrue(seen)
        self.assertIn("**計算の例**", seen[0])  # 確かめは、あとで付く例の実際の数を見ている
        text = resp["text_md"]
        self.assertIn("**計算の例**", text)
        self.assertNotIn("行の数より小さくなることが分かります", text)
        self.assertIn(WE.EXAMPLE_POINTER, text)
        self.assertTrue(resp["debug"]["worked_example"]["neutralized"])


if __name__ == "__main__":
    unittest.main()
