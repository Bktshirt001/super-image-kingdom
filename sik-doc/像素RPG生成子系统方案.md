# 像素 RPG 生成子系统 · 设计方案（v0.1）

> 状态：**设计稿 · 待评审**（本文档不修改任何代码）
> **已定案并细化到开工粒度：见 `sik-doc/像素RPG生成子系统-详细设计-v0.2.md`**（v0.2 定案 Q1–Q6，并对契约/管线/运行时/存储/API/前端/M0 任务表做了展开；本文保留作 v0.1 背景稿）。
> 定位：在现有 SIK（叙事 Agent）之上，新增「**游戏运行时 + 世界生成管线**」，把它扩展为「按一句话要求生成可玩的像素 JRPG 关卡」的子系统。
> 沿袭 `SIK-项目设计方案.md` 的六条原则：规则/生成分离、契约优先、失败降级、配置驱动、内外隔离、瘦前端。

---

## 1. 目标与非目标

### 1.1 一句话目标

输入一句要求（例：「雨夜的断桨酒馆，老板欠着高利贷，有个佣兵在等雇主，还有一个行商在卖假香料」），系统产出：

```
世界束 WorldBundle = WorldSkeleton + MapSpec[] + CharacterSpec[] + QuestSpec[] + TriggerSpec[]
```

经过**代码校验**与**确定性光栅化**后，玩家能走进一个能走、能撞、能对话、能完成任务的像素酒馆；对话、时间、记忆、注意力、快照仍由 SIK 原有引擎驱动。

### 1.2 本期目标（M0–M3）

| 能力 | 说明 |
| --- | --- |
| 契约与校验 | 三份核心 spec（地图/角色/任务）+ 纯代码校验器 + 错误码 |
| 程序化世界 | 不调 LLM 也能产出一个合法可玩的世界束（默认酒馆） |
| LLM 生成 | 三阶段生成（骨架 → 地点/角色 → 任务）+ 修复循环 + 降级链 |
| 像素前端 | Phaser 3：瓦片渲染、走动、碰撞、传送门、交互提示、对话框、HUD、任务日志 |
| 世界包 | `world.sik` 容器（复用现有 `.sik` 打包实现）+ 生成元信息 |
| 存档集成 | 快照/fork/rewind 把游戏状态（位置/任务/触发器/物品）一并存取 |

### 1.3 非目标（本期不做，M4+ 预留）

- 战斗 / 技能 / 升级 / 装备（见 §12 未决问题 Q1）
- 生图式立绘与行走图（先用程序化占位像素图，Q2）
- 关卡编辑器 / 可视化事件编辑（M5）
- 多人 / 联机 / 服务器权威反作弊

### 1.4 与现有模块的关系

| 现有 | 新子系统里怎么用 |
| --- | --- |
| `space_service` 的**听觉图**（区域 + hear_cost） | **保留**：回答「谁听得见谁」，喂注意力打分。与新的网格地图是两套并行数据，通过 `location_id ↔ map_id` 关联，不互相替代 |
| 时间轴（剧情分钟、四层估时） | 世界时钟；移动/交互可消耗时间（M2 可选） |
| 记忆/事件/注意力/发言控制/编排 | 对话交互与触发器台词仍走原管线 |
| 快照 / fork / rewind | 扩展 `NodeSnapshot` 增加游戏状态，实现「读档/分叉」 |
| `.sik` 容器 | 复用于 `world.sik` 打包（新增块类型） |
| `.sik` 角色卡 | 作为 CharacterSpec 的子集，扩展 `stats`/`sprite`（M4） |
| 世界书 MD（`data/worlds/<id>/*.md`） | 作为生成约束（文风、地名、势力），生成器读取不修改 |
| 150 个后端单测 | 全保留；新增契约/校验/运行时单测 |

---

## 2. 总体架构

### 2.1 分层视图

```
┌─────────────────────────────────────────────────────────────────────┐
│  前端（Vue3 + TS）                                                    │
│    /          会话+世界列表   /session/:id  文字模式（现有）             │
│    /session/:id/pixel  像素模式（Phaser 3 画布 + 对话框 + HUD + 任务日志）│
└──────────────────────────────┬──────────────────────────────────────┘
                               │ REST + WebSocket
┌──────────────────────────────▼──────────────────────────────────────┐
│  API 层（FastAPI）  路由校验 / WS 推送（不含业务逻辑）                   │
├──────────────────────────────────────────────────────────────────────┤
│  生成层 worldgen_service        运行时层 game_service                  │
│   ├ 骨架 → 地点/角色 → 任务       ├ 位置/移动/碰撞查询                    │
│   ├ 校验（纯函数）                 ├ 交互 -> 触发器 -> 任务状态机          │
│   ├ 修复循环（≤2 轮）              ├ 事件产出（结构化 GameEvent）          │
│   └ 降级到程序化世界               └ 与叙事引擎衔接（interact -> turn）     │
├──────────────────────────────────────────────────────────────────────┤
│  SIK 既有领域服务：时间轴 · 记忆 · 世界观 · 角色卡 · 注意力 · 叙事 · 快照 · .sik │
├──────────────────────────────────────────────────────────────────────┤
│  LLM 适配层：world_skeleton / map_gen / quest_gen / repair（新任务）      │
├──────────────────────────────────────────────────────────────────────┤
│  持久化：SQLite 单文件（新增 7 张表） + data/worlds/<id>/ + data/sik/    │
└──────────────────────────────────────────────────────────────────────┘
```

