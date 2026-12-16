# 像素 RPG 生成子系统 · 详细设计（v0.2）

> 状态：**设计稿 v0.2**（在 v0.1 基础上定案 + 细化到可开工粒度；本文档不改代码）
> 前一版：`sik-doc/像素RPG生成子系统方案.md`（v0.1，720 行）
> 沿袭 v0.1 与主设计的约定：规则/生成分离、契约优先、失败降级、配置驱动、内外隔离、瘦前端；**只加不改协议**。

---

## 0. 相对 v0.1 的变化

| 项 | v0.1 | v0.2 |
| --- | --- | --- |
| 未决问题 Q1–Q6 | 待拍板 | 全部定案（§1.1） |
| 地图单位 | 整张 TileMap + 跨房间走廊 | **每间房一张 TileRoom**，一次只渲染一间房（§2.2/§2.3） |
| 门 | `DoorSpec(side)` 无门位 | `DoorSpec(side, offset, to_kind, to, kind)`，门位可校验（§2.2） |
| 角色 | `CharacterSpec 继承 SikCard` | 组合式：`CharacterSpec{card: SikCard, game_role, world_role, sprite, stats}`（§2.4） |
| 物品 | 无 | 补 `ItemSpec`，任务/触发器/背包引用它（§2.5） |
| 触发器 | 无定时触发 | `on:enter_room/interact/quest_start/quest_done/time_reach` + `at_min`（§2.5/§5.4） |
| 生成时延 | 同步跑 | **异步 job + 轮询**（§4.3） |
| 迁移编号 | `0005_game_runtime.sql` | **`0006_game_runtime.sql`**（0005 已是 `card_world`）（§6.1） |
| 对话接口 | “复用 `/turn`” | 新增 `produce_dialogue`：不推进时间、强制目标 NPC 发言（§5.6） |
| 与既有引擎桥接 | 仅提 `location_id ↔ map_id` | 明确 AreaGraph 由房间确定性生成、`character_area` 同步、`world.json` 字段、卡 `主角` 标签（§5.8） |
| 生成角色 ID | 未处理全局主键 | 提交前统一加世界前缀 `{world_id}__{raw}`（§3.4） |
| 前端 | Phaser 3 懒加载 | 组件拆分、store 契约、键位、占位资产图集清单（§8） |
| 里程碑 | 粗粒度 | M0 细化到文件 + 测试数（§9） |

---

## 1. 定案决策

### 1.1 v0.1 未决问题

| # | 问题 | 定案 | 理由 |
| --- | --- | --- | --- |
| Q1 | 战斗 | **本期不做**，M4+ | 战斗会引入数值/平衡/回合制/怪物 AI，M0–M3 吃不下；没有战斗也能算“可玩” |
| Q2 | 美术 | **程序化占位 PNG**，由标准库生成，运行时 `tint` 染色 | 不接生图、不引依赖，离线可复现；真实美术放 M4 |
| Q3 | 任务是否 LLM 参与 | **生成由 LLM，执行纯规则** | 任务状态机必须可预测可测试，不能用 LLM 判断完成 |
| Q4 | 编辑器 | **不做**；可手改 `world_bundle.json` 重新导入 | 生成 prompt 就是编辑入口；可视化编辑器 M5 |
| Q5 | 移动权威 | **客户端移动 + 服务端校验**（房间/坐标/传送门/交互邻接） | 单人本地玩；服务端拒绝非法位置即可 |
| Q6 | `world.sik` | **做导出/导入**（复用现有容器实现，新增块类型） | 不增加太多工作；能换机器带走世界 |

### 1.2 本版新增决策

| # | 决策 |
| --- | --- |
| D1 | **每张地图 = 1～4 间房（RoomSpec）**；房间是渲染/碰撞单位，跨房间走门，门在到达房间的传送落点切图 |
| D2 | 房间 id、门目标、NPC 槽位的坐标一律 **0-based 整格坐标**；墙圈不可走，门在墙圈上 |
| D3 | 地图名（map 显示名）在同一个世界内唯一；像素模式传给叙事引擎的 `scene` 用 `f"{world_name} · {map_name}"`（与 `world.json.default_scene` 一致），`location_id` 用 `"{world_id}/{map_id}"`（新增可选参数，不改旧签名语义） |
| D4 | 交互目标由**服务端从玩家位置 + 朝向推导**，客户端不上传目标 id；优先级：正前方一格 NPC → 正前方家具 → 四邻 NPC → 四邻家具；门/传送不靠 E 触发，踩上传送门格即切图 |
| D5 | 像素模式下玩家移动、交互、接任务**都不推进剧情时间**（`duration_min=0`）；只有对话生成/文字 `/turn` 才推进（沿用估时） |
| D6 | 对话输入仍走 `/turn`（玩家自由打字）；按 E 与 NPC 交互走新增 `produce_dialogue`（不推进时间、不发玩家片段、强制目标 NPC 当候选） |
| D7 | **`auto_start` 任务在 `ensure_session_state` 时静默激活**（不触发 `quest_start` 触发器）；之后的接受/完成才触发 |
| D8 | 快照：`NodeSnapshot` 新增 `game_state: dict \| None`（版本化 JSON）；`SnapshotService` 增加可选 `game_repo`，缺省时行为不变 |
| D9 | 生成世界的 `world.json` 增加 `generated: true`、`bundle_version: 1`；`WorldService.world_config` 读写时**保留未知键** |
| D10 | 生成角色 id 提交前统一加前缀 `{world_id}__`（见 §3.4），避免 `sik_card.card_id` 全局主键冲突 |
| D11 | `DurationSource` 字面量新增 `"dialogue"`（只影响类型与展示，无新逻辑） |
| D12 | 生成阶段错误收集为 `{stage, code, path, message}` 列表；修复只重跑失败的 stage（§3.3） |

---

## 2. 契约层（`sik-backend/src/core/schemas/game.py`）

> 新增文件；不得反向 import 服务层。所有模型 `extra="forbid"`；id 统一 `^[a-z][a-z0-9_]{0,31}$`（`LOCAL_ID`）。

### 2.1 生成元信息与骨架

```python
GEN_VERSION = 1
LOCAL_ID = r"^[a-z][a-z0-9_]{0,31}$"

class GenerationMeta(BaseModel):
    model: str = ""
    provider: str = ""
    seed: int = 0
    rounds: int = 0                  # 修复轮数
    repaired: bool = False
    fallback_level: Literal[0, 1, 2] = 0   # 0=LLM 首过 1=修复过后通过 2=程序化兜底
    tokens_in: int = 0
    tokens_out: int = 0
    elapsed_ms: int = 0
    started_at: str = ""

class LocationStub(BaseModel):
    location_id: str = Field(pattern=LOCAL_ID)      # 对应 MapSpec.map_id
    name: str = Field(max_length=30)
    kind: Literal["tavern", "street", "shop", "house", "square", "wild", "other"] = "tavern"
    mood: str = Field(default="", max_length=60)
    npc_ids: list[str] = Field(default_factory=list, max_length=6)

class NpcOutline(BaseModel):
    char_id: str = Field(pattern=LOCAL_ID)
    name: str = Field(max_length=30)
    identity: str = Field(max_length=40)
    personality: str = Field(max_length=80)
    talkativeness: int = Field(default=0, ge=-3, le=2)
    goal: str = Field(default="", max_length=60)    # 一句话目标，喂 quest_gen

class WorldSkeleton(BaseModel):
    world_name: str = Field(max_length=40)
    one_line: str = Field(max_length=120)
    style: str = Field(default="", max_length=40)
    player_goal: str = Field(default="", max_length=80)
    locations: list[LocationStub] = Field(min_length=1, max_length=4)
    npc_outline: list[NpcOutline] = Field(min_length=1, max_length=6)
    factions: list[str] = Field(default_factory=list, max_length=4)
```

### 2.2 MapSpec（LLM 产物，语义级）

