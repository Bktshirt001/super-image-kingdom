"""ST 角色卡转换器单测：PNG 文本块 → 字段映射 → 任务 → 入库。

覆盖四类：
- 真实酒馆卡 PNG（只有 chara 的 V2 卡、chara+ccv3 的 V3 卡，ccv3 优先）；
- 纯立绘 E_NO_CHARA 与「作为头像新建」替代路径；
- JSON / charx / V1 / 非法 spec / 压缩文本块（zTXt、iTXt）；
- commit 时编辑字段、落盘成 .sik、重复导入去重、世界校验。
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import sqlite3
import struct
import zlib
import zipfile
from pathlib import Path

import pytest
from fastapi import UploadFile

from src.api.routes.converter import CommitIn, commit, task_status, upload
from src.core import db
from src.core.exceptions import AppError
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.services.converter_service.mapping import convert_st_card
from src.services.converter_service.png import (
    PNG_SIGNATURE,
    extract_png_card,
    read_card_text_chunks,
)
from src.services.converter_service.service import (
    AVATAR_NAME,
    MAX_FILE_BYTES,
    ConverterService,
)
from src.services.sik_service.service import SikService, unpack
from src.services.world_service.service import WorldService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "st"


class FakeContainer:
    def __init__(self, converter: ConverterService) -> None:
        self.converter = converter


@pytest.fixture()
def env(tmp_path: Path):
    db_path = tmp_path / "sik.db"
    conn = sqlite3.connect(db_path)
    try:
        for sql_file in sorted(MIGRATIONS.glob("*.sql")):
            conn.executescript(sql_file.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()
    db.init_engine(db_path)
    worlds = tmp_path / "worlds"
    worlds.mkdir()
    repo = SqliteSikRepo()
    world = WorldService(worlds)
    world.create_world("demo", "测试世界")
    sik = SikService(repo, worlds)
    conv = ConverterService(sik, repo, world=world, tmp_dir=tmp_path / "cvtmp")
    try:
        yield conv, sik, repo, tmp_path
    finally:
        asyncio.run(db.dispose())


# ---- 测试夹具构造 ----

def _st_data(**overrides) -> dict:
    data = {
        "name": "塞拉菲娜",
        "description": "一位来自南方的旅行者，擅长占卜。",
        "personality": "温和、好奇",
        "scenario": "黄昏时的酒馆",
        "first_mes": "「要来算一卦吗？」",
        "mes_example": "<START>\n{{user}}: 你好\n{{char}}: 你好。",
        "tags": ["原创", "占卜"],
        "talkativeness": 1,
    }
    data.update(overrides)
    return data


def _st_v2(**overrides) -> dict:
    return {"spec": "chara_card_v2", "spec_version": "2.0", "data": _st_data(**overrides)}


def _chunk(ctype: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + ctype + payload + b"\x00\x00\x00\x00"


def _text_chunk(keyword: str, obj: dict) -> bytes:
    text = base64.b64encode(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    return _chunk(b"tEXt", keyword.encode("latin-1") + b"\x00" + text)


def _png(*chunks: bytes) -> bytes:
    return PNG_SIGNATURE + b"".join(chunks) + _chunk(b"IEND", b"")


def _upload(data: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename)


# ---- PNG 文本块 ----

def test_real_st_pngs_prefer_ccv3() -> None:
    v2 = (FIXTURES / "aava-v2.png").read_bytes()
    keyword2, root2 = extract_png_card(v2)
    assert keyword2 == "chara"
    card2 = convert_st_card(root2, format="png", keyword=keyword2, filename="aava-v2.png")
    assert card2.meta.name == "Aava"
    assert card2.meta.source == "translated"
    assert card2.profile.identity == "未知"
    assert card2.profile.appearance != "未知"
    assert len(card2.lore) == 3
    assert "酒馆卡" in card2.meta.tags

    v3 = (FIXTURES / "aava-v3.png").read_bytes()
    keyword3, root3 = extract_png_card(v3)
    assert keyword3 == "ccv3"  # 同时有 chara 和 ccv3 时取 ccv3
    assert root3.get("spec") == "chara_card_v3"
    card3 = convert_st_card(root3, format="png", keyword=keyword3, filename="aava-v3.png")
    assert card3.meta.name == "Aava"
    assert len(card3.lore) == 4
    assert card3.meta.source_ref["keyword"] == "ccv3"
    assert card3.meta.source_ref["original"] == root3


def test_png_text_chunk_variants() -> None:
    card = _st_v2(name="压缩测试")
    text = json.dumps(card, ensure_ascii=False).encode("utf-8")

    plain = _png(_text_chunk("chara", card))
    assert extract_png_card(plain) == ("chara", card)

    encoded = base64.b64encode(text)
    payload_z = b"chara\x00\x00" + zlib.compress(encoded)
    compressed = _png(_chunk(b"zTXt", payload_z))
    assert extract_png_card(compressed)[1]["data"]["name"] == "压缩测试"

    payload_i = b"chara\x00\x00\x00\x00\x00" + encoded
    international = _png(_chunk(b"iTXt", payload_i))
    assert extract_png_card(international)[1]["data"]["name"] == "压缩测试"


def test_plain_png_has_no_chara() -> None:
    with pytest.raises(AppError) as exc:
        extract_png_card(_png())
    assert exc.value.code == "E_NO_CHARA"
    assert "普通插画" in exc.value.message


def test_non_png_rejected() -> None:
    with pytest.raises(AppError) as exc:
        read_card_text_chunks(b"not a png at all")
    assert exc.value.code == "E_BAD_JSON"


# ---- 字段映射 ----

def test_convert_maps_st_fields() -> None:
    root = _st_v2(
        talkativeness=99,
        tags=["占卜", "占卜 ", "x"],
        character_book={"entries": [
            {"comment": "占卜规则", "keys": ["占卜", "塔罗"], "content": "她只在深夜占卜。",
             "enabled": True, "insertion_order": 30},
            {"name": "禁止条目", "keys": "a,b", "content": "内容", "disable": True},
        ]},
    )
    card = convert_st_card(root, format="json", filename="x.json")
    assert card.meta.name == "塞拉菲娜"
    assert card.profile.appearance == root["data"]["description"]
    assert card.profile.personality == "温和、好奇"
    assert card.profile.first_scene == "黄昏时的酒馆"
    assert card.opening.first_mes == root["data"]["first_mes"]
    assert card.opening.mes_example == root["data"]["mes_example"]
    assert card.profile.talkativeness == 2  # 99 钳到 2
    assert card.meta.tags.count("占卜") == 1
    assert "酒馆卡" in card.meta.tags
    assert card.meta.source == "translated"
    assert card.meta.needs_review is False
    assert card.meta.source_ref["spec"] == "chara_card_v2"
    assert card.meta.source_ref["original"] == root
    assert card.lore[0].title == "占卜规则"
    assert card.lore[0].keys == ["占卜", "塔罗"]
    assert card.lore[0].priority == 30
    assert card.lore[0].enabled is True
    assert card.lore[1].enabled is False
    assert card.lore[1].keys == ["a", "b"]
    assert card.meta.card_id.startswith("st_")


def test_v1_unknown_spec_and_missing_name() -> None:
    card = convert_st_card({"name": "老式角色", "description": "V1 卡"}, format="json")
    assert card.meta.name == "老式角色"
    assert card.meta.source_ref["spec"] == "chara_card_v1"
    assert card.profile.appearance == "V1 卡"

    with pytest.raises(AppError) as exc:
        convert_st_card({"spec": "rogue", "data": {}}, format="json")
    assert exc.value.code == "E_UNSUPPORTED_SPEC"

    with pytest.raises(AppError) as exc2:
        convert_st_card({"spec": "chara_card_v2"}, format="json")
    assert exc2.value.code == "E_BAD_JSON"

    root = {"spec": "chara_card_v2", "data": {"description": "无名"}}
    card = convert_st_card(root, format="json", filename="无名氏.png")
    assert card.meta.name == "无名氏"
    assert card.meta.needs_review is True


# ---- 任务流 ----

def test_upload_json_ready_and_task_poll(env) -> None:
    conv, _sik, _repo, _tmp = env
    c = FakeContainer(conv)
    raw = json.dumps(_st_v2(name="占卜师琳"), ensure_ascii=False).encode("utf-8")
    res = asyncio.run(upload(_upload(raw, "lin.json"), c=c))
    assert res["ok"] is True
    assert res["status"] == "ready"
    assert res["error_code"] is None
    task_id = res["task_id"]
    preview = res["preview"]
    assert preview["format"] == "json"
    assert preview["card"]["meta"]["name"] == "占卜师琳"

    got = asyncio.run(task_status(task_id, c=c))
    assert got["status"] == "ready"
    assert got["preview"]["card"]["profile"]["personality"] == "温和、好奇"


def test_plain_png_then_avatar_new_commit(env) -> None:
    conv, sik, _repo, _tmp = env
    c = FakeContainer(conv)
    plain = _png()
    res = asyncio.run(upload(_upload(plain, "立绘.png"), c=c))
    assert res["status"] == "failed"
    assert res["error_code"] == "E_NO_CHARA"
    task_id = res["task_id"]

    # 未能解析的任务直接 commit 会被拒
    with pytest.raises(AppError):
        asyncio.run(commit(CommitIn(task_id=task_id), c=c))

    out = asyncio.run(commit(
        CommitIn(task_id=task_id, avatar_new=True,
                 edits={"name": "酒馆学徒", "identity": "跑堂"}),
        c=c,
    ))
    assert out["ok"] is True
    assert out["duplicate"] is False
    meta = out["card"]
    assert meta["name"] == "酒馆学徒"
    assert meta["source"] == "translated"
    assert meta["world_id"] == "demo"

    card = asyncio.run(sik.get_card(meta["card_id"]))
    assert card.assets.avatar == AVATAR_NAME
    assert card.profile.identity == "跑堂"
    unpacked, assets = unpack(Path(meta["file_path"]).read_bytes())
    assert unpacked.meta.card_id == meta["card_id"]
    assert assets[AVATAR_NAME] == plain


def test_ready_commit_edits_dedupe_and_world_check(env) -> None:
    conv, sik, _repo, _tmp = env
    c = FakeContainer(conv)
    raw = json.dumps(_st_v2(name="可编辑角色"), ensure_ascii=False).encode("utf-8")

    # 1) 编辑字段后提交：改名/改身份/健谈度钳制
    res = asyncio.run(upload(_upload(raw, "edit.json"), c=c))
    task_id = res["task_id"]
    out = asyncio.run(commit(
        CommitIn(task_id=task_id, edits={"name": "改过名字", "identity": "旅行商人",
                                         "talkativeness": 9}),
        c=c,
    ))
    assert out["duplicate"] is False
    assert out["card"]["name"] == "改过名字"
    card = asyncio.run(sik.get_card(out["card"]["card_id"]))
    assert card.profile.identity == "旅行商人"
    assert card.profile.talkativeness == 2

    # 同一任务不能再提交第二次
    with pytest.raises(AppError):
        asyncio.run(commit(CommitIn(task_id=task_id), c=c))

    # 2) 同一张卡原样再导：与编辑版指纹不同，应该是新卡
    res2 = asyncio.run(upload(_upload(raw, "edit.json"), c=c))
    out2 = asyncio.run(commit(CommitIn(task_id=res2["task_id"]), c=c))
    assert out2["duplicate"] is False
    assert out2["card"]["card_id"] != out["card"]["card_id"]

    # 3) 第三次原样导入：命中去重
    res3 = asyncio.run(upload(_upload(raw, "edit.json"), c=c))
    out3 = asyncio.run(commit(CommitIn(task_id=res3["task_id"]), c=c))
    assert out3["duplicate"] is True
    assert out3["card"]["card_id"] == out2["card"]["card_id"]
    assert len(asyncio.run(sik.list_cards())) == 2

    # 4) 世界不存在：提交被拒，且任务仍可改投 demo
    res4 = asyncio.run(upload(_upload(raw, "edit.json"), c=c))
    with pytest.raises(AppError) as exc:
        asyncio.run(commit(CommitIn(task_id=res4["task_id"], world_id="nowhere"), c=c))
    assert exc.value.code == "E_BAD_REQUEST"
    out4 = asyncio.run(commit(CommitIn(task_id=res4["task_id"]), c=c))
    assert out4["card"]["world_id"] == "demo"


def test_charx_zip_and_unsafe_zip(env) -> None:
    conv, _sik, _repo, _tmp = env
    c = FakeContainer(conv)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("card.json", json.dumps(_st_v2(name="打包角色"), ensure_ascii=False))
    res = asyncio.run(upload(_upload(buf.getvalue(), "a.charx"), c=c))
    assert res["status"] == "ready"
    assert res["preview"]["format"] == "charx"
    assert res["preview"]["card"]["meta"]["name"] == "打包角色"

    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr("cover.png", b"x")
    bad = asyncio.run(upload(_upload(buf2.getvalue(), "b.charx"), c=c))
    assert bad["status"] == "failed"
    assert bad["error_code"] == "E_CHARX_UNSAFE"


def test_too_large_and_unsupported(env) -> None:
    conv, _sik, _repo, _tmp = env
    with pytest.raises(AppError) as exc:
        asyncio.run(conv.upload("big.png", b"\x00" * (MAX_FILE_BYTES + 1)))
    assert exc.value.code == "E_TOO_LARGE"

    res = asyncio.run(conv.upload("x.sik", b"SIKK-like-bytes"))
    assert res["status"] == "failed"
    assert res["error_code"] == "E_UNSUPPORTED_SPEC"
