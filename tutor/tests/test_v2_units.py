"""338塊の検索：例題と解答の組、場所（節番号・小見出し・例題番号）、出典の本文、計算の出典。ネットワークなし。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from v2 import cite, units  # noqa: E402
from v2.retrieval import build_context  # noqa: E402

U = [
    {"uid": "V0001", "kind": "定義", "chapter": "第4章 固有値と固有ベクトル",
     "section": "4.2　固有値・固有ベクトル（eigenvalues & eigenvectors）", "subsection": "",
     "text": "$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$ となる数 $\\lambda$ を固有値という．"},
    {"uid": "V0002", "kind": "例題", "chapter": "第4章 固有値と固有ベクトル",
     "section": "4.2　固有値・固有ベクトル（eigenvalues & eigenvectors）", "subsection": "",
     "text": "前置きの文．\n\n**例題4.1** 　次の行列の固有値を求めよ．"},
    {"uid": "V0003", "kind": "解答", "chapter": "第4章 固有値と固有ベクトル",
     "section": "4.2　固有値・固有ベクトル（eigenvalues & eigenvectors）", "subsection": "",
     "text": "解答\n\n固有方程式を解くと λ = −1, 3．"},
    {"uid": "V0004", "kind": "例題", "chapter": "第3章 行列式", "section": "行列式の性質とその演算",
     "subsection": "行列式の計算法（calculation method of determinants）", "text": "**例題3.2** 　次の行列式の値を求めよ．"},
    {"uid": "V0005", "kind": "解答", "chapter": "第3章 行列式", "section": "行列式の性質とその演算",
     "subsection": "行列式の計算法（calculation method of determinants）", "text": "解答\n\n行基本変形で…"},
    {"uid": "V0006", "kind": "説明", "chapter": "付録B 2次曲線", "section": "B.1 2次曲線の標準形", "subsection": "楕円",
     "text": "楕円の説明"},
]


class UnitsTests(unittest.TestCase):
    def setUp(self):
        units.set_data(U)
        cite.set_index({"entities": {}, "labels": []})

    def tearDown(self):
        units.set_data(None)
        cite.set_index(None)

    def test_locations(self):
        loc = units.data()["loc"]
        self.assertEqual((loc["V0001"]["sec_no"], loc["V0001"]["sec_title"]), ("4.2", "固有値・固有ベクトル"))
        self.assertEqual(loc["V0002"]["label"], "例題4.1")  # 前置きの後の行頭ラベル
        self.assertEqual(loc["V0003"]["label"], "例題4.1")  # 解答は例題の番号で呼ぶ
        self.assertEqual((loc["V0004"]["sec_no"], loc["V0004"]["sub"]), (None, "行列式の計算法"))
        self.assertEqual(loc["V0006"]["sec_no"], "付録B.1")

    def test_pairup(self):
        self.assertEqual(units.pairup(["V0003", "V0001", "V0005"]), ["V0002", "V0003", "V0001", "V0004", "V0005"])

    def test_search_ranks_and_pairs(self):
        scores = {"V0003": 0.9, "V0001": 0.8, "V0006": 0.1}
        s = units.UnitSearcher(rerank=lambda q, docs: [scores.get(u["uid"], 0.0) for u in U])
        hit = s.search("固有値の求め方", top_k=3)
        self.assertEqual([r["uid"] for r in hit["results"]], ["V0002", "V0003", "V0001"])
        r0 = hit["results"][0]
        self.assertEqual(cite.place(cite.locate(r0)), "4.2「固有値・固有ベクトル」 例題4.1")
        c = cite.from_results(hit["results"], [3])
        self.assertEqual(c[0]["uid"], "V0001")
        self.assertEqual(c[0]["label"], "教科書 4.2「固有値・固有ベクトル」")

    def test_context_has_full_text_and_place(self):
        s = units.UnitSearcher(rerank=lambda q, docs: [1.0 if u["uid"] == "V0001" else 0.0 for u in U])
        ctx = build_context(s.search("固有値", top_k=1))
        self.assertIn("[1] 場所: 4.2「固有値・固有ベクトル」", ctx)
        self.assertIn("を固有値という", ctx)

    def test_passage_pairs_example_and_solution(self):
        p = units.passage("V0003")
        self.assertEqual([x["uid"] for x in p["parts"]], ["V0002", "V0003"])
        self.assertEqual(p["focus"], 1)
        self.assertIn("例題4.1", p["title"])
        with self.assertRaises(KeyError):
            units.passage("V9999")

    def test_calc_citation_from_units(self):
        c = cite.for_calc("det", "none", 3)[0]
        self.assertEqual(c["uid"], "V0004")
        self.assertEqual(c["label"], "教科書「行列式の計算法」 例題3.2")
        self.assertEqual(cite.for_calc("eigen", "none", 2)[0]["uid"], "V0002")


class RealUnitsTests(unittest.TestCase):
    def test_real_units_if_synced(self):
        units.set_data(None)
        if not units.available():
            self.skipTest("tutor/data/units/units_v2.json がない")
        d = units.data()
        self.assertEqual(len(d["order"]), 338)
        self.assertEqual(d["loc"]["V0207"]["label"], "例題4.2")
        units.set_data(None)


if __name__ == "__main__":
    unittest.main()


class ExamplesAndTermsTests(unittest.TestCase):
    """同期済みの 338塊があるときだけ：手順の説明から例題と解答を引く、用語が教科書にあるか。"""

    def setUp(self):
        units.set_data(None)
        if not units.available():
            self.skipTest("tutor/data/units/units_v2.json がない")

    def test_examples_for_method_unit(self):
        self.assertEqual(units.examples_for("V0136"), ["V0137", "V0138"])  # 行列式の計算法 → 例題3.2 と解答
        self.assertEqual(units.examples_for("V0137"), [])  # 例題そのものには足さない

    def test_term_in_textbook(self):
        self.assertTrue(units.term_in_textbook("固有値"))
        self.assertTrue(units.term_in_textbook("余因子って何"))
        self.assertFalse(units.term_in_textbook("特異値分解"))
        self.assertFalse(units.term_in_textbook("階数"))
        self.assertIsNone(units.term_in_textbook("A"))