```python
class DoorSpec(BaseModel):
    side: Literal["n", "s", "e", "w"]
    offset: int = 0        # n/s 时是 x，合法 1..width-2；e/w 时是 y，合法 1..height-2
    to_kind: Literal["room", "map"] = "room"
    to: str                # to_kind=room 时是 room_id；=map 时是 map_id
    kind: Literal["door", "arch", "stairs"] = "door"

class FurnitureSpec(BaseModel):
    kind: Literal["table", "chair", "bar", "bed", "shelf", "hearth",
                  "counter", "barrel", "crate", "lamp", "rug", "sign"]
    x: int
    y: int

class NpcSlot(BaseModel):
    char_id: str
    x: int
    y: int

class RoomSpec(BaseModel):
    room_id: str = Field(pattern=LOCAL_ID)
    name: str = Field(max_length=30)
    kind: Literal["hall", "kitchen", "back_room", "bedroom", "cellar",
                  "shop_floor", "alley", "yard", "other"] = "other"
    width: int = Field(ge=6, le=24)
    height: int = Field(ge=5, le=18)
    doors: list[DoorSpec] = Field(default_factory=list, max_length=4)
    furniture: list[FurnitureSpec] = Field(default_factory=list, max_length=12)
    npc_slots: list[NpcSlot] = Field(default_factory=list, max_length=6)

class SpawnSpec(BaseModel):
    room_id: str
    x: int
    y: int

class MapSpec(BaseModel):
    map_id: str = Field(pattern=LOCAL_ID)
    name: str = Field(max_length=30)
    theme: str = Field(default="village", max_length=30)
    tileset: str = "placeholder_village"
    rooms: list[RoomSpec] = Field(min_length=1, max_length=4)
    spawn: SpawnSpec
```

### 2.3 TileRoom（光栅化产物，确定性）

```python
class Portal(BaseModel):
    x: int
    y: int
    to_map: str
    to_room: str
    to_x: int
    to_y: int
    kind: Literal["door", "arch", "stairs"]

class TileLayer(BaseModel):
    name: Literal["floor", "wall", "detail", "collision"]
    width: int
    height: int
    cells: list[list[int]]          # cells[y][x]，0..255（见 §8.4 图集索引）

class TileRoom(BaseModel):
    map_id: str
    room_id: str
    name: str
    width: int
    height: int
    tile_size: int = 32
    tileset: str = "placeholder_village"
    layers: list[TileLayer]         # 固定 4 层：floor/wall/detail/collision
    portals: list[Portal] = []
    npc_spawns: list[NpcSlot] = []
    player_spawn: SpawnSpec | None = None   # 仅该地图出生房间有

class TileMap(BaseModel):
    map_id: str
    name: str
    tileset: str
    rooms: list[TileRoom]
```

### 2.4 CharacterSpec（组合 SikCard）

```python
class SpriteSpec(BaseModel):
    palette: list[str] = []          # 十六进制颜色，最多 3 个
    sheet: str = "placeholder_hero"
    facing: list[str] = ["s", "n", "e", "w"]

class CharacterSpec(BaseModel):
    card: SikCard                    # 复用现有角色卡 schema（含 meta.card_id）
    game_role: Literal["protagonist", "npc"] = "npc"
    world_role: str = Field(default="", max_length=40)
    sprite: SpriteSpec = SpriteSpec()
    stats: dict[str, int] = Field(default_factory=dict)   # M4 战斗预留
```

### 2.5 ItemSpec / QuestSpec / TriggerSpec

```python
class ItemSpec(BaseModel):
    item_id: str = Field(pattern=LOCAL_ID)
    name: str = Field(max_length=20)
    description: str = Field(default="", max_length=80)

class ObjectiveSpec(BaseModel):
    objective_id: str = Field(pattern=LOCAL_ID)
    kind: Literal["reach", "talk", "use", "fetch"]
    target_id: str                    # reach=room_id；talk=char_id；use="object:{kind}"；fetch=item_id
    count: int = Field(default=1, ge=1, le=99)

class QuestCondition(BaseModel):
    kind: Literal["quest_done", "has_item", "flag"]
    target_id: str
    count: int = Field(default=1, ge=1, le=99)   # has_item 用

class QuestReward(BaseModel):
    kind: Literal["item", "flag"]
    target_id: str
    count: int = Field(default=1, ge=1, le=99)

class QuestSpec(BaseModel):
    quest_id: str = Field(pattern=LOCAL_ID)
    title: str = Field(max_length=30)
    summary: str = Field(default="", max_length=100)
    giver_id: str                     # char_id
    objectives: list[ObjectiveSpec] = Field(min_length=1, max_length=4)
    preconditions: list[QuestCondition] = Field(default_factory=list, max_length=3)
    rewards: list[QuestReward] = Field(default_factory=list, max_length=3)
    auto_start: bool = False

class TriggerAction(BaseModel):
    kind: Literal["start_quest", "complete_objective", "give_item", "say",
                  "teleport", "set_flag"]
    target_id: str = ""               # 含义随 kind（见下表）
    value: str = ""                   # give_item: 数量；teleport: "x,y"；set_flag: 值
    text: str = Field(default="", max_length=200)  # say 用

class TriggerSpec(BaseModel):
    trigger_id: str = Field(pattern=LOCAL_ID)
    on: Literal["enter_room", "interact", "quest_start", "quest_done", "time_reach"]
    target_id: str = ""               # enter_room=room_id；interact="npc:{char_id}"/"object:{kind}"；
                                      # quest_start/quest_done=quest_id；time_reach 忽略
    at_min: int | None = None         # 仅 time_reach：story total_minutes >= at_min
    once: bool = True
    actions: list[TriggerAction] = Field(min_length=1, max_length=6)
```

`TriggerAction` 字段约定：

| kind | target_id | value | 说明 |
| --- | --- | --- | --- |
| start_quest | quest_id | — | 任务置 active，触发 quest_start |
| complete_objective | objective_id | — | 该目标进度置满并刷新（不再做检查，验收用的）；也可用于“剧情强制完成” |
| give_item | item_id | 数量（默认 1） | 入背包，随后刷新 fetch 目标 |
| say | “npc”或空 | — | `text` 为原样台词/旁白文本；target_id 非空时记 `target_id` 为说话人 |
| teleport | room_id | "x,y" | 把玩家传送到该房间坐标（需合法可走） |
| set_flag | flag 名 | 值 | flags[key]=value |

### 2.6 运行时视图与请求体

```python
Facing = Literal["n", "s", "e", "w"]

class PlayerPos(BaseModel):
    map_id: str
    room_id: str
    x: int
    y: int
    facing: Facing = "s"

class NpcPos(BaseModel):
    char_id: str
    map_id: str
    room_id: str
    x: int
    y: int

class QuestState(BaseModel):
    quest_id: str
    status: Literal["locked", "available", "active", "done", "failed"] = "locked"
    progress: dict[str, int] = {}

class GameState(BaseModel):
    session_id: str
    world_id: str
    player: PlayerPos
    npcs: list[NpcPos] = Field(default_factory=list)
    quests: list[QuestState] = Field(default_factory=list)
    inventory: dict[str, int] = Field(default_factory=dict)
    flags: dict[str, str] = Field(default_factory=dict)
    story_time: StoryTime
    ready: bool = True

class GameEvent(BaseModel):
    kind: Literal["npc_said", "narrative", "quest_update", "trigger_fired",
                  "item_gained", "teleport", "error"]
    text: str = ""
    target_id: str = ""
    quest_id: str = ""
    quest_status: str = ""
    trigger_id: str = ""
    item_id: str = ""
    qty: int = 0
    room_id: str = ""

class MoveIn(BaseModel):
    player: PlayerPos                 # 客户端的新位置（同房间可走格，或传送门落点）

class InteractIn(BaseModel):
    player: PlayerPos                 # 先同步位置，再做邻接校验

class GenerateIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    world_id: str | None = None       # 省略时自动生成 w_<hash8>
    seed: int | None = None
```

### 2.7 WorldBundle

