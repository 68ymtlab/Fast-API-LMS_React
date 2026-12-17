-- note_records: ノート解析結果をユーザーごとに保存するテーブル
CREATE TABLE IF NOT EXISTS note_records (
  id SERIAL PRIMARY KEY,
  user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  document_id VARCHAR(36) NOT NULL,
  upload_id VARCHAR(36) NOT NULL,
  title VARCHAR(255),
  unit VARCHAR(255),
  markdown TEXT,
  feedback TEXT,
  blocks JSONB,
  side_blocks JSONB,
  solution_evaluations JSONB,
  problem_evaluations JSONB,
  error_tags JSONB,
  unit_tags JSONB,
  image_url VARCHAR(512),
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 既存のDB(上の CREATE TABLE が、すでに古い列構成で実行済みの場合)にも、足りない列を追加する
ALTER TABLE note_records ADD COLUMN IF NOT EXISTS solution_evaluations JSONB;
ALTER TABLE note_records ADD COLUMN IF NOT EXISTS problem_evaluations JSONB;
ALTER TABLE note_records ADD COLUMN IF NOT EXISTS error_tags JSONB;
ALTER TABLE note_records ADD COLUMN IF NOT EXISTS unit_tags JSONB;
ALTER TABLE note_records ADD COLUMN IF NOT EXISTS side_blocks JSONB;   -- 余白のメモと図

CREATE INDEX IF NOT EXISTS idx_note_records_user_id ON note_records(user_id);
CREATE INDEX IF NOT EXISTS idx_note_records_created_at ON note_records(created_at DESC);

-- note_jobs: ノートの処理待ちの列(アップロードを受けたら1行作り、1件ずつ変換・採点する)
-- status: queued(待機中) / processing(処理中) / done(完了) / failed(失敗)
CREATE TABLE IF NOT EXISTS note_jobs (
  id SERIAL PRIMARY KEY,
  user_id INT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  upload_id VARCHAR(36) NOT NULL,
  filename VARCHAR(255),
  status VARCHAR(16) NOT NULL DEFAULT 'queued',
  error TEXT,
  note_record_id INT REFERENCES note_records(id) ON DELETE SET NULL,
  queued_at TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc'),
  started_at TIMESTAMP,
  finished_at TIMESTAMP,
  created_at TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

-- 再試行の回数と、次に試してよい時刻(接続できない・途中で落ちた、などで待機中に戻したとき)。
-- 回数が上限を超えたら失敗にする(同じノートで、列がずっと止まらないように)。既存のテーブルにも足す
ALTER TABLE note_jobs ADD COLUMN IF NOT EXISTS attempt_count INT NOT NULL DEFAULT 0;
ALTER TABLE note_jobs ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMP;

CREATE INDEX IF NOT EXISTS idx_note_jobs_status_queued_at ON note_jobs(status, queued_at);
CREATE INDEX IF NOT EXISTS idx_note_jobs_user_id ON note_jobs(user_id, queued_at DESC);