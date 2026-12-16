-- 0001 基础表结构（与 backend-doc/11 第 4 节一致）
-- 约定：主键 TEXT；剧情时间 INTEGER（分钟）；时间戳 TEXT（ISO8601）；复合结构 TEXT 存 JSON。

-- ---------- 会话 ----------
CREATE TABLE IF NOT EXISTS session (
  session_id     TEXT PRIMARY KEY,
  title          TEXT NOT NULL,
  world_id       TEXT,
  protagonist_id TEXT,
  story_min      INTEGER NOT NULL DEFAULT 0,
  branch_id      TEXT NOT NULL DEFAULT 'main',
  cover          TEXT,
  state          TEXT NOT NULL DEFAULT 'idle',
  created_at     TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------- 时间轴 ----------
CREATE TABLE IF NOT EXISTS timeline_node (
  node_id      TEXT PRIMARY KEY,
  session_id   TEXT NOT NULL REFERENCES session(session_id) ON DELETE CASCADE,
  parent_id    TEXT,
  branch_id    TEXT NOT NULL DEFAULT 'main',
  branch_root  TEXT,
  story_min    INTEGER NOT NULL,
  action_type  TEXT,
  duration_min INTEGER,
  location     TEXT,
  status       TEXT NOT NULL DEFAULT 'active',
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_node_branch ON timeline_node(session_id, branch_id, story_min);
CREATE INDEX IF NOT EXISTS idx_node_parent ON timeline_node(parent_id);

CREATE TABLE IF NOT EXISTS node_snapshot (
  node_id        TEXT PRIMARY KEY REFERENCES timeline_node(node_id) ON DELETE CASCADE,
  story_min      INTEGER NOT NULL,
  memory_digest  TEXT,
  event_ids      TEXT NOT NULL DEFAULT '[]',
  char_states    TEXT NOT NULL DEFAULT '[]',
  char_areas     TEXT NOT NULL DEFAULT '{}',
  area_graph_ver TEXT,
  derived_ids    TEXT NOT NULL DEFAULT '[]',
  hot_tail       TEXT NOT NULL DEFAULT '[]',
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------- 剧情片段 ----------
CREATE TABLE IF NOT EXISTS hot_segment (
  seg_id     TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL,
  node_id    TEXT,
  seq        INTEGER NOT NULL,
  story_min  INTEGER NOT NULL,
  type       TEXT NOT NULL,
  payload    TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_hot ON hot_segment(session_id, branch_id, story_min);
CREATE UNIQUE INDEX IF NOT EXISTS idx_hot_seq ON hot_segment(session_id, branch_id, seq);

CREATE TABLE IF NOT EXISTS segment_archive (
  seg_id     TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL,
  story_min  INTEGER NOT NULL,
  type       TEXT NOT NULL,
  payload    TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_arch ON segment_archive(session_id, branch_id, story_min);

-- ---------- 记忆 ----------
CREATE TABLE IF NOT EXISTS event_memory (
  event_id        TEXT PRIMARY KEY,
  session_id      TEXT NOT NULL,
  branch_id       TEXT NOT NULL DEFAULT 'main',
  time_mark       INTEGER NOT NULL,
  participants    TEXT NOT NULL DEFAULT '[]',
  summary         TEXT NOT NULL,
  importance      INTEGER NOT NULL DEFAULT 3,
  tags            TEXT NOT NULL DEFAULT '[]',
  memory_level    TEXT NOT NULL DEFAULT 'L2',
  last_triggered_min INTEGER,
  trigger_count   INTEGER NOT NULL DEFAULT 0,
  status          TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_event ON event_memory(session_id, branch_id, status, time_mark);

-- ---------- 空间 ----------
CREATE TABLE IF NOT EXISTS area_graph (
  location_id   TEXT PRIMARY KEY,
  graph_version TEXT NOT NULL,
  areas         TEXT NOT NULL,
  adjacency     TEXT NOT NULL,
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------- 角色运行时 ----------
CREATE TABLE IF NOT EXISTS character_state (
  session_id       TEXT NOT NULL,
  branch_id        TEXT NOT NULL DEFAULT 'main',
  char_id          TEXT NOT NULL,
  card_id          TEXT,
  name             TEXT NOT NULL,
  tier             TEXT NOT NULL DEFAULT 'supporting',
  memory_level     TEXT NOT NULL DEFAULT 'L2',
  area_id          TEXT,
  relation_score   INTEGER NOT NULL DEFAULT 0,
  appear_count     INTEGER NOT NULL DEFAULT 0,
  first_appear_min INTEGER,
  last_triggered_min INTEGER,
  last_speech_min  INTEGER,
  weight           INTEGER NOT NULL DEFAULT 3,
  status           TEXT NOT NULL DEFAULT 'active',
  extra            TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (session_id, branch_id, char_id)
);
CREATE INDEX IF NOT EXISTS idx_char_active ON character_state(session_id, branch_id, tier, status);

-- ---------- 世界观衍生 ----------
CREATE TABLE IF NOT EXISTS world_derived (
  wid            TEXT PRIMARY KEY,
  world_id       TEXT NOT NULL,
  parent_topic   TEXT NOT NULL,
  summary        TEXT NOT NULL,
  confidence     REAL,
  source         TEXT NOT NULL DEFAULT 'auto-derived',
  importance     INTEGER NOT NULL DEFAULT 3,
  tags           TEXT NOT NULL DEFAULT '[]',
  conflict_check TEXT NOT NULL DEFAULT 'none',
  status         TEXT NOT NULL DEFAULT 'pending_review',
  created_at_min INTEGER,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_derived ON world_derived(world_id, status);

-- ---------- 角色卡 ----------
CREATE TABLE IF NOT EXISTS sik_card (
  card_id    TEXT PRIMARY KEY,
  name       TEXT NOT NULL,
  sha256     TEXT NOT NULL UNIQUE,
  file_path  TEXT NOT NULL,
  source     TEXT NOT NULL DEFAULT 'native',
  origin_ref TEXT,
  tags       TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS converter_task (
  task_id    TEXT PRIMARY KEY,
  filename   TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'queued',
  error_code TEXT,
  preview    TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------- 设置 ----------
CREATE TABLE IF NOT EXISTS app_setting (
  key        TEXT PRIMARY KEY,
  value      TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
