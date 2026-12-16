"""记忆老化（backend-doc/02）：权重公式、分层、老化档位、长跃迁判定。

全部是纯函数：给定「距现在多少分钟 / 触发过没有」，返回该记忆的处理动作。
落库动作（改 status、归档、清空热窗口）在 MemoryService 里，本模块不碰 IO。
"""

from __future__ import annotations

from src.core.schemas.memory import EventMemory

# ---- 权重 ----
RECENCY_STEPS: tuple[tuple[int, int], ...] = ((1440, 3), (4320, 2), (10080, 1))
IMPORTANCE_MAX = 5
RELEVANCE_MAX = 2

# ---- 老化档位：(最大年龄分钟, 动作) ----
AGE_STEPS: tuple[tuple[int, str], ...] = (
    (1 * 1440, "keep"),              # ≤1 天：全留
    (2 * 1440, "compress_l3"),       # ≤2 天：L3 精简
    (4 * 1440, "evict_half_l3"),     # ≤4 天：淘汰一半流水
    (7 * 1440, "drop_l3"),           # ≤7 天：未触发的 L3 移出上下文
    (15 * 1440, "summary_only_l2"),  # ≤15 天：L2 只留摘要
)
COLD_ACTION = "cold"                 # >15 天且未触发：移出并标 cold

LONG_JUMP_MIN = 240                  # ≥4 剧情小时的跃迁触发硬重置
ARCHIVE_TIER = "mid"                 # weight 达到此档的才值得归档
IMPORTANCE_MIN_ARCHIVE = 3           # 低于此重要度的是闲聊，不值得进事件库


def recency_score(delta_min: int) -> int:
    """新近度 0–3：越近越高；时间倒退（负值）按「刚刚发生」处理。"""
    if delta_min < 0:
        delta_min = 0
    for bound, score in RECENCY_STEPS:
        if delta_min <= bound:
            return score
    return 0


def weight_of(importance: int, delta_min: int, relevance: int = 0) -> int:
    """weight = importance(0–5) + recency(0–3) + relevance(0–2)，范围 0–10。"""
    imp = max(0, min(IMPORTANCE_MAX, int(importance)))
    rel = max(0, min(RELEVANCE_MAX, int(relevance)))
    return max(0, min(10, imp + recency_score(delta_min) + rel))


def tier_of(weight: int) -> str:
    """分层：<4 low（流水）/ <8 mid（中长期）/ ≥8 high（核心）。"""
    if weight < 4:
        return "low"
    if weight < 8:
        return "mid"
    return "high"


def age_action(age_min: int, triggered: bool = False) -> str:
    """按年龄给动作。triggered=True（近期被召回）的记忆不降级。"""
    if age_min <= AGE_STEPS[0][0]:
        return "keep"
    if triggered:
        return "keep"
    for bound, action in AGE_STEPS[1:]:
        if age_min <= bound:
            return action
    return COLD_ACTION


def should_hard_reset(duration_min: int, threshold: int = LONG_JUMP_MIN) -> bool:
    """长跃迁（住店、赶路一整天）→ 摘要归档并清空热窗口。"""
    return int(duration_min) >= threshold


def events_to_archive(events: list[EventMemory], now_min: int) -> list[EventMemory]:
    """挑选值得从热窗口搬进事件库的记忆。

    只看新近度没有意义（刚发生的事新近度都是满分），必须同时要求重要度达标：
    闲聊（importance<3）就算刚说完，也不值得占事件库的位置。
    """
    out: list[EventMemory] = []
    for e in events:
        if e.importance < IMPORTANCE_MIN_ARCHIVE:
            continue
        weight = weight_of(e.importance, now_min - e.time_mark)
        if tier_of(weight) in (ARCHIVE_TIER, "high"):
            out.append(e)
    return out
