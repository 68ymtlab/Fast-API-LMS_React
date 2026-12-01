"""用語の意味だけを聞く質問は、聞き返さずに答える（普段の生成AIと比べて、一度で答えが得られるように）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from test_v2_turn import FakeLLM, FakeSearcher, classify_json, deps  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

TERM = classify_json(goal="other", goal_clear=False, term_only=True, topic="固有値", search_query="固有値",
                     interpretations=[{"label": "意味", "query": "固有値 意味", "goal": "image"},
                                      {"label": "求め方", "query": "固有値 求め方", "goal": "procedure"}])


class TermOnlyTests(unittest.TestCase):
    def test_term_only_is_answered_without_clarifying(self):
        llm = FakeLLM(classify=TERM, answer_concept="固有値は、行列をかけたときの伸び縮みの倍率です。")
        resp, st = handle_turn({}, {"text": "固有値"}, deps(llm, FakeSearcher()))
        self.assertEqual(resp["kind"], "answer")
        self.assertEqual(resp["options"], [])
        self.assertEqual(resp["debug"]["ambiguity"]["gate"], "term_only_answer_directly")


if __name__ == "__main__":
    unittest.main()
