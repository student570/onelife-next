# AGENTS.md — `onelife-next` 技术栈与工程规范

本仓库为 `https://github.com/student570/minorGems-2.git` / `https://github.com/student570/OneLife-2.git` / `https://github.com/student570/OneLifeData7-2.git` 全面现代化重构的主工作区。所有参与开发的人类工程师与 AI Agent **必须严格遵守以下技术栈与不可违背的工程规范**：

---

## 1. 核心技术栈与目录结构

- **语言与包管理**：Python 3.12+（`uv` workspace monorepo，零 `os.environ` 依赖，所有配置通过 CLI 参数或 `chmod 600` 配置文件传入）+ Godot `4.3-stable`（GDScript）。
- **核心依赖库**：
  - 序列化与线格式：`msgspec`（资产与协议唯一真理源，**严禁使用 `pydantic`**）。
  - 异步网络与 HTTP/WS：`anyio`、`wsproto`、`h11`、`structlog`。
  - 持久化与备份：SQLite WAL（单写者线程模型）+ Cloudflare R2 离线/定时备份。
  - 公网接入与进程托管：`systemd`（`127.0.0.1` 回环监听）；Web 门户（`onelife-portal`）与静态资产分发（R2）走 Cloudflare（`cloudflared` / R2），**实时游戏 WebSocket 流量允许通过 Nginx/Caddy TLS 反代直连公网端口**（避免跨区中转高延迟与抖动），仅在无直连条件时回退 `cloudflared`。
  - 质量门控：`ruff`、`basedpyright`（`typeCheckingMode = "strict"`）、`pytest`。
- **Workspace 成员**：
  - `packages/schema/`：共享 `msgspec` 协议、资产与 Bundle Schema 及 GDScript 代码生成器（`onelife_schema.codegen`）。**严禁任何运行时 I/O**（禁止 import `sqlite3`、`anyio`、文件/网络操作）。
  - `packages/asset-compiler/`：仅依赖 `packages/schema/`，将只读外部上游资产目录（`../OneLifeData7`，对应 `OneLifeData7-2.git` 本地检出）编译打包至 `dist/assets/`（图集 PNG、OGG/WAV 音频、`server_world.msgpack`、`client_catalog.msgpack`、`client_animations.msgpack`）。
  - `packages/server/`：权威 20 Hz 游戏服务端（`onelife-server`）、WebSocket 网关、SQLite WAL Single-Writer 持久化、127.0.0.1 内部管理接口及 R2 备份 CLI。仅允许从 `packages/schema/` 导入模型，**严禁引入旧版文本 TCP 兼容桥**。
  - `packages/web-portal/`：只读 SQLite Web 门户与回环管理代理（`onelife-portal`），**严禁持有任何可写 SQLite Connection**（强制 `mode=ro`）；所有写操作必须转发至 `127.0.0.1` 内部管理接口。
  - `client/`：Godot 4.3-stable 瘦客户端（`GL Compatibility` 渲染器 + 严格静态类型 GDScript）。
  - `scripts/` & `deploy/`：隔离工作区发布构建/校验脚本（`build_release.py`、`release_verify.py`）与加固版 `systemd` 单元模板。

---

## 2. 上游参照与 AI Agent 开发红线

- **上游只读与规格优先**：外部 `minorGems-2`、`OneLife-2`、`OneLifeData7-2` 仅作为**只读行为规格参考与数据资产来源**，严禁向其目录执行任何写入或修改操作。重构服务端与客户端逻辑时，须先提炼核心规则与状态边界，再按现代架构实现，**严禁 1:1 机械翻译旧版 C++ 全局状态与过程式补丁代码**。
- **严禁绕过质量门控**：不得为快速通过检查而随意添加 `# type: ignore`、`# noqa`、`cast(Any, ...)`、`Any` 退化类型或 `@pytest.mark.skip`；若因底层第三方库限制确需豁免，必须附带明确的英文/中文原因注释并限定到具体规则码。
- **闭环交付原则**：任何代码或协议变更都必须新增/同步对应单元测试或夹具验证，并在完成第 6 节全部门控命令且零错误通过后，方可宣告任务完成。

---

## 3. 20 Hz 主循环、Single-Writer 与停机规范

