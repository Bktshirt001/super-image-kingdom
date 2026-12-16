"""快照与分支回溯服务。

三件事：
1. **capture**：每轮结束把「记忆摘要 / 事件 id / 角色状态 / 位置 / 图版本 / 热窗口尾巴」
   压成一行 node_snapshot——回溯时不用重放剧情，按快照重建即可。
2. **fork**：以某个节点为基点深拷贝出一个**新会话**。原会话完全不动，
   新会话的节点 id 全部重新生成（node_id 是全局主键，不能复用），
   片段的 seq 保持原样（前端断线补齐依赖连续 seq），角色/位置/快照一起搬。
3. **rewind**：view 只读；replay 把目标之后的节点标 deprecated（可恢复），
   并把会话时钟回拨到目标时刻——之后新生成的内容自然落在新分支上。

为什么 fork 用「新会话」而不是「同会话新分支」：
前端只认识 session_id，分支维度要额外一套 UI；新会话在列表里天然可区分、可删除，
也不会把「回到过去」误写成「覆盖现在」。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from src.core.exceptions import E_NODE_NOT_FOUND, NotFoundError
from src.core.schemas.common import StoryTime
from src.core.schemas.segment import StoredSegment
from src.core.schemas.timeline import JumpResult, NodeSnapshot, TimelineNode
from src.persistence.sqlite_character_repo import SqliteCharacterRepo
from src.persistence.sqlite_event_repo import SqliteEventRepo
from src.persistence.sqlite_memory_repo import SqliteMemoryRepo
from src.persistence.sqlite_session_repo import SqliteSessionRepo
from src.persistence.sqlite_snapshot_repo import SqliteSnapshotRepo
from src.persistence.sqlite_space_repo import SqliteSpaceRepo
from src.persistence.sqlite_timeline_repo import SqliteTimelineRepo

HOT_TAIL_MAX = 3
DIGEST_MAX = 400


class SnapshotService:
    def __init__(
        self,
        repo: SqliteSnapshotRepo,
        *,
        session_repo: SqliteSessionRepo,
        timeline_repo: SqliteTimelineRepo,
        memory_repo: SqliteMemoryRepo,
        character_repo: SqliteCharacterRepo,
        space_repo: SqliteSpaceRepo,
        event_repo: SqliteEventRepo | None = None,
        derived_repo=None,
    ) -> None:
        self._repo = repo
        self._sessions = session_repo
        self._timeline = timeline_repo
        self._memory = memory_repo
        self._characters = character_repo
        self._space = space_repo
        self._events = event_repo
        self._derived = derived_repo

    # ------------------------------------------------------------ 写快照
    async def capture(
        self,
        *,
        session_id: str,
        branch_id: str,
        node_id: str,
        story_time: StoryTime,
        memory_digest: str = "",
        event_ids: list[str] | None = None,
        positions: dict[str, str] | None = None,
        graph_version: str | None = None,
        derived_world_ids: list[str] | None = None,
        hot_tail: list[dict] | None = None,
    ) -> NodeSnapshot:
        states = await self._characters.list_all(session_id, branch_id)
        snap = NodeSnapshot(
            node_id=node_id,
            story_time=story_time,
            memory_digest=(memory_digest or "")[:DIGEST_MAX],
            event_ids=list(event_ids or []),
            character_states=[s.model_dump(mode="json") for s in states],
            area_graph_version=graph_version,
            character_areas=dict(positions or {}),
            derived_world_ids=list(derived_world_ids or []),
            hot_tail=list(hot_tail or [])[-HOT_TAIL_MAX:],
            created_at=_now(),
        )
        await self._repo.save(snap)
        return snap

    async def list_for_session(self, session_id: str, limit: int = 200) -> list[dict]:
        """时间轴上每个节点的快照摘要（给回溯面板用，不需要完整角色状态）。"""
        nodes = await self._timeline.list_nodes(session_id, limit=limit)
        snaps = await self._repo.list_for_nodes([n.node_id for n in nodes])
        by_node = {s.node_id: s for s in snaps}
        out: list[dict] = []
        for node in nodes:
            snap = by_node.get(node.node_id)
            out.append({
                "node_id": node.node_id,
                "story_min": node.story_time.total_minutes,
                "story_label": node.story_time.label(),
                "action_type": node.action_type,
                "status": node.status,
                "has_snapshot": snap is not None,
                "character_count": len(snap.character_states) if snap else 0,
                "created_at": snap.created_at if snap else "",
            })
        return out

    async def get(self, node_id: str) -> NodeSnapshot:
        snap = await self._repo.get(node_id)
        if snap is None:
            raise NotFoundError(E_NODE_NOT_FOUND, "该节点没有快照")
        return snap

    # ------------------------------------------------------------ 分叉
    async def fork(self, node_id: str, *, title: str | None = None) -> dict:
        node = await self._timeline.get_node(node_id)
        if node is None:
            raise NotFoundError(E_NODE_NOT_FOUND, "节点不存在")
        src = await self._sessions.get(node.session_id)
        if src is None:
            raise NotFoundError("E_SESSION_NOT_FOUND", "源会话不存在")

        branch = node.branch_id or "main"
        nodes = await self._timeline.list_nodes(node.session_id, branch, limit=1000)
        prefix = _prefix_until(nodes, node_id)
        if not prefix:
            raise NotFoundError(E_NODE_NOT_FOUND, "节点不在会话时间轴上")

        new_sid = f"sess_{uuid.uuid4().hex[:12]}"
        new_title = (title or f"{src['title']}（分支）")[:60]
        await self._sessions.create(
            new_sid, new_title, src.get("world_id"), src.get("protagonist_id")
        )

        # 1) 节点：重新生成 id，父指针按映射改写；新会话的 branch_root 是复制链的起点
        id_map = {n.node_id: f"node_{uuid.uuid4().hex[:12]}" for n in prefix}
        root_id = id_map[prefix[0].node_id]

        # 前缀里凡是有快照的节点都要克隆（只克隆目标节点会让中途节点变成「空白点」）
        src_snaps = await self._repo.list_for_nodes([n.node_id for n in prefix])
        snap_ids = {s.node_id for s in src_snaps}

        for n in prefix:
            await self._timeline.insert_node(TimelineNode(
                node_id=id_map[n.node_id],
                session_id=new_sid,
                parent_id=id_map.get(n.parent_id or ""),
                branch_id="main",
                branch_root=root_id,
                story_time=n.story_time,
                action_type=n.action_type,
                duration_min=n.duration_min,
                location=n.location,
                # 快照按 node_id 主键挂在节点上，先写好引用再克隆实体
                snapshot_ref=id_map[n.node_id] if n.node_id in snap_ids else None,
                status="active",
            ))

        # 2) 片段：seq 原样保留（热窗口 + 归档一起搬，否则历史会缺块）
        cutoff = node.story_time.total_minutes
        segs = await self._memory.list_segments(node.session_id, branch, 0, 2000)
        copied = [
            StoredSegment(
                seg_id=f"seg_{uuid.uuid4().hex[:12]}",
                session_id=new_sid,
                branch_id="main",
                node_id=id_map.get(s.node_id or ""),
                seq=s.seq,
                story_min=s.story_min,
                segment=s.segment,
            )
            for s in segs if s.story_min <= cutoff
        ]
        if copied:
            await self._memory.append_hot(copied)

        # 3) 角色状态 + 位置
        states = await self._characters.list_all(node.session_id, branch)
        for st in states:
            await self._characters.upsert(st.model_copy(update={
                "session_id": new_sid, "branch_id": "main",
            }))
        positions = await self._space.get_areas(node.session_id, branch)
        if positions:
            await self._space.restore_areas(new_sid, "main", positions)

        # 4) 事件记忆：只搬目标时刻之前的往事，新会话的「记忆」不能凭空多出未来
        events_copied = 0
        if self._events is not None:
            for evt in await self._events.list_until(node.session_id, branch, cutoff):
                await self._events.upsert(evt.model_copy(update={
                    "event_id": f"evt_{uuid.uuid4().hex[:12]}",
                    "session_id": new_sid,
                    "branch_id": "main",
                }))
                events_copied += 1

        # 4.5) 世界观衍生：只搬目标时刻之前的条目，并换成新会话的新 id
        derived_copied = 0
        derived_map: dict[str, str] = {}
        if self._derived is not None:
            rows = await self._derived.list_until(node.session_id, branch, cutoff)
            for row in rows:
                new_wid = f"wdr_{uuid.uuid4().hex[:12]}"
                await self._derived.save(row.model_copy(update={
                    "wid": new_wid,
                    "session_id": new_sid,
                    "branch_id": "main",
                    "source_node_id": id_map.get(row.source_node_id or "", ""),
                }))
                derived_map[row.wid] = new_wid
                derived_copied += 1

        # 5) 快照：前缀里每个有快照的节点都克隆一份（节点行已插入，外键满足）
        for snap in src_snaps:
            await self._repo.clone(snap.node_id, id_map[snap.node_id])
            if derived_map and snap.derived_world_ids:
                new_snap = await self._repo.get(id_map[snap.node_id])
                if new_snap is not None:
                    await self._repo.save(new_snap.model_copy(update={
                        "derived_world_ids": [
                            derived_map.get(x, x) for x in snap.derived_world_ids
                        ],
                    }))
        # branch_id/state 不在 create() 的入参里，必须显式补上，否则分叉会话没有分支号
        await self._sessions.update(
            new_sid, branch_id="main", state="idle", story_min=cutoff
        )

        return {
            "session_id": new_sid,
            "title": new_title,
            "node_id": id_map[node_id],
            "source_session_id": node.session_id,
            "story_min": cutoff,
            "story_label": node.story_time.label(),
            "nodes_copied": len(prefix),
            "segments_copied": len(copied),
            "characters_copied": len(states),
            "events_copied": events_copied,
            "derived_copied": derived_copied,
        }

    # ------------------------------------------------------------ 回溯
    async def rewind(self, node_id: str, *, mode: str = "replay") -> JumpResult:
        node = await self._timeline.get_node(node_id)
        if node is None:
            raise NotFoundError(E_NODE_NOT_FOUND, "节点不存在")

        if mode == "fork":
            result = await self.fork(node_id)
            return JumpResult(
                mode="fork",
                node_id=result["node_id"],
                branch_id="main",
                story_time=node.story_time,
            )

        if mode == "view":
            # 只读：不写任何东西，前端据此把时间轴切到「查看历史」模式
            return JumpResult(mode="view", node_id=node_id,
                              branch_id=node.branch_id, story_time=node.story_time)

        nodes = await self._timeline.list_nodes(node.session_id, node.branch_id, limit=1000)
        cutoff = node.story_time.total_minutes
        later = [n.node_id for n in nodes
                 if n.story_time.total_minutes > cutoff and n.status == "active"]
        deprecated = await self._timeline.set_status(later, "deprecated")
        await self._sessions.update(node.session_id, story_min=cutoff)
        if self._derived is not None:
            await self._derived.reject_after(node.session_id, node.branch_id, cutoff)
        return JumpResult(mode="replay", node_id=node_id, branch_id=node.branch_id,
                          story_time=node.story_time, deprecated_count=deprecated)


def _prefix_until(nodes: list[TimelineNode], node_id: str) -> list[TimelineNode]:
    """取目标节点及其祖先链（同分支、按时间序）。找不到时返回空。"""
    for i, n in enumerate(nodes):
        if n.node_id == node_id:
            return nodes[: i + 1]
    return []


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
