# AGENTS.md — `onelife-next` 技术栈与工程规范

本仓库为 `OneLife` / `OneLifeData7` / `minorGems` 全面现代化重构的主工作区（兼容 `OneLifeData7 v441` 基线）。所有参与开发的人类工程师与 AI Agent **必须严格遵守以下技术栈与不可违背的工程规范**：

---

## 1. 核心技术栈与目录结构

- **语言与包管理**：Python 3.12+（`uv` workspace monorepo，零 `os.environ` 依赖，所有配置通过 CLI 参数或 `chmod 600` 配置文件传入）+ Godot `4.3-stable`（GDScript）。
- **核心依赖库**：
  - 序列化与线格式：`msgspec`（资产与协议唯一真理源，**严禁使用 `pydantic`**）。
  - 异步网络与 HTTP/WS：`anyio`、`wsproto`、`h11`、`structlog`。
  - 持久化与备份：SQLite WAL（单写者线程模型）+ Cloudflare R2 离线/定时备份。
  - 公网接入与进程托管：`systemd`（`127.0.0.1` 回环监听）+ Cloudflare Tunnel（`cloudflared`，无需开放 `80`/`443`）。
  - 质量门控：`ruff`、`basedpyright`（`typeCheckingMode = "strict"`）、`pytest`。
- **Workspace 成员**：
  - `packages/schema/`：共享 `msgspec` 协议、资产与 Bundle Schema 及 GDScript 代码生成器（`onelife_schema.codegen`）。**严禁任何运行时 I/O**（禁止 import `sqlite3`、`anyio`、文件/网络操作）。
  - `packages/asset-compiler/`：仅依赖 `packages/schema/`，将只读外部 `../OneLifeData7` 编译打包至 `dist/assets/`（图集 PNG、OGG/WAV 音频、`server_world.msgpack`、`client_catalog.msgpack`、`client_animations.msgpack`）。
  - `packages/server/`：权威 20 Hz 游戏服务端（`onelife-server`）、WebSocket 网关、SQLite WAL Single-Writer 持久化、127.0.0.1 内部管理接口及 R2 备份 CLI。仅允许从 `packages/schema/` 导入模型，**严禁引入旧版文本 TCP 兼容桥**。
  - `packages/web-portal/`：只读 SQLite Web 门户与回环管理代理（`onelife-portal`），**严禁持有任何可写 SQLite Connection**（强制 `mode=ro`）；所有写操作必须转发至 `127.0.0.1` 内部管理接口。
  - `client/`：Godot 4.3-stable 瘦客户端（`GL Compatibility` 渲染器 + 严格静态类型 GDScript）。
  - `scripts/` & `deploy/`：隔离工作区发布构建/校验脚本（`build_release.py`、`release_verify.py`）与加固版 `systemd` 单元模板。

---

## 2. 外部旧仓库只读红线

- 外部平级目录 `../OneLife`、`../minorGems`、`../OneLifeData7` **严禁修改**，仅作只读源码参照与资产源目录。
- 严禁将 `../OneLifeData7` 的 20,000+ 零散文本/媒体文件或旧 C++ Git 历史复制到 `onelife-next/` 中；溯源信息统一记录在 `provenance.lock.json`。

---

## 3. Single-Writer 与停机规范

- SQLite WAL 数据库的唯一线上写入口为 `packages/server` 内部运行在**独立 OS 线程**的 `Single-Writer Persistence Worker`（负责脏块合并、批量事务、`busy_timeout`、背压队列与受控 WAL checkpoint）。
- 内部管理接口（`127.0.0.1:8008`）的权限校验、审计日志落盘及内存状态同步更新全部由 `packages/server` 统一负责，严禁暴露至公网。
- 服务端优雅停机刷盘信号统一为 **`SIGTERM` / `SIGINT`**。
- 公网部署强制开启 `--require-local-auth`，仅放行 `accounts.tsv` 中 `status == "active"` 且密钥匹配的账号。

---

## 4. 跨语言 MessagePack 线格式铁律

- `packages/schema/protocol.py` 统一采用 **Map-based Tagged Struct**（显式 `tag_field="t"`，**严禁 `array_like=True`**），消费端忽略未知字段以保持向后兼容。
- 协议整数字段严格限定在 **signed int64** 范围内，浮点统一 **IEEE-754 float64**。
- 跨语言黄金夹具验收口径：**GDScript 精确解码 Python 夹具 + 往返重编码回 Python 后与原 `msgspec.Struct` 语义完全等价（Round-trip Semantic Equality）**。

---

## 5. 客户端与模块化规范

- `client/` 限定为 **Godot 4.3 Compatibility 渲染器（OpenGL 3.3 / GLES 3.0）+ 严格静态类型 GDScript（零 `:=`、零无类型声明、警告视为错误）**，不使用 C#/C++/GDExtension。
- 客户端运行时动态加载编译产物（PNG 图集、Ogg Vorbis / WAV 音频、MsgPack 元数据），不在 Git 中预烘焙数千个 `.tres` 文件。
- **单文件行数审查红线**：核心 `.gd <= 400` 行、核心 `.py <= 500` 行，超出阈值应按职责拆分（CI 通过 `scripts/check_loc.py` 输出非阻断 Warning，排除生成代码与测试夹具）。

---

## 6. 全量验证门控

```bash
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync basedpyright
uv run --no-sync python -m onelife_schema.codegen --check client/scripts/protocol/generated_protocol.gd
uv run --no-sync python scripts/check_loc.py
uv run --no-sync pytest -q
```
