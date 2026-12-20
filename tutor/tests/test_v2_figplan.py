"""テンプレートの図の計画：使う条件（コードが決める）、前後の文の確かめ、定型文への差し替え、計算の回答への付け方。"""
from __future__ import annotations

import json
import os
os.environ.setdefault("TUTOR_ASK_REVEAL", "0")  # 計算の答えをすぐ出す前の流れを確かめる（答えの前の確認は専用のテスト）
import sys
import unittest
from pathlib import Path

os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from test_v2_turn import FakeLLM, FakeSearcher, classify_json, deps  # noqa: E402
from v2 import cite, units  # noqa: E402
from v2 import figplan as FP  # noqa: E402
from v2.turn import handle_turn  # noqa: E402

POS = {"固有ベクトルってどういう意味？": "eigen", "固有値の求め方を教えて": "eigen",
       "行列式が負ってどういうこと？": "linmap", "行列式が0だとどうなる？": "linmap", "行列って何を表しているの？": "linmap",
       "連立方程式の解がないのはどんなとき？": "solve", "解が無数にあるってどういうこと？": "solve"}
NEG = ["固有多項式の展開のしかたは？", "行列式の計算方法は？", "3元連立方程式の解き方", "転置行列の求め方", "内積の計算",
       "余因子って何？", "サラスの方法を教えて", "3×3 行列の固有値の求め方"]


class SelectTests(unittest.TestCase):
    def test_positive(self):
        for q, t in POS.items():
            p = FP.select(q, None)
            self.assertIsNotNone(p, q)
            self.assertEqual(p["template"], t, q)
            self.assertTrue(p["look"] and p["learn"] and p["svg"].startswith("<svg"))

    def test_negative(self):
        for q in NEG:
            self.assertIsNone(FP.select(q, None), q)

    def test_hidden_template_not_selected(self):
        self.assertIsNone(FP.select("固有ベクトルってどういう意味？", None, hidden={"T:eigen"}))

    def test_case_specific_example(self):
        self.assertEqual(FP.select("連立方程式の解がないのはどんなとき？", None)["data"]["case"], "none")
        self.assertEqual(FP.select("解が無数にあるってどういうこと？", None)["data"]["case"], "infinite")
        self.assertEqual(FP.select("行列式が負ってどういうこと？", None)["data"]["det"], "-3")

    def test_figure_follows_the_students_own_equations(self):
        # 「x=y=0 以外に解がない」は解が 1 つ。前は「解がない」で解なしの例の図を出していた（hv60 の i134）
        p = FP.select("2x+3y=0, x+4y=0 って、x=y=0 以外に解がないらしいけどなんで？", None)
        self.assertEqual((p["template"], p["data"]["case"]), ("solve", "unique"))
        self.assertIn("質問の連立方程式", p["where"])
        self.assertEqual(FP.select("x+y=1, 2x+2y=3 ってなんで解がないの？", None)["data"]["case"], "none")
        # 学生の言葉（「解なしだよね？」）より 0 = 0 を先に見る
        self.assertEqual(FP.select("掃き出して 0=0 の行が出たら、解なしってことだよね？", None)["data"]["case"], "infinite")

    def test_no_unrelated_example_when_question_has_its_own_math(self):
        for q in ("1次独立か調べるために c1a1+c2a2+c3a3=0 を掃き出したら 0=0 になった。解なしだよね？",
                  "複素数に 1+i をかけるのって、1次変換として見るとどんな行列になるの？",
                  "E は A とかけ算の順番を入れかえてもいい行列ってことでいいよね？"):
            self.assertIsNone(FP.select(q, None), q)
        self.assertIsNotNone(FP.select("なぜ det(A−λE)=0 を解くの？", None))

    def test_no_example_matrix_when_question_writes_matrices_or_points_in_other_notations(self):
        # 行列を (1 2 / 1 3) や LaTeX で 2 つ書いた質問・点の座標を書いた質問に、例の行列 (2 1 / 1 2) の図を付けない
        for q in ("1次変換 f の行列が (1 2 / 1 3)、g の行列が (2 0 / 1 1)。点 P を f で移してから g で移すと Q(-2,-3) になる。P を求めて",
                  "f を A=\\begin{pmatrix}1&2\\\\1&3\\end{pmatrix}、g を B=\\begin{pmatrix}2&0\\\\1&1\\end{pmatrix} で表される1次変換とする。"
                  "g∘f で点 P が Q に移る。P は？",
                  "(1,0) が (2,1) に、(0,1) が (1,3) に移る1次変換の行列は？"):
            self.assertIsNone(FP.select(q, []), q)
        # 質問の行列が 2×2 で 1 つなら、その行列で描く（今までどおり）
        plan = FP.select("1次変換の行列が (1 2 / 1 3) のとき、どんな変換？", [])
        self.assertEqual((plan or {}).get("data", {}).get("A"), [["1", "2"], ["1", "3"]])
        # 数の無い質問は、例の行列で描く（今までどおり）
        self.assertEqual((FP.select("1次変換って何？", []) or {}).get("template"), "linmap")

    def test_rotation_matrix_gets_rotating_figure(self):
        # 「回転行列」の「転」が「転置行列」を除く条件に当たり、図が出なかった
        for q in ("回転行列って何？", "回転移動を表す行列は？"):
            p = FP.select(q, None)
            self.assertEqual(p["template"], "linmap", q)
            self.assertEqual(p["data"]["A"], [["0", "-1"], ["1", "0"]])
            self.assertEqual(p["data"]["rot_deg"], 90)
            self.assertIn("90° の回転", p["learn"])
        self.assertIsNone(FP.select("転置行列って何？", None))
        self.assertIsNone(FP.select("回転行列の固有値は？", None))  # 例の行列の固有値の図は合わない
        self.assertNotIn("rot_deg", FP.select("1次変換で図形はどう変わるの？", None)["data"])


