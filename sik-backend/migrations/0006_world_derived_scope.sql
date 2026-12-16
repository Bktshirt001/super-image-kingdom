-- 世界观衍生按会话/分支隔离：同一世界的不同存档、不同分叉互不污染。
-- 分叉时只复制目标时刻（created_at_min <= cutoff）之前的衍生条目。
ALTER TABLE world_derived ADD COLUMN session_id TEXT NOT NULL DEFAULT '';
ALTER TABLE world_derived ADD COLUMN branch_id TEXT NOT NULL DEFAULT 'main';
ALTER TABLE world_derived ADD COLUMN source_node_id TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_derived_scope
  ON world_derived(session_id, branch_id, created_at_min);
