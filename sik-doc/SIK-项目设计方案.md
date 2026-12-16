# Super Image Kingdom（SIK）角色扮演 Agent · 完整项目设计方案

> 本文档分两篇：**上篇 · 项目设计**（做什么、为什么、模块怎么划分）与**下篇 · 代码实现**（目录结构、分层规则、核心代码骨架）。
> 配套的模块细节备忘见 `酒馆式Agent架构设计.md`；本文档是面向落地开发的总方案。

---

# 上篇 · 项目设计

## 1. 项目概述

### 1.1 产品定位
一个 Web 端可游玩的角色扮演 Agent 系统：玩家与 AI 角色在虚构场景（如剑与魔法酒馆）中互动，系统以「旁白段落 + 带头像角色气泡」的聊天记录形式输出剧情，自动管理记忆、世界观、角色、场景空间与剧情时间。

### 1.2 核心目标
- **控 Token**：分层记忆 + 双轨上下文 + 摘要检索，只把高价值内容送入模型。
- **行文连贯不突兀**：旁白与对话分离专职生成，编排层统一时序与冲突。
- **人物可沉淀**：临时出场人物自动建档，后续可复用、可入对话，统一打包为 `.sik` 角色卡。
- **剧情可回溯**：行为级剧情时间戳 + 节点快照，支持回看、回溯、分叉。
- **长期可维护**：前后端分离、领域模块化、依赖抽象、Schema 契约优先。

### 1.3 项目规模判断
**复杂中型（中大型）项目，不是超大型分布式系统。**
- 模块多、领域复杂，对数据一致性与长期可维护性要求高；
- 起步阶段并发与数据量可控，无需一开始上微服务；
- 以**模块化单体**起步，抽象接口预留，负载上来后再逐模块拆分。

### 1.4 设计原则
1. **依赖倒置**：高层业务依赖抽象接口，不依赖具体实现；存储、LLM、检索均可替换。
2. **单一职责**：一个模块只负责一类能力。
3. **规则 / 生成分离**：确定性计算（打分、查表、裁剪、冷却）用普通代码 + 单元测试；LLM 只做生成、抽取、摘要、衍生，输出经 Schema 二次校验。
4. **契约优先**：所有数据结构先定义 Schema（后端 Pydantic / 前端 TS），禁止裸 dict 流转。
5. **配置驱动**：模型地址、阈值、开关、预算全部进配置，不硬编码业务参数。
6. **内外隔离**：第三方厂商差异封装在适配器内部，上层无感知。
7. **瘦前端**：前端只渲染与提交，不实现业务规则。

---

## 2. 总体架构

### 2.1 分层视图

```
┌──────────────────────────────────────────────────────────────┐
│  前端（Vue3 + TS）  片段渲染 / 面板控制 / WebSocket 流式接收        │
└───────────────────────────────┬──────────────────────────────┘
                                │ REST + WebSocket
┌───────────────────────────────▼──────────────────────────────┐
│  API 层（FastAPI）  路由校验 / WS 推送，不含业务逻辑              │
├────────────────────────────────────────────────────────────────┤
│  领域服务层（services）                                          │
│  记忆 · 世界观 · 空间 · 注意力调度 · 角色卡 · 时间轴              │
├───────────────┬────────────────────────────────────────────────┤
│  LLM 适配层    │  专项 Agent 任务（旁白/对话/编排/抽取/摘要/衍生）│
│  多厂商适配器  │  Prompt 模板（Jinja2）                           │
├───────────────┴────────────────────────────────────────────────┤
│  持久化层  SQLite（单文件）· 本地文件存储 ·（可选）Redis · 向量库    │
└────────────────────────────────────────────────────────────────┘
```

### 2.2 模块清单

| 模块 | 职责 |
| --- | --- |
| 剧情时间戳标记器 | 行为耗时标注、剧情时间轴、节点快照、跳转与分叉 |
| 记忆系统 | 艾宾浩斯遗忘打分 + 双轨上下文（热窗口原文 / 事件摘要库） |
| 世界观背景库 | MD 离线维护、分层精简加载、动态衍生补全与冲突校验 |
| 片段化行文架构 | B 旁白 / A 对话 / C 编排，输出结构化片段数组 |
| 发言结束控制 | 玩家主导 / 有限自动推进，signal 信号 + 硬上限 + 循环检测 |
| 注意力调度器 | 多人场景按话题、性格、关系、空间、冷却打分筛选发言者 |
| 自动听觉空间图 | 从场景文本自动生成区域与邻接代价，计算空间权重 |
| 动态角色卡生成器 | 出场感知、去重建档、分级留存、复用与遗忘 |
| `.sik` 打包体系 | 标准 JSON → 私有 `.sik` 容器；外部卡翻译导入 |
| LLM 抽象层 | 统一接口适配 DeepSeek / GPT / Gemini 等厂商 |

### 2.3 一轮交互数据流

```
玩家输入
  → 时间戳器标注耗时、推进剧情时间
  → 记忆层：整理热窗口 + 召回事件记忆 + 预算裁剪
  → 世界观层：常驻核心摘要 + 场景命中条目
  → 空间层：读取听觉图与角色区域位置
  → 调度层：打分筛选候选发言 NPC
  → B / A 并行生成片段 → C 编排排序、校验、判定 signal
  → 硬上限检查；必要时追加自动链（重跑调度）
  → 片段数组经 WebSocket 流式推送前端渲染
  → 后置归档：写时间轴节点与快照、提炼事件、建档/更新角色、刷新遗忘
```

---

## 3. 领域模块设计

### 3.1 剧情时间戳标记器

**目标**：为遗忘计算与剧情跳转提供行为级剧情时间基准，与现实时间解绑。

- **时间模型**：内部统一「剧情分钟」，对外映射为 剧情日 + 时段（晨/午/暮/夜）+ 时刻；现实时间仅存档。
- **耗时标注（优先级从高到低）**：玩家显式声明 > LLM 估算 > 行为类型规则默认 > `day_per_turn` 兜底；与成文时段冲突时以成文 + 声明为准回写校正。
- **时间轴节点**：每轮交互落一个节点，带父子指针、分支 ID、剧情时间戳、行为类型/耗时、场景、快照引用。
- **快照**：关键节点保存记忆摘要、角色状态、听觉图与位置、场景时间，供跳转快速重建。
- **跳转三模式**：回看（只读）、回溯重写（原后续标记废弃可恢复）、分叉支线（深拷贝快照，分支隔离）。

