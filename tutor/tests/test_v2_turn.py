"""tutor_v2 v0 の1ターンの処理（core/v2）のテスト。偽の LLM・偽の検索器を使う（ネットワーク不要）。"""
from __future__ import annotations

import json
import os
os.environ.setdefault("TUTOR_ASK_REVEAL", "0")  # 計算の答えをすぐ出す前の流れを確かめる（答えの前の確認は専用のテスト）
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
import openai

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
os.environ.setdefault("TUTOR_CLAIM_CHECK", "0")  # 偽の LLM では文の確かめは動かさない（claim_check は専用のテスト）
os.environ.setdefault("TUTOR_THINK_ANSWER", "0")  # 偽の LLM は考えさせる呼び出しに対応しない（切り替えは専用のテスト）
sys.path.insert(0, str(CORE_DIR))

from calc.engine import compute_direct  # noqa: E402
from v2 import check_question as CQ  # noqa: E402
from v2.turn import Deps, handle_turn, new_state  # noqa: E402
from v2.verify import char_count  # noqa: E402
from v2 import cite  # noqa: E402


def setUpModule():  # 偽の検索結果は実在しない場所なので、本物の出典索引は使わない
    cite.set_index({"entities": {}, "labels": []})


def tearDownModule():
    cite.set_index(None)

CONTRACT_KEYS = {"kind", "text_md", "echo", "steps", "options", "allow_free_text", "check_question", "chips",
                 "citations", "figures", "grounding", "notice", "debug"}
DEBUG_KEYS = {"route", "type_json", "ambiguity", "extraction", "calc_result", "verify", "char_count", "timings_ms"}
TIMING_KEYS = {"m1", "retrieval", "extract", "sympy", "generate", "verify", "total"}

NOFIG = {"inline_figures": False}  # 長さ・書き直しだけを確かめるテストでは図を入れない
DET_TEXT = "[[1,2,3],[2,5,3],[1,0,8]] の行列式を求めて"

GOOD_DET_EXPLAIN = (
    "{{A}} の行列式を、1列目を0にして次数を下げる方法で求めます。\n\n"
    "**① 1列目の (2,1)・(3,1) 成分を0にする**\n{{S1.ops}}\n{{S1.after}}\n\n"
    "**② 2列目の (3,2) 成分を0にする**\n{{S2.ops}}\n{{S2.after}}\n\n"
    "**③ 対角成分を掛ける**\n{{S3.ops}}\n\n"
    "答えは $\\det A = -1$ です。{{check}}"
)
BAD_DET_EXPLAIN = "{{A}} の行列式は 7 です。① まず 12 を引きます。"


def _chunks(text: str, size: int = 9):
    for i in range(0, len(text), size):
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text[i:i + size]))])
    yield SimpleNamespace(choices=[])


def _task(kwargs) -> str:
    m = re.match(r"<!-- task:([\w_]+) -->", kwargs["messages"][0]["content"])
    return m.group(1) if m else "extract"


