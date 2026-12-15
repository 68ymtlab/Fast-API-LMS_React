"""聞かれたことだけに答える回答（G1、strict_answer.py、TUTOR_STRICT_ANSWER）のテスト。偽の LLM・作り物の教科書の塊を使う
（教科書の本文はテストに書かない）。"""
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
from v2 import prompts_v2 as P  # noqa: E402
from v2 import strict_answer as SA  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

# 作り物の塊（実在の教科書の文ではない）
U = [
    {"uid": "X1", "kind": "定理", "chapter": "第9章 テスト", "section": "9.1　テストの節", "subsection": "テストの小見出し",
     "text": "**定理9.1**　前提の文 ZZZ．\n\n(1) 項目いち $p=q$\n\n(2) 項目に $r=s$\n\n(3) 項目さん"},
    {"uid": "X2", "kind": "例題", "chapter": "第9章 テスト", "section": "9.1　テストの節", "subsection": "テストの小見出し",
     "text": "**例題9.1**　例題の文．"},
    {"uid": "X3", "kind": "定義", "chapter": "第9章 テスト", "section": "9.2　別の節", "subsection": "",
     "text": "定義の文 WWW．$\\begin{pmatrix}1 & 2 \\\\\\\\ 3 & 4\\end{pmatrix}$\n\n![図](images/fig1.png)"},
]


def _results(score: float = 0.9):
    return [units.result("X1", score), units.result("X2", score - 0.1), units.result("X3", score - 0.2)]


class UnitSearcherStub:
    def __init__(self, score: float = 0.9):
        self.score = score

    def search(self, query, top_k=5, **kw):
        return {"results": _results(self.score)[: (top_k or 5)], "context": ""}


class StrictPartsTests(unittest.TestCase):
    def test_switch(self):
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "0"}):
            self.assertEqual(SA.parts(), frozenset())
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "1"}):
            self.assertEqual(SA.parts(), frozenset(SA.DEFAULT_PARTS))
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "all"}):
            self.assertEqual(SA.parts(), frozenset(SA.PARTS))
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "quote, asks,bogus"}):
            self.assertEqual(SA.parts(), frozenset({"quote", "asks"}))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TUTOR_STRICT_ANSWER", None)
            self.assertFalse(SA.on())


class StripAddonsTests(unittest.TestCase):
    TEXT = ("答えは A です。\n\n**① 手順を始める**\n説明。\n\n**よくある誤解**\n\n誤解の説明。\n\n続きの誤解。\n\n[[fig:F12]]\n\n"
            "**② 次の手順**\n手順の説明。\n\n確かめ方：最後に掛けて確かめる。\n\n**ここからは、教科書で見つからなかった部分の補足です。**\n\n補足の文。")

    def test_removes_addon_sections_keeps_steps_and_figures(self):
        out, removed = SA.strip_addons(self.TEXT, "A ってなに？")
        self.assertNotIn("誤解の説明", out)
        self.assertNotIn("続きの誤解", out)
        self.assertNotIn("最後に掛けて", out)
        self.assertNotIn("補足の文", out)
        self.assertIn("**② 次の手順**", out)
        self.assertIn("手順の説明。", out)
        self.assertIn("[[fig:F12]]", out)
        self.assertEqual(removed, ["よくある誤解", "確かめ方", "ここからは、教科書で見つからなかった部分の補足です。"])

    def test_kept_when_the_question_asks_for_it(self):
        out, removed = SA.strip_addons(self.TEXT, "どうやって確かめるの？よくある間違いは？")
        self.assertIn("誤解の説明", out)
        self.assertIn("最後に掛けて", out)
        self.assertNotIn("補足の文", out)  # 補足は聞かれることが無い

    def test_procedure_step_that_mentions_checking_is_kept(self):
        t = "方針です。\n\n**④ $P^{-1}AP = D$ を確かめる**\n計算する。"
        self.assertEqual(SA.strip_addons(t, "対角化の手順は？"), (t, []))

    def test_prompt_has_no_misconception_rule(self):
        s = P.answer_system("procedure", "full", "", strict=frozenset({"asks"}))
        self.assertNotIn("「よくある誤解」を書くときは", s)
        self.assertNotIn("自分で確かめる方法", s)
        self.assertNotIn("うまくいかない場合（", s)
        self.assertIn("聞かれたことだけに答える", s)
        self.assertNotIn("抜粋で足りない言い換えや補足は短く添えてよい", s)
        # 既定（strict なし）は従来どおり
        self.assertIn("「よくある誤解」を書くときは", P.answer_system("procedure", "full", ""))
        p = P.answer_system("concept", "partial", "x", strict=frozenset({"outside"}))
        self.assertNotIn("ここからは、教科書で見つからなかった部分の補足です。", p)


class QuoteTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_items(self):
        lead, its = SA.items(U[0]["text"])
        self.assertIn("前提の文 ZZZ", lead)
        self.assertEqual(sorted(its), [1, 2, 3])
        self.assertIn("項目に", its[2])
        self.assertEqual(SA.items("項目の無い文"), ("項目の無い文", {}))

    def test_bind_and_render_part_with_premise(self):
        q: dict = {}
        t, dropped = SA.bind("次の定理を使います。[[quote:1:2]]これで答えます。[[quote:2]]", _results(), q)
        self.assertEqual(dropped, ["[[quote:2]]"])  # 例題は引用しない
        self.assertIn("[[quote:qa]]", t)
        out = SA.render(t, q)
        self.assertIn("> **教科書の原文**（9.1「テストの小見出し」 定理9.1）", out)
        self.assertIn("前提の文 ZZZ", out)  # 前提を結論と一緒に出す
        self.assertIn("項目に", out)
        self.assertNotIn("項目いち", out)
        self.assertEqual(SA.used(t, q), ["qa"])
        chk = SA.for_check(t, q)
        self.assertIn("抜粋 [1] の項目 (2)", chk)
        self.assertNotIn("前提の文 ZZZ", chk)

    def test_unknown_item_quotes_whole_unit_and_duplicates_dropped(self):
        q: dict = {}
        t, dropped = SA.bind("[[quote:3]] と [[quote:3]] と [[quote:1:9]] と [[quote:7]]", _results(), q)
        self.assertEqual(t.count("[[quote:"), 2)
        self.assertEqual(len(dropped), 2)
        out = SA.render(t, q)
        self.assertIn("項目いち", out)  # 無い項目：全文
        self.assertIn("（教科書の図）", out)  # 画像の参照は文にする
        self.assertNotIn("images/", out)

    def test_quote_block_lists_only_quotable(self):
        b = SA.quote_block(_results())
        self.assertIn("[1] 定理", b)
        self.assertIn("項目 (1)〜(3)", b)
        self.assertIn("[3] 定義", b)
        self.assertNotIn("[2]", b.split("引用できる抜粋：")[1])
        self.assertEqual(SA.quote_block([]), "")


class WithholdTests(unittest.TestCase):
    def test_concrete_claim_removed_unless_code(self):
        t = ("固有値の求め方を説明します。\n\nこの行列では、行を足すと共通因子が出ます。下の計算のとおり、この行列の固有値は 2 つです。"
             "この行列で使えるかどうかは、手順で確かめます。")
        out, rem = SA.withhold(t)
        self.assertEqual(rem, ["この行列では、行を足すと共通因子が出ます。"])
        self.assertIn("下の計算のとおり", out)
        self.assertIn("かどうかは", out)

    def test_first_sentence_kept_with_verdict(self):
        t = "いいえ、この行列は対角化できません。この行列の固有空間は小さいです。"
        out, rem = SA.withhold(t, keep_first=True)
        self.assertTrue(out.startswith("いいえ、この行列は対角化できません。"))
        self.assertEqual(rem, ["この行列の固有空間は小さいです。"])
        out2, rem2 = SA.withhold(t)
        self.assertEqual(len(rem2), 2)

    def test_general_statements_kept(self):
        t = "$|A| \\neq 0$ のとき、行列は正則です。その平面の上には載りません。与えられた点を Q とすると、ベクトルが決まります。"
        self.assertEqual(SA.withhold(t), (t, []))


def _answerable(verdict):
    return json.dumps({"verdict": verdict, "support": [1] if verdict != "none" else [], "missing": "" if verdict == "full" else "何か"},
                      ensure_ascii=False)


@mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search", "TUTOR_PLAN": "0", "TUTOR_VERIFY": "0", "TUTOR_VERDICT": "0",
                              "TUTOR_CONTRAST": "0"})
class StrictTurnTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_quote_rendered_and_addons_removed(self):
        seen = {}

        def answer(kw):
            seen["system"] = kw["messages"][0]["content"]
            seen["user"] = kw["messages"][1]["content"]
            return ("定理の項目 (2) で答えられます。\n\n[[quote:1:2]]\n\nつまり、問いの場合にこれを使います。\n\n"
                    "**よくある誤解**\n\n誤った説明 QQQ。\n\n根拠: [1]")

        llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                      answer_concept=answer)
        resp, st = handle_turn({}, {"text": "テストの定理ってなに？", "prefs": {"inline_figures": False}},
                               deps(llm, UnitSearcherStub()))
        self.assertEqual(resp["kind"], "answer")
        self.assertIn("[[quote:n]]", seen["user"])  # 引用の決まりを渡した
        self.assertEqual(llm.tasks().count("answer_concept"), 1)  # 付け足しの節は書き直させずに消す
        self.assertNotIn("「よくある誤解」を書くときは", seen["system"])
        self.assertIn("> **教科書の原文**", resp["text_md"])
        self.assertIn("項目に", resp["text_md"])
        self.assertNotIn("[[quote:", resp["text_md"])
        self.assertNotIn("誤った説明 QQQ", resp["text_md"])
        dbg = resp["debug"]["strict"]
        self.assertEqual([q["uid"] for q in dbg["quotes"]], ["X1"])
        self.assertEqual(dbg["addons_removed_draft"], ["よくある誤解"])
        self.assertIn("qa", st["last_answer"]["quotes"])

        # 「もっと短く」：印の行は書き直しで残り、引用がもう一度表示される
        llm2 = FakeLLM(rewrite_shorter=lambda kw: "短くします。\n\n[[quote:qa]]")
        resp2, _ = handle_turn(st, {"choice_id": "shorter", "prefs": {"inline_figures": False}}, deps(llm2, UnitSearcherStub()))
        self.assertIn("> **教科書の原文**", resp2["text_md"])

    def test_outside_does_not_write_from_model_knowledge(self):
        llm = FakeLLM(classify=classify_json(goal="image", search_query="教科書に無い話"), answerable=_answerable("none"))
        # 検索の点が低い（強い当たりがあると判定 none は partial に上げられる：answerable.STRONG_SCORE）
        resp, st = handle_turn({}, {"text": "教科書に無い話ってなに？"}, deps(llm, UnitSearcherStub(score=0.45)))
        self.assertEqual(resp["kind"], "answer")
        self.assertNotIn("answer_concept", llm.tasks())
        self.assertIn(SA.MSG_OUTSIDE_BODY, resp["text_md"])
        self.assertIn("9.1「テストの小見出し」", resp["text_md"])  # 近い教科書の箇所
        self.assertEqual(resp["notice"], SA.MSG_OUTSIDE_NOTICE)
        self.assertEqual(resp["chips"], [])
        self.assertTrue(resp["debug"]["strict"]["outside"])
        self.assertIsNone(st["last_answer"])

    def test_outside_yesno_counterexample(self):
        claim = {"claims": [{"claim": "a・b = a・c のとき b = c", "lead": True,
                             "test": {"setup": [], "given": [], "check": ""}}]}
        built = {"setup": ["a = rand_vec(3)", "b = rand_vec(3)", "c = b + cross(a, rand_vec(3))"],
                 "given": ["dot(a, b) == dot(a, c)", "norm(a) != 0"], "check": "b == c"}
        with mock.patch.dict(os.environ, {"TUTOR_VERDICT": "1"}):
            llm = FakeLLM(classify=classify_json(goal="reason", search_query="内積"), answerable=_answerable("none"),
                          verdict_extract=json.dumps(claim, ensure_ascii=False),
                          counter_build=json.dumps(built, ensure_ascii=False))
            resp, _ = handle_turn({}, {"text": "a・b=a・c なら両辺を a で割って b=c って言えるよね？"},
                                  deps(llm, UnitSearcherStub(score=0.45)))
        self.assertTrue(resp["text_md"].startswith("「"))  # 反例の文が先頭（「いいえ。」では始めない）
        self.assertIn("いつも成り立つとは限りません", resp["text_md"].split("\n")[0])
        self.assertIn(SA.MSG_OUTSIDE_MORE, resp["text_md"])
        self.assertNotIn("answer_reason", llm.tasks())
        self.assertNotIn("verdict_judge", llm.tasks())  # モデルの判定では言い切らない
        self.assertEqual(len(resp["debug"]["strict"]["counterexample"]), 1)

    def test_partial_notice_says_not_explained(self):
        llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("partial"),
                      answer_concept="定理で一部答えます。\n\n**ここからは、教科書で見つからなかった部分の補足です。**\n\n知識の文 KKK。")
        resp, _ = handle_turn({}, {"text": "テストの定理ってなに？", "prefs": {"inline_figures": False}},
                              deps(llm, UnitSearcherStub()))
        self.assertNotIn("知識の文 KKK", resp["text_md"])
        self.assertIn(SA.MSG_PARTIAL_TAIL, resp["notice"])

    def test_cite_all_end_to_end(self):
        answer = ("定理の項目で答えます〔根拠: 抜粋1〕。\n\n[[quote:1:2]]\n\n比が 0 でなければ必ず退化しません〔根拠: 抜粋1〕。"
                  "根拠の無い一般化はいつも成り立ちます。\n\n根拠: [1]")
        fake = {"checks": [{"id": "S1", "verdict": "entailed"}, {"id": "S2", "verdict": "not_entailed"}]}
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "all"}), \
                mock.patch("v2.thinkcall.json_obj", return_value=fake) as m:
            llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                          answer_concept=answer, concept_terms='{"terms": []}')
            resp, _ = handle_turn({}, {"text": "テストの定理ってなに？", "prefs": {"inline_figures": False}},
                                  deps(llm, UnitSearcherStub()))
        t = resp["text_md"]
        self.assertIn("定理の項目で答えます（定理9.1）。", t)
        self.assertNotIn("退化しません", t)
        self.assertNotIn("いつも成り立ちます", t)
        self.assertIn("> **教科書の原文**", t)
        self.assertNotIn("〔根拠", t)
        dbg = resp["debug"]["strict"]
        self.assertEqual(len(dbg["entail"]["dropped"]), 1)
        self.assertTrue(dbg["cite_dropped"])
        self.assertEqual(m.call_count, 1)  # 1 回答に 1 回

    def test_cite_all_regenerate_is_checked(self):
        answer = "定理の項目で答えます〔根拠: 抜粋1〕。\n\n根拠: [1]"
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "all"}), \
                mock.patch("v2.thinkcall.json_obj", return_value={"checks": [{"id": "S1", "verdict": "entailed"}]}):
            llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                          answer_concept=answer, concept_terms='{"terms": []}')
            _, st = handle_turn({}, {"text": "テストの定理ってなに？", "prefs": {"inline_figures": False}},
                                deps(llm, UnitSearcherStub()))
        self.assertIn("〔根拠: 抜粋1〕", st["last_answer"]["strict_cite"]["tagged"])
        seen = {}

        def rewrite(kw):
            seen["user"] = kw["messages"][1]["content"]
            return "短く言えます〔根拠: 抜粋1〕。根拠の無い一般化はいつも成り立ちます。必ず成り立ちます〔根拠: 抜粋1〕。"

        rows = {"checks": [{"id": "S1", "verdict": "entailed"}, {"id": "S2", "verdict": "not_entailed"}]}
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "all"}), \
                mock.patch("v2.thinkcall.json_obj", return_value=rows) as m:
            resp, _ = handle_turn(st, {"choice_id": "shorter", "prefs": {"inline_figures": False}},
                                  deps(FakeLLM(rewrite_shorter=rewrite), UnitSearcherStub()))
        self.assertIn("〔根拠: 抜粋1〕", seen["user"])  # 根拠の印のついた本文を書き直させる
        self.assertIn("短く言えます（定理9.1）。", resp["text_md"])
        self.assertNotIn("いつも成り立ちます", resp["text_md"])
        self.assertNotIn("必ず成り立ちます", resp["text_md"])
        self.assertEqual(m.call_count, 1)

    def test_conceptual_check_work_is_answered(self):
        # i285：「答えは双曲線だった。どこを見落とした？」は、データを求める定型の返事にせず説明する（strict のとき）
        q = "定理9.1 で比が負だから楕円だと思ったのに、答えは双曲線だった。どこを見落としてたの？"
        llm = FakeLLM(classify=classify_json(goal="check_work", has_concrete_object=False, search_query="テスト"),
                      answerable=_answerable("full"), answer_concept="判定は固有値の符号から見ます〔根拠: 抜粋1〕。",
                      answer_reason="判定は固有値の符号から見ます。", answer_procedure="判定は固有値の符号から見ます。",
                      concept_terms='{"terms": []}')
        resp, _ = handle_turn({}, {"text": q, "prefs": {"inline_figures": False}}, deps(llm, UnitSearcherStub()))
        self.assertEqual(resp["kind"], "answer")
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "0"}):
            resp2, _ = handle_turn({}, {"text": q}, deps(llm, UnitSearcherStub()))
        self.assertEqual(resp2["kind"], "short")  # 従来どおり

    def test_check_general_end_to_end_and_regenerate(self):
        answer = "定理の項目で答えます。比が 0 でなければ必ず退化しません。j は番号です。\n\n根拠: [1]"
        rows = {"checks": [{"id": "S1", "verdict": "skip"}, {"id": "S2", "type": "一般化", "verdict": "not_entailed"},
                           {"id": "S3", "verdict": "skip"}]}
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "1"}), \
                mock.patch("v2.thinkcall.json_obj", return_value=rows) as m:
            llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                          answer_concept=answer, concept_terms='{"terms": []}')
            resp, st = handle_turn({}, {"text": "テストの定理ってなに？", "prefs": {"inline_figures": False}},
                                   deps(llm, UnitSearcherStub()))
            self.assertEqual(m.call_count, 1)
            self.assertIn("定理の項目で答えます。", resp["text_md"])
            self.assertIn("j は番号です。", resp["text_md"])
            self.assertNotIn("退化しません", resp["text_md"])
            resp2, _ = handle_turn(st, {"choice_id": "shorter", "prefs": {"inline_figures": False}},
                                   deps(FakeLLM(rewrite_shorter="短く。いつでも成り立ちます。"), UnitSearcherStub()))
            self.assertEqual(m.call_count, 2)  # 書き直しも確かめる
        self.assertNotIn("成り立ちます", resp2["text_md"])

    def test_tiers_textbook_end_to_end(self):
        answer = "教科書では次のように述べられています。\n\n[[quote:1]]\n\n比が 0 なので $A$ は正則でないと言えます。\n\n根拠: [1]"
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search,tiers"}):
            llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                          answer_concept=answer, concept_terms='{"terms": []}')
            resp, st = handle_turn({}, {"text": "テストの小見出しの定理ってなに？", "prefs": {"inline_figures": False}},
                                   deps(llm, UnitSearcherStub()))
        self.assertEqual(resp["tier"], "textbook")
        kinds = [b["kind"] for b in resp["blocks"]]
        self.assertEqual(kinds[:2], ["quote", "model"])  # つなぎの文もモデルの文は確かめた段に入れない
        t = resp["text_md"]
        self.assertLess(t.index("> **教科書の原文**"), t.index(SA.TIER_AI_HEAD))
        self.assertIn("正則でない", t.split(SA.TIER_AI_HEAD)[1])
        self.assertFalse(resp["unverified_hidden"])
        self.assertIn("正則でない", st["last_answer"]["text_md"])  # 書き直しの元はモデルの説明だけ
        # 「もっと短く」：モデルの説明だけを書き直し、確かめた段は組み直す
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search,tiers"}):
            resp2, _ = handle_turn(st, {"choice_id": "shorter", "prefs": {"inline_figures": False}},
                                   deps(FakeLLM(rewrite_shorter="短い説明です。"), UnitSearcherStub()))
        self.assertEqual(resp2["tier"], "textbook")
        self.assertIn("> **教科書の原文**", resp2["text_md"])
        self.assertIn("短い説明です。", resp2["text_md"].split(SA.TIER_AI_HEAD)[1])

    def test_tiers_auto_quote_and_irrelevant_to_reference(self):
        # モデルが引用しなかった：判定の根拠の塊（抜粋 1）を確かめた段に引用する。問いと重ならない定義（抜粋 3）は参考へ
        answer = "定理の説明です。\n\n[[quote:3]]"
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search,tiers"}):
            llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                          answer_concept=answer, concept_terms='{"terms": []}')
            resp, _ = handle_turn({}, {"text": "テストの小見出しの定理ってなに？", "prefs": {"inline_figures": False}},
                                  deps(llm, UnitSearcherStub()))
        kinds = [b["kind"] for b in resp["blocks"]]
        self.assertEqual(kinds[0], "quote")
        self.assertEqual(resp["blocks"][0]["uid"], "X1")
        self.assertIn("reference", kinds)
        self.assertEqual(resp["tier"], "textbook")

    def test_tiers_outside_hides_model_explanation(self):
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search,tiers"}):
            llm = FakeLLM(classify=classify_json(goal="image", search_query="教科書に無い話"), answerable=_answerable("none"),
                          answer_concept="一般の知識の説明です。$x$ は必ず正です。", concept_terms='{"terms": []}')
            resp, st = handle_turn({}, {"text": "教科書に無い話ってなに？"}, deps(llm, UnitSearcherStub(score=0.45)))
        self.assertEqual(resp["tier"], "outside")
        self.assertIn(SA.MSG_OUTSIDE_BODY, resp["text_md"])
        self.assertNotIn("一般の知識", resp["text_md"])
        self.assertIn("一般の知識の説明です。", resp["unverified_explanation"])
        self.assertTrue(resp["unverified_hidden"])
        self.assertEqual(resp["chips"], [])
        self.assertEqual(resp["notice"], SA.MSG_OUTSIDE_NOTICE)

    def test_tiers_computed_with_counterexample(self):
        claim = {"claims": [{"claim": "a・b = a・c のとき b = c", "lead": True, "test": {"setup": [], "given": [], "check": ""}}]}
        built = {"setup": ["a = rand_vec(3)", "b = rand_vec(3)", "c = b + cross(a, rand_vec(3))"],
                 "given": ["dot(a, b) == dot(a, c)", "norm(a) != 0"], "check": "b == c"}
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search,tiers", "TUTOR_VERDICT": "1"}), \
                mock.patch("v2.verdict.judge", return_value=None):
            llm = FakeLLM(classify=classify_json(goal="reason", search_query="内積"), answerable=_answerable("none"),
                          verdict_extract=json.dumps(claim, ensure_ascii=False), counter_build=json.dumps(built, ensure_ascii=False),
                          answer_reason="いいえ、言えません。", concept_terms='{"terms": []}')
            resp, _ = handle_turn({}, {"text": "a・b=a・c なら両辺を a で割って b=c って言えるよね？"},
                                  deps(llm, UnitSearcherStub(score=0.45)))
        self.assertEqual(resp["tier"], "computed")
        self.assertIn(SA.MSG_COMPUTED, resp["text_md"])
        self.assertIn("verdict_code", [b["kind"] for b in resp["blocks"]])
        self.assertIn("いつも成り立つとは限りません", resp["text_md"])

    def test_off_by_default_keeps_old_behaviour(self):
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "0"}):
            llm = FakeLLM(classify=classify_json(goal="image", search_query="テスト"), answerable=_answerable("full"),
                          answer_concept="答えです。\n\n**よくある誤解**\n\n誤解の文。")
            resp, _ = handle_turn({}, {"text": "テストの定理ってなに？", "prefs": {"inline_figures": False}},
                                  deps(llm, UnitSearcherStub()))
        self.assertIn("誤解の文", resp["text_md"])
        self.assertNotIn("strict", resp["debug"])