class CheckEnsureTests(unittest.TestCase):
    def setUp(self):
        self.p = FP.select("固有ベクトルってどういう意味？", None)

    def test_good_text_passes(self):
        t = ("固有ベクトルは向きが変わらないベクトルです。\n\n下の図で、x と Ax が同じ直線に乗るところを探してください。\n\n"
             "[[fig:T1]]\n\n同じ直線に乗る方向が固有ベクトルで、倍率が固有値 λ = 3, −1 です。")
        self.assertEqual(FP.check(t, self.p), [])

    def test_problems_found_and_fixed(self):
        bad = "固有ベクトルの説明です。\n\n[[fig:T1]]\n\nこの図から 7 倍だと分かります。"
        probs = FP.check(bad, self.p)
        self.assertTrue(any("直前" in x for x in probs))
        self.assertTrue(any("7" in x for x in probs))
        fixed = FP.ensure(bad, self.p)
        self.assertEqual(FP.check(fixed, self.p), [])
        self.assertNotIn("7 倍", fixed)
        self.assertEqual(fixed.count("[[fig:T1]]"), 1)

    def test_missing_token_is_added(self):
        fixed = FP.ensure("説明だけです。", self.p)
        self.assertIn("[[fig:T1]]", fixed)
        self.assertEqual(FP.check(fixed, self.p), [])


