# Phase 2B-3 & 2B-3.5 验收报告（容器、衣物、骑乘、生物群系与 P0/P1/P2 补正）

> [!IMPORTANT]
> Phase 2B-3 全部功能与 **Phase 2B-3.5** 全部 P0/P1/P2 补正均已通过验证。**Phase 2C（002.md 私服生态、Web Portal 内部管理契约与 200 组黄金回归）继续保持严格冻结**，等待人工审核放行。

---

## 一、Phase 2B-3.5 P0/P1/P2 补正清单

### 1. P0 阻断项修复
- **打通 `held_decay_eta_ms` 全链路**：
  - [entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py) 的 `PlayerEntity` 补齐 `held_decay_eta_ms: int = 0`。
  - [tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py) 在构造 `PlayerSnapshot` 时传入 `e.held_decay_eta_ms`，并在写回 `deltas.held_changes` 时同步更新 `ent.held_decay_eta_ms = hc.new_held_decay_eta_ms`。
  - [lifecycle_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py) 死亡掉落手持物透传 `eta_ms=ent.held_decay_eta_ms` 并清零。
- **修复容器槽位 ETA 对齐、同 Tick 多槽位误杀与概率分支**：
  - [container_actions.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/container_actions.py) 对 v1/v2 遗留快照补 `0` 对齐 `contained_decay_etas_ms` 至 `len(contained_ids)`。
  - [decay_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/decay_ops.py) 在 `_process_contained_slot_decay` 增加精确 ETA 校验（`cur.contained_decay_etas_ms[slot_idx] == expected_eta_ms`），并在 `process_due_decays` 使用 `while due := timing_wheel.pop_due(now_ms):` 排空同 Tick 左移重索引的到期槽位，同时补齐 `rule.target_change_chance` / `new_target_no_change` 分支。
- **堵住 `put` / `wear` / `mount` / `use` 静默丢物**：
  - [container_actions.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/container_actions.py) 拦截非空 `put`（`not p.held_contained_ids`）、非空 `wear`（`not p.held_contained_ids`）、非空 `mount`（`not tile.contained_ids`），并在 `wear` / `unwear` 显式清零手持容器与衰减元数据。
  - [step_kernel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/step_kernel.py) 的 `use` 地面容器转换复用 [containers.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/containers.py) 的 `transform_container_contents()`，保留/重缩放内容物并将溢出物品通过 `overflow_drops` 交由 [tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py) 邻近掉落。

### 2. P1 性能、数据保真与模块体积收口
- [timing_wheel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/timing_wheel.py) 新增 `_slots_by_coord` 辅助索引，使 `cancel_all_slots()` 恢复均摊 $O(1)$。
- [biome_gen.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/biome_gen.py) 缓存群系候选 CDF（绑定 `world_bundle` 对象身份防 GC `id()` 复用）、按 4 象限预计算区块群系，并对权重之和 `> 1.0` 归一化防止高 ID 饥饿。
- `TileSnapshot`、`TileChangedDelta`、[container_actions.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/container_actions.py) 与 [tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py) 全链路透传 `metadata_id` 与 `decay_time_stretch`。
- 将衰减处理抽离至 [decay_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/decay_ops.py)，使 [lifecycle_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py) 回落至 400 行以内。

### 3. P2 回归测试与显式跟踪项
- 新增 [test_phase2b3_regression_p0.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_regression_p0.py) 覆盖跨 Tick `held_decay_eta_ms` 保鲜与死亡掉落、4 格同 Tick 多槽位到期与主格 `restretch` 冲突、非空 `put`/`wear`/`mount` 拦截、`use` 容器转换与溢出掉落、v1/v2 ETA 对齐及 `metadata_id` 保留。
- 强化 [test_phase2b3_e2e_world.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_e2e_world.py)（`auto_decay_seconds=3`，校验 SQLite v3 中 `c_etas[0] - put_ts_ms >= 4_500` 验证 `0.5x` 延长，并验证冷重启后准时衰减）与 [test_phase2b3_biome_and_assets.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_biome_and_assets.py)（`DATA7_DIR` 可移植性保护、归一化高 ID 刷新、`770.txt` `heldInHand=2`/`blocksWalking=1` 与容器 `timeStretch=1.000000` 核验）。
- **明确跟踪项（不阻断 2C）**：`speed_mult` 对 `PlayerMove` 步长/速率的实机限流继续留待后续移动校验节点处理。

---

## 二、本次涉及复核文件清单

- 核心生产文件：[entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py)、[lineage.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lineage.py)、[ws_gateway.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_gateway.py)、[runtime.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/runtime.py)、[containers.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/containers.py)、[container_actions.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/container_actions.py)、[step_kernel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/step_kernel.py)、[timing_wheel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/timing_wheel.py)、[biome_gen.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/biome_gen.py)、[decay_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/decay_ops.py)、[lifecycle_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py)、[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)、[bot.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/bot.py)
- 测试文件：[test_phase2b2_physiology.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b2_physiology.py)、[test_phase2b3_containers_and_clothing.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_containers_and_clothing.py)、[test_phase2b3_biome_and_assets.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_biome_and_assets.py)、[test_phase2b3_e2e_world.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_e2e_world.py)、[test_phase2b3_regression_p0.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b3_regression_p0.py)

---

## 三、全量门控实测结果

- `uv run ruff check .`：通过（All checks passed!）
- `uv run ruff format --check .`：通过
- `uv run basedpyright`：通过（0 errors）
- `uv run pytest -v`：**121 passed, 0 failed, 0 skipped**（耗时 38.79s）
- `uv run python scripts/check_loc.py`：核心生产源码零 `>500` 行告警（`step_kernel.py` 448 行、`tick_engine.py` 421 行、`lifecycle_ops.py` 与 `decay_ops.py` 均 `< 400` 行）
- `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空（只读仓零修改）
