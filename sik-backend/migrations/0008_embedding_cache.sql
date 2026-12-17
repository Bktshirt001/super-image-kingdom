-- 0008: 向量检索缓存（事件摘要/实体名的 embedding）
-- 默认关闭：未配置 SIK_EMBEDDING_MODEL 时不产生数据；配置后按需写入，失败自动回落 FTS5/LIKE。

CREATE TABLE IF NOT EXISTS embedding_cache (
    session_id TEXT NOT NULL,
    branch_id TEXT NOT NULL DEFAULT 'main',
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    dim INTEGER NOT NULL DEFAULT 0,
    vector TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, branch_id, kind, ref_id)
);

CREATE INDEX IF NOT EXISTS idx_embedding_scope
    ON embedding_cache(session_id, branch_id, kind);
