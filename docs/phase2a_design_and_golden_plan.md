# Phase 2A《最小垂直闭环设计方案 + 200 组黄金玩法测试分类溯源清单》

> 说明：本方案为 **Phase 2 放行前的前置架构设计**，严格遵循“先最小闭环、后分批合入完整玩法”的渐进策略；当前尚未编写任何 `packages/server/` 业务代码。

---

## 一、Phase 2 分批实施策略与 Phase 2A 最小垂直闭环设计

### 1.1 分批规划总览
* **Phase 2A（第一批：最小垂直闭环）**：跑通 `Headless Bot <-> WebSocket + MsgPack <-> Server Runtime <-> Tick Engine <-> World State <-> Single-Writer Persistence (SQLite WAL)` 端到端闭环，验证并发模型、背压、断线重连、`SIGTERM`/`SIGINT` 优雅落盘与 `127.0.0.1` 内管通道边界。
* **Phase 2B（第二批：核心世界仿真）**：合入纯函数 `TransitionEngine`、`TimingWheel`（腐烂/生长）、`Container` 嵌套、`Survival`（饥饿/体温/衰老/死亡出生）。
* **Phase 2C（第三批：002.md 私服生态 + 200 黄金回归）**：合入账号白名单热重载、`soul_id`（18 岁显现与禁自命名）、`SocialService`（`1/2/2/2` 与金婚）、`AdminService`（5 管理员、`Shift+V` VOG、斜杠指令与审计）、`life_history` / `relation_history` 并跑通全量 200 组黄金回归测试。

### 1.2 Phase 2A 最小垂直闭环架构图

```mermaid
flowchart LR
    Bot["Headless Bot (tests/bot)"] <-- "WebSocket + Map-tagged MsgPack (tag_field='t')" --> GW["ws_gateway.py (AnyIO TaskGroup)"]
    AdminCaller["127.0.0.1 Internal Admin Caller"] -- "仅 loopback HTTP/IPC" --> AdminAPI["internal_admin.py (权限+审计+热状态同步)"]
    GW --> Runtime["ServerRuntime (AnyIO structured concurrency + SIGTERM/SIGINT)"]
    AdminAPI --> Runtime
    Runtime -- "Ingress Event Queue" --> Tick["TickEngine (20 Hz 固定步长)"]
    Tick -- "纯函数求值 -> list[StateDelta]" --> Core["Functional Core (move/ping/minimal tile)"]
    Core -- "StateDelta" --> Tick
    Tick -- "原地更新" --> World["WorldState (32x32 ChunkGrid + EntityTable + AOI)"]
    Tick -- "DirtyChunk Coalescing (有界队列背压)" --> Writer["PersistenceWorker (独立 OS Thread + SQLite WAL)"]
    Writer --> SQLite[("onelife.sqlite (WAL + busy_timeout)")]
    Tick -- "AOI ChunkDeltaBatch / EntityDeltaBatch" --> GW
```

### 1.3 Phase 2A 模块切分（严格单文件 <= 450 行，严禁 Pydantic，BasedPyright Strict）

