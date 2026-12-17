# tutor_v2 プレイグラウンド

第2版の設計（`tutor_design_v2.md`）を、ノートパソコンのブラウザで試すための小さなサーバと画面です。
LMS には組み込まず、`tutor/core/v2/turn.py` の `handle_turn(state, request) -> (response, new_state)` を直接呼びます。

## 起動

リポジトリの直下で:

```sh
./tutor/playground/run.sh                      # 本物のバックエンド（tutor/core/v2/turn.py）
PLAYGROUND_STUB=1 ./tutor/playground/run.sh    # 画面確認用の偽バックエンド（dev_stub.py、LLM 不要）
```

`http://127.0.0.1:8790/` を開きます（`PORT=8791` で変更可）。

- 起動時に `tutor/.env` を環境変数に読み込みます（設定済みの変数は上書きしません。値は表示しません）。
- `TUTOR_STAGE4_DIR` / `TUTOR_PROD_CFG` の既定は `tutor/data/stage4` と `tutor/config/production_pipeline.json`。
- `v2.turn` を読み込めないとき（未完成など）も画面は開き、応答は kind `error` で例外の文面を出します。
  サイドバー下の「バックエンド」に読み込みの成否が出ます。
- 会話の状態はセッションごとにメモリに持つだけです（サーバを止めると消えます）。

## API

| | |
|---|---|
| `POST /api/turn` | 要求（`text`, `choice_id`, `matrix`, `answer`）＋ `session_id`。応答は turn 契約の JSON ＋ `_meta`（turn 番号・サーバ時間） |
| `POST /api/reset` | `{"session_id": …}` の状態を消す |
| `GET /api/state?session_id=…` | 今の状態（デバッグ用） |
| `GET /api/health` | バックエンドを読み込めるか |

## 画面

- 中央の列（幅 768px）に会話。上に echo（解く行列と操作）、本文（Markdown＋KaTeX）、手順（5段を超えると途中の式を畳む）、
  notice（黄色の枠）、確認問題の答え欄、出典、チップ（最大2個）。
- `text_md` に `<!-- steps -->` があれば、手順はその位置に入ります（なければ本文の後）。
- 選択肢（clarify・confirm_matrix）はボタン。自由記述の欄はいつでも使えます。
- 「▦ 行列を入力」で表の入力欄（1〜5 行・列、整数・分数・小数・文字。「1 2 / 3 4」の貼り付けも可）。操作を選んで送ると `matrix` が送られます。
  kind `request_input` の応答では自動で開きます。
- 右上の「デバッグ表示」で、直前（または各メッセージの「debug」で選んだ）ターンの `debug` を表示。
  `route`・`char_count`・`timings_ms` を上にまとめ、タブで応答全体・要求・状態も見られます。

## テスト

```sh
uv run -q --python 3.12 --with-requirements tutor/requirements.txt python -m unittest tutor.tests.test_playground_server
```

## 画面のスクリーンショット

`shots/` に偽バックエンドでの見本（1470×840）があります。
