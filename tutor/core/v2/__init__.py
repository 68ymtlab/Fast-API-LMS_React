"""tutor_v2（設計書 第2版）の1ターンの処理（v0：プレイグラウンド用）。

入口は `v2.turn.handle_turn(state, request) -> (response, new_state)`。契約は
scratchpad/orca/contract_turn.md（UI 側と共有）。計算は `calc`（sympy）、検索は `DeepRAGSearcher`、
文章は Qwen（stream=True・thinking なし）。
"""
