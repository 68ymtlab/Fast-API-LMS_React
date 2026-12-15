"""回答の後処理（mathtext.fix_named / fix_products）が、モデルの説明以外の欄や、値の主張でない式を書きかえない（2026-12-15）。

実験問題の確認で見つかった 2 つの誤り：
- 上の欄の反例の A・B を名前の定義として読み、下の教科書の原文の「BA = (行列)(行列) = …」の最初の行列を BA の値と読んで書きかえた。
- 「BA を計算したら … 合ってる？」で、正しい BA を、教科書の例の A・B（引用の中）の積に書きかえた。
教科書の文は使わず、同じ形の作った文で確かめる。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import mathtext as MT  # noqa: E402

PM = lambda body: "\\begin{pmatrix}" + body + "\\end{pmatrix}"  # noqa: E731


class FixNamedScopeTests(unittest.TestCase):
    def test_quote_after_counterexample_is_not_rewritten(self):
        t = ("合成の表現行列は $BA$ です。\n\n**✓ システムが計算して確かめた結果**\n\n"
             f"反例：$A = {PM('-3 & -1 \\\\ -4 & -4')}$、$B = {PM('5 & 0 \\\\ 2 & 3')}$。\n\n"
             "**教科書の該当箇所**\n\n> **教科書の原文**（例）\n>\n"
             f"> $$BA = {PM('0 & 1 \\\\ 1 & 0')}{PM('1 & -1 \\\\ 1 & 1')} = {PM('1 & 1 \\\\ 1 & -1')}.$$")
        log: list = []
        self.assertEqual(MT.fix_named(t, log), t)
        self.assertEqual(MT.fix_products(t, log), t)
        self.assertEqual(log, [])

    def test_prose_is_not_rewritten_with_names_from_quotes(self):
        t = (f"合っていません。正しくは $BA = {PM('4 & -5 \\\\ 7 & 7')}$ です。\n\n"
             "**教科書の該当箇所**\n\n> **教科書の原文**（例）\n>\n"
             f"> $A = {PM('1 & 2 \\\\ 3 & 4')}$、$B = {PM('5 & 6 \\\\ 7 & 8')}$ のとき")
        self.assertEqual(MT.fix_named(t), t)

    def test_product_expression_on_the_right_is_not_a_claim(self):
        t = (f"$A = {PM('1 & 2 \\\\ 0 & 1')}$、$B = {PM('1 & 0 \\\\ 3 & 1')}$ なので "
             f"$BA = {PM('1 & 0 \\\\ 3 & 1')}{PM('1 & 2 \\\\ 0 & 1')} = {PM('1 & 2 \\\\ 3 & 7')}$")
        self.assertEqual(MT.fix_named(t), t)

    def test_expansion_step_is_not_a_det_claim(self):
        t = f"$A = {PM('2 & 3 \\\\ 0 & 5')}$ の (1,1) 成分を前に出して |A| = 2 × 5 = 10"
        self.assertEqual(MT.fix_named(t), t)

    def test_wrong_claims_in_prose_are_still_fixed(self):
        t = (f"$A = {PM('1&2 \\\\0&1')}$, $B = {PM('1&0 \\\\3&1')}$ とすると $BA = {PM('1&2 \\\\3&4')}$。|A| = 3\n\n"
             "**✓ システムが計算して確かめた結果**\n\n何か")
        out = MT.fix_named(t)
        self.assertIn("BA = \\begin{pmatrix}1 & 2 \\\\ 3 & 7\\end{pmatrix}", out)
        self.assertIn("|A| = 1\n", out)


if __name__ == "__main__":
    unittest.main()