class _JsonLLM:
    """llm.json だけを持つ偽物（反例の作り方の書き直し counter_build を返す）。"""

    def __init__(self, spec):
        self.spec = spec
        self.calls: list[str] = []

    def json(self, task, system, user, **kw):
        self.calls.append(task)
        return self.spec


class G1bTests(unittest.TestCase):
    """PoC の監査（audit_poc_g1strict_out）の不足への手当：定理の証明、問いごとの探し直し、つなぎの文、反例。"""

    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_theorem_gets_its_proof(self):
        units.set_data([
            {"uid": "P1", "kind": "定理", "section": "9.1　節", "subsection": "", "text": "**定理9.2** 主張の文．"},
            {"uid": "P2", "kind": "証明", "section": "9.1　節", "subsection": "", "text": "証明 証明の文．"},
            {"uid": "P3", "kind": "定義", "section": "9.1　節", "subsection": "", "text": "定義の文．"},
        ])
        out = SA.with_proofs([units.result("P1", 0.5), units.result("P3", 0.4)])
        self.assertEqual([r["uid"] for r in out], ["P1", "P2", "P3"])
        self.assertEqual([r["uid"] for r in SA.with_proofs([units.result("P3", 0.4)])], ["P3"])
        self.assertEqual(len(SA.with_proofs([units.result("P1", 0.5), units.result("P3", 0.4)], max_total=2)), 2)

    def test_research_queries_use_talk_asks(self):
        plan = {"asks": [{"text": "なぜ逆行列が無いか", "kind": "explain"}, {"text": "行列式", "kind": "compute"}]}
        self.assertEqual(SA.research_queries("元の質問", plan, "足りない所"), ["なぜ逆行列が無いか", "足りない所"])

    def test_bridge_keeps_only_cited_sentences(self):
        units.set_data(U)
        t = ("一部を答えます。\n\n[[bridge]]\n組み合わせると言えます〔根拠: [1]〕。一般の知識の文です。"
             "値は下の計算です。〔根拠: 計算〕\n\n**次の段**\n残る。")
        out, info = SA.bridge(t, _results(), True)
        self.assertIn("組み合わせると言えます（教科書 9.1「テストの小見出し」 定理9.1）。", out)
        self.assertIn("値は下の計算です（下の計算）。", out)
        self.assertNotIn("一般の知識の文", out)
        self.assertIn("[[quote:1]]", out)  # 根拠の抜粋が本文で引用されていなければ足す
        self.assertIn("**次の段**\n残る。", out)
        self.assertEqual(info["dropped"], ["一般の知識の文です。"])
        out2, _ = SA.bridge(t, _results(), False)  # 計算が無いのに「計算」を根拠にした文は消す
        self.assertNotIn("値は下の計算", out2)
        # 印が無ければ、根拠の印だけ消す
        self.assertEqual(SA.bridge("文です〔根拠: [1]〕。", _results(), False)[0], "文です。")

    def test_bridge_tag_survives_split_refs(self):
        # 説明を書く処理（generate.answer_text）は本文の [n] を消す。「抜粋n」の印はそのまま残り、つなぎの文が残る
        from v2.cite import split_refs

        units.set_data(U)
        raw = "答えます。\n\n[[bridge]]\n組み合わせると言えます。\n〔根拠: 抜粋1〕下の計算で分かります〔根拠: 計算〕。\n\n根拠: [1]"
        t, _ = split_refs(raw)
        out, info = SA.bridge(t, _results(), True)
        self.assertIn("組み合わせると言えます（教科書 9.1「テストの小見出し」 定理9.1）。", out)
        self.assertIn("下の計算で分かります（下の計算）。", out)
        self.assertEqual(info["dropped"], [])

    def test_judge_strict_note(self):
        from v2 import answerable as AJ

        class L:
            def json(self, task, system, user, **kw):
                self.system = system
                return {"verdict": "full", "support": [1], "missing": ""}

        units.set_data(U)
        llm = L()
        AJ.judge(llm, "質問", _results(), strict=True)
        self.assertIn("組み合わせれば答えが言えるとき", llm.system)
        AJ.judge(llm, "質問", _results())
        self.assertNotIn("組み合わせれば答えが言えるとき", llm.system)

    def test_counterexample_found_by_building_the_premise(self):
        # 取り出しの式で確かめられなかった（h016 は前提を作れず result=None。ここでは式なし）→ 書き直した式で反例
        weak = None
        built = {"setup": ["a = rand_vec(3)", "b = rand_vec(3)", "c = b + cross(a, rand_vec(3))"],
                 "given": ["dot(a, b) == dot(a, c)", "norm(a) != 0"], "check": "b == c"}
        llm = _JsonLLM(built)
        rows = SA.counterexamples(llm, "a・b=a・c なら b=c だよね？", [{"claim": "a・b = a・c のとき b = c", "test": weak}])
        self.assertEqual(llm.calls, ["counter_build"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(list(rows[0]["counter"]), ["a", "b", "c"])
        md = SA.counter_md(rows)
        self.assertIn("いつも成り立つとは限りません", md)
        self.assertIn("$a = (", md)

    def test_no_counterexample_is_not_yes(self):
        true_spec = {"setup": ["A = rand(2)"], "given": [], "check": "T(T(A)) == A"}
        rows = SA.counterexamples(_JsonLLM(true_spec), "転置の転置は元に戻るよね？",
                                  [{"claim": "転置の転置は元の行列", "test": true_spec}])
        self.assertEqual(rows, [])
        self.assertEqual(SA.counter_md(rows), "")

    def test_dropped_premise_rejected(self):
        # 「A が正則なら」を落とした作り方（正則でない A ができる）では反例を出さない
        spec = {"setup": ["A = rand(2)", "B = rand(2)", "C = rand(2)"], "given": ["A*B == A*C"], "check": "B == C"}
        llm = _JsonLLM(spec)
        self.assertEqual(SA.counterexamples(llm, "q", [{"claim": "A が正則なら AB = AC のとき B = C", "test": None}]), [])
        self.assertTrue(SA._keeps_premises("A が正則なら", {"setup": ["A = rand_inv(2)"], "given": []}))
        self.assertFalse(SA._keeps_premises("a が 0 でないとき", {"setup": ["a = rand_vec(3)"], "given": []}))

    def test_trivial_counterexample_rejected(self):
        self.assertTrue(SA._trivial({"a": "[[0], [0], [0]]", "b": "[[1], [2], [3]]"}))
        self.assertFalse(SA._trivial({"a": "[[1], [0], [0]]"}))


class G1cTests(unittest.TestCase):
    """PoC の検索の不足（g1_diag_retrieval）と、g1b の i285（数の無い質問に教科書の例題を学生の問題とみなした）への手当。"""

    UNITS = [
        {"uid": "N1", "kind": "定理", "section": "9.3　節", "subsection": "", "text": "**定理9.4** 主張の文．"},
        {"uid": "N2", "kind": "証明", "section": "9.3　節", "subsection": "", "text": "証明 証明の文．"},
        {"uid": "N3", "kind": "例題", "section": "9.3　節", "subsection": "", "text": "**例題9.5** 問題の文．"},
        {"uid": "N4", "kind": "解答", "section": "9.3　節", "subsection": "", "text": "解答 解答の文．"},
        {"uid": "N5", "kind": "説明", "section": "9.3　節", "subsection": "", "text": "式の説明 $p=q$ (9.7)\n\n続き．"},
    ]

    def setUp(self):
        units.set_data(self.UNITS)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_lookup_named_units_with_pairs(self):
        self.assertEqual([r["uid"] for r in SA.lookup("定理９．４ と 例題9.5 の関係は？")], ["N1", "N2", "N3", "N4"])
        self.assertEqual([r["uid"] for r in SA.lookup("(9.7)式 の意味は？")], ["N5"])
        self.assertEqual(SA.lookup("定理9.9 は？"), [])

    def test_merge_puts_named_first_without_duplicates(self):
        a, b, c = units.result("N1", 1.0), units.result("N3", 0.5), units.result("N5", 0.9)
        self.assertEqual([r["uid"] for r in SA.merge([a], [b, a], [c, b])], ["N1", "N3", "N5"])
        self.assertEqual(len(SA.merge([a], [b], [c], max_total=2)), 2)

    def test_concept_terms_clean(self):
        llm = _JsonLLM({"terms": ["余因子展開", "A=[1,2]", "x", "余因子展開", "行列式の性質"]})
        # 数・記号の入った語は数を除いて 2 字以上だけ残す（「A=[1,2]」→「A」は短いので捨てる）、重複は 1 つ
        self.assertEqual(SA.concept_terms(llm, "q"), ["余因子展開", "行列式の性質"])

    def test_unfounded_example_and_judgement_dropped(self):
        t = ("判定は |A| の符号も見ます。例題9.5 の答えは楕円なので、結論自体は合っていました。"
             "あなたの判定は偶然合っていたのです。\n\n> 引用の中の例題9.5 は残る。\n\n一般には固有値の符号で決まります。")
        out, rem = SA.drop_unfounded(t, "どこを見落としてたの？", judge_ok=False)
        self.assertNotIn("例題9.5 の答え", out)
        self.assertNotIn("偶然", out)
        self.assertIn("> 引用の中の例題9.5 は残る。", out)
        self.assertIn("一般には固有値の符号で決まります。", out)
        self.assertEqual(len(rem), 2)
        # 学生が例題を名指ししたなら、その例題の話は残す。判定（数の計算・はい・いいえ）があれば正誤の文も残す
        out2, rem2 = SA.drop_unfounded("例題9.5 では結論自体は合っていました。", "例題９．５ で合ってる？", judge_ok=True)
        self.assertEqual(rem2, [])

    def test_why_question_gets_bridge_instruction(self):
        from v2 import turn as TT

        blocks = TT._strict_blocks(frozenset({"quote"}), {"asks": [{"text": "なぜ逆行列が無いか", "kind": "explain"}]},
                                   [units.result("N1", 1.0)], False, "なんで？")
        self.assertTrue(any("[[bridge]]" in b for b in blocks))
        blocks2 = TT._strict_blocks(frozenset({"quote"}), None, [units.result("N1", 1.0)], False, "定理の意味は？")
        self.assertFalse(any("[[bridge]]" in b for b in blocks2))


class G1dTests(unittest.TestCase):
    """PoC g1c の h062：証明の見出しの取り違え、教科書の式の誤り（正誤表）、聞かれていない計算の例。"""

    UNITS = [
        {"uid": "R1", "kind": "定理", "section": "9.4　節", "subsection": "", "text": "**定理9.8** 主張の文．"},
        # 証明の先頭に別の定理の番号がある（塊の番号の読み取りはこちらを拾う）
        {"uid": "R2", "kind": "証明", "section": "9.4　節", "subsection": "",
         "text": "証明 **定理9.1** を使う．$x = 1$ とおくと $$p = \\begin{vmatrix}a & b \\\\ c & d\\end{vmatrix}$$ となる．"},
        {"uid": "R3", "kind": "証明", "section": "9.4　節", "subsection": "", "text": "証明 単独の証明．"},
    ]

    def setUp(self):
        units.set_data(self.UNITS)
        cite.set_index({"entities": {}, "labels": []})
        import tempfile

        self.tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        self.tmp.close()
        self.env = mock.patch.dict(os.environ, {"TUTOR_ERRATA_FILE": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        os.unlink(self.tmp.name)
        units.set_data(None)
        cite.set_index(None)

    def _write(self, status, sha=None):
        import hashlib

        seg = "$$p = \\begin{vmatrix}a & b \\\\ c & d\\end{vmatrix}$$"
        ent = {"uid": "R2", "math_index": 1, "latex": "$$p = \\begin{vmatrix}a & c \\\\ b & d\\end{vmatrix}$$",
               "orig_sha1": sha or hashlib.sha1(seg.encode("utf-8")).hexdigest(), "status": status}
        with open(self.tmp.name, "w", encoding="utf-8") as f:
            json.dump({"entries": [ent]}, f)

    def test_proof_label_from_theorem(self):
        self.assertEqual(SA.proof_label("R2"), "定理9.8 の証明")
        self.assertIsNone(SA.proof_label("R3"))  # 直前が定理でない
        self.assertIsNone(SA.proof_label("R1"))
        r = SA.prepare([units.result("R1", 0.9), units.result("R2", 0.9)])
        self.assertEqual(cite.place(cite.locate(r[1])), "9.4「節」 定理9.8 の証明")
        q: dict = {}
        t, _ = SA.bind("[[quote:2]]", r, q)
        self.assertIn("定理9.8 の証明", SA.render(t, q))

    def test_pending_errata_not_applied(self):
        self._write("pending")
        r = SA.prepare([units.result("R2", 0.9)])
        self.assertIn("a & b", r[0]["content"])
        self.assertFalse(r[0].get("errata"))

    def test_approved_errata_applied_with_note(self):
        self._write("approved")
        r = SA.prepare([units.result("R2", 0.9)])
        self.assertIn("a & c", r[0]["content"])
        self.assertIn("$x = 1$", r[0]["content"])  # ほかの式は変えない
        self.assertTrue(r[0]["errata"])
        q: dict = {}
        t, _ = SA.bind("[[quote:1]]", r, q)
        self.assertIn(SA.MSG_ERRATA, SA.render(t, q))
        # 2 回当てても二重に直さない
        self.assertEqual(SA.prepare(r)[0]["content"], r[0]["content"])

    def test_errata_skipped_when_unit_changed(self):
        self._write("approved", sha="0" * 40)
        self.assertFalse(SA.prepare([units.result("R2", 0.9)])[0].get("errata"))

    def test_shipped_errata_file_is_pending(self):
        # 同梱の正誤表は先生の承認待ち（承認されるまで当てない）
        self.env.stop()
        try:
            self.assertEqual(SA.errata(), {})
        finally:
            self.env.start()

    def test_asks_example(self):
        self.assertFalse(SA.asks_example("ブロック行列の定理が転置で出せるのはなんで？"))
        self.assertTrue(SA.asks_example("具体例で見せて"))


class CiteAllTests(unittest.TestCase):
    """すべての文に根拠（cite_all）：PoC g1d の h113（教科書に答えがあると判定された回答の、モデルのつなぎの文の一般化の誤り）。"""

    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_switch_includes_cite_all(self):
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "all"}):
            self.assertIn("cite_all", SA.parts())
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "1"}):  # 既定の部分には入れない（PoC g1f：不足 5 → 14）
            self.assertNotIn("cite_all", SA.parts())
            self.assertIn("check_general", SA.parts())
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote"}):
            self.assertNotIn("cite_all", SA.parts())

    def test_connective(self):
        self.assertTrue(SA.connective("下の計算のとおりです。"))
        self.assertTrue(SA.connective("教科書では次のように述べられています。"))
        self.assertFalse(SA.connective("比が 0 でなければ曲線は退化しません。"))
        self.assertFalse(SA.connective("$A$ は正則です。"))
        self.assertFalse(SA.connective("必ず楕円になります。"))

    def test_filter_drops_untagged_claims(self):
        t = ("定理で答えます〔根拠: 抜粋1〕。比が 0 でなければ曲線は退化しません。\n\n$$x = y$$\n\n"
             "下の計算のとおりです。値は下に出ます〔根拠: 計算〕。番号の違う根拠です〔根拠: 抜粋9〕。\n\n[[quote:qa]]\n\n**見出し**")
        out, info = SA.cite_filter(t, _results(), True)
        self.assertIn("定理で答えます〔根拠: 抜粋1〕。", out)
        self.assertNotIn("退化しません", out)
        self.assertNotIn("$$x = y$$", out)  # 直前の文を消したので、その式も出さない
        self.assertIn("下の計算のとおりです。", out)
        self.assertIn("値は下に出ます〔根拠: 計算〕。", out)
        self.assertNotIn("抜粋9", out)
        self.assertIn("[[quote:qa]]", out)
        self.assertIn("**見出し**", out)
        out2, _ = SA.cite_filter("値は下に出ます〔根拠: 計算〕。", _results(), False)  # 計算が無い
        self.assertEqual(out2, "")
        out3, _ = SA.cite_filter("いいえ、正しくありません。逆行列が無いからです。", _results(), False, keep_first=True)
        self.assertEqual(out3, "いいえ、正しくありません。")

    def test_entail_drops_not_entailed_and_unsure(self):
        t = "定理で言えます〔根拠: 抜粋1〕。必ず楕円です〔根拠: 抜粋1〕。たぶんこうです〔根拠: 抜粋3〕。返事の無い文です〔根拠: 計算〕。"
        fake = {"checks": [{"id": "S1", "verdict": "entailed"}, {"id": "S2", "verdict": "not_entailed"},
                           {"id": "S3", "verdict": "unsure"}]}
        with mock.patch("v2.thinkcall.json_obj", return_value=fake) as m:
            out, info = SA.entail(object(), "q", _results(), "計算の結果", t)
        self.assertEqual(out, "定理で言えます〔根拠: 抜粋1〕。")
        self.assertEqual([d["verdict"] for d in info["dropped"]], ["not_entailed", "unsure", "missing"])
        user = m.call_args.args[3]
        self.assertIn("抜粋1:", user)
        self.assertIn("抜粋3:", user)
        self.assertIn("計算の結果", user)
        self.assertEqual(m.call_args.kwargs.get("effort"), "low")

    def test_entail_failure_drops_only_generalisations(self):
        t = "定理で言えます〔根拠: 抜粋1〕。比が 0 でなければ退化しません〔根拠: 抜粋1〕。"
        with mock.patch("v2.thinkcall.json_obj", return_value=None):
            out, info = SA.entail(object(), "q", _results(), "", t)
        self.assertTrue(info["failed"])
        self.assertEqual(out, "定理で言えます〔根拠: 抜粋1〕。")

    def test_finalize_tags_labels_and_quotes(self):
        q: dict = {}
        t, _ = SA.bind("[[quote:1]]", _results(), q)
        out = SA.finalize_tags(t + "\n\n定理で言えます〔根拠: 抜粋1〕。定義から言えます〔根拠: 抜粋3〕。値です〔根拠: 計算〕。",
                               _results(), q)
        self.assertIn("定理で言えます（定理9.1）。", out)
        self.assertIn("値です（下の計算）。", out)
        self.assertIn("[[quote:3]]", out)  # 根拠の抜粋 3 は引用されていないので足す
        self.assertNotIn("[[quote:1]]", out)  # 1 は引用済み


