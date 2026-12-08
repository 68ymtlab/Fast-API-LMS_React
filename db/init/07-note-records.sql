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
  image_url VARCHAR(512),
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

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

CREATE INDEX IF NOT EXISTS idx_note_jobs_status_queued_at ON note_jobs(status, queued_at);
CREATE INDEX IF NOT EXISTS idx_note_jobs_user_id ON note_jobs(user_id, queued_at DESC);