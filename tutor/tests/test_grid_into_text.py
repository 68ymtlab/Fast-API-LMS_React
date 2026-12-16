"""行列の入力欄の行列と、操作 1 つだけでない質問の文を一緒に送ったとき、行列を文に書き込んで、ふつうの質問の経路で答える
（2026-12-16：入力欄で A を作り「A で (2,3,5) に移る点は？」と送ると、文を見ずに「積を求める 2 つ目の行列がありません」と答えた）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from test_v2_turn import FakeLLM, deps  # noqa: E402
from v2 import calc_flow as CF  # noqa: E402
from v2 import turn as T  # noqa: E402

M = {"name": "A", "rows": [["1", "0"], ["0", "1"], ["1", "1"]], "operation": None}


class GridIntoTextTests(unittest.TestCase):
    def test_question_with_numbers_is_merged(self):
        self.assertEqual(CF.grid_into_text(M, "A で (2,3,5) に移る点は？"),
                         "A = [[1,0],[0,1],[1,1]] とする。A で (2,3,5) に移る点は？")

    def test_two_operations_are_merged(self):
        self.assertIsNotNone(CF.grid_into_text(M, "A の固有値と、A の転置との積は？"))

    def test_entries_are_normalized(self):
        m = {"name": "B", "rows": [["1/2", "−3"], ["", "λ"]], "operation": None}
        self.assertEqual(CF.grid_into_text(m, "B を使って (1,2) に移る点は？"), "B = [[1/2,-3],[0,λ]] とする。B を使って (1,2) に移る点は？")

    def test_single_operation_stays_on_grid_path(self):
        for t in ("逆行列", "A の行列式は？", "固有値を求めて"):
            self.assertIsNone(CF.grid_into_text(M, t), t)

    def test_chosen_operation_or_empty_text_stays(self):
        self.assertIsNone(CF.grid_into_text({**M, "operation": "det"}, "A で (2,3,5) に移る点は？"))
        self.assertIsNone(CF.grid_into_text(M, "  "))

    def test_reply_to_pending_stays(self):
        for ptype in ("request_input", "confirm_matrix", "choose_operation"):
            self.assertIsNone(CF.grid_into_text(M, "A で (2,3,5) に移る点は？", {"type": ptype}), ptype)


class GridTurnTests(unittest.TestCase):
    def test_turn_routes_merged_text(self):
        seen = {}

        def fake_route(ctx, text):
            seen["text"] = text
            return {"kind": "short", "text_md": "ok"}

        with mock.patch.object(T, "_route_text", fake_route), \
                mock.patch.object(T.CF, "from_grid", side_effect=AssertionError("grid path")):
            resp, st = T.handle_turn({}, {"text": "A で (2,3,5) に移る点は？", "matrix": M}, deps(FakeLLM()))
        self.assertEqual(seen["text"], "A = [[1,0],[0,1],[1,1]] とする。A で (2,3,5) に移る点は？")
        # 会話の記録にも、行列を書き込んだ文が残る（次の質問の「さっきの A」を読める）
        self.assertTrue(st["history"][-2]["text"].startswith("A = [[1,0],[0,1],[1,1]]"))

    def test_turn_keeps_grid_path_for_operation(self):
        with mock.patch.object(T, "_route_text", side_effect=AssertionError("text path")), \
                mock.patch.object(T.CF, "from_grid", return_value={"kind": "short", "text_md": "grid"}) as fg:
            resp, _ = T.handle_turn({}, {"text": "逆行列", "matrix": M}, deps(FakeLLM()))
        self.assertEqual(resp["text_md"], "grid")
        fg.assert_called_once()


class InsertedMatrixPlainTests(unittest.TestCase):
    """チャット欄に入れた行列（「A = [[…]]、」）に操作だけを続けた依頼は、計算だけの短い依頼として速い経路で読む。"""

    def test_plain(self):
        for t in ("A = [[2,1],[1,1]]、逆行列", "A = [[1,2],[3,4]]、行列式は？",
                  "A = [[1,1,3],[1,-1,1]]、拡大係数行列として連立方程式を解いて"):
            self.assertTrue(T._plain_request(t), t)

    def test_not_plain(self):
        for t in ("A = [[1,2],[3,4]]、行列式はなんで面積？",
                  "A = [[1,0],[0,1],[1,1]]、A の表す 1 次変換で (2,3,5) に移る点は？"):
            self.assertFalse(T._plain_request(t), t)

    def test_augmented_is_read_as_augmented(self):
        from calc.parse_text import try_parse
        p = try_parse("A = [[1,1,3],[1,-1,1]]、拡大係数行列として連立方程式を解いて")
        self.assertEqual(p.matrices, {"Ab": [["1", "1", "3"], ["1", "-1", "1"]]})


if __name__ == "__main__":
    unittest.main()