### 3.2 记忆系统：艾宾浩斯遗忘 + 双轨上下文

**记忆三层分级**

| 层级 | 内容 | 留存策略 |
| --- | --- | --- |
| L1 永久核心 | 主角人设、核心世界观、固定关系、主线目标 | 常驻，仅措辞压缩 |
| L2 中长期剧情 | 高光事件、关键抉择、重要对话、道具转折 | 按曲线精简，细节→摘要 |
| L3 短期流水 | 闲聊、赶路、碎片、重复行为 | 高淘汰率，优先裁剪 |

**权重打分**：`weight = importance(0–5) + recency(0–3) + relevance(0–2)`，老化按剧情时间差计算。

**双轨上下文**

| 轨道 | 内容 | 特点 |
| --- | --- | --- |
| 热窗口 Hot Context | 近期 `narrative/speech` 原文片段 | 高保真连贯，吃 Token，只留近期 |
| 事件记忆库 Event Memory | 结构化事件摘要 + `importance` | 体积极小，纳入遗忘体系，按需召回 |

**两种剪裁规则**
- **渐进滑动剪裁**：剧情缓慢推进时，保留近 `N` 剧情分钟原文，超时旧片段提炼为事件摘要、原文归档快照。
- **长跃迁硬重置**：单次耗时 ≥ 阈值（默认 4 剧情小时，睡觉/赶路/昏迷等）触发：摘要提取 → 原文归档快照 → 清空热窗口 → 更新时间；下一轮只靠事件摘要。短休息不重置；空间图、角色位置、关系状态不随热窗口清空。

**复活与兜底**：旧记忆被命中即重置倒计时；玩家追问旧事时提高召回上限，必要时按需加载快照原文。

### 3.3 世界观背景库与动态衍生补全

**静态库**：MD 按主题分文件（总纲/地理/势力/种族/魔法/历史/常识），条目切块并带 front matter（`id/tags/location/faction/importance/summary`）。

**三层加载**：常驻核心（基调与底层规则一句话）→ 场景命中（关键词 + 语义检索，只注入摘要）→ 详细备查（正文留库，命中展开）。

**动态衍生补全**（世界观不完善时）
- **边界优先级**：已有明确设定严格遵守；灰色空白允许补齐；完全未提及且非必需则返回「未知」；禁止与总纲冲突、禁止新增顶层公理。
- **专项补全 Agent**：仅在检索发现关键信息缺失时触发；输入已加载摘要 + 当前场景 + 缺失条目；输出结构化衍生条目（`summary/confidence/source=auto-derived/importance/tags/conflict_check`）。
- **隔离存储**：衍生条目存入独立动态库，原始 MD 不动；与 MD 条目共同参与检索召回，预算紧张时原始 MD > 人工追加 > AI 衍生。
- **冲突校验**：与 MD 及已有衍生条目比对，冲突即丢弃，剧情改用模糊描述。
- **固化流程**：后台可查看全部衍生条目，满意可合并为正式 MD 并改标 `manual`，不满意直接删除。

### 3.4 片段化行文架构

**两类结构化片段**

```json
{ "type": "narrative", "content": "看到他们两个关系这么好", "duration": 1 }
```
```json
{ "type": "speech", "char_id": "merchant_01", "name": "商人",
  "avatar_ref": "sik://merchant_01/avatar.webp", "action": "*皱着眉别过头*",
  "text": "我受不了他们两个", "duration": 2 }
```

**三 Agent 分工**

| Agent | 职责 | 禁止 |
| --- | --- | --- |
| B 旁白叙事 | 环境、氛围、动作旁白、过渡、隐性心理；只产 `narrative` | 角色台词 |
| A 对话动作 | 台词、肢体动作、情绪反应；只产 `speech`，绑定 `char_id` | 环境描写 |
| C 编排融合 | 时序编排、冲突校验、密度控制、停止信号判定；默认只调顺序删冲突 | 不改写原文、不新增事实/人物 |

### 3.5 发言结束控制

**两种模式**
- **玩家主导（默认）**：一次输入 → 一轮生成 → 立即交还控制权。
- **有限自动推进（可选）**：C 输出 `signal`：`stop` / `continue` / `break`。

**硬上限（优先级高于 signal，命中即强制 stop）**：单轮最大气泡数 `max_speech`、自动链次数 `max_auto_chain`、本轮累计时长 `max_duration_sum`、Token 预算。

**循环检测**：对比新台词与近 2–3 条 `speech` 语义相似度，复读拉扯直接判 stop。整条自动链跑完后一次性累计剧情时长再更新遗忘，不逐段计算。

### 3.6 多人注意力调度器

**角色分类**：玩家主角（不进调度池）、有名 NPC（打分池）、无名群众（打包群体，只进旁白）。

**发言打分**
```
speak_score = topic_engagement(0–10)      # 话题关联，主项权重最高
            + personality_bonus(-3~+2)   # 性格（读 sik 卡）
            + relation_bonus(-2~+2)      # 动态关系
            + spatial_bonus               # 空间距离加权（见 3.7）
            - cooldown_penalty(0~4)       # 发言冷却，按剧情分钟
```

- 软上限 `max_active_speaker`：日常 2、冲突 3；未入选者 `passive_only`，只演动作神态不产气泡。
- **资格 ≠ 强制发言**：拿到资格仍可无话可说。
- **顺序**：分数高者优先；接近时上次发言更早者优先；同时开口用过渡旁白隔开。
- **特殊规则**：高分（≥8）可破冷却插话；话题逐轮自然衰减；候选沉默则 stop；调度池最多 8 个有名角色。

### 3.7 自动听觉空间图

**不做可视化地图与连续坐标**，只生成服务打分的逻辑邻接图。

