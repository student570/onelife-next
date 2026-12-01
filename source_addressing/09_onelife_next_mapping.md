# 09 到 onelife-next（Godot 4）的复刻映射

本文把 `01`–`08` 的源码事实映射到当前 `onelife-next/client/`，并给出**差距清单与验收口径**。目标不是“照着像素重画”，而是保证行为、信息层级与坐标关系可核对。

- 旧端基准：`OneLife/gameSource`，逻辑分辨率 **1280×720**，原点屏幕中心。
- 新端基准：Godot 4，`viewport_width=1280`、`viewport_height=720`、`stretch/mode="canvas_items"`（`client/project.godot:27-29`）。
- 新端现有 UI 入口：`client/scripts/ui/hud_panel.gd`（全部 HUD 以代码构建，`main.tscn` 仅一个根场景）。

---

## 1. 坐标系换算

旧端 `(x, y)` 以中心为原点，`x∈[-640,640]`、`y∈[-360,360]`。Godot `Control` 以左上为原点，`y` 向下。换算：

```
gx = 640 + x
gy = 360 - y
```

| 旧端元素 | 旧坐标 | Godot 期望 | 当前实现 |
|---|---|---|---|
| 信息面板中心 | `(0,-296)` | `(640,656)` | 未按点复刻，改为四角 PanelContainer |
| 饥饿格起点 | `(-590,-334)` | `(50,694)` | 左下进度条 `offset(12,-96)-(340,-12)` |
| 温度箭头 | `(546,-319)` | `(1186,679)` | 右下文本 `offset(-340,-96)-(-12,-12)` |
| 诅咒标记 | `(621,-316)` | `(1261,676)` | 无 |
| 描述文本 | `(0,-313)` | `(640,673)` | 底部居中 `offset(-260,-62)-(260,-10)` |
| FPS | `(-600,300)` | `(40,60)` | 无 |
| Ping | `(300,300)` | `(940,60)` | 无 |
| 聊天纸隐藏 | `(-282,-420)` | `(358,780)` | `ChatPanel` 停靠左下，默认隐藏 |
| 房子纸 | `(-41/-30,-292)` | 底部居中偏左右 | 右下 `归巢` 文本 |
| 提示/教程/照片/craving 纸 | 见 `04` | 边缘滑入 | 无 |

> `canvas_items` 拉伸会在非 16:9 时整体缩放，旧端的“加宽视口/上下黑边”逻辑（`01` 第 2 节）不会自动等价。若要 1:1 复刻宽屏行为，需要 `content_scale_aspect = expand` 或自绘 letterbox。

---

## 2. 页面映射

| 旧端页面 | 作用 | 新端现状 | 差距 |
|---|---|---|---|
| `ExistingAccountPage` | 登录/注册/服务器 | `hud_panel.gd::_build_login_box`（400×220 居中，URL/ID/Key + 连接） | 无注册、无服务器列表、无好友 |
| `SettingsPage` | 11 项设置 | 无独立设置页 | **P0**：音量/全屏/光标/E 键/教程开关 |
| `TwinPage` | 双人等待 | 无 | P2 |
| `ReviewPage` | 评测 | 无 | P2 |
| `PollPage` | 投票 | 无 | P2 |
| `GeneticHistoryPage` | 家谱 | 无（HUD 仅 `lineage_eve_id`） | P1：可先做只读列表 |
| `AHAPSettingsPage` / `AHAPResultPage` | AHAP 赛事 | 无 | P3 |
| `ServicesPage` / `RebirthChoicePage` / `FinalMessagePage` | 服务/重生/终局 | `DeathModal` + 返回登录 | 部分 |
| `LoadingPage` / `AutoUpdatePage` / `ServerActionPage` | 加载/更新/公告 | 无 | P2 |
| `ExtendedMessagePage` | 通用大段消息 | `DeathModal` 仅死亡 | P1：通用 Modal |
| `LivingLifePage` | 游戏 + HUD | `hud_panel.gd` + `world_view.gd` | 见第 4 节 |

