# Phase 3B-1 / 3B-1.5 验收报告（静态多层物体组合渲染、区块群系平铺与定向加固）

> [!IMPORTANT]
> **Phase 3B-1 与 Phase 3B-1.5** 全部交付、真资产核验、无头实测与全量门控均已通过。**Phase 3B-2（骨骼/分层动画、6 槽衣物、音效）、Phase 3B-3（完整社交/谱系/管理/死亡 UI 面板）与 Phase 4 继续保持严格冻结**，等待人工复查放行。

---

## 一、C++ 源码契约与真资产核验结论

1. **`center_anchor_x/y` 与 `h_flip` 符号约定**：
   - 核对 `../OneLife/gameSource/spriteBank.cpp:265-268` 与 `../minorGems/game/platforms/openGL/SpriteGL.cpp:523-540`：
     - C++ 原版计算 `posX = inPosition.mX - centerOffset.x`（`h_flip` 异或取反时 `centerOffset.x = -centerOffset.x`）与 `posY = inPosition.mY + centerOffset.y`（OpenGL `+Y` 向上）。
     - 映射至 Godot 2D（`+Y` 向下）后，`LayeredObjectView` 对每层设置 `sp.offset = Vector2(anchor_x if is_flipped else -anchor_x, -anchor_y)`，并在池化复用/隐藏时强制归零 `sp.offset = Vector2.ZERO`、`sp.material = null`。
2. **`age_start` / `age_end` 年龄层闭开区间**：
   - 核对 `../OneLife/gameSource/objectBank.cpp:6156-6164`：`if (inAge < spriteAgeStart[i] || inAge >= spriteAgeEnd[i]) continue;`（左闭右开 `[age_start, age_end)`，`-1` 表示无边界）。`LayeredObjectView._is_age_filtered()` 严格对齐该区间判定，`WorldView` 渲染角色 `Body` 时传入 `float(ed.get("age", 20.0))`。
3. **混合模式（`multiplicative_blend` / `additive_blend`）**：
   - `LayeredObjectView` 共享两个 `static` `CanvasItemMaterial` 实例（`BLEND_MODE_MUL` 用于地面阴影等白底乘算精灵，`BLEND_MODE_ADD` 用于加法高光层），避免每次建层分配新材质。
4. **真实 HD 精灵与 `ground_*.png` 分辨率核验**：
   - 核对 `dist/assets/v441/client_catalog.msgpack` 与 `../OneLifeData7/sprites_hd/*.png` vs `sprites/*.tga`：全部 `2437` 张 `sprites_hd` PNG 均为 **1x 原生分辨率**（`size diffs: 0`），因此无需对 `has_hd_png` 做 `/ 2` 缩放补偿。
   - 核对 `dist/assets/v441/ground/*.png`（`ground_0.png`..`ground_6.png`、`ground_U.png`）：全部为 **`512x512`**（即 `4x4` 格、`128px/tile`）。`WorldView._refresh_ground_quad()` 据此按 `px_per_tile = 128.0 if sz.x >= 256.0 else sz.x` 开启 `TEXTURE_REPEAT_ENABLED` + `region_rect`，实现 4 个 `16x16` 象限无缝平铺。

---

## 二、Phase 3B-1.5 交付清单与文件行数

| 模块 | 文件 | 行数 | 说明 |
| --- | --- | --- | --- |
| 协议与代码生成 | [protocol.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/protocol.py) / [generated_protocol.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/generated_protocol.gd) | 260 / 34 | `ChunkDeltaBatch` 新增可选 `biome_quads: tuple[int, ...] = ()` 并同步重生成 GDScript 常量 |
| 服务端区块群系 | [chunk_grid.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/chunk_grid.py) / [biome_gen.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/world/biome_gen.py) | 220 / 139 | `generate_chunk_if_absent()` 计算并写入 `biome_quads`；`build_chunk_delta_batch()` 下发 4 象限群系 |
| 资产加载器 | [asset_bundle_loader.gd](file:///home/antigravity/student570/onelife-next/client/scripts/assets/asset_bundle_loader.gd) | 289 | 新增 `get_sprite_meta()`、`_resolved_cache` 只读合并缓存、负键 `-(biome_id + 1)` 地表回退 |
| 多层物体渲染 | [layered_object_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/layered_object_view.gd) | 191 | 固定 `sp.z_index = 0`、锚点与乘/加混合材质、1:1 原始下标映射与 Rest Pose 缓存、年龄过滤、空 Loader 与缩放幅度保护 |
| 三层世界渲染 | [world_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/world_view.gd) | 299 | `_tile_layer`/`_entity_layer` 开启 `y_sort_enabled = true`、`biome_quads` 4 象限无缝平铺、空 Loader 防污染、`clear_world()` 重置 `_camera` |
| 主场景控制器 | [main.gd](file:///home/antigravity/student570/onelife-next/client/scripts/main.gd) | 120 | 任何断线均优先保留 `_last_death_summary` 并无条件清空状态 |
| 无头测试套件 | [test_phase3b1_rendering.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_phase3b1_rendering.gd) / [test_scene_smoke.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_scene_smoke.gd) / [test_godot_phase3b1_rendering.py](file:///home/antigravity/student570/onelife-next/tests/golden/test_godot_phase3b1_rendering.py) | 141 / 83 / 248 | 真实 `ChunkDeltaBatch` 4 象限联调、12+ 层 `z_index==0`、锚点/混合材质/池重置、1:1 索引与年龄过滤、死亡摘要保留 |

---

## 三、真实编译产物抽检与全量门控结果

- **真实编译产物 Godot 4.3 无头抽检**（`dist/assets/v441/client_catalog.msgpack`）：
  - `REAL_CATALOG_OK base=4431 dummy=6379 g0=(512, 512) p19_age20=29 p19_age5=22`
  - 92 层人物对象 `19`（`Female001 D`）在 `render_age=20.0` 过滤为 `29` 个活动层、在 `render_age=5.0` 过滤为 `22` 个活动层。
- `uv run ruff check .`：`All checks passed!`（0 errors）
- `uv run ruff format --check .`：`110 files already formatted`
- `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
- `uv run pytest -q`：**`304 passed in 52.43s`**（0 failed, 0 skipped）
- `uv run python scripts/check_loc.py`：Python 核心生产源码零 `>500` 行告警；客户端 Phase 3B-1.5 核心 `.gd` 均 `<= 299` 行
- `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空

---

## 四、Phase 3B-2 接入接口预览（冻结待放行）

1. **`LayeredObjectView.get_layer_sprite_by_source_index(raw_index: int) -> Sprite2D`**：按原始 `layers` 下标 1:1 取回对应子节点（隐藏/年龄过滤/缺图返回 `null`），直接对齐 `CompactAnimationDef.sprite_tracks[i]` 与 `SpriteLayer.parent`。
2. **`LayeredObjectView.get_layer_rest_pose(raw_index: int) -> Dictionary`**：返回缓存的静态基准姿态（`position`、`rotation`、`modulate`、`scale`），供 Phase 3B-2 动画轨道增量叠加并在动画停止时精确复位。
