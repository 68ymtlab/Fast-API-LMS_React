"""規則の振り分け：「どうやって計算するの？」は手順の質問（計算に回して行列を求めない）。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from v2.router import rule_route  # noqa: E402


class RouterRuleTests(unittest.TestCase):
    def test_how_to_questions_are_not_calc(self):
        for t in ("外積ってどうやって計算するの？", "行列式はどのように計算する？", "逆行列ってどうすれば求められる？"):
            self.assertIsNone(rule_route(t), t)

    def test_imperative_without_data_asks_for_input(self):
        self.assertEqual(rule_route("逆行列を求めて")["route"], "request_input")

    def test_matrix_with_operation_is_calc(self):
        self.assertEqual(rule_route("1 2 / 3 4 の行列式")["route"], "calc")


if __name__ == "__main__":
    unittest.main()
