# Phase 3A / 3A.5 验收报告（Godot 4 瘦客户端最小可连闭环与定向修复）

> [!IMPORTANT]
> **Phase 3A 与 Phase 3A.5** 全部交付、定向修复与 Godot 4.3 无头实机/场景烟雾验证均已完成并通过全量门控。**Phase 3B 与 Phase 4 继续保持严格冻结**，等待人工复查放行。

---

## 一、Godot 4 运行环境与架构红线核查

- **Godot 版本**：`4.3.stable.official.77dcf97d8`（`/home/antigravity/.local/bin/godot`）
- **渲染器与视口**：`client/project.godot` 强制启用 `GL Compatibility`（`gl_compatibility`）、`1280x720` 视口基线、`default_texture_filter=1`（Linear，适配高清平滑缩放），并开启 GDScript 严格静态类型告警升级为错误（`untyped_declaration=2`、`unsafe_property_access=2`、`unsafe_method_access=2`、`unsafe_cast=2`）。
- **零禁区违例**：零 C#/C++/GDExtension/第三方网络插件；零预烘焙 `.tres` 提交；客户端零加载 `server_world.msgpack`；外部三库（`../OneLife`、`../OneLifeData7`、`../minorGems`）`git status -s` 全部为空。

---

## 二、Phase 3A.5 定向修复清单

1. **世界坐标系与分层清理（`world_view.gd`）**：
   - 修复 `screen_to_tile()` 南北反转，改为 `roundi(-world_pos.y / TILE_SIZE)` 与 `-float(y) * TILE_SIZE` 渲染对齐。
   - 拆分 `_tile_layer`（`z_index = 0`）与 `_entity_layer`（`z_index = 10`），`facing < 0` 时手持物 X 偏移镜像为 `-14.0`。
   - 新增 `clear_world()` 清理地砖、实体节点与 `local_entity_id`。