### 2.2 模块清单

| 模块 | 类型 | 职责 | 主要文件（建议） |
| --- | --- | --- | --- |
| 契约 | 新建 | 全部数据模型（Pydantic，禁裸 dict） | `core/schemas/game.py` |
| 校验器 | 新建 | 引用完整性、连通性、任务无环等纯函数 | `services/game_service/validators.py` |
| 光栅化 | 新建 | `MapSpec → TileMap`，确定性、可复现 | `services/game_service/raster.py` |
| 生成服务 | 新建 | 三阶段生成 + 修复 + 降级 + 元信息 | `services/worldgen_service/service.py` |
| 运行时 | 新建 | 位置、交互、触发器、任务状态机、事件 | `services/game_service/runtime.py` |
| 持久化 | 新建 | 7 张表 + 迁移 `0005_game_runtime.sql` | `persistence/sqlite_game_repo.py` |
| LLM 任务 | 新建 | 3 个生成任务 + 1 个修复任务 + 4 个 `.j2` | `llm/tasks/world_skeleton_task.py` 等 |
| 路由 | 新建 | 生成/地图/会话游戏态/交互 | `api/routes/worldgen.py`、`api/routes/gameplay.py` |
| 容器扩展 | 扩展 | `world.sik` 块类型 | `services/sik_service/service.py`（加常量/分支） |
| 快照扩展 | 扩展 | `NodeSnapshot` 增可选 `game_state`；fork 复制游戏行 | `core/schemas/timeline.py`、`snapshot_service/service.py` |
| 前端像素层 | 新建 | 画布、输入、HUD、对话框、任务日志、生成面板 | `sik-frontend/src/modules/pixel/*` |
| 前端音色 | 复用 | 对话气泡/旁白组件直接复用现有组件 | `components/SpeechBubble.vue` 等 |

### 2.3 依赖方向铁律（沿用现有约定）

1. `routes → services → core.abstractions` 单向；**生成层不 import 运行时**，运行时**不 import LLM**。
2. 生成产物只以 `WorldBundle`（Pydantic）进出，禁止 dict 下沉到运行时。
3. 确定性计算（光栅化、校验、地图寻路、任务推进、触发器）全部代码实现 + 单测；LLM 只做「生成规格」。
4. 任何 LLM 输出必须经 `model_validate` + 校验器；失败走修复或降级，**不允许带病数据进运行时**。

### 2.4 两条主数据流

**A. 开新世界（一次性）**

```
玩家输入要求
  → Pass1 骨架（LLM）→ 校验
  → Pass2 逐地点：地图规格 + 该地角色（LLM，可并行）→ 校验
  → Pass3 任务（LLM，引用 Pass1/2 的 id）→ 校验
  → 修复循环（≤2 轮）→ 仍失败则降级到程序化世界
  → 光栅化 MapSpec → TileMap
  → 打包 world.sik（可选）→ 登记 world_bundle
  → 前端进入像素模式
```

**B. 游玩循环（每步）**

```
[客户端] 移动/碰撞/相机（零延迟，纯本地）
[客户端] 走到 NPC 旁按 E → POST /interact
[服务端] 校验距离/朝向 → 触发触发器 → 推进任务 → 需要说话时调用 SIK produce_turn
[服务端] 返回 {events[], segments?, game_state} + WS 推送 quest_update / trigger_fired
[客户端] 对话框逐段显示（M2 同步返回；M3 可接流式）
```

---

## 3. 契约层（核心，先写它）

> 所有模型放 `sik-backend/src/core/schemas/game.py`，与现有 `schemas/` 同风格：`Field` 约束写死、`Literal` 收窄枚举、默认值明确。

### 3.1 WorldBundle

```python
class WorldBundle(BaseModel):
    bundle_version: int = 1
    world_id: str
    name: str
    prompt: str                      # 原始要求，留档
    skeleton: WorldSkeleton
    maps: list[MapSpec]
    characters: list[CharacterSpec]
    quests: list[QuestSpec]
    triggers: list[TriggerSpec]
    generation: GenerationMeta
    fingerprint: str = ""            # sha256: 世界束身份（不含 generation）
```

### 3.2 WorldSkeleton（Pass 1 产物）

```python
class LocationStub(BaseModel):
    location_id: str                 # 英文 snake_case，如 tavern_hall
    name: str                        # 中文显示名
    kind: Literal["tavern", "street", "shop", "house", "square", "wild"] 
    mood: str = ""                   # 一句话氛围，给地图与旁白用的提示
    npc_ids: list[str] = []          # 有哪些角色在此

class WorldSkeleton(BaseModel):
    world_name: str
    one_line: str                    # 一句话世界观
    locations: list[LocationStub]    # ≤ 6
    npc_outline: list[NpcOutline]    # 角色概要（名字/身份/性格/一句话目标）
    factions: list[str] = []
    player_goal: str = ""            # 玩家的大目标（给任务生成当锚）
```

约束：`len(locations) ≤ 6`，`len(npc_outline) ≤ 6`，`location_id`/`char_id` 唯一且 `^[a-z][a-z0-9_]{1,24}$`。

### 3.3 MapSpec（LLM 产物，语义级）

