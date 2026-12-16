"""通用值对象：剧情时间、分页、错误载荷。"""

from __future__ import annotations

from pydantic import BaseModel, Field

MINUTES_PER_DAY = 1440


class StoryTime(BaseModel):
    """剧情时间：内部一律用「从第 1 天 00:00 起的分钟数」表示。"""

    total_minutes: int = Field(default=0, ge=0)

    @property
    def day(self) -> int:
        return self.total_minutes // MINUTES_PER_DAY + 1

    @property
    def hour(self) -> int:
        return (self.total_minutes % MINUTES_PER_DAY) // 60

    @property
    def minute(self) -> int:
        return self.total_minutes % 60

    @classmethod
    def from_minutes(cls, total_minutes: int) -> "StoryTime":
        return cls(total_minutes=max(0, int(total_minutes)))

    @classmethod
    def from_clock(cls, day: int, hour: int, minute: int = 0) -> "StoryTime":
        return cls(total_minutes=(day - 1) * MINUTES_PER_DAY + hour * 60 + minute)

    def add(self, minutes: int) -> "StoryTime":
        return StoryTime.from_minutes(self.total_minutes + max(0, int(minutes)))

    def clock(self) -> str:
        return f"{self.hour:02d}:{self.minute:02d}"

    def label(self) -> str:
        """给前端与旁白使用的自然语言时刻。"""
        return f"第{self.day}天 {self.clock()}"

    def period(self) -> str:
        """时段词，供旁白描写光照。"""
        h = self.hour
        if h < 5:
            return "深夜"
        if h < 8:
            return "清晨"
        if h < 11:
            return "上午"
        if h < 13:
            return "正午"
        if h < 17:
            return "下午"
        if h < 19:
            return "黄昏"
        if h < 22:
            return "夜晚"
        return "深夜"


class Page(BaseModel):
    total: int = 0
    items: list[dict] = []