```python
class WorldBundle(BaseModel):
    bundle_version: int = 1
    world_id: str
    name: str = ""
    prompt: str = ""
    skeleton: WorldSkeleton
    maps: list[MapSpec] = []
    characters: list[CharacterSpec] = []
    items: list[ItemSpec] = []
    quests: list[QuestSpec] = []
    triggers: list[TriggerSpec] = []
    generation: GenerationMeta = GenerationMeta()
    fingerprint: str = ""

def bundle_fingerprint(b: WorldBundle) -> str:
    body = b.model_dump(by_alias=True, mode="json")
    body.pop("fingerprint", None)
    body.pop("generation", None)
    return sha256(canonical_json(body))
```

---

## 3. 校验器与错误码

### 3.1 错误码（登记到 `src/core/exceptions.py`）

新增：`E_GAME_SCHEMA`、`E_GAME_REF`、`E_CHAR_MAIN`、`E_CHAR_ID_TAKEN`、`E_MAP_ROOM_COUNT`、`E_MAP_BOUNDS`、`E_MAP_DOOR`、`E_MAP_SPAWN`、`E_MAP_NPC_SLOT`、`E_QUEST_REF`、`E_QUEST_TARGET`、`E_QUEST_CYCLE`、`E_QUEST_DEADLOCK`、`E_TRIGGER_REF`、`E_WORLD_NOT_FOUND`、`E_MAP_NOT_FOUND`、`E_GAME_NOT_READY`、`E_MAP_BLOCKED`、`E_INTERACT_RANGE`、`E_QUEST_LOCKED`、`E_QUEST_TARGET`、`E_GEN_FAILED`、`E_GEN_INTERRUPTED`。全部保留现有命名风格。

### 3.2 校验规则（`game_service/validators.py`，纯代码）

`GameIssue{stage, code, path, message}`；`validate_bundle(bundle) -> list[GameIssue]`，空列表即通过。

| 错误码 | 检查 |
| --- | --- |
| E_GAME_SCHEMA | Pydantic 无法构造（结构/类型/长度/枚举/正则） |
| E_GAME_REF | 重复 id（rooms 跨地图全局、characters、items、quests、objectives 全局、triggers 全局）；引用缺失（见下各条） |
| E_CHAR_MAIN | 恰好 1 个 `game_role=lambda "protagonist"`，其 `card.meta.card_id` 的 tags 含 `主角`（或 `protagonist`/`player`，与现有 `_attach_card` 一致） |
| E_CHAR_ID_TAKEN | 提交前检查 `sik_card`：`card_id` 已被**其他世界**占用（已在同世界则允许覆盖） |
| E_MAP_ROOM_COUNT | maps 1..4；每图 rooms 1..4；每图恰好一个 spawn 房间 |
| E_MAP_BOUNDS | 房间 6..24 × 5..18；家具/槽位/出生点在室内（1..w-2 × 1..h-2）；门 offset 在墙圈合法位 |
| E_MAP_DOOR | 门目标存在（room/map）；每房 ≤4 门；门格不压家具/槽位/出生点；**从 spawn 房间沿有向门可达所有房间** |
| E_MAP_SPAWN | spawn 坐标为可走格（非墙、非家具、非门格，碰撞层为 0） |
| E_MAP_NPC_SLOT | npc_slot.char_id 存在且不是主角；每 NPC 只能出现在一个槽位；坐标合法 |
| E_QUEST_REF | `giver_id` 存在；objective/condition/reward 目标存在（item 在 items、quest 在 quests、char 在 characters、flag 任意字符串 ok、room 在 rooms、object kind 在全部家具 kind 中） |
| E_QUEST_TARGET | objective type 与 target 形态匹配（reach=room、talk=char、use=`object:{kind}`、fetch=item_id）；objective_id 全局唯一 |
| E_QUEST_CYCLE | preconditions 的 quest 依赖图有环 |
| E_QUEST_DEADLOCK | 至少有一个任务 `auto_start=True` 或 `preconditions` 为空（否则开局无任务可接）；quests 为空是合法的 |
| E_TRIGGER_REF | 触发 on/target 合法（enter_room→room；interact→`npc:{char}` 或 `object:{kind}`；quest_start/quest_done→quest；time_reach 必须 `at_min>=0`）；action 目标合法（quest/objective/item/room/坐标）；`teleport` 的 value 可解析且目标格可走 |

### 3.3 修复与降级协议

- 阶段：`skeleton` / `map:{map_id}` / `characters:{map_id}` / `quests`。
- 首跑后校验返回 issues；凡带 `stage` 的失败，**只重跑该 stage**：把原产物 JSON + 错误列表（`[{code, path, message}]`）喂给 `repair.j2`，要回同结构的修正版；每 stage 最多修 2 轮，全局最多 4 次修复调用。
- 仍失败 → 降级：
  - skeleton 失败：程序化默认骨架（单地图「无名酒馆」，2 房、2 NPC）。
  - map 失败：该地图用程序化默认单房（房间名=地点名，无门）。
  - characters 失败：由 `NpcOutline` 直接构造最小 `SikCard`（profile 由 name/identity/personality 拼，`talkativeness` 带入，`meta.card_id=char_id`），保证主角卡有 `主角` 标签。
  - quests 失败：丢弃 items/quests/triggers（校验允许空），仅保留骨架/地图/角色。
- `GenerationMeta.fallback_level`：0 全首过；1 经过修复；2 用到程序化兜底。

### 3.4 ID 冲突策略

- `sik_card.card_id` 是全局主键、`sha256` 也全局唯一。生成提交前：
  1. 对 bundle 内所有角色 id 加 `{world_id}__` 前缀并**同步改写**所有引用（npc_slots、npc_outline、giver_id、talk objective target_id、interact trigger target、say 不涉及 id）。
  2. 校验 `E_CHAR_ID_TAKEN`（其他世界已占用 → 加后缀 `_2` 再校验，最多 5 次；仍冲突则本阶段失败走降级）。
- 新 `sik_card.sha256` 由卡内容决定，同世界覆盖时旧卡被删除（`delete_card`），不会撞 UNIQUE。
- room/item/quest/trigger/objective id 仅在 bundle（及 game_* 表按 session 分区）作用域内，无需加前缀。

---

## 4. 生成管线

### 4.1 阶段与调用

| 段 | 输入 | 输出 | 调用 |
| --- | --- | --- | --- |
| Pass 1 | user prompt（+ 可选 world md 可复用的名称） | `WorldSkeleton` | `world_skeleton.j2` 1 次 |
| Pass 2a | skeleton + 某 location_stub | `MapSpec`（该图） | `map_gen.j2`，每个 location 1 次（≤4） |
| Pass 2b | skeleton + location_stub + 该地图已定 NPC outline | `list[CharacterSpec]`（该地图 NPC） | `character_gen.j2`，每个 location 1 次（≤4） |
| Pass 3 | skeleton + 各图摘要（rooms/char 名/家具 kind 列表） | `{items, quests, triggers}` | `quest_gen.j2` 1 次 |
| 校验/修复 | 见 §3.3 | 同上 | `repair.j2` ≤4 次 |

主角卡：Pass 2b 或 Pass 3？定为 **Pass 2b 里单独一次 `character_gen.j2` 生成主角 + 地点 NPC**（输出 list，其中恰有 1 个 `game_role="protagonist"`，`card.meta.tags` 必须含 `主角`）；若输出缺少主角，修复/降级时从 skeleton 生成一个默认主角卡（名「无名旅人」）。

所有任务文件：`src/llm/tasks/world_skeleton_task.py`、`map_gen_task.py`、`character_gen_task.py`、`quest_gen_task.py`、`repair_task.py`；模板：`src/llm/prompts/world_skeleton.j2`、`map_gen.j2`、`character_gen.j2`、`quest_gen.j2`、`repair.j2`。统一走 `chat_completion(..., response_format="json_object")` + `parse_json_lenient`；temperature：骨架/任务 0.7、地图 0.4、角色 0.6、修复 0.1。

### 4.2 Prompt 契约（JSON 输出）