- **触发时机**：首次进入新地点、环境结构被改造、玩家描述改造。
- **输出**：区域列表（上限 5–7）+ 邻接 `hear_cost` 四档：`0` 同区域 / `1` 相邻 / `2` 隔一档 / `3` 隔绝。
- **角色位置**：只挂 `area_id`；进场由抽取分配，后续轻量解析旁白移动动作更新位置，邻接图不变。
- **空间权重换算**：`0→+3.0`、`1→+1.5`、`2→0`、`3→−4.0`。
- **对话中心**：未指定对象时为主角所在区域；指定交谈对象时为该 NPC 所在区域。话题关联优先于空间分。
- **降级链**：自动抽取 → 信息不足归入默认区域（空间分失效）→ 可选手动 JSON 覆盖。空间图与位置随快照回滚。

### 3.8 动态角色卡生成器

- **闭环**：实体扫描 → 去重匹配（别名 + 身份 + 语义）→ 已有则更新 / 未命中则建档 → 分级入库 → 场景命中复用 → 按曲线遗忘复活。
- **分级**：主角常驻（L1）/ 重要配角（L2）/ 路人临时（L3）。
- **运行时字段**：出场次数、最后触发时间、关系/情绪/持有物、记忆层级、归档状态，只存存档库，不写回静态卡。

### 3.9 `.sik` 打包体系（Super Image Kingdom）

- **静态卡 vs 运行时卡**：静态定义打进 `.sik`；运行时状态随剧情存存档库。
- **标准 JSON**：`meta / profile / opening / lore / assets` 五块；缺字段留空标「未知」，不编造。
- **翻译器**：外部酒馆卡（JSON / PNG `chara` / charx）按字段映射转为标准 JSON，记录溯源；未识别字段原始快照留档。
- **`.sik` 容器**：首尾魔数（`SIKK` / `KISS`）→ 版本头 → 索引区 → 压缩 `card.json` → 溯源快照 → 素材块 → 尾标校验和（CRC32 + SHA-256）。
- **防混淆**：单一 Schema 入口、SHA-256 指纹查重、`card_id` 全局唯一、来源可回溯、卡包自包含。

---

## 4. 数据模型概览

| 模型 | 关键字段 | 归属模块 |
| --- | --- | --- |
| `NarrativeSegment` | type, content, duration | 行文 |
| `SpeechSegment` | type, char_id, name, avatar_ref, action, text, duration | 行文 / 角色卡 |
| `EventMemory` | event_id, time_mark, participants, summary, importance, tags | 记忆 |
| `TimelineNode` | node_id, parent_id, branch_id, story_time, action_type, duration, location, snapshot_ref | 时间戳 |
| `AreaGraph` | location_id, areas[], adjacency[]{from,to,hear_cost} | 空间 |
| `CharacterCard` | meta, profile, opening, lore, assets（静态）+ 运行时状态 | 角色卡 / sik |
| `WorldDerive` | wid, parent_topic, summary, confidence, source, importance, tags, conflict_check | 世界观 |
| `ChatResult` | content, raw_json, usage, provider, model | LLM 抽象 |

---

## 5. 技术栈选型

### 5.1 前端
Vue 3 + TypeScript + Vite + Pinia；TailwindCSS / UnoCSS；axios（REST）+ 原生 WebSocket；openapi-typescript 自动同步后端类型。

### 5.2 后端
Python 3.11+ + FastAPI + Pydantic v2；dependency-injector 依赖注入；Uvicorn 单进程（SQLite 写入串行化，见 5.3）；Jinja2 Prompt 模板；任务队列**可插拔**：默认进程内 `asyncio` 队列，可选 Arq + Redis。

### 5.3 存储：全链路 SQLite 为唯一默认
**决策：本地一键版与 Docker 版都用 SQLite，不再默认 PostgreSQL。**

| 用途 | 方案 | 说明 |
| --- | --- | --- |
| 全部业务数据 | SQLite 单文件 `data/sik.db` | 存档、时间轴、快照、事件记忆、角色运行时状态、衍生世界观、听觉图 |
| 热窗口 | SQLite 表 `hot_segment` | 不复用 Redis，直接按剧情时间窗查询，简化依赖 |
| 静态素材 | 本地目录 `data/assets/` | 头像、背景图、`.sik` 卡库，用 FastAPI `StaticFiles` 暴露 |
| 任务队列 | 进程内队列（默认）/ Arq + Redis（可选） | 由 `TASK_QUEUE_BACKEND` 开关切换 |
| 语义检索 | SQLite FTS5 全文（一期）/ 向量库（二期） | 封装在 `RetrieverBase` 后，换实现不动业务 |

**为什么统一 SQLite**
1. 单文件即全部存档，备份 = 复制一个 `.db` 文件，普通玩家能理解、能迁移；
2. 两条部署路线共用一套 Repo 实现，只维护一份存储代码与一套迁移脚本，测试面减半；
3. Docker 版不再需要额外容器，`docker compose up` 只起一个服务，排错面从「四个组件」降到「一个」；
4. 单人叙事 RPG 的并发量远低于 SQLite 上限，性能不是瓶颈。

**必须遵守的 SQLite 工程约束（写入实现红线）**
1. 开启 `journal_mode=WAL`、`foreign_keys=ON`、`busy_timeout=5000`；
2. **写操作串行化**：单进程单写者，所有写走同一连接 + `asyncio.Lock`；禁止多进程/多容器共享同一个 `.db`；
3. Uvicorn 以单 worker 运行，横向扩容改为「每个实例独立数据库文件」，不做共享库；
4. 复合结构用 `TEXT` 存 JSON 字符串，Pydantic 负责序列化/反序列化，禁止上层直接操作原始字符串；
5. 长事务禁止包含 LLM 调用：LLM 结果先算完再开事务落库。

**已知局限（如实记录）**
- 不支持高并发多写；多用户共享会话的场景不适用。
- 单库超过约 10 万条片段后，复杂查询变慢，需靠索引与归档表控制。
- 需要多人/多实例共享时，才启用「可选的 PostgreSQL 适配」（同一套 Repo 抽象，新增实现即可切换，业务层零改动）。

