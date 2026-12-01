# Phase 2C 整体分阶段拆分方案与 Phase 2C-1 / 2C-1.5 验收报告

> [!IMPORTANT]
> **Phase 2C-1.5** 全部 P0/P1/P2 修复与全量门控均已通过。**Phase 2C-2 与 Phase 2C-3 继续保持严格冻结**，等待人工复查放行。

---

## 一、Phase 2C 整体分阶段拆分方案

1. **Phase 2C-1 & 2C-1.5：账号鉴权、灵魂显隐、当局社交关系、局内管理指令与安全/一致性闭环** *(已完成，本轮提交验收)*
   - 7 列 `accounts.tsv` 兼容鉴权与热重载、管理员上限 `MAX_ADMIN_ACCOUNTS = 5`、封禁校验与 `soul_id` 唯一绑定（[account_store.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/auth/account_store.py)）。
   - 灵魂 `18.0` 岁显隐门控、`I AM` 禁自命名、`SoulAwaken` 广播、`life_history` 死亡生平追加（[soul_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/soul_ops.py)）。
   - 当局关系系统：`lover(1)/bestie(2)/bro(2)/family(2)` 上限、30s 邀约过期、8 格邻近饥饿减缓（封顶 25%）、`bro` +8% 移速、恋人温差平衡与 `>= 50` 岁`相濡以沫`金婚里程碑、死亡/断线彻底清理解散、`relation_history` 持久化（[social.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/social.py)、[social_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/social_ops.py)）。
   - 局内管理指令（`/help /who /pos /tp /summon /spawn /age /heal /say /kick /ban /unban /vog`）与普通玩家越权拦截审计（[admin_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/admin_ops.py)）。

2. **Phase 2C-2：Web Portal 只读门户、Loopback 内部管理契约与移动速率校验** *(冻结待 2C-1.5 复查)*
   - `InternalAdminServer`（仅绑定 `127.0.0.1`）扩展账户/白名单 `/activate`/门户 `/bind-soul`/动态模块写接口，统一负责权限校验、审计落盘与 `AccountStore` 内存热同步。
   - 新增 `packages/web-portal`（强制 `mode=ro` 只读 SQLite 查询），严格隔离 `ol_admin_sess` 与 `ol_player_sess` Cookie，提供 `/portal`、`/activate`、`/admin` 及其全部 REST API（`longevity`/`evergreen`/`bonds` 三大排行榜、`history` 分页检索、`overview`/`audit`/`backup-status`）。
   - **显式跟踪项落账**：`bro` +8% `speed_bonus` 与衣物/坐骑 `speed_mult` 将在 Phase 2C-2 正式接入 `PlayerEntity.speed_mult` 及 [movement.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/movement.py) 实机速率校验与限流。

3. **Phase 2C-3：200 组完整黄金回归基线与 R2 云备份工具链** *(冻结待 2C-2 复查)*
   - 扩充至 **200 组** 黄金回归基线（严格双层结构：Layer 1 引擎语义契约 + Layer 2 真实 `OneLifeData7` 资产实提）。
   - 纯 Python 标准库 AWS4-HMAC-SHA256 R2 云备份客户端与 Mock S3 端到端校验。

---

## 二、Phase 2C-1.5 修复清单（5 项 P0 + 2 项 P1 + P2 测试）

### 1. P0 阻断项修复
1. **消除 `require_local_auth=False` 管理员提权与灵魂冒用（[account_store.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/auth/account_store.py)）**
   - 未注册游客在 `require_local_auth=False` 下允许以 `RoleLevel.PLAYER`（`soul_id=None`、`canonical_email=""`）匿名接入；
   - 一旦命中已注册 `AccountRecord`，强制校验 `status == "active"` 与 `hmac.compare_digest(rec.key, key)`，拒绝错误密钥或封禁/未激活账号。