class CycleSixCodexTests(unittest.TestCase):
    """Codex の案（codex_cycle_proposal.md）：含意の根拠の箇所、2 次曲線の符号の表、依存する文、書き直しの経路、反証だけの判定。"""

    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_conic_table(self):
        # h113：「k が 0 でなければ退化しない」は、λ1, λ2, k が同じ符号（x² + y² + 1 = 0）で図形が無いので誤り
        self.assertFalse(SA.conic_check({"conds": ["k_nonzero"], "kind": "nondegenerate"}))
        self.assertFalse(SA.conic_check({"conds": ["lam_nonzero", "k_nonzero"], "kind": "nondegenerate"}))
        self.assertTrue(SA.conic_check({"conds": ["lam_opposite", "k_nonzero"], "kind": "hyperbola"}))
        self.assertTrue(SA.conic_check({"conds": ["lam_same", "k_same_as_lam"], "kind": "empty"}))
        self.assertTrue(SA.conic_check({"conds": ["lam_same", "k_opposite_lam"], "kind": "ellipse"}))
        self.assertFalse(SA.conic_check({"conds": ["lam_same"], "kind": "ellipse"}))
        self.assertTrue(SA.conic_check({"conds": ["lam_same", "k_zero"], "kind": "point"}))
        self.assertIsNone(SA.conic_check({"conds": ["unknown"], "kind": "ellipse"}))
        self.assertIsNone(SA.conic_check(None))

    def _entail(self, text, rows, asks=None):
        with mock.patch("v2.thinkcall.json_obj", return_value={"checks": rows}):
            return SA.entail(object(), "q", _results(), "", text, asks=asks)

    def test_implication_needs_where(self):
        t = "P のとき必ず Q です〔根拠: 抜粋1〕。R のとき S です〔根拠: 抜粋1〕。"
        out, info = self._entail(t, [
            {"id": "S1", "type": "一般化", "premise": "P", "where": "", "verdict": "entailed"},
            {"id": "S2", "type": "定理の適用", "premise": "R", "where": "抜粋1 の (2)", "verdict": "entailed"}])
        self.assertEqual(out, "R のとき S です〔根拠: 抜粋1〕。")
        self.assertEqual(info["dropped"][0]["verdict"], "no_where")

    def test_conic_claim_dropped_by_table_even_if_entailed(self):
        t = "比が 0 でなければ退化しません〔根拠: 抜粋1〕。"
        out, info = self._entail(t, [{"id": "S1", "type": "一般化", "premise": "k ≠ 0", "where": "抜粋1",
                                      "conic": {"conds": ["k_nonzero"], "kind": "nondegenerate"}, "verdict": "entailed"}])
        self.assertEqual(out, "")
        self.assertEqual(info["dropped"][0]["verdict"], "conic_table")

    def test_dependent_sentences_dropped_and_empty_asks(self):
        t = "前提の文です〔根拠: 抜粋1〕。それを使う文です〔根拠: 抜粋1〕。別の問いの文です〔根拠: 抜粋3〕。"
        out, info = self._entail(t, [
            {"id": "S1", "verdict": "not_entailed", "ask": 1},
            {"id": "S2", "verdict": "entailed", "ask": 1, "depends_on": ["S1"]},
            {"id": "S3", "verdict": "entailed", "ask": 2}], asks=["理由", "定義"])
        self.assertEqual(out, "別の問いの文です〔根拠: 抜粋3〕。")
        self.assertEqual([d["verdict"] for d in info["dropped"]], ["not_entailed", "depends_on_dropped"])
        self.assertEqual(info["empty_asks"], ["理由"])

    def test_verdict_falsify_only(self):
        from v2 import verdict as V

        claims = [{"claim": "主張", "lead": True, "test": {"setup": [], "given": [], "check": "1 == 1"}}]
        with mock.patch("v2.claim_test.test_claims", return_value=[{"result": True, "trials": 8}]), \
                mock.patch.object(V, "judge", return_value=None):
            self.assertEqual(V.decide(None, "q", claims)[0]["verdict"], "true")  # 従来（strict でない）は変えない
            self.assertIsNone(V.decide(None, "q", claims, falsify_only=True)[0]["verdict"])
        with mock.patch("v2.claim_test.test_claims", return_value=[{"result": False, "trials": 1}]), \
                mock.patch.object(V, "judge", return_value=None):
            self.assertEqual(V.decide(None, "q", claims, falsify_only=True)[0]["verdict"], "false")


    def test_verdict_agreeing_false_shows_counterexample(self):
        """LMS の確認：モデルも「いいえ」でコードが反例を見つけたとき、コードの判定として反例の組を画面に出す。"""
        from v2 import verdict as V

        claims = [{"claim": "det(A+B) = det A + det B", "lead": True,
                   "test": {"setup": ["A = rand(2)", "B = rand(2)"], "given": [], "check": "det(A+B) == det(A) + det(B)"}}]
        code = [{"result": False, "trials": 1, "counter": {"A": "[[1, 0], [0, 1]]", "B": "[[1, 0], [0, 1]]"}}]
        with mock.patch("v2.claim_test.test_claims", return_value=code), \
                mock.patch.object(V, "judge", return_value=[{"verdict": "false", "reason": "モデルの理由"}]):
            row = V.decide(None, "q", claims)[0]
        self.assertEqual((row["verdict"], row["by"]), ("false", "code"))
        md = SA.verdict_md([row])
        self.assertTrue(md.startswith("「det(A+B) = det A + det B」は、いつも成り立つとは限りません。"))  # 「いいえ。」で始めない
        self.assertIn("$A = \\begin{pmatrix}1 & 0 \\\\ 0 & 1\\end{pmatrix}$", md)
        self.assertNotIn("モデルの理由", md)
        # 乱数で作った組でなければ（質問の行列そのもの）、反例とは呼ばない
        row2 = {**row, "claim": "A は対角化できる", "test": {"setup": ["A = Matrix([[1, 1], [0, 1]])"]}}
        self.assertEqual(SA.verdict_md([row2]), "「A は対角化できる」は成り立ちません（システムが計算して確かめました）。")
        # モデルが「はい」なら、これまでどおりモデルの判定（既定）
        with mock.patch("v2.claim_test.test_claims", return_value=code), \
                mock.patch.object(V, "judge", return_value=[{"verdict": "true", "reason": "r"}]):
            self.assertEqual(V.decide(None, "q", claims)[0]["by"], "model")

