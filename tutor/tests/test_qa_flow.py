"""小問に分けて教科書だけで答え、その答えから説明を組み立てる流れ（TUTOR_FLOW=qa）のテスト。偽の LLM・作り物の塊（教科書の文ではない）。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")

from test_v2_turn import FakeLLM, classify_json, deps  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2 import qa_flow as QA  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

U = [
    {"uid": "Q1", "kind": "定理", "chapter": "第9章", "section": "9.1　テストの節", "subsection": "小見出し",
     "text": "**定理9.1**　一つ目の文 AAA．二つ目の文 BBB．\n\n三つ目の文 CCC．"},
    {"uid": "Q2", "kind": "説明", "chapter": "第9章", "section": "9.2　別の節", "subsection": "", "text": "別の塊の文 DDD．"},
]


class Searcher:
    def __init__(self, score=0.9):
        self.score = score

    def search(self, query, top_k=5, **kw):
        return {"results": [units.result("Q1", self.score), units.result("Q2", self.score - 0.1)], "context": ""}


def _aj(v):
    return json.dumps({"verdict": v, "support": [1] if v != "none" else [], "missing": "" if v == "full" else "何か"},
                      ensure_ascii=False)


ANSWERS = {"answers": [{"id": "Q1", "answer": "二つ目の文のとおり BBB です（条件：AAA のとき）。", "cite": ["Q1-2", "Q9-9"], "calc": False,
                        "silent": False},
                       {"id": "Q2", "answer": "教科書には書かれていない", "cite": [], "silent": True}]}


class UnitTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_sentences_and_answers_and_reference(self):
        R = [units.result("Q1", 0.9), units.result("Q2", 0.8)]
        sents = QA.sentences(R)
        self.assertEqual([s[0] for s in sents], ["Q1-1", "Q1-2", "Q1-3", "Q2-1"])
        subs = [{"ask": 1, "q": "小問1"}, {"ask": 1, "q": "小問2"}]
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS) as m:
            ans = QA.answer_subs(object(), "q", subs, sents, "計算の結果")
        self.assertEqual(m.call_args.kwargs["effort"], "medium")
        self.assertEqual(ans[0]["cite"], ["Q1-2"])  # 無い番号は捨てる
        self.assertTrue(ans[1]["silent"])
        self.assertEqual(ans[1]["answer"], QA.SILENT)
        md, blocks = QA.reference_md(ans, sents)
        self.assertIn("二つ目の文 BBB", md)
        self.assertNotIn("一つ目の文", md)  # 使った文だけ
        self.assertNotIn("DDD", md)
        self.assertEqual(blocks[0]["uid"], "Q1")


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "0", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0"})
class FlowTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def _llm(self, verdict="full"):
        return FakeLLM(classify=classify_json(goal="reason", search_query="テスト"), answerable=_aj(verdict),
                       qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}, {"ask": 1, "q": "小問2"}]}, ensure_ascii=False),
                       concept_terms='{"terms": []}')

    def test_full_flow_layout_and_partial_event(self):
        events = []
        compose_in = {}

        def compose(llm, task, system, user, **kw):
            compose_in["user"] = user
            return "BBB です。ここから先は教科書には書かれていません。"

        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), mock.patch("v2.thinkcall.text", side_effect=compose):
            llm = self._llm()
            resp, st = handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？"}, deps(llm, Searcher()), on_progress=events.append)
        self.assertEqual(resp["flow"], "qa")
        self.assertNotIn("answer_reason", llm.tasks())  # 自由に説明を書く呼び出しはしない
        t = resp["text_md"]
        self.assertTrue(t.startswith("BBB です。"))
        self.assertLess(t.index("BBB です。"), t.index(QA.HEAD_REF))
        self.assertIn("二つ目の文 BBB", t.split(QA.HEAD_REF)[1])
        self.assertNotIn("一つ目の文", t)
        # 組み立てには小問の答えと、拠った文とその前後の文（同じ塊）だけを渡す。拠っていない塊の文は渡さない
        self.assertIn("小問の答え", compose_in["user"])
        self.assertIn("三つ目の文 CCC", compose_in["user"])  # 拠った文（Q1-2）の次の文：但し書きがいっしょに届く
        self.assertNotIn("DDD", compose_in["user"])
        self.assertEqual(resp["tier"], "textbook")
        self.assertEqual([b["kind"] for b in resp["blocks"]], ["explanation", "reference"])
        self.assertTrue(any(e.get("type") == "partial" and QA.HEAD_REF in e["text_md"] for e in events))
        # 教科書に無い小問があり、了承が未定：聞く。見つからなかったことはコードの定型の文で知らせ、モデルの文からは消す
        self.assertEqual([o["id"] for o in resp["options"]], ["outside_yes", "outside_no"])
        self.assertIn(QA.missing_line(["小問2"]), resp["notice"])
        self.assertNotIn("教科書には書かれていません", t)
        self.assertEqual(st["pending"]["type"], "outside_consent")
        # 同意を聞いた回も、書き直し（もっとわかりやすく）のもとは残す。材料は教科書から答えた小問だけ
        self.assertEqual([a["q"] for a in st["qa_base"]["answers"]], ["小問1"])

    def test_outside_consent_flow(self):
        with mock.patch("v2.thinkcall.text", return_value="AI の知識による短い答えです。"):
            llm = self._llm("none")
            resp, st = handle_turn({}, {"text": "教科書に無い話はなぜ？"}, deps(llm, Searcher(0.45)))
            self.assertEqual(resp["tier"], "outside")
            self.assertIn(QA.MSG_CONSENT, resp["text_md"])
            self.assertIn("9.1", resp["text_md"])  # 近い教科書の箇所
            self.assertEqual(len(resp["options"]), 2)
            # 「答えてほしい」：この会話では AI の知識で答える
            resp2, st2 = handle_turn(st, {"choice_id": "outside_yes"}, deps(self._llm("none"), Searcher(0.45)))
            self.assertEqual(st2["outside_consent"], "yes")
            self.assertTrue(resp2["text_md"].startswith(QA.LABEL_OUTSIDE))
            self.assertIn("AI の知識による短い答え", resp2["text_md"])
            # 同じ会話の次の質問は、聞かずに答える
            resp3, _ = handle_turn(st2, {"text": "別の教科書に無い話は？"}, deps(self._llm("none"), Searcher(0.45)))
            self.assertEqual(resp3["options"], [])
            self.assertEqual(resp3["tier"], "outside_ai")
        # 「答えなくていい」（文字で返事）
        llm = self._llm("none")
        resp, st = handle_turn({}, {"text": "教科書に無い話はなぜ？"}, deps(llm, Searcher(0.45)))
        resp4, st4 = handle_turn(st, {"text": "答えなくていい"}, deps(self._llm("none"), Searcher(0.45)))
        self.assertEqual(st4["outside_consent"], "no")
        self.assertIn(QA.MSG_NO, resp4["text_md"])

    def test_conceptual_check_work_answered(self):
        # i285：「答えは双曲線だった。どこを見落としてた？」は、データを求める定型の返事にせず答える（qa の流れでも）
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), mock.patch("v2.thinkcall.text", return_value="説明です。"):
            llm = FakeLLM(classify=classify_json(goal="check_work", has_concrete_object=False, search_query="テスト"),
                          answerable=_aj("full"), qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問"}]}),
                          concept_terms='{"terms": []}')
            resp, _ = handle_turn({}, {"text": "定理9.1 で楕円だと思ったのに答えは双曲線だった。どこを見落としてたの？"},
                                  deps(llm, Searcher()))
        self.assertEqual(resp["kind"], "answer")
        self.assertEqual(resp.get("flow"), "qa")

    def test_silent_subquestion_is_searched_again(self):
        # 1 回目の答えが「教科書には書かれていない」の小問は、その小問の文で探し直して、その小問だけもう一度答える
        first = {"answers": [{"id": "Q1", "answer": "答え。", "cite": ["Q1-2"]}, {"id": "Q2", "answer": "教科書には書かれていない", "silent": True}]}
        second = {"answers": [{"id": "Q1", "answer": "別の塊の文のとおり DDD。", "cite": ["Q2-1"]}]}
        calls = []

        class S(Searcher):
            def search(self, query, top_k=5, **kw):
                calls.append(query)
                if query == "小問2":
                    return {"results": [units.result("Q2", 0.9)], "context": ""}
                return {"results": [units.result("Q1", 0.9)], "context": ""}

        with mock.patch("v2.thinkcall.json_obj", side_effect=[first, second]), \
                mock.patch("v2.thinkcall.text", return_value="説明です。"):
            resp, st = handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？"}, deps(self._llm(), S()))
        self.assertIn("小問2", calls)
        self.assertIn("別の塊の文 DDD", resp["text_md"].split(QA.HEAD_REF)[1])
        self.assertEqual(resp["options"], [])  # もう「教科書に無い」小問は無い
        self.assertEqual(resp["debug"]["qa"]["retry"]["resolved"], 1)

    def test_compose_implications_checked_and_values(self):
        compose = ("一般の説明です。逆向きの文です。本問では値は $-16$ です。\n@@IMPL@@\n"
                   + json.dumps({"impl": [{"sentence": "逆向きの文です。", "p": "結論イイイ", "q": "条件アアア", "cite": "Q1-2"}]},
                                ensure_ascii=False))
        tb = {"items": [{"id": "Q1-2", "kind": "implication", "p": "条件アアア", "q": "結論イイイ"}]}
        one = {"answers": [{"id": "Q1", "answer": "答え。", "cite": ["Q1-2"]}, {"id": "Q2", "answer": "答え2。", "cite": ["Q1-3"]}]}
        with mock.patch("v2.thinkcall.json_obj", side_effect=[one, tb]), mock.patch("v2.thinkcall.text", return_value=compose):
            resp, _ = handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？"}, deps(self._llm(), Searcher()))
        t = resp["text_md"]
        self.assertIn("一般の説明です。", t)
        self.assertNotIn("逆向きの文", t)
        self.assertNotIn("-16", t)
        self.assertNotIn("@@IMPL@@", t)
        self.assertEqual(len(resp["debug"]["qa"]["implications"]["mismatch"]), 1)

    def test_support_calc_displayed_and_rescue(self):
        from v2.calc_tools import Tool

        # 根拠として残した計算（問いと照合していない）も、説明の材料にするなら画面に出す
        t = Tool(answer="基底は $(1, 2)$ です。", method="", steps=[])
        plan = {"asks": [{"text": "基底の求め方", "kind": "explain"}], "done": [{"tool": "x", "result": t, "matched": False}],
                "uncovered": []}
        from v2 import turn as TT

        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), \
                mock.patch("v2.thinkcall.text", return_value="下の計算のとおり、基底が得られます。"):
            ctx = TT.Ctx(TT.new_state(), deps(self._llm(), Searcher()))
            resp = TT._answer_qa(ctx, "reason", "基底は？", plan, object(), "full", {"support": [0]},
                                 [units.result("Q1", 0.9)], [t], [])
        self.assertIn("計算（説明の根拠）", resp["text_md"])
        self.assertIn("下の計算のとおり", resp["text_md"])  # 計算が画面にあるので消さない
        # 計算が無ければ、計算を指す文は消す
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), \
                mock.patch("v2.thinkcall.text", return_value="一般の説明です。下の計算のとおり、基底が得られます。"):
            ctx = TT.Ctx(TT.new_state(), deps(self._llm(), Searcher()))
            resp = TT._answer_qa(ctx, "reason", "基底は？", {"asks": plan["asks"], "done": []}, object(), "full",
                                 {"support": [0]}, [units.result("Q1", 0.9)], [], [])
        self.assertNotIn("下の計算", resp["text_md"].split(QA.HEAD_REF)[0])
        self.assertIn("一般の説明です。", resp["text_md"])

    def test_all_silent_skips_compose_and_verdict_under_heading(self):
        # LMS の確認（det(A+B)=det A+det B）：小問がすべて「教科書に無い」で計算も無いときは説明を書かせない（中身の無い文になった）。
        # コードの反例は「システムが確かめた結果」の見出しの下に出す（見出しが無いと AI の説明の続きに見えた）
        silent = {"answers": [{"id": "Q1", "answer": "教科書には書かれていない", "silent": True}]}
        plan = {"asks": [{"text": "成り立つか", "kind": "yesno"}], "done": [], "uncovered": []}
        vrows = [{"claim": "主張", "verdict": "false", "by": "code", "counter": {"A": "[[1, 0], [0, 1]]"}}]
        from v2 import turn as TT

        with mock.patch("v2.thinkcall.json_obj", return_value=silent), \
                mock.patch("v2.thinkcall.text", return_value="別途ご案内があります。") as text:
            ctx = TT.Ctx(TT.new_state(), deps(self._llm(), Searcher()))
            resp = TT._answer_qa(ctx, "reason", "主張でいいよね？", plan, object(), "partial", {"support": [0]},
                                 [units.result("Q1", 0.9)], [], vrows)
        self.assertFalse(any(c.args[1] == "qa_compose" for c in text.call_args_list if len(c.args) > 1))
        self.assertNotIn("別途ご案内", resp["text_md"])
        # 教科書外の質問と同じ出し方。システムが確かめた「いいえ」を先頭に
        self.assertTrue(resp["text_md"].startswith("「主張」"))
        self.assertIn("反例（システムが計算して確かめた組）", resp["text_md"].split(QA.MSG_CONSENT)[0])
        self.assertEqual([o["id"] for o in resp["options"]], ["outside_yes", "outside_no"])
        self.assertEqual(resp["grounding"], "none")
        self.assertTrue(resp["debug"]["qa"]["all_silent"])

    def test_none_is_rescued_by_subquestion_search(self):
        # 判定が none でも、小問ごとに探し直して見つかれば、教科書の回答にする
        judge = iter([_aj("none"), _aj("none"), _aj("none"), _aj("full")])

        class S(Searcher):
            def search(self, query, top_k=5, **kw):
                if query == "小問1":
                    return {"results": [units.result("Q2", 0.9)], "context": ""}
                return {"results": [units.result("Q1", 0.45)], "context": ""}

        llm = FakeLLM(classify=classify_json(goal="reason", search_query="テスト"), answerable=lambda kw: next(judge),
                      qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False), concept_terms='{"terms": []}')
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), mock.patch("v2.thinkcall.text", return_value="説明です。"):
            resp, _ = handle_turn({}, {"text": "なぜ？"}, deps(llm, S()))
        self.assertTrue(resp["debug"]["qa_rescue"]["added"])
        self.assertNotIn(QA.MSG_CONSENT, resp["text_md"])

    def test_asks_for_data_when_values_dropped(self):
        compose = "判定は固有値で決まります。この例では $\\lambda_1 = 2$ と $-16$ なので楕円です。"
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), mock.patch("v2.thinkcall.text", return_value=compose):
            resp, _ = handle_turn({}, {"text": "定理9.1 で楕円だと思ったのに答えは双曲線だった。どこを見落としてたの？"},
                                  deps(self._llm(), Searcher()))
        t = resp["text_md"]
        self.assertNotIn("-16", t)
        self.assertIn(QA.MSG_ASK_DATA, t)

    def test_why_flow_inferred_block(self):
        answers = {"answers": [{"id": "Q1", "answer": "教科書は手順 BBB を示している。", "cite": ["Q1-2"], "reason_stated": "implicit"},
                               {"id": "Q2", "answer": "事実 CCC。", "cite": ["Q1-3"]}]}
        compose = ("教科書は手順を示しています。手順が必要なのは性質Xのためです。\n@@INFER@@\nおそらく性質Yからだと考えられます。\n@@IMPL@@\n"
                   + json.dumps({"impl": [], "attrib": [], "causal": [{"sentence": "手順が必要なのは性質Xのためです。", "source": "A1"}]},
                                ensure_ascii=False))
        with mock.patch.dict(os.environ, {"TUTOR_QA_WHY": "1"}), \
                mock.patch("v2.thinkcall.json_obj", return_value=answers), mock.patch("v2.thinkcall.text", return_value=compose):
            resp, _ = handle_turn({}, {"text": "定理9.1 の手順はなぜこうなる？"}, deps(self._llm(), Searcher()))
        kinds = [b["kind"] for b in resp["blocks"]]
        self.assertEqual(kinds[:2], ["explanation", "inferred"])
        expl = resp["blocks"][0]["md"]
        self.assertNotIn("性質X", expl)  # implicit の小問から来た理由は説明から外す
        inf = resp["blocks"][1]["md"]
        self.assertIn("性質Y", inf)
        self.assertIn("性質X", inf)
        self.assertIn(QA.INFER_HEAD, resp["text_md"])
        self.assertLess(resp["text_md"].index(QA.INFER_HEAD), resp["text_md"].index(QA.HEAD_REF))

    def test_first_search_top_units_reach_answer_step(self):
        # 判定の根拠が Q1 だけでも、最初の検索の並びにある Q2 の文も小問の答えの材料に入る
        seen = {}

        class S(Searcher):
            def search(self, query, top_k=5, **kw):
                return {"results": [units.result("Q1", 0.9)], "context": "", "ranking": ["Q1", "Q2"]}

        def ans(llm, task, system, user, **kw):
            seen["user"] = user
            return ANSWERS

        with mock.patch.dict(os.environ, {"TUTOR_QA_FIRST_TOP": "1"}), \
                mock.patch("v2.thinkcall.json_obj", side_effect=ans), mock.patch("v2.thinkcall.text", return_value="説明です。"):
            handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？"}, deps(self._llm(), S()))
        self.assertIn("[Q2-1] 別の塊の文 DDD", seen["user"])
        # 既定（使わない）：最初の検索の並びの塊は足さない
        seen.clear()
        with mock.patch.dict(os.environ, {"TUTOR_QA_FIRST_TOP": ""}), \
                mock.patch("v2.thinkcall.json_obj", side_effect=lambda *a, **k: (seen.setdefault("first", a[3]), ANSWERS)[1]), \
                mock.patch("v2.thinkcall.text", return_value="説明です。"):
            handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？"}, deps(self._llm(), S()))
        self.assertNotIn("[Q2-1]", seen["first"])

    def test_off_by_default(self):
        with mock.patch.dict(os.environ, {"TUTOR_FLOW": ""}):
            llm = FakeLLM(classify=classify_json(goal="reason", search_query="テスト"), answerable=_aj("full"),
                          answer_reason="従来の説明です。")
            resp, _ = handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？", "prefs": {"inline_figures": False}},
                                  deps(llm, Searcher()))
        self.assertNotIn("flow", resp)
        self.assertIn("従来の説明です。", resp["text_md"])


class ChecksTests(unittest.TestCase):
    """組み立てた説明の、コードの確かめ（含意の向き・値の置き換え）と、聞かれた値の補い。作り物の文。"""

    def test_split_impl(self):
        raw = "説明の文です。\n@@IMPL@@\n{\"impl\": [{\"sentence\": \"説明の文です。\", \"p\": \"A\", \"q\": \"B\"}]}"
        text, impls = QA.split_impl(raw)
        self.assertEqual(text, "説明の文です。")
        self.assertEqual(impls[0]["p"], "A")
        self.assertEqual(QA.split_impl("印の無い説明。"), ("印の無い説明。", []))

    def test_compare_impl(self):
        tb = {"kind": "implication", "p": "条件アアア", "p_neg": False, "q": "結論イイイ", "q_neg": False}
        same = {"p": "条件アアア", "p_neg": False, "q": "結論イイイ", "q_neg": False}
        contra = {"p": "結論イイイ", "p_neg": True, "q": "条件アアア", "q_neg": True}
        conv = {"p": "結論イイイ", "p_neg": False, "q": "条件アアア", "q_neg": False}
        inv = {"p": "条件アアア", "p_neg": True, "q": "結論イイイ", "q_neg": True}
        self.assertEqual(QA.compare_impl(same, tb), "ok")
        self.assertEqual(QA.compare_impl(contra, tb), "ok")
        self.assertEqual(QA.compare_impl(conv, tb), "mismatch")
        self.assertEqual(QA.compare_impl(inv, tb), "mismatch")
        self.assertEqual(QA.compare_impl(conv, {**tb, "kind": "iff"}), "ok")
        self.assertEqual(QA.compare_impl({"p": "まったく別", "q": "話題"}, tb), "unsure")

    def test_relation_inside_explanation(self):
        # 説明が「元の含意の対偶」として裏を書いた（i184 の形）
        o = {"sentence": "元の文。", "p": "性質カカカ", "p_neg": False, "q": "式キキキ", "q_neg": False}
        bad = {"sentence": "対偶の文。", "p": "性質カカカ", "p_neg": True, "q": "式キキキ", "q_neg": True,
               "form": "contrapositive", "of": "元の文。"}
        good = {**bad, "p": "式キキキ", "q": "性質カカカ"}
        self.assertEqual(QA.relation_ok(bad, o), "mismatch")
        self.assertEqual(QA.relation_ok(good, o), "ok")
        drop, info = QA.check_implications(object(), [o, bad], {})
        self.assertEqual(drop, ["対偶の文。"])
        self.assertEqual(QA.check_implications(object(), [o, good], {})[0], [])

    def test_check_implications_against_textbook(self):
        impls = [{"sentence": "逆の文。", "p": "結論イイイ", "q": "条件アアア", "cite": "Z1-1"},
                 {"sentence": "正しい文。", "p": "条件アアア", "q": "結論イイイ", "cite": "Z1-1"},
                 {"sentence": "番号の無い文。", "p": "x", "q": "y", "cite": ""}]
        tb = {"items": [{"id": "Z1-1", "kind": "implication", "p": "条件アアア", "q": "結論イイイ"}]}
        with mock.patch("v2.thinkcall.json_obj", return_value=tb) as m:
            drop, info = QA.check_implications(object(), impls, {"Z1-1": "教科書の文。"})
        self.assertEqual(drop, ["逆の文。"])
        self.assertEqual(info["no_cite"], 1)
        self.assertEqual(m.call_count, 1)
        self.assertNotIn("逆の文", m.call_args.args[3])  # 教科書の文だけを見せる

    def test_numbers(self):
        self.assertEqual(QA.numbers("本問では $-16$ と $\\frac{3}{4}$、$x^2$、第 $1$ 行、3 次、$2\\times 2$ の小行列式"),
                         {"16", "3/4"})

    def test_check_values(self):
        text = "一般にはこうなります。本問では値は $-16$ で、楕円です。\n\n$$X^2/8 = 1$$\n\nこの問題の値 5 は質問にある値です。"
        out, removed = QA.check_values(text, "質問の値 5 と 3")
        self.assertNotIn("-16", out)
        self.assertNotIn("X^2/8", out)  # 消した文の直後の式も
        self.assertIn("この問題の値 5", out)
        self.assertIn("一般にはこうなります。", out)
        self.assertEqual(len(removed), 2)

    def test_check_values_textbook_is_not_a_source(self):
        # 学生が自分の結果を聞き、質問に数が無い：教科書（例）の値を「この例」「この問題」の値として書いた文は消す
        q = "定理で比が負だから楕円だと思ったのに、答えは双曲線だった。どこを見落としてたの？"
        text = "判定は固有値の符号で決まります。この例では $\\lambda_1=2$ で $-16$ です。この問題の答えは楕円です。"
        out, rem = QA.check_values(text, q, q)
        # 学生の問題が分からないので、その問題についての言い切り（値の無い「この問題の答えは楕円です」も）を消す（i285_r3）
        self.assertEqual(out, "判定は固有値の符号で決まります。")
        self.assertEqual(len(rem), 2)
        # 教科書の例だとはっきり言った文は残す
        ex = "教科書の例では $\\lambda_1=2$ です。"
        self.assertEqual(QA.check_values(ex, q, q)[1], [])
        # 学生の結果を聞いていない質問では「この例」は教科書の例を指す：消さない
        out2, rem2 = QA.check_values(text, "固有値の符号の意味は？", "固有値の符号の意味は？")
        self.assertEqual(rem2, [])

    def test_requested_lines(self):
        from v2.calc_tools import Tool

        t = Tool(answer="$|a| = 3$ です。", method="", steps=[])
        asks = [{"text": "r と θ の値", "kind": "compute"}]
        self.assertEqual(QA.requested_lines(asks, [], [t], "説明に値は無い"), ["✓ $|a| = 3$ です。"])
        self.assertEqual(QA.requested_lines(asks, [], [t], "|a| = 3 と書いてある"), [])
        self.assertEqual(QA.requested_lines([{"text": "なぜ", "kind": "explain"}], [], [t], ""), [])


class GuardTests(unittest.TestCase):
    """hv の qa2 の監査への手当：画面に無い計算を指す文、拠り所の無い「教科書は〜」の文、前後の文。"""

    def test_drop_calc_refs(self):
        out, rem = QA.drop_calc_refs("一般の説明です。下の計算を見ると値が分かります。\n\n$$x=1$$\n\n最後の文です。")
        self.assertEqual(rem, ["下の計算を見ると値が分かります。"])
        self.assertIn("一般の説明です。", out)
        self.assertIn("最後の文です。", out)

    def test_drop_meta(self):
        # 無いと言う文・証明の根拠を言う文は消す。教科書の内容を述べる文は、画面に出る文の番号を挙げたときだけ残す（作り物の文）
        text = ("性質Aは式Bのことです。性質Aの意味は渡された教科書の文には明示されていません。教科書が示す根拠は手法Cです。"
                "教科書では性質Dと述べられています。教科書の定義では性質Eです。定理9.1 より式Eが成り立ちます。")
        listed = [{"sentence": "教科書では性質Dと述べられています。", "cite": "Z1-2"},
                  {"sentence": "教科書の定義では性質Eです。", "cite": "Z9-9"}]
        out, rem = QA.drop_meta(text, listed, {"Z1-2"})
        self.assertEqual(out, "性質Aは式Bのことです。教科書では性質Dと述べられています。定理9.1 より式Eが成り立ちます。")
        self.assertEqual(len(rem), 3)
        # 番号の一覧を渡さない（教科書外の回答）：無いと言う文と根拠の文だけを消す
        out2, rem2 = QA.drop_meta(text)
        self.assertIn("教科書の定義では性質Eです。", out2)
        self.assertEqual(len(rem2), 2)

    def test_trim_leading_absence_clause(self):
        # 「教科書には…書かれていませんが、X」は前の節だけを外して X を残す。X が空・教科書についての文なら文ごと消す（作り物の文）
        trimmed = []
        text = ("なお、教科書には公式Fは書かれていませんが、性質Gから式Hが導かれます。"
                "性質Kは明示されていないものの、式Lが成り立ちます。"
                "教科書には書かれていませんが、教科書の範囲外です。"
                "教科書には公式Mは載っていません。")
        out, rem = QA.drop_meta(text, trimmed=trimmed)
        # 「性質Kは明示されていないものの」は教科書について言っていないので、無いと言う文ではない（残す）
        self.assertEqual(out, "性質Gから式Hが導かれます。性質Kは明示されていないものの、式Lが成り立ちます。")
        self.assertEqual(trimmed, ["なお、教科書には公式Fは書かれていませんが、性質Gから式Hが導かれます。 → 性質Gから式Hが導かれます。"])
        self.assertEqual(len(rem), 2)

    def test_missing_line(self):
        self.assertEqual(QA.missing_line(["小問1？", "小問2"]), QA.MSG_MISSING.format(qs="小問1、小問2"))
        self.assertEqual(QA.missing_line([]), "")

    def test_neighbours(self):
        sents = [("A1-1", "一", {}), ("A1-2", "二", {}), ("A1-3", "三", {}), ("A1-4", "四", {}), ("B1-1", "別", {})]
        self.assertEqual([x[0] for x in QA.neighbours(["A1-2"], sents, k=1)], ["A1-1", "A1-2", "A1-3"])
        self.assertEqual([x[0] for x in QA.neighbours(["A1-4"], sents, k=2)], ["A1-2", "A1-3", "A1-4"])  # 別の塊は入れない

    def test_split_impl_attrib(self):
        raw = "説明。\n@@IMPL@@\n" + json.dumps({"impl": [], "attrib": [{"sentence": "教科書は X。", "cite": "Z1-1"}]},
                                              ensure_ascii=False)
        _t, listed = QA.split_impl(raw)
        self.assertTrue(listed[0]["attrib"])

    def test_uncovered_compute_becomes_how_to_subquestion(self):
        class L:
            def json(self, task, system, user, **kw):
                self.user = user
                return {"subs": []}

        llm = L()
        out = QA.sub_questions(llm, "q", [{"text": "交点", "kind": "compute"}], uncovered=[0])
        self.assertIn("交点の求め方", llm.user)
        self.assertEqual(out, [{"ask": 1, "q": "交点の求め方"}])
        self.assertEqual(QA.sub_questions(llm, "q", [{"text": "交点", "kind": "compute"}]), [])


class WhyTests(unittest.TestCase):
    """理由の問いで、教科書が理由を書いていない部分を AI の推測として分ける（TUTOR_QA_WHY=1）。"""

    def test_flag(self):
        with mock.patch.dict(os.environ, {"TUTOR_QA_WHY": "1"}):
            self.assertTrue(QA.why_enabled())
        with mock.patch.dict(os.environ, {"TUTOR_QA_WHY": ""}):
            self.assertFalse(QA.why_enabled())

    def test_reason_stated_parsed(self):
        sents = [("Z1-1", "手順の文。", {}), ("Z1-2", "理由の文。", {})]
        data = {"answers": [{"id": "Q1", "answer": "手順だけが示されている。", "cite": ["Z1-1"], "reason_stated": "implicit"},
                            {"id": "Q2", "answer": "理由は〜。", "cite": ["Z1-2"], "reason_stated": "explicit"}]}
        subs = [{"ask": 1, "q": "なぜ"}, {"ask": 1, "q": "なぜ2"}]
        with mock.patch.dict(os.environ, {"TUTOR_QA_WHY": "1"}), mock.patch("v2.thinkcall.json_obj", return_value=data) as m:
            out = QA.answer_subs(object(), "q", subs, sents, "")
        self.assertIn("reason_stated", m.call_args.args[2])
        self.assertEqual([a["reason_stated"] for a in out], ["implicit", "explicit"])
        with mock.patch.dict(os.environ, {"TUTOR_QA_WHY": ""}), mock.patch("v2.thinkcall.json_obj", return_value=data) as m:
            out = QA.answer_subs(object(), "q", subs, sents, "")
        self.assertNotIn("reason_stated", m.call_args.args[2])
        self.assertNotIn("reason_stated", out[0])

    def test_route_causal(self):
        answers = [{"reason_stated": "implicit"}, {"reason_stated": "explicit"}, {"reason_stated": ""}]
        text = "手順はこうです。符号が出るのは手順Aのためです。原因は性質Bです。成分が等しいので値も等しい。"
        listed = [{"sentence": "符号が出るのは手順Aのためです。", "source": "A1", "causal": True},
                  {"sentence": "原因は性質Bです。", "source": "A2", "causal": True},
                  {"sentence": "成分が等しいので値も等しい。", "source": "A3", "causal": True}]
        out, moved, deleted = QA.route_causal(text, listed, answers)
        self.assertEqual(out, "手順はこうです。原因は性質Bです。成分が等しいので値も等しい。")
        self.assertEqual(moved, ["符号が出るのは手順Aのためです。"])
        self.assertEqual(deleted, [])
        # 出どころの無い原因の文：理由の小問がすべて explicit なら消す、そうでなければ推測へ
        out2, moved2, del2 = QA.route_causal("新しい原因は分かれ目にあります。", [], [{"reason_stated": "explicit"}])
        self.assertEqual((out2, moved2, del2), ("", [], ["新しい原因は分かれ目にあります。"]))
        out3, moved3, del3 = QA.route_causal("新しい原因は分かれ目にあります。", [], [{"reason_stated": "implicit"}])
        self.assertEqual(moved3, ["新しい原因は分かれ目にあります。"])

    def test_split_infer(self):
        self.assertEqual(QA.split_infer("説明。\n@@INFER@@\n推測です。"), ("説明。", "推測です。"))
        self.assertEqual(QA.split_infer("説明だけ。"), ("説明だけ。", ""))


class FirstTopTests(unittest.TestCase):
    """最初の検索の上位 8 塊を、集めた塊のあとに必ず足す（bench_v2 dev：集めた塊だけ 0.951、上位 8 を足すと 0.977）。"""

    UNITS = [{"uid": f"F{i}", "kind": "説明", "section": "9.9　節", "subsection": "", "text": f"文 {i}．"} for i in range(1, 16)]

    def setUp(self):
        units.set_data(self.UNITS)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_order_dedupe_cap(self):
        got = [units.result("F3", 0.9), units.result("F1", 0.8)]
        ranking = ["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9"]
        out = QA.with_first_top(got, ranking)
        self.assertEqual([r["uid"] for r in out], ["F3", "F1", "F2", "F4", "F5", "F6", "F7", "F8"])  # 上位 8 だけ・重複なし
        many = [units.result(f"F{i}", 0.5) for i in range(9, 16)]  # 集めた塊が 7
        out2 = QA.with_first_top(many, ranking)
        self.assertEqual(len(out2), QA.MAX_EVIDENCE_UNITS)
        self.assertEqual([r["uid"] for r in out2][:7], [f"F{i}" for i in range(9, 16)])  # 集めた塊が先
        self.assertEqual(QA.with_first_top(got, []), got)


if __name__ == "__main__":
    unittest.main()


# 図と次の質問の候補（qa の流れに戻した機能）。作り物の塊と図（教科書の文・図ではない）
UF = [
    {"uid": "Q1", "kind": "説明", "chapter": "第9章", "section": "9.1　テストの節", "subsection": "前の項目名（previous）",
     "text": "前の項目の文 PPP．"},
    {"uid": "Q2", "kind": "定理", "chapter": "第9章", "section": "9.1　テストの節", "subsection": "固有値の項目",
     "text": "一つ目の文 AAA．\n\n(images/test/fig_a.png)\n\n二つ目の文 BBB．三つ目の文 CCC．四つ目の文 DDD．\n\n(images/test/fig_b.png)"},
    {"uid": "Q3", "kind": "説明", "chapter": "第9章", "section": "9.1　テストの節", "subsection": "次の項目名", "text": "次の項目の文 NNN．"},
    {"uid": "Q4", "kind": "説明", "chapter": "第10章", "section": "10.1　別の章", "subsection": "別の章の項目", "text": "別の章 XXX．"},
]
FIGS = [{"id": "F90", "uid": "Q2", "path": "images/test/fig_a.png", "caption": "図 A の説明", "inline_ok": True},
        {"id": "F91", "uid": "Q2", "path": "images/test/fig_b.png", "caption": "図 B の説明", "inline_ok": True}]
ANS_F = {"answers": [{"id": "Q1", "answer": "BBB です。", "cite": ["Q2-3"], "calc": False, "silent": False}]}


class FigureChipUnitTests(unittest.TestCase):
    def setUp(self):
        units.set_data(UF, FIGS)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_reference_adds_only_figures_next_to_used_sentences(self):
        sents = QA.sentences([units.result("Q2", 0.9)])
        figs: list = []
        md, blocks = QA.reference_md(ANS_F["answers"], sents, figures=True, fig_out=figs)
        # 使った文（Q2-3：BBB）の前の文が図 A の参照。図 B は離れているので添えない
        self.assertEqual([f["id"] for f in figs], ["F90"])
        self.assertIn("[[fig:F90]]", md)
        self.assertNotIn("F91", md)
        self.assertNotIn("images/", md)
        self.assertEqual(blocks[0]["figures"], ["F90"])
        # 設定で図を入れないとき・隠した図は添えない。原文の図の参照も文にする
        md2, _ = QA.reference_md(ANS_F["answers"], sents, figures=False)
        self.assertNotIn("[[fig:", md2)
        self.assertNotIn("images/", md2)
        md3, _ = QA.reference_md(ANS_F["answers"], sents, figures=True, hidden={"F90"})
        self.assertNotIn("[[fig:", md3)

    def test_cited_figure_sentence_is_replaced(self):
        sents = QA.sentences([units.result("Q2", 0.9)])
        ans = [{"cite": ["Q2-2", "Q2-3"]}]  # 図の参照そのものの文も使った
        figs: list = []
        md, _ = QA.reference_md(ans, sents, figures=True, fig_out=figs)
        self.assertIn("（下の図）", md)
        self.assertNotIn("images/", md)

    def test_next_steps_stay_in_chapter(self):
        self.assertEqual([(c["id"], c["label"]) for c in QA.next_steps(["Q2"])],
                         [("ask:prev", "前の項目：前の項目名"), ("ask:next", "次の項目：次の項目名")])
        self.assertEqual([c["id"] for c in QA.next_steps(["Q3"])], ["ask:prev"])  # 次は別の章なので出さない
        self.assertEqual(QA.next_steps([]), [])
        self.assertEqual(QA.next_steps(["NOPE"]), [])

    def test_intro_unit_chip_uses_section_title(self):
        # 「（9.1の導入）」のような見出しの無い塊は、節の題名で示す（ボタンに「（2.2の導入）」と出ていた）
        uf = [dict(UF[0], subsection="（9.1の導入）")] + UF[1:]
        units.set_data(uf, FIGS)
        labels = [c["label"] for c in QA.next_steps(["Q2"])]
        self.assertEqual(labels[0], "前の項目：テストの節")


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "0", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0"})
class FigureChipFlowTests(unittest.TestCase):
    def setUp(self):
        units.set_data(UF, FIGS)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    class S:
        def search(self, query, top_k=5, **kw):
            return {"results": [units.result("Q2", 0.9)], "context": ""}

    def _run(self, text, state=None, req=None):
        llm = FakeLLM(classify=classify_json(goal="concept", search_query="テスト"), answerable=_aj("full"),
                      qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False),
                      concept_terms='{"terms": []}')
        events: list = []
        with mock.patch("v2.thinkcall.json_obj", return_value=ANS_F), mock.patch("v2.thinkcall.text", return_value="BBB です。"):
            resp, st = handle_turn(state or {}, req or {"text": text}, deps(llm, self.S()), on_progress=events.append)
        return resp, st, events

    def test_template_figure_book_figure_and_chips(self):
        resp, st, events = self._run("固有ベクトルってどういう意味？")
        t = resp["text_md"]
        # 説明 → システムが描いた図（定型の前後の文）→ 教科書の該当箇所（教科書の図つき）
        self.assertLess(t.index("BBB です。"), t.index(QA.HEAD_FIG))
        self.assertLess(t.index(QA.HEAD_FIG), t.index(QA.HEAD_REF))
        self.assertIn("[[fig:T1]]", t)
        self.assertIn("[[fig:F90]]", t.split(QA.HEAD_REF)[1])
        ids = [f["id"] for f in resp["figures"]]
        self.assertEqual(ids, ["F90", "T1"])
        self.assertEqual(resp["figures"][1]["template"], "eigen")
        self.assertIn("figure", [b["kind"] for b in resp["blocks"]])
        # 同じ会話でもう一度同じ図になる質問をしても、同じ図は出さない
        again, _, _ = self._run("固有ベクトルってどういう意味？", state=st)
        self.assertNotIn("[[fig:T1]]", again["text_md"])
        self.assertEqual(again["debug"]["qa"]["figure_repeat_skipped"], "eigen")
        part = next(e for e in events if e.get("type") == "partial")
        self.assertEqual([f["id"] for f in part["figures"]], ["F90"])
        self.assertEqual([c["id"] for c in resp["chips"]], ["ask:prev", "ask:next"])
        # 候補を押すと、その文を質問として同じ流れで答える
        resp2, st2, _ = self._run("", state=st, req={"choice_id": "ask:next"})
        self.assertEqual(resp2.get("flow"), "qa")
        self.assertIn("「次の項目名」について教えてください。", st2["history"][-2]["text"])

    def test_no_figures_when_turned_off(self):
        resp, _, _ = self._run_prefs()
        self.assertNotIn("[[fig:", resp["text_md"])
        self.assertEqual(resp["figures"], [])

    def _run_prefs(self):
        return self._run("", req={"text": "固有ベクトルってどういう意味？", "prefs": {"inline_figures": False}})

    def test_no_template_figure_for_other_topics(self):
        resp, _, _ = self._run("定理の条件は何？")
        self.assertNotIn(QA.HEAD_FIG, resp["text_md"])


class QuoteContinuationTests(unittest.TestCase):
    """引用で、前置きで終わる文の続きの式を落とさない・離れた文の間に（中略）を入れる（作り物の文。教科書の文ではない）。"""

    def test_lead_in_sentence_keeps_its_formula_and_formula_keeps_its_lead_in(self):
        ss = ["条件 X をみたす式は", "$f = 1$ (9.7)", "特に，別の場合の式は", "$g = 0$", "となる．", "関係のない文 ZZZ．"]
        self.assertEqual(QA._with_continuations(ss, [0, 3]), [0, 1, 2, 3])
        self.assertEqual(QA._with_continuations(ss, [5]), [5])

    def test_gap_marker_between_distant_sentences(self):
        units.set_data([{"uid": "Q9", "kind": "説明", "chapter": "第9章", "section": "9.1　テストの節", "subsection": "項目",
                         "text": "一つ目の文 AAA．二つ目の文 BBB．三つ目の文 CCC．"}], [])
        cite.set_index({"entities": {}, "labels": []})
        sents = QA.sentences([units.result("Q9", 0.9)])
        ids = [sid for sid, _s, _r in sents]
        md, _ = QA.reference_md([{"cite": [ids[0], ids[-1]]}], sents)
        self.assertIn(QA.QUOTE_GAP, md)
        self.assertIn("AAA", md)
        self.assertNotIn("BBB", md)


class SentenceIdTests(unittest.TestCase):
    def test_sentence_ids_are_removed_from_the_explanation(self):
        md = "教科書の手順 [V0186-2] に沿って計算する。基本ベクトルの外積 [V0185-2]〜[V0185-4] を使う（V0187-2）。"
        self.assertEqual(QA.strip_sentence_ids(md), "教科書の手順 に沿って計算する。基本ベクトルの外積 を使う。")
        self.assertEqual(QA.strip_sentence_ids("$A_{12}$ と [1] はそのまま"), "$A_{12}$ と [1] はそのまま")


@mock.patch.dict(os.environ, {"TUTOR_FLOW": "qa", "TUTOR_PLAN": "0", "TUTOR_VERIFY": "1", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0", "TUTOR_STRICT_ANSWER": "0"})
class ImplVerifyOverlapTests(unittest.TestCase):
    """含意の向きの確かめと書いたあとの確かめを同時に走らせても、消える文は従来と同じ（作り物の文）。"""

    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_impl_check_runs_while_verify_runs_and_both_drops_apply(self):
        import threading

        verify_started = threading.Event()
        seen_by_verify = {}

        def impl(llm, impls, sent_text):
            # 確かめが始まるまで待つ：順に呼んでいれば確かめは始まらず、ここで時間切れになる
            self.assertTrue(verify_started.wait(5), "verify did not start while the implication check was running")
            return ["逆向きの文 YYY です。"], {"n": 1, "mismatch": ["逆向きの文 YYY です。"]}

        def check_all(llm, question, context, facts, text):
            seen_by_verify["text"] = text
            verify_started.set()
            return [{"quote": "誤った文 XXX です。", "why": "根拠と違う"}], {}

        expl = "BBB です。逆向きの文 YYY です。誤った文 XXX です。残る文 ZZZ です。"
        listed = [{"sentence": "逆向きの文 YYY です。", "cite": ["Q1-2"]}]
        llm = FakeLLM(classify=classify_json(goal="reason", search_query="テスト"), answerable=_aj("full"),
                      qa_subs=json.dumps({"subs": [{"ask": 1, "q": "小問1"}]}, ensure_ascii=False),
                      concept_terms='{"terms": []}')
        with mock.patch("v2.thinkcall.json_obj", return_value=ANSWERS), mock.patch("v2.thinkcall.text", return_value=expl), \
                mock.patch.object(QA, "split_impl", return_value=(expl, listed)), \
                mock.patch.object(QA, "check_implications", side_effect=impl) as mi, \
                mock.patch("v2.verify_claims.check_all", side_effect=check_all) as mv:
            resp, _ = handle_turn({}, {"text": "定理9.1 はなぜ成り立つ？", "prefs": {"inline_figures": False}},
                                  deps(llm, Searcher()))
        self.assertEqual((mi.call_count, mv.call_count), (1, 1))
        t = resp["text_md"].split(QA.HEAD_REF)[0]
        self.assertNotIn("YYY", t)  # 含意の確かめで消えた
        self.assertNotIn("XXX", t)  # 書いたあとの確かめで消えた
        self.assertIn("ZZZ", t)
        self.assertIn("XXX", seen_by_verify["text"])
        self.assertEqual(resp["debug"]["qa"]["implications"]["n"], 1)
        self.assertEqual(resp["debug"]["verify_claims"]["removed"], ["誤った文 XXX です。"])


class BookFigureModeTests(unittest.TestCase):
    """教科書の図の選び方：既定は使った文の近く、TUTOR_BOOK_FIGS=unit なら引いた塊の中すべて（作り物の文と図）。"""

    R = {"figures": [{"id": "F1", "path": "images/a.png", "inline_ok": True},
                     {"id": "F2", "path": "images/b.png", "inline_ok": True},
                     {"id": "F3", "path": "images/c.png", "inline_ok": False}]}
    S = ["文1 ![](images/b.png)", "文2", "文3", "文4 ![](images/a.png)"]

    def test_near_is_default(self):
        with mock.patch.dict(os.environ, {"TUTOR_BOOK_FIGS": ""}):
            self.assertEqual([f["id"] for f in QA._unit_figures(self.R, self.S, [3], frozenset())], ["F1"])

    def test_unit_mode_adds_other_figures_of_the_unit_after_near_ones(self):
        with mock.patch.dict(os.environ, {"TUTOR_BOOK_FIGS": "unit"}):
            self.assertEqual([f["id"] for f in QA._unit_figures(self.R, self.S, [3], frozenset())], ["F1", "F2"])
            self.assertEqual([f["id"] for f in QA._unit_figures(self.R, self.S, [3], frozenset({"F2"}))], ["F1"])