```python
class DoorSpec(BaseModel):
    to_room: str                     # 目标 room_id
    side: Literal["n", "s", "e", "w"]
    kind: Literal["door", "arch", "stairs"] = "door"

class FurnitureSpec(BaseModel):
    kind: Literal["table","chair","bar","bed","shelf","hearth","counter",
                  "barrel","crate","lamp","rug","sign"]
    x: int
    y: int

class NpcSlot(BaseModel):
    char_id: str
    x: int
    y: int

class RoomSpec(BaseModel):
    room_id: str
    kind: str                        # tavern_hall / kitchen / back_room / ...
    name: str                        # 中文名（HUD 显示）
    width: int = Field(ge=6, le=24)
    height: int = Field(ge=5, le=18)
    doors: list[DoorSpec] = []
    furniture: list[FurnitureSpec] = []
    npc_slots: list[NpcSlot] = []

class SpawnSpec(BaseModel):
    room_id: str
    x: int
    y: int

class MapSpec(BaseModel):
    map_id: str                      # = location_id
    name: str
    theme: str = "medieval_tavern"
    tileset: str = "placeholder_village"
    rooms: list[RoomSpec]            # 1..4
    spawn: SpawnSpec
```

> 设计决策 **D1**：LLM 只产出**语义级房间规格**（矩形 + 门窗 + 家具 + NPC 槽位），**不产出完整瓦片网格**。
> 理由：连通性由代码构造保证；token 省一个数量级；换瓦片集不重调 prompt；模型不会画出走不通的迷宫。
> 备选（让模型直接吐 48×32 字符网格）已在评审中否决：不可控、难修复、吃 token。

### 3.4 TileMap（光栅化产物，确定性）

```python
class TileLayer(BaseModel):
    name: Literal["floor", "wall", "detail", "collision"]
    width: int
    height: int
    cells: list[list[int]]           # 每格瓦片索引；collision 层 0/1

class TileMap(BaseModel):
    map_id: str
    tileset: str
    tile_size: int = 32              # 像素
    width: int
    height: int
    layers: list[TileLayer]
    portals: list[Portal]            # 门格 -> 目标地图与落点
    npc_spawns: list[NpcSlot]        # 格坐标
    player_spawn: SpawnSpec
    legend: dict[int, str]           # 瓦片索引 -> 语义名（调试/渲染）
```

### 3.5 CharacterSpec（= 现有 SikCard + 扩展）

```python
class SpriteSpec(BaseModel):
    sheet: str = "placeholder"       # 占位图先用统一 sheet
    palette: list[str] = []          # 主色（省 = 给占位图染色）
    facing: list[str] = ["s", "n", "e", "w"]

class CharacterSpec(SikCard):        # 复用 .sik 的 meta/profile/opening/lore/assets
    sprite: SpriteSpec = SpriteSpec()
    stats: dict[str, int] = {}       # 预留 M4：hp/atk/def/speed
    world_role: str = ""             # 角色在世界的职能一句话（给地图/任务生成用）
```

约束：`char_id` 唯一；`talkativeness` 沿用现有 −3..2；`lore.keys` 沿用为兴趣标签（进注意力打分）。

### 3.6 QuestSpec（状态机）

```python
class ObjectiveSpec(BaseModel):
    objective_id: str
    kind: Literal["reach", "talk", "use", "fetch"]   # M2 只实现这四类；kill 属 M4
    target_id: str          # room_id / char_id / object_id / item_id
    count: int = 1

class QuestCondition(BaseModel):
    kind: Literal["quest_done", "has_item", "flag"]
    target_id: str

class QuestReward(BaseModel):
    kind: Literal["item", "flag"]
    target_id: str

class QuestSpec(BaseModel):
    quest_id: str
    title: str
    summary: str = ""
    giver_id: str
    objectives: list[ObjectiveSpec]          # 1..4
    preconditions: list[QuestCondition] = []
    rewards: list[QuestReward] = []
    auto_start: bool = False
```

运行时状态（存库）：`QuestState{quest_id, status: locked|available|active|done|failed, progress: {objective_id: n}, updated_at}`。

### 3.7 TriggerSpec（条件 → 动作）

```python
class TriggerSpec(BaseModel):
    trigger_id: str
    on: Literal["enter_room", "interact", "quest_start", "quest_done", "time_reach"]
    target_id: str                   # room_id / char_id / quest_id
    once: bool = True
    actions: list[TriggerAction]

class TriggerAction(BaseModel):
    kind: Literal["start_quest", "complete_objective", "give_item",
                  "say", "teleport", "set_flag", "spawn_npc"]
    target_id: str
    text: str = ""                   # 仅 kind="say" 用（旁白/台词提示）
```

### 3.8 GameState（运行时对外视图）

```python
class GameState(BaseModel):
    session_id: str
    world_id: str
    map_id: str
    player: PlayerPos                # {map_id, x, y, facing}
    npcs: list[NpcPos]               # 当前地图上的 NPC 位置
    quests: list[QuestState]
    inventory: dict[str, int]
    flags: dict[str, str]            # 触发/剧情标记
    story_time: StoryTime            # 复用现有
```

---

## 4. 校验器（纯代码，零 Token）