- `world_skeleton.j2` → `{"world_name","one_line","style","player_goal","locations":[{location_id,name,kind,mood,npc_ids}],"npc_outline":[{char_id,name,identity,personality,talkativeness,goal}],"factions":[...]}`
  - 变量：`{{ prompt }}`；要求：locations 1–4（含 tavern 优先）、npc 1–6、id 小写英文下划线、同批 id 唯一、世界名 ≤20 字。
- `map_gen.j2` → `MapSpec` JSON（rooms 1–4，每房只给语义：门方向/连接、家具、npc_slots（该地点 npc 放位）、spawn）。
  - 变量：`{{ skeleton }}`、`{{ location }}`、`{{ npc_ids }}`；要求：房宽高 8–16/6–12 推荐不超过上限；门必须双向可达；spawn 在室内；不要写瓦片。
- `character_gen.j2` → `{"characters":[CharacterSpec...]}`；变量：`{{ skeleton }}`、`{{ location }}`、`{{ npc_outline }}`；要求：主角卡 1（`game_role=protagonist`，tags 含「主角」），其余与 npc_outline 一一对应；`card.meta.card_id == npc_outline.char_id`；`schema="sik-character"`, `schema_version="1.0"`；profile 各字段非空且短。
- `quest_gen.j2` → `{"items":[...],"quests":[...],"triggers":[...]}`；变量：`{{ skeleton }}`、`{{ maps_summary }}`、`{{ characters_summary }}`；要求：1–3 任务，首个任务 giver=主角首遇 NPC 且 auto_start 可空（由 preconditions 空保证可接），目标 1–4 个（至少 1 个 reach 或 talk），触发器 ≤8 个，引用必须存在；`say` 文本 ≤80 字。
- `repair.j2` → 变量 `{{ stage }}`、`{{ artifact }}`、`{{ errors }}`、`{{ schema_hint }}`；只输出修正后的该 stage JSON。

### 4.3 生成 job 协议

- `POST /api/worlds/generate` → 202 `{job_id, status:"queued"}`。服务端 `worldgen_service.start_generation(prompt, world_id?, seed?, profile?)`：建 job 行（status=queued）→ `asyncio.create_task` 跑管线（单 worker，无需队列）。
- `GET /api/worlds/jobs/{job_id}` → `{job_id, status, stage, progress, message, world_id, error}`；status ∈ `queued|running|done|failed`；progress 0–100；stage 表：`skeleton(10) → maps(15–45) → characters(45–65) → quests(65–80) → validate(80–95) → commit(95–100)`。
- done 时 `world_id` 必填；failed 时 `error` 为中文说明 + `error_code`。
- 启动时把上次 `running/queued` 的 job 标为 `failed(E_GEN_INTERRUPTED)`（单 worker 重启清扫）。
- 并发：同一时刻只允许一个 running job；再来一个直接 409 `E_GEN_BUSY`（新增错误码，加入 §3.1）。

### 4.4 落盘（commit 阶段，事务性尽量强）

1. 删除该 world_id 旧 bundle 行与旧卡（若重新生成已有世界）；
2. 写 `data/worlds/<world_id>/world_bundle.json`（canonical JSON，换行结尾）；
3. 写 `data/worlds/<world_id>/cards/{char_id}.sik`（`pack(card)`）与 `sik-cards/<world_id>/{char_id}.json`；
4. 更新 `world.json`：`name/world_name`、`style`、`default_scene = f"{world_name} · {first_map_name}"`、`demo_cards = [所有 char_id]`、`generated: true`、`bundle_version: 1`（保留未知键）；
5. 写 `data/worlds/<world_id>/01-世界概览.md`（`## 世界名称`、一句话、`## 地图` 列表、`## 人物` 列表；都能被现有 WorldService 解析）；
6. DB：`world_bundle` upsert + `sik_card` upsert（走现有 SikRepo；`world_id` 字段用该世界）。
7. 失败回滚：世界目录保留（便于排查）；DB 事务回滚；job `failed`。

### 4.5 `world.sik` 导出/导入

复用 `sik_service/service.py` 容器（`SIKK…KISS`、20 字节索引、CRC32+SHA256、zlib）：
- 新增块类型：`0x20`=`world_skeleton`（zlib JSON）、`0x21`=`maps`（TileMap[]，已光栅化）、`0x22`=`quests`（items+quests+triggers JSON）、`0x23`=`characters`（`list[SikCard]` JSON）、`0x24`=`meta`（`{world_id,name,style,generated,bundle_version,generation}`）。
- `GET /api/worlds/{world_id}/export` → 下载 `<world_id>.sik`；`POST /api/worlds/import`（multipart，新世界自动建目录；同名世界冲突 `E_WORLD_CONFLICT` 或 `overwrite=true`）。导入时重建 `world_bundle.json`、cards、`world.json`、`01-世界概览.md` 并做校验（校验不过 `E_GAME_SCHEMA` 拒绝）。
- 容器内 `characters` 块为组合模型中的 `card` 列表；`CharacterSpec` 的其余字段（game_role/sprite/world_role/stats）放在 `world_bundle.json` 的 `characters` 里（`world.sik` 的 `quests` 块也可带 `chars_meta`，实现时定：见 §6.2 备注）。

---

## 5. 运行时设计

### 5.1 懒初始化：`game_service.ensure_session_state(session_id, branch_id="main")`

1. 读 session；若 `game_player` 已有行 → 直接返回现有状态。
2. 读 `world_bundle`；无 → 抛 `E_GAME_NOT_READY`（前端说明该世界未生成）。
3. player 位置 = 第一张 map 的 `spawn`（map 顺序按 `WorldBundle.maps[0]`，`spawn.room_id/x/y`、facing="s"）。
4. npc 位置 = 各 map 房间的 `npc_slots`（跳过主角）；每个 NPC 写一行 `game_npc_pos`。
5. quests：全部写成 `locked`/`available`/`active`（`auto_start=True` → active；`preconditions` 为空或已满足 → available；否则 locked）。不触发 `quest_start` 触发器（D7）。
6. 写 `area_graph`：对每张 map 生成 `AreaGraph(location_id=f"{world_id}/{map_id}", graph_version=1, areas=[room: area_id=room_id,name=room name], adjacency=每扇门一条 from→to 边，hear_cost: door/arch=1、stairs=2, default_area=spawn 房间)`；若已有 graph（graph_version≥1）跳过。
7. 同步 `character_area`：主角 area_id = 出生房间；每个 NPC area_id = 其槽位房间。
8. 返回 `GameState`。

> 位置校验：任何 `/move`、`/interact` 进入前先 ensure。

### 5.2 移动

`POST /api/sessions/{sid}/move`，body `MoveIn{player: PlayerPos}`。处理：

1. `ensure`；取当前 state。
2. 校验 `player.room_id` 属于 `player.map_id` 且该 map 存在。
3. 如果 `room_id` 与当前相同：
   - 校验坐标在房间内、碰撞层 `cells[y][x]==0`（非墙/非家具）；不可进出非相邻（客户端逐格走，服务端只看终点）。
   - 若该步落在传送门格：**不**在这里处理（客户端下一步会换房）；允许位置停留在门格。
4. 如果 `room_id` 不同（跨房/跨图）：
   - 在旧房间找 portal：`to_map==player.map_id && to_room==player.room_id` 且 `|(portal.to_x,portal.to_y)-(player.x,player.y)| ≤ 1`；并校验客户端确实站在门附近（旧位置到 portal 源格曼哈顿 ≤2，或旧位置就在门格上）。
   - 校验新位置可走（碰撞层 0）。
   - 应用后触发 `enter_room`（对 `room_id`）+ reach 目标检查 + 通用周期（§5.4）。
5. 更新 player 行；同步主角 `character_area`（= room_id）与 NPC 若在房间？不，NPC 不随玩家动。
6. 返回 `{events, game_state}`；非法 → `E_MAP_BLOCKED` / `E_MAP_NOT_FOUND` / `E_INTERACT_RANGE` 等。

> 同房间内的格间移动由客户端直接算（碰撞用 TileRoom.layers）；客户端只在（a）踩传送门切房（b）即将按 E 交互（c）进入页面初始化后第一次移动前，调 `/move` 同步。

