"""世界观服务：MD 文件 → 条目 → 三层加载（backend-doc/03 的最小可用实现）。

scope（本期）：
- front matter（`---` 包裹的 key: value）→ 文件级元信息
- `## 标题` 切块 → `WorldEntry`
- 常驻核心 = importance >= CORE_IMPORTANCE 的条目摘要
- 检索层 = 关键词命中 tags/title/summary/body，按 (命中数, importance) 排序
- 衍生层 = 剧情里推断出的新设定存 `world_derived`（待人工确认；确认后进核心与检索）

不做（二期）：向量检索、衍生条目自动回写 md（现在是人工确认后在检索层生效）。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.exceptions import (
    E_BAD_REQUEST,
    E_DERIVED_NOT_FOUND,
    AppError,
    NotFoundError,
)
from src.core.schemas.world import WorldDerived, WorldEntry
from src.core.settings import settings
from src.utils.world_paths import check_world_id

FRONT_MATTER_RE = re.compile(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", re.S)
BLOCK_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.M)
CORE_IMPORTANCE = 4
CORE_MAX_CHARS = 600
SEARCH_MAX_CHARS = 1200
_MD_NAME_RE = re.compile(r'^[^\\/:*?"<>|\r\n]{1,80}\.md$', re.I)
STARTER_MD_NAME = "01-世界基调.md"
WORLD_CONFIG_NAME = "world.json"
DERIVED_MD_NAME = "99-衍生设定.md"

# 世界没有任何设定时给模型的中性兜底：只说「没有设定」，不替用户决定世界长什么样。
# 题材、地点、默认场景都由世界自己的 md / world.json 提供，框架不内置某个游戏。
DEMO_CORE = (
    "（这个世界还没有填写设定文件。请只依据当前场景、在场角色与已经发生的剧情来描写，"
    "不要引入场景里没有出现过的势力、物品或人物。）"
)
FALLBACK_CORE = DEMO_CORE


def _parse_scalar(raw: str) -> Any:
    text = raw.strip().strip('"').strip("'")
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [p.strip().strip('"').strip("'") for p in inner.split(",") if p.strip()]
    return text


def parse_front_matter(raw: str) -> tuple[dict[str, Any], str]:
    m = FRONT_MATTER_RE.match(raw)
    if not m:
        return {}, raw
    meta: dict[str, Any] = {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = _parse_scalar(value)
    return meta, raw[m.end():]


def parse_markdown(raw: str, file_name: str) -> list[WorldEntry]:
    meta, body = parse_front_matter(raw)
    file_tags = meta.get("tags") or []
    if isinstance(file_tags, str):
        file_tags = [file_tags]
    importance = int(meta.get("importance", 3))
    location = meta.get("location") or None
    faction = meta.get("faction") or None

    # 首个 `## ` 之前的内容作为「前言块」
    matches = list(BLOCK_RE.finditer(body))
    entries: list[WorldEntry] = []
    preamble = body[: matches[0].start()].strip() if matches else body.strip()
    if preamble:
        entries.append(WorldEntry(
            entry_id=f"{file_name}#0", file=file_name, title=str(meta.get("title") or file_name),
            tags=file_tags, location=location, faction=faction, importance=importance,
            summary=_summarize(preamble), body=preamble,
        ))
    for idx, m in enumerate(matches, start=1):
        start = m.end()
        end = matches[idx].start() if idx < len(matches) else len(body)
        block_body = body[start:end].strip()
        if not block_body:
            continue
        entries.append(WorldEntry(
            entry_id=f"{file_name}#{idx}", file=file_name, title=m.group(1).strip(),
            tags=file_tags, location=location, faction=faction, importance=importance,
            summary=_summarize(block_body), body=block_body,
        ))
    return entries


def _summarize(text: str, limit: int = 80) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat[:limit]


def safe_md_name(filename: str) -> str:
    """世界观导入：只取 basename，必须 .md，字符集白名单。"""
    name = (filename or "").strip().replace("\\", "/").split("/")[-1].strip()
    if not _MD_NAME_RE.match(name):
        raise AppError(E_BAD_REQUEST, "只能导入 .md 文件，且文件名不能含路径或特殊字符")
    return name


def _keywords(query: str) -> list[str]:
    q = (query or "").strip().lower()
    if not q:
        return []
    words = [w for w in re.split(r"[\s,，。！？、；:：\-\/\|]+", q) if w]
    grams: list[str] = []
    for w in words:
        if len(w) <= 2:
            grams.append(w)
        else:
            grams.extend(w[i:i + 2] for i in range(len(w) - 1))
    return list(dict.fromkeys(grams))


class WorldService:
    def __init__(self, worlds_dir: Path | str | None = None, derived_repo=None,
                 sik_repo=None, session_repo=None) -> None:
        self._worlds_dir = Path(worlds_dir) if worlds_dir else settings.worlds_dir
        self._derived = derived_repo
        self._sik = sik_repo
        self._sessions = session_repo
        self._cache: dict[str, tuple[float, list[WorldEntry]]] = {}
        self._config_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    # ---- 世界配置（world.json）：换游戏时改这里 ----
    def world_config(self, world_id: str | None) -> dict[str, Any]:
        """读 `data/worlds/<world_id>/world.json`（缺省/坏 JSON 都当 {}）。

        字段（都可选）：
        - name         世界显示名（优先于 md front matter 的 world/name）
        - default_scene 玩家不传 scene 时用的默认场景（换游戏只改这里）
        - style        世界体裁/基调一句话（会拼进每个 prompt 的「世界基调」前面）
        - demo_cards   `demo:true` 快速开局时自动挂上的卡 id 列表
        """
        path = self._world_path(world_id)
        cfg_path = path / WORLD_CONFIG_NAME
        if not cfg_path.is_file():
            return {}
        try:
            mtime = cfg_path.stat().st_mtime
        except OSError:
            return {}
        cached = self._config_cache.get(str(path))
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self._config_cache[str(path)] = (mtime, data)
        return data

    def default_scene(self, world_id: str | None) -> str:
        raw = self.world_config(world_id).get("default_scene")
        return raw.strip()[:120] if isinstance(raw, str) else ""

    def style(self, world_id: str | None) -> str:
        raw = self.world_config(world_id).get("style")
        return raw.strip()[:60] if isinstance(raw, str) else ""

    def demo_cards(self, world_id: str | None) -> list[str]:
        raw = self.world_config(world_id).get("demo_cards")
        if not isinstance(raw, list):
            return []
        return [item.strip() for item in raw if isinstance(item, str) and item.strip()][:12]

    # ---- 加载 ----
    def _world_path(self, world_id: str | None) -> Path:
        wid = (world_id or "default").strip() or "default"
        return self._worlds_dir / wid

    def _load(self, world_id: str | None) -> list[WorldEntry]:
        path = self._world_path(world_id)
        if not path.is_dir():
            return []
        mtime = max((p.stat().st_mtime for p in path.glob("*.md")), default=0.0)
        cached = self._cache.get(str(path))
        if cached and cached[0] == mtime:
            return cached[1]
        entries: list[WorldEntry] = []
        for md in sorted(path.glob("*.md")):
            raw = md.read_text(encoding="utf-8")
            entries.extend(parse_markdown(raw, md.name))
        self._cache[str(path)] = (mtime, entries)
        return entries

    def list_entries(self, world_id: str | None) -> list[WorldEntry]:
        return self._load(world_id)

    def card_count(self, world_id: str | None) -> int:
        """该世界卡片目录里的 .sik 数量（data/worlds/<world>/cards/）。"""
        path = self._world_path(world_id) / "cards"
        if not path.is_dir():
            return 0
        return len(list(path.glob("*.sik")))

    def _describe_world(self, path: Path) -> dict | None:
        files = sorted(path.glob("*.md"))
        cards = sorted((path / "cards").glob("*.sik")) if (path / "cards").is_dir() else []
        if not files and not cards:
            return None
        entries = self._load(path.name) if files else []
        meta: dict[str, Any] = {}
        if files:
            meta, _ = parse_front_matter(files[0].read_text(encoding="utf-8"))
        stamps = [p.stat().st_mtime for p in [*files, *cards]] or [path.stat().st_mtime]
        cfg = self.world_config(path.name)
        cfg_name = cfg.get("name") if isinstance(cfg.get("name"), str) else ""
        return {
            "world_id": path.name,
            "name": str(cfg_name.strip() or meta.get("world") or meta.get("name") or path.name),
            "default_scene": self.default_scene(path.name),
            "style": self.style(path.name),
            "file_count": len(files),
            "entry_count": len(entries),
            "core_count": sum(1 for e in entries if e.importance >= CORE_IMPORTANCE),
            "card_count": len(cards),
            "updated_at": datetime.fromtimestamp(max(stamps)).isoformat(timespec="seconds"),
        }

    def list_worlds(self) -> list[dict]:
        """扫描 worlds 目录，列出可用世界书（供前端新建会话下拉选择）。

        世界目录可以是「只有 md」或「只有 cards/」或两者都有；
        卡库按世界分文件夹后，只建了卡片目录的世界也算一个世界。
        """
        out: list[dict] = []
        if not self._worlds_dir.is_dir():
            return out
        for path in sorted(self._worlds_dir.iterdir()):
            if not path.is_dir():
                continue
            row = self._describe_world(path)
            if row:
                out.append(row)
        return out

    # ---- 写：新建世界 / 导入 md ----
    def create_world(self, world_id: str, name: str = "",
                     default_scene: str = "", style: str = "",
                     starter: bool = True) -> dict:
        wid = check_world_id(world_id)
        path = self._world_path(wid)
        if path.exists():
            raise AppError(E_BAD_REQUEST, f"世界已存在：{wid}")
        (path / "cards").mkdir(parents=True, exist_ok=True)
        title = (name or wid).strip()[:60]
        if starter:
            template = (
                "---\n"
                f"title: {title}\n"
                f"world: {title}\n"
                "importance: 5\n"
                "tags: [世界, 设定]\n"
                "---\n"
                f"# {title}\n\n"
                "## 世界基调\n"
                "（写下这个世界的基本规则：魔力、势力、地理、货币、时间……）\n\n"
                "## 主要地点\n"
                "（写下地点的名字与氛围；`##` 标题会被切成一则世界书条目。）\n"
            )
            (path / STARTER_MD_NAME).write_text(template, encoding="utf-8", newline="\n")
        # 世界配置：换游戏 / 换场景只改这个文件（或走 POST /api/worlds）
        config = {
            "name": title,
            "default_scene": (default_scene or "").strip()[:120],
            "style": (style or "").strip()[:60],
            "demo_cards": [],
        }
        (path / WORLD_CONFIG_NAME).write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n",
        )
        self._cache.pop(str(path), None)
        self._config_cache.pop(str(path), None)
        row = self._describe_world(path)
        return row or {
            "world_id": wid, "name": title,
            "default_scene": config["default_scene"], "style": config["style"],
            "file_count": 0, "entry_count": 0, "core_count": 0, "card_count": 0,
            "updated_at": "",
        }

    def update_world_config(self, world_id: str, *,
                            name: str | None = None,
                            default_scene: str | None = None,
                            style: str | None = None,
                            demo_cards: list[str] | None = None) -> dict:
        """改世界的 world.json（换游戏时改这里）：name / default_scene / style / demo_cards。"""
        wid = check_world_id(world_id)
        path = self._world_path(wid)
        if not path.is_dir():
            raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
        config = dict(self.world_config(wid))
        if name is not None:
            config["name"] = name.strip()[:60]
        if default_scene is not None:
            config["default_scene"] = default_scene.strip()[:120]
        if style is not None:
            config["style"] = style.strip()[:60]
        if demo_cards is not None:
            cleaned: list[str] = []
            for cid in demo_cards:
                text = str(cid).strip()
                if text and text not in cleaned:
                    cleaned.append(text)
            config["demo_cards"] = cleaned[:12]
        (path / WORLD_CONFIG_NAME).write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n",
        )
        self._config_cache.pop(str(path), None)
        row = self._describe_world(path)
        return row or {"world_id": wid, **config}

    def import_markdown(self, world_id: str, filename: str,
                        raw: str, *, overwrite: bool = False) -> dict:
        wid = check_world_id(world_id)
        name = safe_md_name(filename)
        path = self._world_path(wid)
        path.mkdir(parents=True, exist_ok=True)
        target = path / name
        if target.exists() and not overwrite:
            raise AppError(E_BAD_REQUEST,
                           f"同名条目文件已存在：{name}（勾选覆盖后可重新导入）")
        target.write_text(raw, encoding="utf-8", newline="\n")
        self._cache.pop(str(path), None)
        entries = parse_markdown(raw, name)
        return {"world_id": wid, "file": name, "entry_count": len(entries)}

    # ---- 导出 / 删除整个世界 ----
    async def export_world(self, world_id: str) -> tuple[bytes, str]:
        """把整个世界打成 zip：world.json + 顶层 *.md + cards/*.sik。

        导出的包可直接交给 `POST /api/import/zip` 重新导入（`world.json` 里带 world_id）。
        """
        wid = check_world_id(world_id)
        path = self._world_path(wid)
        row = self._describe_world(path) if path.is_dir() else None
        if row is None:
            raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            config = dict(self.world_config(wid))
            config["world_id"] = wid
            zf.writestr(
                WORLD_CONFIG_NAME,
                json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            )
            for md in sorted(path.glob("*.md")):
                zf.write(md, md.name)
            cards_dir = path / "cards"
            if cards_dir.is_dir():
                for card in sorted(cards_dir.glob("*.sik")):
                    zf.write(card, f"cards/{card.name}")
        return buf.getvalue(), f"{wid}.zip"

    async def delete_world(self, world_id: str) -> dict[str, Any]:
        """删除世界目录，以及它的角色卡、会话、衍生设定等关联数据。"""
        wid = check_world_id(world_id)
        path = self._world_path(wid)
        row = self._describe_world(path) if path.is_dir() else None
        if row is None:
            raise AppError(E_BAD_REQUEST, f"世界不存在：{wid}")
        sessions_deleted = 0
        if self._sessions is not None:
            sessions = await self._sessions.list(limit=500, world_id=wid)
            for session in sessions:
                if await self._sessions.delete(session["session_id"]):
                    sessions_deleted += 1
        cards_deleted = 0
        if self._sik is not None:
            cards_deleted = await self._sik.delete_world(wid)
        derived_deleted = 0
        if self._derived is not None:
            derived_deleted = await self._derived.delete_world(wid)
        shutil.rmtree(path, ignore_errors=False)
        self._cache.pop(str(path), None)
        self._config_cache.pop(str(path), None)
        return {
            "world_id": wid,
            "files_removed": row["file_count"],
            "cards_removed": row["card_count"],
            "cards_deleted": cards_deleted,
            "sessions_deleted": sessions_deleted,
            "derived_deleted": derived_deleted,
        }

    # ---- 衍生层（剧情推断出的新设定，人工确认后生效） ----
    async def _promoted_derived(
        self, world_id: str | None, session_id: str | None,
        branch_id: str = "main", limit: int = 20,
    ) -> list[WorldDerived]:
        if self._derived is None or not session_id:
            return []
        try:
            return await self._derived.list_derived(
                world_id, session_id=session_id, branch_id=branch_id,
                status="promoted", limit=limit,
            )
        except Exception:  # noqa: BLE001 - 衍生层坏了不能拖垮主流程
            return []

    async def list_derived(
        self, world_id: str, *, status: str | None = None,
        source: str | None = None, session_id: str | None = None,
        branch_id: str | None = None, limit: int = 100,
    ) -> list[WorldDerived]:
        if self._derived is None:
            return []
        return await self._derived.list_derived(
            world_id, status=status, source=source,
            session_id=session_id, branch_id=branch_id, limit=limit,
        )

    async def delete_derived(self, world_id: str, wid: str) -> dict[str, Any]:
        """删除一条衍生设定（人工清理）。"""
        if self._derived is None:
            raise AppError(E_BAD_REQUEST, "当前没有接世界观衍生存储")
        row = await self._derived.get(wid)
        if row is None or row.world_id != world_id:
            raise NotFoundError(E_DERIVED_NOT_FOUND, "衍生设定不存在")
        deleted = await self._derived.delete(wid)
        return {"world_id": world_id, "wid": wid, "deleted": bool(deleted)}

    async def write_derived_to_md(self, world_id: str, wid: str) -> dict[str, Any]:
        """把一条衍生设定写进世界书的 md（99-衍生设定.md），写完删除这条衍生记录。

        写回后它变成普通世界书条目：常驻权重按 md 文件 front matter（默认 3），
        导出世界 zip / 存档包、搜索、分叉都会自然带上它。
        """
        if self._derived is None:
            raise AppError(E_BAD_REQUEST, "当前没有接世界观衍生存储")
        wid_check = check_world_id(world_id)
        row = await self._derived.get(wid)
        if row is None or row.world_id != wid_check:
            raise NotFoundError(E_DERIVED_NOT_FOUND, "衍生设定不存在")
        topic = (row.parent_topic or "衍生设定").strip() or "衍生设定"
        summary = (row.summary or "").strip()
        if not summary:
            raise AppError(E_BAD_REQUEST, "衍生设定内容为空，不能写回世界书")
        path = self._world_path(wid_check)
        path.mkdir(parents=True, exist_ok=True)
        target = path / DERIVED_MD_NAME
        existing = target.read_text(encoding="utf-8") if target.exists() else ""
        heading = f"## {topic}"
        n = 1
        while any(line.strip() == heading for line in existing.splitlines()):
            n += 1
            heading = f"## {topic}（{n}）"
        if not existing.strip():
            existing = "---\ntags: [剧情衍生]\n---\n"
        text_out = existing.rstrip("\n") + "\n\n" + heading + "\n\n" + summary + "\n"
        target.write_text(text_out, encoding="utf-8", newline="\n")
        self._cache.pop(str(path), None)
        await self._derived.delete(wid)
        entries = parse_markdown(text_out, DERIVED_MD_NAME)
        return {
            "world_id": wid_check,
            "wid": wid,
            "file": DERIVED_MD_NAME,
            "title": heading[3:].strip(),
            "entry_count": len(entries),
        }

    async def review_derived(self, world_id: str, wid: str, *, action: str) -> WorldDerived:
        """人工确认：adopt → promoted（进核心与检索），reject → rejected，pending → 待审。"""
        if self._derived is None:
            raise AppError(E_BAD_REQUEST, "当前没有接世界观衍生存储")
        row = await self._derived.get(wid)
        if row is None or row.world_id != world_id:
            raise NotFoundError(E_DERIVED_NOT_FOUND, "衍生设定不存在")
        target = {
            "adopt": "promoted", "reject": "rejected", "pending": "pending_review",
        }.get(action)
        if target is None:
            raise AppError(E_BAD_REQUEST, f"未知操作：{action}")
        await self._derived.set_status(wid, target)
        row = await self._derived.get(wid)
        assert row is not None
        return row

    # ---- 三层加载 ----
    async def load_core(
        self, world_id: str | None, *, session_id: str | None = None,
        branch_id: str = "main",
    ) -> str:
        entries = self._load(world_id)
        derived = await self._promoted_derived(world_id, session_id, branch_id)
        if not entries and not derived:
            return DEMO_CORE
        core = [e for e in entries if e.importance >= CORE_IMPORTANCE]
        if entries and not core:
            core = sorted(entries, key=lambda e: -e.importance)[:3]
        lines: list[str] = []
        used = 0
        for e in core:
            line = f"- {e.title}：{e.summary}"
            if used + len(line) > CORE_MAX_CHARS:
                break
            lines.append(line)
            used += len(line)
        for d in derived:
            line = f"- {d.parent_topic or '衍生设定'}（衍生）：{d.summary}"
            if used + len(line) > CORE_MAX_CHARS:
                break
            lines.append(line)
            used += len(line)
        if not lines:
            return DEMO_CORE
        body = "\n".join(lines)
        style = self.style(world_id)
        return f"世界体裁：{style}\n{body}" if style else body

    async def search(
        self, world_id: str | None, query: str, limit: int = 5, *,
        session_id: str | None = None, branch_id: str = "main",
    ) -> list[dict]:
        entries = self._load(world_id)
        derived = await self._promoted_derived(world_id, session_id, branch_id)
        grams = _keywords(query)
        if (not entries and not derived) or not grams:
            return []
        scored: list[tuple[int, int, int, str, WorldEntry | WorldDerived]] = []
        for e in entries:
            hay = " ".join([e.title, " ".join(e.tags), e.summary, e.body]).lower()
            hits = sum(1 for g in grams if g in hay)
            if hits:
                scored.append((hits, e.importance, 0, e.entry_id, e))
        for d in derived:
            hay = " ".join([d.parent_topic, " ".join(d.tags), d.summary]).lower()
            hits = sum(1 for g in grams if g in hay)
            if hits:
                scored.append((hits, d.importance, 1, d.wid, d))
        scored.sort(key=lambda t: (-t[0], -t[1], t[2], t[3]))
        out: list[dict] = []
        used = 0
        for hits, _imp, kind, _key, item in scored[:limit]:
            if kind == 0:
                assert isinstance(item, WorldEntry)
                excerpt = item.body[:400]
                if used + len(excerpt) > SEARCH_MAX_CHARS:
                    break
                used += len(excerpt)
                out.append({
                    "entry_id": item.entry_id, "file": item.file, "title": item.title,
                    "tags": item.tags, "importance": item.importance, "summary": item.summary,
                    "body": excerpt, "relevance": round(hits / max(1, len(grams)), 2),
                })
            else:
                assert isinstance(item, WorldDerived)
                excerpt = item.summary[:400]
                if used + len(excerpt) > SEARCH_MAX_CHARS:
                    break
                used += len(excerpt)
                out.append({
                    "entry_id": item.wid, "file": "", "title": item.parent_topic or "衍生设定",
                    "tags": item.tags, "importance": item.importance, "summary": item.summary,
                    "body": excerpt, "relevance": round(hits / max(1, len(grams)), 2),
                    "derived": True,
                })
        return out
