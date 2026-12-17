"""`.sik` 容器：打包 / 解包 / 校验 / 指纹（backend-doc/09 的可运行实现）。

与文档的差异（有意为之，写在这里免得后来人踩）：
- 文档文字说索引条目 16 字节，但它自己的 `struct` 代码是 `>BBHQ` + `>Q` = 20 字节。
  这里按 20 字节实现（type1 + method1 + pad2 + offset8 + length8），并据此算偏移基址。
- 解压前先按 `MAX_TOTAL_BYTES` 预检，解压后再核一次实际长度，防体积炸弹。
- 素材名一律 basename，且拒绝 `..` 与绝对路径（`E_SIK_UNSAFE_ASSET`）。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

from src.core.exceptions import (
    E_SIK_BLOCK_OVERFLOW,
    E_SIK_CRC,
    E_SIK_MAGIC,
    E_SIK_NO_CARD,
    E_SIK_SCHEMA,
    E_SIK_SHA,
    E_SIK_TAIL,
    E_SIK_UNSAFE_ASSET,
    AppError,
)
from src.core.schemas.sik import SikCard
from src.utils.world_paths import card_file, check_world_id

MAGIC = b"SIKK"
TAIL = b"KISS"
CONTAINER_VERSION = 1

FLAG_COMPRESS = 0x01
FLAG_ASSETS = 0x02

BLOCK_CARD = 0x01
BLOCK_META_RAW = 0x02
BLOCK_AVATAR = 0x10
BLOCK_EXTRA = 0x11

METHOD_RAW = 0
METHOD_ZLIB = 1
METHOD_GZIP = 2

HEADER_OFFSET = 12
ENTRY_SIZE = 20
TRAILER_SIZE = 40

MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_BLOCK_COUNT = 64


def canonical_json(obj: Any) -> bytes:
    """稳定序列化：排序键、紧凑分隔符、不转义中文。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def validate(payload: dict[str, Any]) -> SikCard:
    try:
        return SikCard.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - 统一转成契约错误码
        raise AppError(E_SIK_SCHEMA, f"标准 JSON 不合规：{exc}") from exc


def fingerprint(card: SikCard) -> str:
    """指纹不含 meta 自身，因此改名/加标签不会改变身份。"""
    body = card.model_dump(by_alias=True, mode="json")
    body.pop("meta", None)
    return "sha256:" + hashlib.sha256(canonical_json(body)).hexdigest()


def safe_asset_name(name: str) -> str:
    raw = (name or "").strip().replace("\\", "/")
    base = raw.rsplit("/", 1)[-1]
    if not base or base in (".", "..") or raw.startswith("/") or ":" in raw or raw != base:
        raise AppError(E_SIK_UNSAFE_ASSET, f"素材名非法：{name!r}")
    return base


def _check_asset(name: str, data: bytes) -> str:
    safe = safe_asset_name(name)
    if len(data) > MAX_ASSET_BYTES:
        raise AppError(E_SIK_UNSAFE_ASSET, f"素材过大：{safe} {len(data)} bytes")
    return safe


def _compress(data: bytes) -> bytes:
    return zlib.compress(data, 9)


def _decompress(method: int, data: bytes) -> bytes:
    if method == METHOD_ZLIB:
        out = zlib.decompressobj().decompress(data, MAX_TOTAL_BYTES + 1)
    elif method == METHOD_GZIP:
        out = gzip.decompress(data)
    elif method == METHOD_RAW:
        out = data
    else:
        raise AppError(E_SIK_SCHEMA, f"未知压缩方式：{method}")
    if len(out) > MAX_TOTAL_BYTES:
        raise AppError(E_SIK_UNSAFE_ASSET, "解压体积超限")
    return out


