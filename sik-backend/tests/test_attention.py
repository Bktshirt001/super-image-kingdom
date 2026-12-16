"""注意力调度纯函数单测（backend-doc/06）。"""

from __future__ import annotations

from src.core.schemas.attention import NpcState
from src.core.schemas.character import CharacterState
from src.core.schemas.space import Adjacency, Area, AreaGraph
from src.services.attention_service.service import (
    INTERJECT_THRESHOLD,
    MAX_ACTIVE_CONFLICT,
    MAX_ACTIVE_DAILY,
    MIN_SCORE,
    cooldown_penalty,
    decay_topic,
    is_conflict_topic,
    npc_state_of,
    score_npc,
    select_candidates,
    spatial_bonus,
    topic_engagement,
)


def _graph() -> AreaGraph:
    return AreaGraph(
        location_id="tavern",
        areas=[Area(area_id="hall", name="大堂"), Area(area_id="bar", name="吧台"),
               Area(area_id="kitchen", name="后厨")],
        adjacency=[
            Adjacency(from_area="hall", to_area="bar", hear_cost=1),
            Adjacency(from_area="bar", to_area="kitchen", hear_cost=2),
        ],
        default_area="hall",
    )


# ---------------------------------------------------------------- 冷却
def test_cooldown_no_history() -> None:
    assert cooldown_penalty(None, 100) == 0.0


def test_cooldown_tiers() -> None:
    assert cooldown_penalty(97, 100) == -4.0        # 3 分钟前刚说过
    assert cooldown_penalty(90, 100) == -2.0        # 10 分钟
    assert cooldown_penalty(60, 100) == 0.0         # 40 分钟，冷却结束
    assert cooldown_penalty(130, 100) == 0.0        # 时间倒退的异常数据不惩罚


# ---------------------------------------------------------------- 空间
def test_spatial_bonus_by_hear_cost() -> None:
    g = _graph()
    assert spatial_bonus("bar", "bar", g) == 3.0     # 同区域
    assert spatial_bonus("hall", "bar", g) == 1.5    # 相邻
    assert spatial_bonus("hall", "kitchen", g) == -4.0   # 未连通＝隔绝
    assert spatial_bonus(None, "hall", g) == -4.0


def test_spatial_bonus_without_graph_degrades_to_zero() -> None:
    assert spatial_bonus("bar", "hall", None) == 0.0


def test_spatial_bonus_disabled_for_single_area_graph() -> None:
    """单区降级图：所有人都说「同区」，加分没有区分度，按文档要求失效为 0。"""
    from src.services.space_service.service import default_graph

    assert spatial_bonus("main_hall", "main_hall", default_graph("loc")) == 0.0


# ---------------------------------------------------------------- 话题
def test_topic_engagement_counts_hits() -> None:
    npc = NpcState(char_id="inn", name="老板", interest_tags=["打听", "酒馆"])
    assert topic_engagement(npc, "我向老板打听镇上的怪事") > 2.0
    assert topic_engagement(npc, "今天天气不错") == 2.0


def test_topic_engagement_merchant_floor_on_trade() -> None:
    npc = NpcState(char_id="m", name="商人", roles=["merchant"], interest_tags=["香料"])
    assert topic_engagement(npc, "这东西什么价钱") >= 8.0


def test_conflict_topic() -> None:
    assert is_conflict_topic("两人吵了起来")
    assert not is_conflict_topic("我坐下喝了杯酒")


def test_decay_topic() -> None:
    assert decay_topic(8.0) == 7.3
    assert decay_topic(0.5) == 0.0


# ---------------------------------------------------------------- 打分
def test_score_is_bounded_and_rounded() -> None:
    npc = NpcState(char_id="x", name="某人", talkativeness=2, relation_score=2,
                   interest_tags=["打听", "酒馆", "镇上", "酒"])
    s = score_npc(npc, topic="打听酒馆镇上的酒", graph=_graph(), center_area="bar",
                  now_min=100)
    assert -10.0 <= s.total <= 20.0
    assert s.total == round(s.total, 2)
    assert s.total == round(s.topic + s.personality + s.relation + s.spatial + s.cooldown, 2)


# ---------------------------------------------------------------- 筛选
def _npc(char_id: str, *, tags: list[str], talk: int = 0, area: str | None = None) -> NpcState:
    return NpcState(char_id=char_id, name=char_id, interest_tags=tags,
                    talkativeness=talk, area_id=area)


def test_select_marks_passive_and_limits_daily() -> None:
    npcs = [
        _npc("a", tags=["打听", "酒馆"], talk=2),
        _npc("b", tags=["打听"], talk=1),
        _npc("c", tags=[]),
    ]
    cand = select_candidates(npcs, topic="打听酒馆消息", now_min=0)
    assert len(cand.speakers) == MAX_ACTIVE_DAILY
    assert {n.char_id for n in cand.passive} == {"c"}
    assert all(n.passive_only for n in cand.passive)
    assert [s.total for s in cand.scores] == sorted((s.total for s in cand.scores), reverse=True)