class FakeLLM:
    """task（system 先頭の印）ごとに返す文を決める。値は文字列・リスト（順に）・関数・例外。"""

    def __init__(self, **handlers):
        self.handlers = {k: (list(v) if isinstance(v, list) else v) for k, v in handlers.items()}
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def tasks(self) -> list[str]:
        return [c["task"] for c in self.calls]

    def _create(self, **kwargs):
        task = _task(kwargs)
        self.calls.append({"task": task, "kwargs": kwargs})
        assert kwargs["stream"] is True
        assert kwargs["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False
        h = self.handlers.get(task, self.handlers.get("*"))
        if h is None and task == "answerable":  # 教科書に答えがあるかの判定：既定は「全部ある」（抜粋[1]）
            h = '{"verdict": "full", "support": [1], "missing": ""}'
        if h is None:
            raise AssertionError(f"unexpected LLM task: {task}")
        if isinstance(h, list):
            out = h.pop(0) if len(h) > 1 else h[0]
        else:
            out = h
        if callable(out) and not isinstance(out, str):
            out = out(kwargs)
        if isinstance(out, BaseException):
            raise out
        return _chunks(out)


SECTIONS = {
    "image": "## 固有値と固有ベクトル（eigenvalues and eigenvectors）",
    "procedure": "## 固有値の求め方（calculation of eigenvalues）",
    "reason": "## 行列の対角化（diagonalizations of matrices）",
    "det": "## 行列式の計算法（calculation method of determinants）",
}


class FakeSearcher:
    def __init__(self, split: bool = True, empty_for: tuple[str, ...] = ()):
        self.split = split
        self.empty_for = empty_for
        self.queries: list[tuple[str, int, bool]] = []

    def search(self, query, top_k=None, generate_answer=False, allow_fail_decompose=None, **kw):
        assert generate_answer is False
        self.queries.append((query, top_k, allow_fail_decompose))
        if any(w in query for w in self.empty_for):
            return {"results": [], "context": ""}
        if "行列式" in query:
            sec = SECTIONS["det"]
        elif not self.split:
            sec = SECTIONS["image"]
        elif re.search(r"求め方|手順|例題", query):
            sec = SECTIONS["procedure"]
        elif re.search(r"応用|使う|対角化|なぜ", query):
            sec = SECTIONS["reason"]
        else:
            sec = SECTIONS["image"]
        results = [{"entity_id": f"ent_{i}", "type": "definition", "section": sec, "latex": "$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$",
                    "content": f"正方行列 A に対し Ax = λx を満たす 0 でないベクトル x があるとき λ を固有値という（{i}）",
                    "rerank_score": 1.0 - i * 0.1} for i in range((top_k or 5))]
        return {"results": results, "context": ""}


def deps(llm, searcher=None):
    return Deps(llm_client=llm, model="fake-model", searcher=searcher or FakeSearcher(), compute=compute_direct)


def classify_json(**over) -> str:
    d = {"goal": "image", "goal_clear": True, "is_linear_algebra": True, "social": False,
         "has_concrete_object": False, "term_only": False, "topic": "固有値", "search_query": "固有値 意味",
         "interpretations": []}
    d.update(over)
    return json.dumps(d, ensure_ascii=False)


# 何を聞きたいかがはっきりしない質問（用語だけの質問は、聞き返さずに答えるので term_only=False）
EIGEN_TERM = classify_json(
    goal="other", goal_clear=False, term_only=False, topic="固有値", search_query="固有値",
    interpretations=[
        {"label": "Ax=λx が図で何を意味するか", "query": "固有値 意味 Ax=λx", "goal": "image"},
        {"label": "固有方程式で固有値を求める手順", "query": "固有値 求め方 固有方程式", "goal": "procedure"},
        {"label": "固有値を求めると何に使えるか（対角化）", "query": "固有値 応用 対角化", "goal": "reason"},
    ])
CLARIFY_OUT = json.dumps({"provisional": "固有値は、$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$ を満たす数 $\\lambda$ です。",
                          "labels": ["$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$ が図で何を意味するか",
                                     "固有方程式で固有値を求める手順", "固有値を求めると何に使えるか（対角化）"]},
                         ensure_ascii=False)
SHORT_ANSWER = "固有値は、$A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$ を満たす数です。教科書の「固有値と固有ベクトル」の節にあります。"


def check_contract(tc: unittest.TestCase, resp: dict):
    tc.assertEqual(set(resp), CONTRACT_KEYS)
    tc.assertTrue(DEBUG_KEYS <= set(resp["debug"]), set(resp["debug"]))
    tc.assertTrue(TIMING_KEYS <= set(resp["debug"]["timings_ms"]))
    tc.assertLessEqual(len(resp["chips"]), 2)
    json.dumps(resp, ensure_ascii=False)   # JSON にできる


@mock.patch.dict(os.environ, {"TUTOR_CALC_TEXT": "llm"})  # モデルが計算の説明を書く経路を確かめる
class CalcRouteTests(unittest.TestCase):
    def test_det_end_to_end_numbers_verified(self):
        llm = FakeLLM(calc_explain=GOOD_DET_EXPLAIN)
        resp, st = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "answer")
        d = resp["debug"]
        self.assertEqual(d["route"], "calc")
        self.assertEqual(d["calc_result"]["structured"]["det"], "-1")
        self.assertTrue(d["verify"]["ok"])
        self.assertFalse(d["verify"]["fallback"])
        self.assertIsNone(resp["notice"])
        self.assertNotIn("{{", resp["text_md"])
        self.assertIn("\\begin{pmatrix}", resp["text_md"])
        self.assertIn("2行 + 1行 × (−2)", resp["text_md"])     # {{S1.ops}} が埋まった（教科書の書き方）
        self.assertEqual(len(resp["steps"]), 3)
        self.assertIn("pmatrix", resp["echo"]["latex"])
        self.assertEqual(resp["echo"]["operation_ja"], "行列式")
        self.assertEqual(llm.tasks(), ["calc_explain"])    # 抽出は規則で済む（LLM なし）
        cq = resp["check_question"]
        self.assertEqual(cq["answer_format"], "number")
        self.assertNotIn("gold", cq)
        self.assertEqual(st["check_q"]["gold"]["type"], "number")
        self.assertNotEqual(st["check_q"]["gold"]["value"], "-1")
        self.assertTrue(resp["citations"])
        self.assertLessEqual(d["char_count"], 800)

    def test_det_wrong_number_regenerates_then_falls_back(self):
        llm = FakeLLM(calc_explain=BAD_DET_EXPLAIN)
        resp, _ = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        v = resp["debug"]["verify"]
        self.assertEqual(llm.tasks().count("calc_explain"), 2)
        self.assertEqual(v["regenerations"], 1)
        self.assertTrue(v["fallback"])
        self.assertIn("7", v["attempts"][0]["not_allowed"])
        self.assertIn("12", v["attempts"][0]["not_allowed"])
        self.assertIsNotNone(resp["notice"])
        self.assertNotIn(" 7 ", resp["text_md"])
        self.assertIn("**答え**", resp["text_md"])
        self.assertIn("-1", resp["text_md"])
        self.assertIn("2行 + 1行 × (−2)", resp["text_md"])

    def test_wrong_then_good_uses_second(self):
        llm = FakeLLM(calc_explain=[BAD_DET_EXPLAIN, GOOD_DET_EXPLAIN])
        resp, _ = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        v = resp["debug"]["verify"]
        self.assertTrue(v["ok"])
        self.assertEqual(v["regenerations"], 1)
        self.assertFalse(v["fallback"])
        # 作り直しの依頼に、使えない数が書いてある
        self.assertIn("7", llm.calls[1]["kwargs"]["messages"][1]["content"].split("使えません:")[1].split("。")[0])

    def test_special_case_no_inverse_is_an_answer(self):
        llm = FakeLLM(calc_explain="{{A}} の逆行列を考えます。\n**① 2次の行列式 ad − bc を計算する**\n{{S1.ops}}\n\n{{answer_text}}")
        resp, st = handle_turn({}, {"text": "1 2 / 2 4 の逆行列"}, deps(llm))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "answer")
        self.assertEqual(resp["debug"]["calc_result"]["special_case"], "no_inverse")
        self.assertIn("逆行列はありません", resp["text_md"])
        self.assertTrue(resp["debug"]["verify"]["ok"])
        self.assertEqual(st["check_q"]["gold"], {"type": "yesno", "value": False})
        self.assertEqual(resp["check_question"]["answer_format"], "yes_no")
        # 類題も逆行列がない行列
        p = CQ.ExtractedProblem.model_validate(st["check_q"]["problem"])
        self.assertEqual(compute_direct(p).special_case, "no_inverse")

    def test_not_square_uses_template(self):
        llm = FakeLLM()
        resp, st = handle_turn({}, {"text": "1 2 3 / 4 5 6 の行列式"}, deps(llm))
        self.assertEqual(resp["kind"], "answer")
        self.assertEqual(resp["debug"]["calc_result"]["special_case"], "not_square")
        self.assertIn("正方行列ではない", resp["text_md"])
        self.assertIsNone(resp["check_question"])
        self.assertEqual(llm.tasks(), [])

    def test_eigen_latex(self):
        explain = ("{{A}} の固有値を求めます。\n**① A − λE をつくる**\n{{S1.after}}\n**② 固有多項式**\n{{S2.value}}\n"
                   "**③ 因数分解**\n{{S3.ops}}\n\n答え: {{answer}}")
        llm = FakeLLM(calc_explain=explain)
        resp, st = handle_turn({}, {"text": r"$\begin{pmatrix}2&1\\1&2\end{pmatrix}$ の固有値を求めて"}, deps(llm))
        self.assertEqual(resp["kind"], "answer")
        self.assertTrue(resp["debug"]["verify"]["ok"], resp["debug"]["verify"])
        self.assertIn("\\lambda", resp["text_md"])
        self.assertEqual(st["check_q"]["gold"]["type"], "set")
        self.assertNotEqual(st["check_q"]["gold"]["value"], ["1", "3"])