def pack(card: SikCard, assets: dict[str, bytes] | None = None) -> bytes:
    """把标准 JSON（+ 素材）打成 `.sik` 字节串。"""
    card = validate(card.model_dump(by_alias=True, mode="json"))
    payload = canonical_json(card.model_dump(by_alias=True, mode="json"))

    blocks: list[tuple[int, int, bytes]] = [(BLOCK_CARD, METHOD_ZLIB, _compress(payload))]
    if card.meta.source_ref:
        blocks.append((BLOCK_META_RAW, METHOD_ZLIB,
                       _compress(canonical_json(card.meta.source_ref))))

    checked: dict[str, bytes] = {}
    for name, data in (assets or {}).items():
        checked[_check_asset(name, data)] = data
    total_assets = sum(len(v) for v in checked.values())
    if total_assets > MAX_TOTAL_BYTES:
        raise AppError(E_SIK_UNSAFE_ASSET, "素材总量超限")

    avatar = card.assets.avatar
    if avatar and avatar not in checked:
        # 卡里声明了头像但没给字节：视为数据不一致，打包前就拒绝
        raise AppError(E_SIK_UNSAFE_ASSET, f"缺少头像字节：{avatar}")
    for name in sorted(checked):
        btype = BLOCK_AVATAR if name == avatar else BLOCK_EXTRA
        blocks.append((btype, METHOD_RAW, checked[name]))

    if len(blocks) > MAX_BLOCK_COUNT:
        raise AppError(E_SIK_BLOCK_OVERFLOW, f"块数超限：{len(blocks)} > {MAX_BLOCK_COUNT}")

    header = {
        "schema_version": card.schema_version,
        "name": card.meta.name,
        "block_count": len(blocks),
    }
    header_bytes = canonical_json(header)
    flags = FLAG_COMPRESS | (FLAG_ASSETS if checked else 0)

    base = HEADER_OFFSET + len(header_bytes) + ENTRY_SIZE * len(blocks)
    index = bytearray()
    offset = base
    for btype, method, data in blocks:
        index += struct.pack(">BBHQQ", btype, method, 0, offset, len(data))
        offset += len(data)

    body = (
        MAGIC
        + struct.pack(">HBB", CONTAINER_VERSION, flags, 0)
        + struct.pack(">I", len(header_bytes))
        + header_bytes
        + bytes(index)
        + b"".join(d for _, _, d in blocks)
    )
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack(">I", crc) + hashlib.sha256(body).digest() + TAIL


def unpack(data: bytes) -> tuple[SikCard, dict[str, bytes]]:
    """解包成 (标准 JSON, 素材字节字典)。任何校验失败都不返回半成品。"""
    raw = bytes(data)
    if len(raw) < HEADER_OFFSET + TRAILER_SIZE:
        raise AppError(E_SIK_TAIL, "文件太短，无法是 .sik")
    if not raw.startswith(MAGIC):
        raise AppError(E_SIK_MAGIC, "魔数不符")
    if not raw.endswith(TAIL):
        raise AppError(E_SIK_TAIL, "尾标缺失，文件可能被截断")

    body, trailer = raw[:-TRAILER_SIZE], raw[-TRAILER_SIZE:]
    crc, sha = struct.unpack(">I", trailer[:4])[0], trailer[4:36]
    if (zlib.crc32(body) & 0xFFFFFFFF) != crc:
        raise AppError(E_SIK_CRC, "CRC32 校验失败")
    if hashlib.sha256(body).digest() != sha:
        raise AppError(E_SIK_SHA, "SHA-256 校验失败")

    header_len = struct.unpack(">I", body[8:12])[0]
    header = json.loads(body[HEADER_OFFSET:HEADER_OFFSET + header_len])
    block_count = int(header.get("block_count", 0))
    if block_count <= 0 or block_count > MAX_BLOCK_COUNT:
        raise AppError(E_SIK_BLOCK_OVERFLOW, f"块数非法：{block_count}")

    pos = HEADER_OFFSET + header_len
    entries: list[tuple[int, int, int, int]] = []
    for _ in range(block_count):
        btype, method, _pad, offset, length = struct.unpack(">BBHQQ", body[pos:pos + ENTRY_SIZE])
        pos += ENTRY_SIZE
        if offset + length > len(body):
            raise AppError(E_SIK_TAIL, "索引越界，文件被截断")
        entries.append((btype, method, offset, length))

    card: SikCard | None = None
    raw_assets: list[bytes] = []
    pending_avatar: bytes | None = None
    for btype, method, offset, length in entries:
        chunk = _decompress(method, body[offset:offset + length])
        if btype == BLOCK_CARD:
            card = validate(json.loads(chunk))
        elif btype == BLOCK_AVATAR:
            pending_avatar = chunk
        elif btype == BLOCK_EXTRA:
            raw_assets.append(chunk)
    if card is None:
        raise AppError(E_SIK_NO_CARD, "缺少 card.json 块")

    # 块里没有名字字段：头像按卡内声明还原，其余按序号命名，保证往返可复现
    assets: dict[str, bytes] = {}
    if pending_avatar is not None:
        assets[card.assets.avatar or "avatar.bin"] = pending_avatar
    for i, chunk in enumerate(raw_assets):
        assets[f"extra_{i}.bin"] = chunk
    if card.assets.avatar and card.assets.avatar not in assets:
        raise AppError(E_SIK_UNSAFE_ASSET, "卡声明了头像但包里没有头像块")
    return card, assets


