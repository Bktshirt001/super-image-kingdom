"""时间轴服务：耗时标注 + 时间推进 + 节点落库。

耗时优先级（与 backend-doc/01 一致）：
  1. `resolve_duration`：玩家显式声明（「三个小时」「一炷香」「睡到次日清晨」）；
  2. `estimate_duration`：玩家没明说时，让模型从这句话里读出跨度（`llm_estimated`）；
  3. 规则默认（`rule_default`，按 action_type 查表）；
  4. 兜底 30 分钟（`fallback`）。

时间推进只有 `advance` 一个入口，一轮（含自动链追加的轮次）只调用一次。
成文对账（`corrected=True`）属于后置校正，尚未启用。
"""

from __future__ import annotations

import re
import uuid

from src.core.schemas.common import StoryTime
from src.core.schemas.timeline import DurationResult, TimelineNode
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo

MAX_SINGLE_MIN = 7 * 1440

# 行为类型默认耗时（分钟）
DEFAULT_DURATION = {
    "寒暄": 15, "交谈": 30, "交易": 30, "用餐": 45, "休息": 45,
    "短途移动": 45, "长途赶路": 360, "住宿": 480, "等待": 120, "观察": 10,
}

_NUM_TOKEN = r"(?:\d+|[一二两三四五六七八九十]+)"
_CN_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

# (正则, 单位分钟)——数字时长优先；「三小时」「二十分钟」这类中文数字同样算显式声明
_DECLARE_PATTERNS: list[tuple[str, int]] = [
    (rf"({_NUM_TOKEN})\s*(?:个)?(?:小时|钟头)", 60),
    (rf"({_NUM_TOKEN})\s*个?时辰", 120),
    (rf"({_NUM_TOKEN})\s*分钟", 1),
    (r"(\d+)\s*天", 1440),
]


def _parse_count(token: str) -> int | None:
    """把「3」「三」「十二」「二十」这类计数解析成整数；解析不出返回 None。"""
    if token.isdigit():
        return int(token)
    if "十" not in token:
        return _CN_DIGITS.get(token) if len(token) == 1 else None
    head, _, tail = token.partition("十")
    tens = _CN_DIGITS.get(head) if head else 1
    ones = _CN_DIGITS.get(tail, 0) if tail else 0
    if tens is None or (tail and ones is None):
        return None
    return tens * 10 + ones


# 玩家常用的模糊时长说法，直接映射到固定分钟
_ALIAS_DURATION: list[tuple[str, int]] = [
    (r"一(?:个)?晚上|一整夜|通宵", 480),
    (r"一(?:个)?上午|半天", 240),
    (r"一炷香", 30),
    (r"半小时|半个钟头", 30),
    (r"一刻钟", 15),
    (r"一(?:会|小会)(?:儿|会)?|稍(?:等|候)", 15),
    (r"几(?:分钟|步)", 10),
]


# 「把时间推到明天天亮」的说法：等到明天 / 熬到天亮 / 睡到次日清晨 …
_UNTIL_NEXT_DAWN = re.compile(
    r"(?:等|待|熬|撑|守|睡)(?:到|至)?"
    r"(?:次日|第二天|明天|明早|天亮|天亮前)(?:早上|清晨|一早|晨)?"
)


