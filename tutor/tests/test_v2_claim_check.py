"""回答の文を 1 文ずつ確かめ、誤りの文だけ直す（直せなければ消す）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

from v2 import claim_check as CC  # noqa: E402

WRONG = "固有値が 1 つしかない行列は対角化できません。"
GOOD = "固有値が異なれば固有ベクトルは 1 次独立です。"


class FakeJudge:
    def __init__(self, bad: set[str], fix: dict[str, str]):
        self.bad, self.fix, self.calls = bad, fix, []

    def _target(self, user):
        return user.rsplit("判定する文:\n", 1)[-1].strip()

    def json(self, task, system, user, **kw):
        self.calls.append(task)
        return {"wrong": self._target(user) in self.bad, "reason": "テスト"}

    def text(self, task, system, user, **kw):
        self.calls.append(task)
        if task == "claim_check_think":
            return json.dumps({"wrong": self._target(user) in self.bad, "reason": "テスト"}, ensure_ascii=False)
        sent = user.split("誤りと指摘された文:\n", 1)[1].split("\n", 1)[0]
        return self.fix.get(sent, sent)


class ClaimCheckTests(unittest.TestCase):
    def test_sentences_skip_code_parts(self):
        t = (f"{GOOD}{WRONG}\n\n$$A = B$$\n\n（検算：A(1, 1) = (3, 3) が成り立つ。）\n\n"
             "**比べてみる**（数はシステムが計算）\n\n- 折り返し：|A| = −1。図形は裏返る\n\n[[fig:T1]]")
        self.assertEqual(CC.sentences(t), [GOOD, WRONG])

    def test_wrong_sentence_is_fixed(self):
        fixed = "固有値が 1 つしかなくても、対角化できる行列があります（例：2E）。"
        llm = FakeJudge({WRONG}, {WRONG: fixed})
        out, info = CC.check_and_fix(llm, "q", f"{GOOD}{WRONG}")
        self.assertEqual(out, f"{GOOD}{fixed}")
        self.assertEqual(len(info["fixed"]), 1)

    def test_still_wrong_after_fix_is_removed(self):
        llm = FakeJudge({WRONG, "まだ誤り。"}, {WRONG: "まだ誤り。"})
        out, info = CC.check_and_fix(llm, "q", f"{GOOD}{WRONG}")
        self.assertEqual(out, GOOD)
        self.assertEqual(len(info["removed"]), 1)

    def test_correct_text_unchanged(self):
        llm = FakeJudge(set(), {})
        out, info = CC.check_and_fix(llm, "q", GOOD)
        self.assertEqual(out, GOOD)
        self.assertEqual(info["flagged"], [])


if __name__ == "__main__":
    unittest.main()