class ConfirmAndInputTests(unittest.TestCase):
    TEXT = "次の行列の行列式を計算して: 一番上が 1, 2 で その下が 3, 4"

    def _ex(self, rows):
        return json.dumps({"operation": "det", "matrices": {"A": rows}, "vectors": {}, "params": {},
                           "method_hint": None, "source_text_span": "1, 2 で その下が 3, 4"})

    def test_confirm_matrix_flow(self):
        llm = FakeLLM(extract=[self._ex([["1", "2"], ["3", "5"]]),       # 1回目：数字が合わない
                               self._ex([["1", "2"], ["3", "4"]]),       # 3回の多数決：割れる
                               self._ex([["1", "2"], ["3", "5"]]),
                               self._ex([["2", "1"], ["3", "4"]])],
                      calc_explain="{{A}} の行列式は ad − bc で求めます。\n**① 2次の行列式**\n{{S1.ops}}\n答え: {{answer}}")
        resp, st = handle_turn({}, {"text": self.TEXT}, deps(llm))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "confirm_matrix")
        self.assertEqual([o["label"] for o in resp["options"]], ["合っている", "違う（直す）"])
        self.assertIn("pmatrix", resp["echo"]["latex"])
        self.assertEqual(st["pending"]["type"], "confirm_matrix")
        ex = resp["debug"]["extraction"]
        self.assertIsNotNone(ex["votes3"])
        self.assertEqual(llm.tasks().count("extract"), 4)
        # 合っている → 計算
        resp2, st2 = handle_turn(st, {"choice_id": "confirm_ok"}, deps(llm))
        self.assertEqual(resp2["kind"], "answer")
        self.assertIsNone(st2["pending"])
        self.assertEqual(resp2["debug"]["calc_result"]["operation"], "det")

    def test_confirm_fix_asks_for_grid(self):
        st = new_state()
        st["pending"] = {"type": "confirm_matrix", "problem": {"operation": "det", "matrices": {"A": [["1", "2"], ["3", "5"]]}},
                         "input_text": self.TEXT, "hint": ""}
        resp, st2 = handle_turn(st, {"choice_id": "confirm_fix"}, deps(FakeLLM()))
        self.assertEqual(resp["kind"], "request_input")
        self.assertEqual(st2["pending"], {"type": "request_input", "operation": "det"})

    def test_request_input_then_grid(self):
        llm = FakeLLM(calc_explain="{{A}} の逆行列を求めます。{{answer}}")
        resp, st = handle_turn({}, {"text": "逆行列を求めて"}, deps(llm))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "request_input")
        self.assertIn("行列を教えてください", resp["text_md"])
        self.assertEqual(st["pending"], {"type": "request_input", "operation": "inverse"})
        self.assertEqual(llm.tasks(), [])    # 計算しない・LLM も呼ばない
        resp2, st2 = handle_turn(st, {"text": "", "matrix": {"name": "A", "rows": [["2", "1"], ["1", "1"]], "operation": None}},
                                 deps(llm))
        self.assertEqual(resp2["kind"], "answer")
        self.assertEqual(resp2["debug"]["calc_result"]["structured"]["inverse"], [["1", "-1"], ["-1", "2"]])
        self.assertIsNone(st2["pending"])

    def test_request_input_then_text_matrix(self):
        llm = FakeLLM(calc_explain="{{A}} の逆行列を求めます。{{answer}}")
        _, st = handle_turn({}, {"text": "逆行列を求めて"}, deps(llm))
        resp, _ = handle_turn(st, {"text": "2 1 / 1 1"}, deps(llm))
        self.assertEqual(resp["kind"], "answer")
        self.assertEqual(resp["debug"]["calc_result"]["operation"], "inverse")

    def test_matrix_without_operation_asks_which(self):
        llm = FakeLLM(calc_explain="{{A}} の行列式。{{answer}}")
        resp, st = handle_turn({}, {"text": "[[1,2],[3,4]]"}, deps(llm))
        self.assertEqual(resp["kind"], "request_input")
        self.assertTrue(any(o["id"] == "op:det" for o in resp["options"]))
        resp2, _ = handle_turn(st, {"choice_id": "op:det"}, deps(llm))
        self.assertEqual(resp2["debug"]["calc_result"]["structured"]["det"], "-2")


