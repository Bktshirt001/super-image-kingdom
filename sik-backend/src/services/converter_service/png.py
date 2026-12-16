"""PNG 文本块读取：从 tEXt / zTXt / iTXt 里取 `chara` / `ccv3` 酒馆卡数据。

只解析 chunk 头与文本块，不解码像素，因此不依赖 Pillow 等第三方库。
`ccv3`（V3 卡）优先于 `chara`（V2 卡），与 SillyTavern 的读取顺序一致。
"""

from __future__ import annotations

import base64
import binascii
import json
import struct
import zlib
from typing import Any

from src.core.exceptions import E_BAD_BASE64, E_BAD_JSON, E_NO_CHARA, AppError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CARD_KEYWORDS = ("ccv3", "chara")
MAX_TEXT_BYTES = 2 * 1024 * 1024


def is_png(data: bytes) -> bool:
    return bytes(data[: len(PNG_SIGNATURE)]) == PNG_SIGNATURE


def _key_of(raw: bytes) -> str:
    return raw.decode("latin-1").strip().lower()


def _store(chunks: dict[str, str], keyword: bytes, text: str) -> None:
    key = _key_of(keyword)
    if key in CARD_KEYWORDS and key not in chunks:
        chunks[key] = text


def _inflate(data: bytes) -> bytes | None:
    try:
        out = zlib.decompressobj().decompress(data, MAX_TEXT_BYTES + 1)
    except zlib.error:
        return None
    return out if len(out) <= MAX_TEXT_BYTES else None


def _parse_text(payload: bytes, chunks: dict[str, str]) -> None:
    keyword, sep, text = payload.partition(b"\x00")
    if sep:
        _store(chunks, keyword, text.decode("latin-1"))


def _parse_ztxt(payload: bytes, chunks: dict[str, str]) -> None:
    keyword, sep, rest = payload.partition(b"\x00")
    if not sep or len(rest) < 2 or rest[0] != 0:
        return
    raw = _inflate(rest[1:])
    if raw is not None:
        _store(chunks, keyword, raw.decode("latin-1"))


def _parse_itxt(payload: bytes, chunks: dict[str, str]) -> None:
    keyword, sep, rest = payload.partition(b"\x00")
    if not sep or len(rest) < 2:
        return
    comp_flag, comp_method = rest[0], rest[1]
    rest = rest[2:]
    _lang, sep, rest = rest.partition(b"\x00")
    if not sep:
        return
    _trans, sep, rest = rest.partition(b"\x00")
    if not sep:
        return
    if comp_flag == 1:
        if comp_method != 0:
            return
        raw = _inflate(rest)
        if raw is None:
            return
    else:
        raw = rest
    _store(chunks, keyword, raw.decode("utf-8", errors="replace"))


def read_card_text_chunks(data: bytes) -> dict[str, str]:
    """读取 PNG 文本块，只保留 chara / ccv3 两个关键字。"""
    raw = bytes(data)
    if not is_png(raw):
        raise AppError(E_BAD_JSON, "不是合法的 PNG 文件")
    chunks: dict[str, str] = {}
    pos = len(PNG_SIGNATURE)
    total = len(raw)
    while pos + 8 <= total:
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        ctype = raw[pos + 4:pos + 8]
        start = pos + 8
        end = start + length
        if end + 4 > total:
            break
        payload = raw[start:end]
        pos = end + 4
        if ctype == b"IEND":
            break
        if ctype == b"tEXt":
            _parse_text(payload, chunks)
        elif ctype == b"zTXt":
            _parse_ztxt(payload, chunks)
        elif ctype == b"iTXt":
            _parse_itxt(payload, chunks)
    return chunks


def decode_card_payload(text: str) -> dict[str, Any]:
    try:
        raw = base64.b64decode(text.strip(), validate=False)
    except (binascii.Error, ValueError) as exc:
        raise AppError(E_BAD_BASE64, "酒馆卡的角色数据不是合法 Base64") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppError(E_BAD_JSON, "酒馆卡的角色数据不是合法 JSON") from exc
    if not isinstance(data, dict):
        raise AppError(E_BAD_JSON, "酒馆卡的角色数据不是 JSON 对象")
    return data


def extract_png_card(data: bytes) -> tuple[str, dict[str, Any]]:
    """返回 (keyword, card_dict)，ccv3 优先于 chara。"""
    chunks = read_card_text_chunks(data)
    for keyword in CARD_KEYWORDS:
        text = (chunks.get(keyword) or "").strip()
        if text:
            return keyword, decode_card_payload(text)
    raise AppError(E_NO_CHARA, "这张 PNG 里没有角色卡数据，可能只是普通插画")
