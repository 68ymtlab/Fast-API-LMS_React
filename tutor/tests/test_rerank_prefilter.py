"""並べ替えの前の bge-m3 での絞り込み（TUTOR_RERANK_PREFILTER）。ネットワークなし（埋め込みと並べ替えは差しかえ）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from v2 import units  # noqa: E402

# 5 塊。埋め込みは 3 次元の手作り（塊の本文の印で決める）。
U = [
    {"uid": "V0001", "kind": "定義", "chapter": "c", "section": "1.1　s", "subsection": "a", "text": "AAA 定義"},
    {"uid": "V0002", "kind": "例題", "chapter": "c", "section": "1.1　s", "subsection": "a", "text": "**例題1.1** BBB"},
    {"uid": "V0003", "kind": "解答", "chapter": "c", "section": "1.1　s", "subsection": "a", "text": "解答 CCC"},
    {"uid": "V0004", "kind": "説明", "chapter": "c", "section": "1.2　t", "subsection": "b", "text": "DDD 説明"},
    {"uid": "V0005", "kind": "説明", "chapter": "c", "section": "1.2　t", "subsection": "b", "text": "EEE 説明"},
]
VEC = {"AAA": [1, 0, 0], "BBB": [0.9, 0.1, 0], "CCC": [0, 1, 0], "DDD": [0, 0.2, 1], "EEE": [0, 0, 1],
       "q1": [1, 0, 0], "q2": [0, 0, 1]}


def fake_embed(texts):
    out = []
    for t in texts:
        out.append(next(v for k, v in VEC.items() if k in t))
    return out


class PrefilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"TUTOR_UNITS_FILE": str(Path(self.tmp.name) / "units_v2.json")})
        self.env.start()
        units.set_data(U)
        units._VEC.clear()
        self.calls = []

    def tearDown(self):
        units.set_data(None)
        units._VEC.clear()
        self.env.stop()
        self.tmp.cleanup()

    def rerank(self, q, docs):
        self.calls.append((q, list(docs)))
        score = {"AAA": 0.2, "BBB": 0.9, "CCC": 0.5, "DDD": 0.7, "EEE": 0.6}
        return [next(v for k, v in score.items() if k in d) for d in docs]

    def test_default_is_100_and_zero_turns_it_off(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": ""}):
            self.assertEqual(units.prefilter_n(), 100)
        os.environ.pop("TUTOR_RERANK_PREFILTER", None)
        self.assertEqual(units.prefilter_n(), 100)
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "0"}):
            hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", top_k=2)
        self.assertEqual(len(self.calls[0][1]), 5)
        self.assertNotIn("prefilter", hit)

    def test_warm_prepares_vectors_and_never_raises(self):
        n = {"calls": 0}

        def counting(texts):
            n["calls"] += 1
            return fake_embed(texts)
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            units.UnitSearcher(rerank=self.rerank, embed=counting).warm()
            self.assertEqual(n["calls"], 1)
            units._VEC.clear()

            def broken(texts):
                raise RuntimeError("down")
            Path(units._vectors_path()).unlink()
            units.UnitSearcher(rerank=self.rerank, embed=broken).warm()  # 例外を外に出さない
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "0"}):
            units.UnitSearcher(rerank=self.rerank, embed=counting).warm()  # 絞らない設定なら作らない
        self.assertEqual(n["calls"], 1)

    def test_prefilter_reranks_only_nearest(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", top_k=2)
        docs = self.calls[0][1]
        self.assertEqual(len(docs), 2)
        self.assertTrue(any("AAA" in d for d in docs) and any("BBB" in d for d in docs))
        # 並べ替えた塊（V0002 0.9 > V0001 0.2）が先、落ちた塊は bge-m3 の近さの順でその下。例題には解答が組で付く
        self.assertEqual(hit["ranking"][:3], ["V0002", "V0003", "V0001"])
        self.assertEqual(hit["prefilter"], {"n": 2, "reranked": [2]})
        # 並べ替えていない塊の点は 0（しきい値の判断で高く見せない）
        r = {x["uid"]: x["rerank_score"] for x in hit["results"]}
        self.assertEqual(r["V0003"], 0.0)

    def test_each_query_has_its_own_candidates(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "1"}):
            hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", extra_queries=["q2"], top_k=3)
        by_q = {q: d for q, d in self.calls}
        self.assertEqual(len(by_q["q1"]), 1)
        self.assertIn("AAA", by_q["q1"][0])
        self.assertIn("EEE", by_q["q2"][0])
        self.assertEqual(hit["ranking"][:2], ["V0001", "V0005"])  # 交互に取る

    def test_embed_failure_falls_back_to_all(self):
        def broken(texts):
            raise RuntimeError("down")
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            hit = units.UnitSearcher(rerank=self.rerank, embed=broken).search("q1", top_k=2)
        self.assertEqual(len(self.calls[0][1]), 5)
        self.assertIn("down", hit["prefilter"]["fallback"])
        self.assertEqual(hit["ranking"][0], "V0002")

    def test_n_not_smaller_than_units_reranks_all(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "100"}):
            units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", top_k=2)
        self.assertEqual(len(self.calls[0][1]), 5)

    def test_unit_vectors_saved_and_reused_until_text_changes(self):
        n = {"calls": 0}

        def counting(texts):
            n["calls"] += 1
            return fake_embed(texts)
        units.unit_vectors(units.data(), counting)
        units._VEC.clear()  # 起動し直したつもり：保存したものを読む
        units.unit_vectors(units.data(), counting)
        self.assertEqual(n["calls"], 1)
        changed = [dict(u) for u in U]
        changed[0]["text"] = "AAA 定義（直した）"
        units.set_data(changed)
        units.unit_vectors(units.data(), counting)
        self.assertEqual(n["calls"], 2)

    def test_bad_setting_means_off(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "abc"}):
            self.assertEqual(units.prefilter_n(), 0)


if __name__ == "__main__":
    unittest.main()