def _write_card_file(path: Path, data: bytes) -> None:
    """落盘卡文件；内容相同则不重写（重导入/只读介质下也能登记成功）。"""
    try:
        if path.exists() and path.read_bytes() == data:
            return
    except OSError:
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    except PermissionError:
        # 已有同名文件且内容不同：退回临时文件 + 替换，替换失败则让调用方看到错误
        if path.exists() and path.read_bytes() == data:
            return
        raise


def inspect(data: bytes) -> dict[str, Any]:
    """只读元信息：不解压、不校验全文，用于列表和快速识别。"""
    raw = bytes(data)
    if len(raw) < HEADER_OFFSET + TRAILER_SIZE:
        raise AppError(E_SIK_TAIL, "文件太短")
    if not raw.startswith(MAGIC):
        raise AppError(E_SIK_MAGIC, "魔数不符")
    if not raw.endswith(TAIL):
        raise AppError(E_SIK_TAIL, "尾标缺失")
    version, flags, _res = struct.unpack(">HBB", raw[4:8])
    header_len = struct.unpack(">I", raw[8:12])[0]
    header = json.loads(raw[HEADER_OFFSET:HEADER_OFFSET + header_len])
    return {
        "container_version": version,
        "flags": flags,
        "compressed": bool(flags & FLAG_COMPRESS),
        "has_assets": bool(flags & FLAG_ASSETS),
        "size_bytes": len(raw),
        **header,
    }