class CheckQuestionTests(unittest.TestCase):
    def _after_det(self):
        llm = FakeLLM(calc_explain=GOOD_DET_EXPLAIN)
        _, st = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        return st, llm

    def test_correct_answer(self):
        st, llm = self._after_det()
        gold = st["check_q"]["gold"]["value"]
        resp, st2 = handle_turn(st, {"answer": gold}, deps(llm))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "check_result")
        self.assertIn("正解", resp["text_md"])
        self.assertEqual([c["id"] for c in resp["chips"]], ["show_solution", "next_problem"])
        self.assertTrue(st2["check_q"]["solved"])
        self.assertEqual(resp["debug"]["route"], "check_answer")

    def test_wrong_answer_one_point_no_solution(self):
        st, llm = self._after_det()
        gold = int(st["check_q"]["gold"]["value"])
        resp, st2 = handle_turn(st, {"answer": str(gold + 5)}, deps(llm))
        self.assertEqual(resp["kind"], "check_result")
        self.assertNotIn("正解", resp["text_md"])
        self.assertNotIn(str(gold), re.sub(r"\d+列目|\d+行", "", resp["text_md"]))   # 正解を言わない
        self.assertNotIn("pmatrix", resp["text_md"])
        self.assertFalse(st2["check_q"]["solved"])
        self.assertEqual([c["label"] for c in resp["chips"]], ["解き方を見る", "次の問題"])

    def test_free_text_number_is_graded(self):
        st, llm = self._after_det()
        resp, _ = handle_turn(st, {"text": f"{st['check_q']['gold']['value']} です"}, deps(llm))
        self.assertEqual(resp["kind"], "check_result")
        self.assertIn("正解", resp["text_md"])

    def test_show_solution_and_next_problem(self):
        st, llm = self._after_det()
        resp, st2 = handle_turn(st, {"choice_id": "show_solution"}, deps(llm))
        self.assertEqual(resp["kind"], "answer")
        self.assertIn("確認問題の解き方", resp["text_md"])
        resp3, st3 = handle_turn(st2, {"choice_id": "next_problem"}, deps(llm))
        self.assertIsNotNone(resp3["check_question"])
        self.assertNotEqual(st3["check_q"]["id"], st["check_q"]["id"])

    def test_grade_formats(self):
        cq = {"gold": {"type": "matrix", "value": [["1", "-1"], ["-1", "2"]]}, "operation": "inverse"}
        self.assertTrue(CQ.grade(cq, r"\begin{pmatrix}1&-1\\-1&2\end{pmatrix}")["correct"])
        g = CQ.grade(cq, "1 -1 / -1 3")
        self.assertFalse(g["correct"])
        self.assertIn("(2,2)", g["point"])
        cq = {"gold": {"type": "yesno", "value": False}, "operation": "inverse"}
        self.assertTrue(CQ.grade(cq, "いいえ")["correct"])
        self.assertFalse(CQ.grade(cq, "はい")["correct"])
        cq = {"gold": {"type": "set", "value": ["1", "3"]}, "operation": "eigen"}
        self.assertTrue(CQ.grade(cq, "3, 1")["correct"])
        self.assertFalse(CQ.grade(cq, "1, 2")["correct"])
        cq = {"gold": {"type": "number", "value": "-3"}, "operation": "det"}
        self.assertTrue(CQ.grade(cq, "−３")["correct"])
        self.assertIn("符号", CQ.grade(cq, "3")["point"])
        self.assertIsNone(CQ.grade(cq, "わからない")["correct"])
        cq = {"gold": {"type": "tuple", "value": ["2", "1"], "names": ["x", "y"]}, "operation": "solve"}
        self.assertTrue(CQ.grade(cq, "x = 2, y = 1")["correct"])
        self.assertFalse(CQ.grade(cq, "x=1, y=2")["correct"])

    def test_similar_problems_keep_class_and_change_answer(self):
        from calc.schema import ExtractedProblem as P
        cases = [
            P(operation="det", matrices={"A": [["1", "2", "3"], ["2", "5", "3"], ["1", "0", "8"]]}),
            P(operation="inverse", matrices={"A": [["2", "1"], ["1", "1"]]}),
            P(operation="inverse", matrices={"A": [["1", "2"], ["2", "4"]]}),
            P(operation="eigen", matrices={"A": [["2", "1"], ["1", "2"]]}),
            P(operation="diagonalize", matrices={"A": [["1", "1"], ["0", "1"]]}),
            P(operation="eigen", matrices={"A": [["0", "-1"], ["1", "0"]]}),
            P(operation="solve", matrices={"A": [["1", "1"], ["1", "-1"]]}, vectors={"b": ["3", "1"]}),
            P(operation="solve", matrices={"A": [["1", "1"], ["2", "2"]]}, vectors={"b": ["1", "3"]}),
            P(operation="rank", matrices={"A": [["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"]]}),
        ]
        for p in cases:
            res = compute_direct(p)
            cq = CQ.make_check_question(p, res)
            self.assertIsNotNone(cq, p)
            np_ = P.model_validate(cq["problem"])
            r2 = compute_direct(np_)
            self.assertEqual(r2.special_case, res.special_case, p)
            g0 = CQ.gold_of(res)
            if g0["type"] != "yesno":
                self.assertNotEqual(cq["gold"], g0, p)
            self.assertEqual(cq["gold"], CQ.gold_of(r2))
            self.assertNotEqual(np_.matrices, p.matrices)