### 5.4 部署：两条路线，同一份代码
| 路线 | 目标用户 | 组成 | 启动方式 |
| --- | --- | --- | --- |
| **A · 本地一键版（默认）** | 普通玩家 | FastAPI 单进程 + SQLite + 进程内队列；前端已构建为静态文件，由后端同端口托管 | Windows 双击 `start.bat`，macOS/Linux 运行 `start.sh`；脚本自动建 venv、装依赖、建库、开浏览器 |
| **B · Docker Compose（进阶）** | NAS / VPS / 长期后台 | 单容器：API + SQLite（挂载 `./data`）；可选加 Redis 容器启用 Arq | `docker compose up -d` |

**共同点**：都不需要用户手动安装数据库；`data/` 目录就是全部资产；升级只需替换镜像或代码目录，`data/` 原地保留。
**差异**：A 关闭程序即停任务；B 可后台常驻，开 Arq 后任务可持久化重放。

### 5.5 依赖清单（后端）
**生产**
```
fastapi / uvicorn[standard] / pydantic>=2 / pydantic-settings
dependency-injector
sqlalchemy[asyncio] / aiosqlite / alembic
httpx / openai / jinja2 / tiktoken / orjson / python-multipart
pypng（仅转换器解析 PNG 元数据）/ pillow（仅头像缩略图）
```
**可选**
```
arq + redis            # 启用持久任务队列时才装
pgvector + psycopg     # 启用向量检索时才装
structlog / prometheus-client / sentry-sdk
```
**开发**
```
pytest / pytest-asyncio / pytest-cov / ruff / mypy / pre-commit
```
**许可证约束**：只选 MIT / Apache-2.0 / BSD；**禁止引入 AGPL 传染性依赖**，与 SillyTavern 严格隔离。
**版本锁定**：`poetry.lock` 提交入库，生产镜像按 lock 安装。

### 5.6 语言选型结论
**起步用 Python，不用 Rust 全栈重写。**
- 本项目瓶颈主要是 LLM 网络等待与业务迭代，Python 在 LLM 生态、Schema 校验、迭代速度上优势明显。
- 上线后若 `预算裁剪 / 打分 / 召回排序 / 文本清洗` 成为明确 CPU 热点，再将该模块以 Rust 独立库或服务外包，经 FFI / 接口调用，上层业务不动。

---

## 6. 演进路线

1. **MVP**：标准 Schema 与 `.sik` 打包 → 世界观 MD 库 → 时间戳与双轨剪裁 → 片段化行文 → 结束控制 → 调度器 → 听觉图 → 角色建档 → 快照回看。
2. **增强**：回溯与分叉、LLM 辅助打分、向量检索、语义去重、关系图谱、素材管理。
3. **规模化**：按真实负载将热点模块拆分独立服务；必要时热点计算模块用 Rust 外包。

---

# 下篇 · 代码实现

## 7. 仓库与目录结构

### 7.1 三个独立 Git 仓库

```
sik-backend/     # Python FastAPI 核心服务、业务、LLM 调度、存储
sik-frontend/    # Vue3 + TS Web 前端
sik-docs/        # 设计文档、Prompt 规约、Schema 文档、运维文档
```

### 7.2 后端目录树

```
sik-backend/
├── .env.example
├── pyproject.toml
├── poetry.lock
├── docker-compose.yml
├── Dockerfile
├── start.bat                       # Windows 一键启动
├── start.sh                        # macOS / Linux 一键启动
├── alembic.ini
├── README.md
├── data/                           # 运行时生成，整个目录即全部存档
│   ├── sik.db
│   ├── assets/                     # 头像、背景图
│   └── sik/                        # .sik 角色卡库
├── web/                            # 前端构建产物（由 start 脚本或镜像拷入）
├── src/
│   ├── core/                      # 底层核心，无业务依赖
│   │   ├── schemas/               # 全局唯一数据契约（Pydantic）
│   │   │   ├── segment.py
│   │   │   ├── space.py
│   │   │   ├── memory.py
│   │   │   ├── sik.py
│   │   │   ├── world.py
│   │   │   ├── timeline.py
│   │   │   └── llm_common.py
│   │   ├── abstractions/         # 抽象基类（ABC）
│   │   │   ├── llm_base.py
│   │   │   ├── queue_base.py     # 任务队列抽象：内存 / Arq 两实现
│   │   │   ├── storage_base.py   # 存储引擎抽象：SQLite /（可选）PostgreSQL
│   │   │   ├── memory_repo.py
│   │   │   ├── space_repo.py
│   │   │   ├── sik_repo.py
│   │   │   ├── world_repo.py
│   │   │   ├── timeline_repo.py
│   │   │   └── retriever_base.py
│   │   ├── db.py                 # 引擎创建、WAL/外键/busy_timeout、写锁
│   │   ├── di.py                 # 依赖注入容器
│   │   ├── settings.py           # Pydantic-Settings 全局阈值
│   │   └── exceptions.py
│   ├── api/                       # 路由层，只做校验/转发/WS
│   │   ├── deps.py
│   │   ├── routes/
│   │   │   ├── game.py
│   │   │   ├── session.py
│   │   │   ├── snapshot.py
│   │   │   ├── sik_api.py
│   │   │   ├── world_api.py
│   │   │   └── settings_api.py
│   │   └── ws.py
│   ├── services/                  # 领域服务，只依赖 core 抽象
│   │   ├── memory_service/
│   │   │   ├── service.py
│   │   │   └── budget_calc.py    # 纯规则：预算分配、遗忘打分
│   │   ├── space_service/
│   │   │   ├── service.py
│   │   │   └── extract_entry.py
│   │   ├── attention_service/
│   │   │   └── service.py
│   │   ├── sik_service/
│   │   │   └── service.py
│   │   ├── world_service/
│   │   │   ├── service.py
│   │   │   └── derive_entry.py
│   │   └── timeline_service/
│   │       └── service.py
│   ├── llm/
│   │   ├── providers/
│   │   │   ├── openai_compat_adapter.py
│   │   │   └── gemini_adapter.py
│   │   ├── factory.py
│   │   ├── tasks/                 # 专项 Agent 任务（与队列实现解耦）
│   │   │   ├── orchestrator_task.py
│   │   │   ├── narrative_task.py
│   │   │   ├── speech_task.py
│   │   │   ├── space_extract_task.py
│   │   │   ├── event_summarize_task.py
│   │   │   └── world_derive_task.py
│   │   └── prompts/               # Jinja2 模板 *.j2
│   ├── queue/                     # 队列实现
│   │   ├── memory_queue.py        # 进程内 asyncio 队列（默认）
│   │   └── arq_queue.py           # Arq + Redis（可选）
│   ├── persistence/               # Repo 的 SQLite 实现
│   │   ├── sqlite_memory_repo.py
│   │   ├── sqlite_space_repo.py
│   │   ├── sqlite_sik_repo.py
│   │   ├── sqlite_world_repo.py
│   │   ├── sqlite_timeline_repo.py
│   │   ├── sqlite_character_repo.py
│   │   ├── sqlite_snapshot_repo.py
│   │   └── fts_retriever.py       # FTS5 检索实现
│   ├── utils/
│   │   ├── token_counter.py
│   │   ├── retry_helper.py
│   │   └── text_helper.py
│   ├── main.py
│   └── worker.py                  # 仅 Arq 模式需要
├── migrations/                    # Alembic 脚本
├── scripts/
│   ├── bootstrap.py               # 建目录、建库、迁移、检查模型配置
│   └── pack_release.py            # 打发行包（含 web/ 产物）
└── tests/
    ├── unit/                      # 规则计算优先单测
    └── integration/
```

