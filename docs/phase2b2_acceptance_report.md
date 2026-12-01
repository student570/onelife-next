# Phase 2B-2.5《补正与全量复核验收报告》

## 1. 交付范围与架构约束合规声明

* **严格范围控制**：完成 **Phase 2B-2.5 全部 8 项 P0/P1 补正**，`Phase 2B-3`（容器/衣物穿脱交互/骑乘/生物群系）与 `Phase 2C`（002.md 生态与 200 组黄金回归）继续保持严格冻结。
  * **衣物穿脱说明**：`PlayerEntity` 已按固定槽位序 `("h", "t", "b", "s", "s2", "p")` 序列化 `clothing_ids` 并接入隔热计算；衣物穿脱交互操作统一归入 **Phase 2B-3** 实现。
* **核心生产源码行数与外部三库**：
  * [tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py) 已拆瘦回落至 **`<= 400` 行**（未再触发 `WARN(>400)`），全仓核心生产源码 **0 处 `>500` 行告警**。
  * 外部只读三库 [OneLife](file:///home/antigravity/student570/OneLife)、[OneLifeData7](file:///home/antigravity/student570/OneLifeData7)、[minorGems](file:///home/antigravity/student570/minorGems) `git status` 全为空（零修改）。

---

## 2. 八项 P0/P1 补正清单

### 2.1 P0：模块拆分、热源采样、广播闭环与死亡落盘
1. **模块正交拆分**：
   - [lifecycle_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py)（`264` 行）：承接 [`process_due_decays()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py#L205-L264)、[`step_all_physiology()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py#L64-L202)、[`sample_nearby_heat()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py#L42-L61) 与 [`find_nearest_empty_tile()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py#L24-L39)。
   - [broadcaster.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/broadcaster.py)（`73` 行）：承接 `TickBroadcast` 与 [`build_tick_broadcast()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/broadcaster.py#L23-L73)。
   - [tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)（`373` 行）：回落至 `400` 行以内。
2. **实机温度与周边热源**：[`step_all_physiology()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py#L64-L202) 读取 `world_bundle.ground_heat.get(0, 0.0)` 并扫描切比雪夫半径 `<= 3` 邻域瓦片 `heat_value` 折算 `nearby_heat`。
3. **出生/跨年广播与死亡断连**：`TickEngine._pending_entity_dirty` 覆盖出生与 `int(ent.age)` 跨年变化；`TickBroadcast.disconnect_session_ids` 在 [ws_gateway.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_gateway.py#L103-L106) 关闭死亡玩家 `send_stream`，待 `DeathSummary` 刷出后发送 `CloseConnection(1000)` 释放连接槽位。
4. **死亡手持物与墓碑螺旋落盘 + 持久化边界**：死亡时手持物与墓碑均按脚下优先 + 半径 2 螺旋找空位落盘并注册自动衰减（极端无空位时 `player_death` 事件如实记录 `object_id=0`）；`spawn_player_session()` 通过 `enqueue_accepted_event()` 强制落盘 `player_birth`；`step_once()` 对单 Tick `dt_sec` 设 `MAX_TICK_DT_SEC = 120.0` 上限并用 `None` 区分首次 Tick 以兼容 `now_ms == 0`。

### 2.2 P0/P1：`step_kernel.py`、`physiology.py`、`lineage.py`、`entities.py` 语义修复
5. [step_kernel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/step_kernel.py)：`_consume_held_food_id()` 收紧为 `outcome.matched and outcome.new_target == 0`；`action == "use"` 仅在 `outcome.new_target != cur_tile_obj` 时重算 `eta_ms` 与写入 `TileChangedDelta`；`eat`/`feed` 均强制 `p.age >= DEFAULT_ACTION_AGE (3.0)`。
6. [physiology.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/physiology.py)：`evaluate_eat()` 在 `current_food >= max_food` 时返回 `ate=False`（`server.cpp:28878`），并通过 `use_dummy_parent` 归一化多口食物 `eaten_food_ids`（`server.cpp:8229-8231`）；补充 `canYumChainBreak=0` 与 6 槽衣物权重和 `1.10` 封顶 `1.0` 注释。
7. [lineage.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lineage.py) & [entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py)：`LineageManager` 过滤 `male=True` 角色并用 `is not None` 判定冷却（兼容 `now_ms == 0`）；`PlayerEntity.to_delta()` 按固定槽位序 `("h", "t", "b", "s", "s2", "p")` 序列化 `clothing_ids`。

---

## 3. 全量验证结果（`task-722`）

* **新增/更新测试文件**：
  * [test_phase2b2_physiology.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b2_physiology.py)（`417` 行）：含满腹拒吃、`useDummy` 不重复刷 `+YUM`、进食残留 `new_target == 0`、`use` 未改目标不刷新衰减、婴儿不可自食/喂人、`TickEngine` 热源/跨年/饿死落碑与手持物掉落单测。
  * [test_phase2b2_lineage_and_assets.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b2_lineage_and_assets.py)（`208` 行）：含男性不生育、`now_ms == 0` 冷却、多母亲平局决胜及真实 `OneLifeData7` 资产防伪校验。
  * [test_phase2b2_e2e_lifecycle.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b2_e2e_lifecycle.py)（`344` 行）：使用 `--base-hunger-interval-sec 0.8` 实测婴儿自然饥饿后喂食（`food` 上升且 `last_ate_id == 31`）、母亲手持 `33` 死亡不蒸发并落碑 `87`、`SIGTERM` 冷重启恢复后等待 `2s` 墓碑 `87 -> 88` 自动衰减。
* **全量门控实测**：
  * `uv run ruff check .` -> `All checks passed!`
  * `uv run ruff format --check .` -> `70 files already formatted`
  * `uv run basedpyright` -> `0 errors, 0 warnings, 0 notes`
  * `uv run pytest -v` -> **`107 passed in 32.83s`**（**0 skipped**）
  * `uv run python scripts/check_loc.py` -> 退出码 `0`（核心生产源码全部 `<= 468` 行，零 `>500` 告警）

请复核以上核心文件与报告，确认通过后我将启动 **Phase 2B-3**。