class ClarifyTests(unittest.TestCase):
    def _llm(self):
        return FakeLLM(classify=EIGEN_TERM, clarify=CLARIFY_OUT, answer_procedure=SHORT_ANSWER,
                       answer_concept=SHORT_ANSWER, answer_reason=SHORT_ANSWER)

    def test_split_clarify_choice_answer_no_repeat(self):
        llm, s = self._llm(), FakeSearcher(split=True)
        resp, st = handle_turn({}, {"text": "固有値って何ですか"}, deps(llm, s))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "clarify")
        self.assertEqual(resp["debug"]["route"], "clarify")
        self.assertEqual(len(resp["options"]), 4)
        self.assertEqual(resp["options"][-1], {"id": "omakase", "label": "おまかせ"})
        self.assertIn("続きはどれにしますか", resp["text_md"])
        self.assertIn("固有値は", resp["text_md"])
        self.assertLessEqual(char_count(resp["text_md"]), 200)
        amb = resp["debug"]["ambiguity"]
        self.assertTrue(amb["split"])
        self.assertEqual(len({p["top_sections"][0] for p in amb["interpretations"]}), 3)
        self.assertTrue(all(q[1] == 3 and q[2] is False for q in s.queries))   # 解釈ごとに上位3件・分解なし
        self.assertEqual(st["pending"]["type"], "clarify")
        self.assertIn("固有値", st["clarify_used"])
        # 選択 → クエリを書き換えて再検索 → 手順のテンプレート
        n = len(s.queries)
        resp2, st2 = handle_turn(st, {"choice_id": "opt2"}, deps(llm, s))
        self.assertEqual(resp2["kind"], "answer")
        self.assertEqual(resp2["debug"]["route"], "procedure")
        self.assertIn("固有方程式で固有値を求める手順", s.queries[n][0])
        self.assertEqual(s.queries[n][1], 5)
        self.assertIn("answer_procedure", llm.tasks())
        self.assertIsNone(st2["pending"])
        self.assertTrue(any(c["id"].startswith("alt:") for c in resp2["chips"]))
        self.assertEqual(resp2["citations"][0]["label"], "教科書「固有値の求め方」")   # 選んだ切り口の再検索の節
        # 同じ話題で2回は聞かない
        resp3, _ = handle_turn(st2, {"text": "固有値って何ですか"}, deps(llm, s))
        self.assertEqual(resp3["kind"], "answer")
        self.assertEqual(resp3["debug"]["ambiguity"]["gate"], "already_clarified_topic")

    def test_omakase_is_first_option(self):
        llm, s = self._llm(), FakeSearcher(split=True)
        _, st = handle_turn({}, {"text": "固有値って何ですか"}, deps(llm, s))
        resp, _ = handle_turn(st, {"choice_id": "omakase"}, deps(llm, s))
        self.assertEqual(resp["debug"]["route"], "concept")
        self.assertTrue(resp["debug"]["ambiguity"]["omakase"])

    def test_free_text_while_pending_is_new_question(self):
        llm, s = self._llm(), FakeSearcher(split=True)
        _, st = handle_turn({}, {"text": "固有値って何ですか"}, deps(llm, s))
        llm.handlers["classify"] = classify_json(goal="image", topic="行列式", search_query="行列式 意味")
        resp, st2 = handle_turn(st, {"text": "行列式って何を表すの？"}, deps(llm, s))
        self.assertEqual(resp["kind"], "answer")
        self.assertEqual(resp["debug"]["dropped_pending"], "clarify")
        self.assertIsNone(st2["pending"])

    def test_no_split_answers_directly(self):
        llm, s = self._llm(), FakeSearcher(split=False)
        resp, st = handle_turn({}, {"text": "固有値って何ですか"}, deps(llm, s))
        self.assertEqual(resp["kind"], "answer")
        self.assertFalse(resp["debug"]["ambiguity"]["split"])
        self.assertEqual(st["clarify_used"], [])

    def test_option_without_hits_is_dropped(self):
        llm, s = self._llm(), FakeSearcher(split=True, empty_for=("応用",))
        resp, _ = handle_turn({}, {"text": "固有値って何ですか"}, deps(llm, s))
        self.assertEqual(resp["kind"], "clarify")
        self.assertEqual(len(resp["options"]), 3)   # 2つ＋おまかせ
        self.assertIn("固有値を求めると何に使えるか（対角化）", resp["debug"]["ambiguity"]["dropped"])

    def test_concrete_computation_is_not_clarified(self):
        llm = FakeLLM(calc_explain=GOOD_DET_EXPLAIN)
        resp, _ = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        self.assertNotIn("classify", llm.tasks())
        self.assertNotEqual(resp["kind"], "clarify")


