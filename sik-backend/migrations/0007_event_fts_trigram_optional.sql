-- 0007 事件召回 FTS5 升级：改 trigram 分词（支持中文子串），并重建索引。
-- 0002 用的是 unicode61，整段中文会被当成一个 token，MATCH 查「后房」这类子串永远为空。
-- 可选迁移：环境不支持 FTS5/trigram 时跳过并告警，repo 会自动回落 LIKE。

DROP TRIGGER IF EXISTS event_fts_ai;
DROP TRIGGER IF EXISTS event_fts_ad;
DROP TRIGGER IF EXISTS event_fts_au;
DROP TABLE IF EXISTS event_fts;

CREATE VIRTUAL TABLE event_fts USING fts5(
  summary,
  tags,
  content='event_memory',
  content_rowid='rowid',
  tokenize='trigram'
);

CREATE TRIGGER event_fts_ai AFTER INSERT ON event_memory BEGIN
  INSERT INTO event_fts(rowid, summary, tags) VALUES (new.rowid, new.summary, new.tags);
END;

CREATE TRIGGER event_fts_ad AFTER DELETE ON event_memory BEGIN
  INSERT INTO event_fts(event_fts, rowid, summary, tags)
  VALUES ('delete', old.rowid, old.summary, old.tags);
END;

CREATE TRIGGER event_fts_au AFTER UPDATE ON event_memory BEGIN
  INSERT INTO event_fts(event_fts, rowid, summary, tags)
  VALUES ('delete', old.rowid, old.summary, old.tags);
  INSERT INTO event_fts(rowid, summary, tags) VALUES (new.rowid, new.summary, new.tags);
END;

-- 把历史事件全部重建进索引
INSERT INTO event_fts(event_fts) VALUES('rebuild');
