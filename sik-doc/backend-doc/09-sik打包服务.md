# 09 · `.sik` 打包服务实现设计（SikService / Packer）

## 1. 模块定位与边界

**做什么**
- 校验标准角色 JSON（打包前唯一入口）。
- 打包为 `.sik` 单文件容器：魔数、版本、索引、压缩、素材、校验和。
- 解包 `.sik` 为标准 JSON + 素材目录。
- 指纹查重与卡库管理。

**不做什么**
- 不解析外部酒馆卡（属于 `ST角色卡转换器` 模块，本模块只吃**标准 JSON**）。
- 不管理运行时状态（`CharacterState` 存存档库，不进 `.sik`）。
- 不做美术资源压缩/裁剪。

**对外能力**

| 方法 | 用途 |
| --- | --- |
| `validate(card_json)` | Schema 校验，返回 `SikCard` |
| `pack(card_dir, out_path)` | 打包 |
| `unpack(path, out_dir)` | 解包 |
| `inspect(path)` | 只读元信息（不落盘） |
| `fingerprint(card_json)` | 规范化 SHA-256 |
| `exists(fingerprint)` | 查重 |

---

## 2. 标准 JSON（唯一入口契约）

```python
# core/schemas/sik.py
from pydantic import BaseModel, Field

class SikMeta(BaseModel):
    card_id: str
    name: str
    aliases: list[str] = []
    tags: list[str] = []
    created: str
    source: str = "manual"           # manual | translated
    source_ref: dict | None = None
    fingerprint: str = ""
    needs_review: bool = False

class SikProfile(BaseModel):
    identity: str = "未知"
    appearance: str = "未知"
    personality: str = "未知"
    speech_style: str = "未知"
    relation_to_user: str = "未知"
    first_scene: str = "未知"
    key_details: list[str] = []

class SikOpening(BaseModel):
    first_mes: str = ""
    mes_example: str = ""

class SikLore(BaseModel):
    title: str = ""
    keys: list[str] = []
    content: str = ""
    enabled: bool = True
    priority: int = 10

class SikAssets(BaseModel):
    avatar: str | None = None
    extra: list[str] = []

class SikCard(BaseModel):
    schema_name: str = Field(default="sik-character", alias="schema")
    schema_version: str = "1.0"
    meta: SikMeta
    profile: SikProfile = SikProfile()
    opening: SikOpening = SikOpening()
    lore: list[SikLore] = []
    assets: SikAssets = SikAssets()
```

---

## 3. 容器二进制布局

```
┌──────────────────────────────────────────────────────┐
│ 0   Magic        "SIKK"                 4 bytes       │
│ 4   ContainerVer uint16 BE              2 bytes       │
│ 6   Flags        bit0 压缩 / bit1 含素材 1 byte        │
│ 7   Reserved                            1 byte        │
│ 8   HeaderLen    uint32 BE              4 bytes       │
│ 12  Header       UTF-8 JSON（schema 版本、卡名、块数） │
│ ..  Index        N × Entry(20 bytes)                  │
│     Entry = type(1) + method(1) + pad(2)              │
│             + offset(u64) + length(u64)               │
│ ..  Blocks       按索引顺序排列的数据块                │
│ ..  Trailer      CRC32(u32) + SHA256(32) + "KISS"(4)  │
└──────────────────────────────────────────────────────┘
```

**块类型（type 字节）**

| 值 | 含义 |
| --- | --- |
| 0x01 | `card.json`（标准 JSON，压缩） |
| 0x02 | `meta.raw`（溯源快照，可选） |
| 0x10 | 素材（avatar） |
| 0x11 | 素材（extra） |

**压缩方式（method 字节）**：`0` 不压缩、`1` zlib、`2` gzip。

**设计要点**
- 先读首尾魔数，不符即拒绝解析 → 避免把普通 JSON/PNG 误当 `.sik`。
- 索引区支持随机定位块，不必顺序扫描；素材可单独提取。
- 校验和覆盖除 Trailer 外的全部字节，防止截断与篡改。
- 容器版本与 Schema 版本**分开管理**：容器变更不影响业务字段。

---

## 4. 打包实现

```python
import io, json, struct, zlib, hashlib

MAGIC, TAIL = b"SIKK", b"KISS"
CONT_VER = 1

def pack(card: SikCard, assets: dict[str, bytes], out_path: str) -> str:
    payload = _canonical_json(card.model_dump(by_alias=True))
    blocks = [(0x01, 1, zlib.compress(payload))]

    if card.meta.source_ref:
        blocks.append((0x02, 1, zlib.compress(_canonical_json(card.meta.source_ref))))

    for name, data in assets.items():
        blocks.append((0x10 if name == card.assets.avatar else 0x11, 0, data))

    header = {"schema_version": card.schema_version,
              "name": card.meta.name, "block_count": len(blocks)}
    header_bytes = _canonical_json(header)

    # 计算偏移：魔数+ver+flags+reserved+headerLen+header+index
    base = 4 + 2 + 1 + 1 + 4 + len(header_bytes) + 20 * len(blocks)
    index, offset = bytearray(), base
    for btype, method, data in blocks:
        index += struct.pack(">BBHQ", btype, method, 0, offset)
        index += struct.pack(">Q", len(data))
        offset += len(data)

    body = MAGIC + struct.pack(">HBB", CONT_VER, 0x03, 0) \
           + struct.pack(">I", len(header_bytes)) + header_bytes \
           + bytes(index) + b"".join(d for _, _, d in blocks)

    crc = zlib.crc32(body) & 0xFFFFFFFF
    sha = hashlib.sha256(body).digest()
    with open(out_path, "wb") as f:
        f.write(body)
        f.write(struct.pack(">I", crc) + sha + TAIL)
    return out_path
```

