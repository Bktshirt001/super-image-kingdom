-- 0003 角色所在区域（听觉空间）
-- 位置按「会话 + 分支」存：同一张角色卡在不同存档里可以在不同区域。
-- 主角也在里面（char_id = protagonist_id），便于把对话中心定在玩家所在区。
CREATE TABLE IF NOT EXISTS character_area (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  char_id    TEXT NOT NULL,
  area_id    TEXT NOT NULL,
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (session_id, branch_id, char_id)
);

CREATE INDEX IF NOT EXISTS idx_character_area_session
  ON character_area (session_id, branch_id);
