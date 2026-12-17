"""世界自主运转（tick）：纯函数、任务解析与一次完整 tick。"""

from __future__ import annotations

import asyncio

from src.core.schemas.character import CharacterState
from src.core.schemas.common import StoryTime
from src.core.schemas.space import Adjacency, Area, AreaGraph
from src.llm.tasks import world_tick_task
from src.services.attention_service.service import AttentionService
from src.services.character_service.service import CharacterService
from src.services.memory_service.service import MemoryService
from src.services.narrative_service.service import NarrativeService
from src.services.narrative_service.tick import (
    TICK_DEFAULT_MIN,
    TICK_MAX,
    TICK_MIN,
    clamp_tick_minutes,
    group_states_by_area,
    is_audible,
    offscreen_importance,
    offscreen_summary,
    pick_tick_areas,
)
from src.services.space_service.service import SpaceService
from src.services.timeline_service.service import TimelineService
from src.services.world_service.service import WorldService


# ---------------------------------------------------------------- 纯函数


def _graph() -> AreaGraph:
    return AreaGraph(
        location_id="酒馆",
        graph_version="1",
        areas=[
            Area(area_id="main_hall", name="主厅"),
            Area(area_id="kitchen", name="后厨"),
            Area(area_id="cellar", name="地窖"),
        ],
        adjacency=[
            Adjacency(from_area="main_hall", to_area="kitchen", hear_cost=1),
            Adjacency(from_area="main_hall", to_area="cellar", hear_cost=2),
        ],
        default_area="main_hall",
    )


def _state(char_id: str, name: str = "", area_id: str | None = None) -> CharacterState:
    return CharacterState(
        char_id=char_id, session_id="sess_tick", name=name or char_id,
        tier="supporting", memory_level="L2", area_id=area_id,
    )


def test_clamp_tick_minutes() -> None:
    assert clamp_tick_minutes(None) == TICK_DEFAULT_MIN
    assert clamp_tick_minutes(1) == TICK_MIN
    assert clamp_tick_minutes(600) == 600
    assert clamp_tick_minutes(10**9) == TICK_MAX


def test_is_audible_by_hear_cost() -> None:
    g = _graph()
    assert is_audible(g, "main_hall", "main_hall") is True   # 同区 0
    assert is_audible(g, "main_hall", "kitchen") is True     # 相邻 1，听得见
    assert is_audible(g, "main_hall", "cellar") is False     # 隔一档 2，听不见
    assert is_audible(g, "main_hall", "nowhere") is False    # 未连通 3
    assert is_audible(None, "main_hall", "main_hall") is False
    assert is_audible(g, None, "main_hall") is False


def test_group_states_by_area_defaults_to_graph_default() -> None:
    g = _graph()
    states = [_state("a"), _state("b"), _state("c")]
    groups = group_states_by_area(states, {"b": "kitchen"}, g)
    assert [s.char_id for s in groups["kitchen"]] == ["b"]
    assert sorted(s.char_id for s in groups["main_hall"]) == ["a", "c"]


def test_pick_tick_areas_prefers_player_then_busiest() -> None:
    g = _graph()
    groups = {"kitchen": [_state("a"), _state("b")], "cellar": [_state("c")]}
    assert pick_tick_areas(g, groups, "main_hall") == ["main_hall", "kitchen", "cellar"]
    assert pick_tick_areas(g, groups, "kitchen") == ["kitchen", "cellar"]
    assert pick_tick_areas(g, {}, None) == ["main_hall"]
    assert pick_tick_areas(g, {}, "main_hall") == ["main_hall"]
    assert pick_tick_areas(g, groups, "main_hall", max_areas=2) == ["main_hall", "kitchen"]
    assert pick_tick_areas(g, groups, "main_hall", max_areas=1) == ["main_hall"]


def test_offscreen_summary_and_importance() -> None:
    from src.core.schemas.segment import NarrativeSegment, SpeechSegment

    segs = [
        NarrativeSegment(content="灶上的水开了。"),
        SpeechSegment(char_id="a", name="莉娜", text="后头的汤要糊了。"),
    ]
    summary = offscreen_summary("后厨", segs)
    assert "后厨" in summary and "莉娜：后头的汤要糊了。" in summary
    assert offscreen_importance(segs) == 3
    assert offscreen_importance([segs[0]]) == 2
    long = offscreen_summary("后厨", [NarrativeSegment(content="字" * 500)])
    assert len(long) <= 240 and long.endswith("…")


# ---------------------------------------------------------------- 任务解析


class _Resp:
    def __init__(self, content: str) -> None:
        self.content = content


class TickClient:
    provider = "openai_compat"
    model = "fake"

    def __init__(self, content: str) -> None:
        self.content = content
        self.prompts: list[str] = []

    async def chat_completion(self, messages, **kwargs):
        self.prompts.append("\n".join(m.content for m in messages))
        return _Resp(self.content)