### 5.3 交互

`POST /api/sessions/{sid}/interact`，body `InteractIn{player}`。服务端推导目标（D4）：

1. `ensure`；先把 `player` 写入状态（同 §5.2 校验房间/坐标，不允许跨房——跨房请先 move）。
2. 取正前方格 `(x+dx, y+dy)`（facing 对应 dx,dy）：
   - 该格有 NPC → target=`npc:{char_id}`
   - 该格有家具（取该格 furniture 的 kind）→ target=`object:{kind}`
3. 否则按顺序找四邻格中的 NPC，再找四邻格中的家具；都没有 → `E_INTERACT_RANGE`。
4. 处理：
   - talk 目标（`npc`）：对该 NPC 的所有 active 任务 `talk` 目标 +1；
   - use 目标（`object:{kind}`）：该 kind 的 `use` 目标 +1；
   - 处理 `interact` 触发器（target 精确等于上述 target 字符串）；
   - 刷新任务（§5.5，可能触发 quest_done 触发器等，见 §5.4 顺序）；
5. 若 target 是 NPC 且（M2 之后）有对话需求：调用 `NarrativeService.produce_dialogue(session_id, target_char_id, map_id, map_name, ...)`，把其 `segments` 一起返回给前端对话框；M0 无 LLM：返回一个 `narrative` 事件 `（{name}看了你一眼）` 作为占位。
6. 返回 `{events, segments?: [...], game_state, target: {kind, id}}`。

### 5.4 触发器/目标处理顺序（固定，可测）

一次行动（move / interact / accept / 完成）后执行 `_settle(state, action_ctx)`：

```
pending = [action_ctx]                      # 例如 {"on":"interact","target_id":"npc:hog", ...}
guard = 0
while pending and guard < 16:               # 迭代上限，防环
    guard += 1
    ctx = pending.pop(0)
    1) 直接目标推进：按 ctx 更新 objective.progress
    2) 任务状态刷新：进行中的任务若目标全完成 → done(奖励入账) → 生成 quest_done ctx
    3) 触发器：
       - 先按 on 匹配（interact/enter_room/quest_start/quest_done 按触发时机）
       - time_reach 仅在"读状态/交互后"统一结算：at_min <= story_time_total 且未触发
       触发顺序：先按 ctx 到达；多个候选按 (once 升序? 不) → 按 trigger_id 字典序
       执行 actions：按 actions 数组顺序；每 action 可能产生新 ctx（start_quest → quest_start；give_item → check fetch）
       fired 标记：once=True 的写 fire_count=1；once=False 每次满足都触发（但每轮 settle 对同一 trigger 只执行一次，防爆）
    4) 任务可接状态刷新：locked 且 preconditions 满足 → available
        （不自动接取；玩家需 accept）
```

- 目标进度规则：`reach` 在进入该房间（含初始 ensure 后第一次 move/interact 前的进入？不含初始 ensure，避免开局白给）时 +1，count 取 1（进入即完成）；`talk` 每次 interact 该 NPC +1；`use` 每次 interact 该家具 kind +1；`fetch` 由 `inventory[item_id]` 刷新，progress=min(qty,count)。
- `complete_objective` 直接把 progress 置 count 并刷新。
- 玩家在房间里与 NPC 的「对话」不自动推进任务之外的事（对话本身是叙事，任务进展靠 talk 交互）。

### 5.5 任务状态机

- 状态：`locked` →（preconditions 满足）`available` →（玩家 `POST /quests/{id}/accept`）`active` →（全部目标达成）`done`；失败状态预留 `failed`（M3 可选）。
- 接受：`E_QUEST_LOCKED`（不是 available）；`E_QUEST_TARGET` 目标不存在（理论校验期已挡）。
- 奖励在 done 时发放：`item` → inventory +count；`flag` → flags 置 "1"。
- 事件：状态变化统一生成 `GameEvent(kind="quest_update", quest_id, quest_status, text="任务《…》更新")`。

### 5.6 对话接入 `produce_dialogue`（M2）

```python
async def produce_dialogue(
    self,
    session_id: str,
    target_char_id: str,
    *,
    map_id: str,             # 当前地图
    map_name: str,           # 场景显示名（= scene）
    location_id: str,        # space 图键：f"{world_id}/{map_id}"
    profile=None,
    branch_id: str = "main",
) -> dict
```

流程（复用 `produce_turn` 内部的可抽取部分 `_run_rounds`）：

1. 读 session/states；**不估时、不 advance**；`story_time` 不变。
2. `commit_turn(..., duration_min=0, action_type="交谈", scene=map_name)` 落 0 分钟节点。
3. 上下文：hot_text + take_rumors（与 turn 同）+ events_text + world hits（`load_core/search` 用 map_name/场景）。
4. `select_candidates` 正常选；**强制**把 `target_char_id` 的 npc_state 加入本回合候选（先按原逻辑选，若目标不在候选则追加为 speaker，即使分数低）。目标必须在 `states` 中（否则 `E_QUEST_TARGET`）。
5. 跑 1 轮（mode 相当于 player 的单轮）；生成 narrative+speech、控制、落库（**不**加玩家片段：`user_input` 用内部提示 `（与 {name} 交谈）` 仅进 prompt 用，不存玩家片段）；touch_speakers、space 更新、`_update_growth`、`_scan_entities`、`age_events`、`maybe_reset_on_long_jump`、`snapshots.capture`。
6. 返回与 turn 同 shape 的 dict：`duration_min=0`, `duration_source="dialogue"`, `action_type="交谈"`, `target_char_id=...`, `segments` 等；不写 `duration_note`；`game_service` 把 segments 透传给前端对话框。
7. 抛错：目标不存在 → `E_QUEST_TARGET`（与游戏交互同码）；无空间图时与 turn 相同走 `default_graph`。

> 实现注意：`produce_turn` 中「玩家片段前置、时间推进、玩家输入」要抽成参数，别复制 800 行；建议重构为 `_run_rounds(..., *, user_input, mode, scene, location_id, segments_prefix, fixed_speakers)`，turn 与 dialogue 共用。

### 5.7 存档与分叉

- `NodeSnapshot` 新增字段：`game_state: dict | None = None`（存 `GameState.model_dump(mode="json")` + `bundle_fingerprint`）。
- `SnapshotService.capture` 若注入 `game_repo`：捕获当前 `game_state`（懒 ensure 后读；无 bundle 则 None）。缺失的 game 行按 state 内容补写（MVP 不做增量 diff）。
- `fork`：复制 5 张 game 表（player/npc_pos/quest/trigger/inventory）到新 session（按 `GameState` 重写）。
- `rewind(replay)`：把 5 张表恢复为该节点 snapshot 的 game_state。
- 无 `game_repo` 时完全走旧逻辑（旧测试构造不需改）。

### 5.8 与既有引擎桥接

- **AreaGraph**：每张 map 在 ensure 时确定性写入（§5.1-6）；`_prepare_space` 发现已有 graph 直接用，不再调 LLM。`location_id = f"{world_id}/{map_id}"`；`produce_turn`/`produce_dialogue` 新增可选 `location_id` 参数（默认 None → 用 scene），需把 `_prepare_space` 的 location_id 参数透传（`produce_turn` 内部当前用 `location_id = (scene or default).strip()`，改为 `location_id = (location_id or scene or default).strip()`）。
- **character_area**：`game_service` 在玩家换房/初始化、交互移动 NPC（M3）时调用 `space.update_area/restore_areas` 同步。
- **scene 显示名**：`f"{world_name} · {map_name}"`；`world.json.default_scene` 写 `f"{world_name} · {first_map_name}"`（与 ensure 后 `scene` 一致，保证文字模式 /turn 的默认场景就是第一张地图，area graph 命中）。
- **会话创建**：沿用 `POST /api/sessions`：`demo_cards=world.json 的 demo_cards` 可覆盖；主角卡有 `主角` tag 自动设 protagonist_id；`_ensure_world` 已允许已生成世界。
- **实体扫描/角色成长**：`produce_dialogue` 与 `/turn` 共用（game 新增人物照常进会话角色池；game 的 `game_npc_pos` 对新增 NPC 不自动加位置——M3 里处理，文档注明）。
- **WorldBookView / `/api/worlds`**：输出增加 `has_game`（有 world_bundle 即 true）与 `generated`（world.json 的 generated）；`GET /api/worlds/{wid}/bundle` 与 `/maps/{map_id}` 新增。