当前 `DeathModal` 字段：`character_name`、`age_years`、`death_reason`、`soul_id`、`lineage_eve_id`、`yum_bonus`、`active_bond_count`（`death_modal.gd:58-78`）。旧端死亡原因是 `"<age>####<reason>"`（`LivingLifePage.cpp:11842`），新端已拆成结构字段，属于合理改进，但**文案要保留年龄与原因两段**。

---

## 3. 控件映射

| 旧端 | 新端 | 说明 |
|---|---|---|
| `Button`/`TextButton` | `Button` + `UiThemeScript.make_button` | 旧端黑底白字、bracket 16、内容 `(0,-2)`；新端 `COLOR_WALNUT` 面板 + `COLOR_CREAM` 文字，属于主题化改写 |
| `CheckboxButton` / `SpriteToggleButton` | `CheckButton`/`Button.toggle_mode` | 旧端有 `\` 勾选符号；新端用 Godot 原生 |
| `TextField` | `LineEdit` | 旧端支持 `forceCaps`、字符白名单；新端聊天自动大写需手写 |
| `TextArea` | `TextEdit` | 评测/AHAP 多行 |
| `ValueSlider` | `HSlider` + `Label` | 旧端显示 `name: value`，拖动实时回调 |
| `RadioButtonSet` | `CheckBox` + `ButtonGroup` | 旧端为方块 + 文字 |
| `SoundWidget` | 自绘 `HBoxContainer`（播放/文件名） | 编辑器用 |
| `Picker` | `OptionButton`/`ItemList` | VOG 对象选择 |
| `message()` / `drawMessage` | `AcceptDialog`/自绘 `Panel` | 旧端居中 + 白框，见 `01` 第 7 节 |

新端主题常量（`ui_theme.gd:5-11`）：

```gdscript
COLOR_WALNUT      = Color(0.137, 0.102, 0.078, 0.92)
COLOR_WALNUT_SOFT = Color(0.137, 0.102, 0.078, 0.78)
COLOR_AMBER       = Color(0.851, 0.608, 0.220, 1.0)
COLOR_CREAM       = Color(0.945, 0.902, 0.824, 1.0)
COLOR_GOLD        = Color(1.0, 0.843, 0.350, 1.0)
COLOR_CRIMSON     = Color(0.920, 0.320, 0.280, 1.0)
COLOR_MINT        = Color(0.520, 0.860, 0.560, 1.0)
```

> 旧端 HUD 是“纸片 + 手写体”拟物风格；新端是深色面板 + 无衬线。若目标是**视觉复刻**，需要引入 `notePaper/hintSheet/fullSlip` 等贴图并改用手写体；若目标是**信息等价**，当前面板可接受，但必须补齐缺失字段。

---

## 4. HUD 字段对照

`hud_panel.gd` 已实现：

| 区域 | 字段 | 旧端对应 |
|---|---|---|
| 左上 | `_status_label`（连接状态） | 无（旧端用页面切换表达） |
| 左上 | `_lineage_label`（谱系） | `/family` 标签、家谱页 |
| 左上 | `_held_lbl` / `_equip_lbl` | 手持物、衣物槽 |
| 右上 | 静音 / 社交 `[R]` / 配方 `[T]` / 管理 `[F1]` | 旧端无此按钮，属新端扩展 |
| 右上 | `_vog_banner` | VOG 模式提示 |
| 左下 | `_food_bar`（max 20） | 饥饿格（20 帧贴图） |
| 左下 | `_yum_bar` + `_food_lbl` `饱食: n/20 | +n` | 饥饿 + Yum 纸片 |
| 左下 | `_craving_lbl` | Craving 纸 |
| 中下 | `_tooltip_lbl` | 描述/工具提示 `(0,-313)` |
| 中下 | `_last_ate_lbl` | 最后进食 `(0,-347)` |
| 右下 | `_temp_lbl` `体温: 适温 (0.50)` | 温度箭头 + 悬停详情 |
| 右下 | `_home_lbl` | 房子纸 + 8 方向箭头 |
| 浮动 | `chat_panel` | 聊天纸 |

缺失（按 `04` 清单）：

- [ ] 饥饿 **20 格**离散显示与扩容半透明格（现为连续进度条）
- [ ] 最大饥饿填充线 + 虚线
- [ ] Full / Hungry / Starving 三态纸片与摆动、`hunger.aiff`
- [ ] Yum 1–4 倍率纸片
- [ ] 温度 6 帧箭头与热区 `(480,607)` 悬停详情
- [ ] 诅咒 `C+` / `X` / 多余点数
- [ ] 提示纸（Tab 翻页、Shift 反向、Cmd ×5、过滤）
- [ ] 教程纸（左右交替、180° 旋转、`tutorialDone`）
- [ ] 照片纸（10 秒自动收回）
- [ ] 房子 8 方向箭头与“太近/临时家”
- [ ] 对话气泡（250 宽、头部高度偏移、粉笔底）
- [ ] 屏幕外声源箭头
- [ ] FPS / 网络 / Ping 调试块
- [ ] 濒死血液叠加、火箭动画
- [ ] `hideGameUI` 隐藏 HUD

---

## 5. 输入映射与偏差

| 旧端 | 新端现状 | 结论 |
|---|---|---|
| 左键点地寻路 | `_handle_left_click` → `_build_click_path` | 已实现 |
| 右键使用/吃/穿 | `_handle_right_click` | 已实现 |
| Shift+右键击杀 | 未实现 | P1 |
| `E` 模拟右键 | `E` 被绑定为“拾取” | **冲突**：需按 `eKeyForRightClick` 分流 |
| `Space` 停摄像机 | 未实现 | P2 |
| `Tab` 提示翻页 | 未实现 | P1 |
| `Enter` 聊天 | 已实现 | 一致 |
| `/` 命令 | 未实现（无命令解析） | **P0**：`/fps /net /ping /die /fam /leader /follower /ally /unfollow /property /order /mother /blacklist /nochat /yeschat` |
| `↑` 聊天历史 | 未实现 | P1 |
| `V` VOG | 仅 `_vog_active` 状态与平移，无切换键 | P2 |
| WASD 移动 | **新端用 WASD 逐格移动**（`main.gd:251-269`） | 与旧端“鼠标寻路”不一致，需确认设计取舍 |
| `Q` 丢弃 / `F` 吃用 / `C` 交换 / `M` 骑乘 | 新端扩展 | 保留，但要在设置/帮助中说明 |

> `main.gd` 中 `KEY_E` 固定为 `pickup`（`:271-273`），与旧端 `eKeyForRightClick` 语义冲突。建议改为：`eKeyForRightClick=1` 时 `E` 作修饰键，否则保留快捷拾取。

---

## 6. 设置迁移

新端目前只有 `user://login_prefs.cfg`（URL/ID/Key），没有 `SettingsManager` 等价物。建议：

