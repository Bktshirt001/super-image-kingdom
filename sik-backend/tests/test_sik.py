"""`.sik` 容器格式单测：打包/解包/指纹/篡改检测/素材路径安全。"""

from __future__ import annotations

import hashlib
import json
import struct

import pytest

from src.core.exceptions import AppError
from src.core.schemas.sik import SikAssets, SikCard, SikLore, SikMeta, SikProfile
from src.services.sik_service.service import (
    MAGIC,
    TAIL,
    canonical_json,
    fingerprint,
    pack,
    safe_asset_name,
    unpack,
)


def _card(card_id: str = "card_test", avatar: str | None = None) -> SikCard:
    return SikCard(
        meta=SikMeta(card_id=card_id, name="测试角色", tags=["测试"], source="manual"),
        profile=SikProfile(identity="酒馆里的陌生人", personality="谨慎", speech_style="低声"),
        lore=[SikLore(title="秘密", keys=["秘密", "往事"], content="他从不提过去。")],
        assets=SikAssets(avatar=avatar),
    )


def test_pack_unpack_roundtrip_with_avatar() -> None:
    card = _card(avatar="avatar.png")
    blob = pack(card, assets={"avatar.png": b"\x89PNG-fake"})
    assert blob[:4] == MAGIC
    assert blob[-4:] == TAIL

    got, assets = unpack(blob)
    assert got.meta.card_id == card.meta.card_id
    assert got.meta.name == card.meta.name
    assert got.profile.identity == card.profile.identity
    assert got.lore[0].keys == ["秘密", "往事"]
    assert assets["avatar.png"] == b"\x89PNG-fake"


def test_extra_assets_get_deterministic_names() -> None:
    blob = pack(_card(), assets={"notes.txt": b"hello"})
    got, assets = unpack(blob)
    assert assets == {"extra_0.bin": b"hello"}  # 块里不带名字，按序号还原


def test_missing_avatar_bytes_rejected_at_pack() -> None:
    with pytest.raises(AppError) as exc:
        pack(_card(avatar="avatar.png"))
    assert exc.value.code == "E_SIK_UNSAFE_ASSET"


def test_fingerprint_excludes_meta() -> None:
    a = _card()
    b = _card()
    b.meta.name = "改了名字"
    b.meta.tags = ["别的"]
    assert fingerprint(a) == fingerprint(b)

    body = a.model_dump(by_alias=True, mode="json")
    body.pop("meta", None)
    assert fingerprint(a) == "sha256:" + hashlib.sha256(canonical_json(body)).hexdigest()


def test_tampered_payload_hits_crc_or_sha() -> None:
    blob = bytearray(pack(_card()))
    mid = len(blob) // 2
    blob[mid] ^= 0xFF
    with pytest.raises(AppError) as exc:
        unpack(bytes(blob))
    assert exc.value.code in ("E_SIK_CRC", "E_SIK_SHA", "E_SIK_SCHEMA", "E_SIK_TAIL")


def test_truncated_file_reports_tail() -> None:
    blob = pack(_card())
    with pytest.raises(AppError) as exc:
        unpack(blob[:-8])
    assert exc.value.code == "E_SIK_TAIL"


def test_bad_magic_rejected() -> None:
    blob = bytearray(pack(_card()))
    blob[0:4] = b"XXXX"
    with pytest.raises(AppError) as exc:
        unpack(bytes(blob))
    assert exc.value.code == "E_SIK_MAGIC"


def test_unsafe_asset_name_rejected() -> None:
    for name in ("../evil.png", "..\\evil.png", "C:\\win.png", "/etc/passwd", "a/b.png"):
        with pytest.raises(AppError) as exc:
            safe_asset_name(name)
        assert exc.value.code == "E_SIK_UNSAFE_ASSET"
    assert safe_asset_name("ok.png") == "ok.png"


def test_header_declares_block_count() -> None:
    blob = pack(_card(avatar="avatar.png"), assets={"avatar.png": b"1", "b.bin": b"2"})
    header_len = struct.unpack(">I", blob[8:12])[0]
    header = json.loads(blob[12:12 + header_len].decode("utf-8"))
    assert header["block_count"] == 3  # card.json + 头像 + 一块素材
    assert header["name"] == "测试角色"


def test_empty_card_still_roundtrips() -> None:
    card = SikCard(meta=SikMeta(card_id="card_empty", name="空白"))
    got, assets = unpack(pack(card))
    assert got.meta.card_id == "card_empty"
    assert not assets
