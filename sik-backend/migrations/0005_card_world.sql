-- 角色卡归属世界：data/worlds/<world_id>/cards/<card_id>.sik
-- 一张卡只属于一个世界；换世界导入时 file_path/world_id 会被更新。
ALTER TABLE sik_card ADD COLUMN world_id TEXT NOT NULL DEFAULT 'demo';
CREATE INDEX IF NOT EXISTS idx_sik_card_world ON sik_card(world_id);
