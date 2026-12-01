# 三库全面现代化重构架构规划（`onelife-next/` 修订定稿版）

## Goal Description

本规划在 [001.md](file:///home/antigravity/001.md)、[002.md](file:///home/antigravity/002.md)、[003.md](file:///home/antigravity/003.md) 与 [999.txt](file:///home/antigravity/999.txt) 基础上，按最终确认的 **8 条架构与验收硬修订** 锁定执行方案，采用 **“独立干净 Monorepo（`onelife-next/`）+ 资产先行编译 + 绞杀者模式（Strangler Fig）分阶段重写”**：

1. **彻底淘汰旧底层与过渡包袱**：100% 淘汰 [minorGems](file:///home/antigravity/student570/minorGems) 与旧版 C++98 巨石文件（3.5 万行 `server.cpp`、1.07 万行 `map.cpp`、2.78 万行 `LivingLifePage.cpp`、1.8 万行 `Editor*Page.cpp`）。**彻底移除 `8005` 端口旧版 v441 文本 TCP 兼容桥（`legacy_tcp_bridge.py`）**，不让旧 C++ 文本协议污染新服务端设计。
2. **只读保留外部旧库参照**：[OneLife](file:///home/antigravity/student570/OneLife)、[minorGems](file:///home/antigravity/student570/minorGems)、[OneLifeData7](file:///home/antigravity/student570/OneLifeData7) 保持为外部只读目录；严禁修改 `../OneLifeData7`，严禁将其 2 万+ 原始文件或 C++ 历史复制到 `onelife-next/`。通过 `provenance.lock.json` 记录三库 commit hash、资产溯源与许可记录，待 Phase 3 功能对齐验收后再归档旧库。
3. **100% 线上特性与美术资产零删减**：完整保留 `002.md`（白名单/封禁热更新、`soul_id` 18 岁机制、社交 `1/2/2/2` 与金婚、5 管理员与 VOG、全量中文词典、Web 门户 `:8006/:8007` API 契约、Cloudflare R2 备份）与 `003.md`（`sprites_hd` 2,437 张 PNG + 414 张 `multiplicativeBlend` 清洗、8 张 `ground_*.tga`、深胡桃木 `#16100b` / 琥珀金 `#ffa826` UI 主题、绘本后处理）。

---

## User Review Required

> [!IMPORTANT]
> **8 条架构与验收硬修订（同步写入 `onelife-next/AGENTS.md`）**：
> 1. **覆盖全写入口的 Single-Writer 边界**：
>    - `packages/web-portal` 严禁持有任何可写 SQLite Connection（强制 `mode=ro` 只读查询）。
>    - 所有写操作与热更新（`/activate`、`/admin`、白名单、封禁/解封、管理员变更等）必须通过 `packages/server` **仅绑定在 `127.0.0.1` 的内部管理接口** 执行，严禁暴露到公网；鉴权校验、审计日志落盘与内存状态同步更新全部由 `packages/server` 统一负责。
>    - `legacy_importer` 限定为**仅在停服状态下运行的离线迁移 CLI**，禁止与线上服务端并发写库。
> 2. **彻底删除 `legacy_tcp_bridge.py`**：Phase 2 闭环由 **Python Headless Bot + 200 组黄金玩法回归测试** 验收；图形化联调留给 Phase 3 Godot 4 瘦客户端。
> 3. **锁死跨语言 MessagePack 线格式与测试口径**：
>    - `packages/schema/protocol.py` 统一采用 **Map-based Tagged Struct**（显式 `tag_field="t"`，**严禁 `array_like=True`**，消费端忽略未知字段以保障向后兼容）。
>    - 协议整数字段严格限定在 **signed int64** 范围内，浮点统一 **IEEE-754 float64**。
>    - 跨语言黄金夹具测试口径为：**GDScript 精确解码 Python 夹具 + 往返重编码回 Python 后与原 `msgspec.Struct` 语义完全等价（Round-trip Semantic Equality）**。
> 4. **CI 分阶段门控与停机信号修正**：
>    - `.github/workflows/ci.yml` 拆分为 `python-ci` 与按路径过滤触发的 `godot-ci`（Phase 0–2 不因缺少 Godot 环境阻断）。
>    - 400–500 行模块阈值检查在 CI 中设为**非阻断 Warning**（排除生成代码与测试夹具）。
>    - 优雅停机刷盘信号统一为 **`SIGTERM` / `SIGINT`**（替代旧版 `SIGTSTP`）。
> 5. **区分上游历史瑕疵与致命错误**：资产校验器将上游 `OneLifeData7` 历史遗留孤儿引用显式登记在可审计的 `quirks_allowlist.toml`，与致命错误（语法错误、活跃物品缺图、i18n 占位符错配、`multiplicativeBlend` 清洗失败）严格隔离。
> 6. **Phase 1 必须包含 Semantic Parity Tests**：对照 `../OneLife/gameSource/objectBank.cpp` 与 `transitionBank.cpp` 验证 `_LA`/`_LT`、`reverseUseActor`/`reverseUseTarget`、`-1`/`-2` 哨兵 ID、`Category`/`Pattern` 展开与优先级、容器槽位、`multiplicativeBlend` 与 `sprites_hd` 回退。
> 7. **200 组黄金玩法测试外部溯源**：每条用例必须从原版规则、只读 `../OneLife` 或 `002.md` 提取，记录 `input`、`expected_output` 与 `source_ref`。
> 8. **当前阶段执行边界**：**仅执行 Phase 0 与 Phase 1，严禁提前编写 Phase 2 或 Phase 3 业务代码**，Phase 1 完成后提交《资产编译报告》与《语义测试报告》等待人工审核放行。

---

## Proposed Changes

### 目标 Monorepo 目录树（`/home/antigravity/student570/onelife-next/`）

```text
/home/antigravity/student570/
├── OneLife/                         # [外部只读] 旧版源码与语言/UI 资产参照
├── minorGems/                       # [外部只读] 100% 淘汰，Phase 3 后归档
├── OneLifeData7/                    # [外部只读] 原始数据与 sprites_hd/ground 美术源
└── onelife-next/                    # [新建独立 Monorepo]
    ├── AGENTS.md                    # 架构边界、Single-Writer、线格式、400-500 行红线
    ├── pyproject.toml               # uv workspace (Phase 0-1 先纳入 schema 与 asset-compiler)
    ├── provenance.lock.json         # 三旧库 commit hash、远程地址与许可溯源清单
    ├── .gitignore                   # 忽略 dist/、.godot/、*.sqlite*、缓存产物
    ├── .github/workflows/ci.yml     # 拆分为 python-ci 与路径过滤 godot-ci (+ 非阻断 LOC Warning)
    ├── scripts/check_loc.py         # 400-500 行阈值检查（排除生成代码与测试夹具）
    ├── packages/
    │   ├── schema/                  # [Phase 1] 唯一真理源：msgspec.Struct (资产+Map-tag协议) + GDScript codegen
    │   ├── asset-compiler/          # [Phase 1] OneLifeData7 编译/校验/图集/OGG+WAV + quirks_allowlist.toml
    │   ├── server/                  # [Phase 2 规划，当前严禁编写] AnyIO + SQLite WAL Single-Writer + 127.0.0.1 内管接口
    │   ├── analytics/               # [Phase 4 规划] DuckDB 离线快照分析（隔离于实时循环）
    │   └── web-portal/              # [Phase 4 规划] SQLite mode=ro 只读门户 + 调用 127.0.0.1 内管接口
    ├── client/                      # [Phase 3 规划，当前严禁编写] Godot 4 Compatibility 瘦客户端
    └── tests/
        └── golden/                  # [Phase 1 建基] 跨语言 MsgPack 夹具 + [Phase 2] 200 组带 source_ref 黄金测试
```

### 整体系统架构图（含全写入口 Single-Writer 与内部管理接口边界）

```mermaid
flowchart TB
    ExtData["../OneLifeData7 (只读源)"] --> Compiler["packages/asset-compiler (Phase 1)"]
    Schema["packages/schema (msgspec Map-tagged t)"] --> Compiler
    Schema --> Server["packages/server (Phase 2: AnyIO 权威 Tick)"]
    Schema --> WebPortal["packages/web-portal (Phase 4: 仅 mode=ro 读取)"]
    Schema --> Analytics["packages/analytics (Phase 4: DuckDB 离线快照)"]
    Schema -- "GDScript codegen + Round-trip 夹具" --> Client["client/ (Phase 3: Godot 4 Compatibility)"]

    Compiler -- "dist/assets/vN/ (Atlas PNG + OGG/WAV + MsgPack/SQLite)" --> Server
    Compiler -- "dist/assets/vN/" --> Client

    Client <-- "公网 WebSocket + Map-tagged MsgPack" --> Server
    WebPortal -- "只读 SQLite mode=ro (榜单/生平)" --> SQLiteWAL[("SQLite WAL 数据库")]
    WebPortal -- "写操作请求 (/activate /admin 封禁热更新)" --> LocalAdminAPI["127.0.0.1 内部管理 HTTP/IPC 接口"]
    LocalAdminAPI --> Server
    Server -- "唯一写入口: 有界队列 + 脏块合并 (独立 OS 线程)" --> WriterThread["Single-Writer Persistence Worker (SIGTERM/SIGINT 优雅刷盘)"]
    WriterThread --> SQLiteWAL
    OfflineCLI["legacy_importer (仅停服状态运行)"] -. "停服迁移" .-> SQLiteWAL
```

---

### Phase 0：工作区骨架、规范与分阶段 CI（本轮执行）

1. **`onelife-next/AGENTS.md`**：完整固化 8 条硬约束、包依赖方向、禁 Pydantic、BasedPyright Strict + Ruff、Single-Writer 边界、Map-based Tagged Struct（`tag_field="t"`，禁 `array_like=True`，int64/float64）、`SIGTERM`/`SIGINT` 优雅停机、400–500 行审查门槛。
2. **`onelife-next/provenance.lock.json`**：精确锁定当前只读三库 commit hash（`OneLife`: `96faadc5f60d357d2363c5b5294ebb761b8ee4b8`，`OneLifeData7`: `60d01c496caeb7a6c5d412a8eba3738bd158545f`，`minorGems`: `6cbb927f28728a6372df40e5416336a224055a54`）、版本基线（`v441`）与许可声明。
3. **`onelife-next/pyproject.toml`**：`uv` workspace 首批纳入 `packages/schema` 与 `packages/asset-compiler`；配置 `basedpyright` (`typeCheckingMode = "strict"`)、`ruff`、`pytest`。
4. **`onelife-next/.github/workflows/ci.yml`**：
   * `python-ci`：执行 `uv run ruff check .`、`uv run ruff format --check .`、`uv run basedpyright`、`uv run pytest`，以及 `python3 scripts/check_loc.py`（仅输出 Warning，`exit 0` 不阻断）。
   * `godot-ci`：使用 `paths: ['client/**', 'tests/golden/**']` 路径过滤触发，Phase 0–2 不因无 Godot 环境阻断主干。

---

### Phase 1：`packages/schema` 与 `packages/asset-compiler`（本轮执行并止步验收）

#### [NEW] `onelife-next/packages/schema/`
* `version.py`：`ASSET_SCHEMA_VERSION = 1`、`PROTOCOL_VERSION = 442`（与整数 int64 / float64 约束说明）。
* `assets.py`：不可变 `msgspec.Struct(frozen=True)` 定义 `SpriteMeta`、`SpriteLayer`、`ObjectTags`、`ObjectSlot`、`ObjectDef`、`TransitionRule`、`CategoryDef`、`AnimationSound`、`AnimationTrack`、`AnimationDef`、`AtlasEntry`、`I18nBundle`、`CompiledAssetManifest`。
* `protocol.py`：全量采用 **`msgspec.Struct(tag_field="t", tag=..., frozen=True)`**（**严禁 `array_like=True`**，默认忽略未知字段），涵盖 `002.md`（认证、角色、`SOUL` 18+ 觉醒、`REL` 社交邀约/状态/金婚、`ROLE`/`VOG`/`ACMD`）及核心世界同步（`WelcomeSnapshot`、`ChunkDeltaBatch`、`EntityDeltaBatch`、`TileAction`、`PlayerMove`、`SayChat`、`DeathSummary`）；所有整型字段校验在 signed int64 区间，浮点使用 float64。
* `codegen_gdscript.py`：根据 `protocol.py` 生成协议标签常量与跨语言黄金二进制测试夹具（`tests/golden/fixtures/*.msgpack`）。

#### [NEW] `onelife-next/packages/asset-compiler/`
* **`parsers/`**（每个模块 < 400 行）：
  * `sprites_parser.py`：解析 `sprites/*.txt`（tag、multiplicativeBlend、centerAnchorX/Y、author、noFlip/remappable）。
  * `objects_parser.py`：严格对齐 `../OneLife/gameSource/objectBank.cpp`（1100–1950 行）解析所有字段（`#biomes_...`、`numSlots#timeStretch`、`containable`/`containSize`/`vertSlotRot`、`permanent`/`minPickupAge`、`heldInHand`/`rideable`、`blocksWalking`/`wall`/`floor`、`foodValue`、`heatValue`、`rValue`、`person`/`male`、`deadlyDistance`/`useDistance`、`sounds`、`numUses`/`useChance`、`sprite` 图层与 `useVanish`/`useAppear`、`$N` 变量对象）。
  * `categories_parser.py`：解析 `categories/*.txt`（`pattern`、`probSet`、对象列表及权重）。
  * `transitions_parser.py`：解析 `transitions/*.txt`（文件名 `_LA`/`_LT`/`_L`、`-1`/`-2` 哨兵、11 位参数字段、`comment`、`author`）。
  * `animations_parser.py`：解析 `animations/*.txt`（`type`、`extraIndex`、`randStartPhase`、`forceZeroStart`、`soundParam`、20 浮点 `animParam` 与 `slotAnim`）。
  * `i18n_parser.py`：解析 `Chinese.txt`、`English.txt`、`objects_Chinese.txt`（键与 printf 占位符校验）。
* **`expanders/`**（严格复刻 `objectBank.cpp` 2332–2550 行 与 `transitionBank.cpp` 388–1674 行 语义）：
  * `object_expander.py`：生成 `useDummy`（`numUses > 1`）与 `variableDummy`（`$N`）虚拟对象定义及图元显隐映射。
  * `transition_expander.py`：按固定顺序执行 1) `Category` 展开与先父覆盖/具体覆盖优先级；2) `Pattern` 展开；3) `GenericUse` 展开（两轮）；4) `UsedObject` 展开（`+becomeUseN`、`reverseUseActor`/`Target`、`noUseActor`/`Target`、`actorMinUseFraction`/`targetMinUseFraction`、跨端/按比例透传、`_LA`/`_LT`、`useChance` 未变化回退）；5) `Variable` 转变展开。
