"""教科書外・一部だけの回答：計算済みの例（エンジン）と、用語表の規則による書き直し。ネットワークなし。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from test_v2_turn import FakeLLM, FakeSearcher, classify_json, deps  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2 import worked_example as WE  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

PLAN_RANK = json.dumps({"use_example": True, "operation": "rank", "matrices": {"A": [["1", "2", "3"], ["2", "4", "6"], ["1", "1", "1"]]},
                        "vectors": {}, "params": {}, "reason": "ランクが行数より小さい例"}, ensure_ascii=False)
NONE = json.dumps({"verdict": "none", "support": [], "missing": ""})
GOOD = "ランクは階段形の0でない行の数です。\n\n例として {{A}} を考えます。\n{{S1.ops}}\n{{S1.after}}\n\n答えは {{answer}} です。"
BAD_NUM = "ランクは階段形の0でない行の数です。例として {{A}} を考えると、答えは 7 です。"


class WorkedExampleTests(unittest.TestCase):
    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})
        units.set_data([])

    def tearDown(self):
        cite.set_index(None)
        units.set_data(None)

    def _turn(self, **handlers):
        llm = FakeLLM(classify=classify_json(goal="procedure", topic="ランク", search_query="ランク 求め方"),
                      answerable=NONE, **handlers)
        resp, st = handle_turn({}, {"text": "行列のランクの求め方を教えて"}, deps(llm, FakeSearcher(split=False)))
        return resp, llm

    def test_validate(self):
        p, why = WE.validate(json.loads(PLAN_RANK))
        self.assertEqual((p.operation, why), ("rank", "ok"))
        bad = json.loads(PLAN_RANK)
        bad["matrices"]["A"][0][0] = "12"
        self.assertEqual(WE.validate(bad)[1], "not_small_int:A")
        self.assertEqual(WE.validate({"use_example": False, "operation": "none"})[1], "no_example")
        self.assertTrue(WE.validate({**json.loads(PLAN_RANK), "operation": "svd_unknown"})[1].startswith("unsupported_op"))

    def test_trivial_examples_rejected(self):
        from calc.schema import ExtractedProblem
        J = ExtractedProblem(operation="jordan", matrices={"A": [["2", "1"], ["0", "2"]]})
        self.assertEqual(WE.trivial_reason(J), "すでにジョルダン標準形")
        D = ExtractedProblem(operation="diagonalize", matrices={"A": [["2", "0"], ["0", "3"]]})
        self.assertEqual(WE.trivial_reason(D), "すでに対角行列")
        L = ExtractedProblem(operation="lu", matrices={"A": [["2", "1"], ["0", "3"]]})
        self.assertEqual(WE.trivial_reason(L), "すでに三角行列")
        ok = ExtractedProblem(operation="jordan", matrices={"A": [["3", "1"], ["-1", "1"]]})
        self.assertIsNone(WE.trivial_reason(ok))

    def test_example_rendered_and_verified(self):
        resp, llm = self._turn(example_plan=PLAN_RANK, answer_procedure=GOOD)
        self.assertEqual(resp["grounding"], "none")
        self.assertNotIn("{{", resp["text_md"])
        self.assertIn("rank", resp["text_md"])  # 答え（rank A = 2）が埋まっている
        q = resp["debug"]["verify"]["quality"]
        self.assertTrue(q["attempts"][0]["numbers"]["ok"])
        self.assertNotIn("regenerated", q)
        user = [c for c in llm.calls if c["task"] == "answer_procedure"][0]["kwargs"]["messages"][-1]["content"]
        self.assertIn("計算済みの例", user)
        self.assertIn("{{S1.after}}", user)

    def test_wrong_number_regenerates_then_fallback(self):
        resp, llm = self._turn(example_plan=PLAN_RANK, answer_procedure=[BAD_NUM, BAD_NUM, "説明だけです。"])
        q = resp["debug"]["verify"]["quality"]
        self.assertTrue(q.get("regenerated"))
        self.assertEqual(q["attempts"][0]["numbers"]["not_allowed"], ["7"])
        self.assertTrue(q.get("fallback_example"))
        self.assertIn("**計算の例**", resp["text_md"])
        self.assertNotIn(" 7 ", resp["text_md"])
        fix_user = [c for c in llm.calls if c["task"] == "answer_procedure"][1]["kwargs"]["messages"][-1]["content"]
        self.assertIn("7", fix_user)

    def test_made_up_matrix_is_caught(self):
        # 数はすべて「使ってよい数」なのに、行列としては計算結果に無い（実際に起きた作り話）
        made_up = "例として次の行列を考えます。$$\\begin{pmatrix} 1 & 2 & 1 \\\\ 2 & 3 & 0 \\\\ 1 & 1 & 1 \\end{pmatrix}$$ 答えは {{answer}} です。"
        resp, llm = self._turn(example_plan=PLAN_RANK, answer_procedure=[made_up, GOOD])
        q = resp["debug"]["verify"]["quality"]
        self.assertTrue(q["attempts"][0]["numbers"]["structures_bad"])
        self.assertTrue(q["attempts"][1]["numbers"]["ok"])
        self.assertNotIn("2 & 3 & 0", resp["text_md"])

    def test_correct_written_matrix_and_vector_pass(self):
        from calc.engine import compute_direct
        from v2 import generate as G
        p, _ = WE.validate(json.loads(PLAN_RANK))
        res = compute_direct(p)
        ex = {"problem": p, "result": res, "ph": G.placeholders(p, res), "allowed": set()}
        ok_text = ("$$\\begin{pmatrix} 1 & 2 & 3 \\\\ 0 & 0 & 0 \\\\ 0 & -1 & -2 \\end{pmatrix}$$ "
                   "1行目は (1, 2, 3) です。(2,1)・(3,1) 成分を0にし、(2,2) 成分を見ます。一般形 $\\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}$")
        self.assertEqual(WE.check_structures(ok_text, ex), [])

    def test_no_example_forbids_numeric_matrices(self):
        no_plan = json.dumps({"use_example": False, "operation": "none", "matrices": {}, "vectors": {}, "params": {}, "reason": ""})
        numeric = "例えば $\\begin{pmatrix} 1 & 2 \\\\ 3 & 4 \\end{pmatrix}$ のトレースは 5 です。"
        symbolic = "トレースは対角成分の和 $\\mathrm{tr}\\,A = a_{11} + a_{22} + \\cdots + a_{nn}$ です。"
        resp, llm = self._turn(example_plan=no_plan, answer_procedure=[numeric, symbolic])
        q = resp["debug"]["verify"]["quality"]
        self.assertTrue(q["attempts"][0]["numbers"]["unchecked_numeric"])
        self.assertEqual(resp["text_md"], symbolic)
        first_user = [c for c in llm.calls if c["task"] == "answer_procedure"][0]["kwargs"]["messages"][-1]["content"]
        self.assertIn("数値の例は書かない", first_user)
        self.assertEqual(q["unchecked_numeric_left"], [])

    def test_rule_violation_regenerates(self):
        bad = "行の入れ替え（Ⅰ）を使って階段形にします。"
        good = "行の入れ替え（Ⅲ）も使って階段形にします。"
        resp, llm = self._turn(example_plan=json.dumps({"use_example": False, "operation": "none", "matrices": {}, "vectors": {},
                                                        "params": {}, "reason": ""}), answer_procedure=[bad, good])
        q = resp["debug"]["verify"]["quality"]
        self.assertEqual(q["attempts"][0]["rules"][0]["rule"], "row_op_label")
        self.assertEqual(resp["text_md"], good)
        self.assertEqual(q["rules_left"], [])
        fix_user = [c for c in llm.calls if c["task"] == "answer_procedure"][1]["kwargs"]["messages"][-1]["content"]
        self.assertIn("教科書と食い違っています", fix_user)


if __name__ == "__main__":
    unittest.main()