2. **WebSocket 状态机与排空收口（`ws_client.gd`、`ws_auth.py`）**：
   - `STATE_OPEN` / `STATE_CLOSING` / `STATE_CLOSED` 均调用 `_drain_inbound_packets()`；`is_connected_ready()` 增加 `_welcomed` 门控；`disconnect_from_server()` 引入 `_closing` 握手保护；重连时关闭旧连接并重置 `_seq = 1`。
   - 服务端 [ws_auth.py](file:///home/antigravity/student570/onelife-next/packages/server/src/onelife_server/net/ws_auth.py) 在发送 `AuthResult(ok=False)` 后保留 50ms 刷新窗口再发送 `CloseConnection`，确保 Godot `WebSocketPeer` 在进入 `STATE_CLOSED` 前完成排空。
3. **协议解析与安全边界（`msgpack.gd`、`protocol_codec.gd`）**：
   - `_read_array()` / `_read_map()` 增加剩余字节数边界检查，拦截恶意超大长度头 OOM；`0xCF` 增加 `uint64` MSB 溢出保护（`uint64_overflow`）。
   - `encode_client_packet()` 按 `GeneratedProtocol.CLIENT_TAGS[tag]` 白名单校验字段名。
4. **资产加载与缓存重构（`asset_bundle_loader.gd`）**：
   - 实现 `atlas_entries` + `atlas_pages` 的 `AtlasTexture` 区域切片与 `_sprite_cache`；使用 `FileAccess.get_file_as_bytes` + `Image.load_png_from_buffer` 消除编辑器导入警告。
   - 新增 `get_ground_texture(biome_id)`、`schema_version` 强校验与重载清缓存、`resolve_object()` 环路防护（`max_depth=8` + `visited`）以及 `tags`/标量覆盖同步。
5. **主控与断线重连闭环（`main.gd`、`hud_panel.gd`、`project.godot`）**：
   - 登录透传 `asset_loader.data_version`；接入 `death_received`；断线时调用 `world_view.clear_world()` 与 `hud.show_login_panel(reason)`；每 15s 发送 `send_ping()` 保活。

---

## 三、交付清单与实测文件行数

| 模块 | 文件 | 行数 | 说明 |
| --- | --- | --- | --- |
| 工程配置 | [project.godot](file:///home/antigravity/student570/onelife-next/client/project.godot) | 31 | Compatibility 渲染器、1280x720、Linear 过滤、严格静态类型 |
| 协议生成 | [generated_protocol.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/generated_protocol.gd) | 34 | 由 `onelife_schema.codegen` 生成的 `GeneratedProtocol` |
| 纯 GDScript 编解码 | [msgpack.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/msgpack.gd) | 403 | 零依赖 MessagePack（含 OOM 长度边界与 `uint64_overflow` 防护） |
| 标签协议校验 | [protocol_codec.gd](file:///home/antigravity/student570/onelife-next/client/scripts/protocol/protocol_codec.gd) | 93 | Map-based Tagged Struct（含客户端字段白名单校验） |
| 运行时资产加载 | [asset_bundle_loader.gd](file:///home/antigravity/student570/onelife-next/client/scripts/assets/asset_bundle_loader.gd) | 261 | `AtlasTexture` 切片、`get_ground_texture`、`schema_version` 校验、环路防护 |
| WebSocket 客户端 | [ws_client.gd](file:///home/antigravity/student570/onelife-next/client/scripts/net/ws_client.gd) | 168 | 原生 `WebSocketPeer`、64 KiB 上限、全状态排空、`_welcomed`/`_closing` 门控 |
| 世界渲染 | [world_view.gd](file:///home/antigravity/student570/onelife-next/client/scripts/world/world_view.gd) | 198 | `-Y` 坐标互逆、`z_index` 分层、手持镜像、`clear_world()` |
| 极简 HUD | [hud_panel.gd](file:///home/antigravity/student570/onelife-next/client/scripts/ui/hud_panel.gd) | 99 | `003.md` 深胡桃木底色 + 暖琥珀金强调色、断线重回登录面板 |
| 主场景控制 | [main.gd](file:///home/antigravity/student570/onelife-next/client/scripts/main.gd) / [main.tscn](file:///home/antigravity/student570/onelife-next/client/scenes/main.tscn) | 110 / 6 | `data_version` 登录、`death_received`、断线清场、15s `send_ping()` |
| 无头测试脚本 | [test_msgpack_and_protocol.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_msgpack_and_protocol.gd) / [test_asset_loader.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_asset_loader.gd) / [test_scene_smoke.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_scene_smoke.gd) / [test_ws_e2e_client.gd](file:///home/antigravity/student570/onelife-next/client/tests/test_ws_e2e_client.gd) | 118 / 84 / 51 / 105 | 双向校验 + 恶意负载、资产图集/地面/环路、`main.tscn` 烟雾、WS 正常/拒登排空 |
| Python 跨语言 E2E | [test_godot_phase3a_e2e.py](file:///home/antigravity/student570/onelife-next/tests/golden/test_godot_phase3a_e2e.py) | 434 | 无 `os.environ` 污染、`Path.home() / ".local/bin/godot"`、4 项无头闭环校验 |

---

## 四、跨语言双向校验、场景烟雾与实机联机实测结果

1. **MessagePack 双向无损互通 + 恶意负载拦截（`test_godot_msgpack_bidirectional_roundtrip`）**：
   - 验证全部 21 组黄金二进制夹具（`len(fixtures) >= 21` 断言），并验证恶意 `array32(0x7FFFFFFF)` / `map32(0x7FFFFFFF)` 边界拦截、合法 `0xCF` 解码与 `uint64` MSB 溢出拦截、以及未知客户端字段拦截（`MSGPACK_PROTOCOL_OK`）。
2. **运行时资产加载与图集切片（`test_godot_asset_bundle_loader`）**：
   - 验证 `AtlasTexture` 区域裁剪（`1, 2, 3, 4`）、`get_ground_texture(0)` 地表纹理读取、`schema_version != 1` 拒绝加载、`ClientDummyOverride` 继承环路防护与 `hidden_layer_indices` 过滤（`ASSET_LOADER_OK`）。
3. **主场景实例化与坐标烟雾校验（`test_godot_main_scene_smoke`）**：
   - 无头实例化 `res://scenes/main.tscn`，验证 `world_view` 初始化、`screen_to_tile` 与 `-Y` 渲染坐标 `(3, 5)` 往返一致及 `clear_world()` 状态归零（`MAIN_SCENE_SMOKE_OK`）。
4. **真实服务端 WebSocket 端到端与拒登排空（`test_godot_ws_e2e_live_server`）**：
   - 本地拉起真实 `onelife_server.cli`（含 `proc.poll()` fail-fast 健康检查），验证完整 `AuthLogin -> WelcomeSnapshot -> PlayerMove -> pickup -> drop` 闭环（`GODOT_WS_E2E_OK`）以及 `data_version=9999` 拒登时先收到 `AuthResult(ok=false)` 再断连（`GODOT_WS_AUTH_FAIL_DRAIN_OK`）。

---

## 五、全量门控实测结果

- `uv run ruff check .`：`All checks passed!`（0 errors）
- `uv run ruff format --check .`：`108 files already formatted`
- `uv run basedpyright`：`0 errors, 0 warnings, 0 notes`
- `uv run pytest -q`：**`303 passed in 51.62s`**（0 failed, 0 skipped）
- `uv run python scripts/check_loc.py`：核心生产源码零 `>500` 行告警
- `git -C ../OneLife status -s` / `OneLifeData7` / `minorGems`：全部为空

---

## 六、Phase 3B 拆分计划（冻结待放行）

1. **Phase 3B-1 静态多层视觉与地表平铺**：
   - **静态多图层物体组合渲染**：按 `layers` 全量绘制物体全部子图层，落实 `hidden_layer_indices` 过滤、`h_flip` 水平翻转、相对偏移与 RGB 颜色调制。
   - **地表生物群系 `ground_textures` 纹理平铺**：在 `_tile_layer` 按地砖 `biome_id` 调用 `get_ground_texture(biome_id)` 铺设真实地表纹理。
2. **Phase 3B-2 骨骼与分层动画及衣物/音频系统**：
   - 对接 `client_animations.msgpack` 与 `CompactAnimationDef`（23 元浮点轨道），实现行走/手持/工作分层动画驱动。
   - 按 `CLOTHING_SLOT_ORDER` 叠加 6 槽衣物图层与偏移，接入 `sounds` 音效播放。
3. **Phase 3B-3 完整 `002.md` / `003.md` UI 面板**：
   - 社交快捷面板（`R` 键，含 4 类关系徽章与邀约横幅）、灵魂觉醒/家族谱系提示与管理命令回显弹窗。