* **`validators/`**：
  * `quirks_allowlist.toml`：显式登记上游 `OneLifeData7` 历史遗留孤儿引用（每条带原因分类与可审计清单）。
  * `integrity_validator.py`：区分历史 allowlist 与致命错误（语法解析失败、活跃物品缺贴图、活跃转变引用不存在对象、i18n 占位符不对称、`redraw_manifest.csv` 断链、`multiplicativeBlend=1` 精灵透明区非近白校验）。
* **`packers/`**：
  * `atlas_packer.py`：MaxRects 打包 `2048x2048` PNG 图集（优先加载 `sprites_hd/<id>.png`，未命中回退 `sprites/<id>.tga`；同步复制 8 张 `ground_*.tga`、字体与 SVG UI 图标）。
  * `audio_transcoder.py`：将 `sounds/*.aiff` 转码为规范化 `.wav` / `.ogg`（若环境有 `ffmpeg`/`oggenc` 则转 Ogg Vorbis，否则无损转为规范 PCM `.wav` 并保留现有 `.ogg`），确保 Godot 4 原生直读。
  * `bundle_writer.py`：输出 `world_data.msgpack`、`world_data.sqlite`（只读快照）、`atlas_*.png`、`manifest.json`（含 SHA-256）。

---

### Phase 2–4 规划摘要（当前严禁编写代码，仅更新架构契约）

