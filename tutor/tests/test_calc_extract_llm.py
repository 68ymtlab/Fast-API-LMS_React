"""calc.extract_llm / calc.prompts: LLM での問題の書き出しのテスト（偽のストリーミング client を使う。ネットワーク不要）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai

CORE_DIR = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE_DIR))

from calc.extract_llm import (  # noqa: E402
    VOTE_TEMPERATURE,
    extract_problem,
    find_json_object,
    parse_llm_output,
)
from calc.prompts import (  # noqa: E402
    EXTRACTION_RESPONSE_FORMAT,
    FEW_SHOTS,
    MATRIX_NAMES,
    OPERATIONS,
    VECTOR_NAMES,
    build_messages,
)
from calc.schema import ExtractedProblem  # noqa: E402
from llm_errors import LLMDownAbort  # noqa: E402

# LLM なしでは読めない文（操作が分からない書き方）
HARD_TEXT = "えっと、Aは上から 1 2、3 4 で、これのぎゃくってどうやるの"

GOOD = {
    "operation": "inverse",
    "matrices": {"A": [["1", "2"], ["3", "4"]]},
    "vectors": {}, "params": {}, "method_hint": None,
    "source_text_span": "1 2、3 4",
}


def _chunks(text: str, size: int = 7):
    for i in range(0, len(text), size):
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text[i:i + size]))])
    yield SimpleNamespace(choices=[])   # 最後の usage だけの塊（choices が空）


class FakeClient:
    """OpenAI 互換の client.chat.completions.create(stream=True) の偽物。outputs を順に返す。"""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        out = self.outputs.pop(0) if len(self.outputs) > 1 else self.outputs[0]
        if isinstance(out, BaseException):
            raise out
        return _chunks(out)


class NoCallClient(FakeClient):
    def __init__(self):
        super().__init__([""])

    def _create(self, **kwargs):  # pragma: no cover - 呼ばれたら失敗
        raise AssertionError("LLM が呼ばれた")


class ExtractProblemTests(unittest.TestCase):
    def test_success_streams_with_schema_and_no_thinking(self):
        client = FakeClient([json.dumps(GOOD, ensure_ascii=False)])
        r = extract_problem(HARD_TEXT, client=client, model="m")
        self.assertTrue(r.used_llm)
        self.assertEqual(len(r.candidates), 1)
        self.assertEqual(r.candidates[0].operation, "inverse")
        self.assertEqual(r.candidates[0].matrices["A"], [["1", "2"], ["3", "4"]])
        self.assertEqual(r.errors, [])
        kw = client.calls[0]
        self.assertIs(kw["stream"], True)
        self.assertEqual(kw["model"], "m")
        self.assertEqual(kw["temperature"], 0.0)
        self.assertEqual(kw["max_tokens"], 400)
        self.assertEqual(kw["extra_body"]["response_format"], EXTRACTION_RESPONSE_FORMAT)
        self.assertIs(kw["extra_body"]["chat_template_kwargs"]["enable_thinking"], False)
        self.assertIn(HARD_TEXT, kw["messages"][-1]["content"])
        self.assertGreaterEqual(r.latency_ms, 0)

    def test_malformed_json_is_recorded_not_raised(self):
        client = FakeClient(['{"operation": "det", "matrices": {"A": [["1","2"],["3"'])
        r = extract_problem(HARD_TEXT, client=client, model="m")
        self.assertEqual(r.candidates, [])
        self.assertEqual(len(r.errors), 1)
        self.assertEqual(r.errors[0].kind, "json_fail")
        self.assertEqual(r.errors[0].vote, 0)
        self.assertEqual(len(r.raw_outputs), 1)

    def test_no_json(self):
        r = extract_problem(HARD_TEXT, client=FakeClient(["わかりません"]), model="m")
        self.assertEqual(r.errors[0].kind, "no_json")

    def test_thinking_text_before_json(self):
        draft = dict(GOOD, operation="det")
        raw = ("<think>行列は {1 2, 3 4} かな。下書き: " + json.dumps(draft) + " いや逆行列だ</think>\n"
               "```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```")
        r = extract_problem(HARD_TEXT, client=FakeClient([raw]), model="m")
        self.assertEqual([c.operation for c in r.candidates], ["inverse"])

    def test_untagged_reasoning_then_json_takes_last_object(self):
        raw = ("Let me think. \\begin{pmatrix} is LaTeX. Draft: " + json.dumps(dict(GOOD, operation="det"))
               + "\nFinal answer:\n" + json.dumps(GOOD))
        p, err = parse_llm_output(raw)
        self.assertIsNone(err)
        self.assertEqual(p.operation, "inverse")

    def test_votes_collect_three_candidates_with_higher_temperature(self):
        outs = [
            json.dumps(GOOD),
            json.dumps(dict(GOOD, matrices={"A": [["1", "2"], ["4", "3"]]})),
            json.dumps(dict(GOOD, matrices={"A": [["1", "3"], ["2", "4"]]})),
        ]
        client = FakeClient(outs)
        r = extract_problem(HARD_TEXT, client=client, model="m", votes=3)
        self.assertEqual(len(r.candidates), 3)
        self.assertEqual(len(client.calls), 3)
        self.assertEqual(r.votes, 3)
        self.assertEqual({c["temperature"] for c in client.calls}, {VOTE_TEMPERATURE})
        self.assertEqual(r.candidates[1].matrices["A"][1], ["4", "3"])

    def test_votes_keep_going_after_a_bad_vote(self):
        client = FakeClient([json.dumps(GOOD), "{broken", json.dumps(GOOD)])
        r = extract_problem(HARD_TEXT, client=client, model="m", votes=3)
        self.assertEqual(len(r.candidates), 2)
        self.assertEqual([(e.vote, e.kind) for e in r.errors], [(1, "json_fail")])
        self.assertEqual(len(r.raw_outputs), 3)

    def test_deterministic_parse_skips_llm(self):
        r = extract_problem("1 2 3 / 2 5 3 / 1 0 8 の行列式", client=NoCallClient(), model="m", votes=3)
        self.assertFalse(r.used_llm)
        self.assertEqual(len(r.candidates), 1)
        self.assertEqual(r.candidates[0].operation, "det")
        self.assertEqual(r.raw_outputs, [])

    def test_use_parser_false_forces_llm(self):
        client = FakeClient([json.dumps(dict(GOOD, operation="det"))])
        r = extract_problem("1 2 / 3 4 の行列式", client=client, model="m", use_parser=False)
        self.assertTrue(r.used_llm)
        self.assertEqual(len(client.calls), 1)

    def test_schema_violation(self):
        bad = dict(GOOD, operation="svd")  # 列挙にない操作
        r = extract_problem(HARD_TEXT, client=FakeClient([json.dumps(bad)]), model="m")
        self.assertEqual(r.candidates, [])
        self.assertEqual(r.errors[0].kind, "schema")

    def test_numbers_and_nulls_are_coerced_without_changing_values(self):
        raw = json.dumps({
            "operation": "power", "matrices": {"A": [[1, -2], [0.5, "−3"]], "B": None},
            "vectors": {"b": None}, "params": {"n": 5}, "method_hint": None, "source_text_span": None,
        })
        p, err = parse_llm_output(raw)
        self.assertIsNone(err)
        self.assertEqual(p.matrices, {"A": [["1", "-2"], ["0.5", "-3"]]})
        self.assertEqual(p.params, {"n": "5"})
        self.assertEqual(p.vectors, {})

    def test_latex_backslashes_in_span(self):
        raw = ('{"operation": "det", "matrices": {"A": [["1","0"],["0","1"]]}, "vectors": {}, "params": {},'
               ' "method_hint": null, "source_text_span": "\\begin{pmatrix} 1 & 0 \\\\ 0 & 1 \\end{pmatrix}"}')
        p, err = parse_llm_output(raw)
        self.assertIsNone(err)
        self.assertTrue(p.source_text_span.startswith("\\begin{pmatrix}"))
        raw_invalid = raw.replace("\\\\ 0", "\\\\ 0").replace("pmatrix} 1", "pmatrix} \\cdot 1")
        p2, err2 = parse_llm_output(raw_invalid)   # \c は JSON では不正なエスケープ
        self.assertIsNone(err2)
        self.assertIn("\\cdot", p2.source_text_span)

    def test_connection_error_aborts_question(self):
        exc = openai.APIConnectionError(request=httpx.Request("POST", "http://x/v1/chat/completions"))
        with self.assertRaises(LLMDownAbort):
            extract_problem(HARD_TEXT, client=FakeClient([exc]), model="m")

    def test_other_llm_error_is_recorded(self):
        r = extract_problem(HARD_TEXT, client=FakeClient([ValueError("bad chunk")]), model="m")
        self.assertEqual(r.candidates, [])
        self.assertEqual(r.errors[0].kind, "llm_error")


class FindJsonTests(unittest.TestCase):
    def test_prefers_object_with_operation(self):
        self.assertEqual(find_json_object('{"a": 1} 次に {"operation": "det"}'), {"operation": "det"})

    def test_none(self):
        self.assertIsNone(find_json_object("no braces"))

    def test_broken_escape_returns_outer_object_not_inner_item(self):
        # \o は JSON で不正なエスケープ。直して読めた外側を返す（中の要素 1 つを返すと answers が消えた）
        raw = '{"answers": [{"id": "Q1", "answer": "$\\overrightarrow{AB}$ の外積"}, {"id": "Q2", "answer": "式"}]}'
        self.assertEqual([a["id"] for a in find_json_object(raw)["answers"]], ["Q1", "Q2"])

    def test_last_top_level_object_still_wins(self):
        self.assertEqual(find_json_object('下書き {"a": 1} 清書 {"b": {"c": 2}}'), {"b": {"c": 2}})


class PromptTests(unittest.TestCase):
    def test_few_shots_cover_required_kinds_and_validate(self):
        self.assertTrue(4 <= len(FEW_SHOTS) <= 6)
        ops = [out["operation"] for _, out in FEW_SHOTS]
        for op in ("eigen", "solve", "unsupported"):
            self.assertIn(op, ops)
        self.assertTrue(any("\\begin{pmatrix}" in src for src, _ in FEW_SHOTS))
        self.assertTrue(any("=" in src and "y" in src for src, _ in FEW_SHOTS))
        for src, out in FEW_SHOTS:
            with self.subTest(src=src):
                ExtractedProblem.model_validate(out)
                self.assertLessEqual(set(out["matrices"]), set(MATRIX_NAMES))
                self.assertLessEqual(set(out["vectors"]), set(VECTOR_NAMES))
                self.assertIn(out["operation"], OPERATIONS)

    def test_schema_matches_contract(self):
        schema = EXTRACTION_RESPONSE_FORMAT["json_schema"]["schema"]
        self.assertEqual(set(schema["properties"]), set(ExtractedProblem.model_fields))
        self.assertEqual(schema["properties"]["operation"]["enum"], OPERATIONS)
        self.assertIn("unsupported", OPERATIONS)
        json.dumps(EXTRACTION_RESPONSE_FORMAT)   # そのまま送れる

    def test_messages_layout(self):
        msgs = build_messages("1 2 / 3 4 の行列式")
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(len(msgs), 2 + 2 * len(FEW_SHOTS))
        self.assertEqual(msgs[-1]["role"], "user")
        for m in msgs[2:-1:2]:
            self.assertEqual(m["role"], "assistant")
            ExtractedProblem.model_validate(json.loads(m["content"]))


if __name__ == "__main__":
    unittest.main()