| 模块路径 | 职责边界 | 关键约束 |
| --- | --- | --- |
| `packages/server/src/onelife_server/config.py` | 服务端启动配置与外部 `server_world.msgpack` 加载（调用 `decode_server_world`） | 启动强制校对 `SERVER_WORLD_SCHEMA_VERSION` 与 `data_version` |
| `packages/server/src/onelife_server/world/chunk_grid.py` | `32x32` 紧凑空间分块、`TileState` 存储、Dirty 标记集合、AOI 视野切片 | 内存原地更新仅允许在 `TickEngine` 线程/协程中执行 |
| `packages/server/src/onelife_server/world/entities.py` | 在线玩家/实体表、位置与朝向状态、基础出生与离场清理 | 零 I/O，纯数据结构操作 |
| `packages/server/src/onelife_server/core/step_kernel.py` | **Functional Core**：接收只读快照与输入事件（`PlayerMove`、`TileAction(pickup/drop)`、`Ping`），输出不可变 `StateDelta` 列表 | 纯函数，零副作用，可直接毫秒级单测 |
| `packages/server/src/onelife_server/persistence/sqlite_writer.py` | **独立 OS 线程 Single-Writer Worker**：独占唯一可写 `sqlite3.Connection`（`WAL`、`synchronous=NORMAL`、`busy_timeout=5000`），消费有界脏块队列执行批量事务合并落盘与受控 `wal_checkpoint(PASSIVE)` | 队列满时执行背压策略；收到 `SIGTERM`/`SIGINT` 排空队列全量刷盘后退出 |
| `packages/server/src/onelife_server/net/ws_gateway.py` | WebSocket 二进制网关（`anyio` + `wsproto`），使用 `encode_msg` / `decode_client_msg` 收发 Map-tagged MsgPack，每个连接独立 `CancelScope` | **严禁 `legacy_tcp_bridge.py`**；严格隔离网络异常不拖垮主 Tick |
| `packages/server/src/onelife_server/net/internal_admin.py` | 仅绑定 **`127.0.0.1`** 的内部管理接口（Phase 2A 预留 `/health` 与 `/internal/ping` 骨架，Phase 2C 接入鉴权与热更新） | 禁止绑定 `0.0.0.0`；权限校验/审计/内存同步全由服务端自闭环 |
| `packages/server/src/onelife_server/runtime.py` | `ServerRuntime` 编排：`anyio.create_task_group()` 拉起 `TickEngine`、`WSGateway`、`InternalAdmin` 与 `PersistenceWorker` 生命周期，注册 `SIGTERM`/`SIGINT` 信号句柄 | `structlog` 结构化日志；零 `duckdb` 依赖 |
| `packages/server/tests/test_phase2a_vertical_slice.py` | Phase 2A 闭环验收测试：拉起真实 `ServerRuntime` + `Headless Bot` 通过真实 WebSocket 握手登录、移动、拾放物体、触发脏块落盘、重启后从 SQLite WAL 恢复状态 | 断言端到端状态一致与优雅停机零数据丢失 |

### 1.4 Phase 2A 闭环验收标准
1. `Headless Bot -> WebSocket -> ws_gateway -> TickEngine -> WorldState -> StateDelta -> Bot` 完整往返延迟与序列号一致。
2. 脏块通过有界队列进入独立 OS 线程 `PersistenceWorker`，在批量合并后写入 `onelife.sqlite`（WAL 模式）。
3. 向进程发送 `SIGTERM` 后，服务端在超时阈值内排空写入队列、执行 WAL checkpoint 并退出码 `0`；再次启动服务端加载同一 `onelife.sqlite` 后，此前 Bot 放置的物体与坐标状态 **100% 持久化保留**。

---

## 二、200 组黄金玩法回归测试分类溯源清单（Phase 2B/2C 目标矩阵）

> 遵守硬修订第 7 条：**禁止凭空造用例或用自身实现反推预期**。以下 200 组用例全部从只读旧源码（`../OneLife/`、`../OneLifeData7/`）与 `002.md` 线上规则中提取，每条落盘夹具均携带 `{ id, category, input, expected_output, source_ref }` 字段。