---

## 6. 存储与打包

### 6.1 migration `0006_game_runtime.sql`（9 张表）

```sql
CREATE TABLE IF NOT EXISTS world_bundle (
  world_id      TEXT PRIMARY KEY,
  bundle_version INTEGER NOT NULL DEFAULT 1,
  bundle_json   TEXT NOT NULL,          -- WorldBundle canonical JSON
  fingerprint   TEXT NOT NULL,
  created_at    TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS map_scene (
  world_id  TEXT NOT NULL,
  map_id    TEXT NOT NULL,
  map_json  TEXT NOT NULL,              -- TileMap canonical JSON
  PRIMARY KEY (world_id, map_id)
);

CREATE TABLE IF NOT EXISTS game_player (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  map_id     TEXT NOT NULL,
  room_id    TEXT NOT NULL,
  x          INTEGER NOT NULL,
  y          INTEGER NOT NULL,
  facing     TEXT NOT NULL DEFAULT 's',
  updated_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (session_id, branch_id)
);

CREATE TABLE IF NOT EXISTS game_npc_pos (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  char_id    TEXT NOT NULL,
  map_id     TEXT NOT NULL,
  room_id    TEXT NOT NULL,
  x          INTEGER NOT NULL,
  y          INTEGER NOT NULL,
  PRIMARY KEY (session_id, branch_id, char_id)
);

CREATE TABLE IF NOT EXISTS game_quest (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  quest_id   TEXT NOT NULL,
  status     TEXT NOT NULL DEFAULT 'locked',
  progress_json TEXT NOT NULL DEFAULT '{}',
  PRIMARY KEY (session_id, branch_id, quest_id)
);

CREATE TABLE IF NOT EXISTS game_trigger (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  trigger_id TEXT NOT NULL,
  fired      INTEGER NOT NULL DEFAULT 0,
  fire_count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (session_id, branch_id, trigger_id)
);

CREATE TABLE IF NOT EXISTS game_inventory (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  item_id    TEXT NOT NULL,
  qty        INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (session_id, branch_id, item_id)
);

CREATE TABLE IF NOT EXISTS worldgen_job (
  job_id     TEXT PRIMARY KEY,
  status     TEXT NOT NULL DEFAULT 'queued',
  stage      TEXT NOT NULL DEFAULT 'queued',
  progress   INTEGER NOT NULL DEFAULT 0,
  message    TEXT NOT NULL DEFAULT '',
  world_id   TEXT,
  prompt     TEXT NOT NULL,
  error_code TEXT,
  error      TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
```

```sql
CREATE TABLE IF NOT EXISTS game_flag (
  session_id TEXT NOT NULL,
  branch_id  TEXT NOT NULL DEFAULT 'main',
  key        TEXT NOT NULL,
  value      TEXT NOT NULL DEFAULT '1',
  PRIMARY KEY (session_id, branch_id, key)
);
```

> 表数：`world_bundle`、`map_scene`、`game_player`、`game_npc_pos`、`game_quest`、`game_trigger`、`game_inventory`、`game_flag`、`worldgen_job` = **9 张**。

`sqlite_game_repo.py` 方法（按需）：
`save_bundle/get_bundle/has_bundle/list_bundle_worlds`、`save_map/get_map/list_maps`、`ensure_player/get_player/set_player`、`list_npcs/upsert_npc_pos/delete_npc_pos`、`list_quests/upsert_quest`、`list_triggers/upsert_trigger`、`list_inventory/upsert_inventory`、`list_flags/upsert_flag`、`create_job/update_job/get_job/latest_running_job/fail_stale_jobs`、`snapshot_state/restore_state/copy_state(from_sid,to_sid,branch)`。

### 6.2 `world.sik` 容器备注

§4.5 已列块类型。补充：`characters` 块存 `SikCard[]`（用于导入时可直接重建卡）；`CharacterSpec` 的 `game_role/sprite/world_role/stats` 放 `quests` 块之外的 `0x25`=`spec_extras` 或统一放 `meta`；定案：**新增 `0x25`=`char_meta`（`{char_id: {game_role, world_role, sprite, stats}}`）**。容器顶点字段复用现有 12 字节头/索引格式。指纹用 `bundle_fingerprint`。

### 6.3 目录约定

```
data/worlds/<world_id>/
  world.json                # 现有 + generated / bundle_version
  world_bundle.json         # WorldBundle canonical JSON（源真值；DB 为索引/加速）
  01-世界概览.md            # 生成的可读摘要（WorldService 可解析）
  cards/<char_id>.sik       # 角色卡（仅生成角色；主角卡同样）
  01-…md                    # 手写世界可继续仅有 md，无 bundle → 非游戏世界
sik-cards/<world_id>/<char_id>.json   # 卡 JSON 原文件（现有约定）
```

- 手写世界（demo/greyhaven）**没有** `world_bundle.json` → 不在像素模式，其余功能不受影响。
- `world_bundle.json` 是生成物的源真值；DB `world_bundle` 表存一份索引副本（JSON 同样内容），读路径优先文件、DB 兜底（实现时定：**DB 为准、文件同步写**，避免不一致；设计选 DB 为准，`POST /api/worlds/{wid}/import` 从文件重建 DB）。

### 6.4 事务边界

- 写路径沿用 `core/db.write_session`（单写者）；ensure 的初始化写多表用一个 write_session 包裹；commit 阶段（worldgen）同样。

---

## 7. API 契约（新增/修改）

| 方法 | 路径 | 请求 | 响应 |
| --- | --- | --- | --- |
| POST | `/api/worlds/generate` | `GenerateIn{prompt, world_id?, seed?}` | 202 `{job_id, status}`；409 `E_GEN_BUSY` |
| GET | `/api/worlds/jobs/{job_id}` | — | `{job_id, status, stage, progress, message, world_id, error, error_code}` |
| GET | `/api/worlds` | — | 现有字段 + `has_game: bool`, `generated: bool` |
| GET | `/api/worlds/{world_id}/bundle` | — | `WorldBundle`；无 → 404 `E_WORLD_NOT_FOUND`/`E_GAME_NOT_READY` |
| GET | `/api/worlds/{world_id}/maps/{map_id}` | — | `TileMap`；无 → 404 `E_MAP_NOT_FOUND` |
| GET | `/api/worlds/{world_id}/export` | — | `application/octet-stream` `<world_id>.sik` |
| POST | `/api/worlds/import` | multipart `file` + form `overwrite?` | `{ok, world_id, name, has_game}` |
| GET | `/api/sessions/{sid}/game` | — | `GameState`（懒初始化；无 bundle → 409 `E_GAME_NOT_READY`） |
| POST | `/api/sessions/{sid}/move` | `MoveIn{player}` | `{ok, events: GameEvent[], game_state}` |
| POST | `/api/sessions/{sid}/interact` | `InteractIn{player}` | `{ok, events, segments?, target, game_state}` |
| POST | `/api/sessions/{sid}/quests/{quest_id}/accept` | — | `{ok, events, game_state}` |

- 错误统一走现有 `AppError`；新错误码见 §3.1。
- `/turn`、`/tick` 的 turn result 不变，仅 `duration_source` 枚举多 `"dialogue"`（前端类型同步）。
- 现有 `/api/sessions` 创建仍不带 game 参数；`default_scene` 的值由生成写入 `world.json`。
- WS：M2 可选给 `game_service` 发 `game_update` 广播，M0 不用。

---

## 8. 前端设计

### 8.1 路由与入口