def _brief(char_id: str, name: str) -> CharacterBrief:
    from src.core.schemas.character import CharacterBrief

    return CharacterBrief(char_id=char_id, name=name, tier="supporting",
                          identity="酒馆里的人", speech_style="平常")


def test_world_tick_task_parses_and_filters() -> None:
    payload = (
        '{"segments":['
        '{"type":"narrative","content":"窗外的雨小了一些。","duration":9},'
        '{"type":"speech","char_id":"npc_a","name":"x","action":"低声","text":"该打烊了。","duration":5},'
        '{"type":"speech","char_id":"ghost","name":"路人","text":"我是外人，应被丢弃"},'
        '{"type":"speech","char_id":"npc_a","name":"x","text":""},'
        '{"type":"narrative","content":"   "}'
        ']}'
    )
    client = TickClient(payload)
    segs = asyncio.run(world_tick_task.run(
        client,
        area_id="main_hall", area_name="主厅", scene="酒馆",
        story_time=StoryTime.from_minutes(120), elapsed_min=120,
        core="微光", ctx_text="", briefs=[_brief("npc_a", "老巴尔特")],
        audible=True,
    ))
    assert [s.type for s in segs] == ["narrative", "speech"]
    assert all(s.duration == 0 for s in segs)
    assert segs[1].char_id == "npc_a" and segs[1].name == "老巴尔特"
    assert "task:world_tick" in client.prompts[0]
    assert "char_id=npc_a name=老巴尔特" in client.prompts[0]


# ---------------------------------------------------------------- 集成：一次 tick


class FakeSessionRepo:
    def __init__(self) -> None:
        self.session = {
            "session_id": "sess_tick", "title": "tick 测试", "world_id": "demo",
            "protagonist_id": "hero", "story_min": 0, "branch_id": "main",
            "state": "idle", "created_at": "", "updated_at": "",
        }

    async def get(self, session_id: str):
        return dict(self.session) if session_id == self.session["session_id"] else None

    async def update(self, session_id: str, **fields):
        self.session.update(fields)
        return dict(self.session)


class FakeTimelineRepo:
    def __init__(self) -> None:
        self.nodes: list = []

    async def get_head(self, session_id: str):
        return self.nodes[-1] if self.nodes else None

    async def insert_node(self, node) -> None:
        self.nodes.append(node)

    async def list_nodes(self, session_id: str, branch_id=None, limit: int = 500):
        return list(self.nodes)


class FakeMemoryRepo:
    def __init__(self) -> None:
        self.hot: list = []
        self.archived: list = []

    async def next_seq(self, session_id: str, branch_id: str = "main") -> int:
        rows = [*self.archived, *self.hot]
        return max((s.seq for s in rows), default=0) + 1

    async def append_hot(self, segments) -> int:
        self.hot.extend(segments)
        return len(segments)

    async def recent_segments(self, session_id: str, branch_id: str = "main",
                              limit: int = 12):
        return sorted(self.hot, key=lambda s: s.seq)[-limit:]

    async def count(self, session_id: str, branch_id: str = "main") -> int:
        return len(self.hot)

    async def archive_hot(self, session_id: str, branch_id: str = "main") -> int:
        self.archived.extend(self.hot)
        self.hot = []
        return len(self.archived)

    async def clear_hot(self, session_id: str, branch_id: str = "main") -> int:
        self.hot = []
        return 0


class FakeEventRepo:
    def __init__(self) -> None:
        self.events: dict = {}

    async def upsert(self, event) -> str:
        self.events[event.event_id] = event
        return event.event_id

    async def recent(self, session_id: str, branch_id: str = "main", limit: int = 100):
        return sorted(self.events.values(), key=lambda e: e.time_mark, reverse=True)[:limit]

    async def search(self, session_id: str, keyword: str, branch_id: str = "main",
                     limit: int = 100):
        return [e for e in self.events.values() if keyword in e.summary][:limit]

    async def set_status(self, ids, status: str) -> None:
        for i in ids:
            if i in self.events:
                self.events[i] = self.events[i].model_copy(update={"status": status})

    async def touch(self, ids, now_min: int) -> None:
        return None


class FakeCharacterRepo:
    def __init__(self, states: list[CharacterState]) -> None:
        self.states = {s.char_id: s for s in states}
        self.touched: list[str] = []

    async def list_active(self, session_id: str, branch_id: str = "main",
                          limit: int = 50):
        rows = [s for s in self.states.values() if s.status == "active"]
        return rows[:limit]

    async def get(self, session_id: str, branch_id: str, char_id: str):
        return self.states.get(char_id)

    async def touch_speech(self, session_id: str, branch_id: str,
                           char_id: str, now_min: int) -> None:
        self.touched.append(char_id)


