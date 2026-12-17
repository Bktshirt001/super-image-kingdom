"""ZIP 解包导入单测：世界包 / 角色卡包 / 安全校验 / 错误隔离 / 路由。

覆盖：
- 世界包（md + world.json + cards），带顶层 wrapper、自动推导 world_id、显式 world_id；
- 已存在世界需 overwrite，覆盖后 md 更新、world_created 为假；
- 角色卡包导入指定世界 / 默认 demo、目标世界不存在被拒；
- .sik、酒馆 JSON、PNG chara、原生 JSON 卡 + 同目录头像素材、普通 PNG 跳过；
- 坏卡 / 坏 md 记入 errors 不中断其他文件，非支持文件进入 skipped；
- zip 安全：非 zip、路径穿越、绝对路径、重名、多个 world.json、只有 world.json、空包、只有不支持文件；
- /api/import/zip 路由调用服务并补 ok。
"""

from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import struct
import zipfile
from pathlib import Path

import pytest
from fastapi import UploadFile

from src.api.routes.importer import import_zip as import_zip_route
from src.core import db
from src.core.exceptions import AppError
from src.core.schemas.sik import SikCard, SikMeta, SikOpening, SikProfile
from src.persistence.sqlite_sik_repo import SqliteSikRepo
from src.services.converter_service.png import PNG_SIGNATURE
from src.services.importer_service.service import ZipImporter, _read_zip
from src.services.sik_service.service import SikService, pack
from src.services.world_service.service import WorldService

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "st"


class FakeContainer:
    def __init__(self, importer: ZipImporter) -> None:
        self.importer = importer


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
    importer = ZipImporter(world, sik)
    try:
        yield importer, world, sik, repo, tmp_path
    finally:
        asyncio.run(db.dispose())


# ---- 夹具构造 ----