class CodeCalcTests(unittest.TestCase):
    """PoC g1e の i062・i042：分解の計算が「質問に無い式」として捨てられ、答えの値が出なかった問いを、質問の式だけからコードで計算する。"""

    def test_matrix_equality(self):
        t = SA.matrix_equality("[[p+2,1],[0,q]] と [[5,1],[0,−2]] が等しいとき p, q は？")
        self.assertIn("p = 3", t.answer)
        self.assertIn("q = -2", t.answer)
        self.assertEqual(t.steps[0]["ops"], ["p + 2 = 5", "q = -2"])
        self.assertIsNone(SA.matrix_equality("[[p,2],[0,q]] と [[5,1],[0,−2]] が等しいとき p, q は？"))  # 成分が合わない
        self.assertIsNone(SA.matrix_equality("[[1,2],[3,4]] の行列式は？"))

    def test_line_to_planes(self):
        t = SA.line_to_planes("直線 (x+2)/3=(y−1)/(−2)=z/4 はどの 2 平面の交線？")
        self.assertIn("2 x + 3 y + 1 = 0", t.answer)
        self.assertIn("2 y + z - 2 = 0", t.answer)  # 2 つ目の式もある
        self.assertEqual(t.steps[1]["ops"][1], "2y + z - 2 = 0")
        self.assertIsNone(SA.line_to_planes("x=y の直線"))

    def test_code_calcs_fill_uncovered_compute_asks(self):
        from v2 import turn as TT

        plan = {"asks": [{"text": "意味", "kind": "explain"}, {"text": "p と q の値", "kind": "compute"}],
                "done": [], "uncovered": [1]}
        q = "[[p+2,1],[0,q]] と [[5,1],[0,−2]] が等しいなら p と q は？"
        self.assertEqual([i for i, _ in SA.code_calcs(q, plan)], [1])
        ctx = TT.Ctx(TT.new_state(), TT.Deps())
        p2 = TT._strict_code_calcs(ctx, q, plan)
        self.assertEqual(p2["uncovered"], [])
        self.assertIn("p = 3", PLblocks(p2))
        self.assertEqual(plan["uncovered"], [1])  # 元の分解は変えない