| 序号 | 大类名称 | 用例数 | 涵盖测试场景与代表性境界样例 | 外部权威溯源 (`source_ref`) |
| --- | --- | ---: | --- | --- |
| **1** | **基础合成与生火冶铁链** | **25** | 打火石敲击树皮引火、风箱鼓风木炭窑、坩埚炼铁/锻造铁砧工具、陶窑烧制土坯与陶碗（含中间态冷却） | `OneLifeData7/transitions/`（如 `34_47.txt`、`263_*`、`515_*`）、[server.cpp](file:///home/antigravity/student570/OneLife/server/server.cpp#L3467-L3480) |
| **2** | **农业耕作、水源与烹饪** | **25** | 醋栗灌木采摘与施肥复原、胡萝卜种植/浇水/收获种子、水井打水（深井/干涸/水桶）、面团发酵/派烘焙与煮汤 | `OneLifeData7/transitions/`（`0_30_L.txt`、`141_143`）、[transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L2066-L2154) |
| **3** | **工具使用次数、`_LA`/`_LT` 与 `reverseUse`** | **25** | 多用工具递减（`numUses>1`）、`_LA` 耗尽坏掉、`_LT` 目标耗尽、`_LT + reverseUseTarget`（粘土坑回填）、`useChance < 1.0` 概率损耗与 `noChange` 回退、`+becomeUseN` 标签 | [transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L861-L1496)、`126_409_LT.txt`、`1300_1287.txt` |
| **4** | **自动衰减、时间轮与 `-1`/`-2` 哨兵** | **20** | 正数 `autoDecaySeconds` 定时腐烂（热煤熄灭/尸体白骨）、负数 `epochAutoDecay` 跨周期衰减、`-1` 通用手势、`-2` 玩家主动触发（如打水/采摘） | [transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L165-L167)、[server.cpp](file:///home/antigravity/student570/OneLife/server/server.cpp#L31700-L32100) |
| **5** | **容器槽位、嵌套、锁定与时间拉伸** | **20** | 篮子/手推车/马车/背包存取（`numSlots`、`containSize <= slotSize` 校验）、`slotsLocked` 锁定行为、`timeStretch` 延缓容器内腐烂速率、衣物穿脱 (`clothing=t/b/s/h/p`) | [objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L1156-L1170)、[objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L1531-L1585)、[server.cpp](file:///home/antigravity/student570/OneLife/server/server.cpp#L3507-L3570) |
| **6** | **变量对象(`$N`)、类别(`Category`)与概率集(`probSet`)** | **15** | 钥匙/门 `$10` 同步匹配开锁（`917_922`）、`+varNumeral` 编号、`Category` 先父优先级覆盖、`Pattern` 同步映射、`probSet` 确定性区间抽样 | [objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L2441-L2550)、[categoryBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/categoryBank.cpp#L977-L1005) |
| **7** | **饥饿、温度、YUM、医疗与伤害** | **20** | 不同食物 `foodValue` 恢复、连续不重样 `+YUM` 奖励、渴望（Craving）加分、热源 `heatValue` + 衣物 `rValue` + 地表 `groundHeat` 综合体温、医疗绷带/蛇毒/野兽攻击（`deadlyDistance`） | [server.cpp](file:///home/antigravity/student570/OneLife/server/server.cpp#L4761-L4950)、`cravings.cpp`、`foodLog.cpp` |
| **8** | **出生（Eve/投胎）、年龄、死亡与谱系** | **15** | 无母亲时 Eve 出生选址、有母亲时婴儿出生抱起/喂养、`minPickupAge` / `maxPickupAge` 抱起限制、60 岁寿终、死亡标记生成与 `life_history` 记录 | [server.cpp](file:///home/antigravity/student570/OneLife/server/server.cpp#L4077-L4200)、`lineageLog.cpp`、`ageControl.cpp` |
| **9** | **`002.md` 灵魂系统（18 岁）与当局关系系统** | **20** | `<18` 严禁下发 `SOUL` 且拦截 `I AM ...` 自命名；`>=18` 广播 `SOUL`；`/invite`、30s 过期、`/accept`、`/decline`、`/unrel`、`lover(1)/bestie(2)/bro(2)/family(2)` 槽位上限、8 格近邻减饿/基友移速/恋人温差/金婚(`>=50`)、死亡断线立即解散 | [002.md](file:///home/antigravity/002.md#L59-L76)、[socialSystem.cpp](file:///home/antigravity/student570/OneLife/server/socialSystem.cpp#L1-L712)、[adminProtocol.h](file:///home/antigravity/student570/OneLife/commonSource/adminProtocol.h) |
| **10** | **`002.md` 账号鉴权、管理员/VOG 与 Single-Writer 边界** | **15** | 最多 5 名管理员校验、普通玩家 `VOGS`/`ACMD` 拦截记审计、`/who /tp /summon /spawn /age /heal /kick /ban /unban`、`127.0.0.1` 内管热更新白名单/封禁与内存同步、`SIGTERM` 优雅落盘 | [002.md](file:///home/antigravity/002.md#L50-L53)、[accountAuth.cpp](file:///home/antigravity/student570/OneLife/server/accountAuth.cpp#L1-L847)、[adminCommands.cpp](file:///home/antigravity/student570/OneLife/server/adminCommands.cpp#L1-L411) |
| **合计** | **10 大类全覆盖** | **200** | 全部用例均附外源 `source_ref` 追溯字段 | `OneLife/` + `OneLifeData7/` + `002.md` |