| 规则 | 检查 | 错误码 | 可修复 |
| --- | --- | --- | --- |
| 引用完整性 | 所有 `char_id`/`room_id`/`map_id`/`item_id`/`quest_id` 存在且索引唯一 | `E_WORLD_REF` | 是 |
| 门窗成对 | `a.doors` 里有 `to=b`，则 `b` 必须有到 `a` 的门（方向相反） | `E_MAP_DOOR_MISMATCH` | 是 |
| 出生点合法 | `spawn` 在可走格且不撞墙/家具 | `E_MAP_SPAWN_BLOCKED` | 是 |
| 连通性 | 从 `spawn` BFS 能到达所有门、所有 NPC 槽位 | `E_MAP_UNREACHABLE` | 是 |
| NPC 槽位合法 | `npc_slot` 在可走格；一个 NPC 只放一次 | `E_MAP_NPC_REF` | 是 |
| 尺寸上限 | room 数 ≤4、每 room 尺寸 6..24×5..18、家具/槽位不越界 | `E_MAP_BOUNDS` | 是 |
| 任务图无环 | `preconditions` 不做环（拓扑排序） | `E_QUEST_CYCLE` | 是（删除环边） |
| 任务引用可达 | 任务 giver 存在、每个 objective 的 target 在对应地图可达（BFS/存在性） | `E_QUEST_UNREACHABLE` | 是 |
| 任务可启动 | 至少一个任务 `preconditions=[]` 或 `auto_start` | `E_QUEST_DEADLOCK` | 是 |
| 触发器可满足 | `on/`target 引用存在；`complete_objective` 的 objective 存在 | `E_TRIGGER_REF` | 是 |
| Schema 合法 | 全部 `model_validate` 通过 | `E_GAME_SCHEMA` | 否（重新生成） |

### 4.1 修复协议

```
errors = validate_bundle(bundle)
while errors and repair_round < MAX_REPAIR_ROUNDS (=2):
    bundle = llm_repair(bundle, errors)   # 输入：原 spec + 错误列表；输出：修好的完整 spec
    errors = validate_bundle(bundle)

if errors:
    fallback_level += 1
    bundle = procedural_default_bundle()  # 默认酒馆世界（代码写死，永远合法）
```

### 4.2 降级链（三级）

1. LLM 一次通过；
2. 修复 ≤2 轮后通过（`generation.repaired = true`，UI 标注「模型修过」）；
3. 程序化默认世界（`generation.fallback_level = 1/2`，UI 明确提示「生成失败已用默认世界」）。

`GenerationMeta{model, provider, rounds, repaired, fallback_level, usage{tokens}}` 随 bundle 存进 `world_bundle.generation_meta`，前端可展示。

---

## 5. 生成管线

### 5.1 三阶段

| 阶段 | 输入 | 输出（schema） | 上限 | temperature | 失败对策 |
| --- | --- | --- | --- | --- | --- |
| Pass 1 骨架 | 玩家要求 +（可选）世界书文风 | `WorldSkeleton` | ≤600 completion token | 0.5 | 重试 1 次 → 默认骨架 |
| Pass 2 地点/角色 | 骨架 + 目标地点 | `MapSpec` + `CharacterSpec[]` | ≤900 | 0.4 | 该地点降级为单房间默认布局 |
| Pass 3 任务 | 骨架 + 全部 map_id/char_id | `QuestSpec[]`（1..3 条）+ 相应 `TriggerSpec[]` | ≤700 | 0.5 | 该任务丢弃；若无任务则用默认任务模板 |

### 5.2 各 Prompt 契约（新建 `.j2`）

| 文件 | 输入变量 | 强制输出 |
| --- | --- | --- |
| `world_skeleton.j2` | `prompt`、`style_hint` | 仅 JSON：`{world_name, one_line, locations[{location_id,name,kind,mood,npc_ids}], npc_outline[{char_id,name,identity,...}], factions, player_goal}` |
| `map_gen.j2` | `skeleton`、`location`、`npc_list` | 仅 JSON：`MapSpec`（room 1..4，每 room 6..24×5..18；门必成对；家具/槽位格坐标） |
| `quest_gen.j2` | `skeleton`、`maps_summary`、`npc_summary` | 仅 JSON：`{quests:[QuestSpec], triggers:[TriggerSpec]}` |
| `repair.j2` | `bundle_json`、`errors[]` | 仅 JSON：同一份 bundle 的修正版 |

Prompt 写作要求沿用现有 `space_extract.j2` 风格：先给字段语义、再给硬约束、最后「只输出 JSON 对象」。

### 5.3 为什么三阶段而不是一口气生成

- 一次性生成整包 token 超过上下文长度限制的预期上限，且失败后整包重来；
- 分阶段让错误**局部化**：一个房间坏了只重新生成那个房间，任务坏了只重生成任务；
- 每阶段输出都在 600–900 token 内，现有 `LLMProvider` 的 `max_tokens` 与 `max_prompt_tokens_guard=8000` 都覆盖得住。

### 5.4 生成时机与体验

- **一次性**：在「新建世界」时生成（实测预计 20–60 秒，3–6 次 LLM 调用）。
- M0：同步请求（带前端进度动画）；M1：改为 `POST /api/worlds/generate` 立即返回 `job_id`，轮询 `GET /api/worlds/jobs/{job_id}`（复用现有 `converter_task` 表的模式）。
- **不在游玩中生成**：避免任何 8–15 秒的不可控等待落到移动/交互上。

### 5.5 随机种子

`generation_meta.seed` 记录生成时的随机种子；程序化默认布局（房间摆放、家具抖动）用该种子，保证同一世界可复现。LLM 部分不保证逐字复现（temperature>0）。

