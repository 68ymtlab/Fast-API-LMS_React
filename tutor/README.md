# tutor — AI チューター サービス（線形代数 RAG）

研究側 `agents/workspace` で検証した線形代数チュータを、LMS 用の**独立コンテナ**として動かす。
配置の考察・全体像は [`docs/ai-tutor/ai-tutor.md`](../docs/ai-tutor/ai-tutor.md)。**運用でやること** は [`docs/ai-tutor/ai-tutor-handover.md`](../docs/ai-tutor/ai-tutor-handover.md)。

```
tutor/
├── app/main.py          FastAPI。要求ごとに Postgres から学生の状態を復元し、同一学生の要求をDBロックで直列化
├── app/store.py         Postgres（tutor スキーマ）。開発時のみ TUTOR_DATABASE_URL 未設定でメモリにフォールバック
├── app/state_io.py      SessionState のスナップショット復元（KG 依存フィールドの切り分け）
├── core/                研究側 scripts/rag/ からの移植（deeprag_search, tutor_session, thin_agent, tutor_viz, learner_model）
├── config/production_pipeline.json
├── data/stage4/         実データ（git 管理外）。scripts/sync_from_agents.sh で取り込む
├── scripts/sync_from_agents.sh
├── Dockerfile / requirements.txt / requirements-local-models.txt
└── .env.example         → .env を作る
```

## 起動（LMS の compose から）

```bash
cp tutor/.env.example tutor/.env          # トークンを埋める
./scripts/setup_tutor_secrets.sh          # 共有シークレットと専用 DB ロール（tutor_app）を作る
./tutor/scripts/sync_from_agents.sh       # 研究側から embeddings / KG / qdrant を取り込む
docker compose up -d --build tutor        # 学外からは proxy の build-arg を空にする（下記）
curl http://127.0.0.1:8765/health         # {"ok":true,...}
```

学外ネットワークでは compose 既定の学内プロキシに届かないので:

```bash
docker build -t fast-api-lms_react-tutor:latest \
  --build-arg HTTP_PROXY= --build-arg HTTPS_PROXY= --build-arg http_proxy= --build-arg https_proxy= tutor/
docker compose up -d --no-build tutor
```

## Docker なしで動かす（デバッグ用）

```bash
uv venv -p 3.12 .venv-tutor && uv pip install -p .venv-tutor/bin/python -r tutor/requirements.txt
cd tutor
TUTOR_STAGE4_DIR=$PWD/data/stage4 TUTOR_PROD_CFG=$PWD/config/production_pipeline.json \
LITELLM_URL=http://hinton.kanazawa-it.ac.jp:14000 ANTHROPIC_BASE_URL=http://hinton.kanazawa-it.ac.jp:14000 \
VLLM_MANAGER_URL=http://hinton.kanazawa-it.ac.jp:18000 ANTHROPIC_AUTH_TOKEN=... VLLM_MANAGER_TOKEN=... \
../.venv-tutor/bin/python -m uvicorn app.main:app --port 8765
```

## API（内部用。フロントからは backend の `/api/tutor/*` を使う）

| Method | Path | 説明 |
|--------|------|------|
| GET | `/health` | 生存確認 + セッション数 + store の件数 |
| POST | `/session/open` | `{"page_context":{...}}` → 引き継ぎ判定・挨拶・履歴（LLM 不使用） |
| GET | `/session/history` | 現在の会話の履歴 |
| GET | `/admin/questions` | 学生の質問一覧（教員向け。backend が権限確認してから呼ぶ） |
| POST | `/session/message` | `{"text":"...", "choice_id":null}` → 返答（reply / state / diagnosis / clarify / citations / knowledge_mode / banner / viz …） |
| GET | `/session/summary` | 弱点まとめ |
| GET | `/session/state` | セッションの有無とデバッグ状態 |
| POST | `/session/reset` | セッションをやり直す（直前のまとめを返す） |

