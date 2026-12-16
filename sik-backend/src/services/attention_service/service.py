"""注意力调度（backend-doc/06）：给在场有名 NPC 打分，筛出本轮有发言资格的人。

设计约束：
  - **纯规则、零 Token 默认**：五项分数全部由确定性规则算出，可单测；
  - **无 IO**：打分与筛选是纯函数，服务类只负责「从仓储取状态 → 调纯函数」；
  - **不做的事**：不生成台词（资格 ≠ 强制发言）、不改角色卡、不写库。

分数构成（与文档一致）：
    total = topic(0–10) + personality(-3..2) + relation(-2..2) + spatial + cooldown
  - topic     话题命中：base = min(10, 2 + hits*2.5)，交易类话题对商人保底 8
  - personality 话痨度：main +1 / supporting 0 / extra -1（可由 notes 覆盖）
  - relation 关系分：直接取 relation_score
  - spatial  听觉空间：hear_cost 0→+3.0 / 1→+1.5 / 2→0 / 3→-4.0，无图时 0（降级）
  - cooldown 冷却：距上次发言 <5 分钟 -4.0，<15 分钟 -2.0，否则 0
"""

from __future__ import annotations

from src.core.schemas.attention import CandidateSet, NpcState, ScoreBreakdown
from src.core.schemas.character import CharacterState
from src.core.schemas.space import AreaGraph
from src.services.character_service.service import DEFAULT_TALKATIVENESS, CharacterService

# ---- 池与阈值 ----
POOL_MAX = 8                 # 单轮调度池上限，其余归背景群体
MAX_ACTIVE_DAILY = 2         # 日常场景最多同时说话人数
MAX_ACTIVE_CONFLICT = 3      # 冲突场景
MIN_SCORE = 3.0              # 低于此分不给发言资格
INTERJECT_THRESHOLD = 8.0    # 破冷却插话阈值
TOPIC_DECAY = 0.7            # 自动链每追加一轮的话题衰减

SCORE_MIN, SCORE_MAX = -10.0, 20.0

# (分钟上限, 惩罚)：<5 → -4.0，<15 → -2.0
COOLDOWN_TABLE: tuple[tuple[int, float], ...] = ((5, -4.0), (15, -2.0))
SPATIAL_MAP: dict[int, float] = {0: 3.0, 1: 1.5, 2: 0.0, 3: -4.0}

CONFLICT_WORDS = ("吵", "骂", "争执", "冲突", "威胁", "拔剑", "动手", "骚乱", "质问", "打起来")
TRADE_WORDS = ("买", "卖", "价钱", "多少", "交易", "货物", "账", "贵", "便宜", "报酬")
MERCHANT_ROLES = ("merchant", "merchant_keeper", "shopkeeper", "trader")


# ---------------------------------------------------------------- 纯函数
def cooldown_penalty(last_speech_min: int | None, now_min: int) -> float:
    """发言冷却惩罚。没说过话 → 0；时间倒退（异常的负 delta）按 0 处理。"""
    if last_speech_min is None:
        return 0.0
    delta = now_min - last_speech_min
    if delta < 0:
        return 0.0
    for bound, penalty in COOLDOWN_TABLE:
        if delta < bound:
            return penalty
    return 0.0


def spatial_bonus(area_id: str | None, center_area: str | None,
                  graph: AreaGraph | None) -> float:
    """听觉空间加成。没有空间图 / 单区降级图时返回 0——「大家一样近」，不奖励也不惩罚。"""
    if graph is None or len(graph.areas) < 2:
        return 0.0
    cost = graph.hear_cost(area_id, center_area)
    return SPATIAL_MAP.get(max(0, min(3, cost)), 0.0)


def _keywords(text: str) -> list[str]:
    """把中文短语切成可匹配的 2 字词，英文/数字整词保留。"""
    text = (text or "").strip()
    if not text:
        return []
    if text.isascii():
        return [text.lower()]
    words: list[str] = []
    for i in range(len(text) - 1):
        words.append(text[i:i + 2])
    return words or [text]