---

## 6. 运行时设计

### 6.1 光栅化规则（`raster.py`，确定性）

```
每 room 一个矩形块（MapSpec 里按声明顺序从上到下、从左到右排布，间距 1 格）
  外圈 → wall；内圈 → floor；门所在格 → floor + door 语义
  家具/槽位 → 校验不越界不重叠（重叠时按 (y,x) 顺延一个空格）
  collision 层：wall=1；家具（table/bar/bed/shelf/counter/barrel/crate）=1；其余=0
  房间之间用走廊（1 格宽 floor）连接门格，保证连通
```

> 关键：连通性由「房间矩形 + 单格走廊」构造保证，校验器只是双保险。

### 6.2 移动与碰撞

- 客户端 Phaser Arcade 物理 + 网格吸附（每步 1 格，走位平滑插值）。
- 碰撞直接查 `TileMap.layers[collision]`；**不引入寻路库**（M2 之前不做 NPC 自动寻路）。
- 服务端只在「交互/传送」时记录位置（`POST /move` 可选），不在每个 tick 同步。理由：单人/自用定位，零延迟优先。

### 6.3 交互

```
条件：玩家格与目标格曼哈顿距离 = 1（含对门）+ 朝向匹配（可选）
按键：E / Enter / 空格
请求：POST /api/sessions/{sid}/interact {target:{kind:"npc"|"object"|"door", id}}
返回：{events:[GameEvent], segments?:[...], game_state}
```

`GameEvent`：`{kind:"npc_said"|"narrative"|"quest_update"|"trigger_fired"|"item_gained", ...}`。

### 6.4 触发器的处理顺序（固定，可测）

```
1. enter_room（玩家换图时）
2. interact（target）
3. quest_start（玩家接受任务）
4. quest_done
5. time_reach（每次时间推进后）
每个 trigger 触发一次后写 game_trigger.fire_count：once=true 只触发一次
```

### 6.5 任务状态机

```
locked ──(preconditions 满足 且 被触发/玩家接受)──▶ available ──▶ active
active ──(所有 objective 完成)──▶ done
active ──(失败条件；M2 不做)──▶ failed
```

**目标推进的事件源（M2，规则优先）**：

| objective.kind | 何时算完成 |
| --- | --- |
| `reach` | 玩家进入 `target_id` 房间（enter_room 事件）|
| `talk` | 玩家与 `target_id` 角色交互 | 
| `use` | 玩家与 `target_id` 物件交互（object_id 由地图家具语义生成）|
| `fetch` | 玩家持有 `target_id` 物品且数量 ≥ count（物品来自 trigger 的 `give_item`）|

> 设计决策 **D5**：M2 **不**让 LLM 从对话文本里抽取「我答应了他」这类隐性事件。理由：不可判定、可被模型编造、难测试。需要扩展时（承诺/背叛/知识类 flag），按 M3 的：LLM 出 `{flag, confidence}` → 代码二次校验 → 只允许已注册 flag。

### 6.6 对话接入（复用现有引擎）

```
interact(npc) 
  → 触发 talk 目标 → 推进任务状态
  → 若该 NPC 有 say 动作或任务已触发 → 调 SIK 叙事管线
  → 复用 produce_turn：Generate text（A/B 双路）+ 编排 + 落库 + 快照
  → 返回 segments（无时间推进，duration=0 的特殊调用路径）
```

实现上需要 `narrative_service` 增加一个**薄入口** `produce_dialogue(session_id, npc_id, prompt_hint)`：它复用生成/编排/落库，但跳过「玩家片段构建」和「时长估算」（因为这是交互触发的对话，不是玩家提交的一轮）。

### 6.7 存档与分叉

- `NodeSnapshot` 增加可选字段 `game_state: dict | None`（默认 None，向后兼容，旧数据照常读）。
- `SnapshotService.capture` 读 `game_player/game_npc_pos/game_quest/game_trigger/game_inventory` 写进去。
- `fork()` 复制这 5 张表里属于该会话的行到新会话；`rewind(replay)` 用快照回写（位置、任务状态）。
- 迁移：`0005_game_runtime.sql` 建 7 张表；**旧库升级不需要回填**（新会话才会用到）。

---

## 7. 存储与打包

### 7.1 新增表（7 张，migration `0005_game_runtime.sql`）

| 表 | 主键 | 主要列 |
| --- | --- | --- |
| `world_bundle` | `world_id` | `name, prompt, bundle_version, file_path, fingerprint, generation_meta, created_at` |
| `map_scene` | `map_id` | `world_id, spec_json, tiles_json, tileset, version` |
| `game_player` | `session_id` | `map_id, x, y, facing, flags(JSON), updated_at` |
| `game_npc_pos` | `session_id, char_id` | `map_id, x, y, updated_at` |
| `game_quest` | `session_id, quest_id` | `status, progress(JSON), updated_at` |
| `game_trigger` | `session_id, trigger_id` | `fire_count, last_fire_min` |
| `game_inventory` | `session_id, item_id` | `qty` |

### 7.2 `world.sik` 容器（复用现有容器实现）

沿用 `.sik`：`SIKK` 魔数 + 版本 + header + 20 字节索引 + 块 + CRC32 + SHA-256 + `KISS` 尾标。新增块类型：