def _zip(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _sik_bytes(card_id: str = "hero_x", name: str = "测试卡") -> bytes:
    card = SikCard(
        meta=SikMeta(card_id=card_id, name=name, tags=["试玩"]),
        profile=SikProfile(
            identity="主角", appearance="黑发", personality="果决",
            speech_style="简短", relation_to_user="陌生", first_scene="酒馆",
            key_details=["钥匙"], talkativeness=1,
        ),
        opening=SikOpening(first_mes="「走吧。」"),
    )
    return pack(card)


def _st_v2(name: str = "码头工") -> dict:
    return {
        "spec": "chara_card_v2",
        "spec_version": "2.0",
        "data": {
            "name": name,
            "description": "在港口扛了十年货的老手。",
            "personality": "寡言、实在",
            "scenario": "黄昏的码头",
            "first_mes": "「要搭把手吗？」",
            "mes_example": "",
            "tags": ["码头"],
            "talkativeness": 0,
        },
    }


def _native_dict(name: str = "老船长", *, avatar: str | None = None,
                 extra: list[str] | None = None) -> dict:
    card = SikCard(
        meta=SikMeta(card_id="sik_native", name=name, tags=["原创"]),
        profile=SikProfile(
            identity="船长", appearance="灰胡", personality="沉稳",
            speech_style="低沉", relation_to_user="老熟人", first_scene="码头",
            key_details=["酒壶"], talkativeness=0,
        ),
        opening=SikOpening(first_mes="「上船吧」"),
        assets={"avatar": avatar, "extra": extra or []},
    )
    return card.model_dump(by_alias=True, mode="json")


def _plain_png() -> bytes:
    return PNG_SIGNATURE + struct.pack(">I", 0) + b"IEND" + b"\x00\x00\x00\x00"


def _upload(data: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename)


# ---- 世界包 ----

def test_world_package_with_wrapper_creates_world(env) -> None:
    importer, world, sik, _repo, tmp_path = env
    data = _zip({
        "silver-coast/world.json": json.dumps({
            "name": "银海岸", "default_scene": "港口", "style": "奇幻",
            "demo_cards": ["hero_x", "hero_x", " "], "world_id": "silver-coast",
        }, ensure_ascii=False),
        "silver-coast/01-世界基调.md": (
            "---\ntitle: 银海岸的设定\nimportance: 5\ntags: [地理]\n---\n\n"
            "## 银海岸\n\n港口城市，常年起雾。\n"
        ),
        "silver-coast/cards/st.json": json.dumps(_st_v2(), ensure_ascii=False),
        "silver-coast/cards/native.json": json.dumps(_native_dict(), ensure_ascii=False),
        "silver-coast/notes.txt": "ignore me",
    })
    res = asyncio.run(importer.import_zip("silver-coast.zip", data))

    assert res["kind"] == "world"
    assert res["world_id"] == "silver-coast"
    assert res["world_created"] is True
    assert res["world_overwritten"] is False
    assert res["zip"]["wrapper"] == "silver-coast"
    assert res["world"]["name"] == "银海岸"
    assert res["world"]["default_scene"] == "港口"
    assert res["world"]["style"] == "奇幻"
    assert world.world_config("silver-coast")["demo_cards"] == ["hero_x"]
    assert res["md_imported"] == [{"file": "01-世界基调.md", "entry_count": 1}]
    assert [c["ok"] for c in res["cards"]] == [True, True]
    assert res["errors"] == []
    assert res["skipped"] == [{"file": "notes.txt", "reason": "不支持的文件类型"}]

    saved = tmp_path / "worlds" / "silver-coast" / "01-世界基调.md"
    assert saved.exists() and "港口城市" in saved.read_text(encoding="utf-8")
    # 没有 starter 模板，只有一个 md
    assert [p.name for p in (tmp_path / "worlds" / "silver-coast").glob("*.md")] == ["01-世界基调.md"]
    cards = asyncio.run(sik.list_cards(world_id="silver-coast"))
    assert len(cards) == 2


def test_world_id_derivation_and_overwrite(env) -> None:
    importer, _world, _sik, _repo, _tmp = env
    first = _zip({
        "world.json": json.dumps({"name": "我的世界", "style": "蒸汽朋克"}, ensure_ascii=False),
        "01-世界基调.md": "## 基调\n\n旧世界 faded 的雾都。\n",
    })
    res = asyncio.run(importer.import_zip("My World.zip", first))
    assert res["world_id"] == "my_world"
    assert res["world_created"] is True
    assert res["zip"]["wrapper"] == ""

    with pytest.raises(AppError) as exc:
        asyncio.run(importer.import_zip("My World.zip", first))
    assert exc.value.code == "E_BAD_REQUEST"
    assert "世界已存在" in exc.value.message

    second = _zip({
        "world.json": json.dumps({"name": "我的世界 v2"}, ensure_ascii=False),
        "01-世界基调.md": "## 新基调\n\n新的条目。\n",
    })
    res2 = asyncio.run(importer.import_zip("My World.zip", second, overwrite=True))
    assert res2["world_id"] == "my_world"
    assert res2["world_created"] is False
    assert res2["world_overwritten"] is True
    assert res2["world"]["name"] == "我的世界 v2"

    explicit = _zip({
        "world.json": json.dumps({"name": "显式"}, ensure_ascii=False),
        "01-a.md": "## 地方\n\n内容。\n",
    })
    res3 = asyncio.run(importer.import_zip("whatever.zip", explicit, world_id="custom-id"))
    assert res3["world_id"] == "custom-id"
    assert res3["world"]["name"] == "显式"


def test_world_package_records_md_errors_and_skips(env) -> None:
    importer, _world, _sik, _repo, _tmp = env
    data = _zip({
        "world.json": json.dumps({"name": "错误测试"}, ensure_ascii=False),
        "01-good.md": "## 地点\n\n正常内容。\n",
        "a/broken.md": b"\xff\xfe\x00",
        "a/empty.md": "   \n",
        "b/01-good.md": "## 重复名\n\n会被跳过。\n",
    })
    res = asyncio.run(importer.import_zip("err.zip", data))
    assert res["kind"] == "world"
    assert [m["file"] for m in res["md_imported"]] == ["01-good.md"]
    codes = {e["file"]: e["code"] for e in res["errors"]}
    assert codes["a/broken.md"] == "E_BAD_JSON"
    assert codes["b/01-good.md"] == "E_BAD_REQUEST"
    assert res["skipped"] == [{"file": "a/empty.md", "reason": "空文件"}]


def test_world_package_with_only_world_json_is_rejected(env) -> None:
    importer, *_ = env
    data = _zip({"world.json": json.dumps({"name": "空"}, ensure_ascii=False)})
    with pytest.raises(AppError) as exc:
        asyncio.run(importer.import_zip("empty-world.zip", data))
    assert exc.value.code == "E_BAD_REQUEST"
    assert "只有 world.json" in exc.value.message


# ---- 角色卡包 ----

def test_card_package_into_target_world(env) -> None:
    importer, world, sik, _repo, tmp_path = env
    world.create_world("target", name="目标世界")
    data = _zip({
        "st.json": json.dumps(_st_v2("码头工"), ensure_ascii=False),
        "native.json": json.dumps(_native_dict("老船长"), ensure_ascii=False),
        "hero.sik": _sik_bytes("hero_pack", "打包主角"),
        "cover.png": _plain_png(),
        "readme.txt": "notes",
    })
    res = asyncio.run(importer.import_zip("cards.zip", data, target_world="target"))
    assert res["kind"] == "cards"
    assert res["world_id"] == "target"
    assert res["world"] is None
    assert res["md_imported"] == []
    assert [c["ok"] for c in res["cards"]] == [True, True, True]
    assert {c["format"] for c in res["cards"]} == {"json", "sik-json", "sik"}
    assert res["errors"] == []
    assert {s["file"] for s in res["skipped"]} == {"cover.png", "readme.txt"}
    cards = asyncio.run(sik.list_cards(world_id="target"))
    assert len(cards) == 3
    assert len(list((tmp_path / "worlds" / "target" / "cards").glob("*.sik"))) == 3


def test_card_package_world_validation_and_default(env) -> None:
    importer, *_ = env
    data = _zip({"native.json": json.dumps(_native_dict("默认目标"), ensure_ascii=False)})
    with pytest.raises(AppError) as exc:
        asyncio.run(importer.import_zip("cards.zip", data, target_world="nowhere"))
    assert exc.value.code == "E_BAD_REQUEST"
    assert "世界不存在" in exc.value.message

    res = asyncio.run(importer.import_zip("cards.zip", data))
    assert res["world_id"] == "demo"
    assert res["kind"] == "cards"


def test_native_json_card_brings_sibling_avatar(env) -> None:
    importer, _world, sik, _repo, tmp_path = env
    avatar = _plain_png()
    bg = b"background-bytes"
    data = _zip({
        "pack/hero.json": json.dumps(
            _native_dict("带素材卡", avatar="avatar.png", extra=["bg.bin"]),
            ensure_ascii=False,
        ),
        "pack/avatar.png": avatar,
        "pack/bg.bin": bg,
    })
    res = asyncio.run(importer.import_zip("pack.zip", data))
    assert res["kind"] == "cards"
    assert res["zip"]["wrapper"] == "pack"
    assert [c["ok"] for c in res["cards"]] == [True]
    assert res["errors"] == []
    card_id = res["cards"][0]["card_id"]
    card = asyncio.run(sik.get_card(card_id))
    assert card.assets.avatar == "avatar.png"
    assert card.assets.extra == ["bg.bin"]
    stored = (tmp_path / "worlds" / "demo" / "cards" / f"{card_id}.sik").read_bytes()
    from src.services.sik_service.service import unpack

    _card, assets = unpack(stored)
    assert assets["avatar.png"] == avatar
    # .sik 容器不存 extra 的文件名，解包时按序号还原（extra_0.bin）
    assert bg in assets.values()


def test_st_png_card_gets_avatar_and_plain_png_skipped(env) -> None:
    importer, _world, sik, _repo, tmp_path = env
    png = (FIXTURES / "aava-v2.png").read_bytes()
    data = _zip({
        "aava.png": png,
        "cover.png": _plain_png(),
    })
    res = asyncio.run(importer.import_zip("st-cards.zip", data))
    assert res["kind"] == "cards"
    assert [c["ok"] for c in res["cards"]] == [True]
    row = res["cards"][0]
    assert row["name"] == "Aava"
    assert row["format"] == "png"
    assert res["errors"] == []
    assert res["skipped"] == [{"file": "cover.png", "reason": "PNG 里没有角色卡数据，作为普通图片跳过"}]
    card = asyncio.run(sik.get_card(row["card_id"]))
    assert card.assets.avatar == "avatar.png"
    stored = (tmp_path / "worlds" / "demo" / "cards" / f"{row['card_id']}.sik").read_bytes()
    from src.services.sik_service.service import unpack

    _card, assets = unpack(stored)
    assert assets["avatar.png"] == png


def test_broken_members_do_not_abort_the_package(env) -> None:
    importer, _world, sik, _repo, _tmp = env
    data = _zip({
        "good.json": json.dumps(_native_dict("好卡"), ensure_ascii=False),
        "bad.sik": b"not a sik file",
        "bad.json": "not json",
        "unknown.json": json.dumps({"foo": 1}),
    })
    res = asyncio.run(importer.import_zip("broken.zip", data))
    ok_rows = [c for c in res["cards"] if c["ok"]]
    fail_rows = [c for c in res["cards"] if not c["ok"]]
    assert len(ok_rows) == 1
    assert len(fail_rows) == 3
    by_file = {e["file"]: e["code"] for e in res["errors"]}
    assert by_file["bad.json"] == "E_BAD_JSON"
    assert by_file["unknown.json"] == "E_UNSUPPORTED_SPEC"
    assert by_file["bad.sik"].startswith("E_SIK_")
    assert len(asyncio.run(sik.list_cards())) == 1


# ---- zip 级安全校验 ----

def test_zip_rejections(env) -> None:
    importer, *_ = env
    cases = [
        (b"", "空文件"),
        (b"not a zip", "不是合法的 zip 压缩包"),
    ]
    for raw, message in cases:
        with pytest.raises(AppError) as exc:
            _read_zip(raw)
        assert message in exc.value.message

    with pytest.raises(AppError) as exc:
        _read_zip(_zip({"__MACOSX/._x": "junk"}))
    assert "没有可导入的文件" in exc.value.message

    with pytest.raises(AppError) as exc:
        _read_zip(_zip({"../evil.md": "x"}))
    assert "不安全的路径" in exc.value.message

    with pytest.raises(AppError) as exc:
        _read_zip(_zip({"/abs.md": "x"}))
    assert "不安全的路径" in exc.value.message

    dup = io.BytesIO()
    with zipfile.ZipFile(dup, "w") as zf:
        zf.writestr("same.md", "a")
        zf.writestr("same.md", "b")
    with pytest.raises(AppError) as exc:
        _read_zip(dup.getvalue())
    assert "重名" in exc.value.message

    with pytest.raises(AppError) as exc:
        asyncio.run(importer.import_zip("only-wrong.zip", _zip({"readme.txt": "x"})))
    assert exc.value.code == "E_BAD_REQUEST"
    assert "没有可导入的内容" in exc.value.message


def test_multiple_world_json_rejected(env) -> None:
    importer, *_ = env
    data = _zip({
        "a/world.json": json.dumps({"name": "一"}),
        "a/01-a.md": "## x\n\ny\n",
        "b/world.json": json.dumps({"name": "二"}),
    })
    with pytest.raises(AppError) as exc:
        asyncio.run(importer.import_zip("two.zip", data))
    assert "多个 world.json" in exc.value.message


# ---- 路由 ----

def test_import_zip_route_wraps_ok(env) -> None:
    importer, *_ = env
    fc = FakeContainer(importer)
    data = _zip({"native.json": json.dumps(_native_dict("路由卡"), ensure_ascii=False)})
    out = asyncio.run(import_zip_route(
        file=_upload(data, "route.zip"),
        world_id=None,
        target_world="demo",
        overwrite=False,
        c=fc,
    ))
    assert out["ok"] is True
    assert out["kind"] == "cards"
    assert out["cards"][0]["ok"] is True