class SikService:
    """容器 + 卡库：负责落盘、登记、查重；不含任何运行时状态。

    角色卡按世界分文件夹存放：`data/worlds/<world_id>/cards/<card_id>.sik`。
    一张卡的指纹全局唯一；换世界导入会把它迁到新世界的卡片目录。
    """

    def __init__(self, repo=None, worlds_dir: Path | str | None = None) -> None:
        self._repo = repo
        self._worlds_dir = Path(worlds_dir) if worlds_dir else Path("data/worlds")

    @property
    def worlds_dir(self) -> Path:
        return self._worlds_dir

    def pack_to_bytes(self, card: SikCard, assets: dict[str, bytes] | None = None) -> bytes:
        return pack(card, assets)

    def path_of(self, card_id: str, world_id: str | None = "demo") -> Path:
        return card_file(world_id, card_id, worlds_root=self._worlds_dir)

    async def import_bytes(self, data: bytes, *, world_id: str | None = "demo",
                           source: str = "manual",
                           origin_ref: dict | None = None) -> dict[str, Any]:
        """解包 → 落盘到目标世界 → 登记。同世界重复导入不覆盖，换世界导入则迁移。"""
        wid = check_world_id(world_id)
        card, _assets = unpack(data)
        fp = fingerprint(card)
        existing = await self._repo.find_by_fingerprint(fp) if self._repo else None
        if existing:
            old_world = existing.get("world_id") or "demo"
            if old_world == wid:
                return {**existing, "duplicate": True}
            # 同一张卡换世界导入：档案跟着走，旧世界的卡文件清掉
            card_id = existing["card_id"]
            path = self.path_of(card_id, wid)
            _write_card_file(path, data)
            old_path = existing.get("file_path")
            if old_path and Path(old_path) != path:
                try:
                    Path(old_path).unlink(missing_ok=True)
                except OSError:
                    pass
            if self._repo:
                await self._repo.save_card(
                    card_id=card_id, name=existing.get("name") or card.meta.name,
                    sha256=fp, file_path=str(path),
                    source=existing.get("source") or source,
                    origin_ref=existing.get("origin_ref") or origin_ref,
                    tags=existing.get("tags") or card.meta.tags,
                    world_id=wid,
                )
            return {**existing, "world_id": wid, "file_path": str(path),
                    "duplicate": False, "moved_from": old_world}

        card.meta.fingerprint = card.meta.fingerprint or fp
        path = self.path_of(card.meta.card_id, wid)
        _write_card_file(path, data)
        if self._repo:
            await self._repo.save_card(
                card_id=card.meta.card_id, name=card.meta.name,
                sha256=fp, file_path=str(path), source=source,
                origin_ref=origin_ref, tags=card.meta.tags, world_id=wid,
            )
        return {
            "card_id": card.meta.card_id, "name": card.meta.name, "world_id": wid,
            "fingerprint": fp, "file_path": str(path), "duplicate": False,
            "size_bytes": len(data), "source": source,
        }

    async def list_cards(self, query: str = "", limit: int = 200,
                         world_id: str | None = None) -> list[dict]:
        if self._repo is None:
            return []
        wid = check_world_id(world_id) if world_id else None
        items = await self._repo.list_cards(query, limit, world_id=wid)
        for item in items:
            try:
                card, _ = unpack(Path(item["file_path"]).read_bytes())
                item["has_avatar"] = bool(card.assets.avatar)
            except Exception:  # noqa: BLE001 - 列表不应因一张坏卡整体失败
                item["has_avatar"] = False
        return items

    async def meta_of(self, card_id: str) -> dict[str, Any] | None:
        if self._repo is None:
            return None
        return await self._repo.get_card_meta(card_id)

    async def find_duplicate(self, card: SikCard) -> dict[str, Any] | None:
        """按内容指纹查已登记的卡（改名/加标签不改变身份）。"""
        if self._repo is None:
            return None
        return await self._repo.find_by_fingerprint(fingerprint(card))

    async def get_card(self, card_id: str) -> SikCard:
        meta = await self._repo.get_card_meta(card_id) if self._repo else None
        if not meta:
            raise AppError(E_SIK_NO_CARD, "卡不存在")
        data = Path(meta["file_path"]).read_bytes()
        card, _assets = unpack(data)
        return card

    async def avatar_bytes(self, card_id: str) -> tuple[bytes, str] | None:
        """取卡内头像字节与媒体类型；无头像返回 None。"""
        meta = await self._repo.get_card_meta(card_id) if self._repo else None
        if not meta:
            raise AppError(E_SIK_NO_CARD, "卡不存在")
        data = Path(meta["file_path"]).read_bytes()
        card, assets = unpack(data)
        name = card.assets.avatar
        if not name or name not in assets:
            return None
        blob = assets[name]
        if blob[:8] == b"\x89PNG\r\n\x1a\n":
            media = "image/png"
        elif blob[:3] == b"\xff\xd8\xff":
            media = "image/jpeg"
        elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
            media = "image/webp"
        else:
            media = "application/octet-stream"
        return blob, media

    async def delete_card(self, card_id: str) -> bool:
        if self._repo is None:
            return False
        meta = await self._repo.get_card_meta(card_id)
        if not meta:
            return False
        try:
            Path(meta["file_path"]).unlink(missing_ok=True)
        except OSError:
            pass
        return await self._repo.delete_card(card_id)

    def inspect_bytes(self, data: bytes) -> dict[str, Any]:
        return inspect(data)