| 类型 | 内容 |
| --- | --- |
| `0x20` | `world.json`：`WorldSkeleton` + `generation_meta` + 角色索引 |
| `0x21` | `maps.json`：`MapSpec[]`（语义规格，非瓦片） |
| `0x22` | `quests.json`：`QuestSpec[]` + `TriggerSpec[]` |
| `0x23` | `chars.json`：`CharacterSpec[]`（`SikCard` 列表） |
| `0x10` | 缩略图（可选，复用头像块语义） |

`world.sik` 的 `fingerprint = sha256(canonical_json(0x20..0x23 四块的哈希拼接))`，不随生成时间变化；同一世界包重复导入按指纹查重（复用 `sik_card` 的查重思路）。`unpack` 的校验顺序、错误码全部复用现有实现，只加「未知块类型在 M0–M2 记入 `extras` 忽略」的向前兼容约定。

### 7.3 目录约定

```
data/
  worlds/greyhaven/*.md          # 现有世界书（保留）
  worlds/<world_id>/world.sik    # 生成的完整世界包（可选写入）
  sik/<card_id>.sik              # 角色卡（可能来自世界生成）
  game/                          # 如需导出：调试快照
```

---

## 8. API 契约（新增路由）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/worlds/generate` | `{prompt}`；M0 同步返回 `WorldBundle` 摘要，M1 返回 `{job_id}` |
| `GET` | `/api/worlds/jobs/{job_id}` | 生成任务进度（M1） |
| `GET` | `/api/worlds` | 世界列表（`world_id,name,one_line,fingerprint`） |
| `GET` | `/api/worlds/{world_id}` | 完整 `WorldBundle` |
| `GET` | `/api/worlds/{world_id}/map/{map_id}` | 光栅化后的 `TileMap` |
| `GET` | `/api/worlds/{world_id}/quests` | 任务列表（含目标/奖励描述） |
| `DELETE` | `/api/worlds/{world_id}` | 删除世界与其地图 |
| `GET` | `/api/sessions/{sid}/game` | `GameState`（玩家位置、NPC 位置、任务、物品、flags） |
| `POST` | `/api/sessions/{sid}/interact` | `{target:{kind,id}}` → `{events, segments?, game_state}` |
| `POST` | `/api/sessions/{sid}/move` | 记录位置（可选；M0 客户端本地） |
| `POST` | `/api/sessions/{sid}/quests/{quest_id}/accept` | 接任务（`auto_start` 不需要） |

**WS 新增事件**：`game_state`、`quest_update`、`trigger_fired`、`npc_bark`；现有 `turn_start/segment/status/turn_end/error` 复用。

**错误码**：`E_WORLD_NOT_FOUND`、`E_MAP_NOT_FOUND`、`E_GAME_NOT_READY`、`E_MAP_BLOCKED`、`E_INTERACT_RANGE`、`E_QUEST_LOCKED`、`E_QUEST_TARGET`、`E_GEN_FAILED`；校验错误沿用 §4 的 `E_MAP_*`/`E_QUEST_*`/`E_WORLD_REF`。

---

## 9. 前端设计

### 9.1 选型：Phaser 3（Lazy import 分包）

| 候选 | 理由 | 结论 |
| --- | --- | --- |
| **Phaser 3** | 瓦片地图 / Tiled JSON / 精灵动画 / Arcade 物理 / 相机 / 输入全都现成，节省 2–3 周 | **选它** |
| PixiJS | 渲染强但要自己写地图、碰撞、相机 | M0 不选 |
| 原生 Canvas | 依赖最少但游戏逻辑全自己写 | 只当降级预案 |

约束：`phaser` 只在 `modules/pixel/GameCanvas.vue` 里 `await import('phaser')`，不进入 `/`（会话列表）与文字模式的 chunk；构建产物仍输出到 `sik-backend/web`。

### 9.2 路由与页面

| 路由 | 页面 | 与现有关系 |
| --- | --- | --- |
| `/` | 会话/世界列表 | 扩展：显示 `world_id` 与「生成新世界」入口 |
| `/session/:id` | 文字模式（现有 `PlayView`） | **保留不动** |
| `/session/:id/pixel` | 像素模式 `PixelView` | 新增；内含 `GameCanvas` + `DialogBox` + `HUD` + `QuestLog` |
| `/worlds` | 世界列表/生成 | 可选放 `/` 分区 |

### 9.3 组件划分与状态

- `GameCanvas.vue`：持有 Phaser 实例（`scenes/BootScene` + `scenes/TavernScene`），把「玩家位置/交互目标/触发器事件」通过事件发出去。
- `DialogBox.vue`：复用 `NarrativeBlock.vue` 与 `SpeechBubble.vue` 的渲染（同一个 `DisplaySegment` 模型），只是外面加一层「对话框 + 按键继续」。
- `QuestLog.vue`：读 `game.quests`（状态、进度）。
- `HUD.vue`：当前地图名、剧情时间（复用 `clockLabel`）、背包按钮。
- `WorldGenPanel.vue`：输入一句要求 → 进度 → 完成后进像素模式（M1）。
- 新增 Pinia `stores/game.ts`：`worldBundle, tilemap, gameState`，只放状态与 API 调用，渲染全交给 Phaser 组件（与现有「store 不放渲染」一致）。

### 9.4 占位像素图策略（不接生图）

