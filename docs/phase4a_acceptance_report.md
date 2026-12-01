# Phase 4A 验收报告（含 Phase 4A.5 定向加固）

> **阶段状态**: 已完成并通过全量门控（`Phase 4B` 继续保持严格冻结）
> **交付范围**: 3B-3.5 三处轻量收口 + `client/addons/onelife_tools/` 只读资产/动画检视与体检插件 + `@tool` 传递依赖闭包与编辑器模式验证 + 无头自动化回归测试

---

## 一、3B-3.5 轻量收口闭环

| 项 | 文件 | 修复内容 | 回归验证 |
| :--- | :--- | :--- | :--- |
| 1 | [main.gd](file:///home/antigravity/student570/onelife-next/client/scripts/main.gd) | `_on_chat_submitted()` 命中 7 个社交斜杠命令（`/invite`、`/accept`、`/decline`、`/unrel`、`/find`、`/rel`、`/soul`，忽略大小写）一律走 `ws_client.send_say_chat()`；其余 `/` 命令且 `_is_admin == true` 走 `ws_client.send_admin_cmd()` | `test_phase4a_editor_plugin.gd::_test_wrapups()` |
| 2 | [hud_panel.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/hud_panel.gd) | `show_death_modal()` 隐藏顶栏 `_social_btn` 与 `_admin_btn`；`set_auth_soul_id(sid)` 在 `sid == null` 或空串时清空 `_soul_id = ""` | `test_phase4a_editor_plugin.gd::_test_wrapups()` |
| 3 | [test_godot_phase3b3_ui_panels.py](file:///home/antigravity/student570/onelife-next/tests/golden/test_godot_phase3b3_ui_panels.py) | Live E2E `accounts.tsv` 补齐为标准 7 列格式（`admin@test.local\tADMIN_KEY_123\tadmin\tactive\t0\t\tSOUL_ADMIN_1\n`），使 `SOUL_ADMIN_1` 正确落入第 7 列 `soul_id` | `pytest` Live E2E 通过 |

---

## 二、Phase 4A 核心交付（`client/addons/onelife_tools/`）

- **插件入口与生命周期**:
  - [plugin.cfg](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/plugin.cfg)（名称/版本/作者/描述/脚本路径完整）
  - [plugin.gd](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/plugin.gd)（`@tool`、`extends EditorPlugin`；`_enter_tree()` 挂载 Dock，`_exit_tree()` 执行 `remove_control_from_docks()` + `queue_free()` + 引用清零）
  - `project.godot` 零编辑器硬依赖，`--headless` 全量测试零新增错误。
- **只读检视面板**: [inspector_dock.gd](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/inspector_dock.gd)（361 行）
  - 复用 `AssetBundleLoader`、`AnimationBundleLoader`、`LayeredObjectView`、`LayeredAnimator`，仅读取 `client_catalog.msgpack` 与 `client_animations.msgpack`（绝不读取 `server_world.msgpack`）。
  - 支持按物体 ID、中文名（`i18n_objects_chinese`）、`base_name` / `tags.base_name` 检索（含 `dummy_overrides` 继承链解析）。
  - `set_preview_age()` / `set_preview_worn()` / `set_preview_held()` 同步刷新 `_show_info()`；`reload()` 同步重置 `anim_paused = false`、`last_audit.clear()`、`_info.clear()` 与 `_report.clear()`。
- **完整性体检**: [asset_audit.gd](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/asset_audit.gd)（118 行）
  - 通过公共方法 `AnimationBundleLoader.get_animation_count()` 读取动画数，不再穿透私有字段 `_by_obj_type`。
  - `stats` 补齐 `schema_version`，统计 `data_version`、`base_objects`、`dummy_overrides`、`sprites`、`atlas_pages`、`ground_textures`、`sounds`、`animations`。
  - 扫描 `dummy_overrides` 断链/环（`dummy_cycle`）/超深、`atlas_pages` 缺失、缺失 `sprite_id`、缺失音频文件；使用 `bbcode_enabled = false` + `push_color` / `add_text` 输出纯文本安全报告。

---

## 三、Phase 4A.5 `@tool` 传递依赖闭包与编辑器模式验证

为避免 Godot 4.3 编辑器模式下未标注 `@tool` 的依赖被实例化为 `PlaceHolderScriptInstance`，插件完整依赖闭包均已标注 `@tool` 且确认无会在编辑器触发运行态副作用的 `_ready()` / `_process()`：

1. [plugin.gd](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/plugin.gd)
2. [inspector_dock.gd](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/inspector_dock.gd)
3. [asset_audit.gd](file:///home/antigravity/student570/onelife-next/client/addons/onelife_tools/asset_audit.gd)
4. [asset_bundle_loader.gd](file:///home/antigravity/student570/onelife-next/client/scripts/assets/asset_bundle_loader.gd)
5. [animation_bundle_loader.gd](file:///home/antigravity/student570/onelife-next/client/scripts/assets/animation_bundle_loader.gd)（新增 `get_animation_count() -> int`）
6. [layered_object_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/layered_object_view.gd)
7. [layered_animator.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/layered_animator.gd)
8. [msgpack.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/msgpack.gd)
9. [generated_protocol.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/generated_protocol.gd)（通过修改 [codegen.py](file:///home/antigravity/student570/onelife-next/packages/schema/src/onelife_schema/codegen.py) 重新生成）

---

## 四、自动化测试与全量门控实测

- **新增/更新测试**:
  - [test_phase4a_editor_plugin.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_phase4a_editor_plugin.gd)（225 行，输出 `PHASE4A_PLUGIN_OK`）：覆盖 3B-3.5 收口、`rec.free()` 零孤儿节点清理、切换手持态信息栏同步、重载状态清零、`schema_version` 统计及 `dummy_cycle:2003` / `dummy_cycle:2004` 环路检出（6 项构造异常全中）。
  - [test_godot_phase4a_editor_plugin.py](file:///home/antigravity/student570/onelife-next/tests/integration/test_godot_phase4a_editor_plugin.py)（307 行）：包含 `test_godot_phase4a_editor_plugin`、`test_onelife_tools_tool_closure`（静态 `@tool` 闭包校验）及 `test_godot_editor_mode_plugin_load`（`godot --headless --editor --quit --path client` 返回码为 0 且无 `SCRIPT ERROR` / `Parse Error` / `PlaceHolderScriptInstance`）。
- **门控结果**:
  - `uv run ruff check .`: 0 errors (`All checks passed!`)
  - `uv run ruff format --check .`: `116 files already formatted`
  - `uv run basedpyright`: `0 errors, 0 warnings, 0 notes`
  - `uv run pytest -q -rs`: `310 passed`（0 failed, 0 skipped）
  - `uv run python scripts/check_loc.py`: 所有 Phase 4A/4A.5 新增与修改核心 `.gd <= 400` 行、`.py <= 500` 行
  - 外部三仓 `git status -s`: `OneLife` / `OneLifeData7` / `minorGems` 均为空
