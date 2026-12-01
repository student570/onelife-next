# Phase 2B-1.5《补正与集成复核验收报告》

## 1. 交付范围与外部三库状态

* **严格范围控制**：仅完成 **Phase 2B-1.5 补正项**，`Phase 2B-2`、`Phase 2B-3` 与 `Phase 2C` 继续保持严格冻结。
* **外部只读三库**：[OneLife](file:///home/antigravity/student570/OneLife)、[OneLifeData7](file:///home/antigravity/student570/OneLifeData7)、[minorGems](file:///home/antigravity/student570/minorGems) `git status` 全为空（零修改）。

---

## 2. 核心补正与文件审查清单

### 2.1 两层黄金测试拆分与防伪溯源：[golden_cases_2b1.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/golden_cases_2b1.py)（`459` 行）
* **层 1 — 引擎语义契约单测**（`GOLDEN_LAYER1_ENGINE_CONTRACTS`, `33` 组）：全部 `source_ref` 仅标注真实 C++ 源码行号（`OneLife/server/...`、`OneLife/gameSource/...`）或 `synthetic_fixture`，**零虚构 `OneLifeData7/transitions/*.txt` 路径**。
* **层 2 — 真实 `OneLifeData7` 黄金回归**（`GOLDEN_LAYER2_REAL_ONELIFEDATA7`, `20` 组）：从只读 `../OneLifeData7` 实提真实文件，覆盖精确转变（`0_143.txt`、`1001_876.txt` 等）、`-1`/`-2` 哨兵（`1001_-1.txt`、`-2_141.txt`、`-1_1006.txt`）、真实 `_LA`/`_LT`/`0_*_LT`/`reverseUse`（`0_1033_LT.txt`、`1126_3217_LA.txt`、`1300_1287.txt`、`-1_3128.txt`）、真实 `useChance`（`0_1070.txt` + `objects/1070.txt` `numUses=5,0.040000`）、真实 `probSet`（`categories/1966.txt`）、真实年龄/永久门控（`objects/812.txt`、`objects/2611.txt`）与真实 `epoch_auto_decay` 连锁衰减（`-1_1016.txt -> -1_1025.txt -> 1026`）。
* **溯源防伪测试**：[`test_real_onelife_data7_source_refs_verified`](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b1_transitions_and_timing.py#L283-L320) 在 `../OneLifeData7` 存在时逐条校验文件真实存在，并比对 `newActor`、`newTarget`、`autoDecaySeconds`、`reverseUseActor`、`reverseUseTarget`、`probSet` 与 `numUses/useChance/permanent/minPickupAge` 字段。

### 2.2 C++ 语义边界修复：[transition_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/transition_engine.py)（`266` 行）
1. **双末次使用回退**：[`_lookup_with_last_use_fallback()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/transition_engine.py#L112-L141) 严格按 `(True, True) -> (True, False) -> (False, True) -> (False, False)` 回退，绝不跳过单边 `_LA`/`_LT`。
2. **默认/空手回退支持 `last_use_target`**：[`lookup_transition()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/transition_engine.py#L144-L185) 中 `-2` 与空手 `0` 分支均在 `last_use_target=True` 时先查 `(..., False, True)` 再回退 `(..., False, False)`。
3. **概率边界与 RNG 消费对齐**：`actor_change_chance` / `target_change_chance` 使用 `chance <= 0.0 or rng.random() >= chance`；仅在 [`_is_prob_set()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/transition_engine.py#L93-L98) 确认 `is_probability_set=True` 时才消费 `rng.random()`（[`test_prob_set_does_not_consume_rng_for_non_probset`](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b1_transitions_and_timing.py#L446-L454) 验证）。
4. **拆分年龄与地面 `permanent` 校验**：[`can_pickup_age()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/transition_engine.py#L59-L77) 仅校验 `min_pickup_age` / `max_pickup_age`；地面拾取由 [`can_pickup_ground_object()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/transition_engine.py#L80-L90) 校验 `not permanent`；`rule.new_actor == 0` 统一强制校验 `player_age >= DEFAULT_ACTION_AGE (3.0)`（`server.cpp:27486-27490`）。

### 2.3 时间轮堆压缩与速度倍率澄清：[timing_wheel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/timing_wheel.py)（`137` 行）
* 新增 [`_maybe_compact()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/timing_wheel.py#L77-L86)（默认阈值 `4 * max(1024, len(_active))`，可配置），高频替换后堆体积受控（[`test_timing_wheel_lazy_heap_compaction`](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b1_transitions_and_timing.py#L457-L464) 验证 200 次覆盖后 `heap_size <= 32`）。
* [`compute_decay_duration_ms()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/timing_wheel.py#L35-L53) 明确注释 `slotTimeStretch` 为时间流速倍率（`<1.0` 保鲜、`>1.0` 加速，引用 `server.cpp:30862` & `map.cpp:8244, 8387`）。

### 2.4 `tick_engine.py` 与 `chunk_grid.py` 集成核查结论
* **核心源码**：[tick_engine.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py)（`325` 行）、[chunk_grid.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/chunk_grid.py)（`157` 行）。
* **墙钟 Epoch 毫秒**：`TickEngine` 默认 `clock_fn: Callable[[], float] = time.time`（`ServerRuntime` 亦使用 `time.time`），`decay_eta_ms` 严格基于墙钟 Epoch 毫秒，跨进程冷重启零单调时钟漂移。
* **超时恢复连锁衰减基准**：[`_process_due_decays()`](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/tick_engine.py#L166-L224) 触发到期衰减后，下一阶段以 **`now_ms`**（而非 `entry.eta_ms`）推进 `next_eta = now_ms + dur_ms`，对齐 `server.cpp` `curTimeSec + autoDecaySeconds`，防止长时间停机重启瞬间连跳多段。
* **`last_use_actor` / `last_use_target` 判定与传入**：`num_uses > 1` 物体的 `useDummy` 链已由 `used_transition_expander.py` 预展开为独立 Dummy ID（直接命中 `(actor, target, False, False)`）；`evaluate_transition()` 保留 `last_use_actor` / `last_use_target` 显式参数，待 `TileState` / 手持态接入末次使用计数触发时透传。

---

## 3. 全量门控验证结果（`task-572`）

* `uv run ruff check .` -> `All checks passed!`
* `uv run ruff format --check .` -> `63 files already formatted`
* `uv run basedpyright` -> `0 errors, 0 warnings, 0 notes`
* `uv run pytest -v` -> **`91 passed in 18.68s`**（**0 skipped**）
* `uv run python scripts/check_loc.py` -> 退出码 `0`（仅 [test_phase2b1_transitions_and_timing.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2b1_transitions_and_timing.py) `523` 行触发 `REVIEW_REQUIRED(>500)`，核心模块均 `<= 442` 行）

请复核上述文件与报告，确认通过后我将正式启动 **Phase 2B-2**。
