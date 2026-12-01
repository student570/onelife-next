# Phase 2C-3.5 验收报告（Phase 2 结项复审 & Phase 3A 前置计划）

> [!IMPORTANT]
> **Phase 2C-3.5** 全部 4 组加固修复已完成并通过全量门控。**等待人工复查确认 Phase 2 正式结项并放行 Phase 3A**。

---

## 一、4 组专项修复落地清单

### 1. `r2_backup.py` 生产级加固与独立 SigV4 验证（[r2_backup.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/persistence/r2_backup.py) 395 行 & [test_phase2c3_r2_backup.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c3_r2_backup.py) 286 行）
- **SigV4 路径与默认端口规范化**：`sign_aws4_request()` 先对 `parsed.path` 执行 `unquote()` 再按 `safe="/-_.~"` 单次编码，消除二次转义；`_normalized_host_header()` 自动剥离 `https:443` 与 `http:80` 默认端口。
- **5 处生产稳定性边界**：
  1. `run_r2_backup(..., prefix=None)` 默认继承 `client.config.prefix`；
  2. `R2BackupClient.list_objects()` 完整循环处理 `ListObjectsV2` 分页（`<IsTruncated>` + `<NextContinuationToken>`）；
  3. `prune_backups()` 删除 `.sha256` 伴随文件时仅忽略 `exc.code == 404`，`403`/`500` 等故障正常抛出；
  4. `create_online_sqlite_snapshot()` 对路径进行 `urllib.parse.quote` 转义、使用步进拷贝 `src_conn.backup(dst_conn, pages=256, sleep=0.02)` 并在关闭前执行 `PRAGMA quick_check` 断言 `"ok"`；采用分块流式 SHA-256 与流式 `gzip.GzipFile` + `put_file()` 消除内存峰值；`R2Config.timeout_sec` 可配置（默认 `60.0`）；
  5. 新增运维 CLI 入口 `python -m onelife_server.persistence.r2_backup --config <path>`。
- **独立 KAT 与异常路径测试**：新增独立预计算十六进制常量的 `test_sigv4_independent_kat_vector()`（无自签自证），以及 `403` 负向鉴权、`max_keys=2` 跨页分页拉取清理、`500` 上传失败不破坏已有 `backup_status.json` 原子保护及 CLI 实测。

### 2. Layer 2 黄金基线重构（[golden_cases_2c3_layer2.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/golden_cases_2c3_layer2.py) 139 行 & [test_phase2c3_golden_layer2.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c3_golden_layer2.py) 221 行）
- **去重换样与多样性**：彻底移除与 `2B-1` 重复的 7 条及扎堆 `1036_*` 样本，替换为 **81 组** 100% 独立真实样本（40 组 `-1_*` 自动衰减 + 41 组 `actor > 0` 合成配方，含 `_LA`、`_LT`、`reverse_use_actor`、`reverse_use_target`、`epoch_auto_decay`）。
- **两段式解耦（永不空跑、`0 skipped`）**：
  - Stage 1（恒定执行）：完整保留并透传 `last_use_actor` / `last_use_target` / `reverse_use_*` 等字段执行 `evaluate_transition()`，并对 40 组衰减用例同步校验 `lookup_auto_decay()` 与 `compute_decay_duration_ms()`（含负值 epoch 衰减）；
  - Stage 2（`DATA7_DIR.is_dir()` 为真时）：调用真实 `onelife_asset_compiler.parsers.transitions_parser.parse_transition_file()` 与 `objects_parser.parse_object_txt()` 逐字段比对磁盘资产。
- **全局注册表守卫**：`test_golden_registry_integrity()` 审计 `2B-1` + `2C-3` 全量注册表——**201 组用例 ID 100% 唯一**（Layer 1 100 组 + Layer 2 101 组，其中 Layer 2 独立去重 `source_ref` 达 **100 条**）。

### 3. Layer 1 契约补实与清理（[golden_cases_2c3_layer1.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/golden_cases_2c3_layer1.py) 245 行 & [test_phase2c3_golden_layer1.py](file:///home/antigravity/student570/onelife-next/packages/server/tests/test_phase2c3_golden_layer1.py) 189 行）
- `_phys_cases`、`_container_cases`、`_movement_cases` 全部改为**显式硬编码常量**（消除同源公式自算）。
- 补齐 `age = -1.0, 16.0, 40.0, 44.0, 65.0` 拐点、防自嵌套（`container_id == item_id`）、非空容器禁止装入、容器缩容溢出掉落、`bro +8%` 临界放行与对角线距离检验。
- 修正温度饥饿 `source_ref` 为 `synthetic_fixture`，并以 `_as_int` / `_as_float` / `_as_int_list` / `_as_str_map` 彻底清除 `# type: ignore[...]`。

---

## 二、Phase 2C-2 核心引擎遗留项结项确认

经逐行核对与回归测试，以下 3 项核心引擎缺陷已全部合入并闭环：
1. **`held_decay_eta_ms` 全链路贯通**：[entities.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/entities.py#L30)、[delta_applier.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/delta_applier.py#L42-L90)、[lifecycle_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/lifecycle_ops.py#L134)；覆盖测试 `test_cross_tick_held_decay_eta_preservation_and_death_drop`。
2. **同 Tick 多槽位到期与主格 `restretch` 防误杀**：[decay_ops.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/decay_ops.py#L112-L195)；覆盖测试 `test_same_tick_multislot_and_main_tile_restretch_no_miskill`。
3. **非空容器 `put` / `wear` / `use` 保护**：[container_actions.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/container_actions.py#L57-L197)、[step_kernel.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/core/step_kernel.py#L337-L360)；覆盖测试 `test_evaporation_guards_use_transform_and_metadata_preservation`。

---

## 三、Phase 3A（Godot 4 瘦客户端最小可连闭环）前置拆分计划

1. **工程骨架与 Compatibility 渲染器**：初始化 `client/project.godot`（Godot 4 Compatibility 渲染器、1280×720 视口与无头导出基线）。
2. **纯 GDScript `msgpack.gd` 与跨语言双向黄金测试**：实现零插件纯 GDScript MessagePack 编解码器（`ext`/`bin`/`map`/`array`/`int64`/`float64`），并与 `tests/golden/fixtures/` 黄金二进制夹具做 Python ↔ GDScript 双向一致性校验。
3. **运行时资产动态加载器 `asset_bundle_loader.gd`**：按服务端协议版本号动态加载编译后的 `objects` / `sprites` 资源包，构建本地纹理与精灵缓存。
4. **最小可连闭环 `ws_client.gd` + 场景渲染**：实现 WebSocket 握手、`AuthLogin` -> `WelcomeSnapshot` -> `ChunkDeltaBatch` / `EntityDeltaBatch` 接收渲染，并跑通「登录 -> 移动 -> 拾取/放置交互 -> 画面同步」最小闭环。

---

## 四、全量门控实测结果

- `uv run ruff check .`：`All checks passed!`（0 errors）
- `uv run ruff format --check .`：`106 files already formatted`
- `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
- `uv run pytest -v`：**`299 passed in 49.38s`**（0 failed, 0 skipped）
- `uv run python scripts/check_loc.py`：核心生产源码零 `>500` 行告警（`r2_backup.py` 395 行，`step_kernel.py` 489 行，`social_ops.py` 433 行，`tick_engine.py` 432 行，`web-portal/server.py` 419 行）
- `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空
