"""听觉空间仓储：区域图（按 location 复用）+ 角色位置（按会话/分支）。"""

from __future__ import annotations

import json

from sqlalchemy import text

from src.core import db
from src.core.abstractions.space_repo import SpaceRepo
from src.core.schemas.space import Adjacency, Area, AreaGraph, CharacterArea


class SqliteSpaceRepo(SpaceRepo):
    async def get_graph(self, location_id: str) -> AreaGraph | None:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT location_id, graph_version, areas, adjacency FROM area_graph "
                     "WHERE location_id = :lid"),
                {"lid": location_id},
            )
            row = r.mappings().first()
            if not row:
                return None
            return AreaGraph(
                location_id=row["location_id"],
                graph_version=row["graph_version"],
                areas=[Area(**a) for a in json.loads(row["areas"] or "[]")],
                adjacency=[Adjacency(**e) for e in json.loads(row["adjacency"] or "[]")],
                default_area=_default_of(row["areas"], row["adjacency"]),
            )

    async def save_graph(self, graph: AreaGraph) -> None:
        payload = {
            "lid": graph.location_id,
            "ver": graph.graph_version,
            "areas": json.dumps([a.model_dump() for a in graph.areas], ensure_ascii=False),
            "adj": json.dumps([e.model_dump() for e in graph.adjacency], ensure_ascii=False),
        }
        async with db.write_session() as s:
            await s.execute(
                text(
                    "INSERT INTO area_graph (location_id, graph_version, areas, adjacency) "
                    "VALUES (:lid, :ver, :areas, :adj) "
                    "ON CONFLICT(location_id) DO UPDATE SET graph_version=:ver, "
                    "areas=:areas, adjacency=:adj, updated_at=datetime('now')"
                ),
                payload,
            )

    async def get_areas(self, session_id: str, branch_id: str) -> dict[str, str]:
        async with db.read_session() as s:
            r = await s.execute(
                text("SELECT char_id, area_id FROM character_area "
                     "WHERE session_id = :sid AND branch_id = :bid"),
                {"sid": session_id, "bid": branch_id},
            )
            return {row["char_id"]: row["area_id"] for row in r.mappings()}

    async def save_areas(self, session_id: str, branch_id: str,
                         areas: list[CharacterArea]) -> None:
        if not areas:
            return
        async with db.write_session() as s:
            for item in areas:
                await s.execute(
                    text(
                        "INSERT INTO character_area (session_id, branch_id, char_id, area_id) "
                        "VALUES (:sid, :bid, :cid, :aid) "
                        "ON CONFLICT(session_id, branch_id, char_id) DO UPDATE SET "
                        "area_id=:aid, updated_at=datetime('now')"
                    ),
                    {"sid": session_id, "bid": branch_id,
                     "cid": item.char_id, "aid": item.area_id},
                )

    async def update_area(self, session_id: str, branch_id: str,
                          char_id: str, area_id: str) -> None:
        await self.save_areas(session_id, branch_id, [CharacterArea(char_id=char_id,
                                                                   area_id=area_id)])

    async def restore_areas(self, session_id: str, branch_id: str,
                            areas: dict[str, str]) -> None:
        await self.save_areas(
            session_id, branch_id,
            [CharacterArea(char_id=k, area_id=v) for k, v in areas.items()],
        )


def _default_of(areas_json: str, _adjacency_json: str) -> str | None:
    """area_graph 表没有 default_area 列，第一块区域就是默认区（写图时已保证顺序）。"""
    try:
        areas = json.loads(areas_json or "[]")
    except json.JSONDecodeError:
        return None
    if not areas:
        return None
    return areas[0].get("area_id")
