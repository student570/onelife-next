# AGENTS.md — `onelife-next` 架构与工程红线规范

本仓库为 `OneLife` / `OneLifeData7` / `minorGems` 全面现代化重构的主工作区。所有参与开发的人类工程师与 AI Agent **必须严格遵守以下不可违背的工程规范**：

## 1. 外部旧仓库只读红线
- 外部平级目录 `../OneLife`、`../minorGems`、`../OneLifeData7` **严禁修改**，仅作只读源码参照与资产源目录。
- 严禁将 `../OneLifeData7` 的 20,000+ 零散文本/媒体文件或旧 C++ Git 历史复制到 `onelife-next/` 中；溯源信息统一记录在 `provenance.lock.json`。

## 2. 包边界与依赖方向
- `packages/schema/`：唯一真理源（资产与协议 `msgspec.Struct` 定义），**严禁任何运行时 I/O**（禁止 import `sqlite3`、`anyio`、`duckdb`、文件/网络操作）。
- `packages/asset-compiler/`：仅依赖 `packages/schema/`，将外部 `../OneLifeData7` 编译打包至受 `.gitignore` 忽略的 `dist/assets/`。
- `packages/server/`（Phase 2）：仅允许从 `packages/schema/` 导入模型，**严禁 import `duckdb` 或 `pydantic`**；**严禁引入旧版 8005 端口文本 TCP 兼容桥（`legacy_tcp_bridge.py`）**。
- `packages/web-portal/`（Phase 4）：**严禁持有任何可写 SQLite Connection**（强制使用 `mode=ro` 只读查询）。所有写操作与热更新（`/activate`、`/admin`、白名单、封禁/解封、管理员变更）必须通过 `packages/server` 仅绑定在 `127.0.0.1` 的内部管理接口执行。
- `packages/analytics/`（Phase 4）：DuckDB 仅用于离线日志与快照分析，**严禁在实时游戏循环中使用**。

## 3. 覆盖全写入口的 Single-Writer 与停机规范
- SQLite WAL 数据库的唯一线上写入口为 `packages/server` 内部运行在**独立 OS 线程**的 `Single-Writer Persistence Worker`（负责脏块合并、批量事务、`busy_timeout`、背压队列与受控 WAL checkpoint）。
- 内部管理接口（`127.0.0.1`）的权限校验、审计日志落盘及对应内存状态同步更新全部由 `packages/server` 统一负责，严禁暴露至公网。
- `legacy_importer` 明确限定为**仅在停服状态下运行的离线迁移 CLI**，禁止与线上服务端并发写库。
- 服务端优雅停机刷盘信号统一为 **`SIGTERM` / `SIGINT`**。

## 4. 类型安全与严禁 Pydantic
- **严禁使用 `pydantic`**；全库统一使用 **`msgspec.Struct`**。
- 全库强制通过 **`basedpyright`（`typeCheckingMode = "strict"`）** 与 **`ruff`** 零错误门控。
- 遵循 **Functional Core / Imperative Shell**：资产定义、协议消息、规则求值与状态增量事件保持纯函数与不可变；权威 Tick 循环内部仅对内存 Chunk 网格与实体表执行原地更新。

## 5. 跨语言 MessagePack 线格式铁律
- `packages/schema/protocol.py` 统一采用 **Map-based Tagged Struct**（显式 `tag_field="t"`，**严禁 `array_like=True`**），消费端忽略未知字段以保持向后兼容。
- 协议整数字段严格限定在 **signed int64** 范围内，浮点统一 **IEEE-754 float64**。
- 跨语言黄金夹具验收口径：**GDScript 精确解码 Python 夹具 + 往返重编码回 Python 后与原 `msgspec.Struct` 语义完全等价（Round-trip Semantic Equality）**。

## 6. 客户端与模块化规范
- `client/`（Phase 3）限定为 **Godot 4 Compatibility 渲染器（OpenGL 3.3 / GLES 3.0）+ 严格静态类型 GDScript（警告视为错误）**，不使用 C#/C++/GDExtension（除非 Profile 实测确有瓶颈）。
- 客户端运行时动态加载 Phase 1 编译产物（PNG 图集、Ogg Vorbis / WAV 音频、版本化元数据），不在 Git 中预烘焙数千个 `.tres` 文件。
- **单文件 400–500 行审查红线**：业务源码文件超出 500 行应按职责拆分（CI 通过 `scripts/check_loc.py` 输出非阻断 Warning，排除生成代码与测试夹具）。
- **黄金测试外部溯源**：200 组黄金玩法回归测试必须从原版规则、只读 `../OneLife` 或 `002.md` 提取，每条必须附 `input`、`expected_output` 与 `source_ref`。

## Shell 与工具调用硬约束（执行每条命令前必须自检）

- **命令降噪**：`rtk` 可用时，所有 `git`、测试、构建类命令优先加前缀 `rtk` 执行；若不可用，必须通过 `| head -n 50`、`--tb=short`、`-q` 等参数截断输出。
- **代码定位与切片**：严禁直接 `cat` 或整文件读取超过 200 行的代码。先用 `rg -n` 或 `ast-grep` (`sg`) 定位符号和行号，再用局部行范围读取目标函数。
- **结构化数据查看**：禁止直接打印大体积 JSON/CSV/日志。JSON 先用 `jq` 看结构（如 `keys` / 前 3 条），表格或日志先看表头和行数，大输出先重定向到 `/tmp/` 再按关键词过滤。
- **查外部文档**：不确定新版库 API 时，优先用 `mcp2cli`（先跑 `--help` 确认参数）按需查询外部文档端点，或直接检视本地虚拟环境里的源码定义，禁止靠猜测反复试错。
