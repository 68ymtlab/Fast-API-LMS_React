#!/usr/bin/env bash
# tutor_v2 プレイグラウンドを起動する（リポジトリの直下で実行される）。
#   ./tutor/playground/run.sh               本物のバックエンド（tutor/core/v2/turn.py）
#   PLAYGROUND_STUB=1 ./tutor/playground/run.sh   画面確認用の偽バックエンド（dev_stub.py）
#   PORT=8791 ./tutor/playground/run.sh     ポートを変える
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8790}"
echo "tutor_v2 playground: http://${HOST}:${PORT}/  (backend: $([ "${PLAYGROUND_STUB:-}" = "1" ] && echo dev_stub || echo v2.turn))"
# constraints.txt（動作確認済みの版）で入れる。固定しないと最新の openai（httpx2 を使う版）が入り、LLM の呼び出しが壊れた（2026-12-01）
exec uv run --python 3.12 --with-requirements tutor/constraints.txt --with uvicorn \
  python -m uvicorn server:app --app-dir tutor/playground --host "$HOST" --port "$PORT"