def test_select_conflict_allows_three() -> None:
    npcs = [_npc(c, tags=["吵"]) for c in "abcd"]
    cand = select_candidates(npcs, topic="两人吵起来", now_min=0)
    assert len(cand.speakers) == MAX_ACTIVE_CONFLICT


def test_select_empty_when_everyone_is_quiet() -> None:
    npcs = [_npc("a", tags=[], talk=-2), _npc("b", tags=[])]
    cand = select_candidates(npcs, topic="今天天气不错", now_min=0)
    assert cand.speakers == []
    assert len(cand.passive) == 2
    assert all(s.total <= MIN_SCORE for s in cand.scores)


def test_select_is_deterministic_on_ties() -> None:
    npcs = [_npc("b", tags=[]), _npc("a", tags=[])]
    first = select_candidates(npcs, topic="", now_min=0)
    second = select_candidates(npcs, topic="", now_min=0)
    assert [n.char_id for n in first.speakers] == [n.char_id for n in second.speakers]
    assert [s.char_id for s in first.scores] == [s.char_id for s in second.scores]


def test_interject_breaks_cooldown_for_hot_speaker() -> None:
    hot = NpcState(char_id="hot", name="hot", interest_tags=["打听", "酒馆", "镇上", "酒"],
                   talkativeness=2, relation_score=2, last_speech_min=99)
    calm = _npc("calm", tags=["打听"])
    cand = select_candidates([hot, calm], topic="打听酒馆镇上的酒", now_min=100)
    assert "hot" in {n.char_id for n in cand.speakers}
    hot_score = next(s for s in cand.scores if s.char_id == "hot")
    assert hot_score.cooldown < 0
    assert hot_score.total >= INTERJECT_THRESHOLD


def test_interject_can_be_disabled() -> None:
    hot = NpcState(char_id="hot", name="hot", interest_tags=["打听", "酒馆", "镇上", "酒"],
                   talkativeness=2, relation_score=2, last_speech_min=99)
    calm = _npc("calm", tags=["打听"])
    cand = select_candidates([hot, calm], topic="打听酒馆镇上的酒", now_min=100,
                             allow_interject=False)
    assert len(cand.speakers) <= MAX_ACTIVE_DAILY


def test_pool_max_truncates() -> None:
    npcs = [_npc(f"n{i}", tags=["打听"]) for i in range(12)]
    cand = select_candidates(npcs, topic="打听", now_min=0, pool_max=5)
    assert len(cand.scores) == 5


def test_center_area_falls_back_to_majority() -> None:
    npcs = [_npc("a", tags=["打听"], area="bar"), _npc("b", tags=["打听"], area="bar"),
            _npc("c", tags=["打听"], area="hall")]
    cand = select_candidates(npcs, topic="打听", now_min=0)
    assert cand.center_area == "bar"


def test_just_spoke_applies_cooldown_for_chain_rounds() -> None:
    loud = NpcState(char_id="loud", name="loud", interest_tags=["打听"], talkativeness=2,
                    relation_score=2)
    quiet = _npc("quiet", tags=["打听"], talk=1)
    first = select_candidates([loud, quiet], topic="打听", now_min=100)
    assert first.speakers and first.speakers[0].char_id == "loud"

    second = select_candidates([loud, quiet], topic="打听", now_min=100,
                               just_spoke={"loud"})
    loud_score = next(s for s in second.scores if s.char_id == "loud")
    assert loud_score.cooldown == -4.0
    assert second.speakers[0].char_id == "quiet"


# ---------------------------------------------------------------- 状态转换
def test_npc_state_of_uses_tier_default_and_notes_override() -> None:
    main = CharacterState(char_id="c1", session_id="s", tier="main", name="主角", notes="{}")
    assert npc_state_of(main).talkativeness == 1

    loud = CharacterState(
        char_id="c2", session_id="s", tier="extra", name="醉汉",
        relation_score=1, last_speech_min=40,
        notes='{"talkativeness": 2, "identity": "酒馆常客", "interest_tags": ["酒馆"], "roles": ["patron"]}',
    )
    npc = npc_state_of(loud)
    assert npc.talkativeness == 2
    assert npc.relation_score == 1
    assert npc.last_speech_min == 40
    assert "酒馆" in npc.interest_tags
    assert "酒馆常客" in npc.interest_tags      # identity 参与话题命中
    assert npc.roles == ["patron"]
    assert npc.passive_only is False            # 每轮重置