def PLblocks(plan):
    from v2 import plan as PL

    return PL.blocks(plan)


class CheckGeneralTests(unittest.TestCase):
    """check_general：一般化・条件の言い切りの文だけを確かめる（cite_all は PoC g1f で正しい文まで消して不足が増えた）。"""

    def _run(self, text, rows, asks=None):
        with mock.patch("v2.thinkcall.json_obj", return_value=None if rows is None else {"checks": rows}) as m:
            out, info = SA.check_general(object(), "q", "抜粋の文", "計算の結果", text, asks=asks)
        return out, info, m

    def test_skipped_without_generalisations(self):
        t = "j はベクトルの番号です。この行列の固有値は下の計算のとおりです。"
        out, info, m = self._run(t, [])
        self.assertEqual(out, t)
        self.assertFalse(info["called"])
        self.assertEqual(m.call_count, 0)

    def test_only_generalisations_dropped(self):
        t = ("固有値の符号を見ます。比が 0 でなければ必ず退化しません。だから楕円か双曲線です。"
             "j はベクトルの番号です。\n\n[[quote:qa]]")
        rows = [{"id": "S1", "type": "その他", "verdict": "skip"},
                {"id": "S2", "type": "一般化", "premise": "比 ≠ 0", "where": "抜粋",
                 "conic": {"conds": ["k_nonzero"], "kind": "nondegenerate"}, "verdict": "entailed"},
                {"id": "S3", "type": "その他", "depends_on": ["S2"], "verdict": "skip"},
                {"id": "S4", "type": "その他", "verdict": "not_entailed"}]  # 一般化でない文は判定を見ない
        out, info, m = self._run(t, rows)
        self.assertEqual(m.call_count, 1)
        self.assertIn("固有値の符号を見ます。", out)
        self.assertIn("j はベクトルの番号です。", out)
        self.assertNotIn("退化しません", out)
        self.assertNotIn("楕円か双曲線", out)  # 消した一般化を前提にした文
        self.assertIn("[[quote:qa]]", out)
        self.assertEqual([d["verdict"] for d in info["dropped"]], ["conic_table", "depends_on_dropped"])

    def test_checker_typed_generalisation_is_checked(self):
        t = "定義の言い換えです。二つは同じものです。"
        rows = [{"id": "S1", "type": "その他", "verdict": "skip"},
                {"id": "S2", "type": "一般化", "verdict": "not_entailed"}]
        with mock.patch("v2.thinkcall.json_obj", return_value={"checks": rows}):
            # 言葉で見つかる一般化が無ければ呼ばない（確かめ役の型付けは、呼んだときだけ効く）
            out, info = SA.check_general(object(), "q", "", "", t)
        self.assertEqual(out, t)
        t2 = t + "必ずそうなります。"
        rows2 = rows + [{"id": "S3", "type": "一般化", "where": "抜粋", "verdict": "entailed"}]
        out2, info2, _ = self._run(t2, rows2)
        self.assertEqual(out2, "定義の言い換えです。必ずそうなります。")

    def test_failure_drops_only_flagged(self):
        out, info, _ = self._run("j は番号です。必ず楕円です。", None)
        self.assertTrue(info["failed"])
        self.assertEqual(out, "j は番号です。")

    def test_empty_ask_reported(self):
        out, info, _ = self._run("必ず楕円です。j は番号です。", [
            {"id": "S1", "type": "一般化", "where": "", "premise": "", "verdict": "entailed", "ask": 1},
            {"id": "S2", "type": "その他", "verdict": "skip", "ask": 2}], asks=["理由", "番号"])
        self.assertEqual(info["dropped"][0]["verdict"], "no_where")
        self.assertEqual(info["empty_asks"], ["理由"])


class OrientationAndMethodTests(unittest.TestCase):
    """PoC g1g：i215 の行の和・列の和と足す向きの取り違え（コードの反例）、h055・h112 の名指しされたやり方。"""

    def test_sum_op_table(self):
        self.assertTrue(SA.sum_op_ok("列", "行"))  # 列の和がそろう → 行を足すと共通因子
        self.assertTrue(SA.sum_op_ok("行", "列"))
        self.assertFalse(SA.sum_op_ok("行", "行"))
        self.assertFalse(SA.sum_op_ok("列", "列"))

    def test_orientation_across_list_items(self):
        t = ("手順です。\n\n1. 各行（または各列）の和がそろうかを見る。\n2. そろう場合は、すべての行を1行目に足す。\n"
             "3. 共通因子をくくり出す。")
        out, rem = SA.orientation_check(t)
        self.assertEqual(rem, ["2. そろう場合は、すべての行を1行目に足す。"])
        self.assertIn("1. 各行（または各列）の和", out)
        self.assertIn("3. 共通因子", out)
        ok = "各列の和が等しいので、すべての行を1行目に足すと共通因子が出ます。"
        self.assertEqual(SA.orientation_check(ok), (ok, []))
        bad = "各行の和が等しいので、すべての行を1行目に足すと共通因子が出ます。"
        self.assertEqual(SA.orientation_check(bad)[1], [bad])
        self.assertEqual(SA.orientation_check("行や列を足し引きして共通因子を作ります。")[1], [])  # 和の話が無い

    def test_general_triggers_include_conditional_case(self):
        self.assertTrue(SA._GENERAL_WIDE.search("そろう場合は、行を足します。"))
        self.assertTrue(SA._GENERAL_WIDE.search("0 のときは解なしです。"))
        self.assertFalse(SA._GENERAL_WIDE.search("この場合、行を足します。"))

    def test_honours(self):
        T = type("T", (), {})
        t = T()
        t.answer, t.method, t.why = "答え", "1行目で余因子展開します。", ""
        t.steps = [{"label": "1行目で展開する", "ops": []}]
        self.assertTrue(SA.honours(t, "1行目で展開するやり方で"))
        self.assertFalse(SA.honours(t, "2行目で展開するやり方で"))
        self.assertFalse(SA.honours(t, "サラスの方法で"))
        self.assertIsNone(SA.honours(t, "行列式は？"))

    def test_method_calc_recovers_rejected_and_retargets(self):
        q = "定義どおり1行目で展開するやり方で |[[0,3,1],[2,−1,4],[1,2,0]]| を出す手順を見せて"
        plan = {"asks": [{"text": "1行目で展開するやり方で行列式を出す手順", "kind": "compute"}], "calcs": [],
                "rejected": [{"tool": "matrix_op", "args": {"operation": "det", "A": [[0, 3, 1], [2, -1, 4], [1, 2, 0]],
                                                            "method": "cofactor"}, "why": "not_the_asked_quantity"}],
                "done": [], "uncovered": [0]}
        got = SA.code_calcs(q, plan)
        self.assertEqual(len(got), 1)
        self.assertIn("17", got[0][1].answer)
        self.assertTrue(SA.honours(got[0][1], plan["asks"][0]["text"]))
        q2 = "x²−4y²+6x+8y+1=0 はどんな曲線？平方完成してみて"
        plan2 = {"asks": [{"text": "平方完成による標準形", "kind": "compute"}],
                 "calcs": [{"tool": "conic_equation", "args": {"equation": "x^2-4y^2+6x+8y+1=0", "what": "diagonalize"}}],
                 "rejected": [], "done": [], "uncovered": [0]}
        t2 = SA.code_calcs(q2, plan2)[0][1]
        self.assertIn("平方完成", t2.method)
        self.assertNotIn(SA.MSG_OTHER_METHOD, t2.method)
        # 名指しの行で展開していなければ、別の方法で求めたと書き添える
        plan4 = {**plan, "asks": [{"text": "3行目で展開するやり方で行列式を出す手順", "kind": "compute"}]}
        t4 = SA.code_calcs(q.replace("1行目", "3行目"), plan4)[0][1]
        self.assertIn(SA.MSG_OTHER_METHOD, t4.method)
        # 質問に無い数を入れた計算は使わない
        plan3 = {**plan, "rejected": [{**plan["rejected"][0], "args": {**plan["rejected"][0]["args"], "A": [[9, 9, 9], [1, 2, 3], [4, 5, 6]]}}]}
        self.assertEqual(SA.code_calcs(q, plan3), [])


