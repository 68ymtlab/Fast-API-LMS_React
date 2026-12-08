"""
採点用のブロックグルーピングロジック(ステートマシン版)。

設計方針:
  - 「今どの問題を組み立てている最中か」を、バラバラな変数の集合ではなく
    1つの QuestionSegment として管理する。
  - 「新しい問題を始める」という操作を _start_new_question() の1箇所に
    集約する。question/sub_question/qa_pair のどのタグから来ても、
    必ずこの同じ入り口を通る。これにより「このタグの時だけ状態更新を
    書き忘れる」という種類のバグが構造的に起きなくなる。
  - problem_groups(問題単位評価用) と paired_solutions(ステップ単位評価用)は
    別々のループで独立に構築するのではなく、同じ build_segments() の結果を
    共有してから、それぞれの形式に変換するだけにする。
    → files.py と documents.py で「前のステップを何個渡すか」が食い違う、
      といった二重実装ゆえの仕様ブレを構造的に防ぐ。

まだ直していないこと(意図的なスコープ外):
  - タグ分類自体の精度(Ollamaがブロックを誤って qa_pair 等に
    分類してしまう問題)。これは上流のタグ分類プロンプトの改善で
    対応すべき別レイヤーの課題。
  - このグルーピング層は「タグ分類が間違っていても、結果が消えたり
    重複したりしない」ことを保証するが、「間違ったタグそのものを
    正しく読み替える」ことまではしない。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_SKIP_LABELS = {"解答", "答え", "解", "回答"}
_FUNC_DEF = re.compile(r"^\s*[（(]?\d*[）)]?\s*\$?\s*[A-Za-z]\w*\([A-Za-z]\)\s*\$?\s*$")


def _find_top_level_eq(text: str) -> int:
    """
    文字列中の「波括弧の外側」にある最後の "=" の位置を返す。

    \\sum_{i=1}^{n} のようなLaTeXの添字内の "=" は無視する。
    見つからなければ -1 を返す。
    """
    depth = 0
    last_eq = -1
    for i, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == "=" and depth == 0:
            last_eq = i
    return last_eq


@dataclass
class SolutionStep:
    block_index: int
    text: str


@dataclass
class QuestionSegment:
    """1問分のまとまり。question_index はこのセグメントが確定した順に振られる。"""
    question_index: int
    question_text: str
    steps: list[SolutionStep] = field(default_factory=list)
    question_block_index: int = -1  # 問題文のブロック番号(画面でバッジを付ける位置)


class _GroupingStateMachine:
    """
    「今組み立て中の問題」を1つの状態(_current)として管理する。
    タグの種類によらず、状態遷移は _start_new_question() と
    _add_step() の2つの操作だけで完結する。
    """

    def __init__(self) -> None:
        self._segments: list[QuestionSegment] = []
        self._main_question_context: str = ""
        self._current: QuestionSegment | None = None
        self._current_tag: str = ""

    def _compose_question_text(self, text: str) -> str:
        if self._main_question_context:
            return f"{self._main_question_context}\n{text}"
        return text

    def _start_new_question(self, question_text: str, tag: str = "", block_index: int = -1) -> None:
        """新しい問題を開始する唯一の入り口。
        組み立て中の問題があれば、消さずに必ず先に確定させる。"""
        if self._current is not None:
            self._segments.append(self._current)
        index = len(self._segments)
        self._current = QuestionSegment(question_index=index, question_text=question_text,
                                      question_block_index=block_index)
        self._current_tag = tag

    def _add_step(self, block_index: int, text: str) -> None:
        stripped = text.strip()
        if stripped in _SKIP_LABELS:
            return
        if self._current is None:
            # 問題が始まる前に solution が来た場合は捨てる
            # (タグ分類ミスの可能性があるが、グルーピング層では復元できない)
            return
        self._current.steps.append(SolutionStep(block_index=block_index, text=text))

    def feed(self, block_index: int, tag: str, text: str) -> None:
        if tag == "main_question":
            self._main_question_context = text
            return

        if tag in ("sub_question", "question"):
            self._start_new_question(self._compose_question_text(text), tag, block_index)
            return

        if tag == "qa_pair":
            # 直前が「解答なしの question」なら、それは共通の指示文(例: [3] 次の関数の…)
            # とみなし、後続の小問に引き継ぐ。
            if (self._current is not None and not self._current.steps
                    and self._current_tag == "question"):
                self._main_question_context = self._current.question_text
                self._current = None
            eq_idx = _find_top_level_eq(text)
            left = text[:eq_idx].strip() if eq_idx != -1 else ""
            # 「(1) r(a) = …」のように = の左が関数の定義(名前(変数))なら、
            # = は答えとの区切りではなく定義の一部。全体を問題文として扱う。
            if eq_idx == -1 or _FUNC_DEF.match(left):
                self._start_new_question(self._compose_question_text(text), tag, block_index)
                return
            qa_question = left
            qa_answer = text[eq_idx + 1:].strip()
            self._start_new_question(self._compose_question_text(qa_question), tag, block_index)
            self._add_step(block_index, qa_answer)
            return

        if tag == "solution":
            self._add_step(block_index, text)
            return

        # header_info / memo / scratchpad / visuals / self_correction は無視

    def finish(self) -> list[QuestionSegment]:
        if self._current is not None:
            self._segments.append(self._current)
            self._current = None
        return self._segments


def build_segments(blocks: list[dict]) -> list[QuestionSegment]:
    """タグ付きブロック列から、問題ごとのセグメント列を構築する。
    problem_groups / paired_solutions は両方ともこの結果から導出する。"""
    machine = _GroupingStateMachine()
    for i, b in enumerate(blocks):
        machine.feed(i, b.get("tag", ""), b.get("text", ""))
    return machine.finish()


def build_problem_groups(blocks: list[dict]) -> list[dict]:
    """evaluate_problems（問題単位の正誤判定）に渡す problem_groups を構築する。"""
    segments = build_segments(blocks)
    groups = []
    for seg in segments:
        if not seg.steps:
            continue  # 解答が無い問題は評価対象外(元の実装と同じ挙動)
        groups.append({
            "question_index": seg.question_index,
            "question_text": seg.question_text,
            "question_block_index": seg.question_block_index,
            "solution_steps": [s.text for s in seg.steps],
        })
    return groups


def build_paired_solutions(blocks: list[dict]) -> list[dict]:
    """evaluate_solutions（ステップ単位の正誤判定）に渡す paired_solutions を構築する。

    previous_steps は直前の1件のみではなく、全履歴を渡す
    (SOLUTION_EVAL_SYSTEM_PROMPT の "READ all previous steps as context"
     という指示と整合させる。files.py / documents.py で仕様が
     食い違っていた点をここで統一する)。
    """
    segments = build_segments(blocks)
    paired: list[dict] = []
    for seg in segments:
        previous_steps: list[str] = []
        for step in seg.steps:
            paired.append({
                "block_index": step.block_index,
                "question_text": seg.question_text,
                "question_number": seg.question_index + 1,
                "text": step.text,
                "previous_steps": list(previous_steps),
            })
            previous_steps.append(step.text)
    return paired