class TurnTests(unittest.TestCase):
    def setUp(self):
        cite.set_index({"entities": {}, "labels": []})
        units.set_data([])

    def tearDown(self):
        cite.set_index(None)
        units.set_data(None)

    def _run(self, answers):
        llm = FakeLLM(classify=classify_json(goal="image", topic="固有ベクトル"), answer_concept=answers)
        return handle_turn({}, {"text": "固有ベクトルってどういう意味？"}, deps(llm, FakeSearcher(split=False)))

    def test_good_use(self):
        good = ("固有ベクトルは向きが変わらないベクトルです。\n\n下の図で、x と Ax が同じ直線に乗るところを探してください。\n\n"
                "[[fig:T1]]\n\n同じ直線に乗る方向が固有ベクトルで、倍率が固有値 λ = 3, −1 です。")
        resp, _ = self._run(good)
        figs = [f for f in resp["figures"] if f.get("kind") == "template"]
        self.assertEqual(len(figs), 1)
        self.assertEqual(figs[0]["template"], "eigen")
        self.assertEqual([e["lambda"] for e in figs[0]["data"]["eigs"]], ["-1", "3"])  # 計算の手順と同じ小さい順
        self.assertNotIn("figure_fallback", resp["debug"]["verify"]["quality"])

    def test_progress_stages(self):
        events = []
        good = ("固有ベクトルは向きが変わらないベクトルです。\n\n下の図で、x と Ax が同じ直線に乗るところを探してください。\n\n"
                "[[fig:T1]]\n\n同じ直線に乗る方向が固有ベクトルで、倍率が固有値 λ = 3, −1 です。")
        bad = "固有ベクトルの説明です。\n\n[[fig:T1]]\n\n7 倍です。"
        llm = FakeLLM(classify=classify_json(goal="image", topic="固有ベクトル"), answer_concept=[bad, good])
        handle_turn({}, {"text": "固有ベクトルってどういう意味？"}, deps(llm, FakeSearcher(split=False)),
                    on_progress=events.append)
        drafts = [e for e in events if e["type"] == "draft"]
        events = [e for e in events if e["type"] == "stage"]
        keys = [e["key"] for e in events]
        # 書いている途中の下書き：1 回目と書き直しの 2 回分が届き、図の印は伏せてある
        self.assertEqual(sorted({d["attempt"] for d in drafts}), [0, 1])
        self.assertTrue(all("[[fig:" not in d["text"] for d in drafts))
        self.assertTrue(drafts[-1]["text"].startswith("固有ベクトルは"))
        self.assertEqual(keys[0], "m1")
        self.assertIn("retrieval", keys)
        self.assertIn("generate", keys)
        self.assertIn("regenerate", keys)  # 1回目が確かめに通らず書き直した
        self.assertLess(keys.index("generate"), keys.index("verify"))
        self.assertTrue(all(e["label"] and e["done_label"] for e in events))

    def test_progress_callback_failure_does_not_break_answer(self):
        def boom(ev):
            raise RuntimeError("表示側の失敗")
        llm = FakeLLM(classify=classify_json(goal="image", topic="固有ベクトル"), answer_concept="固有ベクトルの説明です。")
        resp, _ = handle_turn({}, {"text": "固有ベクトルってどういう意味？"}, deps(llm, FakeSearcher(split=False)),
                              on_progress=boom)
        self.assertNotEqual(resp["kind"], "error")

    def test_bad_use_regenerates_then_falls_back(self):
        bad = "固有ベクトルの説明です。\n\n[[fig:T1]]\n\n7 倍です。"
        resp, _ = self._run([bad, bad])
        q = resp["debug"]["verify"]["quality"]
        self.assertTrue(q["attempts"][0]["figure"])
        self.assertTrue(q.get("figure_fallback"))
        self.assertIn("同じ直線に乗るところを探してみてください", resp["text_md"])
        self.assertEqual(len([f for f in resp["figures"] if f.get("kind") == "template"]), 1)

    def test_calc_answer_gets_figure_after_steps(self):
        llm = FakeLLM(calc_explain="{{A}} の固有値を求めます。答えは {{answer}} です。")
        resp, _ = handle_turn({}, {"text": "[[1,1],[4,1]] の固有値と固有ベクトルを求めて"}, deps(llm))
        figs = [f for f in resp["figures"] if f.get("kind") == "template"]
        self.assertEqual([f["template"] for f in figs], ["eigen"])
        self.assertNotIn("[[fig:", resp["text_md"])


class SolveStepsTests(unittest.TestCase):
    def test_no_op_steps_dropped_and_zero_row_text(self):
        p = FP.solve_plan(*FP.DEFAULTS["solve_none"])
        texts = [st["text"] for st in p["data"]["steps"]]
        self.assertEqual(texts, ["x + y = 1 ／ 2x + 2y = 3", "x + y = 1 ／ 0x + 0y = 1"])
        self.assertIn("0x + 0y = 1", p["look"])


if __name__ == "__main__":
    unittest.main()