* **Phase 2（`packages/server`）**：AnyIO 固定 Tick 权威服务端 + WebSocket/Map-tagged MsgPack + 独立 OS 线程 SQLite WAL Single-Writer Worker（仅由 `server` 写库，暴露 `127.0.0.1` 内部管理接口，`SIGTERM`/`SIGINT` 优雅刷盘）+ 离线停服 `legacy_importer` CLI。**无 `legacy_tcp_bridge.py`**；由 Python Headless Bot 与 **200 组带 `source_ref` 外部溯源的黄金玩法回归测试** 验收。
* **Phase 3（`client/`）**：Godot 4 Compatibility 瘦客户端（严格类型 GDScript、WebSocket + 纯 GDScript MessagePack、运行时加载 `dist/assets/` PNG 图集 + Ogg/WAV + MsgPack 元数据、复刻 `v441` 深木金框主题与绘本着色器、中文 IME）。
* **Phase 4（`packages/web-portal`、`packages/analytics`、`client/addons/onelife_editor`）**：`web-portal` 强制使用 SQLite `mode=ro` 只读查询并通过 `127.0.0.1` 内部管理接口触发写操作与热更新（完整保持 `:8006/:8007` 契约与 `ol_admin_sess`/`ol_player_sess` 隔离）；DuckDB 离线分析；Godot 可视化编辑器插件；Cloudflare R2 备份适配。

