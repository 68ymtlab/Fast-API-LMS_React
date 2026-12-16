"""並べ替えの前の bge-m3 での絞り込み（TUTOR_RERANK_PREFILTER）。ネットワークなし（埋め込みと並べ替えは差しかえ）。"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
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
        units._DOWN["until"] = 0.0
        units._BUILDING.clear()
        self.calls = []

    def tearDown(self):
        self.join_builds()
        units.set_data(None)
        units._VEC.clear()
        units._DOWN["until"] = 0.0
        self.env.stop()
        self.tmp.cleanup()

    @staticmethod
    def join_builds():
        for t in threading.enumerate():
            if t.name == "unit-vectors":
                t.join(5)

    @staticmethod
    def ready():
        units.unit_vectors(units.data(), fake_embed)  # 起動時の用意（warm）が済んだところ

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
        self.ready()
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", top_k=2)
        docs = self.calls[0][1]
        # 近い 2 塊（AAA・BBB）と、例題 BBB の組の相方の解答 CCC も並べ替える
        self.assertEqual(len(docs), 3)
        self.assertTrue(all(any(k in d for d in docs) for k in ("AAA", "BBB", "CCC")))
        # 並べ替えた塊（V0002 0.9 > V0003 0.5 > V0001 0.2）が先、落ちた塊は bge-m3 の近さの順でその下
        self.assertEqual(hit["ranking"][:3], ["V0002", "V0003", "V0001"])
        self.assertEqual(hit["ranking"][3:], ["V0004", "V0005"])
        self.assertEqual(hit["prefilter"], {"n": 2, "reranked": [3]})
        # 組の相方は自分の点を持つ（点 0 のまま先頭に来ない）
        r = {x["uid"]: x["rerank_score"] for x in hit["results"]}
        self.assertEqual(r["V0003"], 0.5)

    def test_not_reranked_units_score_zero(self):
        self.ready()
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "1"}):
            hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q2", top_k=5)
        r = {x["uid"]: x["rerank_score"] for x in hit["results"]}
        self.assertEqual(r["V0005"], 0.6)
        self.assertEqual(r["V0001"], 0.0)  # しきい値の判断で高く見せない

    def test_failure_starts_a_cooldown_without_waiting_again(self):
        n = {"calls": 0}

        def broken(texts):
            n["calls"] += 1
            raise RuntimeError("down")
        self.ready()
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            s = units.UnitSearcher(rerank=self.rerank, embed=broken)
            s.search("q1", top_k=2)
            hit = s.search("q1", top_k=2)
        self.assertEqual(n["calls"], 1)  # 2 回目は埋め込みを呼ばずに全塊へ
        self.assertIn("cooldown", hit["prefilter"]["fallback"])
        self.assertEqual(len(self.calls[-1][1]), 5)

    def test_does_not_wait_while_vectors_are_being_built(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            units._VEC_LOCK.acquire()  # 別のスレッドが作っている途中
            try:
                hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", top_k=2)
            finally:
                units._VEC_LOCK.release()
        self.assertIn("VectorsNotReady", hit["prefilter"]["fallback"])
        self.assertEqual(len(self.calls[0][1]), 5)

    def test_corrupt_saved_vectors_are_rebuilt(self):
        n = {"calls": 0}

        def counting(texts):
            n["calls"] += 1
            return fake_embed(texts)
        Path(units._vectors_path()).write_bytes(b"PK\x03\x04 broken zip")  # zip の頭で中身が壊れている（BadZipFile）
        v = units.unit_vectors(units.data(), counting)
        self.assertEqual((n["calls"], v.shape[0]), (1, 5))

    def test_search_never_builds_vectors_itself(self):
        # 保存も用意も無いときの検索：その場では作らず全塊に戻し、別のスレッドで 1 回だけ作る
        n = {"calls": 0}
        gate = threading.Event()

        def slow(texts):
            if len(texts) > 2:  # 塊の埋め込み（検索語ではない）
                n["calls"] += 1
                gate.wait(5)
            return fake_embed(texts)
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            s = units.UnitSearcher(rerank=self.rerank, embed=slow)
            first = s.search("q1", top_k=2)
            second = s.search("q1", top_k=2)  # 作っている途中：もう 1 つは作り始めない
            self.assertIn("VectorsNotReady", first["prefilter"]["fallback"])
            self.assertIn("VectorsNotReady", second["prefilter"]["fallback"])
            gate.set()
            self.join_builds()
            third = s.search("q1", top_k=2)
        self.assertEqual(n["calls"], 1)
        self.assertNotIn("fallback", third["prefilter"])
        self.assertEqual(len(self.calls[-1][1]), 3)

    def test_background_build_failure_starts_a_cooldown(self):
        n = {"calls": 0}

        def broken(texts):
            n["calls"] += 1
            raise RuntimeError("down")
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}):
            s = units.UnitSearcher(rerank=self.rerank, embed=broken)
            s.search("q1", top_k=2)
            self.join_builds()
            hit = s.search("q1", top_k=2)
        self.assertEqual(n["calls"], 1)  # 背景で 1 回失敗したら、休止のあいだは作り始めない
        self.assertIn("cooldown", hit["prefilter"]["fallback"])
        self.assertFalse(units._BUILDING.is_set())

    def test_thread_start_failure_does_not_leave_the_building_mark(self):
        with mock.patch.dict(os.environ, {"TUTOR_RERANK_PREFILTER": "2"}), \
                mock.patch.object(units.threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            hit = units.UnitSearcher(rerank=self.rerank, embed=fake_embed).search("q1", top_k=2)
        self.assertIn("start new thread", hit["prefilter"]["fallback"])
        self.assertFalse(units._BUILDING.is_set())

    def test_each_query_has_its_own_candidates(self):
        self.ready()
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
        self.ready()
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
