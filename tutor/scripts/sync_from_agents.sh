#!/usr/bin/env bash
# agents/workspace（研究側）から、チューターのコアコードとデータを LMS 側へ同期する。
#
#   ./tutor/scripts/sync_from_agents.sh            # データのみ（既定）
#   ./tutor/scripts/sync_from_agents.sh --code --force-code
#                                                   # コアコードも上書き（非推奨。下記）
#
# 研究側が正なのは「データ」（embeddings / KG / qdrant / production_pipeline の検索設定）だけ。
# 2026-11-25 以降、チューターの「コード」は LMS 側（tutor/core）が正。研究側 scripts/rag/ の
# tutor_session.py などは 2026-08-23 時点で止まっており、--code で上書きすると LMS 側の改良
# （Planner、メンテナンス表示、会話の保存、tutor_v2 など）が消える。そのため --code は
# --force-code を付けたときだけ動く。
# 研究側: $AGENTS_WORKSPACE（既定 /Users/kaihara/workspace/project/agents/workspace）
set -euo pipefail

AGENTS_WORKSPACE="${AGENTS_WORKSPACE:-/Users/kaihara/workspace/project/agents/workspace}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TUTOR_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
STAGE4_SRC="$AGENTS_WORKSPACE/rag/textbooks/linear-algebra/stage4_qdrant"
STAGE4_DST="$TUTOR_DIR/data/stage4"
SYNC_CODE=0
FORCE_CODE=0
for a in "$@"; do case "$a" in --code) SYNC_CODE=1 ;; --force-code) FORCE_CODE=1 ;; esac; done
if [[ "$SYNC_CODE" -eq 1 && "$FORCE_CODE" -ne 1 ]]; then
  echo "refused: tutor/core のコードは LMS 側が正です（2026-11-25〜）。--code は LMS 側の改良を上書きします。" >&2
  echo "         本当に上書きするときだけ --code --force-code を付けてください（データの同期は --code なしで動きます）。" >&2
  exit 2
fi

[[ -d "$STAGE4_SRC" ]] || { echo "not found: $STAGE4_SRC" >&2; exit 1; }

echo "==> data: $STAGE4_SRC -> $STAGE4_DST"
mkdir -p "$STAGE4_DST"
# 実行時に読むのはこの3つだけ（deeprag_search.py: EMBEDDINGS_FILE / GRAPH_FILE / QDRANT_PATH）
cp "$STAGE4_SRC/embeddings.json"      "$STAGE4_DST/embeddings.json"
cp "$STAGE4_SRC/knowledge_graph.json" "$STAGE4_DST/knowledge_graph.json"
rm -rf "$STAGE4_DST/qdrant_data"
cp -R "$STAGE4_SRC/qdrant_data" "$STAGE4_DST/qdrant_data"
rm -f "$STAGE4_DST/qdrant_data/.lock"
cp "$AGENTS_WORKSPACE/rag/config/production_pipeline.json" "$TUTOR_DIR/config/production_pipeline.json"
# 教科書の根拠単位（338塊）。チューター v2 の検索の単位。教科書の本文なので git には入れない（data/units/.gitignore）。
UNITS_SRC="$AGENTS_WORKSPACE/rag/decisionrag/bench_v2/units_v2_fixed.json"
if [[ -f "$UNITS_SRC" ]]; then
  mkdir -p "$TUTOR_DIR/data/units"
  cp "$UNITS_SRC" "$TUTOR_DIR/data/units/units_v2.json"
  # 図の一覧（説明文と、回答の本文に入れてよいか）
  FIGS_SRC="$AGENTS_WORKSPACE/rag/decisionrag/bench_v2/figures_v1.json"
  [[ -f "$FIGS_SRC" ]] && cp "$FIGS_SRC" "$TUTOR_DIR/data/units/figures.json"
else
  echo "WARN: $UNITS_SRC がないので 338塊を写していません" >&2
fi
# 教科書の本文と図（出典の本文・図の表示に使う）。教科書そのものなので git には入れない（data/book/.gitignore）。
BOOK_SRC_DIR="$AGENTS_WORKSPACE/docs/lms/線形代数"
if [[ -f "$BOOK_SRC_DIR/book_merged_fixed.md" ]]; then
  mkdir -p "$TUTOR_DIR/data/book"
  cp "$BOOK_SRC_DIR/book_merged_fixed.md" "$TUTOR_DIR/data/book/book_merged_fixed.md"
  rm -rf "$TUTOR_DIR/data/book/images"
  cp -R "$BOOK_SRC_DIR/images" "$TUTOR_DIR/data/book/images"
else
  echo "WARN: $BOOK_SRC_DIR に教科書がないので、出典の本文と図は表示できません" >&2
fi
# 出典の索引（エンティティ → 節番号・小見出し・例題）を作り直す。embeddings.json が変わると古くなるため。
BOOK_MD="$AGENTS_WORKSPACE/docs/lms/線形代数/book_merged_fixed.md"
if [[ -f "$BOOK_MD" ]]; then
  echo "==> citation index"
  uv run -q --python 3.12 python "$TUTOR_DIR/scripts/build_citation_index.py" \
    --book "$BOOK_MD" --embeddings "$STAGE4_DST/embeddings.json" --out "$STAGE4_DST/citation_index.json"
else
  echo "WARN: $BOOK_MD がないので出典の索引は作り直していません" >&2
fi
{
  echo "synced_at: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "agents_workspace: $AGENTS_WORKSPACE"
  echo "agents_git: $(git -C "$AGENTS_WORKSPACE" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  for f in embeddings.json knowledge_graph.json; do echo "$f: $(shasum -a 256 "$STAGE4_DST/$f" | cut -d' ' -f1)"; done
} > "$STAGE4_DST/SYNC_INFO.txt"
cat "$STAGE4_DST/SYNC_INFO.txt"

if [[ "$SYNC_CODE" -eq 1 ]]; then
  echo "==> code: $AGENTS_WORKSPACE/scripts/rag -> $TUTOR_DIR/core"
  for f in deeprag_search.py tutor_session.py thin_agent.py tutor_viz.py learner_model.py; do
    cp "$AGENTS_WORKSPACE/scripts/rag/$f" "$TUTOR_DIR/core/$f"
  done
  echo "NOTE: deeprag_search.py の [LMS port] パッチ（env 上書き・sentence-transformers 任意化）を再適用してください。"
  echo "      差分の正: tutor/README.md「研究側コードとの差分」"
fi
echo "done."
