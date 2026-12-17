"""教科書の図：候補の作り方、本文への差し込み（番号の確認・上限）、入れない設定、隠した図、「図で見る」。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from test_v2_turn import FakeLLM, classify_json, deps  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2 import figures as FG  # noqa: E402
from v2.retrieval import build_context  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

F1 = {"id": "F28", "uid": "V0178", "path": "images/第10回/w10_05.png", "caption": "外積 a × b の向きと平行四辺形", "inline_ok": True}
F2 = {"id": "F31", "uid": "V0187", "path": "images/第10回/w10_08.png", "caption": "外積の成分の覚え方（たすき掛け）", "inline_ok": True}
F3 = {"id": "F11", "uid": "V0187", "path": "images/第1回/w1_12.png", "caption": "手書き文字の見本", "inline_ok": False}


def unit_result(uid, figs, text="外積の定義 (images/第10回/w10_05.png) です。"):
    return {"entity_id": uid, "uid": uid, "type": "定義", "content": text, "latex": "", "section": "空間ベクトルの外積",
            "sec_no": "1.2", "sec_title": "ベクトルの内積と外積", "sub": "空間ベクトルの外積", "label": None,
            "rerank_score": 1.0, "source": "units_v2", "figures": figs}


class FigureSearcher:
    def search(self, query, top_k=None, generate_answer=False, allow_fail_decompose=None, **kw):
        return {"results": [unit_result("V0178", [F1]), unit_result("V0187", [F2, F3], "たすき掛け")][: top_k or 5],
                "context": ""}


class PlaceTests(unittest.TestCase):
    def test_candidates_skip_not_inline_and_hidden(self):
        rs = [unit_result("V0178", [F1]), unit_result("V0187", [F2, F3])]
        self.assertEqual([f["id"] for f in FG.candidates(rs)], ["F28", "F31"])
        self.assertEqual([f["id"] for f in FG.candidates(rs, {"F28"})], ["F31"])

    def test_place_validates_and_limits(self):
        cands = FG.candidates([unit_result("V0178", [F1]), unit_result("V0187", [F2])])
        text = "外積は…\n[[fig:F28]] の向き\n[[fig:F99]]\nたすき掛け [[ fig:F31 ]]\n[[fig:F28]]"
        out, used, info = FG.place(text, cands, max_inline=2)
        self.assertEqual([u["id"] for u in used], ["F28", "F31"])
        self.assertEqual(info["dropped"], ["F99", "F28"])
        self.assertIn("\n\n[[fig:F28]]\n\n", out)
        self.assertNotIn("F99", out)
        out1, used1, _ = FG.place(text, cands, max_inline=1)
        self.assertEqual([u["id"] for u in used1], ["F28"])
        self.assertNotIn("F31", out1)

    def test_context_replaces_image_paths_with_captions(self):
        ctx = build_context({"results": [unit_result("V0178", [F1])]})
        self.assertNotIn("images/", ctx)
        self.assertIn("（図: 外積 a × b の向きと平行四辺形）", ctx)


class RelocateTests(unittest.TestCase):
    def test_trailing_figure_moves_after_matching_paragraph(self):
        t = ("楕円の焦点とは2つの定点です。\n\n平面に2つの点 F と F′ を置き、距離の和が一定な点 P の軌跡が楕円になります。\n\n"
             "双曲線は差が一定です。\n\nこの定義は付録B.1「楕円」に書いてあります。\n\n[[fig:F46]]")
        out, moved = FG.relocate(t, {"F46": "楕円（焦点 F, F′ と楕円上の点 P）"})
        self.assertEqual(moved, ["F46"])
        paras = out.split("\n\n")
        self.assertEqual(paras[2], "[[fig:F46]]")
        self.assertTrue(paras[-1].startswith("この定義は"))

    def test_well_placed_figure_stays(self):
        t = "たすき掛けで計算します。\n\n[[fig:F31]]\n\n例です。"
        out, moved = FG.relocate(t, {"F31": "外積の成分の覚え方（たすき掛け）"})
        self.assertEqual((out, moved), (t, []))


class TurnFigureTests(unittest.TestCase):
    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})
        units.set_data([])  # 偽の検索結果に、実データの例題が足されないようにする

    def tearDown(self):
        cite.set_index(None)
        units.set_data(None)

    def _llm(self, answer):
        return FakeLLM(classify=classify_json(goal="procedure", topic="外積", search_query="外積 計算"),
                       answer_procedure=answer)

    def test_inline_figure_in_answer(self):
        llm = self._llm("外積はたすき掛けで求めます。\n[[fig:F31]]\n成分ごとに計算します。\n根拠: [2]")
        resp, st = handle_turn({}, {"text": "外積の求め方を教えて"}, deps(llm, FigureSearcher()))
        self.assertEqual([f["id"] for f in resp["figures"]], ["F31"])
        self.assertEqual(resp["figures"][0]["src"], "images/第10回/w10_08.png")
        self.assertIn("[[fig:F31]]", resp["text_md"])
        # 候補はモデルに渡っている（図の行）
        # 説明用の例は別のスレッドで同時に作るので、最後の呼び出しが回答とは限らない。回答の呼び出しを名前で探す
        user_msg = next(c for c in reversed(llm.calls) if c["task"].startswith("answer"))["kwargs"]["messages"][-1]["content"]
        self.assertIn("[[fig:F28]]", user_msg)
        self.assertNotIn("[[fig:F11]]", user_msg)  # inline_ok=false は渡さない
        # 「図で見る」：本文に入れなかった F28 も出せる
        resp2, _ = handle_turn(st, {"choice_id": "figure"}, deps(llm, FigureSearcher()))
        self.assertEqual(resp2["kind"], "answer")
        self.assertEqual({f["id"] for f in resp2["figures"]}, {"F28", "F31"})

    def test_prefs_off_no_inline_and_figure_chip(self):
        llm = self._llm("外積はたすき掛けで求めます。\n[[fig:F31]]\n根拠: [1]")
        resp, st = handle_turn({}, {"text": "外積の求め方を教えて", "prefs": {"inline_figures": False}},
                               deps(llm, FigureSearcher()))
        self.assertEqual(resp["figures"], [])
        self.assertNotIn("[[fig:", resp["text_md"])
        self.assertEqual(resp["chips"][0]["id"], "figure")
        # 説明用の例は別のスレッドで同時に作るので、最後の呼び出しが回答とは限らない。回答の呼び出しを名前で探す
        user_msg = next(c for c in reversed(llm.calls) if c["task"].startswith("answer"))["kwargs"]["messages"][-1]["content"]
        self.assertNotIn("[[fig:", user_msg)

    def test_hidden_figure_never_used(self):
        llm = self._llm("外積はたすき掛けで求めます。\n[[fig:F31]]\n根拠: [1]")
        resp, st = handle_turn({}, {"text": "外積の求め方を教えて", "prefs": {"hidden_figures": ["F31"]}},
                               deps(llm, FigureSearcher()))
        self.assertEqual(resp["figures"], [])
        resp2, _ = handle_turn(st, {"choice_id": "figure", "prefs": {"hidden_figures": ["F31"]}},
                               deps(llm, FigureSearcher()))
        self.assertEqual([f["id"] for f in resp2["figures"]], ["F28"])


if __name__ == "__main__":
    unittest.main()
