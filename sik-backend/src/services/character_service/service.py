"""角色服务（演示最小集）：在场名单 → 调度输入 → 注入用 brief。

静态人设暂存在 character_state.notes 的 JSON 里（演示过渡方案），
接入 `.sik` 服务后改为读静态卡，本文件的公开方法签名不变。
"""

from __future__ import annotations

import json

from src.core.exceptions import E_CHAR_SCHEMA
from src.core.schemas.character import CharacterBrief, CharacterState, CharacterUpdate, Mention
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.services.character_service.growth import apply_character_update, is_changed, update_summary
from src.services.character_service.mentions import dedupe_mentions
from src.utils.text_helper import new_id, short

DEFAULT_TALKATIVENESS = {"main": 1, "supporting": 0, "extra": -1}


class CharacterService:
    def __init__(self, repo: SqliteCharacterRepo) -> None:
        self._repo = repo

    # ---- notes 里的过渡人设 ----
    @staticmethod
    def profile_dict(state: CharacterState) -> dict:
        try:
            data = json.loads(state.notes or "{}")
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
        return {}

    # 兼容旧名（内部与文档里都出现过 _profile）
    _profile = profile_dict

    @staticmethod
    def brief_from_state(state: CharacterState) -> CharacterBrief:
        profile = CharacterService.profile_dict(state)
        return CharacterBrief(
            char_id=state.char_id,
            name=state.name or state.char_id,
            tier=state.tier,
            identity=short(profile.get("identity", "未知"), 20),
            appearance=short(profile.get("appearance", "未知"), 40),
            personality=short(profile.get("personality", "未知"), 40),
            speech_style=short(profile.get("speech_style", "未知"), 30),
            relation=short(profile.get("relation", "陌生"), 30),
            relation_score=state.relation_score,
            mood=short(state.mood or "未知", 12),
            holdings=[short(h, 20) for h in (state.holdings or [])[:6]],
            area_id=state.area_id,
        )

    async def list_states(self, session_id: str, branch_id: str = "main",
                          limit: int = 50) -> list[CharacterState]:
        """调度用：要完整状态（tier/冷却/关系），不能只用 brief。"""
        return await self._repo.list_active(session_id, branch_id, limit=limit)

    @staticmethod
    def lore_text(states: list[CharacterState], query: str = "", *,
                  max_entries: int = 3, max_examples: int = 2,
                  max_chars: int = 700) -> str:
        """把角色卡 lore 正文与对话示例压成 prompt 块：命中的优先，否则按优先级取前几条。"""
        q = (query or "").lower()
        entries: list[tuple[int, int, int, str, str, str]] = []
        for state in states:
            profile = CharacterService.profile_dict(state)
            name = state.name or state.char_id
            raw_lore = profile.get("lore")
            if not isinstance(raw_lore, list):
                continue
            for idx, item in enumerate(raw_lore):
                if not isinstance(item, dict):
                    continue
                content = str(item.get("content") or "").strip()
                if not content:
                    continue
                keys = item.get("keys") if isinstance(item.get("keys"), list) else []
                key_words = [str(k).strip().lower() for k in keys if str(k).strip()]
                hits = sum(1 for k in key_words if k and k in q)
                try:
                    priority = int(item.get("priority", 10))
                except (TypeError, ValueError):
                    priority = 10
                title = str(item.get("title") or "").strip()
                entries.append((hits, priority, idx, name, title, content))
        matched = [e for e in entries if e[0] > 0]
        pool = matched or entries
        pool.sort(key=lambda e: (-e[0], e[1], e[2]))
        lines: list[str] = []
        used = 0
        for _hits, _priority, _idx, name, title, content in pool[:max_entries]:
            line = f"- {name}" + (f"·{title}" if title else "") + f"：{short(content, 220)}"
            if used + len(line) > max_chars:
                break
            lines.append(line)
            used += len(line)
        examples = 0
        for state in states:
            profile = CharacterService.profile_dict(state)
            example = str(profile.get("examples") or profile.get("sample") or "").strip()
            if not example:
                continue
            line = f"- {state.name or state.char_id}·对话示例：{short(example, 160)}"
            if used + len(line) > max_chars:
                break
            lines.append(line)
            used += len(line)
            examples += 1
            if examples >= max_examples:
                break
        if not lines:
            return ""
        return "【角色设定（只在相关时自然用上，不要逐条复述；引号内是说话示例）】\n" + "\n".join(lines)

    async def get_briefs(self, session_id: str, branch_id: str = "main",
                         char_ids: list[str] | None = None, limit: int = 3) -> list[CharacterBrief]:
        states = await self._repo.list_active(session_id, branch_id, limit=50)
        if char_ids:
            wanted = set(char_ids)
            states = [s for s in states if s.char_id in wanted] or states
        return [self.brief_from_state(s) for s in states[:limit]]

    async def create_from_mention(self, session_id: str, mention: Mention,
                                  branch_id: str = "main", story_min: int = 0) -> CharacterState:
        """动态建档：旁白里出现的新人物，落成 extra 级角色，供后续复用。"""
        if not mention.name:
            raise ValueError(E_CHAR_SCHEMA)
        profile = {
            "identity": mention.identity or "未知",
            "appearance": mention.appearance or "未知",
            "personality": mention.personality or "未知",
            "speech_style": mention.speech_style or "未知",
            "relation": "陌生",
        }
        if mention.details:
            profile["details"] = mention.details
        if mention.sample:
            profile["sample"] = mention.sample
        state = CharacterState(
            char_id=mention.char_id or new_id("char"),
            session_id=session_id,
            branch_id=branch_id,
            name=mention.name,
            tier=mention.tier_hint,
            memory_level="L3",
            first_appear_min=story_min,
            last_triggered_min=story_min,
            weight=3,
            notes=json.dumps(profile, ensure_ascii=False),
        )
        await self._repo.upsert(state)
        return state

    async def create_new_mentions(self, session_id: str, mentions: list[Mention],
                                  *, branch_id: str = "main", story_min: int = 0,
                                  existing_states: list[CharacterState] | None = None) -> list[CharacterState]:
        """批量自动建档：先按 0.85 相似度/别名去重（含本次已建档的），再逐条落成 extra/supporting。"""
        if not mentions:
            return []
        if existing_states is None:
            existing_states = await self.list_states(session_id, branch_id, limit=200)
        known = [s.name for s in existing_states if s.name]
        fresh, _ = dedupe_mentions(mentions, known)
        created: list[CharacterState] = []
        for mention in fresh:
            state = await self.create_from_mention(
                session_id, mention, branch_id=branch_id, story_min=story_min
            )
            created.append(state)
            known.append(mention.name)
        return created

    async def touch_speakers(self, session_id: str, branch_id: str,
                             char_ids: list[str], now_min: int) -> None:
        for cid in char_ids:
            await self._repo.touch_speech(session_id, branch_id, cid, now_min)

    async def apply_updates(self, states: list[CharacterState],
                            updates: list[CharacterUpdate]) -> list[dict]:
        """把轮末抽取到的成长写回角色状态，返回真正发生变化的摘要。"""
        by_id = {s.char_id: s for s in states}
        results: list[dict] = []
        for update in updates:
            before = by_id.get(update.char_id)
            if before is None:
                continue
            after = apply_character_update(before, update)
            if not is_changed(before, after):
                continue
            await self._repo.upsert(after)
            by_id[update.char_id] = after
            results.append(update_summary(before, after))
        return results

    async def name_of(self, session_id: str, char_id: str,
                      branch_id: str = "main") -> str | None:
        """主角也有卡，但主角不进调度池；这里只取名字给空间位置/移动识别用。"""
        state = await self._repo.get(session_id, branch_id, char_id)
        return state.name if state else None

    @staticmethod
    def state_from_card(card, session_id: str, branch_id: str = "main") -> CharacterState:
        """`.sik` 标准卡 → 运行时角色状态（静态人设仍放 notes，等 cards 读缓存再改）。"""
        tags = list(card.meta.tags or [])
        is_protagonist = any(t in ("主角", "protagonist", "player") for t in tags)
        interest = sorted({k for lore in card.lore if lore.enabled for k in lore.keys})
        lore_entries = [
            {
                "title": lore.title,
                "keys": list(lore.keys or []),
                "content": lore.content,
                "priority": lore.priority,
            }
            for lore in card.lore
            if lore.enabled and str(lore.content or "").strip()
        ]
        profile = {
            "identity": card.profile.identity,
            "appearance": card.profile.appearance,
            "personality": card.profile.personality,
            "speech_style": card.profile.speech_style,
            "relation": card.profile.relation_to_user,
            "first_scene": card.profile.first_scene,
            "key_details": card.profile.key_details,
            "talkativeness": card.profile.talkativeness,
            "roles": tags,
            "interest_tags": interest,
            "lore": lore_entries,
            "examples": str(card.opening.mes_example or "").strip(),
        }
        return CharacterState(
            char_id=card.meta.card_id,
            session_id=session_id,
            branch_id=branch_id,
            card_id=card.meta.card_id,
            name=card.meta.name,
            tier="main" if is_protagonist else "supporting",
            memory_level="L1" if is_protagonist else "L2",
            weight=6 if is_protagonist else 4,
            notes=json.dumps(profile, ensure_ascii=False),
        )
