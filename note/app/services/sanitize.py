"""
AIが返す comment / feedback に、検算途中の独り言(self-correction chatter)や
自己矛盾した記述が紛れ込むのを防ぐための、後段の安全網。

背景:
  evaluate_problems / evaluate_solutions のプロンプトに
  「検算過程や迷いをcommentに書くな」という指示を追加したが、
  小型モデル(Qwen3.5-4B)はこの指示に完全には従わないことがある。
  プロンプトの指示だけに頼らず、コード側でも壊れたパターンを検出し、
  安全な内容に差し替える。
"""
from __future__ import annotations

import re
import logging

logger = logging.getLogger(__name__)

_MONOLOGUE_MARKERS = [
    "待てよ", "再確認", "なぜ", "矛盾", "もう一度計算", "計算し直す",
    "修正する", "訂正", "あれ、", "確認する。",
]

_FALLBACK_COMMENT = "この項目の詳細な説明を生成できませんでした。もう一度採点をお試しください。"
_FALLBACK_FEEDBACK = "フィードバックの生成に問題が発生しました。採点結果（○×）を参考にしてください。"

_MAX_COMMENT_LENGTH = 200
_MAX_FEEDBACK_LENGTH = 500


def _has_self_contradiction(text: str) -> bool:
    """「X ではなく X」のように、同じ式を否定してから肯定するパターンを検出する。"""
    pattern = re.compile(r'([\d\+\-\×\*/=\.]{3,})\s*ではなく\s*\1')
    return bool(pattern.search(text))


def sanitize_comment(comment: str | None) -> str | None:
    """evaluate_problems / evaluate_solutions が返す comment を検査し、
    独り言・自己矛盾・異常な長さが検出された場合は安全な内容に差し替える。"""
    if not comment:
        return comment

    if _has_self_contradiction(comment):
        logger.warning("自己矛盾したcommentを検出、差し替えます: %s", comment[:100])
        return _FALLBACK_COMMENT

    marker_hits = sum(1 for marker in _MONOLOGUE_MARKERS if marker in comment)
    if marker_hits >= 2:
        logger.warning("独り言的なcommentを検出、差し替えます: %s", comment[:100])
        return _FALLBACK_COMMENT

    if len(comment) > _MAX_COMMENT_LENGTH:
        logger.warning(
            "commentが異常に長い(%d文字)ため切り詰めます: %s...",
            len(comment), comment[:50],
        )
        return comment[:_MAX_COMMENT_LENGTH].rstrip() + "…"

    return comment


def sanitize_evaluations(evaluations: list[dict]) -> list[dict]:
    """solution_evaluations / problem_evaluations の各要素のcommentを検査・サニタイズする。"""
    for e in evaluations:
        if "comment" in e:
            e["comment"] = sanitize_comment(e["comment"])
    return evaluations


def sanitize_feedback(feedback: str | None) -> str | None:
    """generate_feedback が返す学生向けフィードバック本文を検査する。
    独り言化・異常な長さが検出された場合、独り言が始まる手前までに
    切り詰めるか、それも短すぎる場合は安全な既定文に差し替える。"""
    if not feedback:
        return feedback

    marker_hits = sum(1 for marker in _MONOLOGUE_MARKERS if marker in feedback)
    if marker_hits >= 2 or len(feedback) > _MAX_FEEDBACK_LENGTH:
        logger.warning(
            "フィードバックが独り言化/異常長(%d文字)のため処理します", len(feedback)
        )
        cut_pos = len(feedback)
        for marker in _MONOLOGUE_MARKERS:
            idx = feedback.find(marker)
            if idx != -1:
                cut_pos = min(cut_pos, idx)
        truncated = feedback[:cut_pos].rstrip()

        if len(truncated) < 20:
            logger.warning("切り詰め後の文章が短すぎるため既定文に差し替えます")
            return _FALLBACK_FEEDBACK
        return truncated

    return feedback