def _matches(source: str, topic: str) -> bool:
    if not source:
        return False
    if source.isascii():
        # 英文角色/标签按整词（去复数）匹配，避免 "mer" 命中 "merchant"
        low = topic.lower()
        return source.lower() in low or source.lower().rstrip("s") in low
    return any(w and w in topic for w in _keywords(source))


def topic_engagement(npc: NpcState, topic: str) -> float:
    """话题参与度：命中的兴趣/身份/名字越多，越想说。

    命中来源（同源只算一次）：interest_tags、roles、name。
    实现补充：identity 由调用方写进 interest_tags，这里不再单独处理。
    """
    text = (topic or "").strip()
    if not text:
        return 2.0
    hits = 0
    for src in (*npc.interest_tags, *npc.roles, npc.name):
        if _matches(src, text):
            hits += 1

    base = min(10.0, 2.0 + hits * 2.5)
    roles = {r.lower() for r in npc.roles}
    if roles & {r.lower() for r in MERCHANT_ROLES} and any(w in text for w in TRADE_WORDS):
        base = max(base, 8.0)
    return base


def is_conflict_topic(topic: str) -> bool:
    return any(w in (topic or "") for w in CONFLICT_WORDS)


def decay_topic(topic_score: float, factor: float = TOPIC_DECAY) -> float:
    """自动链每追加一轮调用一次：话题热度衰减，避免同一个人一直说。"""
    return max(0.0, round(topic_score - factor, 2))


def score_npc(
    npc: NpcState,
    *,
    topic: str = "",
    graph: AreaGraph | None = None,
    center_area: str | None = None,
    now_min: int = 0,
) -> ScoreBreakdown:
    topic_score = topic_engagement(npc, topic)
    personality = float(npc.talkativeness)
    relation = float(npc.relation_score)
    spatial = spatial_bonus(npc.area_id, center_area, graph)
    cooldown = cooldown_penalty(npc.last_speech_min, now_min)

    total = topic_score + personality + relation + spatial + cooldown
    total = round(max(SCORE_MIN, min(SCORE_MAX, total)), 2)
    return ScoreBreakdown(
        char_id=npc.char_id,
        name=npc.name,
        topic=round(topic_score, 2),
        personality=personality,
        relation=relation,
        spatial=spatial,
        cooldown=cooldown,
        total=total,
    )


def _majority_area(npcs: list[NpcState]) -> str | None:
    """没有指定对话中心时的兜底：取人数最多的区域。"""
    counter: dict[str, int] = {}
    for n in npcs:
        if n.area_id:
            counter[n.area_id] = counter.get(n.area_id, 0) + 1
    if not counter:
        return None
    return max(counter.items(), key=lambda kv: (kv[1], kv[0]))[0]


def select_candidates(
    npcs: list[NpcState],
    *,
    topic: str = "",
    graph: AreaGraph | None = None,
    now_min: int = 0,
    center_area: str | None = None,
    player_area: str | None = None,
    min_score: float = MIN_SCORE,
    pool_max: int = POOL_MAX,
    allow_interject: bool = True,
    just_spoke: set[str] | None = None,
) -> CandidateSet:
    """打分 + 筛选。返回 speakers / passive / 明细 scores。

    排序用 (-total, char_id) 保证同分时结果稳定（可单测）。
    speakers 可能为空 —— 行文层据此走「无人接话」的沉默分支。
    just_spoke：本回合内已经说过话的人（自动链第 2 轮起用），按「刚说过」计冷却。
    """
    # 上一轮已被判为 passive 的角色本轮不再评估；copy 一份，避免把结论写回调用方的对象
    pool = [npc.model_copy() for npc in list(npcs)[:pool_max] if not npc.passive_only]
    if just_spoke:
        for npc in pool:
            if npc.char_id in just_spoke:
                npc.last_speech_min = now_min
    center = center_area or player_area or _majority_area(pool)

    scored = [
        (npc, score_npc(npc, topic=topic, graph=graph, center_area=center, now_min=now_min))
        for npc in pool
    ]
    scored.sort(key=lambda pair: (-pair[1].total, pair[0].char_id))

    limit = MAX_ACTIVE_CONFLICT if is_conflict_topic(topic) else MAX_ACTIVE_DAILY
    speakers = [npc for npc, s in scored[:limit] if s.total > min_score]

    if allow_interject:
        speakers = _apply_interject(speakers, scored)

    speaker_ids = {n.char_id for n in speakers}
    passive = [npc for npc, _ in scored if npc.char_id not in speaker_ids]
    for p in passive:
        p.passive_only = True

    return CandidateSet(
        speakers=speakers,
        passive=passive,
        scores=[s for _, s in scored],
        center_area=center,
    )