1. 新建 `client/scripts/settings.gd`（Autoload），用 `ConfigFile` 存 `user://settings.cfg`，键名与旧端**完全一致**（见 `06`），便于导入旧配置。
2. 首批键：`fullscreen`、`borderless`、`targetFrameRate`、`musicLoudness`、`soundEffectsLoudness`、`cursorMode`、`eKeyForRightClick`、`tutorialEnabled`、`tutorialDone`、`hideGameUI`、`noChat`。
3. 内容参数（`contentSettings`）走资产编译产物，不放进用户配置；`tutorialEnabled/fullX/emotion*` 从 `assets/` 读取（见 `07`）。
4. 保留 `-1` 哨兵语义（`targetFrameRate=-1` 自动、`countingOnVsync=-1` 未测）。

---

## 7. 资产与数据映射

| 旧端 | 新端 |
|---|---|
| `OneLifeData7/objects/` | `packages/asset-compiler` → `dist/assets/`，运行期 `AssetBundleLoader` |
| `contentSettings/*.ini` | 编译进资产元数据；45 个文件全部保留 |
| `sprites/` | PNG 图集，`LayeredObjectView` 组合 |
| 动画 | `AnimationBundleLoader` + `LayeredAnimator` |
| 音效 | `AudioManager`，Ogg/WAV |
| `settings/*.ini` | `user://settings.cfg`（建议） |
| 语言文件 `languages/*.txt` | 新端直接中文文案；若要 i18n，用 `TranslationServer` + `csv` |