- **事件循环零阻塞**：20 Hz 权威仿真单帧预算为 50 ms。**严禁在 `anyio` 主事件循环线程中执行任何同步磁盘或 SQLite I/O**，所有持久化写入必须经由内存背压队列异步投递给写者线程。
- **AOI 节流与分帧下发**：服务端须限制单 Tick 新区块生成数量与单连接下发字节预算，优先推送玩家视口内近景区块，远景区块按帧平滑补发，防止跑图/高速移动时客户端瞬时水合尖峰。
- **Single-Writer 持久化**：SQLite WAL 数据库的唯一线上写入口为 `packages/server` 内部运行在**独立 OS 线程**的 `Single-Writer Persistence Worker`（负责脏块合并、批量事务、`busy_timeout`、背压队列与受控 WAL checkpoint）。
- **内部管理面隔离**：内部管理接口（`127.0.0.1:8008`）的权限校验、审计日志落盘及内存状态同步更新全部由 `packages/server` 统一负责，严禁暴露至公网。
- **停机与鉴权**：
  - 服务端优雅停机刷盘信号统一为 **`SIGTERM` / `SIGINT`**（须确保背压队列排空并完成安全 checkpoint 后退出）。
  - 公网部署强制开启 `--require-local-auth`，仅放行 `accounts.tsv` 中 `status == "active"` 且密钥匹配的账号。

---

## 4. 跨语言 MessagePack 线格式铁律

- `packages/schema/protocol.py` 顶层消息信封统一采用 **Map-based Tagged Struct**（显式 `tag_field="t"`），消费端忽略未知字段以保持向后兼容；**高频大负载字段（如 `chunk_delta` 地格列表、生物群系数组）优先采用扁平定长数组或列式紧凑二进制（`bytes`）并支持按需压缩**，避免逐地格重复编码字符串键导致客户端解码分配尖峰。
- 协议整数字段严格限定在 **signed int64** 范围内，浮点统一 **IEEE-754 float64**。
- 跨语言黄金夹具验收口径：**GDScript 精确解码 Python 夹具 + 往返重编码回 Python 后与原 `msgspec.Struct` 语义完全等价（Round-trip Semantic Equality）**。

---

## 5. 客户端与模块化规范

- `client/` 限定为 **Godot 4.3 Compatibility 渲染器（OpenGL 3.3 / GLES 3.0）+ 严格静态类型 GDScript（零 `:=`、零无类型声明、警告视为错误）**。
- 客户端运行时动态加载编译产物（PNG 图集、Ogg Vorbis / WAV 音频、MsgPack 元数据），不在 Git 中预烘焙数千个 `.tres` 文件。
- **大资产与局内 60 FPS 性能红线**：
  - 启动阶段全量编译产物（如 `client_catalog.msgpack`、`client_animations.msgpack`）的解析须在后台线程/分帧加载完成，禁止长时间阻塞渲染主线程。
  - 局内主线程单帧耗时预算 **≤ 16 ms（60 FPS）**，区块水合严格分帧（单帧 ≤ 2~3 ms）。
  - 强制实行 **视野外裁剪/休眠（仅更新屏幕内 + 2 格缓冲的动画与节点）** 与 **地格节点对象池复用**；静态高频地格物体优先使用合批渲染（`_draw` / `RenderingServer`）替代每格创建大量独立 `Sprite2D` 子树，热路径（`_process`、WS 解包）禁止产生高频临时 `Dictionary`/`String` 分配。
- **单文件行数与静态审查红线**：核心 `.gd <= 400` 行、核心 `.py <= 500` 行，超出阈值应按职责拆分（CI 通过 `scripts/check_loc.py` 输出非阻断 Warning，排除生成代码与测试夹具；同时扫描手写 `.gd` 中的禁用语法如 `:=`）。

---

## 6. 全量验证门控

每次提交或交付前必须按序运行并通过以下检查（若本机已安装 Godot 4.3 CLI，须同步执行客户端无头校验）：

```bash
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync basedpyright
uv run --no-sync python -m onelife_schema.codegen --check client/scripts/protocol/generated_protocol.gd
uv run --no-sync python scripts/check_loc.py
uv run --no-sync pytest -q
# Godot 客户端无头加载与静态语法门控（需环境中存在 godot4.3 可执行文件）
godot --headless --path client --quit
