-- 0004：segment_archive 补 seq / node_id
-- 原因：长跃迁硬重置会把热窗口整批搬进归档表，若不保留 seq，
-- 前端断线补齐（GET /segments?since_seq=）和「往上翻历史」都会缺块。

ALTER TABLE segment_archive ADD COLUMN seq INTEGER NOT NULL DEFAULT 0;
ALTER TABLE segment_archive ADD COLUMN node_id TEXT NOT NULL DEFAULT '';

CREATE UNIQUE INDEX IF NOT EXISTS idx_arch_seq
  ON segment_archive(session_id, branch_id, seq);
