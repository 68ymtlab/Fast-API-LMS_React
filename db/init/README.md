# db/init/ - DB 初期化

## 構成

| ファイル/フォルダ | 説明 |
|-------------------|------|
| **01-schema.sql** | 現行スキーマ（table_improved.md 準拠）。Docker 初回起動時に実行される |
| **06-tutor-schema.sql** | AI チューター用 `tutor` スキーマ（kb_versions / conversations / turns / learner_profiles / question_exposures / turn_feedback / settings / ビュー）。新規 volume 用。**既存 DB には tutor サービスが起動時に同じ DDL を `IF NOT EXISTS` で適用する**（`tutor/app/store.py` の `DDL`。両者を一致させる） |
| **07-note-records.sql** | ノート機能用の `note_records` / `note_jobs` テーブル。新規 volume 用。**既存 DB には自動では適用されない**（下の「既存の DB に適用する」を参照）。何度流しても安全（`IF NOT EXISTS`。データの削除・更新はしない） |

## 実行順序

PostgreSQL の Docker イメージは `/docker-entrypoint-initdb.d/` 内の `.sql` をアルファベット順で実行する。
現状は `01-schema.sql` のみマウントされている。

## 既存の DB に適用する（07-note-records.sql）

`db/init` の SQL は、空の DB の初回起動時にしか実行されない。すでに動いている DB（本番など）には、リポジトリのルートで、手で1回適用する。

```sh
docker compose exec -T db psql -U postgres -d lms -v ON_ERROR_STOP=1 < db/init/07-note-records.sql
```

- 何度実行しても安全（すでにあるものは「already exists, skipping」と表示されて飛ばされる）。
- 確認: `docker compose exec db psql -U postgres -d lms -c "\dt note_*"`
- 適用しないと、ノート機能の API はすべて 500 になる。