### 7.3 前端目录树（详见 `frontend-doc/`）

```
sik-frontend/
├── .env.example
├── vite.config.ts
├── tsconfig.json
├── uno.config.ts
├── package.json
├── index.html
├── src/
│   ├── main.ts
│   ├── App.vue
│   ├── router/                    # 路由表与守卫
│   ├── layouts/                   # 应用外壳：侧栏 + 主区 + 抽屉
│   ├── api/
│   │   ├── http.ts                # axios 实例、拦截器、错误归一
│   │   ├── ws.ts                  # WebSocket 客户端（重连、心跳、序号对齐）
│   │   ├── endpoints/             # 按域拆分的接口函数
│   │   └── openapi/               # openapi-typescript 自动生成
│   ├── stores/                    # Pinia：session / story / character / world / settings / ui
│   ├── composables/               # useStoryStream、useTypewriter、useVirtualList 等
│   ├── modules/                   # 业务模块（页面级组装）
│   │   ├── play/                  # 剧情播放
│   │   ├── sessions/              # 会话与存档
│   │   ├── timeline/              # 时间轴与快照
│   │   ├── characters/            # 角色卡仓库与导入
│   │   ├── worldbook/             # 世界观编辑
│   │   ├── settings/              # 设置中心
│   │   └── debug/                 # 调试与可观测
│   ├── components/                # 通用组件：气泡、旁白块、头像、上传、确认框
│   ├── styles/                    # 设计令牌、主题变量、排版
│   └── assets/
└── tests/
```

前端不放任何引擎规则：无 Prompt 组装、无 Token 预算、无记忆裁剪、无发言调度。

### 7.4 分层与通信

1. `services` 禁止互相 import 对方实现；跨服务协作走抽象 Repo 接口，由顶层编排任务调度。
2. `tasks` 只是胶水层：调用 service + `BaseLLMClient`，业务逻辑不下沉到 task。
3. 适配器只做参数转换与返回映射，不写业务判断。
4. Prompt 全部放 `llm/prompts`，禁止在代码里硬写 System Prompt 字符串。
5. 更换存储只新增一套 `xxx_repo.py` 并在 DI 切换，上层 service 不改。
6. 规则代码必须有单元测试；LLM 输出必须经 Pydantic 校验后才入库。
7. **SQLite 写路径唯一**：所有写操作用 `core/db.py` 提供的 `write_session()`，内部独占写锁；禁止在 service 里自行 `commit`。
8. **事务不含网络等待**：LLM 调用、文件下载必须在事务外完成，事务内只做落库。
9. **队列无关**：task 函数签名统一 `async def run(payload) -> None`，不感知内存队列还是 Arq。

---

## 8. 核心代码骨架

> 以下为骨架示意，省略部分异常处理与持久化细节；类型以 `core/schemas` 为唯一契约。

### 8.1 全局 Schema（Pydantic v2）

`core/schemas/segment.py`

```python
from typing import Literal, Optional
from pydantic import BaseModel, Field

class NarrativeSegment(BaseModel):
    type: Literal["narrative"] = "narrative"
    content: str
    duration: int = Field(default=1, ge=0, description="剧情分钟")

class SpeechSegment(BaseModel):
    type: Literal["speech"] = "speech"
    char_id: str
    name: str
    avatar_ref: Optional[str] = None
    action: Optional[str] = None
    text: str
    duration: int = Field(default=1, ge=0)

Segment = NarrativeSegment | SpeechSegment
```

`core/schemas/memory.py`

```python
from typing import Literal
from pydantic import BaseModel

class EventMemory(BaseModel):
    event_id: str
    time_mark: int                 # 剧情分钟
    participants: list[str]
    summary: str
    importance: int = Field(ge=0, le=10)
    tags: list[str] = []
    memory_level: Literal["L1", "L2", "L3"]
```

`core/schemas/space.py`

```python
from pydantic import BaseModel, Field

class Area(BaseModel):
    area_id: str
    name: str

class Adjacency(BaseModel):
    from_area: str
    to_area: str
    hear_cost: int = Field(ge=0, le=3)

class AreaGraph(BaseModel):
    location_id: str
    areas: list[Area]
    adjacency: list[Adjacency]
```

`core/schemas/world.py`

```python
from pydantic import BaseModel

class WorldDerive(BaseModel):
    wid: str
    parent_topic: str
    summary: str
    confidence: float
    source: Literal["auto-derived", "manual"]
    importance: int
    tags: list[str]
    conflict_check: Literal["none", "conflict"]
```

`core/schemas/llm_common.py`

```python
from typing import Optional
from pydantic import BaseModel

class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str

class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0

class ChatResult(BaseModel):
    content: str
    raw_json: Optional[dict] = None
    usage: Usage
    provider: str
    model: str
```