- 瓦片集：一张 `16×16` 网格的 PNG（`assets/tilesets/placeholder_village.png`），用**纯标准库**（`zlib + struct`，不引 Pillow）脚本生成：地板 3 种、墙 2 种、门 2 种、家具 8 种。
- 角色：`32×32` 四方向 × 2 帧的占位 sheet，用 `palette` 给每个人染色，至少能区分 5 个角色。
- M4 再接生图模型（Q2）。

---

## 10. 里程碑与任务拆解

### M0 契约 + 校验 + 程序化世界 + 能走（约 1 周）

| # | 任务 | 交付/验收 |
| --- | --- | --- |
| 0.1 | `core/schemas/game.py` 全部契约 | `pytest tests/test_game_schema.py` |
| 0.2 | `validators.py` + 单测 | 每条规则至少 1 正 1 负例；错误码齐全 |
| 0.3 | `raster.py`：MapSpec → TileMap | 房间/门/家具/碰撞/走廊正确；尺寸断言 |
| 0.4 | `procedural_default_bundle()` | 不调 LLM 产出一个「断桨酒馆」世界束，校验全过 |
| 0.5 | `sqlite_game_repo.py` + `0005_game_runtime.sql` | 7 表建好；旧库升级演练 |
| 0.6 | 路由：`GET /api/worlds/{id}/map/{map_id}`、`GET /api/sessions/{sid}/game` | 返回示例 JSON |
| 0.7 | 前端 `PixelView` + Phaser `GameCanvas`：渲染 + 走 + 碰撞 + 传送门 + 相机 | 实机:走进 4 个房间，撞墙停下 |
| 0.8 | 占位瓦片/角色 PNG 生成脚本 | `assets/tilesets/*.png` 与 sheet |

**M0 验收**：双击 start.bat → 新建世界（程序化酒馆）→ 进像素模式 → WASD/方向键走遍 4 房间、撞墙、穿门；`GET /game` 位置与画面一致；`pytest` 通过（现有 150 + 新增 ≥25）。

### M1 LLM 生成（+1 周）

| # | 任务 | 验收 |
| --- | --- | --- |
| 1.1 | `world_skeleton_task.py` + `world_skeleton.j2` | 3 个不同 prompt 各生成 1 个合法骨架 |
| 1.2 | `map_gen_task.py` + `map_gen.j2` | 每个地点生成 `MapSpec` 并校验通过 |
| 1.3 | 生成编排 `worldgen_service.generate(prompt)`（Pass1→2→降级） | 一次请求产出完整 bundle；`generation_meta` 记录 |
| 1.4 | `repair.j2` + `repair` 循环（≤2 轮） | 注入坏 spec 能被修回来（fake LLM 测试） |
| 1.5 | `POST /api/worlds/generate` + 列表 + 删除 | REST 全通，含错误码 |
| 1.6 | 前端 `WorldGenPanel`（输入要求 → 进度 → 完成进入像素模式） | 真实 DeepSeek 生成 1 个世界并走通 |
| 1.7 | 角色卡用 `SikCard` 生成并挂到 world/会话 | 角色在地图上出现且能对话（M1 先做占位对话） |

**M1 验收**：输入一句话 → 60 秒内得到一个能走的像素世界；`pytest` 新增 ≥40；生成元信息可查。

### M2 任务运行时（+1.5–2 周）

| # | 任务 | 验收 |
| --- | --- | --- |
| 2.1 | `quest_gen_task.py` + `quest_gen.j2` | 生成 1–3 个任务与触发器，引用校验通过 |
| 2.2 | 任务状态机（accept/reach/talk/use/fetch）| 单测覆盖状态转移 |
| 2.3 | 触发器引擎（5 类 on + 7 类 actions，once 语义）| 单测覆盖顺序与幂等 |
| 2.4 | `POST /interact` + 接叙事管线（`produce_dialogue`）| 走到 NPC 边按 E → 对话气泡 → 任务进度变 |
| 2.5 | `HUD` + `QuestLog` + 对话按键继续 | 前端可完成一条任务链 |
| 2.6 | 快照扩展：`NodeSnapshot.game_state` + fork/rewind 复制 | 存档/分叉/回档后位置与任务一致 |
| 2.7 | WS `quest_update`/`trigger_fired` 推送 | 两份客户端同步（自测） |

**M2 验收**：在生成的世界里，从 NPC 那接到任务 → 走到另一个房间 → 找到目标 NPC 说话 → 拿奖励物品 → 任务完成；fork 后两个分支各自独立。

### M3 稳定化与打包（+1 周）

| # | 任务 | 验收 |
| --- | --- | --- |
| 3.1 | 错误分级（可修复/致命）+ 修复预算控制（token 上限） | 失败场景有明确 `fallback_level` |
| 3.2 | `world.sik` 打包/解包（新块类型 0x20–0x23） | 往返测试 + 篡改校验（CRC/SHA）|
| 3.3 | 生成任务队列（job 表 + 轮询，替代同步等待） | 生成时页面可刷新，30 秒内出 |
| 3.4 | 连续生成多关（按 skeleton 的 locations 逐个生成） | 一个世界 ≥3 个地图，互相传送 |
| 3.5 | 生成失败率/耗时/成本报表（`/api/meta` 或日志） | 一张表能看出失败模式 |
| 3.6 | README / 文档同步 | 文档与实现一致 |

### M4+（预留，不在本期）

