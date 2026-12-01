# Phase 3B-2 / 3B-2.5 验收报告（骨骼枢轴公转、6 槽衣物锚点联动与轻量音效加固）

> [!IMPORTANT]
> **Phase 3B-2 与 Phase 3B-2.5** 全部 P0/P1 修复、实资产抽检与全量门控均已通过。**Phase 3B-3（完整 `002.md`/`003.md` 社交/谱系/管理/死亡 UI 面板与聊天框）与 Phase 4 继续保持严格冻结**，等待人工复查放行。

---

## 一、C++ 源码枢轴/公转行号依据与真实 `v441` 资产核验

1. **旋转枢轴与父子刚体公转**（`../OneLife/gameSource/animationBank.cpp`）：
   - `rotCenterOffset` 枢轴补偿（`2509-2521`）：`newCenter = rotate(rotCenterOffset, -2*M_PI*rot); spritePos -= (newCenter - rotCenterOffset)`；映射至 Godot 2D（`+Y` 向下、`+angle` 顺时针）为 `pivot_shift = rc - rc.rotated(drot)`（`rc = Vector2(rot_center_x, -rot_center_y) * LAYER_SCALE`）。
   - 父子刚体公转链（`2589-2626`）：子层围绕父枢轴旋转 `child_offset = (rest_pos + local_dpos) - p_rest_pos`、`world_pos = p_rest_pos + child_offset.rotated(p_acc_drot) + p_acc_dpos`。
   - `processFrameTimeWithPauses`（`1783-1845`）：先拦截 `frame_time < start_pause` 返回 `0.0`，再计算 `t = frame_time - start_pause`，仅当 `pause > 0.0 and dur > 0.0` 时执行 `dur + pause` 周期折叠；`dur == 0.0, pause == 0.0` 直接返回 `t`。
   - 隐式/显式 `fade`（`2193-2234`）：全量按 `(f_max - f_min) * (0.5 * hard_val + 0.5) + f_min` 求值，显式 `fade_min=0.0, fade_max=0.0` 精确输出 `0.0`（对应 `v441` 人物 `19` 隐藏 `PersonShadowB/C`）。
2. **真实 `v441` 6 槽衣物与 `invis_holding`**：
   - 核验 `dist/assets/v441/client_catalog.msgpack`：真实资产仅含 `h/t/b/s/p` 五类衣物标签（无 `s2`），`EntityView._apply_clothing()` 自动将第二只 `clothing == "s"` 路由至 `"s2"`。
   - 真实穿戴样例（人物 `19` 穿戴 `[199, 201, 128, 203, 203, 198]`：`Rabbit Fur Hat`、`Rabbit Fur Shawl`、`Reed Skirt`、双 `Rabbit Fur Shoe`、`Backpack`）全部 6 槽可见，头部 `Cloth_h` 位于脚部 `Cloth_s` 之上，且在 `step_animation()` 中随 `Body` 对应骨骼部位（`Head` / `Body` / `LegRight` / `LegLeft`）实时联动。
   - `LayeredObjectView.set_object()` 新增 `is_held: bool = false` 过滤 `invis_holding == true`（手持时隐藏地面阴影），`EntityView` 读取 `held_offset_x/y`（如人物 `19` 为 `(17.0, -12.0)`）并保留原生 `LAYER_SCALE`（去除 `0.6x` 失真）。
3. **真实音频格式与 `play_sound_spec` 语法**：
   - `dist/assets/v441/client_catalog.msgpack` 含 `406` 条音效（`402` 个 `.wav` + `4` 个 `.ogg`，如 `1940: audio/sounds/1940.ogg`）；物体 `creation_sound` / `using_sound` 实测格式为 `"-1:0.250000"`、`"6:0.250000"`、`"147:0.250000"`。
   - `AudioManager` 兼容 `,` / 空格 / `#` 分隔多变体与 `:volume` 映射 `linear_to_db`，校验 RIFF PCM `audio_format == 1`、`bits_per_sample in [8, 16]` 并对 8-bit PCM 执行 `^ 0x80` 符号转换；失败路径写入负缓存；`WorldView` 通过 `_hydrated_chunks` 彻底杜绝首包音效风暴。

---

## 二、Phase 3B-2.5 交付清单与文件行数

| 模块 | 文件 | 行数 | 说明 |
| --- | --- | --- | --- |
| 静态多层视图 | [layered_object_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/layered_object_view.gd) | 262 | 隐藏骨骼 `_rest_poses` 保链、`is_held` 过滤、`get_source_layer_count()` / `reset_to_rest_poses()` |
| 分层动画器 | [layered_animator.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/layered_animator.gd) | 191 | 零反射类型化 API、`process_frame_time()` 修复、`rot_center` + 刚体公转、尾部超长子图层遍历、显式 `fade=0` |
| 动画资产加载 | [animation_bundle_loader.gd](file:///home/antigravity/student570/onelife-next/client/scripts/assets/animation_bundle_loader.gd) | 123 | 校验 `track_field_order.size() == 23`、两阶段 `extra_index` 继承查找 |
| 实体与衣物视图 | [entity_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/entity_view.gd) | 216 | 双 `s -> s/s2` 路由、身体部位锚点同步、`is_held` + `held_offset_x/y`、动画缓存与 `force_zero_start` |
| 三层世界视图 | [world_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/world_view.gd) | 304 | `_hydrated_chunks` 防首包音效风暴、已水合实体手持变更 `using_sound` 钩子 |
| 轻量音效管理器 | [audio_manager.gd](file:///home/antigravity/student570/onelife-next/client/scripts/audio/audio_manager.gd) | 188 | `play_sound_spec()` 安全拆分与音量、`fmt ` PCM 校验 + 8-bit `^ 0x80`、负缓存与 `play_count` |
| 无头测试套件 | [test_phase3b2_anim_clothing_audio.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_phase3b2_anim_clothing_audio.gd) / [test_godot_phase3b2_anim_clothing_audio.py](file:///home/antigravity/student570/onelife-next/tests/golden/test_godot_phase3b2_anim_clothing_audio.py) | 186 / 292 | 覆盖枢轴公转+隐藏父骨、双边界 `process_frame_time`、双 `s` 鞋+`invis_holding`、防风暴、WAV 校验/8-bit/负缓存及真实 `v441` 6 槽+`.ogg` 解码 |

---

## 三、全量门控实测结果

- `uv run ruff check .`：`All checks passed!`（0 errors）
- `uv run ruff format --check .`：`112 files already formatted`
- `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
- `uv run pytest -q`：**`305 passed in 87.96s`**（0 failed, 0 skipped）
- `uv run python scripts/check_loc.py`：Python 核心生产源码 `<= 500` 行；客户端 Phase 3B-2.5 核心 `.gd` 均 `<= 304` 行
- `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空
