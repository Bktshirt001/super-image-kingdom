"""听觉空间单测（backend-doc/07）。"""

from __future__ import annotations

import asyncio

from src.core.schemas.space import Adjacency, Area, AreaGraph
from src.services.space_service.service import (
    DEFAULT_AREA_ID,
    MAX_AREAS,
    SpaceService,
    apply_moves,
    default_graph,
    detect_moves,
    detect_player_move,
    needs_reextract,
    validate_graph,
)


def _area(area_id: str, name: str = "") -> Area:
    return Area(area_id=area_id, name=name or area_id)


def test_default_graph_has_single_area() -> None:
    g = default_graph("loc_tavern")
    assert [a.area_id for a in g.areas] == [DEFAULT_AREA_ID]
    assert g.default_area == DEFAULT_AREA_ID
    assert g.hear_cost(DEFAULT_AREA_ID, DEFAULT_AREA_ID) == 0


def test_duplicate_area_ids_are_removed() -> None:
    g = validate_graph(AreaGraph(location_id="x", areas=[_area("a"), _area("a"), _area("b")]))
    assert [a.area_id for a in g.areas] == ["a", "b"]


def test_too_many_areas_are_truncated_keeping_default() -> None:
    areas = [_area(f"a{i}") for i in range(MAX_AREAS + 3)]
    g = validate_graph(AreaGraph(location_id="x", areas=areas, default_area=f"a{MAX_AREAS + 2}"))
    assert len(g.areas) == MAX_AREAS
    assert f"a{MAX_AREAS + 2}" in [a.area_id for a in g.areas]
    assert g.default_area == f"a{MAX_AREAS + 2}"


def test_single_area_collapses_to_plain_graph() -> None:
    g = validate_graph(AreaGraph(location_id="x", areas=[_area("only")],
                                 adjacency=[Adjacency(from_area="only", to_area="only")]))
    assert len(g.areas) == 1
    assert g.adjacency == []
    assert g.default_area == "only"


def test_empty_areas_fall_back_to_default_graph() -> None:
    g = validate_graph(AreaGraph(location_id="x", areas=[]))
    assert g.areas[0].area_id == DEFAULT_AREA_ID


def test_edges_with_unknown_endpoints_are_dropped() -> None:
    g = validate_graph(AreaGraph(
        location_id="x",
        areas=[_area("a"), _area("b")],
        adjacency=[Adjacency(from_area="a", to_area="ghost"),
                   Adjacency(from_area="a", to_area="b", hear_cost=1)],
    ))
    assert [(e.from_area, e.to_area) for e in g.adjacency] == [("a", "b")]


def test_hear_cost_is_clamped_and_deduplicated() -> None:
    g = validate_graph(AreaGraph(
        location_id="x",
        areas=[_area("a"), _area("b")],
        adjacency=[Adjacency(from_area="a", to_area="b", hear_cost=2),
                   Adjacency(from_area="b", to_area="a", hear_cost=1)],
    ))
    assert len(g.adjacency) == 1
    assert g.adjacency[0].hear_cost == 2


def test_hear_cost_lookup_is_symmetric() -> None:
    g = validate_graph(AreaGraph(
        location_id="x",
        areas=[_area("a"), _area("b")],
        adjacency=[Adjacency(from_area="a", to_area="b", hear_cost=1)],
    ))
    assert g.hear_cost("a", "b") == g.hear_cost("b", "a") == 1
    assert g.hear_cost("a", "a") == 0
    assert g.hear_cost("a", None) == 3


def test_structure_keywords_trigger_reextract() -> None:
    assert needs_reextract("隔断被砸开，烟尘弥漫") is True
    assert needs_reextract("众人围坐在炭盆边") is False


def _graph_two_areas() -> AreaGraph:
    return AreaGraph(
        location_id="loc",
        areas=[Area(area_id="hall", name="大堂"), Area(area_id="kitchen", name="后厨")],
        adjacency=[Adjacency(from_area="hall", to_area="kitchen", hear_cost=1)],
        default_area="hall",
    )


def test_detect_moves_by_character_name() -> None:
    moves = detect_moves("酒馆老板走进后厨，顺手带上了门。", _graph_two_areas(),
                         {"innkeeper": "酒馆老板"})
    assert moves == [("innkeeper", "kitchen", 0.9)]


def test_detect_moves_ignores_non_movement_sentences() -> None:
    assert detect_moves("后厨飘来一股焦味。", _graph_two_areas(), {}) == []


def test_apply_moves_keeps_player_and_caps_per_turn() -> None:
    graph = _graph_two_areas()
    positions = {"player": "hall", "innkeeper": "hall", "merchant": "hall"}
    text = "我走向后厨。酒馆老板也走进后厨。"
    updated = apply_moves(text, graph, positions, {"innkeeper": "酒馆老板"}, max_moves=1)
    assert sum(1 for k, v in updated.items() if positions.get(k) != v) == 1


def test_apply_moves_noop_when_already_there() -> None:
    graph = _graph_two_areas()
    positions = {"player": "hall"}
    assert apply_moves("我走进大堂。", graph, positions, {}) == positions


def test_detect_player_move_reads_player_input() -> None:
    graph = _graph_two_areas()
    assert detect_player_move("我走到后厨门口，探头往里看。", graph) == "kitchen"
    assert detect_player_move("我坐在大堂的长桌边。", graph) is None


def test_detect_player_move_ignores_npc_subject() -> None:
    graph = _graph_two_areas()
    assert detect_player_move("酒馆老板走进后厨。", graph) is None


def test_apply_and_save_lets_player_declaration_win() -> None:
    class _Repo:
        def __init__(self) -> None:
            self.saved: list = []

        async def save_areas(self, session_id, branch_id, areas) -> None:
            self.saved.extend(areas)

    repo = _Repo()
    svc = SpaceService(repo)  # type: ignore[arg-type]
    out = asyncio.run(svc.apply_and_save(
        "s", "main", _graph_two_areas(), {"player": "hall"}, "大堂里没什么人。", {},
        player_move="kitchen", protagonist="player",
    ))
    assert out["player"] == "kitchen"
    assert [a.area_id for a in repo.saved] == ["kitchen"]
def _graph_with_short_name() -> AreaGraph:
    return AreaGraph(
        location_id="loc",
        areas=[Area(area_id="hall", name="大堂"), Area(area_id="bar", name="吧台区")],
        adjacency=[Adjacency(from_area="hall", to_area="bar", hear_cost=0)],
        default_area="hall",
    )


def test_detect_player_move_accepts_area_short_name() -> None:
    # 模型抽出来的区域叫「吧台区」，玩家只会说「走到吧台」
    assert detect_player_move("我走到吧台边，把铜币推过去。", _graph_with_short_name()) == "bar"


def test_detect_player_move_ignores_leaving_verb() -> None:
    # 「离开吧台」里的吧台是起点，不能把人搬进去
    assert detect_player_move("我离开吧台，回到大堂。", _graph_with_short_name()) == "hall"
def test_detect_player_move_reads_subject_across_comma() -> None:
    # 主语和动词常被逗号隔开：「我把银币留在台面上，走到吧台边」
    text = "我把银币留在台面上，走到吧台边，低声请老板倒一杯酒。"
    assert detect_player_move(text, _graph_with_short_name()) == "bar"