## 5. 解包实现

```python
def unpack(path: str, out_dir: str) -> SikCard:
    raw = open(path, "rb").read()
    if not raw.startswith(MAGIC):
        raise AppError("E_SIK_MAGIC", "魔数不符")
    if not raw.endswith(TAIL):
        raise AppError("E_SIK_TAIL", "尾标缺失，文件可能被截断")

    body, trailer = raw[:-40], raw[-40:]
    crc, sha = struct.unpack(">I", trailer[:4])[0], trailer[4:36]
    if (zlib.crc32(body) & 0xFFFFFFFF) != crc:
        raise AppError("E_SIK_CRC", "CRC32 校验失败")
    if hashlib.sha256(body).digest() != sha:
        raise AppError("E_SIK_SHA", "SHA-256 校验失败")

    pos = 8
    header_len = struct.unpack(">I", body[pos:pos + 4])[0]; pos += 4
    header = json.loads(body[pos:pos + header_len]); pos += header_len

    entries = []
    for _ in range(header["block_count"]):
        btype, method, _, offset = struct.unpack(">BBHQ", body[pos:pos + 12])
        length = struct.unpack(">Q", body[pos + 12:pos + 20])[0]
        pos += 20
        entries.append((btype, method, offset, length))

    card = None
    for btype, method, off, ln in entries:
        data = body[off:off + ln]
        if method == 1:
            data = zlib.decompress(data)
        if btype == 0x01:
            card = SikCard.model_validate(json.loads(data))
        elif btype in (0x10, 0x11):
            _write_asset(out_dir, btype, data)
    if card is None:
        raise AppError("E_SIK_NO_CARD", "缺少 card.json 块")
    return card
```

`inspect()` 复用前 12 字节与 Header 解析，**不做全文校验**，用于列表展示与快速识别。

---

## 6. 指纹与查重

```python
def canonical_json(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")

def fingerprint(card: SikCard) -> str:
    body = card.model_dump(by_alias=True)
    body.pop("meta", None)                      # 指纹不含 meta 自身
    return "sha256:" + hashlib.sha256(canonical_json(body)).hexdigest()
```

- **完全一致** → 判重复，跳过。
- **不同但名字 + 关键设定高度相似** → 标 `duplicate_suspect`，人工确认。
- `card_id` 冲突 → 分配新 ID，旧 ID 记入 `source_ref`。

---

## 7. 安全约束

| 风险 | 措施 |
| --- | --- |
| 素材路径穿越 | 解包后文件名强制 basename，拒绝 `..` 与绝对路径 |
| 体积炸弹 | 解压前限 `uncompressed_len`，单块与总包都设上限 |
| 畸形 JSON | 深度限制 + `max_block_count` |
| 覆盖已有卡 | 默认不覆盖，重名追加序号 |

---

## 8. 错误处理

| 错误码 | 场景 |
| --- | --- |
| `E_SIK_MAGIC` | 首部魔数不符 |
| `E_SIK_TAIL` | 尾标缺失/截断 |
| `E_SIK_CRC` | CRC32 不符 |
| `E_SIK_SHA` | SHA-256 不符 |
| `E_SIK_NO_CARD` | 缺 `card.json` 块 |
| `E_SIK_SCHEMA` | 标准 JSON 不合规 |
| `E_SIK_UNSAFE_ASSET` | 素材路径或体积非法 |
| `E_SIK_BLOCK_OVERFLOW` | 块数超上限 |

---

## 9. 配置项

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `sik.max_asset_bytes` | 8MB | 单素材上限 |
| `sik.max_total_bytes` | 32MB | 单包解压总量 |
| `sik.max_block_count` | 64 | 块数上限 |
| `sik.compress_method` | zlib | 默认压缩 |
| `sik.overwrite` | false | 是否允许覆盖同名 |

---

## 10. 测试要点

1. 正常打包 → 解包 → JSON 完全一致（往返一致性）。
2. 篡改任意字节 → CRC 与 SHA 至少一项失败。
3. 截断文件 → `E_SIK_TAIL`。
4. 普通 PNG/JSON 误传 → `E_SIK_MAGIC`。
5. 素材含 `../evil.png` → 拒绝。
6. 指纹稳定：字段顺序不同、空白不同，指纹一致。
7. 大素材超限被拒，不写半成品包。

---

## 11. 与其它模块的契约

| 关系 | 内容 |
| --- | --- |
| ← 转换器 | 收标准 JSON + 素材目录（转换器不直接写二进制） |
| → 角色服务 | 提供静态卡（`get_static`，带内存缓存） |
| ← 管理后台 | `inspect` 列表、`unpack` 预览 |
| 独立 | 不依赖任何运行时状态，可单独命令行使用 |