---

## 8. 差距优先级

### P0（阻断“可玩且可核对”）

- 设置页 + 设置持久化（音量、全屏、E 键、教程）。
- 聊天命令解析与 `/die`、`/fps`、`/net`、`/ping`、`/disconnect`。
- HUD 关键字段：饥饿离散格/上限线、温度数值与热区、Yum、Craving、最后进食、房子距离。
- 死亡原因格式（年龄 + 原因）与 `youDied` 文案。
- 输入冲突：`E` 的双语义。

### P1（信息完整）

- 提示纸 + Tab 翻页 + 过滤。
- 教程纸与 `tutorialDone`。
- 对话气泡 + 玩家标签（`/fam`、`/leader`、`/follower`、`/ally`）。
- 聊天历史、`noChat`/密码、黑名单。
- Shift+右键击杀、`Space` 停摄像机。
- 通用 `ExtendedMessagePage` 等价 Modal。

### P2（体验还原）

- 照片纸、屏幕外声源、火箭、濒死血液。
- 房子 8 方向箭头、家谱页。
- VOG 完整键位与 Picker。
- 双人/评测/投票/服务页。

### P3（可选）

- AHAP 全套。
- 官方编辑器复刻（建议只做数据导入器，见 `08` 第 5 节）。
- 像素级纸片/手写体视觉复刻。

---

## 9. 验收清单

### 9.1 坐标与布局

- [ ] 1280×720 下，信息面板中心 `(640,656)`（旧 `(0,-296)`）误差 ≤ 2px
- [ ] 饥饿格起点 `(50,694)`、间距 30（若复刻离散格）
- [ ] 描述文本基线 `(640,673)`，最后进食 `(640,707)`
- [ ] 温度箭头 `x=1186±60`、`y=679`
- [ ] 诅咒标记 `(1261,676)`
- [ ] 聊天纸弹入 `y: 780→722`，行距 20
- [ ] 非 16:9 窗口无拉伸变形（或明确接受 `canvas_items` 缩放）

### 9.2 行为

- [ ] 左键寻路、右键使用、按住连续移动、松手补点
- [ ] `E` 按设置分流；Shift+右键击杀
- [ ] `Tab`/`Shift+Tab`/`Cmd+Tab` 提示翻页
- [ ] 15 条聊天命令 + 3 条带参数命令
- [ ] 聊天 `↑/↓` 历史、`/` 前缀、`noChat`
- [ ] VOG 进入/退出/平移/选择
- [ ] 死亡 → `youDied` + 年龄 + 原因；断线 → `connectionLost`

### 9.3 数据

- [ ] 45 个 `contentSettings` 全部可被服务器/客户端读取
- [ ] 表情词/对象行数不等时不崩溃
- [ ] 领导徽章 3×9 + `fullX`
- [ ] 教程开关与完成度持久化
- [ ] 旧 `settings/*.ini` 可一键导入（键名一致）

### 9.4 回归

- [ ] `client/tests/test_phase3b3_ui_panels.gd` 覆盖 HUD 字段
- [ ] `test_phase4c_client_ux.gd` 覆盖聊天/死亡/社交
- [ ] 新增 `test_ui_parity.gd`：按本文表格断言节点存在与坐标
- [ ] 截图对比：1280×720、1920×1080、21:9 三种窗口

---

## 10. 给实现者的最短路径

1. **先做设置 + 命令 + HUD 字段**（P0），保证信息不缺。
2. 再做**提示/教程/对话**（P1），保证新手可玩。
3. 最后做**纸片视觉与动画**（P2），保证“像原版”。
4. 每步都用 `04`/`05` 的 `file:line` 对照，避免凭记忆补数值。
5. 任何与旧端不一致的取舍（如 WASD 移动、深色面板）都应在 `docs/` 写一条 ADR，注明理由与验收口径。