- 新路由 `/session/:id/pixel` → `modules/pixel/PixelView.vue`；路由组件用 `() => import(...)`（懒加载；Phaser 作为其子依赖进独立 chunk）。
- 入口：`PlayView.vue` 头部按钮「像素模式」（仅世界 `has_game` 为 true 时显示；数据来自 `GET /api/worlds` 的 has_game，story/session 可选带 `has_game`）。
- 新会话：沿用 `NewSessionDialog`（会列出生成世界的卡）；不强制选「主角」卡（若未选主角卡，会话 protagonist_id 仍为 "player"，像素模式以 `game_state` 的 player 为准，不依赖 protagonist_id）。

### 8.2 store 与 API

`api/endpoints/game.ts`：
```ts
export interface GamePlayerPos { map_id: string; room_id: string; x: number; y: number; facing: 'n'|'s'|'e'|'w' }
export interface GameNpcPos { char_id: string; map_id: string; room_id: string; x: number; y: number }
export interface QuestState { quest_id: string; status: 'locked'|'available'|'active'|'done'|'failed'; progress: Record<string, number> }
export interface GameState { session_id: string; world_id: string; player: GamePlayerPos; npcs: GameNpcPos[];
  quests: QuestState[]; inventory: Record<string, number>; flags: Record<string, string>; story_time: { total_minutes: number }; ready: boolean }
export interface GameEvent { kind: string; text: string; target_id: string; quest_id: string; quest_status: string;
  trigger_id: string; item_id: string; qty: number; room_id: string }
export interface TileRoom { map_id: string; room_id: string; name: string; width: number; height: number; tile_size: number;
  tileset: string; layers: { name: string; width: number; height: number; cells: number[][] }[];
  portals: { x:number; y:number; to_map:string; to_room:string; to_x:number; to_y:number; kind:string }[];
  npc_spawns: { char_id: string; x: number; y: number }[]; player_spawn: { room_id:string; x:number; y:number } | null }
api: getGame(sid), move(sid, pos), interact(sid, pos), acceptQuest(sid, questId), getBundle(worldId), getMap(worldId, mapId), generateWorld(body), getJob(jobId)
```

`stores/game.ts`（Pinia，仅状态 + 调用 API，不存渲染对象）：
- state：`sessionId`、`state: GameState | null`、`bundle: WorldBundle | null`、`rooms: Record<string, TileRoom>`（按 room_id 缓存）、`events: GameEvent[]`、`busy`、`error`、`dialogue: Segment[]`、`dialogueOpen`。
- actions：`ensure(sessionId)`（GET /game → 若无 bundle 或 409 则标记 notReady）、`loadRoom(mapId, roomId)`、`moveTo(pos)`、`interact()`、`acceptQuest(id)`、`closeDialogue()`。
- 切换位置后：若 `state.player.room_id` 改变 → `loadRoom` 拉新房间瓦片。

### 8.3 组件与 Phaser

`modules/pixel/`：
- `PixelView.vue`：布局：`GameCanvas` 占主区 960×540（等比缩放适配）；右上 `GameHud`（时间/金币?/任务提示），右侧或浮层 `QuestLog`、`InventoryPanel`；底部 `DialogBox`（复用 `SpeechBubble`/`NarrativeBlock` 风格）；顶部返回文字模式链接、`世界名 · 当前地图 · 当前房间`。
- `components/GameCanvas.vue`：创建/销毁 Phaser.Game（`onMounted` 懒 `import('phaser')` → `new Phaser.Game({type: Phaser.AUTO, width: 960, height: 540, scene: [RoomScene], parent: el})`）；props：`room: TileRoom`、`npcs`、`player`、`walkable`；emit：`request-move(pos)`（仅当跨房传送/同步）、`request-interact`、`position-change`（本地状态更新用于 HUD/交互提示）。
- `scenes/RoomScene.ts`（可放 `components/pixelScene.ts` 单文件）：`create()` 解析房间 4 层，floor/wall/detail 用 tileset 图集铺 32px tile（16px 源图 ×2 缩放）；`collision` 决定可走；玩家/ NPC 精灵（`character.png` 16×24 ×2，4 方向×2 帧，`setTint` 按 `palette` 染色）；键盘 WASD/方向键逐格移动（移动间隔 ≈140ms，先查碰撞；踩到 portal 格 → 发 `request-move` 切房并 `scene.restart`）；`E`/`Enter`/`Space` → `request-interact`（向前一格高亮提示）；相机跟随；`Esc` 关对话框。
- `DialogBox.vue`：显示 `segments`（narrative 段 / speech 气泡，复用现有样式类，逐字回放复用现有节拍常量或抽 `useTypewriter`）；输入框发送：调用现有 `story` store 的 `send(text)` 或直接 `sessionApi.turn(sid, { input, scene: mapName })`（设计选后者：像素模式不依赖 story store；发送完把返回 segments 也 append 到 DialogBox，并刷新 `game` store 状态因为 `/turn` 可能触发实体/时间变化）。
- `GameHud.vue`：当前时间标签（`story_time.total_minutes` 换算 `第N天 HH:MM`，复用 `clockLabel` 可抽到 `utils/time.ts`）、当前房间名、快捷提示「E 交互 · Esc 关闭」。
- `QuestLog.vue`：按 status 排序展示（进行的在前），目标进度条（progress/count 来自 bundle 的 quests 定义——需 `bundle`），可接任务带「接受」按钮 → `acceptQuest`。
- `InventoryPanel.vue`：`inventory` 字典 → 名称（从 bundle.items 映射）+数量。
- `WorldBookView.vue` 增加「生成新世界」面板：prompt textarea、生成按钮；job 轮询（progress 条）；成功后刷新世界列表/跳转世界书。

### 8.4 占位资产规格（`sik-backend/scripts/make_placeholder_assets.py`）

标准库 `zlib` + `struct` 直接写 PNG（无 Pillow 依赖）：

- `tileset_village.png`：16×16 源瓦片 × 8 列 × 3 行 = 128×48 px；索引（= 图集格序，行优先）：
  0 floor_wood、1 floor_stone、2 floor_dirt、3 wall、4 wall_top、5 door、6 arch、7 stairs、
  8 table、9 chair、10 bar、11 bed、12 shelf、13 hearth、14 counter、15 barrel、
  16 crate、17 lamp、18 rug、19 sign、20 window、21 void（全透明/黑）。
- `character.png`：16×24 帧 × 2 帧 × 4 方向（行序 s,n,e,w）= 32×96 px；白色底图供 `setTint(palette[0])` 染色（或直接按调色板出 4 张，M1 再定；M0 用白图 + tint）。
- 输出到 `sik-frontend/public/assets/pixel/`；`vite` 静态资源直接引用 `/assets/pixel/tileset_village.png`。脚本可重复运行（覆盖）。

### 8.5 生成面板 UX

- 输入 prompt（例：「雨夜的断桨酒馆，老板欠着高利贷，有个佣兵在等雇主」；max 2000）；
- 点击生成 → 显示 job 进度（阶段文案中文：构思世界/画地图/安排人物/写任务/校验/落盘）；
- 完成 → toast「世界《…》已生成，去世界书查看」+ 列表刷新；
- 失败 → 显示 `error`（含是否已降级）。

---

## 9. 里程碑与任务拆解

### M0 契约 + 校验 + 程序化世界 + 能走（约 1 周，细化）