@mock.patch.dict(os.environ, {"TUTOR_CALC_TEXT": "llm"})  # モデルが計算の説明を書く経路を確かめる
class LengthAndChipsTests(unittest.TestCase):
    LONG = "\n\n".join(["固有値は行列の性質を表す大切な数です。" * 10 + " $A\\boldsymbol{x}=\\lambda\\boldsymbol{x}$"] * 5)

    def test_800_chars_cut_after_one_shorten(self):
        llm = FakeLLM(classify=classify_json(goal="image", search_query="固有値 意味"),
                      answer_concept=self.LONG, shorten=self.LONG)
        resp, _ = handle_turn({}, {"text": "固有値の意味をイメージで教えて", "prefs": NOFIG}, deps(llm, FakeSearcher(split=False)))
        self.assertEqual(resp["kind"], "answer")
        self.assertGreater(char_count(self.LONG), 800)
        self.assertLessEqual(char_count(resp["text_md"]), 800)
        self.assertEqual(llm.tasks().count("shorten"), 1)
        L = resp["debug"]["verify"]["length"]
        self.assertTrue(L["cut"])
        self.assertEqual(L["shorten_calls"], 1)
        self.assertEqual(resp["debug"]["char_count"], char_count(resp["text_md"]))

    def test_800_chars_shorten_succeeds(self):
        llm = FakeLLM(classify=classify_json(goal="image"), answer_concept=self.LONG, shorten=SHORT_ANSWER)
        resp, _ = handle_turn({}, {"text": "固有値の意味をイメージで教えて", "prefs": NOFIG}, deps(llm, FakeSearcher(split=False)))
        self.assertEqual(resp["text_md"], SHORT_ANSWER)
        self.assertFalse(resp["debug"]["verify"]["length"]["cut"])

    def test_forbidden_phrases_removed(self):
        llm = FakeLLM(classify=classify_json(goal="reason"),
                      answer_reason="核心はこうです。\nすごいですね、さすがです。\n分かりましたか？\n最後の文です。")
        resp, _ = handle_turn({}, {"text": "なぜ det(A−λE)=0 を解くの？"}, deps(llm, FakeSearcher(split=False)))
        self.assertEqual(resp["debug"]["route"], "reason")
        self.assertNotIn("分かりましたか", resp["text_md"])
        self.assertNotIn("さすが", resp["text_md"])
        self.assertIn("最後の文です。", resp["text_md"])

    def test_chips_regenerate_without_new_retrieval(self):
        llm = FakeLLM(classify=classify_json(goal="procedure"), answer_procedure=SHORT_ANSWER,
                      rewrite_detail="詳しい説明です。", rewrite_shorter="短い説明です。")
        s = FakeSearcher(split=False)
        _, st = handle_turn({}, {"text": "固有値の求め方を教えて", "prefs": NOFIG}, deps(llm, s))
        n = len(s.queries)
        resp, st = handle_turn(st, {"choice_id": "more_detail", "prefs": NOFIG}, deps(llm, s))
        self.assertEqual(resp["text_md"], "詳しい説明です。")
        resp, st = handle_turn(st, {"choice_id": "shorter", "prefs": NOFIG}, deps(llm, s))
        self.assertEqual(resp["text_md"], "短い説明です。")
        self.assertEqual(len(s.queries), n)
        resp, _ = handle_turn(st, {"choice_id": "figure"}, deps(llm, s))
        self.assertEqual(resp["kind"], "short")
        self.assertIn("図はありません", resp["text_md"])

    def test_calc_chip_regenerates_with_verification(self):
        llm = FakeLLM(calc_explain=[GOOD_DET_EXPLAIN, "短く：{{A}} → {{S2.after}}、答え {{answer}}"])
        _, st = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        resp, _ = handle_turn(st, {"choice_id": "shorter"}, deps(llm))
        self.assertEqual(resp["kind"], "answer")
        self.assertTrue(resp["debug"]["verify"]["ok"])
        self.assertIn("短く", resp["text_md"])