### 8.2 抽象接口

`core/abstractions/llm_base.py`

```python
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from core.schemas.llm_common import ChatMessage, ChatResult

class BaseLLMClient(ABC):
    @abstractmethod
    async def chat_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        response_format: Literal["text", "json_object"] = "text",
    ) -> ChatResult: ...

    @abstractmethod
    def stream_completion(
        self,
        messages: list[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
    ) -> AsyncIterator[str]: ...
```

`core/abstractions/memory_repo.py`

```python
from abc import ABC, abstractmethod
from core.schemas.memory import EventMemory
from core.schemas.segment import Segment

class MemoryRepo(ABC):
    @abstractmethod
    async def append_hot_segments(self, session_id: str, segments: list[Segment]) -> None: ...

    @abstractmethod
    async def get_hot_segments(self, session_id: str, window_minutes: int) -> list[Segment]: ...

    @abstractmethod
    async def clear_hot(self, session_id: str) -> None: ...

    @abstractmethod
    async def save_event(self, event: EventMemory) -> None: ...

    @abstractmethod
    async def search_events(self, session_id: str, query: str, limit: int) -> list[EventMemory]: ...
```

其余 Repo（`space_repo / sik_repo / world_repo / timeline_repo / retriever_base`）同构：定义读写抽象，持久化层实现。

### 8.3 LLM 适配器与工厂

`llm/providers/openai_compat_adapter.py`（GPT / DeepSeek / Ollama 复用）

```python
from openai import AsyncOpenAI
from core.abstractions.llm_base import BaseLLMClient
from core.schemas.llm_common import ChatMessage, ChatResult, Usage

class OpenAICompatAdapter(BaseLLMClient):
    def __init__(self, base_url: str, api_key: str, default_model: str):
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key)
        self._model = default_model

    async def chat_completion(self, messages, temperature=0.7, max_tokens=1024,
                              response_format="text") -> ChatResult:
        kwargs: dict = {"model": self._model, "temperature": temperature,
                         "max_tokens": max_tokens,
                         "messages": [m.model_dump() for m in messages]}
        if response_format == "json_object":
            kwargs["response_format"] = {"type": "json_object"}
        resp = await self._client.chat.completions.create(**kwargs)
        choice = resp.choices[0].message.content
        return ChatResult(
            content=choice,
            usage=Usage(prompt_tokens=resp.usage.prompt_tokens,
                        completion_tokens=resp.usage.completion_tokens),
            provider="openai_compat", model=self._model,
        )

    async def stream_completion(self, messages, temperature=0.7, max_tokens=1024):
        stream = await self._client.chat.completions.create(
            model=self._model, temperature=temperature, max_tokens=max_tokens,
            messages=[m.model_dump() for m in messages], stream=True)
        async for chunk in stream:
            if chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
```

`llm/providers/gemini_adapter.py`：实现同一 `BaseLLMClient`，内部完成 `system_instruction/contents` 转换、`generationConfig` 映射、`usageMetadata` 归一化、JSON 输出用 `response_mime_type`。

`llm/factory.py`

```python
from core.settings import LLMProfile
from core.abstractions.llm_base import BaseLLMClient
from llm.providers.openai_compat_adapter import OpenAICompatAdapter
from llm.providers.gemini_adapter import GeminiAdapter

class LLMFactory:
    @staticmethod
    def create(profile: LLMProfile) -> BaseLLMClient:
        if profile.provider == "openai_compat":
            return OpenAICompatAdapter(profile.base_url, profile.api_key, profile.default_model)
        if profile.provider == "gemini":
            return GeminiAdapter(profile.api_key, profile.default_model)
        raise ValueError(f"unknown provider: {profile.provider}")
```

### 8.4 领域服务骨架

`services/attention_service/service.py`（纯规则，可单测）

```python
from core.schemas.segment import SpeechSegment
from core.schemas.space import AreaGraph

class AttentionService:
    def __init__(self, space_repo, sik_repo, max_active: int = 2):
        self._space = space_repo
        self._sik = sik_repo
        self._max_active = max_active

    def score(self, npc, topic, graph: AreaGraph, center_area: str, now_minute: int) -> float:
        cooldown = self._cooldown_penalty(npc, now_minute)
        spatial = self._spatial_bonus(npc.area_id, center_area, graph)
        return (npc.topic_engagement(topic) + npc.personality_bonus
                + npc.relation_bonus + spatial - cooldown)

    def select_candidates(self, npcs, topic, graph, center_area, now_minute) -> list:
        ranked = sorted(npcs, key=lambda n: self.score(n, topic, graph, center_area, now_minute),
                        reverse=True)
        return ranked[: self._max_active]

    # spatial_bonus / cooldown_penalty 按 3.6、3.7 规则实现为纯函数
```

`services/memory_service/service.py`

```python
class MemoryService:
    def __init__(self, memory_repo, retriever, budget):
        self._repo = memory_repo
        self._retriever = retriever
        self._budget = budget

    async def build_context(self, session_id, query, now_minute):
        hot = await self._repo.get_hot_segments(session_id, self._budget.hot_window_minutes)
        events = await self._repo.search_events(session_id, query, limit=self._budget.event_limit)
        events = self._budget.apply(events)   # 按权重 + 相关度裁剪到预算内
        return {"hot": hot, "events": events}

    async def on_long_jump(self, session_id, now_minute):
        old = await self._repo.get_hot_segments(session_id, window_minute=10**9)
        # 调 event_summarize_task 提炼事件 → 入库 → 清空热窗口
        await self._repo.clear_hot(session_id)
```

其余服务（`space / sik / world / timeline`）同构：构造注入所需 Repo 抽象，公开领域方法，不直接碰 LLM SDK。

### 8.5 依赖注入绑定

`core/di.py`

