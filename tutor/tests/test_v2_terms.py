"""本物の Qwen の回答で見つかった用語・書き方の誤りを、規則と自動の書き換えで捕まえる。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import figures as FG  # noqa: E402
from v2 import mathtext as MT  # noqa: E402
from v2 import rules as RL  # noqa: E402


def rules_of(text: str) -> set[str]:
    return {v["rule"] for v in RL.check(text)}


class FigureListTests(unittest.TestCase):
    def test_template_figure_candidates_are_skipped(self):
        # 例の数が合わず作り直す経路で、システムが描く図（ref が無い）が混ざっても落ちない
        cands = [{"id": "F28", "caption": "教科書の図", "ref": 1}, {"id": "T1", "caption": "動く図", "template": True}]
        out = FG.context_lines(cands)
        self.assertIn("F28", out)
        self.assertNotIn("T1", out)
        self.assertEqual(FG.context_lines([{"id": "T1", "caption": "動く図", "template": True}]), "")


class TermRuleTests(unittest.TestCase):
    def test_rank_is_kaisu_not_isu(self):
        self.assertIn("rank_term", rules_of("係数行列 $A$ と拡大係数行列の「位数」（rank、非零の行の最大数）の関係で判定できます。"))
        self.assertNotIn("rank_term", rules_of("係数行列 $A$ の階数が 2 のとき"))

    def test_nonzero_row_wording(self):
        self.assertIn("nonzero_row", rules_of("変形後の行列において、すべての成分が 0 ではない行（0 でない行）の数を数えます。"))
        self.assertNotIn("nonzero_row", rules_of("成分のうち少なくとも 1 つが 0 でない行の数を数えます。"))

    def test_abs_det_notation(self):
        self.assertIn("abs_det", rules_of("負の符号は図形が裏返ることを表し、面積の倍率は $||A|| = 3$ であることが分かります。"))
        self.assertNotIn("abs_det", rules_of("面積の倍率は $|A|$ の絶対値 3 です。"))

    def test_independent_vs_parallel_claim(self):
        bad = "よくある取り違えとして、「一次独立」を「ベクトル同士が平行でないこと」と混同することがありますが、定義はあくまで「他のベクトルで表せないか」です。"
        self.assertIn("independent_parallel", rules_of(bad))
        self.assertNotIn("independent_parallel", rules_of("2 つのベクトルでは、一次独立は平行でないことと同じです。"))

    def test_eigenspace_dimension_below_one(self):
        self.assertIn("eigenspace_dim", rules_of("その固有値に対応する固有空間の次元（固有ベクトルが張る空間の次元）が1未満だと、独立な固有ベクトルを確保できません。"))
        self.assertNotIn("eigenspace_dim", rules_of("固有空間の次元が重複度より小さいと対角化できません。"))

    def test_array_column_spec_is_widened(self):
        s = r"$$ \left(\begin{array}{c|c} 1 & 2 & 1 & 0 \\ 3 & 7 & 0 & 1 \end{array}\right) $$"
        self.assertIn(r"\begin{array}{cc|cc}", MT.tidy(s))
        ok = r"$$\begin{array}{cc|cc} 1 & 2 & 1 & 0 \end{array}$$"
        self.assertEqual(MT.tidy(ok), ok)

    def test_mathbb_lowercase_vectors_become_bold(self):
        s = r"$\mathbb{a}_1 = \begin{pmatrix} 1 \\ 2 \end{pmatrix}$ と $\mathbb{R}^2$"
        self.assertEqual(MT.tidy(s), r"$\boldsymbol{a}_1 = \begin{pmatrix} 1 \\ 2 \end{pmatrix}$ と $\mathbb{R}^2$")


if __name__ == "__main__":
    unittest.main()
