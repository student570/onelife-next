# Phase 3B-3 / 3B-3.5 验收报告（UI 加固、BBCode 安全、真焦点隔离与全量门控）

> [!IMPORTANT]
> **Phase 3B-3 与 Phase 3B-3.5** 全部 P0/P1/P2 修复、真焦点隔离与实机/无头验证均已通过。**Phase 4（EditorPlugin 与生产打包发布）继续保持严格冻结**，等待人工复查放行。

---

## 一、Phase 3B-3.5 定向加固清单

1. **BBCode 注入根除与日志容量上限**（[chat_panel.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/chat_panel.gd) 104 行、[admin_panel.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/admin_panel.gd) 99 行）：
   - 关闭 `bbcode_enabled = false`，彻底移除 `[color=...]` 字符串拼接，改用 `push_color()` + `add_text()` + `pop()`，确保 `[font_size=200]`、`[shake]` 等按纯文本字面量渲染。
   - 新增 `MAX_LOG_LINES = 200` 滚动上限与 `AdminPanel.clear_log()`。
2. **焦点控制与输入态防卡死**（[ui_theme.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/ui_theme.gd) 42 行、[social_panel.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/social_panel.gd) 233 行、[main.gd](file:///home/antigravity/student570/onelife-next/client/scripts/main.gd) 232 行）：
   - `UiTheme.make_button()` 与 `SocialPanel._bond_select` 统一设置 `Control.FOCUS_NONE`。
   - 将 `KEY_ESCAPE` 释放 `LineEdit`/`TextEdit` 焦点移至 `main.gd._input()` 并调用 `vp.set_input_as_handled()`，绕过 Godot 4.3 `LineEdit._gui_input()` 提前吞键；`_unhandled_input()` 在输入态收到鼠标点击时自动失焦且不触发当次点击移动。
3. **基础物体名称回退与 `SocialPanel` 契约/跨局清理**（[asset_bundle_loader.gd](file:///home/antigravity/student570/onelife-next/client/scripts/assets/asset_bundle_loader.gd) 319 行、[protocol_codec.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/protocol_codec.gd) 122 行、[hud_panel.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/hud_panel.gd) 302 行）：
   - `get_object_display_name()` 按 `i18n_objects_chinese -> base_name -> tags.base_name -> #%d` 顺序回退。
   - `SocialPanel` 打开时自动发出 `rel` 拉取列表；`unrel` 携带 `bond_type` 并在伴侣离线时回退 `partner_soul_id`/`partner_name`；`partner_soul_id == null` 显示 `"未觉醒"`；新增 `SocialPanel.reset()` 与 `HudPanel.reset_session_panels()`；`make_social_cmd()` 对齐 `protocol.py:256`（`op<=32`、`bond_type<=32`、`target<=128`）。
4. **多年龄段骨骼锚点、登录/死亡/VoG 闭环与 P2 打磨**（[layered_object_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/layered_object_view.gd) 264 行、[entity_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/entity_view.gd) 275 行、[world_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/world_view.gd) 343 行、[death_modal.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/death_modal.gd) 66 行）：
   - `LayeredObjectView` 暴露 `rebuild_generation`，`EntityView._rebuild_body_anchors()` 优先仅匹配当前已激活图层并在年龄跨段重建时自动重算锚点；气泡文本 `> 48` 字符截断加 `"..."`。
   - `main.gd` 在 `auth_result(ok=true)` 缓存 `soul_id`、`set_welcome()` 用 `birth_x/birth_y` 初始化归巢偏移、`return_to_login_requested` 主动断连清场、`admin_resp` 在控制台关闭时同步回显至聊天框。
   - `WorldView._refresh_ground_visual()` 对 `>= 256px` 地表图切分 `128x128` 区域，`set_vog_state(enabled=false)` 立即恢复相机；`_key_edit.secret = true` 且弹窗改用锚点居中/靠右适配任意分辨率。

---

## 二、测试归属与实测结果

- **`test_scene_smoke.gd`（81 行）**：`main.tscn` 实例化、三层 `z_index`（`-10 < 0 < 10`）与 `y_sort_enabled`、`screen_to_tile` `-Y` 往返一致、`DeathModal` 在 `1000:session_ended` 保持可见并在确认后恢复登录框。
- **`test_phase3b3_ui_panels.gd`（228 行）+ `test_godot_phase3b3_ui_panels.py`（212 行）**：
  - `PHASE3B3_UI_PANELS_OK`：真实跨过 `_is_input_connected()` 验证 `KEY_R` 屏蔽 -> `_input(KEY_ESCAPE)` 失焦 -> 鼠标点击失焦 -> 失焦后 `KEY_R` 打开社交面板并自动发出 `rel`；验证 BBCode 字面量保留、`tags.base_name` 回退、`null` 灵魂显示 `"未觉醒"`、`decline` 与倒计时超时、多年龄段成人/儿童 `head` 锚点切换、`DeathModal` 7 字段与 `reset_session_panels()` 清场。
  - `PHASE3B3_LIVE_E2E_OK`：真实拉起 `onelife_server.cli`，校验 `chat_event.text == "hello_3b3"`、`social_update`、`admin_resp.ok == true`、`vog_state.enabled == true`。
- **全量门控**：
  - `uv run ruff check .`：`All checks passed!`（0 errors）
  - `uv run ruff format --check .`：`114 files already formatted`
  - `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
  - `uv run pytest -q`：**`307 passed in 73.91s`**（0 failed, 0 skipped）
  - `uv run python scripts/check_loc.py`：Python 核心生产源码 `<= 500` 行；客户端 Phase 3B-3.5 核心 `.gd` 均 `<= 343` 行
  - `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空