```python
from dependency_injector import containers, providers
from core.db import create_engine, create_write_lock
from persistence.sqlite_memory_repo import SqliteMemoryRepo
from persistence.sqlite_space_repo import SqliteSpaceRepo
from persistence.sqlite_timeline_repo import SqliteTimelineRepo
from persistence.sqlite_character_repo import SqliteCharacterRepo
from persistence.fts_retriever import FtsRetriever
from queue_.memory_queue import MemoryQueue
from queue_.arq_queue import ArqQueue
from llm.factory import LLMFactory
from services.memory_service.service import MemoryService
from services.attention_service.service import AttentionService

class Container(containers.DeclarativeContainer):
    config = providers.Configuration()

    engine = providers.Singleton(create_engine, path=config.db_path)
    write_lock = providers.Singleton(create_write_lock)

    # 队列：内存 / Arq，由配置切换
    queue = providers.Selector(
        config.task_queue_backend,
        memory=providers.Singleton(MemoryQueue),
        arq=providers.Singleton(ArqQueue, redis_url=config.redis_url),
    )

    memory_repo = providers.Factory(SqliteMemoryRepo, engine=engine, write_lock=write_lock)
    space_repo = providers.Factory(SqliteSpaceRepo, engine=engine, write_lock=write_lock)
    timeline_repo = providers.Factory(SqliteTimelineRepo, engine=engine, write_lock=write_lock)
    character_repo = providers.Factory(SqliteCharacterRepo, engine=engine, write_lock=write_lock)
    retriever = providers.Factory(FtsRetriever, engine=engine)

    llm_client = providers.Factory(LLMFactory.create, profile=config.llm_profile)

    memory_service = providers.Factory(MemoryService, memory_repo=memory_repo,
                                       retriever=retriever, budget=config.budget)
    attention_service = providers.Factory(AttentionService, space_repo=space_repo,
                                          character_repo=character_repo,
                                          max_active=config.max_active_speaker)
```

`core/db.py` 负责统一连接参数，是所有存储行为的唯一入口：

```python
from sqlalchemy.ext.asyncio import create_async_engine

def create_engine(path: str):
    return create_async_engine(f"sqlite+aiosqlite:///{path}", connect_args={"timeout": 5})

async def on_connect(conn):
    await conn.exec_driver_sql("PRAGMA journal_mode=WAL")
    await conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    await conn.exec_driver_sql("PRAGMA busy_timeout=5000")
```

`api/deps.py` 通过 FastAPI `Depends` 从容器取服务实例，路由不直接构造对象。

### 8.6 编排任务（一轮主流程）

`llm/tasks/orchestrator_task.py`

```python
async def run_turn(session_id: str, user_input: str):
    # 1. 时间戳：标注耗时、推进剧情时间
    timeline = container.timeline_service()
    now_minute = timeline.advance(user_input)

    # 2. 上下文：记忆 + 世界观 + 角色 + 空间
    ctx = await container.memory_service().build_context(session_id, user_input, now_minute)
    world = await container.world_service().load_context(session_id, user_input)
    graph = await container.space_service().get_or_extract_graph(session_id)
    candidates = container.attention_service().select_candidates(
        npcs=..., topic=user_input, graph=graph, center_area=..., now_minute=now_minute)

    segments: list[Segment] = []
    chain = 0
    while True:
        # 3. B / A 并行生成
        narrative = await narrative_task.run(ctx, world, graph)
        speech = await speech_task.run(ctx, candidates)
        # 4. C 编排：排序、校验、密度控制、signal 判定
        assembled, signal = await orchestrate(narrative, speech, segments)
        segments.extend(assembled)

        # 5. 硬上限检查
        if hit_hard_limit(segments, chain, now_minute):
            signal = "stop"
        if signal != "continue" or chain >= container.config.max_auto_chain():
            break
        chain += 1
        candidates = container.attention_service().reschedule(...)  # 话题变化重跑调度

    # 6. 推送前端 + 归档
    await ws.broadcast(session_id, segments)
    await archive(session_id, segments, now_minute)
```

---

## 9. 前后端契约

### 9.1 REST 接口（示例）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/sessions` | 会话列表 / 新建会话（选世界、主角、开场） |
| GET/DELETE | `/api/sessions/{sid}` | 会话详情 / 删除存档 |
| POST | `/api/sessions/{sid}/turn` | 提交玩家输入，启动一轮生成 |
| POST | `/api/sessions/{sid}/cancel` | 中断当前生成 |
| GET | `/api/sessions/{sid}/segments` | 分页拉取已落库片段（断线重连兜底） |
| GET | `/api/snapshots` | 时间轴节点列表 |
| GET | `/api/snapshots/{node_id}` | 加载节点快照（回看） |
| POST | `/api/snapshots/{node_id}/fork` | 从节点分叉支线 |
| POST | `/api/snapshots/{node_id}/rewind` | 回溯重写（后续节点标废弃） |
| GET/POST | `/api/sik` | 角色卡列表 / 导入 `.sik` |
| GET/PUT/DELETE | `/api/sik/{card_id}` | 卡详情、编辑、删除 |
| POST | `/api/converter/upload` | 上传酒馆卡（PNG/JSON/charx），返回任务 ID |
| GET | `/api/converter/tasks/{task_id}` | 转换进度、结果预览、错误码 |
| POST | `/api/converter/commit` | 确认入库并打包为 `.sik` |
| GET | `/api/world/derived` | 衍生世界观条目管理 |
| GET/PUT | `/api/world` | 世界观 MD 树与条目读写 |
| GET/PUT | `/api/settings` | LLM 配置、引擎参数（写回 `.env` 或配置表） |
| POST | `/api/settings/test-llm` | 连通性测试，返回延迟与模型列表 |
| POST | `/api/assets` | 上传头像 / 背景图，返回本地 URL |

### 9.2 WebSocket 消息

```json
{ "type": "turn_start", "payload": { "turn_id": "t_01", "story_time": 1440 } }
{ "type": "segment", "seq": 3, "payload": { "type": "narrative", "content": "……", "duration": 1 } }
{ "type": "segment", "seq": 4, "payload": { "type": "speech", "char_id": "merchant_01", "name": "商人", "text": "……" } }
{ "type": "status", "payload": { "signal": "stop", "chain_count": 2, "total_duration": 9 } }
{ "type": "turn_end", "payload": { "node_id": "n_88", "usage": { "prompt": 3120, "completion": 640 } } }
```

- `seq` 单调递增，前端按序号去重与补洞；断线重连后以 `GET /segments` 补齐。
- 所有片段先进前端本地列表再落库确认，服务端未发 `turn_end` 前不视为定稿。

