"""Ctx.retrieve_many：いくつもの検索を同時に流し、順に流したときと同じ順で結果（失敗は例外）を返す。"""
from __future__ import annotations

import os
import sys
import threading
import time
import unittest
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")

from test_v2_turn import FakeLLM, deps  # noqa: E402
from v2 import turn as TT  # noqa: E402


class SlowSearcher:
    """1 回 0.2 秒かかる検索。同時に動いた数の最大を数える。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.now = 0
        self.peak = 0

    def search(self, query, top_k=5, **_kw):
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        try:
            time.sleep(0.2)
            if query == "壊れる":
                raise RuntimeError("rerank failed")
            return {"results": [{"uid": f"U-{query}", "content": query, "rerank_score": 0.9}]}
        finally:
            with self.lock:
                self.now -= 1


class RetrieveManyTests(unittest.TestCase):
    def setUp(self):
        self.s = SlowSearcher()
        self.ctx = TT.Ctx(TT.new_state(), deps(FakeLLM(), self.s))

    def test_runs_together_and_keeps_order(self):
        t0 = time.monotonic()
        hits = self.ctx.retrieve_many(["行列式", "多線形性", "交代性"], top_k=3)
        self.assertLess(time.monotonic() - t0, 0.5)  # 順に流すと 0.6 秒
        self.assertEqual(self.s.peak, 3)
        self.assertEqual([h["results"][0]["uid"] for h in hits], ["U-行列式", "U-多線形性", "U-交代性"])
        self.assertEqual(len(self.ctx.debug["retrieval"]), 3)
        self.assertGreater(self.ctx.debug["timings_ms"]["retrieval"], 500)  # 3 回分の時間が足されている

    def test_failure_is_returned_in_place(self):
        hits = self.ctx.retrieve_many(["行列式", "壊れる"], top_k=3)
        self.assertEqual(hits[0]["results"][0]["uid"], "U-行列式")
        self.assertIsInstance(hits[1], RuntimeError)

    def test_empty_and_single(self):
        self.assertEqual(self.ctx.retrieve_many([]), [])
        self.assertEqual(self.ctx.retrieve_many(["基底"])[0]["results"][0]["uid"], "U-基底")


if __name__ == "__main__":
    unittest.main()