| 步 | 文件 | 内容 | 单测 |
| --- | --- | --- | --- |
| 0-1 | `src/core/schemas/game.py` | §2 全部契约 + `bundle_fingerprint` + `DurationSource` 加 "dialogue" | `tests/test_game_schema.py` ≥10：构造/拒绝越界/枚举/指纹稳定 |
| 0-2 | `src/services/game_service/validators.py` | `GameIssue`、`validate_bundle`（§3.2 全部规则） | `tests/test_game_validators.py` ≥15：每条 E_* 至少一例 + 合法 bundle 通过 |
| 0-3 | `src/services/game_service/raster.py` | `rasterize_map(map: MapSpec) -> TileMap`：4 层瓦片、墙圈、门格、家具、槽位、出生点、Portal 目标落点 | `tests/test_game_raster.py` ≥8：尺寸、墙圈、门位、碰撞、落点、往返门 |
| 0-4 | `src/services/game_service/procedural.py` | `procedural_default_bundle(world_id, seed=1) -> WorldBundle`：1 图 2 房（hall+kitchen）、2 NPC 卡、1 item、1 quest（reach kitchen）、2 触发器；确定性（seed） | `tests/test_game_procedural.py` ≥4：过校验、确定性、指纹、改 seed 有差异 |
| 0-5 | `migrations/0006_game_runtime.sql` + `src/persistence/sqlite_game_repo.py` | §6.1 的 9 张表；repo 方法；`write_session` 事务 | `tests/test_game_db.py` ≥8：迁移幂等、读写回环、snapshot/restore/copy |
| 0-6 | `src/services/game_service/service.py` | ensure/move/interact/accept + 事件/任务/触发器/物品/flags/背包（§5）；无 LLM 占位交互事件 | `tests/test_game_runtime.py` ≥10：ensure 幂等、move 碰撞/传送、interact 目标推导、任务从接取到完成、触发器顺序、物品/背包/flag、time_reach |
| 0-7 | `src/api/routes/gameplay.py` + `main.py` + `di.py` | 路由：`/game`、`/move`、`/interact`、`/quests/{id}/accept`、`/worlds/{id}/bundle`、`/worlds/{id}/maps/{mid}`（生成/导出导入留 M1–M3） | `tests/test_game_routes.py` ≥4 |
| 0-8 | 前端：`api/endpoints/game.ts`、`stores/game.ts`、`modules/pixel/{PixelView.vue,components/GameCanvas.vue,components/RoomScene.ts,components/DialogBox.vue,components/GameHud.vue,components/QuestLog.vue,components/InventoryPanel.vue}`、router 注册 `/session/:id/pixel`、PlayView 按钮 | Phaser 懒加载、渲染/移动/碰撞/切房/交互/对话框/HUD/任务/背包 | `npm run build`；`%TEMP%` CDP 冒烟 + 截图 `shot-pixel-*.png`（含移动、切房、按 E、任务接取） |
| 0-9 | `scripts/make_placeholder_assets.py` + `sik-frontend/public/assets/pixel/*` | 占位 PNG（§8.4） | 运行脚本 + 资产非空校验 |
| 0-10 | README §3.5b/§3.6/§3.7 同步 | 新章节/接口/测试数 | — |

M0 验收：`pytest tests -q` 全绿（219 + 新增 ≥50 条）；在 demo 世界手写 bundle 之外，用 `procedural_default_bundle` 建一个 `generated_demo` 世界，打开会话 → `/pixel` → 能走、能撞墙、能进门切房、按 E 看到占位 NPC 文本、能接/完成任务；截图入库。

### M1 LLM 生成（+1 周）

- 5 个 task + 5 个 j2（§4.2）；`worldgen_service`（管线/修复/降级/job/落盘 §4）；`POST /api/worlds/generate`、`GET /api/worlds/jobs/{id}`；`WorldBookView` 生成面板；`GET /api/worlds` 加 `has_game/generated`；`world.json` 写 `generated/bundle_version`；`_describe_world`（现有）透出；世界创建后新建会话 `demo_cards` 自动挂卡。测试：任务解析单测（fake client）、管线校验/降级、job 状态机、落盘回环（真实临时目录）、`E_CHAR_ID_TAKEN` 路径；CDP 用 mock 生成 → 建会话 → 像素模式。
- `mock_adapter` 增加这些 task 的固定合法输出（用于测试/无 key 演示）。
- 降级到程序化世界仍须可通过校验。

### M2 任务运行时 + 对话（+1.5–2 周）

- `interact` 调 `produce_dialogue`（§5.6；先做 `produce_turn` 重构与测试保护）；`quest_gen` 产物已在 M1 有，但 M2 补完整状态机/触发器（M0 已做最小版，M2 补全 `complete_objective`/`teleport`/`time_reach`/`say` 文本来源与事件）。`POST /quests/{id}/accept` 前端按钮。触发器 `quest_start/quest_done`。快照含 game_state（§5.7）。
- 验收：与 NPC 按 E → 生成 1 轮对话并推进任务；时间不前进；fork/rewind 恢复位置/任务/背包。

### M3 稳定化与打包（+1 周）

- `world.sik` 导出/导入（§4.5/§6.2）；`time_reach` 懒结算在 `/game` 读时触发；`WorldBookView` 里的世界导出/导入按钮；重生成世界覆盖；`E_GEN_*` 中断清扫；README/文档；CDP 全链路。

### M4+（预留）

战斗/装备/技能、真实美术、世界派生、关卡编辑器、多人。

---

## 10. 测试计划

- 新增测试文件：`test_game_schema.py`、`test_game_validators.py`、`test_game_raster.py`、`test_game_procedural.py`、`test_game_db.py`、`test_game_runtime.py`、`test_game_routes.py`（M0）；`test_worldgen_tasks.py`、`test_worldgen_pipeline.py`、`test_worldgen_job.py`（M1）；`test_dialogue_runtime.py`、`test_game_snapshot.py`（M2）。
- 现有 219 条必须全绿；`NodeSnapshot`/`SnapshotService` 新增可选依赖须保持旧构造方式（`game_repo=None`）。
- 断言重点：校验错误码精确（code+path）；触发器顺序与 `once`；任务状态迁移；time_reach 边界（`at_min == story_time`）；位置校验拒绝；fork/rewind 后 `game_*` 表与 GameState 一致。
- CDP 验收脚本放 `%TEMP%`，截图入 `sik-doc/screenshots/shot-pixel-*.png`（M0 之后考虑入库 `tests/e2e`）。

---

## 11. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| `sik_card.card_id` 全局 UNIQUE 冲突 | §3.4 世界前缀 + 查重 + 后缀；同世界覆盖先删后建 |
| `area_graph` 以 `location_id` 全局存储，跨世界撞车 | 像素模式 key 固定为 `{world_id}/{map_id}`（D3）；旧文字模式没变 |
| LLM 生成的 map 过不了校验（门不可达/出生点被家具占） | 校验期报精确 path 修复；降级为单房默认图；错误码可读 |
| 生成延迟/超时（4 次 map/char + 1 次 quest + 修复） | 异步 job + 进度条；单 worker；失败降级；job 可中断清扫 |
| `produce_turn` 800 行重构引入回归 | 先抽 `_run_rounds` 并跑现有 219 + 新对话单测；新旧参数有默认值 |
| 占位美术观感 / Phaser 渲染细节 | 先保证能走/能切房/能交互；美术后置 M4 |
| 客户端权威位置被篡改 | 单人游玩；服务端仍校验坐标/碰撞/传送门/邻接；不开放公网 |
| 生成世界重生成覆盖已有会话 | 重生成已有 world_id 前提示会否影响进行中会话（M3 文档说明；暂允许） |
| `RoomSpec.kind` 拼写错 | 代码以枚举为准，生成 prompt 中列出合法值 |

---

## 12. 仍需你确认

1. **Q1 战斗不做**、**Q2 占位美术**、**Q4 不做编辑器**、**Q6 做 world.sik** 是否接受（若答案不同，M0 以外的计划会变）。
2. **M0 先做**（契约+校验+程序化世界+能走，不调 LLM）——按本方案，M0 约 1 周，期间不产生真实生成内容，但能最快看到像素原型。若希望直接上 M1（LLM 生成），可并作一个更长的里程碑。

---

## 附：与 v0.1 的章节对照

| v0.1 | v0.2 |
| --- | --- |
| §3 契约 | §2（重写，新增 ItemSpec/CharacterSpec 组合/GameState 细化） |
| §4 校验器 | §3 |
| §5 生成管线 | §4（含 job 协议、落盘、world.sik） |
| §6 运行时 | §5（含 `produce_dialogue`、触发器顺序、存档） |
| §7 存储 | §6（migration 0006、9 表） |
| §8 API | §7 |
| §9 前端 | §8 |
| §10 里程碑 | §9（M0 文件级任务表） |
| §11 测试 | §10 |
| §12 风险/未决 | §11 / §12 |
