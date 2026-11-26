"""出典：教科書の場所（節番号・小見出し・例題）への変換、根拠番号の取り出し、計算の出典。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from v2 import cite, units  # noqa: E402
from v2.retrieval import build_context  # noqa: E402

INDEX = {
    "entities": {
        "ent_1": {"sec_no": "4.2", "sec_title": "固有値・固有ベクトル", "sub": "", "label": None, "line": 1993},
        "ent_2": {"sec_no": "4.2", "sec_title": "固有値・固有ベクトル", "sub": "", "label": "例題4.1", "line": 2046},
        "ent_3": {"sec_no": "3.1", "sec_title": "行列式の定義とその計算（2次・3次）", "sub": "一般の行列式", "label": None, "line": 1126},
        "ent_4": {"sec_no": "3.1", "sec_title": "行列式の定義とその計算（2次・3次）", "sub": "２次行列式", "label": None, "line": 1060},
    },
    "labels": [
        {"label": "例題3.2", "sec_no": "3.1", "sec_title": "行列式の定義とその計算（2次・3次）", "sub": "行列式の計算法"},
        {"label": "例題4.1", "sec_no": "4.2", "sec_title": "固有値・固有ベクトル", "sub": ""},
        {"label": "例題2.4", "sec_no": "2.2", "sec_title": "連立１次方程式", "sub": ""},
    ],
}

R = [
    {"entity_id": "ent_1", "section": "## 1次独立性・1次従属性（linear independence & linear dependence）", "type": "definition",
     "content": "固有値の定義", "latex": "$Ax=\\lambda x$"},
    {"entity_id": "ent_2", "section": "## 1次独立性・1次従属性（linear independence & linear dependence）", "type": "example",
     "content": "行列Aの固有値", "latex": "$\\lambda=-1,3$"},
    {"entity_id": "ent_9", "section": "## 行列の対角化（diagonalizations of matrices）", "type": "definition", "content": "対角化"},
]


class CiteTests(unittest.TestCase):
    """以前のエンティティ検索の出典（索引から場所を引く）。338塊は空にしておく。"""

    def setUp(self):
        cite.set_index(INDEX)
        units.set_data([])

    def tearDown(self):
        cite.set_index(None)
        units.set_data(None)

    def test_index_overrides_wrong_heading(self):
        self.assertEqual(cite.place(cite.locate(R[0])), "4.2「固有値・固有ベクトル」")
        self.assertEqual(cite.place(cite.locate(R[1])), "4.2「固有値・固有ベクトル」 例題4.1")

    def test_unknown_entity_falls_back_to_heading(self):
        self.assertEqual(cite.place(cite.locate(R[2])), "「行列の対角化」")

    def test_split_refs(self):
        text, refs = cite.split_refs("固有値は…です。\n\n根拠: [2][1]\n")
        self.assertEqual(refs, [2, 1])
        self.assertNotIn("根拠", text)
        text, refs = cite.split_refs("本文 [1] です。\n根拠：[3]、[3]")
        self.assertEqual(refs, [3])
        self.assertEqual(text, "本文 です。")

    def test_from_results_uses_refs_then_top(self):
        self.assertEqual(cite.from_results(R, [2])[0]["label"], "教科書 4.2「固有値・固有ベクトル」 例題4.1")
        self.assertEqual(cite.from_results(R, [])[0]["label"], "教科書 4.2「固有値・固有ベクトル」")
        self.assertEqual(cite.from_results(R, [99])[0]["label"], "教科書 4.2「固有値・固有ベクトル」")  # 範囲外 → 最上位
        two = cite.from_results(R, [1, 2], max_items=2)
        self.assertEqual(len(two), 2)

    def test_calc_map(self):
        self.assertEqual(cite.for_calc("det", "none", 3)[0]["label"], "教科書 3.1「行列式の計算法」 例題3.2")
        self.assertEqual(cite.for_calc("det", "none", 2)[0]["label"], "教科書 3.1「２次行列式」")
        self.assertEqual(cite.for_calc("solve", "no_solution", 2)[0]["example"], "例題2.4")
        self.assertEqual(cite.for_calc("eigen", "none", 2)[0]["section"], "4.2")
        self.assertEqual(cite.for_calc("unsupported"), [])

    def test_context_carries_places(self):
        ctx = build_context({"results": R})
        self.assertIn("[1] 場所: 4.2「固有値・固有ベクトル」", ctx)
        self.assertIn("[2] 場所: 4.2「固有値・固有ベクトル」 例題4.1", ctx)
        self.assertNotIn("1次独立性", ctx)


class RealIndexTests(unittest.TestCase):
    """同期済みの索引があれば、固有値の定義が 4.2 に入っていること（以前は 1次独立性 に入っていた）。"""

    def test_real_index_eigen_in_4_2(self):
        cite.set_index(None)
        idx = cite.index()
        if not idx.get("entities"):
            self.skipTest("citation_index.json がない")
        self.assertEqual(idx["entities"]["ent_327"]["sec_no"], "4.2")
        labels = {lb["label"] for lb in idx["labels"]}
        for need in ("例題3.2", "定理2.2", "定理2.4", "定理3.10", "例題2.2", "例題2.4", "例題2.5", "例題4.1", "例題4.2",
                     "例題4.3", "定理4.3", "定理4.2", "例題1.3", "例題1.4"):
            self.assertIn(need, labels)


if __name__ == "__main__":
    unittest.main()


class SourcePassageTests(unittest.TestCase):
    """出典の本文の切り出し（教科書が手元にあるときだけ）。"""

    def setUp(self):
        from v2 import source

        if not source.book_path().exists():
            self.skipTest("教科書 Markdown がない")
        self.source = source

    def test_example_block(self):
        cite.set_index(None)
        loc = cite._by_label("例題4.1")
        p = self.source.passage(loc["line"], "例題4.1")
        self.assertTrue(p["md"].lstrip().startswith("**例題4.1**"))
        self.assertNotIn("例題4.2", p["md"].split("\n")[0])
        self.assertEqual(p["focus"], 0)
        self.assertIn("4.2", p["title"])

    def test_definition_focus_on_paragraph(self):
        cite.set_index(None)
        line = cite.index()["entities"]["ent_327"]["line"]
        p = self.source.passage(line)
        body = p["md"].split("\n")
        self.assertTrue(0 <= p["focus"] < len(body))
        self.assertTrue(p["focus"] == 0 or body[p["focus"] - 1].strip() == "")
        self.assertNotIn("＜（", p["md"])  # 動画の目印は出さない
