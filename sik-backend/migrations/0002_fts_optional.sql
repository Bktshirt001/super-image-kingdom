-- 0002 全文检索索引（可选：需要 SQLite 编译时启用 FTS5）
-- 缺失 FTS5 时本文件会被跳过并记录告警，不影响主流程。

CREATE VIRTUAL TABLE IF NOT EXISTS event_fts USING fts5(
  summary,
  tags,
  content='event_memory',
  content_rowid='rowid',
  tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS event_fts_ai AFTER INSERT ON event_memory BEGIN
  INSERT INTO event_fts(rowid, summary, tags) VALUES (new.rowid, new.summary, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS event_fts_ad AFTER DELETE ON event_memory BEGIN
  INSERT INTO event_fts(event_fts, rowid, summary, tags)
  VALUES ('delete', old.rowid, old.summary, old.tags);
END;

CREATE TRIGGER IF NOT EXISTS event_fts_au AFTER UPDATE ON event_memory BEGIN
  INSERT INTO event_fts(event_fts, rowid, summary, tags)
  VALUES ('delete', old.rowid, old.summary, old.tags);
  INSERT INTO event_fts(rowid, summary, tags) VALUES (new.rowid, new.summary, new.tags);
END;
