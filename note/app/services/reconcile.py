"""
LLMが返した評価結果(question_index/block_indexを含むJSON配列)を、
「何番目に書かれていたか(位置)」ではなく「値そのもの」で照合するモジュール。

背景:
  以前の実装は、LLMが返した評価件数が期待通りでない場合
  (多い/少ない/順序が入れ替わっている)に、中身を確認せず
  「先頭からi番目をそのまま採用し、番号を振り直す」という
  処理をしていた。これにより、全く別の問題の評価結果が
  すり替わって表示される、という致命的な誤りが実際に発生した
  (行列のBAの評価に、ABの学生解答が紛れ込むケースを確認済み)。

方針:
  - LLM自身が返した question_index / block_index の値を信頼する。
  - 期待される値の集合(problem_groups側の question_index 等)と
    照合し、不正な値・重複・欠落を検出する。
  - 欠落した項目は、silent dropせず「未評価」として明示的に
    埋める(フロント側で「再評価が必要」と表示できるようにするため)。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def reconcile_by_index(
    raw_items: list[dict],
    key: str,
    valid_indices: list[int],
) -> list[dict]:
    """
    LLMが返した評価結果のリストを、`key`(question_index または
    block_index)の値をもとに照合・整理する。

    Args:
        raw_items: LLMから返ってきた評価結果のリスト。各要素は
            {key: int, ...} の形式であることを期待する。
        key: 照合に使うフィールド名。"question_index" または
            "block_index" を指定する。
        valid_indices: 本来期待されるインデックスの一覧
            (problem_groups や paired_solutions から抽出した値)。

    Returns:
        valid_indices の昇順に並んだ、整理済みの評価結果リスト。
        欠落していたインデックスには、is_correct=None の
        プレースホルダーを補う。
    """
    valid_set = set(valid_indices)
    seen: set[int] = set()
    reconciled: list[dict] = []

    for item in raw_items:
        idx = item.get(key)

        if idx not in valid_set:
            logger.warning(
                "不正な%s=%r の評価結果を破棄します: %s", key, idx, item
            )
            continue

        if idx in seen:
            logger.warning(
                "%s=%r が重複して返されました。後続の評価を破棄します: %s",
                key, idx, item,
            )
            continue

        seen.add(idx)
        reconciled.append(item)

    missing = valid_set - seen
    for idx in sorted(missing):
        logger.warning(
            "%s=%r の評価結果が欠落しています。プレースホルダーを追加します",
            key, idx,
        )
        reconciled.append({
            key: idx,
            "is_correct": None,
            "is_complete": None,
            "comment": "採点処理でエラーが発生したため、この項目は評価できませんでした。再評価をお試しください。",
        })

    reconciled.sort(key=lambda x: x[key])
    return reconciled