---

## Verification Plan（Phase 0 & Phase 1 本轮门控）

### Automated Tests
1. **代码质量与静态检查**：
   ```bash
   cd /home/antigravity/student570/onelife-next
   uv run ruff check .
   uv run ruff format --check .
   uv run basedpyright
   uv run python scripts/check_loc.py
   ```
2. **Schema 与跨语言线格式校验**：
   * `packages/schema/tests/`：验证 Map-based Tagged Struct（含 `"t"` 鉴别字段、非数组编码、未知字段忽略、signed int64 边界、IEEE-754 float64 精度）及黄金夹具字节生成。
3. **Semantic Parity Tests（对照 `objectBank.cpp` & `transitionBank.cpp` 真实边界样本）**：
   * 逐项测试 `_LA` / `_LT` / `_L` 耗尽分支、`reverseUseActor` / `reverseUseTarget`、`noUse`、`-1` / `-2` 哨兵 ID、`Category` 先父优先与具体覆盖、`Pattern` 同步展开、容器 `numSlots`/`slotSize`/`timeStretch`/`containSize`、`useDummy`/`variableDummy` 展开、`multiplicativeBlend` 白底检测与 `sprites_hd` 回退。
4. **全量 `../OneLifeData7` 编译验收**：
   ```bash
   uv run onelife-compile-assets --data-dir ../OneLifeData7 --lang-dir ../OneLife/gameSource/languages --ui-dir ../OneLife/gameSource/ui --out ./dist/assets/v441 --allowlist ./packages/asset-compiler/quirks_allowlist.toml --strict
   ```
   * 确认 `../OneLifeData7` 零改动，产出《资产编译报告》与《语义测试报告》并暂停等待人工放行。