class TimelineService:
    def __init__(self, session_repo: SqliteSessionRepo, timeline_repo: SqliteTimelineRepo) -> None:
        self._sessions = session_repo
        self._nodes = timeline_repo

    async def current(self, session_id: str) -> StoryTime:
        session = await self._sessions.get(session_id)
        minutes = int((session or {}).get("story_min") or 0)
        return StoryTime.from_minutes(minutes)

    def resolve_duration(self, user_input: str, action_hint: str = "",
                         story_time: StoryTime | None = None) -> DurationResult:
        # 1) 玩家显式声明（数字时长优先，其次是「半小时」这类固定说法）
        for pattern, unit in _DECLARE_PATTERNS:
            m = re.search(pattern, user_input)
            if not m:
                continue
            count = _parse_count(m.group(1))
            if not count or count <= 0:
                continue
            return DurationResult(duration_min=min(MAX_SINGLE_MIN, count * unit),
                                  source="player_declared", note=m.group(0))

        for pattern, minutes in _ALIAS_DURATION:
            if re.search(pattern, user_input):
                return DurationResult(duration_min=minutes, source="player_declared",
                                      note=re.search(pattern, user_input).group(0))

        # 2) 「等到明天」「熬到天亮」「睡到次日清晨」这类：反算到目标时刻（次日 06:00），
        #    而不是给一个固定的小时数——从中午等到天亮是 18 小时，不是 8 小时
        if _UNTIL_NEXT_DAWN.search(user_input):
            now = story_time or StoryTime.from_minutes(0)
            target_min = now.total_minutes - (now.total_minutes % 1440) + 1440 + 6 * 60
            return DurationResult(duration_min=target_min - now.total_minutes,
                                  source="player_declared", note=_UNTIL_NEXT_DAWN.search(user_input).group(0))

        # 3) 规则默认
        if action_hint in DEFAULT_DURATION:
            return DurationResult(duration_min=DEFAULT_DURATION[action_hint], source="rule_default")

        # 4) 兜底
        return DurationResult(duration_min=30, source="fallback")

    async def estimate_duration(
        self,
        user_input: str,
        action_hint: str = "",
        *,
        story_time: StoryTime | None = None,
        client=None,
        scene: str = "",
    ) -> DurationResult:
        """规则优先、模型补位：只有「玩家没明说时间」时才让模型估算。

        降级链：显式声明 → 模型估算 → 规则默认 → 兜底 30 分钟。
        演示模型（provider="mock"）不调用估算，避免白跑一次模板拼接。
        """
        rule = self.resolve_duration(user_input, action_hint, story_time)
        if rule.source == "player_declared":
            return rule
        if client is None or getattr(client, "provider", "") == "mock":
            return rule
        if len(user_input.strip()) < 4:  # 「嗯」「好」这类，交给规则默认更稳
            return rule

        from src.llm.tasks import duration_estimate_task

        try:
            estimated = await duration_estimate_task.run(
                client,
                user_input=user_input,
                story_label=(story_time or StoryTime()).label(),
                scene=scene,
            )
        except Exception:  # noqa: BLE001 - 估算失败绝不影响本轮
            return rule
        if estimated is None:
            return rule
        return estimated.model_copy(
            update={"duration_min": min(MAX_SINGLE_MIN, estimated.duration_min)}
        )

    async def advance(self, session_id: str, duration_min: int) -> StoryTime:
        if duration_min < 0:
            from src.core.exceptions import E_TIME_BACKWARD, AppError
            raise AppError(E_TIME_BACKWARD, "耗时不得为负")
        duration_min = min(MAX_SINGLE_MIN, duration_min)
        now = await self.current(session_id)
        new_total = now.total_minutes + duration_min
        await self._sessions.update(session_id, story_min=new_total)
        return StoryTime.from_minutes(new_total)

    async def commit_turn(self, session_id: str, story_time: StoryTime, duration_min: int,
                          action_type: str, location: str | None = None) -> TimelineNode:
        parent = await self._nodes.get_head(session_id)
        node = TimelineNode(
            node_id=f"node_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            parent_id=parent.node_id if parent else None,
            branch_id=(parent.branch_id if parent else "main"),
            branch_root=parent.branch_root if parent else None,
            story_time=story_time,
            action_type=action_type,
            duration_min=duration_min,
            location=location,
        )
        await self._nodes.insert_node(node)
        return node

    async def list_nodes(self, session_id: str) -> list[TimelineNode]:
        return await self._nodes.list_nodes(session_id)