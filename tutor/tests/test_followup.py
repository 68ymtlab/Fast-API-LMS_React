"""会話の続きの短い発言を、前のやりとりから 1 つで読める質問に書き直す（core/v2/followup.py）。
LMS の画面の確認：「固有値ってなに？」→「もっと簡単に言って」で、話題が引き継がれず「教科書に無い」と答えた。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from v2 import followup as FU  # noqa: E402
from v2 import turn as TT  # noqa: E402
from test_v2_turn import FakeLLM, deps  # noqa: E402

HIST = [{"role": "user", "text": "固有値ってなに？"}, {"role": "assistant", "kind": "answer", "text": "固有値とは…"}]


class NeedsTests(unittest.TestCase):
    def test_followups(self):
        for t in ["もっと簡単に言って", "じゃあ固有ベクトルは？", "なんで？具体例で見せて", "例を1つ出して", "その行列の行列式は？"]:
            self.assertTrue(FU.needs(t, HIST), t)

    def test_not_followups(self):
        self.assertFalse(FU.needs("もっと簡単に言って", []))  # 会話の最初
        self.assertFalse(FU.needs("行列式ってそもそも何？", HIST))  # 前を指す言葉が無い
        self.assertFalse(FU.needs("A=[[1,2],[3,4]] の逆行列を余因子を使って出して、そのあと検算のやり方も教えてほしい。", HIST))  # 長い


class RewriteInTurnTests(unittest.TestCase):
    def test_rewritten_question_is_answered_and_shown(self):
        seen = []

        def fake_route(ctx, text):
            seen.append(text)
            return ctx.response("answer", "説明です。")

        llm = FakeLLM(followup=json.dumps({"standalone": "固有値とは何かを、もっと簡単な言葉で説明して"}, ensure_ascii=False))
        with mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, st = TT.handle_turn({"history": HIST}, {"text": "もっと簡単に言って"}, deps(llm))
        self.assertEqual(seen, ["固有値とは何かを、もっと簡単な言葉で説明して"])
        self.assertTrue(resp["text_md"].startswith("（「固有値とは何かを、もっと簡単な言葉で説明して」として答えます）"))
        self.assertEqual(resp["debug"]["followup"]["from"], "もっと簡単に言って")
        self.assertEqual(st["history"][-2]["text"], "もっと簡単に言って")  # 会話の記録は学生の発言のまま
        # 前のやりとりがモデルに渡る
        user = llm.calls[0]["kwargs"]["messages"][1]["content"]
        self.assertIn("固有値ってなに？", user)

    def test_failure_falls_back_to_text(self):
        seen = []

        def fake_route(ctx, text):
            seen.append(text)
            return ctx.response("answer", "説明です。")

        llm = FakeLLM(followup=RuntimeError("bad"))
        with mock.patch.object(TT, "_route_text", side_effect=fake_route):
            resp, _ = TT.handle_turn({"history": HIST}, {"text": "もっと簡単に言って"}, deps(llm))
        self.assertEqual(seen, ["もっと簡単に言って"])
        self.assertEqual(resp["text_md"], "説明です。")


if __name__ == "__main__":
    unittest.main()