def _apply_interject(
    speakers: list[NpcState],
    scored: list[tuple[NpcState, ScoreBreakdown]],
) -> list[NpcState]:
    """破冷却插话：分数足够高且正在冷却的人，每轮最多放 1 个进来。"""
    have = {n.char_id for n in speakers}
    for npc, s in scored:
        if npc.char_id in have:
            continue
        if s.total >= INTERJECT_THRESHOLD and s.cooldown < 0:
            speakers = [*speakers, npc]
            break
    return speakers


# ---------------------------------------------------------------- 状态转换
def npc_state_of(state: CharacterState, area_id: str | None = None) -> NpcState:
    """CharacterState（存档）→ NpcState（调度输入）。

    passive_only 每轮重置为 False：它是「上一轮的结论」，不是角色的属性。
    area_id：听觉空间里的实时位置（character_area 表）优先于角色卡上的旧值。
    """
    profile = CharacterService.profile_dict(state)
    talkativeness = profile.get("talkativeness")
    if not isinstance(talkativeness, int):
        talkativeness = DEFAULT_TALKATIVENESS.get(state.tier, 0)

    tags = [str(t) for t in (profile.get("interest_tags") or []) if str(t).strip()]
    identity = str(profile.get("identity") or "").strip()
    if identity and identity != "未知" and identity not in tags:
        tags.append(identity)

    return NpcState(
        char_id=state.char_id,
        name=state.name or state.char_id,
        area_id=area_id or state.area_id,
        talkativeness=max(-3, min(2, int(talkativeness))),
        relation_score=max(-2, min(2, int(state.relation_score or 0))),
        last_speech_min=state.last_speech_min,
        appear_count=state.appear_count,
        passive_only=False,
        interest_tags=tags,
        roles=[str(r) for r in (profile.get("roles") or []) if str(r).strip()],
    )


# ---------------------------------------------------------------- 服务
class AttentionService:
    """取状态 → 调纯函数。没有空间图/没有角色时都能安全降级。"""

    def __init__(self, characters: CharacterService) -> None:
        self._characters = characters

    async def select(
        self,
        session_id: str,
        branch_id: str = "main",
        *,
        topic: str = "",
        now_min: int = 0,
        graph: AreaGraph | None = None,
        player_area: str | None = None,
    ) -> CandidateSet:
        states = await self._characters.list_states(session_id, branch_id, limit=POOL_MAX)
        npcs = [npc_state_of(s) for s in states]
        return select_candidates(
            npcs,
            topic=topic,
            graph=graph,
            now_min=now_min,
            player_area=player_area,
        )

    @staticmethod
    def briefs_for(candidates: CandidateSet, states: list[CharacterState]) -> tuple[list, list]:
        """把候选名单映射回注入用 brief：(speakers, passive)。

        speakers 给 A 路（白名单，可开口）；passive 给 B 路（只写动作神态，禁台词）。
        """
        by_id = {s.char_id: s for s in states}
        speakers = [
            CharacterService.brief_from_state(by_id[n.char_id])
            for n in candidates.speakers
            if n.char_id in by_id
        ]
        passive = [
            CharacterService.brief_from_state(by_id[n.char_id])
            for n in candidates.passive
            if n.char_id in by_id
        ]
        return speakers, passive