@mock.patch.dict(os.environ, {"TUTOR_CALC_TEXT": "llm"})  # モデルが計算の説明を書く経路を確かめる
class RouterAndErrorTests(unittest.TestCase):
    def test_greeting_short_without_llm(self):
        llm = FakeLLM()
        resp, _ = handle_turn({}, {"text": "こんにちは"}, deps(llm))
        self.assertEqual(resp["kind"], "short")
        self.assertEqual(llm.tasks(), [])

    def test_off_topic_short(self):
        llm = FakeLLM(classify=classify_json(is_linear_algebra=False, goal="other", search_query="おすすめの映画"))
        # 教科書に近い塊が無い（偽の検索は何にでも高い点を返すので、この質問では空にする）
        resp, _ = handle_turn({}, {"text": "おすすめの映画は？"}, deps(llm, FakeSearcher(empty_for=("映画",))))
        self.assertEqual(resp["kind"], "short")
        self.assertEqual(resp["debug"]["route"], "other")

    def test_off_topic_rescued_when_textbook_has_it(self):
        # 「a + b = b + a ってなんで？」を線形代数ではないと判定しても、教科書に近い塊があれば答える
        llm = FakeLLM(classify=classify_json(is_linear_algebra=False, goal="reason"))
        resp, _ = handle_turn({}, {"text": "a+b=b+a ってなんで成り立つの？"}, deps(llm))
        self.assertNotEqual(resp["kind"], "short")
        self.assertIn("offtopic_rescued", resp["debug"])

    def test_llm_down_is_error_and_state_unchanged(self):
        req = httpx.Request("POST", "http://x/v1/chat/completions")
        llm = FakeLLM(classify=openai.APIConnectionError(request=req))
        st0 = new_state()
        st0["clarify_used"] = ["行列式"]
        resp, st = handle_turn(st0, {"text": "固有値って何ですか"}, deps(llm))
        check_contract(self, resp)
        self.assertEqual(resp["kind"], "error")
        self.assertIn("AIサーバー", resp["text_md"])
        self.assertEqual(st, st0)

    def test_llm_down_during_calc_explain(self):
        req = httpx.Request("POST", "http://x/v1/chat/completions")
        llm = FakeLLM(calc_explain=openai.APITimeoutError(request=req))
        resp, _ = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        self.assertEqual(resp["kind"], "error")

    def test_state_is_json_serialisable_across_turns(self):
        llm = FakeLLM(calc_explain=GOOD_DET_EXPLAIN)
        _, st = handle_turn({}, {"text": DET_TEXT}, deps(llm))
        st = json.loads(json.dumps(st, ensure_ascii=False))
        resp, st = handle_turn(st, {"answer": st["check_q"]["gold"]["value"]}, deps(llm))
        self.assertIn("正解", resp["text_md"])
        self.assertEqual(st["turn"], 2)
        self.assertEqual(len(st["history"]), 4)


if __name__ == "__main__":
    unittest.main()