すべて `X-Student-Id` ヘッダ必須（LMS backend が JWT から `users.id` を入れる）。`TUTOR_SERVICE_TOKEN` を設定した場合は `X-Tutor-Token` も必須。

### 聞かれたことだけに答える回答（`TUTOR_STRICT_ANSWER`、既定は止める）の応答の項目

`core/v2/strict_answer.py`。`TUTOR_STRICT_ANSWER=1` で、教科書の原文の引用・計算・判定を「確かめた段」、モデルの説明を
「AIによる説明（教科書・計算では確かめていません）」に分けた本文（`text_md`）になり、説明の回答（`kind: answer`）に次の項目が付く。

| 項目 | 中身 |
|---|---|
| `tier` | `textbook`（教科書の原文で答えた）／ `computed`（教科書の原文は無いが、計算・コードの判定で答えた）／ `outside`（教科書に無く、確かめられるものも無い）／ `unverified`（教科書にあると判定したが、確かめた段に置けるものが無い） |
| `blocks` | 本文の部品の並び。各部品は `{kind, md, verified, uid?, where?, errata?}`。`kind`：`quote`（教科書の原文、正誤表を当てたもの）・`calc`（コードの計算）・`calc_student`（学生が質問に書いた式をなぞっただけの計算。値だけを確かめたもので、確かめた段には置かない、`verified: false`）・`verdict_code`（コードが決めた「いいえ」：反例・符号の表）・`connective`（つなぎの言葉だけの文）・`figure`・`system`（定型の文）・`model`（モデルが書いた説明、`verified: false`）・`reference`（関連する教科書の箇所。答えとしては示さない） |
| `unverified_explanation` | 教科書外（`tier` が `outside`、または教科書外で計算だけがある `computed`）のときのモデルの説明。本文には入れない |
| `unverified_hidden` | `true` なら、画面は「それでも説明を見る」を押したときだけ `unverified_explanation` を出す |

確かめた段には、モデルが書いた数学の文を入れない（つなぎの言葉だけの文を除く）。引用は、問いに選ばれ、定義・定理なら番号か要の言葉が
問いと重なるときだけ確かめた段に置く（重ならなければ `reference`）。

## 外部依存

| 種類 | 既定 | 環境変数 |
|------|------|----------|
| LLM（chat）/ 埋め込み（bge-m3） | LiteLLM `hinton.kanazawa-it.ac.jp:14000` | `LITELLM_URL` / `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_DEFAULT_SONNET_MODEL` |
| リランカー（ruri-v3-310m） | vLLM Manager `hinton.kanazawa-it.ac.jp:18000/rerank` | `VLLM_MANAGER_URL` / `VLLM_MANAGER_TOKEN` |

埋め込み・リランカーが GPU 側で起動していない場合の起動手順は研究側 `rag/project/tutor-web/run.sh` を参照（`start-rag-embedding.sh` / `start-rag-reranker.sh`）。

## コードの正はどちらか（2026-11-25〜）

- **データ**（`data/stage4/` の embeddings・KG・qdrant、`config/production_pipeline.json` の検索設定）は研究側 `agents/workspace` が正。`sync_from_agents.sh`（引数なし）で取り込む。
- **コード**（`tutor/core/`・`tutor/app/`）は LMS 側が正。研究側の `scripts/rag/tutor_session.py` などは 2026-08-23 で止まっており、LMS 側の方が進んでいる。`sync_from_agents.sh --code` は上書きになるので、`--force-code` を付けないと動かない。
- 設計第2版（`tutor_v2`）は LMS 側で実装する。設計書は研究側 `rag/reports/tutor_design_v2.md`。

## 研究側コードとの差分（移植時の記録）

`[LMS port]` コメント付きの最小パッチ（移植時のもの）。
- `core/deeprag_search.py`: パス上書き env、`sentence_transformers` の任意化、`search/generate_answer` の `page_context` 引数
- `core/tutor_session.py`: `page_context` 属性、指示語質問の話題名ヒント（`_page_hint`）、`_compose_answer` からの受け渡し

