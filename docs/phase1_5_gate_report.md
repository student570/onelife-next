# Phase 1.5《Gate 验收与资产加载基准报告》

## 1. 交付项达成总览

本次 Phase 1.5 Engineering Gate 严格在不触碰任何 Phase 2 服务端业务代码、不修改外部只读三库（[OneLife](file:///home/antigravity/student570/OneLife)、[OneLifeData7](file:///home/antigravity/student570/OneLifeData7)、[minorGems](file:///home/antigravity/student570/minorGems)）的前提下，全部 5 项门控要求均已完成并通过验收：

| 门控项 | 核心变更与位置 | 状态 |
| --- | --- | --- |
| **1. 三份消费者隔离产物拆分** | [bundles.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/bundles.py)、[inheritance.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/inheritance.py)、[loaders.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/loaders.py)、[bundle_writer.py](file:///home/antigravity/student570/onelife-next/packages/asset-compiler/src/onelife_asset_compiler/packers/bundle_writer.py) | **PASS** |
| **2. `_LT` / `probSet` / `variableDummy` 确定性测试** | [test_phase15_parity_and_bundles.py](file:///home/antigravity/student570/onelife-next/packages/asset-compiler/tests/test_phase15_parity_and_bundles.py)、[probset.py](file:///home/antigravity/student570/onelife-next/packages/asset-compiler/src/onelife_asset_compiler/expanders/probset.py) | **PASS** |
| **3. 地表材质统一无损 PNG** | [atlas_packer.py](file:///home/antigravity/student570/onelife-next/packages/asset-compiler/src/onelife_asset_compiler/packers/atlas_packer.py)（`8` 张 `ground_*.tga` -> `ground_*.png`，像素逐字节校验一致） | **PASS** |
| **4. 独立子进程加载基准测试（4 场景）** | [benchmark_assets.py](file:///home/antigravity/student570/onelife-next/scripts/benchmark_assets.py) | **PASS** |
| **5. 代码质量与 `--strict` 编译全绿** | `ruff`、`basedpyright`（Strict）、`pytest`（17/17）、`check_loc.py`、`onelife-compile-assets --strict` | **PASS** |

---

## 2. 三份消费者隔离产物设计与继承契约

原 `106 MB` 单文件 `world_data.msgpack` 已拆分为三份消费者隔离的版本化产物，并在 `dist/assets/v441/manifest.json`（`SplitAssetManifest`）中显式声明每份产物的 `sha256`、`size_bytes`、`schema_version`、`data_version` 与 `depends_on`；`world_data.sqlite`（`4.9 MB`）保持只读目录索引不变：

| 产物文件 | 大小 | Schema 版本 | 目标消费者 | 内容边界与规范 |
| --- | ---: | ---: | --- | --- |
| `server_world.msgpack` | **30.75 MiB** (`32,246,472 B`) | `SERVER_WORLD_SCHEMA_VERSION = 1` | `packages/server` | **Gameplay-only**：`10,810` `ServerObjectDef`、`287` `CategoryDef`、`53,322` `TransitionRule`、`ground_heat`（`4..6`）。完全剥离 `SpriteLayer`、UI、音频与 i18n。 |
| `client_catalog.msgpack` | **14.27 MiB** (`14,959,373 B`) | `CLIENT_CATALOG_SCHEMA_VERSION = 1` | `client/` (Godot 4) | **Visual metadata**：`2,437` `SpriteMeta`、`4,431` `ClientBaseObjectDef`、`6,379` `ClientDummyOverride`、`atlas_entries`、`ground_textures`、`sounds`、`i18n`。 |
| `client_animations.msgpack` | **13.91 MiB** (`14,592,711 B`) | `CLIENT_ANIMATIONS_SCHEMA_VERSION = 1` / `ANIM_TRACK_SCHEMA_VERSION = 1` | `client/` (Godot 4) | **Animation-only**：顶层版本化 Map-struct 兼容壳包裹 `3,517` 条 `CompactAnimationDef`，共 `66,597` 条轨道，每条为 `ANIM_TRACK_FIELD_ORDER` 规定的 **23 个 `IEEE-754 float64`** 紧凑元组。 |
| `world_data.sqlite` | **4.9 MiB** | `ASSET_SCHEMA_VERSION = 1` | `web-portal` / `analytics` | 只读对象/转变检索库（保持不变）。 |

### `ClientDummyOverride` 纯函数继承与循环引用规范（[inheritance.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/inheritance.py)）
1. **解析优先级**：`resolve_client_object(...)` 若命中 `base_objects` 直接构建并应用满使用 `use_appear` 初始隐藏；若命中 `dummy_overrides`，则沿 `parent_id` 向上回溯至根基类，再自顶向下叠加覆盖：
   - 非 `None` 标量覆盖字段（`map_chance_override`、`creation_sound_override`）优先覆盖父值；
   - `raw_description`、`base_name`、`is_variable_hidden` 覆盖 `ObjectTags`；
   - `hidden_layer_indices` 叠加标记对应 `ResolvedSpriteLayer.skip_drawing = True`（对应 [objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L2978-L3123) `setupSpriteUseVis`）。
2. **环检测与断链检测**：维护 `visited: set[int]` 与 `max_depth = 8`，遇到循环 `parent_id` 立即抛出 `InheritanceCycleError`，父 ID 缺失立即抛出 `MissingParentError`。

### `client_animations.msgpack` 紧凑轨道格式契约（[bundles.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/bundles.py)）
* 顶层包含 `schema_version`、`data_version`、`track_schema_version`、`track_field_order`（显式列出 23 个字段名）。
* 23 个 `IEEE-754 float64` 固定顺序：`[offset_x, offset_y, start_pause_sec, x_osc_per_sec, x_amp, x_phase, y_osc_per_sec, y_amp, y_phase, rot_center_x, rot_center_y, rot_per_sec, rot_phase, rock_osc_per_sec, rock_amp, rock_phase, duration_sec, pause_sec, fade_osc_per_sec, fade_hardness, fade_min, fade_max, fade_phase]`。
* 版本演化规则：未来若增删轨道字段或变更单位语义，必须同步递增 `ANIM_TRACK_SCHEMA_VERSION` 与 `CLIENT_ANIMATIONS_SCHEMA_VERSION`，旧版本加载器将在 [loaders.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/loaders.py) 中被显式 `SchemaVersionError` 拒绝。

---

## 3. 地表材质格式统一（TGA -> 无损 PNG）

8 张生物群落地表贴图已全部从 `ground_*.tga`（原 `8.1 MB`）无损转为 `dist/assets/v441/ground/ground_*.png`（共 **`752 KB`**），并在编译期逐张重加载校验 `size` 与 RGBA 字节流 100% 一致：

* `ground_0.png` (`128 KB`)、`ground_1.png` (`77 KB`)、`ground_2.png` (`130 KB`)、`ground_3.png` (`82 KB`)、`ground_4.png` (`82 KB`)、`ground_5.png` (`85 KB`)、`ground_6.png` (`100 KB`)、`ground_U.png` (`54 KB`)。

---

## 4. 新增 Semantic Parity Tests 与全量质量门控

在原有 13 条测试基础上新增 4 条 Phase 1.5 确定性测试（总计 **17 passed in 9.91s**）：
1. **`test_independent_lt_branches_and_reverse_lt`**：验证 `-1_1255_LT.txt`（`Gosling`，`reverseUseTarget=False` 映射 `use_dummy_ids[0]` -> `1256`）、`126_409_LT.txt`（`Clay + Clay Pit`，`reverseUseTarget=True` 保留 `target=409` 与 `last_use_target=True` -> `125`，并与 `126_409.txt` 填充链共存）及多使用次数 Actor 在 `_LT` 下的 `actorMinUseFraction` 透传分支（[transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L1287-L1325)）。
2. **`test_prob_set_deterministic_parsing_cdf_and_no_cat_expansion`**：验证 `categories/1948.txt`（52 项权重解析与 `sum ≈ 1.0`）、`0_1939.txt` 保留 `new_target=1948` 不展开（[transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L406)）、以及确定性 CDF 区间边界 (`0.0` / `0.019231` / `0.019232` / `0.999`) 与权重和 `< 1.0` 时回退 `parentID`（[categoryBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/categoryBank.cpp#L977-L995)）。
3. **`test_variable_dummy_inheritance_transitions_and_cycle_detection`**：验证 `917`（`Key $10`）、`922`（`Locked Wooden Door# vert $10` 隐藏标记 `is_variable_hidden=True`）、`4721`（`+varNumeral` `- 01..30`）、`917_922.txt` 同步 10 对变量转变（-> `923` `Open Locked Wooden Door - A..J`），以及 `InheritanceCycleError` / `MissingParentError`。
4. **`test_use_vis_and_versioned_loader_rejection`**：验证 23 浮点轨道 pack/unpack 无损及三份加载器在 `schema_version` / `data_version` / `track_schema_version` 错配时抛出 `SchemaVersionError`。

* **静态检查结果**：
  * `uv run ruff check .` -> `All checks passed!`
  * `uv run ruff format --check .` -> `37 files already formatted`
  * `uv run basedpyright` -> `0 errors, 0 warnings, 0 notes`
  * `uv run python scripts/check_loc.py` -> 仅 `objects_parser.py` (`468` 行) 处于 `400–500` 非阻断提示，其余全数 `<= 400` 行。
  * 外部三库 `git status` 全为空（零修改）。

---

## 5. 独立子进程 Asset Loading Benchmark 实测表

通过 `uv run python scripts/benchmark_assets.py --bundle-dir ./dist/assets/v441` 执行，**4 个场景均在独立干净 Python 子进程中启动并统计 `/proc/self/status` `VmHWM`**：

| 必测场景 | Artifact Size | Decode Time | Peak RSS | Objects & Referential Integrity | Transitions & Index Integrity | Animations & Frame Integrity | 状态 |
| --- | ---: | ---: | ---: | --- | --- | --- | --- |
| **1. 服务端独立加载 `server_world.msgpack`** | `30.75 MiB` (`32,246,472 B`) | `134.57 ms` | `92.43 MiB` | `10,810`（全部 ID/引用有效） | `53,322`（`53,322` 主键索引完整） | `0`（已剥离） | **PASS** |
| **2. 客户端独立加载 `client_catalog` + `client_animations`** | `28.18 MiB` (`29,552,084 B`) | `272.02 ms` | `132.48 MiB` | `10,810`（`4,431` 基类 + `6,379` 覆盖，Sprite 引用 100% 有效） | `0`（已剥离） | `3,517`（`66,597` 条 23-float 轨道全部解包校验） | **PASS** |
| **3. `useDummy` / `variableDummy` 继承解析与环检测** | `14.27 MiB` (`14,959,373 B`) | `385.67 ms` *(含全量解析)* | `55.86 MiB` | `10,810` 全量解析（`6,379` 派生全部成功 + 注入环触发 `InheritanceCycleError`） | `0` | `0` | **PASS** |
| **4. 注入不匹配 `schema_version` / `data_version` 拒绝** | `1,517 B` *(测试夹具)* | `0.00 ms` | `13.87 MiB` | 3/3 错配加载器均严格抛出 `SchemaVersionError` | — | — | **PASS** |