class FakeSpaceRepo:
    def __init__(self, graph: AreaGraph, positions: dict[str, str]) -> None:
        self.graph = graph
        self.positions = dict(positions)

    async def get_graph(self, location_id: str):
        return self.graph if location_id == self.graph.location_id else None

    async def save_graph(self, graph: AreaGraph) -> None:
        self.graph = graph

    async def get_areas(self, session_id: str, branch_id: str = "main") -> dict[str, str]:
        return dict(self.positions)

    async def save_areas(self, session_id: str, branch_id: str, areas) -> None:
        for a in areas:
            self.positions[a.char_id] = a.area_id


def _service(tmp_path, graph: AreaGraph, positions: dict[str, str],
             states: list[CharacterState]):
    sessions = FakeSessionRepo()
    timeline_repo = FakeTimelineRepo()
    mem_repo = FakeMemoryRepo()
    events = FakeEventRepo()
    char_repo = FakeCharacterRepo(states)
    space_repo = FakeSpaceRepo(graph, positions)
    timeline = TimelineService(sessions, timeline_repo)
    memory = MemoryService(mem_repo, events)
    characters = CharacterService(char_repo)
    space = SpaceService(space_repo)
    world = WorldService(worlds_dir=tmp_path / "worlds")
    service = NarrativeService(
        sessions=sessions, timeline=timeline, memory=memory, memory_repo=mem_repo,
        characters=characters, world=world, attention=AttentionService(characters),
        space=space,
    )
    return service, {"sessions": sessions, "timeline": timeline_repo, "mem": mem_repo,
                     "events": events, "chars": char_repo, "space": space_repo}


def test_produce_tick_hears_own_area_and_stores_offscreen_as_event(tmp_path) -> None:
    g = AreaGraph(
        location_id="酒馆", graph_version="1",
        areas=[Area(area_id="main_hall", name="主厅"), Area(area_id="kitchen", name="后厨")],
        adjacency=[Adjacency(from_area="main_hall", to_area="kitchen", hear_cost=2)],
        default_area="main_hall",
    )
    npc = _state("npc_a", "老巴尔特")
    service, fakes = _service(tmp_path, g, {"hero": "main_hall", "npc_a": "kitchen"}, [npc])

    result = asyncio.run(service.produce_tick(
        "sess_tick", minutes=120, scene="酒馆", profile=None,
    ))

    # 时间推进了 120 分钟，节点动作是「等待」
    assert result["story_label"] == "第1天 02:00"
    assert result["duration_min"] == 120 and result["duration_source"] == "time_passed"
    node = fakes["timeline"].nodes[0]
    assert node.action_type == "等待" and node.duration_min == 120

    # 主厅（自己所在区）听得见；后厨 hear_cost=2 → 进事件记忆，不进剧情流
    tick = result["tick"]
    assert tick["heard_areas"] == ["main_hall"]
    assert tick["offscreen_count"] == 1
    assert tick["offscreen"][0]["area_name"] == "后厨"

    assert [s["type"] for s in result["segments"]] == ["narrative"]
    events = list(fakes["events"].events.values())
    assert len(events) == 1
    assert "后厨" in events[0].summary and "老巴尔特" in events[0].summary
    assert events[0].importance == 3  # 有台词 → 3
    assert "tick" in events[0].tags

    # 落库连续，seq 从 1 开始
    assert result["seq_from"] == 1 and result["seq_to"] == 1
    assert len(fakes["mem"].hot) == 1
    assert fakes["chars"].touched == ["npc_a"]  # 听不见但在说话的也要刷冷却


def test_produce_tick_adjacent_area_is_audible(tmp_path) -> None:
    g = AreaGraph(
        location_id="酒馆", graph_version="1",
        areas=[Area(area_id="main_hall", name="主厅"), Area(area_id="kitchen", name="后厨")],
        adjacency=[Adjacency(from_area="main_hall", to_area="kitchen", hear_cost=1)],
        default_area="main_hall",
    )
    npc = _state("npc_a", "老巴尔特")
    service, fakes = _service(tmp_path, g, {"hero": "main_hall", "npc_a": "kitchen"}, [npc])

    result = asyncio.run(service.produce_tick("sess_tick", minutes=30, scene="酒馆", profile=None))

    assert result["tick"]["offscreen_count"] == 0
    assert set(result["tick"]["heard_areas"]) == {"main_hall", "kitchen"}
    assert any(s["type"] == "speech" and s["char_id"] == "npc_a" for s in result["segments"])
    assert fakes["events"].events == {}
    assert result["seq_from"] == 1 and result["seq_to"] == result["seq_from"] + len(result["segments"]) - 1
