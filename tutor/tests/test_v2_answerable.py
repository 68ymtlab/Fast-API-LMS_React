"""教科書に答えがあるかの判定と、判定に応じた回答の書き方（full / partial / none）。ネットワークなし。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from test_v2_turn import FakeLLM, FakeSearcher, classify_json, deps  # noqa: E402
from v2 import answerable as AJ  # noqa: E402
from v2 import cite  # noqa: E402
from v2.llm import LLM  # noqa: E402
from v2.turn import MSG_NOT_IN_TEXTBOOK, handle_turn  # noqa: E402


def verdict(v, support=(), missing=""):
    return json.dumps({"verdict": v, "support": list(support), "missing": missing}, ensure_ascii=False)


def unit(uid, score, text="本文"):
    return {"uid": uid, "entity_id": uid, "source": "units_v2", "rerank_score": score, "content": text, "type": "説明",
            "sec_no": "3.1", "sec_title": "行列式", "sub": "行列式の計算法", "label": None, "section": "行列式の計算法"}


class JudgeTests(unittest.TestCase):
    def test_low_score_skips_llm(self):
        llm = FakeLLM()  # 呼ばれたら AssertionError（answerable の既定もあるので、呼ばれていないことを calls で確かめる）
        d = AJ.judge(LLM(llm, "m"), "特異値分解とは？", [unit("V1", 0.01), unit("V2", 0.0)])
        self.assertEqual((d["verdict"], d["gated"]), ("none", "score<=0.05"))
        self.assertEqual(llm.calls, [])

    def test_support_indices_and_cleanup(self):
        llm = FakeLLM(answerable=verdict("full", [3, 3, 9, 1]))
        d = AJ.judge(LLM(llm, "m"), "q", [unit("V1", .9), unit("V2", .8), unit("V3", .7)])
        self.assertEqual(d["support"], [2, 0])
        self.assertEqual(llm.calls[0]["kwargs"]["temperature"], 0.0)

    def test_none_has_no_support_and_full_without_support_gets_top(self):
        d = AJ.judge(LLM(FakeLLM(answerable=verdict("none", [1])), "m"), "q", [unit("V1", .5)])
        self.assertEqual((d["verdict"], d["support"]), ("none", []))
        d = AJ.judge(LLM(FakeLLM(answerable=verdict("full", [])), "m"), "q", [unit("V1", .9)])
        self.assertEqual(d["support"], [0])

    def test_none_with_strong_hit_becomes_partial(self):
        # 関連の強い塊（0.8 以上）があるのに「none」なら、教科書の内容で答えて足りない所だけを知らせる
        d = AJ.judge(LLM(FakeLLM(answerable=verdict("none", [])), "m"), "q", [unit("V1", .95), unit("V2", .85), unit("V3", .3)])
        self.assertEqual((d["verdict"], d["support"]), ("partial", [0, 1]))

    def test_judge_failure_falls_back_to_partial(self):
        d = AJ.judge(LLM(FakeLLM(answerable="これはJSONではない"), "m"), "q", [unit("V1", .9)])
        self.assertEqual(d["verdict"], "partial")

    def test_reorder(self):
        rs = [unit("V1", .9), unit("V2", .8), unit("V3", .7)]
        self.assertEqual([r["uid"] for r in AJ.reorder(rs, [2])], ["V3", "V1", "V2"])


class TurnModeTests(unittest.TestCase):
    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        cite.set_index(None)

    def _run(self, judge_out, answer="説明です。\n根拠: [1]"):
        llm = FakeLLM(classify=classify_json(goal="procedure"), answerable=judge_out, answer_procedure=answer)
        resp, st = handle_turn({}, {"text": "行列式の求め方を教えて"}, deps(llm, FakeSearcher(split=False)))
        ans = [c for c in llm.calls if c["task"] == "answer_procedure"][-1]["kwargs"]["messages"]
        return resp, st, ans[0]["content"], ans[-1]["content"], llm

    def test_full_puts_support_first_and_cites_it(self):
        resp, st, system, user, llm = self._run(verdict("full", [3]))
        self.assertEqual(resp["grounding"], "textbook")
        self.assertIsNone(resp["notice"])
        self.assertIn("[1]（主な根拠） 場所:", user)
        self.assertIn("（2）", user.split("[2]")[0])  # 元の3番目（内容に「（2）」）が先頭に来ている
        self.assertIn("抜粋に無い別の方法を主な方法として書かない", system)
        self.assertIn("行基本変形 Ⅰ：i 行に j 行の k 倍を加える", system)
        answer_call = [c for c in llm.calls if c["task"] == "answer_procedure"][-1]
        self.assertEqual(answer_call["kwargs"]["temperature"], 0.0)
        self.assertEqual(resp["debug"]["answerable"]["support"], [2])
        self.assertTrue(resp["citations"])
        self.assertNotIn("gaps", st)

    def test_partial_notice_and_missing_in_prompt(self):
        resp, st, system, user, _ = self._run(verdict("partial", [1], "値が変わらない理由"))
        self.assertEqual(resp["grounding"], "partial")
        self.assertIn("値が変わらない理由", resp["notice"])
        self.assertIn("教科書に書かれていないのは「値が変わらない理由」", system)
        self.assertIn("ここからは、教科書で見つからなかった部分の補足です。", system)
        self.assertEqual(st["gaps"][-1]["verdict"], "partial")

    def test_none_no_excerpts_notice_no_citations(self):
        resp, st, system, user, _ = self._run(verdict("none"), answer="一般的な説明です。")
        self.assertEqual(resp["grounding"], "none")
        self.assertEqual(resp["notice"], MSG_NOT_IN_TEXTBOOK)
        self.assertEqual(resp["citations"], [])
        self.assertEqual(resp["figures"], [])
        self.assertIn("教科書の抜粋はありません", user)
        self.assertIn("テンプレート N（教科書外）", system)
        self.assertIn("よくある取り違え、ほかの概念との比較、応用や発展の話は書かない", system)
        self.assertNotIn("テンプレート B", system)
        self.assertNotIn("場所:", user)
        self.assertEqual(st["gaps"][-1]["verdict"], "none")


class ResearchTests(unittest.TestCase):
    """「一部ある」→ 書かれていない部分で検索し直し → 判定し直す。"""

    class Searcher:
        def __init__(self):
            self.queries = []

        def search(self, query, top_k=None, generate_answer=False, allow_fail_decompose=None, **kw):
            self.queries.append(query)
            pre = "new" if "固有値を求める手順" in query else "ent"
            return {"results": [{"entity_id": f"{pre}_{i}", "type": "説明", "section": "## 固有値", "content": f"本文{pre}{i}",
                                 "rerank_score": 0.9 - i * 0.1} for i in range(top_k or 5)], "context": ""}

    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        cite.set_index(None)

    def _run(self, judges):
        s = self.Searcher()
        llm = FakeLLM(classify=classify_json(goal="procedure"), answerable=judges, answer_procedure="説明です。\n根拠: [1]",
                      example_plan=json.dumps({"use_example": False, "operation": "none", "matrices": {}, "vectors": {},
                                               "params": {}, "reason": ""}))
        resp, _ = handle_turn({}, {"text": "対角化の手順を教えて"}, deps(llm, s))
        return resp, s

    def test_partial_becomes_full_after_research(self):
        resp, s = self._run([verdict("partial", [1], "固有値を求める手順"), verdict("full", [6])])
        self.assertIn("固有値を求める手順", s.queries[-1])
        self.assertEqual(resp["grounding"], "textbook")
        info = resp["debug"]["answerable"]["research"]
        self.assertTrue(info["adopted"])
        self.assertEqual(info["added"], ["new_0", "new_1", "new_2"])
        self.assertIn("new_0", resp["debug"]["answerable"]["support_uids"])

    def test_still_partial_same_missing_keeps_first(self):
        resp, _ = self._run([verdict("partial", [1], "固有値を求める手順"), verdict("partial", [1], "固有値を求める手順")])
        self.assertEqual(resp["grounding"], "partial")
        self.assertFalse(resp["debug"]["answerable"]["research"]["adopted"])


if __name__ == "__main__":
    unittest.main()
