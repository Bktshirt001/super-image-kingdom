"""听觉空间图：离散区域 + 四档听觉代价，不含可视化坐标。"""

from __future__ import annotations

from pydantic import BaseModel, Field

# hear_cost 语义：0 同区域 / 1 相邻 / 2 隔档 / 3 隔绝
HEAR_COST_MAX = 3


class Area(BaseModel):
    area_id: str
    name: str
    desc: str = ""


class Adjacency(BaseModel):
    from_area: str
    to_area: str
    hear_cost: int = Field(default=1, ge=0, le=HEAR_COST_MAX)


class AreaGraph(BaseModel):
    location_id: str
    graph_version: str = "1"
    areas: list[Area] = []
    adjacency: list[Adjacency] = []
    default_area: str | None = None

    def hear_cost(self, a: str | None, b: str | None) -> int:
        if not a or not b:
            return HEAR_COST_MAX
        if a == b:
            return 0
        for e in self.adjacency:
            if (e.from_area == a and e.to_area == b) or (e.from_area == b and e.to_area == a):
                return e.hear_cost
        return HEAR_COST_MAX

    def area_name(self, area_id: str | None) -> str:
        for a in self.areas:
            if a.area_id == area_id:
                return a.name
        return "未知"


class CharacterArea(BaseModel):
    char_id: str
    area_id: str