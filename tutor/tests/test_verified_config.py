"""監査したときの設定と、いまの設定の食い違いを知らせる（app/verified_config.py）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import verified_config as VC  # noqa: E402

# 教科書の本文のデータは git に入っていない（CI には無い）ので、あるファイルを指しておく
GOOD = {"TUTOR_FLOW": "qa", "TUTOR_THINK_ANSWER": "all", "TUTOR_REASONING_EFFORT": "low", "TUTOR_UNITS_FILE": __file__}
NO_SETTINGS = {"TUTOR_UNITS_FILE": __file__}


class VerifiedConfigTests(unittest.TestCase):
    def test_same_settings_have_no_difference(self):
        self.assertEqual(VC.differences(VC.VERIFIED_MODEL, GOOD), [])
        self.assertEqual(VC.snapshot(VC.VERIFIED_MODEL, {**GOOD, "TUTOR_AUX_FIGS": "1"}),
                         {"verified": True, "differences": [], "aux_figs": True})
        # 参考図を出さない設定も、監査した設定の範囲内
        self.assertTrue(VC.snapshot(VC.VERIFIED_MODEL, GOOD)["verified"])
        self.assertEqual(len(VC.startup_lines(VC.VERIFIED_MODEL, GOOD)), 1)

    def test_missing_settings_are_reported_one_by_one(self):
        diff = VC.differences(VC.VERIFIED_MODEL, NO_SETTINGS)
        self.assertEqual(len(diff), 3)
        self.assertTrue(any(d.startswith("TUTOR_FLOW=") for d in diff))
        lines = VC.startup_lines(VC.VERIFIED_MODEL, NO_SETTINGS)
        self.assertIn("【注意】", lines[0])
        self.assertEqual(len(lines), 4)

    def test_a_different_value_or_model_is_reported(self):
        self.assertEqual(len(VC.differences(VC.VERIFIED_MODEL, {**GOOD, "TUTOR_REASONING_EFFORT": "medium"})), 1)
        diff = VC.differences("Qwen/Qwen3.8-27B-FP8", GOOD)  # 管理画面でモデルを切り替えた場合も同じ
        self.assertEqual(len(diff), 1)
        self.assertIn("Qwen/Qwen3.8-27B-FP8", diff[0])
        self.assertFalse(VC.snapshot("vllm-local", GOOD)["verified"])  # 別名では、どのモデルか分からない

    def test_missing_textbook_data_is_reported(self):
        env = {**GOOD, "TUTOR_UNITS_FILE": "/no/such/units_v2.json"}
        self.assertFalse(VC.snapshot(VC.VERIFIED_MODEL, env)["verified"])
        self.assertIn("教科書の本文のデータがない", VC.differences(VC.VERIFIED_MODEL, env)[0])


if __name__ == "__main__":
    unittest.main()