class VerifyDeleteAndVerdictTests(unittest.TestCase):
    """PoC g1h の i285：確かめの誤った指摘による書き直しが誤りを持ち込んだ。strict では指摘された文を消すだけにし、
    数の無い質問で学生の結果の正誤を言う判定はコードの判定だけにする。2 次曲線の分類の考えは符号の表で確かめる。"""

    def test_judgement_with_parenthesis_dropped(self):
        t = "結論から言うと、あなたの判定（楕円）は正しく、双曲線にはなりません。固有値の符号で種類が決まります。"
        out, rem = SA.drop_unfounded(t, "どこを見落としてたの？", judge_ok=False)
        self.assertEqual(out, "固有値の符号で種類が決まります。")
        self.assertEqual(len(rem), 1)

    def test_about_result(self):
        self.assertTrue(SA.about_result("学生の判定（楕円）は正しい"))
        self.assertTrue(SA.about_result("答えは双曲線だったのは誤り"))
        self.assertFalse(SA.about_result("1 行目で展開すると a11ã11 − a12ã12 + a13ã13 になる"))

    def test_strict_verdicts(self):
        from v2 import turn as TT

        ctx = TT.Ctx(TT.new_state(), TT.Deps())
        rows = [{"claim": "|Ã|/|A| が負なら楕円になる", "verdict": "true", "by": "model"},
                {"claim": "学生の判定（楕円）は正しい", "verdict": "true", "by": "model"},
                {"claim": "AB と BA は一般に等しくない", "verdict": "true", "by": "model"}]
        conic = {"conds": ["k_neg"], "kind": "ellipse"}  # |A| < 0（固有値が異符号）なら双曲線なので誤り
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "1"}), \
                mock.patch.object(SA, "conic_claim", side_effect=lambda llm, c: conic if "楕円になる" in c else None):
            out = TT._strict_verdicts(ctx, "定理B.1 で比が負だから楕円だと思った。どこを見落とした？", None, rows)
        self.assertEqual((out[0]["verdict"], out[0]["by"]), ("false", "code_table"))
        self.assertIsNone(out[1]["verdict"])  # 数の無い質問で、学生の結果の正誤（モデルの判定）は使わない
        self.assertEqual(out[2]["verdict"], "true")  # 一般の規則の判定はそのまま

    @mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "asks,quote,apply,outside,search", "TUTOR_PLAN": "0",
                                  "TUTOR_VERIFY": "1", "TUTOR_VERDICT": "0", "TUTOR_CONTRAST": "0"})
    def test_verify_flags_are_deleted_not_rewritten(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})
        try:
            flags = [{"quote": "誤った理由の文です。", "why": "根拠と違う"}]
            with mock.patch("v2.verify_claims.check_all", return_value=(flags, {})) as m:
                llm = FakeLLM(classify=classify_json(goal="reason", search_query="テスト"), answerable=_answerable("full"),
                              answer_reason="正しい文です。誤った理由の文です。残る文です。", concept_terms='{"terms": []}')
                resp, _ = handle_turn({}, {"text": "テストの定理はなぜ成り立つ？", "prefs": {"inline_figures": False}},
                                      deps(llm, UnitSearcherStub()))
            self.assertEqual(m.call_count, 1)
            self.assertEqual(llm.tasks().count("answer_reason"), 1)  # 書き直さない
            self.assertNotIn("誤った理由の文", resp["text_md"])
            self.assertIn("正しい文です。", resp["text_md"])
            self.assertEqual(resp["debug"]["verify_claims"]["mode"], "delete")
        finally:
            units.set_data(None)
            cite.set_index(None)


class BridgeTagFormsTests(unittest.TestCase):
    """つなぎの文の根拠の印の書き方の揺れ（PoC g1e・g1g・g1h の記録で、印の無い文として消えた形）。"""

    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_parse_variants(self):
        R = _results()
        cases = {
            "文です〔根拠: 抜粋1〕。": ([1], False),
            "文です〔根拠: 抜粋1, 抜粋3〕。": ([1, 3], False),
            "文です〔根拠：抜粋1、3〕。": ([1, 3], False),
            "文です〔根拠: 抜粋3、計算〕。": ([3], True),
            "文です（根拠：[1]）。": ([1], False),
            "文です(根拠: [1, 3])。": ([1, 3], False),
            "根拠: [1, 3]": ([1, 3], False),
            "文です［根拠：定理9.1］。": ([1], False),
            "文です〔根拠: 例題9.1、計算〕。": ([2], True),
        }
        for src, (refs, calc) in cases.items():
            clean, r, c, had, _lead = SA.parse_tags(src, R)
            self.assertTrue(had, src)
            self.assertEqual((r, c), (refs, calc), src)
            self.assertNotIn("根拠", clean, src)

    def test_trailing_line_tags_the_paragraph(self):
        # i275：段落のあとに「根拠: [1, 2]」の行だけを書いた（導出の文 6 つが消えていた）
        t = "答えます。\n\n[[bridge]]\n一つ目の導出です。二つ目の導出です。\n根拠: [1, 3]\n\n**次**\n残る。"
        out, info = SA.bridge(t, _results(), False)
        self.assertIn("一つ目の導出です（教科書", out)
        self.assertIn("二つ目の導出です（教科書", out)
        self.assertEqual(info["recovered"], 2)
        self.assertNotIn("根拠", out)

    def test_tag_after_period_belongs_to_previous_sentence(self):
        t = "[[bridge]]\n前の文です。〔根拠: 抜粋1〕根拠の無い文です。"
        out, info = SA.bridge(t, _results(), False)
        self.assertIn("前の文です（教科書", out)
        self.assertNotIn("根拠の無い文", out)

    def test_leading_tag_style(self):
        # h021・h053：段落の文がすべて印で始まる書き方
        t = "[[bridge]]\n〔根拠: 抜粋1〕一つ目です。〔根拠: 定理9.1〕二つ目です。印の無い文です。[[/bridge]]"
        out, info = SA.bridge(t, _results(), False)
        self.assertIn("一つ目です（教科書", out)
        self.assertIn("二つ目です（教科書", out)
        self.assertNotIn("印の無い文", out)
        self.assertNotIn("/bridge", out)

    def test_split_refs_keeps_tags_in_strict(self):
        from v2.cite import split_refs

        raw = "答えます。\n\n[[bridge]]\n導出です（根拠：[1]）。\n根拠: [1]"
        kept, nums = split_refs(raw, keep_tags=True)
        self.assertIn("（根拠：[1]）", kept)
        self.assertIn("根拠: [1]", kept)  # つなぎの段落があるときは、根拠の行も段落の根拠として残す
        self.assertEqual(nums, [1])
        plain, _ = split_refs(raw)  # 従来どおり
        self.assertNotIn("[1]", plain)
        out, _ = SA.bridge(kept, _results(), False)
        self.assertIn("導出です（教科書", out)
        self.assertNotIn("根拠", out)


class TiersTests(unittest.TestCase):
    """信頼の段（tiers）：確かめた段には引用・計算・コードの判定・つなぎの言葉だけ。モデルの説明は消さずに後ろへ。"""

    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_default_includes_tiers(self):
        with mock.patch.dict(os.environ, {"TUTOR_STRICT_ANSWER": "1"}):
            self.assertIn("tiers", SA.parts())

    def test_quote_relevance(self):
        q = {"kind": "定理", "where": "9.1「テストの小見出し」 定理9.1", "md": "**定理9.1**　**零因子** の性質．"}
        self.assertTrue(SA.quote_relevant(q, "定理9.1 はなぜ成り立つ？"))  # 番号
        self.assertTrue(SA.quote_relevant(q, "零因子ってなに？"))  # 太字の語
        self.assertTrue(SA.quote_relevant(q, "テストの小見出しの話"))  # 節の名前
        self.assertFalse(SA.quote_relevant(q, "固有値の求め方は？"))  # 当てはまらない定理
        self.assertFalse(SA.quote_relevant({**q, "kind": "説明"}, "固有値の求め方は？"))  # 種類を問わず重なりを見る
        self.assertTrue(SA.quote_relevant(q, "固有値の求め方は？", question="定理9.1 を使って"))  # 学生が番号を書いた

    def test_split_and_assemble(self):
        quotes = {"qa": {"uid": "X1", "kind": "定理", "where": "w", "md": "原文"},
                  "qb": {"uid": "X3", "kind": "定義", "where": "w2", "md": "別の原文"}}
        text = ("教科書では次のように述べられています。\n\n[[quote:qa]]\n\n$A$ は正則なので逆行列があります。\n\n"
                "$$x = 1$$\n\n[[quote:qb]]\n\n[[fig:F12]]")
        verified, model, reference = SA.split_model(text, quotes, {"qa"})
        self.assertEqual([v["kind"] for v in verified], ["connective", "quote", "figure"])
        self.assertIn("$A$ は正則なので", model)
        self.assertIn("$$x = 1$$", model)
        self.assertEqual(reference, ["qb"])
        md, blocks = SA.assemble(verified, quotes, calc_md="**この問題の計算**\n\n値", model_md=model, reference=reference)
        kinds = [b["kind"] for b in blocks]
        self.assertEqual(kinds, ["connective", "quote", "figure", "calc", "model", "reference"])
        self.assertTrue(all(b["verified"] for b in blocks[:4]))
        self.assertFalse(blocks[4]["verified"])
        # 確かめた段（AI の見出しより前）にモデルの数学の文が無い
        head = md.split(SA.TIER_AI_HEAD)[0]
        self.assertNotIn("正則", head)
        self.assertLess(md.index("[[quote:qa]]"), md.index(SA.TIER_AI_HEAD))
        self.assertLess(md.index(SA.TIER_AI_HEAD), md.index(SA.TIER_REF_HEAD))
        md2, blocks2 = SA.assemble(verified, quotes, model_md=model, hide_model=True)
        self.assertNotIn(SA.TIER_AI_HEAD, md2)
        self.assertNotIn("model", [b["kind"] for b in blocks2])

    def test_tier_of(self):
        q = [{"kind": "quote", "qid": "qa"}]
        self.assertEqual(SA.tier_of("full", q, has_code=False), "textbook")
        self.assertEqual(SA.tier_of("none", [], has_code=True), "computed")
        self.assertEqual(SA.tier_of("none", [], has_code=False), "outside")
        self.assertEqual(SA.tier_of("full", [], has_code=False), "unverified")

    def test_verdict_md_only_code_falsifications(self):
        rows = [{"claim": "A", "verdict": "false", "by": "code", "reason": "反例がある"},
                {"claim": "B", "verdict": "false", "by": "model"}, {"claim": "C", "verdict": "true", "by": "code"}]
        md = SA.verdict_md(rows)
        self.assertIn("「A」は正しくありません", md)
        self.assertNotIn("「B」", md)
        self.assertNotIn("「C」", md)