永続化・引き継ぎ・教科書連携の設計: [`docs/ai-tutor/ai-tutor-data.md`](../docs/ai-tutor/ai-tutor-data.md)

本番では `TUTOR_DATABASE_URL` が必須。`TutorSession` の学生別状態は各要求の開始時に Postgres から復元し、応答と状態を同じトランザクションで保存する。RAG検索器は重いため各tutorプロセスのメモリに常駐するが、学生状態はプロセス内メモリ共有に依存しない。

## 移植元（2026-08-23 時点）

- `agents/workspace` git `4f465fc`
- `scripts/rag/{deeprag_search,tutor_session,thin_agent,tutor_viz,learner_model}.py`
- `rag/project/tutor-web/app/tutor_web.py`（→ `app/main.py`）、`tutor_web.html`（→ `frontend/.../(students)/tutor/`）
- `rag/config/production_pipeline.json` v1.5
- `rag/textbooks/linear-algebra/stage4_qdrant/{embeddings.json,knowledge_graph.json,qdrant_data/}`

## LLM（学内の AI サーバー）に繋がらないとき

学生には「AIチューターは現在メンテナンス中です」と表示し（HTTP 503・`code=llm_unavailable`）、復旧したら自動で元に戻る。運用は [docs/ops/runbook-deploy.md §8](../docs/ops/runbook-deploy.md#8-学内の-ai-サーバーllmが使えないときメンテナンス表示)。

- `app/llm_status.py`: 状態（ok / down / maintenance）と回路遮断（一度失敗したら 30 秒は即座に断る）、疎通確認（`/health` の `llm`）、手動のメンテナンス
- `core/llm_errors.py`: 「LLM が使えない原因の失敗」の判定と、1回の質問の打ち切り（`LLMDownAbort`）。研究側のコードは補助の LLM 呼び出しの失敗を握りつぶして続けるため、
  握りつぶしている `except` の先頭で `abort_if_llm_down(exc)` を呼んでいる（`[LMS port]`）。プランナーだけは、遅いだけ（タイムアウト）なら従来どおり安全な計画に切り替える
- LLM クライアントは接続 5 秒・読み取り 45 秒・リトライなし（`core/deeprag_search.py: make_llm_client`）。以前は読み取り 600 秒・リトライ 2 回で、応答しない LLM を数分待っていた
- テスト: `tests/test_llm_status.py`（判定・回路遮断・自動復旧）、`scripts/tests/test_tutor_llm_down.sh`（本物の tutor と偽の LLM サーバー）

## LLM が混み合っているとき・モデルの選択

- `app/llm_gate.py`: LLM を使う質問の同時数の上限と順番待ち（既定 4 件・待ちは 45 秒・列は 30 件）。待てないときは 503・`code=overloaded`（`retry_after_sec` つき）。同じ学生の2件目は 429（busy）
- `app/main.py: _fail_llm`: 応答が遅い・429 の失敗は、その場で疎通確認し、通れば「混雑」（遮断しない・メンテナンス表示にしない）、通らなければ故障（回路遮断）。判定は `core/llm_errors.py: is_overload_signal`
- `app/models_catalog.py`: 管理画面のモデル一覧（vllm-manager の `/api/instances` → `/v1/models` → LiteLLM → `TUTOR_MODEL_CHOICES`）と、接続テスト（ストリームで 1 回だけ）。`GET /admin/models`、`POST /admin/models/test`
- 研究側の `_light_decompose_queries` は非ストリームで LLM を呼んでいた（vllm-manager の経路では 500 になる）ため、ストリームに変更した（`[LMS port]`）
- テスト: `tests/test_llm_gate_models.py`、`scripts/tests/test_tutor_overload.sh`（本物の tutor と偽の vllm-manager）。運用は [runbook §8.1・§9](../docs/ops/runbook-deploy.md)