- 战斗 / 物品 / 数值 / 技能
- 生图式精灵与立绘
- 关卡编辑器、事件脚本 DSL
- LLM 隐性事件抽取（flag 承诺/背叛）

---

## 11. 测试计划

| 层 | 例子 | 目标数 |
| --- | --- | --- |
| 契约/校验 | 每条校验规则 1 正 1 负；引用缺失、任务环、不可达 | ≥30 |
| 光栅化 | 门成对、走廊、碰撞层、越界兜底 | ≥10 |
| 运行时 | 状态机、触发器幂等、interact 距离/朝向 | ≥20 |
| 容器 | `world.sik` 往返、CRC/SHA 篡改、未知块忽略 | ≥8 |
| 生成/修复 | fake LLM 返回坏 JSON → 修复成功；两次失败→降级 | ≥10 |
| 前端 | 手动验收 + 无头截图（沿用现有 `msedge --headless=screenshot` 法） | 每里程碑 ≥2 张 |

测试都走现有 pytest（`cd sik-backend && ..\.venv\Scripts\python.exe -m pytest tests -q`），不新增框架；不引 pytest-asyncio，异步断言继续用 `asyncio.run`。

---

## 12. 风险与未决问题

### 12.1 风险表

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 跨产物一致性问题（任务指向不存在的地图，或地图里不存在 NPC） | 生成的世界“看着有，玩不了” | Pass 顺序 + 引用校验 + 修复循环 + 降级 |
| LLM 长输出 JSON 损坏 | 生成失败率高 | 分阶段小输出 + `model_validate` + 修复；prompt 写死 schema |
| 生成延迟（30–60 秒） | 首次体验差 | 生成发生在“建新世界”而非游玩中；M1 上进度条/任务轮询 |
| 美术（占位图观感） | 看起来像 demo | 先程序化占位；M4 接生图（单独成本与授权评估） |
| 移动零延迟 vs 服务端一致性的取舍 | 位置可被客户端伪造 | 单人使用场景下接受；多人时再加服务端校验（本期不做） |
| 任务事件靠规则而非 LLM | 玩家用“嘴”完成任务的自由度受限 | 明确 v1 只支持 talk/reach/use/fetch；M3 再扩 flag 抽取 |
| 前端 Phaser 体积 | 首屏变慢 | 懒加载独立 chunk；文字模式不加载 |

### 12.2 待你拍板的问题

- **Q1 战斗做不做？** 做的话是独立子系统（M4，3–6 周），且任务目标要加 `kill`/`use`。
- **Q2 美术走哪条路？** 程序化占位（0 成本、风格单一）还是接生图模型（要额外 key/费用、一致性另解决）？
- **Q3 任务进度要不要让 LLM 参与？** 我倾向 v1 纯规则（可测、不可编），M3 再考虑“对话里承诺”类 flag。
- **Q4 要不要关卡编辑器？** 不要则生成后只能重生成；要的话是另一个量级的工作。
- **Q5 移动是否服务端权威？** 我倾向单人自用阶段客户端权威，服务器只落最终位置。
- **Q6 `world.sik` 是否要能导出/导入？** 我倾向要（复用容器，成本很低），但这决定是否要在前端做导入面板。

---

## 13. 与现有代码的接触面（承诺：只加不改协议）

| 现有文件 | 改动 |
| --- | --- |
| `core/schemas/timeline.py` `NodeSnapshot` | 加可选 `game_state: dict \| None = None`（向后兼容）|
| `services/snapshot_service/service.py` | `capture` 读游戏状态；`fork` 复制 5 张游戏表 |
| `services/sik_service/service.py` | 加 `world.sik` 块类型常量与 `pack_world/unpack_world`（不改现有 `pack/unpack` 行为）|
| `services/narrative_service/service.py` | 加薄入口 `produce_dialogue(...)`（不推进时间、不建玩家片段）|
| `core/di.py` | 装配 `game_repo`、`game`、`worldgen` 三个新服务（纯加法）|
| `src/main.py` | 注册 `worldgen.router`、`gameplay.router`（纯加法）|
| `persistence/migrations/` | 新增 `0005_game_runtime.sql`（纯新增表）|
| 前端 `router/index.ts` | 加 `/session/:id/pixel` 子路由；现有两个路由不动 |
| 前端 `package.json` | 加 `phaser`（仅像素模式 chunk 加载）|

**明确不动**：现有 150 个测试、`sik-doc` 现有 26 份文档、文字模式 `PlayView`、现有 `turn/interact` 外的全部 API 契约。

---

## 14. 术语

| 词 | 含义 |
| --- | --- |
| WorldBundle | 一次生成的全部数据（骨架 + 地图 + 角色 + 任务 + 触发器 + 元信息）|
| MapSpec / TileMap | 语义地图规格 / 光栅化后的瓦片网格 |
| GameState | 某个会话的运行时状态视图（位置、任务、物品、flags）|
| Trigger | 「进房间/交互/时间到」→「开始任务/给物品/说一句话」的规则 |
| repair | 把校验错误回喂给 LLM、要求重出合法 spec 的那一步 |
| fallback | 修复也失败时退回程序化默认世界 |

---

*（草案 v0.1 · 写完即待评审；确认方向后按 M0→M3 逐个里程碑落地，每个里程碑结束都会更新 `README.md` 与 `sik-doc` 对应章节。）*
