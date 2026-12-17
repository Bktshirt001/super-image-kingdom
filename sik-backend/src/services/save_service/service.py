"""会话存档包：把一个会话的完整运行态导出成 zip，或从 zip 还原成一个新会话。

包含：session 行、时间轴节点、全部片段（热+归档）、节点快照、角色状态、
角色位置、事件记忆、世界观衍生、空间图、角色卡 .sik，以及世界书 md/world.json。

导入时一律新建会话 id / 节点 id / 片段 id / 事件 id / 衍生 id 并做重映射，
不会覆盖已有会话，也不会和本库里已有的同名主键冲突。
"""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from src.core import db
from src.core.exceptions import (
    E_BAD_JSON,
    E_BAD_REQUEST,
    E_SESSION_NOT_FOUND,
    E_TOO_LARGE,
    AppError,
    NotFoundError,
)
from src.core.settings import settings
from src.services.sik_service.service import SikService
from src.services.world_service.service import WorldService
from src.utils.world_paths import check_world_id

SAVE_FORMAT = "sik-save"
SAVE_VERSION = 1
MAX_IMPORT_BYTES = 64 * 1024 * 1024
MAX_ZIP_ENTRIES = 500
MAX_MEMBER_BYTES = 64 * 1024 * 1024


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:  # noqa: BLE001 - 容忍脏数据
        return default


def _safe_member(name: str) -> bool:
    if not name:
        return False
    if name.startswith(("/", "\\")):
        return False
    if ":" in name:
        return False
    parts = name.replace("\\", "/").split("/")
    return ".." not in parts


def _map_ids(raw: Any, mapping: dict[str, str]) -> str:
    items = _loads(raw, [])
    if not isinstance(items, list):
        return json.dumps([], ensure_ascii=False)
    return json.dumps(
        [mapping.get(str(x), str(x)) for x in items],
        ensure_ascii=False,
    )