前端 `storyStore` 追加片段，按 `type` 渲染 `NarrativeBlock` / `SpeechBubble`；`status` 控制加载态与收尾，`turn_end` 触发时间轴与预算面板刷新。

### 9.3 前端职责边界
- 只渲染后端下发的 `Segment[]` 与面板开关；
- 打分、空间计算、热窗口剪裁、遗忘算法一律不落地前端；
- 类型由 OpenAPI 自动生成，避免结构体漂移；
- 前端保存的唯一「状态」是视图状态（滚动位置、折叠、主题），业务状态一律以服务端为准。

---

## 10. 扩展点

| 需求扩展 | 改动位置 | 上层影响 |
| --- | --- | --- |
| 接入向量检索 | 实现 `RetrieverBase`，DI 绑定 | memory/world service 不动 |
| 新增 LLM 厂商 | 新增适配器 + 配置条目 | 业务代码不动 |
| 更换数据库 | 新增对应 `xxx_repo.py` | service 不动 |
| 导出/导入存档 | `timeline_service` 增加方法 | 打分、记忆逻辑不动 |
| 热点计算外包 Rust | 抽象为独立库/服务，经接口调用 | 上层契约不变 |

---

## 11. 测试与部署

### 11.1 测试分层
- **单元测试**：注意力打分、空间权重、预算裁剪、遗忘档位、适配器参数映射（纯规则优先覆盖）。
- **集成测试**：完整一轮对话、长跃迁重置、快照回看与分叉、`.sik` 打包解包与校验。
- **契约测试**：前后端类型与 OpenAPI 一致；LLM 输出经 Schema 校验的样例回放。

### 11.2 部署
两条路线，一份代码，差异只在配置项：

| 配置项 | 本地一键版 | Docker 版 |
| --- | --- | --- |
| `SIK_DB_PATH` | `./data/sik.db` | `/app/data/sik.db`（挂载 `./data`） |
| `TASK_QUEUE_BACKEND` | `memory` | `memory`（默认）/ `arq`（可选） |
| `SIK_STATIC_DIR` | `./data/assets` | `/app/data/assets` |
| 前端托管 | FastAPI 直接托管 `web/` 静态产物 | 同左，无需 Nginx |

- `start.bat / start.sh`：检测 Python → 建 venv → 装依赖 → `scripts/bootstrap.py`（建目录、建库、跑迁移）→ 启动 → 自动打开浏览器。
- `docker-compose.yml`：单服务，`volumes: ./data:/app/data`；可选 `redis` 服务注释保留，供 `TASK_QUEUE_BACKEND=arq` 时启用。
- 升级策略：一键版替换代码目录、`data/` 不动；Docker 版 `docker compose pull && up -d`，迁移在启动时自动执行。
- 日志记录每个任务的 `provider + model + usage + task_id`，用于成本核算与问题排查。

### 11.3 防腐化红线
1. 规则代码与 LLM 分离，规则必须有单测。
2. Prompt 是配置，阈值与分支不写进 System Prompt。
3. 新结构体先写 Pydantic 模型，禁止裸 dict 流转。
4. 快照包含当时生效的听觉图、角色位置、热窗口、衍生集合，保证回溯不时空错乱。
5. LLM 任务幂等、可追踪；输出未通过 Schema 校验不得入库。
6. **存储只有一条写路径**：任何写入必须走 `core/db.write_session()`；出现第二处 `commit` 视为架构违规。
7. **部署路径不得分叉**：两种部署方式只允许通过环境变量区分，禁止出现「Docker 专用逻辑」。

---

## 12. 文档地图

| 文档 | 内容 |
| --- | --- |
| `SIK-项目设计方案.md`（本文） | 总方案：定位、架构、领域模块、数据模型、技术栈、部署、契约、代码骨架 |
| `backend-doc/01 ~ 11` | 后端各模块实现设计：时间轴、记忆、世界观、行文、发言控制、注意力、听觉空间、角色卡、`.sik`、LLM、持久化 |
| `frontend-doc/00 ~ 12` | 前端总览与模块实现设计：工程约定、外壳路由、通信层、状态、播放器、输入、会话时间轴、角色卡导入、世界观、设置、调试、组件规范、构建测试 |
| `部署方案.md` | 四条部署路线：玩家一键包、Docker/NAS、源码开发、系统服务；含脚本、备份升级、故障排查 |
| `permission-doc`（预留） | 多用户与权限设计，MVP 不启用 |

**阅读顺序建议**：总方案 1–6 章 → 前端 00（看清整体形态）→ 后端 09/10/11（契约与地基）→ 后端 01/02（时间与记忆）→ 其余模块。

---

## 附录 A · 环境变量清单

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SIK_DB_PATH` | `./data/sik.db` | 数据库文件路径 |
| `SIK_DATA_DIR` | `./data` | 存档、素材、卡库根目录 |
| `SIK_STATIC_DIR` | `./data/assets` | 静态素材目录 |
| `SIK_WEB_DIR` | `./web` | 前端构建产物目录 |
| `TASK_QUEUE_BACKEND` | `memory` | `memory` / `arq` |
| `REDIS_URL` | 空 | 仅 `arq` 模式必填 |
| `LLM_PROVIDER` | `openai_compat` | `openai_compat` / `gemini` |
| `LLM_BASE_URL` | 空 | DeepSeek、OpenAI、Ollama 等兼容端点 |
| `LLM_API_KEY` | 空 | 密钥 |
| `LLM_MODEL` | 空 | 默认模型名 |
| `HOT_WINDOW_MIN` | 180 | 热窗口剧情分钟 |
| `TURN_TOKEN_BUDGET` | 1200 | 单轮上下文预算 |

## 附录 B · 版本与兼容策略
- Python ≥ 3.11；Node ≥ 20（仅构建前端时）；SQLite ≥ 3.35（需支持 FTS5）。
- `.sik` 容器版本 1 冻结；新增字段只做可选扩展，读取端必须容忍未知字段。
- 数据库 Schema 一律走 Alembic 迁移，禁止手改 `sik.db` 结构。