class SpacePowerRegressionTests(unittest.TestCase):
    """hv の i296（既定・strict の両方）：「x∈ℝ³」を累乗の 3 と読み、2×3 の係数行列の 3 乗を計算しようとした。"""

    Q = ("W={x∈ℝ³ | x1+x2+2x3=0, 2x1+x2+3x3=0} の基底と次元を、係数行列 [[1,1,2],[2,1,3]] の掃き出し法で出したい。"
         "どう進めればいい？")

    def test_space_superscript_is_not_a_power(self):
        from calc import parse_text as PT

        self.assertNotIn("power", PT.detect_operations(self.Q))
        self.assertIsNone(PT.detect_power_n(self.Q))
        for t in ("ℝ^3 のベクトル (1,2,3) の大きさ", "x ∈ R³ のとき [[1,2],[3,4]] の行列式", "\\mathbb{R}^2 の [[1,2],[3,4]] の行列式"):
            self.assertNotIn("power", PT.detect_operations(t), t)
        # 本当の累乗はそのまま
        self.assertEqual(PT.try_parse("[[1,2],[3,4]]³ を求めて").operation, "power")
        self.assertEqual(PT.try_parse("A=[[1,2],[3,4]] の A^3 は？").params["n"], "3")
        self.assertEqual(PT.try_parse("[[1,2],[3,4]] の 5 乗").params["n"], "5")

    def test_non_square_power_not_parsed(self):
        from calc import parse_text as PT

        self.assertIsNone(PT.try_parse("[[1,1,2],[2,1,3]] の 3 乗"))

    def test_basis_dimension_goes_to_plan_not_engine(self):
        from v2.router import rule_route

        self.assertIsNone(rule_route(self.Q))  # 問いの分解（subspace_basis・kernel_image）と説明の回答へ
        self.assertEqual(rule_route("[[1,2],[3,4]] の行列式を求めて")["route"], "calc")


class TierTighteningTests(unittest.TestCase):
    """hv の 60 問の監査（確かめた段の軽微・重大）：前提の確かめ（i076）、つなぎの文、計算の欄の決まり文句、問いに答えていない計算。"""

    UNITS = [
        {"uid": "D1", "kind": "説明", "section": "9.5　対角化の節", "subsection": "累乗",
         "text": "行列 $A$ が正則行列 $P$ で**対角化**できるとき，**累乗**は次のように求まる．"},
        {"uid": "D2", "kind": "定理", "section": "9.5　対角化の節", "subsection": "累乗",
         "text": "**定理9.9** $A$ が**対角化**可能であるとき，主張の文．"},
        {"uid": "D3", "kind": "証明", "section": "9.5　対角化の節", "subsection": "累乗", "text": "証明 証明の文．"},
    ]

    def setUp(self):
        units.set_data(self.UNITS)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_decide_premise(self):
        M = SA.question_matrix("A=[[1,2],[0,1]] の Aⁿ を予想したい")
        ok, why = SA.decide_premise("diagonalizable", M)
        self.assertFalse(ok)
        self.assertIn("対角化できません", why)
        self.assertIn("1 本しか", why)
        self.assertTrue(SA.decide_premise("invertible", M)[0])
        self.assertFalse(SA.decide_premise("distinct", M)[0])
        self.assertFalse(SA.decide_premise("symmetric", M)[0])
        self.assertTrue(SA.decide_premise("diagonalizable", SA.question_matrix("[[2,0],[0,3]] の累乗"))[0])
        self.assertIsNone(SA.decide_premise("diagonalizable", SA.question_matrix("[[0,-1],[1,0]] の累乗"))[0])  # 複素数の固有値
        self.assertIsNone(SA.question_matrix("[[1,2],[3,4]] と [[1,0],[0,1]] の積"))  # 行列が 2 つ：決めない

    def test_premise_failure_moves_theorem_and_proof(self):
        R = [units.result(u, 1.0) for u in ("D1", "D2", "D3")]
        q: dict = {}
        t, _ = SA.bind("[[quote:1]]\n\n[[quote:2]]\n\n[[quote:3]]", R, q)
        M = SA.question_matrix("A=[[1,2],[0,1]] の Aⁿ を予想したい")
        fails = SA.premise_failures(q, SA.used(t, q), M)
        self.assertEqual(sorted(q[k]["uid"] for k in fails), ["D1", "D2", "D3"])  # 証明も定理といっしょに
        self.assertEqual(SA.premise_failures(q, SA.used(t, q), SA.question_matrix("[[2,0],[0,3]] の累乗")), {})

    def test_premise_asks_from_ai_text(self):
        M = SA.question_matrix("A=[[1,2],[0,1]]")
        self.assertIn("対角化できません", SA.premise_asks("対角化できるかどうかは、固有ベクトルで確かめてください。", M)[0])
        self.assertEqual(SA.premise_asks("固有値を求めます。", M), [])

    def test_tiers_end_to_end_premise_and_no_connectives(self):
        from v2 import turn as TT

        ctx = TT.Ctx(TT.new_state(), TT.Deps())
        R = [units.result(u, 1.0) for u in ("D1", "D2", "D3")]
        text = "教科書では次のように述べられています。\n\n[[quote:1]]\n\nしたがって累乗は簡単です。"
        text, _ = SA.bind(text, R, ctx.quotes)
        aj = {"support": [0]}
        out = TT._assemble_tiers(ctx, "A=[[1,2],[0,1]] の累乗を予想したい", {"asks": [{"text": "A の累乗の求め方", "kind": "explain"}],
                                                                       "done": []},
                                 "full", aj, R, R, text, "", None, None, [], None)
        kinds = [b["kind"] for b in out["blocks"]]
        self.assertEqual(kinds[0], "premise")
        self.assertNotIn("quote", kinds)  # 前提が成り立たない引用は確かめた段に無い
        self.assertIn("reference", kinds)
        self.assertNotIn("connective", kinds)
        self.assertIn("教科書では次のように", out["model_md"])
        self.assertIn("この行列には当てはまりません", out["text"])

    def test_only_matched_calcs_are_verified(self):
        from v2 import turn as TT
        from v2.calc_tools import Tool

        ctx = TT.Ctx(TT.new_state(), TT.Deps())
        t1 = Tool(answer="答えの計算", method="", steps=[])
        t2 = Tool(answer="補助の計算", method="", steps=[])
        plan = {"asks": [{"text": "値", "kind": "compute"}, {"text": "理由", "kind": "explain"}],
                "done": [{"tool": "x", "result": t1, "matched": True}, {"tool": "y", "result": t2, "matched": False}]}
        out = TT._assemble_tiers(ctx, "q", plan, "none", {"support": []}, [], [], "説明の文です。", "", None, None, [], None)
        calc = [b for b in out["blocks"] if b["kind"] == "calc"]
        aux = [b for b in out["blocks"] if b["kind"] == "reference_calc"]
        self.assertIn("答えの計算", calc[0]["md"])
        self.assertNotIn("補助の計算", calc[0]["md"])
        self.assertIn("補助の計算", aux[0]["md"])
        self.assertFalse(aux[0]["verified"])
        self.assertEqual(out["tier"], "computed")

    def test_linear_map_template_conditional(self):
        from v2 import calc_tools as CTL

        sing = CTL._transform_points([], [[1, 2], [2, 4]], [[1, 0], [0, 1]])
        self.assertNotIn("線分を線分に移す", sing.why)
        self.assertIn("|A| = 0", sing.why)
        self.assertNotIn("移った図形の頂点", sing.method)
        reg = CTL._transform_points([], [[1, 2], [0, 1]], [[1, 0], [0, 1]])
        self.assertIn("|A| ≠ 0", reg.why)

    def test_linmap_figure_alt_conditional(self):
        from v2 import figtemplates as FT

        self.assertIn("つぶれて", FT.linmap([[1, 2], [2, 4]])["alt"] if isinstance(FT.linmap([[1, 2], [2, 4]]), dict)
                      and "alt" in FT.linmap([[1, 2], [2, 4]]) else str(FT.linmap([[1, 2], [2, 4]])))


if __name__ == "__main__":
    unittest.main()
