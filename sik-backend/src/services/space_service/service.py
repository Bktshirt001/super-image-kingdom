"""听觉空间服务（backend-doc/07）：离散区域图 + 四档听觉代价，不含坐标。

职责边界：
  - **区域图**：按 location 复用（第一次进新场景才抽取，之后读缓存）；
  - **位置**：按「会话 + 分支」存，主角也在里面（char_id = protagonist_id）；
  - **降级链**：LLM 抽取 → 默认单区图（空间分失效）→ 手动覆盖文件由上层负责；
  - 本服务不参与打分，只提供 hear_cost 查询所需的 AreaGraph。

刻意不做：可视化地图、二维坐标、寻路、跨场景传送。
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from src.core.abstractions.llm_base import BaseLLMClient
from src.core.abstractions.space_repo import SpaceRepo
from src.core.schemas.space import Adjacency, Area, AreaGraph, CharacterArea

# ---- 区域图规模 ----
MAX_AREAS = 7      # 超过则截断：单场景区域太多，空间分就没意义了
MIN_AREAS = 2      # 少于 2 个区域直接退化为单区
HEAR_COST_MAX = 3

# ---- 增量移动 ----
MOVE_CONFIDENCE_MIN = 0.8
MAX_MOVES_PER_TURN = 2
MOVE_VERBS = ("走向", "走进", "走到", "跑到", "退回", "回到", "来到", "钻进",
              "上了", "下了", "翻过", "离开", "蹭到", "挪到")
STRONG_VERBS = ("走向", "走进", "走到", "跑到", "离开")
# 「离开吧台」里的吧台是**起点**不是终点，方向读错就会把人搬进刚走开的地方
LEAVE_VERBS = ("离开", "走出", "出了", "逃出")
PLAYER_ALIASES = ("我", "咱", "我们", "玩家")
STRUCTURE_KEYWORDS = ("塌", "破", "隔断", "砸开")

DEFAULT_AREA_ID = "main_hall"
DEFAULT_AREA_NAME = "主厅"


# ---------------------------------------------------------------- 图构建
def default_graph(location_id: str) -> AreaGraph:
    """降级图：一个区域，所有人都「同区」，空间分恒为 0（不奖励也不惩罚）。"""
    return AreaGraph(
        location_id=location_id,
        areas=[Area(area_id=DEFAULT_AREA_ID, name=DEFAULT_AREA_NAME, desc="唯一可见区域")],
        adjacency=[],
        default_area=DEFAULT_AREA_ID,
    )


def needs_reextract(text: str) -> bool:
    """场景描述里出现结构改造字样 → 旧图可能失效，需要重抽。"""
    return any(w in (text or "") for w in STRUCTURE_KEYWORDS)


def validate_graph(graph: AreaGraph) -> AreaGraph:
    """把 LLM 抽出来的图修成可用的图：去重、补默认区、截断、丢脏边。"""
    areas: list[Area] = []
    seen: set[str] = set()
    for area in graph.areas:
        area_id = (area.area_id or "").strip()
        if not area_id or area_id in seen:
            continue
        seen.add(area_id)
        areas.append(Area(area_id=area_id, name=(area.name or area_id).strip(),
                          desc=area.desc or ""))

    if not areas:
        return default_graph(graph.location_id)

    default_area = graph.default_area if graph.default_area in seen else areas[0].area_id

    # 区域太多：保留默认区 + 前 MAX_AREAS-1 个
    if len(areas) > MAX_AREAS:
        kept = [a for a in areas if a.area_id == default_area]
        kept += [a for a in areas if a.area_id != default_area][: MAX_AREAS - len(kept)]
        areas = kept

    # 区域太少：退化为单区图（多了也没意义）
    if len(areas) < MIN_AREAS:
        return AreaGraph(
            location_id=graph.location_id,
            graph_version=graph.graph_version or "1",
            areas=[Area(area_id=areas[0].area_id, name=areas[0].name, desc=areas[0].desc)],
            adjacency=[],
            default_area=areas[0].area_id,
        )

    ids = {a.area_id for a in areas}
    edges: list[Adjacency] = []
    seen_edges: set[tuple[str, str]] = set()
    for e in graph.adjacency:
        if e.from_area not in ids or e.to_area not in ids or e.from_area == e.to_area:
            continue
        key = tuple(sorted((e.from_area, e.to_area)))
        if key in seen_edges:
            continue
        seen_edges.add(key)
        edges.append(Adjacency(from_area=e.from_area, to_area=e.to_area,
                               hear_cost=max(0, min(HEAR_COST_MAX, int(e.hear_cost)))))

    return AreaGraph(
        location_id=graph.location_id,
        graph_version=graph.graph_version or "1",
        areas=areas,
        adjacency=edges,
        default_area=default_area,
    )


_AREA_SUFFIXES = ("区", "前", "边", "角", "处", "内", "里")


def _area_names(area: Area) -> list[str]:
    """区域名的可匹配写法：全名 + 去掉「区/前/边/角」等尾缀的短名。

    模型抽出来的区域叫「吧台区」，玩家却只会说「走到吧台」——不认短名就永远匹配不上。
    """
    name = (area.name or "").strip()
    if not name:
        return []
    variants = [name]
    if len(name) >= 3 and name[-1] in _AREA_SUFFIXES:
        variants.append(name[:-1])
    return variants


def _iter_area_mentions(text: str, graph: AreaGraph):
    """按区域名（含短名）在文本里逐个找出现位置，产出 (area, 结束下标)。"""
    for area in graph.areas:
        for aname in _area_names(area):
            for m in re.finditer(re.escape(aname), text):
                yield area, m.start()


# ---------------------------------------------------------------- 增量移动
def detect_moves(text: str, graph: AreaGraph,
                 names: Mapping[str, str]) -> list[tuple[str, str, float]]:
    """从叙述文本里找「谁走到哪」：返回 (char_id, area_id, 置信度)。

    只认「区域名前面 10 字内出现移动动词」这一种明确句式，
    主语靠「区域名前面 16 字内出现的角色名」判定，认不出就丢弃（宁可不改位置）。
    """
    found: list[tuple[str, str, float]] = []
    text = text or ""
    for area, start in _iter_area_mentions(text, graph):
        window = text[max(0, start - 10):start]
        verb = next((v for v in MOVE_VERBS if v in window), None)
        if verb is None or verb in LEAVE_VERBS:
            continue
        subject_window = text[max(0, start - 16):start]
        subject = next((cid for cid, name in names.items()
                        if name and name in subject_window), None)
        if subject is None and any(a in window for a in PLAYER_ALIASES):
            subject = "player"
        if subject is None:
            continue
        confidence = 0.9 if verb in STRONG_VERBS else 0.8
        found.append((subject, area.area_id, confidence))
    return found


def _subject_window(text: str, start: int, limit: int = 40) -> str:
    """区域名之前的主语窗口：跨逗号取，遇句号/问号/分号才截断。

    「我把银币留在台面上，走到吧台边」的主语在逗号前面，
    只取逗号后的片段会看不到「我」，玩家声明的移动就丢了。
    """
    frag = text[max(0, start - limit):start]
    for sep in ("。", "！", "？", "；", "\n"):
        frag = frag.replace(sep, "，")
    return frag


def detect_player_move(text: str, graph: AreaGraph) -> str | None:
    """玩家自己声明的位置变化：「我走到吧台边」「我推开里屋的门」。

    旁白由模型写，玩家输入的移动它未必照抄；不读玩家原话，位置就永远停在默认区。
    只认主语是玩家（PLAYER_ALIASES）的句子，避免把「莉娜走进后厨」算到玩家头上。
    """
    text = text or ""
    for area, start in _iter_area_mentions(text, graph):
        window = text[max(0, start - 10):start]
        verb = next((v for v in MOVE_VERBS if v in window), None)
        if verb is None or verb in LEAVE_VERBS:
            continue
        if any(a in _subject_window(text, start) for a in PLAYER_ALIASES):
            return area.area_id
    return None


def apply_moves(text: str, graph: AreaGraph, positions: Mapping[str, str],
                names: Mapping[str, str], *,
                confidence_min: float = MOVE_CONFIDENCE_MIN,
                max_moves: int = MAX_MOVES_PER_TURN) -> dict[str, str]:
    """把本轮叙述里的移动落到位置上：一次最多改 max_moves 人，没变的不算一次。"""
    updated = dict(positions)
    applied = 0
    for char_id, area_id, confidence in detect_moves(text, graph, names):
        if confidence < confidence_min:
            continue
        if updated.get(char_id) == area_id:
            continue
        if applied >= max_moves:
            break
        updated[char_id] = area_id
        applied += 1
    return updated


# ---------------------------------------------------------------- 服务
class SpaceService:
    """图与位置的读写入口。没有图/没有位置时全部降级为单区，绝不阻塞行文。"""

    def __init__(self, repo: SpaceRepo) -> None:
        self._repo = repo

    async def ensure_graph(self, location_id: str, *, scene: str = "",
                           names: list[str] | None = None,
                           client: BaseLLMClient | None = None) -> AreaGraph:
        """取图：有缓存且场景没改造 → 直接用；否则抽取（演示模型跳过，直接降级）。"""
        cached = await self._repo.get_graph(location_id)
        if cached is not None and not needs_reextract(scene):
            return cached

        graph: AreaGraph | None = None
        if client is not None and getattr(client, "provider", "mock") != "mock":
            from src.llm.tasks import space_task  # 延迟导入：演示路径完全不走 LLM

            graph = await space_task.run(client, location_id=location_id,
                                         scene=scene, names=names or [])

        graph = validate_graph(graph or default_graph(location_id))
        await self._repo.save_graph(graph)
        return graph

    async def load_positions(self, session_id: str, branch_id: str) -> dict[str, str]:
        return await self._repo.get_areas(session_id, branch_id)

    async def assign(self, session_id: str, branch_id: str, graph: AreaGraph,
                     char_ids: list[str]) -> dict[str, str]:
        """给还没有位置的角色分配默认区，并把新增位置落库。"""
        positions = await self._repo.get_areas(session_id, branch_id)
        default_area = graph.default_area or (graph.areas[0].area_id if graph.areas else None)
        missing = [cid for cid in char_ids if cid and cid not in positions]
        if default_area and missing:
            await self._repo.save_areas(
                session_id, branch_id,
                [CharacterArea(char_id=cid, area_id=default_area) for cid in missing],
            )
            positions.update({cid: default_area for cid in missing})
        return positions

    async def apply_and_save(self, session_id: str, branch_id: str, graph: AreaGraph,
                             positions: Mapping[str, str], text: str,
                             names: Mapping[str, str], *,
                             player_move: str | None = None,
                             protagonist: str | None = None) -> dict[str, str]:
        updated = apply_moves(text, graph, positions, names)
        # 玩家显式声明优先于旁白推断（文档：玩家显式 > 模型推断），且不受 2 人上限约束
        if player_move and protagonist and updated.get(protagonist) != player_move:
            updated[protagonist] = player_move
        changed = [CharacterArea(char_id=cid, area_id=aid)
                   for cid, aid in updated.items() if positions.get(cid) != aid]
        if changed:
            await self._repo.save_areas(session_id, branch_id, changed)
        return updated
