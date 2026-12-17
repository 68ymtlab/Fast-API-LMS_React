"""E2：「〜だよね？」の判定（verdict・claim_test）と、書いたあとの考えさせる確かめ（verify_claims）のテスト。偽の LLM（ネットワーク不要）。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import test_v2_turn as TT  # noqa: E402
from v2 import claim_test as CT  # noqa: E402
from v2 import thinkcall as TC  # noqa: E402
from v2 import verdict as V  # noqa: E402
from v2 import verify_claims as VC  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

DET_SIGN = {"setup": ["A = rand(3)"], "given": [],
            "check": "A[1,1]*cof(A,1,1) - A[1,2]*cof(A,1,2) + A[1,3]*cof(A,1,3) == det(A)"}
POWER_WRONG = {"setup": ["P = rand_inv(2)", "D = rand_diag(2)", "A = P*D*inv(P)"], "given": ["inv(P)*A*P == D"],
               "check": "A**n == inv(P)*D**n*P"}


class ClaimTestTests(unittest.TestCase):
    def test_identities(self):
        specs = [
            DET_SIGN,                                                            # 余因子にさらに − を付ける：誤り
            {**DET_SIGN, "check": DET_SIGN["check"].replace(" - A[1,2]", " + A[1,2]")},  # すべて + ：正しい
            POWER_WRONG,                                                         # Aⁿ = P⁻¹DⁿP：誤り
            {**POWER_WRONG, "check": "A**n == P*D**n*inv(P)"},                   # Aⁿ = PDⁿP⁻¹：正しい
            {"setup": ["A = rand(2,3)", "B = rand(3,2)"], "check": "T(A*B) == T(A)*T(B)"},
            {"setup": ["A = rand(2,3)", "B = rand(3,2)"], "check": "T(A*B) == T(B)*T(A)"},
            {"check": "rot(theta)*rot(phi) == rot(theta+phi)"},
            {"setup": ["A = rand(2)", "B = rand(2)"], "check": "det(A+B) == det(A)+det(B)"},
        ]
        got = [r["result"] for r in CT.test_claims(specs, "")]
        self.assertEqual(got, [False, True, False, True, False, True, True, False])

    def test_concrete_numbers_must_be_in_question(self):
        q = "A=[[1,2],[3,0]] の A² って、各成分を2乗して [[1,4],[9,0]] でいいよね？"
        ok = {"setup": ["A = [[1,2],[3,0]]"], "check": "A**2 == [[1,4],[9,0]]"}
        made_up = {"setup": ["A = [[1,2],[3,0]]"], "check": "A**2 == [[7,2],[3,6]]"}  # モデルが計算した数
        r = CT.test_claims([ok, made_up], q)
        self.assertIs(r[0]["result"], False)
        self.assertIsNone(r[1]["result"])
        self.assertIn("numbers not in question", r[1]["why"])

    def test_rejects_unsafe_or_unknown(self):
        bad = [{"check": "__import__('os').system('ls')"}, {"setup": ["A = rand(3)"], "check": "A.det() == 0"},
               {"setup": ["A = rand(9)"], "check": "det(A) == det(T(A))"}, {"check": ""}, None]
        for r in CT.test_claims(bad, ""):
            self.assertIsNone(r["result"])

    def test_given_filters_bad_construction(self):
        # 前提から作った行列が前提を満たさない（作り方の誤り）：確かめられない（コードの判定を使わない）
        spec = {"setup": ["P = rand_inv(2)", "D = rand_diag(2)", "A = inv(P)*D*P"], "given": ["inv(P)*A*P == D"],
                "check": "A**n == P*D**n*inv(P)"}
        self.assertIsNone(CT.test_claims([spec], "")[0]["result"])


def _think_chunks(reasoning: str, content: str):
    for part in (reasoning[i:i + 7] for i in range(0, len(reasoning), 7)):
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=None, reasoning_content=part))])
    for part in (content[i:i + 9] for i in range(0, len(content), 9)):
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))])


class ThinkLLM(TT.FakeLLM):
    """考えさせる呼び出しも受ける偽の LLM。考えさせる呼び出しは思考を reasoning_content で返す（Flash-Next のサーバーと同じ）。"""

    def _create(self, **kwargs):
        task = TT._task(kwargs)
        ck = kwargs["extra_body"]["chat_template_kwargs"]
        if not ck.get("enable_thinking"):
            return super()._create(**kwargs)
        self.calls.append({"task": task, "kwargs": kwargs, "effort": ck.get("reasoning_effort")})
        h = self.handlers.get(task)
        if h is None:
            raise AssertionError(f"unexpected thinking task: {task}")
        out = h.pop(0) if isinstance(h, list) and len(h) > 1 else (h[0] if isinstance(h, list) else h)
        if callable(out):
            out = out(kwargs)
        return _think_chunks("考えています……", out)


class ThinkCallTests(unittest.TestCase):
    def test_effort_per_call_and_reasoning_dropped(self):
        llm_client = ThinkLLM(verify_claims='{"errors": []}')
        from v2.llm import LLM

        llm = LLM(llm_client, "fake")
        out = TC.text(llm, "verify_claims", "sys", "user", effort="xhigh")
        self.assertEqual(out, '{"errors": []}')
        self.assertEqual(llm_client.calls[0]["effort"], "xhigh")
        self.assertTrue(llm.calls[0]["thinking"])


class VerdictTests(unittest.TestCase):
    def test_looks_like(self):
        for q in ["1行目で展開するとき、真ん中はマイナスをつけて足すんだよね？", "P⁻¹AP=D なら Aⁿ=P⁻¹DⁿP だよね？",
                  "|A|=0 の行列って「正則じゃない」ってことでいいの？", "正則行列と可逆行列って同じもの？"]:
            self.assertTrue(V.looks_like(q), q)
        self.assertFalse(V.looks_like("固有値の求め方を教えて"))
        self.assertTrue(V.looks_like("固有値の求め方を教えて", {"asks": [{"text": "x", "kind": "yesno"}]}))

    def _llm(self, model_verdict: str, test=None):
        ext = {"claims": [{"claim": "Aⁿ = P⁻¹DⁿP", "lead": True, "test": test or {"setup": [], "given": [], "check": ""}}]}
        client = ThinkLLM(verdict_extract=json.dumps(ext, ensure_ascii=False),
                          verdict_judge=json.dumps({"verdicts": [{"verdict": model_verdict, "reason": "テスト"}]}))
        from v2.llm import LLM

        return LLM(client, "fake")

    @mock.patch.dict(os.environ, {"TUTOR_VERDICT_CODE": "override"})
    def test_code_verdict_overrides_model(self):
        llm = self._llm("true", POWER_WRONG)
        claims = V.extract(llm, "P⁻¹AP=D なら Aⁿ=P⁻¹DⁿP だよね？")
        rows = V.decide(llm, "P⁻¹AP=D なら Aⁿ=P⁻¹DⁿP だよね？", claims)
        self.assertEqual(rows[0]["verdict"], "false")
        self.assertEqual(rows[0]["by"], "code")
        self.assertEqual(rows[0]["model_verdict"], "true")
        self.assertIn("成り立たない", rows[0]["reason"])  # モデルの逆の理由は渡さない
        self.assertIn("「いいえ」", V.prompt_block(rows))

    def test_default_prefers_model_and_code_is_fallback(self):
        llm = self._llm("false", POWER_WRONG)
        rows = V.decide(llm, "q", V.extract(llm, "q"))
        # モデルも「いいえ」でコードが反例を見つけた：反例を画面に出すためにコードの判定にする（LMS の確認の det(A+B)）
        self.assertEqual((rows[0]["verdict"], rows[0]["by"]), ("false", "code"))
        self.assertIs(rows[0]["code"]["result"], False)  # コードの結果は記録に残す
        llm = self._llm("true", POWER_WRONG)  # モデルが「はい」なら、既定ではモデルの判定のまま
        rows = V.decide(llm, "q", V.extract(llm, "q"))
        self.assertEqual((rows[0]["verdict"], rows[0]["by"]), ("true", "model"))
        llm = self._llm("bogus", POWER_WRONG)  # モデルの判定が読めない：コードの判定を使う
        rows = V.decide(llm, "q", V.extract(llm, "q"))
        self.assertEqual((rows[0]["verdict"], rows[0]["by"]), ("false", "code"))

    def test_model_verdict_when_untestable(self):
        llm = self._llm("false")
        rows = V.decide(llm, "q", V.extract(llm, "q"))
        self.assertEqual((rows[0]["verdict"], rows[0]["by"]), ("false", "model"))
        # 判定の呼び出しには学生の質問を渡さない（中立の主張だけ）
        judge_user = [c for c in llm.client.calls if c["task"] == "verdict_judge"][0]["kwargs"]["messages"][1]["content"]
        self.assertNotIn("だよね", judge_user)

    def test_stance_and_contradiction(self):
        rows = [{"claim": "c", "lead": True, "verdict": "false", "reason": "r"}]
        self.assertTrue(V.contradicts("はい、成り立ちます。理由は…", rows))
        self.assertFalse(V.contradicts("いいえ、成り立ちません。", rows))
        self.assertFalse(V.contradicts("**ポイント**\n\n考え方を説明します。", rows))
        self.assertTrue(V.force_first("はい、成り立ちます。本文。", rows).startswith("いいえ"))
        self.assertFalse(V.contradicts("はい。", [{"claim": "c", "lead": False, "verdict": "false"}]))
        # 「〜は変わる？」のような問い：はい・いいえと主張の真偽の対応が決まらないので確かめない
        self.assertFalse(V.contradicts("いいえ、変わりません。", [{"claim": "変わらない", "lead": True, "verdict": "true",
                                                              "assertive": False}]))
        # 前提は正しいが結論は誤り（h040 の形）：「はい」で始めさせない・確かめない
        mixed = [{"claim": "AB は E", "lead": True, "verdict": "true", "assertive": True},
                 {"claim": "B は A の逆行列", "lead": False, "verdict": "false", "assertive": True}]
        self.assertFalse(V.contradicts("はい、AB は E です。", mixed))
        self.assertIn("言い分ける", V.prompt_block(mixed))
        self.assertNotIn("最初の文は 「はい」", V.prompt_block(mixed))
        self.assertTrue(V.assertive("真ん中はマイナスをつけて足すんだよね？"))
        self.assertFalse(V.assertive("P⁻¹AP は変わる？"))


class GroundDefaultTests(unittest.TestCase):
    def test_ground_runs_only_without_verify(self):
        from v2 import ground as GR

        with mock.patch.dict(os.environ, {"TUTOR_VERIFY": "1", "TUTOR_GROUND_CHECK": ""}):
            self.assertFalse(GR.enabled())
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY": "0", "TUTOR_GROUND_CHECK": ""}):
            self.assertTrue(GR.enabled())
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY": "1", "TUTOR_GROUND_CHECK": "1"}):
            self.assertTrue(GR.enabled())


class VerifyClaimsTests(unittest.TestCase):
    def test_check_and_remove(self):
        client = ThinkLLM(verify_claims=json.dumps({"errors": [{"quote": "Aⁿ は P⁻¹DⁿP で計算できます", "why": "逆"}]},
                                                   ensure_ascii=False))
        from v2.llm import LLM

        llm = LLM(client, "fake")
        with mock.patch.dict(os.environ, {"TUTOR_VERIFY_EFFORT": "medium"}):
            flags = VC.check(llm, "q", "ctx", "", "本文")
        self.assertEqual(client.calls[0]["effort"], "medium")
        text = "対角化を使います。Aⁿ は P⁻¹DⁿP で計算できます。\n\n**よくある誤解**\n\nAⁿ は P⁻¹DⁿP で計算できます。"
        out, removed = VC.remove_flagged(text, flags)
        self.assertEqual(len(removed), 1)
        self.assertIn("対角化を使います。", out)
        self.assertIn("**よくある誤解**", out)  # 1 つ目の文だけ消える（同じ文が 2 つあれば最初の 1 つ）
        self.assertIn("回答全体を書き直す", VC.fix_instruction(flags))

    def test_parse_broken_json_and_latex(self):
        # 測定で実際にあった形：閉じ括弧が 1 つ多い、引用に LaTeX の \\ がそのまま入る
        raw = ('```json\n{"errors": [{"quote": "交点は固定されている", "why": "直線は動かない"}, '
               '{"quote": "$\\frac{1}{2}\\lambda$ が固有値", "why": "逆"}}]}\n```')
        flags = VC.parse(raw)
        self.assertEqual([f["quote"] for f in flags], ["交点は固定されている", "$\\frac{1}{2}\\lambda$ が固有値"])
        self.assertEqual(VC.parse('{"errors": []}'), [])
        self.assertIsNone(VC.parse("まとまりませんでした"))
        self.assertEqual(TC.items('{"verdicts": [{"verdict": "false", "reason": "r"}}]}', "verdict"),
                         [{"verdict": "false", "reason": "r"}])

    def test_unreadable_is_none(self):
        from v2.llm import LLM

        self.assertIsNone(VC.check(LLM(ThinkLLM(verify_claims="考えがまとまりませんでした"), "fake"), "q", "", "", "t"))

    def test_heading_left_alone_is_dropped(self):
        text = "前の段落です。\n\n**よくある誤解**\n\n誤った文です。\n\n**まとめ**\n\n最後です。"
        out, removed = VC.remove_flagged(text, [{"quote": "誤った文です", "why": "x"}])
        self.assertEqual(removed, ["誤った文です。"])
        self.assertNotIn("よくある誤解", out)
        self.assertIn("**まとめ**", out)


YESNO_Q = "P⁻¹AP=D なら Aⁿ=P⁻¹DⁿP だよね？"
WRONG_DRAFT = "はい、$A^n = P^{-1}D^nP$ で計算できます。対角行列の累乗は成分の累乗です。"
RIGHT_DRAFT = "いいえ、正しくは $A^n = PD^nP^{-1}$ です。$A = PDP^{-1}$ を n 回かけると間の $P^{-1}P$ が消えるからです。"


@mock.patch.dict(os.environ, {"TUTOR_VERDICT": "1", "TUTOR_VERIFY": "1", "TUTOR_VERDICT_CODE": "override", "TUTOR_PLAN": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_VERIFY_PASSES": "base"})  # 呼び出しの数を数えるので確かめは 1 回
class TurnIntegrationTests(unittest.TestCase):
    def _llm(self, answers, verify):
        ext = {"claims": [{"claim": "P⁻¹AP = D のとき Aⁿ = P⁻¹DⁿP", "lead": True, "test": POWER_WRONG}]}
        return ThinkLLM(classify=TT.classify_json(goal="reason", search_query="対角化 累乗"),
                        verdict_extract=json.dumps(ext, ensure_ascii=False),
                        verdict_judge=json.dumps({"verdicts": [{"verdict": "true", "reason": "モデルは誤って正しいとした"}]},
                                                 ensure_ascii=False),
                        answer_reason=answers, verify_claims=verify)

    def test_contradicting_draft_is_rewritten_with_code_verdict(self):
        llm = self._llm([WRONG_DRAFT, RIGHT_DRAFT], '{"errors": []}')
        resp, _ = handle_turn({}, {"text": YESNO_Q, "prefs": TT.NOFIG}, TT.deps(llm, TT.FakeSearcher(split=False)))
        self.assertTrue(resp["text_md"].startswith("いいえ"), resp["text_md"])
        d = resp["debug"]
        self.assertEqual(d["verdict"][0]["verdict"], "false")
        self.assertEqual(d["verdict"][0]["by"], "code")
        first_user = [c for c in llm.calls if c["task"] == "answer_reason"][0]["kwargs"]["messages"][1]["content"]
        self.assertIn("「いいえ」", first_user)  # 書く前に判定を渡している
        self.assertEqual(llm.tasks().count("answer_reason"), 2)
        self.assertTrue(d["verdict_check"])
        self.assertEqual(d["verify_claims"]["first"], [])

    def test_still_contradicting_gets_fixed_first_sentence(self):
        llm = self._llm([WRONG_DRAFT], '{"errors": []}')
        resp, _ = handle_turn({}, {"text": YESNO_Q, "prefs": TT.NOFIG}, TT.deps(llm, TT.FakeSearcher(split=False)))
        self.assertTrue(resp["text_md"].startswith("いいえ、その考えは正しくありません。"), resp["text_md"])

    def test_verify_flags_rewrite_whole_answer_then_remove(self):
        bad = "いいえ、正しくは $A^n = PD^nP^{-1}$ です。どんな行列でも対角化できます。"
        flag = json.dumps({"errors": [{"quote": "どんな行列でも対角化できます", "why": "対角化できない行列もある"}]},
                          ensure_ascii=False)
        llm = self._llm([bad, bad], [flag, flag])
        resp, _ = handle_turn({}, {"text": YESNO_Q, "prefs": TT.NOFIG}, TT.deps(llm, TT.FakeSearcher(split=False)))
        tasks = llm.tasks()
        self.assertEqual(tasks.count("verify_claims"), 2)
        self.assertEqual(tasks.count("answer_reason"), 2)
        second_user = [c for c in llm.calls if c["task"] == "answer_reason"][1]["kwargs"]["messages"][1]["content"]
        self.assertIn("回答全体を書き直す", second_user)
        self.assertIn("対角化できない行列もある", second_user)
        self.assertNotIn("どんな行列でも", resp["text_md"])
        self.assertTrue(resp["debug"]["verify_claims"]["removed"])
        self.assertIn("省いています", resp["notice"])

    def test_switches_off_make_no_extra_calls(self):
        llm = self._llm([WRONG_DRAFT], '{"errors": []}')
        with mock.patch.dict(os.environ, {"TUTOR_VERDICT": "0", "TUTOR_VERIFY": "0"}):
            resp, _ = handle_turn({}, {"text": YESNO_Q, "prefs": TT.NOFIG}, TT.deps(llm, TT.FakeSearcher(split=False)))
        self.assertNotIn("verdict_extract", llm.tasks())
        self.assertNotIn("verify_claims", llm.tasks())
        self.assertTrue(resp["text_md"].startswith("はい"))


class TurnSmallFixTests(unittest.TestCase):
    """E1 から頼まれた turn.py の 2 つの直し。"""

    def test_one_calc_can_answer_two_compute_asks(self):
        from v2 import turn as T

        tool = SimpleNamespace(answer="λ = 1 ± i", echo="", steps=[], text=lambda: "**答え**：λ = 1 ± i（極形式も）")
        plan = {"asks": [{"text": "固有値", "kind": "compute"}, {"text": "その極形式", "kind": "compute"}],
                "done": [{"tool": "eigen_polar", "args": {}, "result": tool}]}
        ctx = T.Ctx(T.new_state(), T.Deps(llm_client=object(), model="fake"))
        with mock.patch.object(T.PL, "uncovered", return_value=[]):
            resp = T._from_plan(ctx, "q", plan)
        self.assertIsNotNone(resp)  # 前は計算の問い 2 つ・計算 1 つで前の経路に落ちていた
        self.assertIn("極形式", resp["text_md"])
        with mock.patch.object(T.PL, "uncovered", return_value=[1]):
            self.assertIsNone(T._from_plan(ctx, "q", plan))

    @mock.patch.dict(os.environ, {"TUTOR_VERDICT": "0", "TUTOR_VERIFY": "0", "TUTOR_PLAN": "0", "TUTOR_CONTRAST": "0"})
    def test_writer_reads_left_transpose_as_transpose_of_next(self):
        llm = ThinkLLM(classify=TT.classify_json(goal="reason", search_query="転置 積"), answer_reason=TT.SHORT_ANSWER)
        handle_turn({}, {"text": "A ᵗA ってなんで対称行列になるの？", "prefs": TT.NOFIG}, TT.deps(llm, TT.FakeSearcher(split=False)))
        user = [c for c in llm.calls if c["task"] == "answer_reason"][0]["kwargs"]["messages"][1]["content"]
        self.assertIn("A Aᵀ", user)
        self.assertNotIn("ᵗA", user)


if __name__ == "__main__":
    unittest.main()