class SaveService:
    def __init__(
        self,
        world: WorldService,
        sik: SikService,
        *,
        worlds_dir: Path | str | None = None,
    ) -> None:
        self._world = world
        self._sik = sik
        self._worlds_dir = Path(worlds_dir) if worlds_dir else settings.worlds_dir

    # ------------------------------------------------------------ export

    async def export_session(self, session_id: str) -> tuple[bytes, str]:
        async with db.read_session() as conn:
            srow = await conn.execute(
                text("SELECT * FROM session WHERE session_id = :sid"),
                {"sid": session_id},
            )
            session = srow.mappings().first()
            if session is None:
                raise NotFoundError(E_SESSION_NOT_FOUND, "会话不存在")
            session = dict(session)

            async def fetch(sql: str) -> list[dict[str, Any]]:
                res = await conn.execute(text(sql), {"sid": session_id})
                return [dict(r) for r in res.mappings().all()]

            nodes = await fetch(
                "SELECT * FROM timeline_node WHERE session_id = :sid "
                "ORDER BY story_min ASC, rowid ASC"
            )
            snapshots = await fetch(
                "SELECT s.* FROM node_snapshot s "
                "JOIN timeline_node n ON n.node_id = s.node_id "
                "WHERE n.session_id = :sid ORDER BY n.story_min ASC, n.rowid ASC"
            )
            hot = await fetch(
                "SELECT * FROM hot_segment WHERE session_id = :sid ORDER BY seq ASC"
            )
            archived = await fetch(
                "SELECT * FROM segment_archive WHERE session_id = :sid ORDER BY seq ASC"
            )
            characters = await fetch(
                "SELECT * FROM character_state WHERE session_id = :sid "
                "ORDER BY char_id ASC"
            )
            areas = await fetch(
                "SELECT * FROM character_area WHERE session_id = :sid "
                "ORDER BY char_id ASC"
            )
            events = await fetch(
                "SELECT * FROM event_memory WHERE session_id = :sid "
                "ORDER BY time_mark ASC, event_id ASC"
            )
            derived = await fetch(
                "SELECT * FROM world_derived WHERE session_id = :sid "
                "ORDER BY created_at_min ASC, wid ASC"
            )

            # 空间图是全局表（按 location_id）；把本会话引用到的地点图都带上
            locations = {
                str(n.get("location"))
                for n in nodes
                if n.get("location")
            }
            world_id = str(session.get("world_id") or "")
            if world_id:
                try:
                    default_scene = self._world.default_scene(world_id)
                except Exception:  # noqa: BLE001
                    default_scene = ""
                if default_scene:
                    locations.add(default_scene)
            graphs: list[dict[str, Any]] = []
            if locations:
                gres = await conn.execute(text("SELECT * FROM area_graph"))
                graphs = [
                    dict(r)
                    for r in gres.mappings().all()
                    if str(r["location_id"]) in locations
                ]

            card_rows = await conn.execute(
                text("SELECT card_id, world_id FROM sik_card")
            )
            card_worlds = {
                str(r["card_id"]): str(r["world_id"] or "")
                for r in card_rows.mappings().all()
            }

        segments: list[dict[str, Any]] = [
            {**row, "archived": False} for row in hot
        ] + [{**row, "archived": True} for row in archived]
        segments.sort(key=lambda r: (int(r.get("seq") or 0), str(r.get("seg_id") or "")))

        # 角色卡 .sik 字节
        card_ids: list[str] = []
        for row in characters:
            cid = row.get("card_id")
            if cid and str(cid) not in card_ids:
                card_ids.append(str(cid))
        card_files: dict[str, bytes] = {}
        missing_cards: list[str] = []
        for cid in card_ids:
            cw = card_worlds.get(cid) or world_id
            path = self._worlds_dir / cw / "cards" / f"{cid}.sik"
            if path.is_file():
                card_files[f"cards/{cid}.sik"] = path.read_bytes()
            else:
                missing_cards.append(cid)

        # 世界书 md + world.json
        world_files: dict[str, bytes] = {}
        if world_id:
            wdir = self._worlds_dir / world_id
            if wdir.is_dir():
                for md in sorted(wdir.glob("*.md")):
                    if md.is_file():
                        world_files[f"world/{md.name}"] = md.read_bytes()
                cfg = wdir / "world.json"
                if cfg.is_file():
                    world_files["world/world.json"] = cfg.read_bytes()

        manifest = {
            "format": SAVE_FORMAT,
            "version": SAVE_VERSION,
            "exported_at": _now(),
            "session_id": session_id,
            "title": session.get("title") or "",
            "world_id": world_id,
            "world": {
                "world_id": world_id,
                "config": self._world.world_config(world_id) if world_id else {},
            },
            "counts": {
                "nodes": len(nodes),
                "segments": len(segments),
                "snapshots": len(snapshots),
                "characters": len(characters),
                "character_areas": len(areas),
                "events": len(events),
                "derived": len(derived),
                "area_graphs": len(graphs),
                "cards": len(card_files),
                "world_files": len(world_files),
            },
            "missing_cards": missing_cards,
        }

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("save.json", json.dumps(manifest, ensure_ascii=False))
            zf.writestr(
                "session.json", json.dumps(session, ensure_ascii=False)
            )
            zf.writestr("timeline.json", json.dumps(nodes, ensure_ascii=False))
            zf.writestr("segments.json", json.dumps(segments, ensure_ascii=False))
            zf.writestr("snapshots.json", json.dumps(snapshots, ensure_ascii=False))
            zf.writestr(
                "characters.json", json.dumps(characters, ensure_ascii=False)
            )
            zf.writestr(
                "character_areas.json", json.dumps(areas, ensure_ascii=False)
            )
            zf.writestr("events.json", json.dumps(events, ensure_ascii=False))
            zf.writestr("derived.json", json.dumps(derived, ensure_ascii=False))
            zf.writestr(
                "area_graphs.json", json.dumps(graphs, ensure_ascii=False)
            )
            for name, raw in {**world_files, **card_files}.items():
                zf.writestr(name, raw)

        return buf.getvalue(), f"sik-save-{session_id}.zip"

    # ------------------------------------------------------------ import

    async def import_session(
        self,
        filename: str,
        data: bytes,
        *,
        target_world: str | None = None,
    ) -> dict[str, Any]:
        if not data:
            raise AppError(E_BAD_REQUEST, "空文件")
        if len(data) > MAX_IMPORT_BYTES:
            raise AppError(E_TOO_LARGE, "存档包超过 64MB")
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise AppError(E_BAD_REQUEST, "不是合法的 zip 存档包") from exc

        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise AppError(E_BAD_REQUEST, "存档包文件数过多")
            for info in infos:
                if not _safe_member(info.filename):
                    raise AppError(E_BAD_REQUEST, f"存档包内含不安全的路径：{info.filename}")
                if info.file_size > MAX_MEMBER_BYTES:
                    raise AppError(E_TOO_LARGE, f"存档包内文件过大：{info.filename}")
            names = set(zf.namelist())

            def read_json(name: str, *, required: bool = True, default: Any = None) -> Any:
                if name not in names:
                    if required:
                        raise AppError(E_BAD_REQUEST, f"存档包缺少 {name}")
                    return default
                try:
                    return json.loads(zf.read(name).decode("utf-8"))
                except Exception as exc:  # noqa: BLE001
                    raise AppError(E_BAD_JSON, f"存档包里的 {name} 不是合法 JSON") from exc

            manifest = read_json("save.json")
            if not isinstance(manifest, dict) or manifest.get("format") != SAVE_FORMAT:
                raise AppError(E_BAD_REQUEST, "这不是 SIK 存档包（save.json 格式不符）")
            session = read_json("session.json")
            if not isinstance(session, dict):
                raise AppError(E_BAD_JSON, "session.json 不是对象")

            def read_list(name: str) -> list[dict[str, Any]]:
                items = read_json(name, required=False, default=[])
                if not isinstance(items, list):
                    raise AppError(E_BAD_JSON, f"{name} 不是列表")
                return [x for x in items if isinstance(x, dict)]

            nodes = read_list("timeline.json")
            segments = read_list("segments.json")
            snapshots = read_list("snapshots.json")
            characters = read_list("characters.json")
            areas = read_list("character_areas.json")
            events = read_list("events.json")
            derived = read_list("derived.json")
            graphs = read_list("area_graphs.json")

            # ---- 目标世界 ----
            existing_worlds = {
                w["world_id"] for w in self._world.list_worlds()
            }
            orig_wid = str(session.get("world_id") or "").strip()
            world_created = False
            world_warnings: list[str] = []
            if target_world:
                wid = check_world_id(target_world)
                if wid not in existing_worlds:
                    raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
            elif orig_wid:
                if orig_wid in existing_worlds:
                    wid = orig_wid
                else:
                    wid = check_world_id(orig_wid)
                    world_files = {
                        name: zf.read(name)
                        for name in names
                        if name.startswith("world/")
                    }
                    md_files: list[tuple[str, bytes]] = []
                    config: dict[str, Any] = {}
                    for name, raw in world_files.items():
                        base = name[len("world/"):]
                        if base == "world.json":
                            try:
                                loaded = json.loads(raw.decode("utf-8"))
                                if isinstance(loaded, dict):
                                    config = loaded
                            except Exception:  # noqa: BLE001
                                world_warnings.append("world/world.json 不是合法 JSON，已忽略")
                        elif base.lower().endswith(".md"):
                            md_files.append((base, raw))
                    if not world_files or not (md_files or config):
                        raise AppError(
                            E_BAD_REQUEST,
                            f"世界不存在：{orig_wid}（请先导入对应世界包，或指定 target_world）",
                        )
                    self._world.create_world(
                        wid,
                        name=str(config.get("name") or wid),
                        default_scene=str(config.get("default_scene") or ""),
                        style=str(config.get("style") or ""),
                        starter=False,
                    )
                    for base, raw in md_files:
                        try:
                            text_ = raw.decode("utf-8-sig")
                        except Exception:  # noqa: BLE001
                            world_warnings.append(f"world/{base} 不是 UTF-8 文本，已跳过")
                            continue
                        try:
                            self._world.import_markdown(wid, base, text_, overwrite=False)
                        except AppError as exc:
                            world_warnings.append(f"world/{base}：{exc.message}")
                    try:
                        demo_cards = config.get("demo_cards")
                        self._world.update_world_config(
                            wid,
                            name=str(config.get("name")) if config.get("name") else None,
                            default_scene=(
                                str(config.get("default_scene"))
                                if config.get("default_scene") is not None
                                else None
                            ),
                            style=(
                                str(config.get("style"))
                                if config.get("style") is not None
                                else None
                            ),
                            demo_cards=demo_cards if isinstance(demo_cards, list) else None,
                        )
                    except AppError as exc:
                        world_warnings.append(f"world.json：{exc.message}")
                    world_created = True
            else:
                raise AppError(E_BAD_REQUEST, "存档包缺少 world_id，且没有指定 target_world")

            # ---- 导入角色卡 .sik ----
            cards_imported: list[dict[str, Any]] = []
            card_errors: list[dict[str, str]] = []
            for name in sorted(names):
                if not name.startswith("cards/") or not name.lower().endswith(".sik"):
                    continue
                raw = zf.read(name)
                try:
                    meta = await self._sik.import_bytes(
                        raw,
                        world_id=wid,
                        source="import",
                        origin_ref={"filename": name, "save": filename},
                    )
                    cards_imported.append(
                        {
                            "file": name,
                            "card_id": meta.get("card_id"),
                            "name": meta.get("name"),
                            "duplicate": bool(meta.get("duplicate")),
                            "moved_from": meta.get("moved_from"),
                        }
                    )
                except AppError as exc:
                    card_errors.append(
                        {"file": name, "code": exc.code, "message": exc.message}
                    )
                except Exception as exc:  # noqa: BLE001
                    card_errors.append(
                        {"file": name, "code": "E_BAD_REQUEST", "message": str(exc)}
                    )

        # ---- 重映射 id ----
        new_sid = f"sess_{uuid4().hex[:12]}"
        node_map = {
            str(n.get("node_id")): f"node_{uuid4().hex[:12]}"
            for n in nodes
            if n.get("node_id")
        }
        seg_map = {
            str(s.get("seg_id")): f"seg_{uuid4().hex[:12]}"
            for s in segments
            if s.get("seg_id")
        }
        event_map = {
            str(e.get("event_id")): f"evt_{uuid4().hex[:12]}"
            for e in events
            if e.get("event_id")
        }
        derived_map = {
            str(d.get("wid")): f"wdr_{uuid4().hex[:12]}"
            for d in derived
            if d.get("wid")
        }

        orig_title = str(session.get("title") or "未命名冒险")
        base_title = orig_title if len(orig_title) <= 54 else orig_title[:54]
        title = f"{base_title}（导入）"

        warnings: list[str] = list(world_warnings)
        now = _now()

        async with db.write_session() as conn:
            await conn.execute(
                text(
                    "INSERT INTO session (session_id, title, world_id, protagonist_id, "
                    "story_min, branch_id, cover, state, created_at, updated_at) "
                    "VALUES (:session_id, :title, :world_id, :protagonist_id, "
                    ":story_min, :branch_id, :cover, :state, :created_at, :updated_at)"
                ),
                {
                    "session_id": new_sid,
                    "title": title,
                    "world_id": wid,
                    "protagonist_id": session.get("protagonist_id"),
                    "story_min": int(session.get("story_min") or 0),
                    "branch_id": session.get("branch_id") or "main",
                    "cover": session.get("cover"),
                    "state": "idle",
                    "created_at": session.get("created_at") or now,
                    "updated_at": now,
                },
            )

            for n in sorted(nodes, key=lambda x: int(x.get("story_min") or 0)):
                old_id = str(n.get("node_id"))
                new_id = node_map.get(old_id)
                if not new_id:
                    continue
                old_parent = n.get("parent_id")
                old_root = n.get("branch_root")
                await conn.execute(
                    text(
                        "INSERT INTO timeline_node (node_id, session_id, parent_id, branch_id, "
                        "branch_root, story_min, action_type, duration_min, location, status, created_at) "
                        "VALUES (:node_id, :session_id, :parent_id, :branch_id, :branch_root, "
                        ":story_min, :action_type, :duration_min, :location, :status, :created_at)"
                    ),
                    {
                        "node_id": new_id,
                        "session_id": new_sid,
                        "parent_id": node_map.get(str(old_parent)) if old_parent else None,
                        "branch_id": n.get("branch_id") or "main",
                        "branch_root": (
                            node_map.get(str(old_root), str(old_root))
                            if old_root
                            else None
                        ),
                        "story_min": int(n.get("story_min") or 0),
                        "action_type": n.get("action_type"),
                        "duration_min": n.get("duration_min"),
                        "location": n.get("location"),
                        "status": n.get("status") or "active",
                        "created_at": n.get("created_at") or now,
                    },
                )

            snap_count = 0
            for snap in snapshots:
                old_node = str(snap.get("node_id"))
                new_node = node_map.get(old_node)
                if not new_node:
                    warnings.append(f"快照 {old_node} 找不到对应节点，已跳过")
                    continue
                await conn.execute(
                    text(
                        "INSERT INTO node_snapshot (node_id, story_min, memory_digest, event_ids, "
                        "char_states, char_areas, area_graph_ver, derived_ids, hot_tail, created_at) "
                        "VALUES (:node_id, :story_min, :memory_digest, :event_ids, :char_states, "
                        ":char_areas, :area_graph_ver, :derived_ids, :hot_tail, :created_at)"
                    ),
                    {
                        "node_id": new_node,
                        "story_min": int(snap.get("story_min") or 0),
                        "memory_digest": snap.get("memory_digest"),
                        "event_ids": _map_ids(snap.get("event_ids"), event_map),
                        "char_states": str(snap.get("char_states") or "[]"),
                        "char_areas": str(snap.get("char_areas") or "{}"),
                        "area_graph_ver": snap.get("area_graph_ver"),
                        "derived_ids": _map_ids(snap.get("derived_ids"), derived_map),
                        "hot_tail": str(snap.get("hot_tail") or "[]"),
                        "created_at": snap.get("created_at") or now,
                    },
                )
                snap_count += 1

            seg_count = 0
            for seg in segments:
                old_id = str(seg.get("seg_id"))
                new_id = seg_map.get(old_id)
                if not new_id:
                    continue
                old_node = str(seg.get("node_id") or "")
                node_value = node_map.get(old_node, old_node) if old_node else old_node
                params = {
                    "seg_id": new_id,
                    "session_id": new_sid,
                    "branch_id": seg.get("branch_id") or "main",
                    "node_id": node_value,
                    "seq": int(seg.get("seq") or 0),
                    "story_min": int(seg.get("story_min") or 0),
                    "type": str(seg.get("type") or "narrative"),
                    "payload": str(seg.get("payload") or "{}"),
                    "created_at": seg.get("created_at") or now,
                }
                if seg.get("archived"):
                    await conn.execute(
                        text(
                            "INSERT INTO segment_archive (seg_id, session_id, branch_id, node_id, "
                            "seq, story_min, type, payload, created_at) VALUES (:seg_id, :session_id, "
                            ":branch_id, :node_id, :seq, :story_min, :type, :payload, :created_at)"
                        ),
                        params,
                    )
                else:
                    await conn.execute(
                        text(
                            "INSERT INTO hot_segment (seg_id, session_id, branch_id, node_id, seq, "
                            "story_min, type, payload, created_at) VALUES (:seg_id, :session_id, "
                            ":branch_id, :node_id, :seq, :story_min, :type, :payload, :created_at)"
                        ),
                        params,
                    )
                seg_count += 1

            for ev in events:
                old_id = str(ev.get("event_id"))
                new_id = event_map.get(old_id)
                if not new_id:
                    continue
                await conn.execute(
                    text(
                        "INSERT INTO event_memory (event_id, session_id, branch_id, time_mark, "
                        "participants, summary, importance, tags, memory_level, last_triggered_min, "
                        "trigger_count, status) VALUES (:event_id, :session_id, :branch_id, :time_mark, "
                        ":participants, :summary, :importance, :tags, :memory_level, :last_triggered_min, "
                        ":trigger_count, :status)"
                    ),
                    {
                        "event_id": new_id,
                        "session_id": new_sid,
                        "branch_id": ev.get("branch_id") or "main",
                        "time_mark": int(ev.get("time_mark") or 0),
                        "participants": str(ev.get("participants") or "[]"),
                        "summary": str(ev.get("summary") or ""),
                        "importance": int(ev.get("importance") or 3),
                        "tags": str(ev.get("tags") or "[]"),
                        "memory_level": ev.get("memory_level") or "L2",
                        "last_triggered_min": ev.get("last_triggered_min"),
                        "trigger_count": int(ev.get("trigger_count") or 0),
                        "status": ev.get("status") or "active",
                    },
                )

            for d in derived:
                old_id = str(d.get("wid"))
                new_id = derived_map.get(old_id)
                if not new_id:
                    continue
                old_src = str(d.get("source_node_id") or "")
                await conn.execute(
                    text(
                        "INSERT INTO world_derived (wid, world_id, session_id, branch_id, source_node_id, "
                        "parent_topic, summary, confidence, source, importance, tags, conflict_check, "
                        "status, created_at_min, created_at) VALUES (:wid, :world_id, :session_id, "
                        ":branch_id, :source_node_id, :parent_topic, :summary, :confidence, :source, "
                        ":importance, :tags, :conflict_check, :status, :created_at_min, :created_at)"
                    ),
                    {
                        "wid": new_id,
                        "world_id": wid,
                        "session_id": new_sid,
                        "branch_id": d.get("branch_id") or "main",
                        "source_node_id": node_map.get(old_src, old_src) if old_src else "",
                        "parent_topic": str(d.get("parent_topic") or ""),
                        "summary": str(d.get("summary") or ""),
                        "confidence": d.get("confidence"),
                        "source": d.get("source") or "auto-derived",
                        "importance": int(d.get("importance") or 3),
                        "tags": str(d.get("tags") or "[]"),
                        "conflict_check": d.get("conflict_check") or "none",
                        "status": d.get("status") or "pending_review",
                        "created_at_min": d.get("created_at_min"),
                        "created_at": d.get("created_at") or now,
                    },
                )

            for ch in characters:
                await conn.execute(
                    text(
                        "INSERT INTO character_state (session_id, branch_id, char_id, card_id, name, "
                        "tier, memory_level, area_id, relation_score, appear_count, first_appear_min, "
                        "last_triggered_min, last_speech_min, weight, status, extra) VALUES (:session_id, "
                        ":branch_id, :char_id, :card_id, :name, :tier, :memory_level, :area_id, "
                        ":relation_score, :appear_count, :first_appear_min, :last_triggered_min, "
                        ":last_speech_min, :weight, :status, :extra)"
                    ),
                    {
                        "session_id": new_sid,
                        "branch_id": ch.get("branch_id") or "main",
                        "char_id": str(ch.get("char_id") or ""),
                        "card_id": ch.get("card_id"),
                        "name": str(ch.get("name") or ""),
                        "tier": ch.get("tier") or "supporting",
                        "memory_level": ch.get("memory_level") or "L2",
                        "area_id": ch.get("area_id"),
                        "relation_score": int(ch.get("relation_score") or 0),
                        "appear_count": int(ch.get("appear_count") or 0),
                        "first_appear_min": ch.get("first_appear_min"),
                        "last_triggered_min": ch.get("last_triggered_min"),
                        "last_speech_min": ch.get("last_speech_min"),
                        "weight": int(ch.get("weight") or 3),
                        "status": ch.get("status") or "active",
                        "extra": str(ch.get("extra") or "{}"),
                    },
                )

            for ca in areas:
                await conn.execute(
                    text(
                        "INSERT INTO character_area (session_id, branch_id, char_id, area_id, updated_at) "
                        "VALUES (:session_id, :branch_id, :char_id, :area_id, :updated_at)"
                    ),
                    {
                        "session_id": new_sid,
                        "branch_id": ca.get("branch_id") or "main",
                        "char_id": str(ca.get("char_id") or ""),
                        "area_id": str(ca.get("area_id") or ""),
                        "updated_at": ca.get("updated_at") or now,
                    },
                )

            for g in graphs:
                await conn.execute(
                    text(
                        "INSERT INTO area_graph (location_id, graph_version, areas, adjacency, updated_at) "
                        "VALUES (:location_id, :graph_version, :areas, :adjacency, :updated_at) "
                        "ON CONFLICT(location_id) DO NOTHING"
                    ),
                    {
                        "location_id": str(g.get("location_id") or ""),
                        "graph_version": str(g.get("graph_version") or ""),
                        "areas": str(g.get("areas") or "[]"),
                        "adjacency": str(g.get("adjacency") or "[]"),
                        "updated_at": g.get("updated_at") or now,
                    },
                )

        return {
            "session_id": new_sid,
            "title": title,
            "world_id": wid,
            "world_created": world_created,
            "source_session_id": session.get("session_id"),
            "source_filename": filename,
            "counts": {
                "nodes": len(node_map),
                "segments": seg_count,
                "snapshots": snap_count,
                "characters": len(characters),
                "character_areas": len(areas),
                "events": len(events),
                "derived": len(derived),
                "area_graphs": len(graphs),
            },
            "cards_imported": cards_imported,
            "card_errors": card_errors,
            "warnings": warnings,
        }
