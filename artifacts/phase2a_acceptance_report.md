# Phase 2A《垂直闭环验收报告》

## 1. 交付范围与硬约束合规声明

* **严格范围控制**：仅完成 **Phase 2A（最小垂直闭环）**，`Phase 2B`（完整转变引擎/时间轮/饥饿体温）与 `Phase 2C`（002.md 私服生态与 200 组黄金回归）严格保持冻结未编写。
* **禁令与边界检查**：
  * `packages/server/` 中 **0 处** `pydantic`、`duckdb` 或 `legacy_tcp_bridge` 引用；
  * 外部只读三库（[OneLife](file:///home/antigravity/student570/OneLife)、[OneLifeData7](file:///home/antigravity/student570/OneLifeData7)、[minorGems](file:///home/antigravity/student570/minorGems)）`git status` 全为空（零修改）；
  * `packages/server` 已正式纳入根目录 [pyproject.toml](file:///home/antigravity/student570/onelife-next/pyproject.toml) `uv` workspace、`basedpyright` `extraPaths` 与 `pytest` `testpaths`（从而直接被 `python-ci` 自动覆盖）。

---

## 2. 核心实现路径与逐文件审查清单

### 2.1 双模型持久化隔离：`sqlite_writer.py`（`290` 行）
* **源码路径**：[sqlite_writer.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/persistence/sqlite_writer.py)
* **关键实现机制**：
  1. **Chunk 状态（Latest-State-Wins）**：`TickEngine` 序列化脏块为不可变 `bytes` 后调用 `enqueue_chunk_snapshot()`，在短锁 `_dirty_lock` 保护的 `dict[ChunkCoord, bytes]` 中原地覆盖最新快照并触发 `_wake_event.set()`；Writer 线程通过 `_drain_pending()` 原子交换字典后单事务批量 `ON CONFLICT(cx, cy) DO UPDATE` 落盘，永不阻塞 20 Hz Tick。
  2. **追加型事件（Append-Only + Admission Control）**：`try_enqueue_event()` 与 `can_accept_event()` 基于 `_append_queue` 有界队列与 `_append_high_watermark`（默认 `3584 / 4096`）在网关与内管接口层执行准入拒绝（HTTP `503` / WS `TRY_AGAIN_LATER`）；凡已接受事件在运行期与停机阶段均排空落盘，绝不静默丢弃。
  3. **独立 OS 线程唯一写者**：`_worker_main()` 运行在 `onelife-sqlite-writer` 线程，线程内部打开并独占唯一 `sqlite3.Connection`（`WAL`、`synchronous=NORMAL`、`busy_timeout=5000`），周期执行 `PRAGMA wal_checkpoint(PASSIVE)`；停机时排空全部脏块与事件后执行 `PRAGMA wal_checkpoint(TRUNCATE)`。
  4. **线程边界**：`threading.Event.wait()` 仅在 Writer 线程内执行；AnyIO 侧通过 `await anyio.to_thread.run_sync(self._persistence.shutdown_and_flush)` 等待落盘退出。

### 2.2 WebSocket 网关与资源防护：`ws_gateway.py`（`401` 行）
* **源码路径**：[ws_gateway.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_gateway.py)
* **关键实现机制**：
  1. **分片重组后 `64 KiB` 上限**：`_reader_loop()` 使用 `msg_buf = bytearray()` 跨 `wsproto.events.BytesMessage` 分片累积，任意分片到达时即校验 `len(msg_buf) + len(ev.data) > self._max_ws_message_bytes`（`65536`），超限立即下发 `CloseReason.MESSAGE_TOO_BIG`（`1009`）并断连；显式拒绝 `TextMessage`（`1003`）。
  2. **资源上限与慢客户端断连**：强制校验 `max_connections`（超限 HTTP `503` 拒绝升级）、`handshake_timeout_sec`（升级与 `AuthLogin` 阶段均受 `anyio.move_on_after` 超时限制）、单连接有界出站流 `max_buffer_size=outbound_queue_size`（20 Hz `dispatch_broadcast()` 使用 `send_nowait()`，满队列立即 `cancel_scope.cancel()` 踢出慢客户端）。
  3. **版本握手与强类型直解**：`AuthLogin` 严格校验 `PROTOCOL_VERSION` 与 `data_version`；直接调用 `decode_client_msg()` + `validate_client_msg_bounds()` 解码为严格静态类型的 Map-tagged `msgspec.Struct`（零无类型嵌套字典）。
  4. **无泄漏清理**：`_handle_connection()` 的 `finally` 块在正常关闭、超时、超限、异常或取消下均销毁通道并调用 `self._tick_engine.remove_player_session(session_id)` 清理 AOI 与实体状态。

### 2.3 运行时编排与信号控制：`runtime.py`（`137` 行）
* **源码路径**：[runtime.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/runtime.py)
* **关键实现机制**：
  1. **所有权隔离**：先在启动期通过 `await anyio.to_thread.run_sync(self._persistence.start)` 取得初始已落盘区块快照字典再构造 `TickEngine`，随后仅由 `TickEngine` 在单事件循环内读写 `ChunkGrid` / `EntityTable`。
  2. **结构化并发与停机**：`anyio.create_task_group()` 统一拉起 `WSGateway`、`InternalAdminServer`、20 Hz `_tick_loop` 与 `_signal_watcher`（监听 `SIGTERM` / `SIGINT`）；停机时进入 `CancelScope(shield=True)` 并 `await anyio.to_thread.run_sync(self._persistence.shutdown_and_flush)` 完成排空与 WAL 截断。

### 2.4 其余 Phase 2A 支撑模块与测试文件
* **配置与回环守卫**：[config.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/config.py)（`92` 行）、[internal_admin.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/internal_admin.py)（`148` 行，强校验 `127.0.0.1` / `::1` + `X-Internal-Token` + `/health` + `/internal/ping`）。
* **世界状态与纯函数核心**：[chunk_grid.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/chunk_grid.py)（`127` 行）、[entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py)（`93` 行）、[step_kernel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/step_kernel.py)（`172` 行）、[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)（`227` 行）。
* **Bot 与 CLI**：[bot.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/bot.py)（`154` 行）、[cli.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/cli.py)（`44` 行）、[logging.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/observability/logging.py)（`26` 行）。
* **黄金结构定义与 Phase 2A 夹具**：[tests/golden/schema.py](file:///home/antigravity/student570/onelife-next/tests/golden/schema.py)（`28` 行，`GoldenCase` 含 `id/category/input/expected_output/source_ref`）及更新后的 `tests/golden/fixtures/*.msgpack`（`20` 份）。

---

## 3. 真实子进程 E2E 与单元测试验收结果

### 3.1 真实子进程 E2E 测试：[test_phase2a_e2e_subprocess.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2a_e2e_subprocess.py)（`200` 行）
* **`test_real_subprocess_vertical_slice_sigterm_and_cold_restart`（PASSED）**：
  1. 启动真实 `onelife-server` 子进程加载 `dist/assets/v441/server_world.msgpack`；
  2. `HeadlessBot` 通过真实 TCP WebSocket 握手登录 -> 验证 `(2, 0)` 初始浆果 `31` -> 移动至 `(2, 0)` 拾取 -> 移动至 `(5, 5)` 放下 -> 收到 `ChunkDeltaBatch` / `EntityDeltaBatch` 确认状态变更；
  3. **Graceful Shutdown**：向真实子进程发送 `os.kill(proc_1.pid, signal.SIGTERM)` -> 进程返回退出码 `0`、`onelife_e2e.sqlite-wal` 已截断归零、`append_events` 表完整记录 `tile_pickup` 与 `tile_drop`；
  4. **Cold Restart**：使用同一 `onelife_e2e.sqlite` 冷启动第二个真实 `onelife-server` 子进程 -> 新 `HeadlessBot` 登录验证 `(2, 0)` 保持为空且 `(5, 5)` 的浆果 `31` 100% 持久恢复。
* **`test_crash_recovery_sigkill_wal_replay`（SKIPPED — 独立标注）**：明确区分为后续 Crash Recovery 专项测试项，不与优雅停机混淆。

### 3.2 单元测试与质量门控汇总
* **单元测试**：[test_phase2a_unit.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2a_unit.py)（`7/7` 通过：回环地址校验、可控时钟 `TickEngine.step_once()`、Chunk 合并 + Admission Control 高水位不丢事件、`InternalAdmin` `401`/`200`/SQLite 锁阻塞 `503`、分片 `64 KiB` 超限断连 + 版本拒绝 + 断线 AOI 清理、非合法类型拒绝、慢客户端满队列踢出）。
* **全量门控结果**：
  * `uv run ruff check .` -> `All checks passed!`
  * `uv run ruff format --check .` -> `58 files already formatted`
  * `uv run basedpyright` -> `0 errors, 0 warnings, 0 notes`
  * `uv run pytest -v` -> **`25 passed, 1 skipped in 12.02s`**
  * `uv run python scripts/check_loc.py` -> 全部模块 `<= 468` 行（无超过 500 行文件）

当前已暂停等待你对上述核心文件进行逐文件代码审查并确认是否放行 **Phase 2B**。
