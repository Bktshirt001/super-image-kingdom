"""单轮上下文预算分配器。

固定总预算按优先级切分：L1 常驻 > 热窗口 > 事件 > 世界观 > 角色。
任何一方超支都不能挤压更高优先级，只能压缩自己。
"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_RATIO = {"l1": 0.15, "hot": 0.35, "event": 0.25, "world": 0.15, "char": 0.10}


@dataclass
class Budget:
    total: int
    l1: int = 0
    hot: int = 0
    event: int = 0
    world: int = 0
    char: int = 0
    used: dict[str, int] = field(default_factory=dict)

    def report(self) -> dict:
        return {
            "total": self.total,
            "allocated": {"l1": self.l1, "hot": self.hot, "event": self.event,
                          "world": self.world, "char": self.char},
            "used": self.used,
        }

    def remaining(self) -> int:
        return max(0, self.total - sum(self.used.values()))


class BudgetAllocator:
    def __init__(self, total: int, ratio: dict[str, float] | None = None) -> None:
        self.total = max(0, int(total))
        self.ratio = ratio or DEFAULT_RATIO

    def allocate(self, others: dict[str, int] | None = None) -> Budget:
        """others 可传入其它模块已占用的份额，用于互相竞争同一池子。"""
        keys = ("l1", "hot", "event", "world", "char")
        raw = {k: int(self.total * self.ratio.get(k, 0.0)) for k in keys}

        # 其它模块的占用先从对应份额扣除
        for k, v in (others or {}).items():
            if k in raw:
                raw[k] = max(0, raw[k] - int(v))

        return Budget(total=self.total, **raw)

    def pick(self, scored: list[tuple[object, float]], quota: int,
             cost_fn=lambda x: 1) -> list[object]:
        """按分数从高到低装入，直到配额用尽。"""
        out: list[object] = []
        used = 0
        for item, _score in sorted(scored, key=lambda x: x[1], reverse=True):
            cost = cost_fn(item)
            if used + cost > quota:
                continue
            out.append(item)
            used += cost
        return out