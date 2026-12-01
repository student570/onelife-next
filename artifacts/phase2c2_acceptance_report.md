# Phase 2C-2 验收报告

> [!IMPORTANT]
> **Phase 2C-2** 全部交付与 2 处轻量收口均已完成并通过全量门控。**Phase 2C-3（200 组完整黄金回归基线与 R2 云备份工具链）继续保持严格冻结**，等待人工复查放行。

---

## 一、2 处轻量收口

1. **登录后发包异常的孤儿实体清理**（[ws_auth.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_auth.py)）
   - `handle_unauthenticated_login()` 在 `spawn_player_session()` 已创建实体后，若向 `send_stream` 推送 `AuthResult` / `WelcomeSnapshot` / `aoi_batches` / `EntityDeltaBatch` 捕获 `TimeoutError` / `ClosedResourceError` / `BrokenResourceError`，立即调用幂等的 `tick_engine.remove_player_session(session_id)` 并返回 `False`，杜绝孤儿实体残留。
2. **`AccountStore` 全写操作落盘与 `account_email` 脱敏补全**（[account_store.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/auth/account_store.py)、[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)）
   - `upsert_account()`、`bind_soul_id()` 与 `delete_account()` 均同步调用 `_save_tsv()` 原子写回 7 列 `accounts.tsv` 并刷新 `_last_mtime_ns` / `_last_size`。
   - `TickEngine.spawn_player_session()` 构造脱敏展示名 `safe_name` 时增加 `account_email and safe_name.lower() == account_email.lower()` 判定，防止不含 `@` 的旧账号标识透出至公屏。

---

## 二、Phase 2C-2 核心交付

### 1. Loopback 内部管理契约扩展（[internal_admin.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/internal_admin.py)、[admin_handlers.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/admin_handlers.py)、[runtime.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/runtime.py)）
- 严格仅绑定 `127.0.0.1`（`validate_loopback_host`），所有 `/internal/*` 接口强制通过 `hmac.compare_digest` 校验 `x-internal-token`，缺失或错误 Token 返回 `401`。
- `ServerRuntime` 将同一 `AccountStore`（支持 `--accounts-tsv`）共享注入 `TickEngine` 与 `InternalAdminServer`。
- 新增并拆分路由至 `admin_handlers.py`：`/internal/auth/verify`、`/internal/activate`、`/internal/bind-soul`、`/internal/accounts`、`/internal/accounts/upsert`（强制 `MAX_ADMIN_ACCOUNTS = 5`）、`/internal/accounts/status`、`/internal/accounts/delete`、`/internal/portal-modules`（GET/POST）；所有写操作均写入 `admin_audit` 审计事件并实时同步内存 `AccountStore` 与 `accounts.tsv`。

### 2. 新增只读门户包 `packages/web-portal`
- **单写者只读铁律**（[db_readonly.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/src/onelife_portal/db_readonly.py)）：全部 SQLite 查询强制以 `file:<db_path>?mode=ro` URI 打开并执行 `PRAGMA query_only = ON;`，严禁任何写 SQL；所有写请求通过 [admin_client.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/src/onelife_portal/admin_client.py) 转发至 `127.0.0.1` `InternalAdminServer`。
- **双会话 Cookie 严格隔离**（[sessions.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/src/onelife_portal/sessions.py)）：`ol_admin_sess` 与 `ol_player_sess` 使用独立密钥与域前缀（`ol_admin_sess:` vs `ol_player_sess:`）签发 HMAC-SHA256、`HttpOnly`、`SameSite=Lax` Cookie，严禁跨角色混用或篡改。
- **页面与 REST API 闭环**（[server.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/src/onelife_portal/server.py)、[pages.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/src/onelife_portal/pages.py)）：提供 `/portal`、`/activate`、`/admin` 页面、`POST /api/activate`、玩家端 `/api/portal/login|logout|me|bind-soul|leaderboards|history|modules`（`longevity` / `evergreen` / `bonds` 三榜与分页边界校验）以及管理端 `/api/admin/login|logout`、`/api/overview`、`/api/accounts*`、`/api/audit`、`/api/backup-status`、`/api/portal-modules`。

### 3. `speed_mult` 与 `bro` +8% 移动速率校验闭环
- 新增纯函数模块 [movement.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/movement.py)：合算衣物/坐骑 `speed_mult` 与社交 `bro` +8% `speed_bonus`（`BASE_MOVE_SPEED_TPS = 4.0`、`MOVE_BURST_WINDOW_SEC = 2.0`、`MIN_MOVE_BUDGET_TILES = 8.0`）。
- 接入 [step_kernel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/step_kernel.py)、[delta_applier.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/delta_applier.py)、[social_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/social_ops.py)、[entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py) 与 [tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)，在超速瞬移时安全拦截而不污染状态；全部既有 E2E 测试均在真实限流下自然通过。

---

## 三、新增测试与全量门控实测结果

- 新增测试拆件（均 `< 300` 行）：
  - [test_phase2c2_movement.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c2_movement.py)
  - [test_phase2c2_portal_and_admin.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/tests/test_phase2c2_portal_and_admin.py)
  - [test_phase2c2_e2e_integration.py](file:///home/antigravity/student570/onelife-next/packages/web-portal/tests/test_phase2c2_e2e_integration.py)
- 全量门控实测结果：
  - `uv run ruff check .`：`All checks passed!`（0 errors）
  - `uv run ruff format --check .`：`100 files already formatted`
  - `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
  - `uv run pytest -v`：**`135 passed in 47.62s`**（0 failed, 0 skipped）
  - `uv run python scripts/check_loc.py`：核心生产源码零 `>500` 行告警（`step_kernel.py` 489 行、`social_ops.py` 433 行、`tick_engine.py` 432 行、`web-portal/server.py` 419 行）
  - `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空
