"""世界观服务：MD 文件 → 条目 → 三层加载（backend-doc/03 的最小可用实现）。

scope（本期）：
- front matter（`---` 包裹的 key: value）→ 文件级元信息
- `## 标题` 切块 → `WorldEntry`
- 常驻核心 = importance >= CORE_IMPORTANCE 的条目摘要
- 检索层 = 关键词命中 tags/title/summary/body，按 (命中数, importance) 排序

不做（二期）：向量检索、缺口衍生、人工固化回写。
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.exceptions import E_BAD_REQUEST, AppError
from src.core.schemas.world import WorldEntry
from src.core.settings import settings
from src.utils.world_paths import check_world_id

FRONT_MATTER_RE = re.compile(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", re.S)
BLOCK_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.M)
CORE_IMPORTANCE = 4
CORE_MAX_CHARS = 600
SEARCH_MAX_CHARS = 1200
_MD_NAME_RE = re.compile(r'^[^\\/:*?"<>|\r\n]{1,80}\.md$', re.I)
STARTER_MD_NAME = "01-世界基调.md"

DEMO_CORE = (
    "低魔法世界，边境小镇；魔力稀薄，剑与弩仍是主要武力；"
    "教会垄断文字，酒馆是消息集散地；凡人不知晓亡灵术的存在。"
)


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
    def __init__(self, worlds_dir: Path | str | None = None) -> None:
        self._worlds_dir = Path(worlds_dir) if worlds_dir else settings.worlds_dir
        self._cache: dict[str, tuple[float, list[WorldEntry]]] = {}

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
        return {
            "world_id": path.name,
            "name": str(meta.get("world") or meta.get("name") or path.name),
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
    def create_world(self, world_id: str, name: str = "") -> dict:
        wid = check_world_id(world_id)
        path = self._world_path(wid)
        if path.exists():
            raise AppError(E_BAD_REQUEST, f"世界已存在：{wid}")
        (path / "cards").mkdir(parents=True, exist_ok=True)
        title = (name or wid).strip()[:60]
        starter = (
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
        (path / STARTER_MD_NAME).write_text(starter, encoding="utf-8")
        self._cache.pop(str(path), None)
        row = self._describe_world(path)
        assert row is not None
        return row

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
        target.write_text(raw, encoding="utf-8")
        self._cache.pop(str(path), None)
        entries = parse_markdown(raw, name)
        return {"world_id": wid, "file": name, "entry_count": len(entries)}

    # ---- 三层加载 ----
    async def load_core(self, world_id: str | None) -> str:
        entries = self._load(world_id)
        if not entries:
            return DEMO_CORE
        core = [e for e in entries if e.importance >= CORE_IMPORTANCE]
        if not core:
            core = sorted(entries, key=lambda e: -e.importance)[:3]
        lines: list[str] = []
        used = 0
        for e in core:
            line = f"- {e.title}：{e.summary}"
            if used + len(line) > CORE_MAX_CHARS:
                break
            lines.append(line)
            used += len(line)
        return "\n".join(lines) if lines else DEMO_CORE

    async def search(self, world_id: str | None, query: str, limit: int = 5) -> list[dict]:
        entries = self._load(world_id)
        grams = _keywords(query)
        if not entries or not grams:
            return []
        scored: list[tuple[int, int, WorldEntry]] = []
        for e in entries:
            hay = " ".join([e.title, " ".join(e.tags), e.summary, e.body]).lower()
            hits = sum(1 for g in grams if g in hay)
            if hits:
                scored.append((hits, e.importance, e))
        scored.sort(key=lambda t: (-t[0], -t[1], t[2].entry_id))
        out: list[dict] = []
        used = 0
        for hits, _imp, e in scored[:limit]:
            excerpt = e.body[:400]
            if used + len(excerpt) > SEARCH_MAX_CHARS:
                break
            used += len(excerpt)
            out.append({
                "entry_id": e.entry_id, "file": e.file, "title": e.title,
                "tags": e.tags, "importance": e.importance, "summary": e.summary,
                "body": excerpt, "relevance": round(hits / max(1, len(grams)), 2),
            })
        return out