2. **管理指令数值/对象/AOI 安全边界（[admin_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/admin_ops.py)、[social_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/social_ops.py)）**
   - `/tp`、`/spawn`、`/age` 统一使用 `try/except ValueError` + `math.isfinite()` 与 `[0, 120]` 年龄边界校验；
   - `/tp` 与 `/summon` 传送前调用 `generate_chunk_if_absent` 预生成目标 AOI 区块；
   - `/spawn` 校验 `oid in world_bundle.objects`，清理旧槽位并取消原定时器，通过 `schedule_tile_fn` 调度新物体衰减；`dispatch_chat_social_admin` 透传 `timing_wheel`、`world_bundle`、`world_seed`、`schedule_tile_fn`。
3. **实体邮箱/昵称脱敏与查找（[entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py)、[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)、[admin_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/admin_ops.py)）**
   - `PlayerEntity` 新增不可变 `account_email: str = ""`；公开展示名仅使用 `PLAYER_<eid>`（或成年后命名），彻底隔离账号邮箱与 `soul_id`；
   - `_find_player` 支持按 `entity_id`、`account_email`、`soul_id` 与展示名匹配。
4. **断线/踢人社交包与实体移除一致性（[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)）**
   - `_pending_social_packets` 在断线或 `/kick` 清理时保留存活搭档待接收的 `SocialUpdate`；
   - `kicked_sids` 在 `step_all_physiology` 之前移除并置 `entity_dirty = True`，确保同 Tick 广播 `removed_ids` 且不触发多余饥饿/墓碑副作用。
5. **生理温差传参、金婚与 `/unrel` 状态清理（[physiology.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/physiology.py)、[lifecycle_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py)、[social_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/social_ops.py)）**
   - `step_physiology` 新增 `temp_delta: float = 0.0`，在 `compute_hunger_rate_multiplier` 之前叠加至有效温度，`lifecycle_ops.py` 传入 `temp_delta=s_mod.temp_delta`；
   - `bond_type` 统一归一化；`/unrel` 解除关系时同步清理 `_golden`；
   - `step_tick` 先收集 `new_golden_pairs` 再变更 `_golden`，并向双方推送 `SocialUpdate(is_golden_couple=True)`。

### 2. P1 持久化与模块控行修复
6. **封禁/状态变更持久化写回（[account_store.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/auth/account_store.py)）**
   - `set_status()` 通过 `_save_tsv()` 原子写回 7 列 `accounts.tsv` 并刷新 `_last_mtime_ns` / `_last_size`。
7. **模块拆分控行与握手发包保序（[ws_auth.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_auth.py)、[ws_gateway.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_gateway.py)、[delta_applier.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/delta_applier.py)、[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)）**
   - 抽离 [ws_auth.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_auth.py)（使用 `send_nowait` 原子入队 `AuthResult`、`WelcomeSnapshot`、`aoi_batches` 与初始 `EntityDeltaBatch`，防止 `TickEngine` 在 `await` 间隙抢先发包），[ws_gateway.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_gateway.py) 降至 `< 400` 行；
   - 在 [delta_applier.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/delta_applier.py) 新增 `build_step_snapshots()`，[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py) 降至 `419` 行（均 `<= 430` 行）。

### 3. P2 测试补强
- [test_phase2c1_auth_and_admin.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c1_auth_and_admin.py)：覆盖未注册游客放行、已注册错密/封禁拦截、`set_status` 持久化写回、`/tp` `/spawn` `/age` 边界与 AOI、`/kick` 清理。
- [test_phase2c1_soul_and_social.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c1_soul_and_social.py)：覆盖 `temp_delta` 温度调节、金婚 `SocialUpdate` 推送、`/unrel` 清理 `_golden`、死亡/断线清理与历史落盘。
- [test_phase2c1_e2e_and_assets.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c1_e2e_and_assets.py)：覆盖端到端聊天/社交/管理指令鉴权与 `002.md` / `OneLifeData7` 基线校验。

---

## 三、全量门控实测结果

- `uv run ruff check .`：`All checks passed!`
- `uv run ruff format --check .`：`89 files already formatted`
- `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
- `uv run pytest -v`：**129 passed, 0 failed, 0 skipped**（耗时 39.48s）
- `uv run python scripts/check_loc.py`：核心生产源码零 `>500` 行告警（`tick_engine.py` 419 行、`ws_gateway.py` `<400` 行、`step_kernel.py` 457 行、`sqlite_writer.py` 419 行、`social_ops.py` 417 行）
- `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空（只读仓零修改）
