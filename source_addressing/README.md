# OneLife 原版 UI 布局与设置全景文档

本文档集对 `../OneLife`、`../OneLifeData7`、`../minorGems` 三个官方旧仓库中的**全部界面布局、控件几何、输入绑定与设置项**做源码级梳理，供 `onelife-next` 的 Godot 客户端复刻、验收对照与资产编译使用。

- 只读来源：`../OneLife`、`../OneLifeData7`、`../minorGems`
- 文档位置：`onelife-next/source_addressing/`
- 基准版本：工作区当前快照（2026-12）
- 引用约定：`文件:行号`，行号以当前快照为准；`...` 表示省略的无关行。

---

## 1. 文档目录

| 文件 | 内容 | 主要源码 |
|---|---|---|
| [`01_global_screen_and_rendering.md`](01_global_screen_and_rendering.md) | 全局虚拟分辨率、坐标系、letterbox、字体、光标、暂停遮罩、翻译系统 | `gameSource/game.cpp`、`minorGems/game/*` |
| [`02_page_and_component_framework.md`](02_page_and_component_framework.md) | 页面/组件对象模型、事件传播、按钮族、文本框、文本域、滑杆、单选/复选、音效控件、消息绘制 | `gameSource/PageComponent.*`、`GamePage.*`、`Button*`、`TextField.*` 等 |
| [`03_client_pages.md`](03_client_pages.md) | 登录前后所有客户端页面的控件清单、坐标、绘制文案、页面跳转信号 | `gameSource/ExistingAccountPage.cpp`、`SettingsPage.cpp`、`TwinPage.cpp` 等 |
| [`04_ingame_hud.md`](04_ingame_hud.md) | 游戏内 HUD：饥饿、温度、Yum、提示纸、教程纸、照片、 craving、聊天纸、状态面板、FPS/网络调试、死亡/火箭覆盖层 | `gameSource/LivingLifePage.cpp/.h` |
| [`05_input_and_controls.md`](05_input_and_controls.md) | 键盘/鼠标绑定、移动键映射、聊天命令、语音（VOG）模式、双人/Steam 特殊键 | `gameSource/game.cpp`、`LivingLifePage.cpp` |
| [`06_settings_reference.md`](06_settings_reference.md) | `SettingsManager` 文件格式与全部设置键（客户端 + minorGems 运行时） | `minorGems/util/SettingsManager.*`、各页面 `get*Setting` 调用 |
| [`07_datacontent_settings.md`](07_datacontent_settings.md) | `OneLifeData7/contentSettings/` 45 个 `.ini` 的用途分类与读取点 | `OneLifeData7/contentSettings/*`、`settingsToggle.cpp` |
| [`08_editor_ui.md`](08_editor_ui.md) | 官方编辑器 7 个页面的导航布局与共享控件 | `gameSource/Editor*Page.cpp` |
| [`09_onelife_next_mapping.md`](09_onelife_next_mapping.md) | 到 `onelife-next`（Godot 4）的复刻映射建议与验收清单 | 本文档集 + `docs/` |

建议阅读顺序：`01 → 02 → 03 → 04 → 05 → 06 → 07`；做数据/工具时补 `08`；落地 Godot 时看 `09`。

---

## 2. 三个仓库的 UI 职责边界

```
OneLife/gameSource/           ← 所有实际游戏页面、HUD、控件实现、文案 key
OneLifeData7/contentSettings/ ← 数据驱动的玩法/内容设置（.ini）
minorGems/game/               ← 渲染底座：Font、drawUtils、game.h（视口/光标/窗口）
minorGems/ui/                 ← 旧式 GUIComponent / ActionListener 基类（仅少量仍在用）
minorGems/util/               ← SettingsManager、TranslationManager
```

关键结论：

1. **UI 框架不在 minorGems**。`minorGems/ui/` 下的 `Plot`、`ProgressBar`、`Mouse`、`Keyboard` 多为遗留物；真正使用的页面基类是 `OneLife/gameSource/PageComponent` 与 `GamePage`，控件是 `Button/TextButton/SpriteButton/CheckboxButton/TextField/TextArea/ValueSlider/RadioButtonSet`。
2. **逻辑分辨率固定 1280×720**。`game.cpp:202-203` 定义 `viewWidth=1280`、`viewHeight=720`；窗口比例高于 16:9 时通过 `viewWidth` 扩展 + `setLetterbox(visibleViewWidth, viewHeight)` 保证 1280 宽的安全区（`game.cpp:459-471`）。
3. **所有控件以“中心点”定位**。`PageComponent(double inX, double inY)`，子控件坐标相对父控件中心；绘制时临时平移视口中心（`PageComponent.cpp:58-78`）。
4. **事件“广播式”下发给所有可见子控件**，不做命中排序；每个控件的 `pointer*` 自行判断坐标（`PageComponent.cpp:120-195`）。这与 Godot 的 GUI 命中模型不同，移植时要显式重建层级/命中规则。
5. **设置分为两套目录**：用户设置 `settings/`，内容设置 `contentSettings/`，服务器设置 `serverSettings/`；由 `settingsToggle.cpp` 在启动/切服时切换（`SettingsManager::setDirectoryName`）。
6. **文案全部走翻译 key**。`translate()` 来自 `minorGems/game/game.h:544`，实现在平台层 `minorGems/game/platforms/SDL/gameSDL.cpp:4489`；翻译文件为 `OneLife/gameSource/languages/English.txt`，语言选择由 `language.txt` 指定（当前仅 `English`）。

---

## 3. 全量页面清单（客户端非编辑器）

| 页面类 | 文件 | 进入条件 / 作用 |
|---|---|---|
| `LoadingPage` | `LoadingPage.cpp` | 启动、更新后加载 |
| `ServerActionPage` | `ServerActionPage.cpp` | 通用“请求服务器并展示状态”的基类页面 |
| `FinalMessagePage` | `FinalMessagePage.cpp` | 致命错误/需手动重启 |
| `ExtendedMessagePage` | `ExtendedMessagePage.cpp` | 长文案提示（如服务器满、被踢） |
| `AutoUpdatePage` | `AutoUpdatePage.cpp` | 自动更新与重启 |
| `ExistingAccountPage` | `ExistingAccountPage.cpp` | 主菜单/登录页（邮箱 + key） |
| `SettingsPage` | `SettingsPage.cpp` | 图形/音频/服务器/光标设置 |
| `TwinPage` | `TwinPage.cpp` | 双人码（twin code）登录 |
| `RebirthChoicePage` | `RebirthChoicePage.cpp` | 死亡后选择重生方式 |
| `ServicesPage` | `ServicesPage.cpp` | 外部服务入口（PayPal 等） |
| `ReviewPage` | `ReviewPage.cpp` | 撰写评测 |
| `PollPage` | `PollPage.cpp` | 服务器下发的投票 |
| `GeneticHistoryPage` | `GeneticHistoryPage.cpp` | 基因/家谱历史 |
| `AHAPSettingsPage` | `AHAPSettingsPage.cpp` | AHAP（硬核模式）报名设置 |
| `AHAPResultPage` | `AHAPResultPage.cpp` | AHAP 结果/Steam key |
| `LivingLifePage` | `LivingLifePage.cpp` | 游戏内主页面（HUD、世界交互） |
| `TestPage` | `TestPage.cpp` | 开发测试页（默认注释掉，`game.cpp:794-795`） |

编辑器页面见 `08_editor_ui.md`。

---

## 4. 设置项总览（先看结论）

### 4.1 用户设置目录 `settings/`
由 `SettingsManager` 以“一键一文件”的 `.ini` 形式保存（见 `06_settings_reference.md`）。高频键：

- 显示：`fullscreen`、`borderless`、`countingOnVsync`、`targetFrameRate`、`skipFPSMeasure`
- 音频：`musicLoudness`、`soundEffectsLoudness`、`musicOff`、`soundEffectsOff`
- 光标：`cursorMode`（0 系统 / 1 绘制 / 2 两者）、`emulatedCursorScale`
- 网络：`useCustomServer`、`customServerAddress`、`customServerPort`、`reflectorURL`、`reviewServerURL`、`lineageServerURL`、`techTreeURL`、`fitnessServerURL`、`photoServerURL`
- 账号：`email`、`accountKey`、`loginSuccess`、`autoLogIn`
- 玩法：`tutorialEnabled`、`tutorialDone`、`allowSavingSpeech`、`vogModeOn`、`showMouseOverHighlights`、`eKeyForRightClick`、`noChat`、`mapPullMode`、`upLeftDownRightKeys`
- 评测：`reviewPosted`、`reviewRecommend`

### 4.2 内容设置目录 `contentSettings/`
`OneLifeData7/contentSettings/` 共 **45** 个 `.ini`，既有 UI 直接读取的开关（`tutorialEnabled.ini`、`forbiddenEmots.ini`），也有世界生成/生物参数（`biomeWeights.ini`、`babyBones.ini`）。完整分类见 `07_datacontent_settings.md`。

### 4.3 服务器设置目录 `serverSettings/`
仅在连接官方/自定义服务器时由 `useServerSettings()` 切换，保存服务器地址与密码等；本套文档只描述切换机制，不展开服务器端配置。

---

## 5. 坐标速查（高频）

虚拟画布 1280×720，原点在屏幕中心；`x∈[-640,640]`、`y∈[-360,360]`。屏幕边缘常用值：`±640`（左右）、`±360`（上下）、`±280/±300`（按钮行）。

| 元素 | 位置 | 来源 |
|---|---|---|
| 页面返回按钮（设置页） | `(-542,-280)` | `SettingsPage.cpp:26` |
| 登录页登录按钮 | `(400,0)` | `ExistingAccountPage.cpp:69` |
| 登录页退出按钮 | `(-400,-280)` | `ExistingAccountPage.cpp:78` |
| 通用状态文字 | `(0,-300)` | `GamePage.cpp:215/225` |
| 通用提示文字 | `(0,-300)`，可切到顶部 | `GamePage.cpp:239` |
| 等待图标 | `(0,310)` | `GamePage.cpp:257` |
| HUD 饥饿格起点 | `(-590,-334)`，每格 +30 | `LivingLifePage.cpp:10806-10808` |
| HUD 温度箭头 | `(546,-319)`，±0.5 热值映射 ±60 | `LivingLifePage.cpp:10852-10870` |
| HUD 信息面板 | `y = -242-32-16-6 = -296` | `LivingLifePage.cpp:10752-10754` |
| 聊天纸（隐藏位） | `(-282,-420)` | `LivingLifePage.cpp:3130-3131` |
| 提示纸（隐藏位） | `(900,-370)` | `LivingLifePage.cpp:3201-3202` |
| 教程纸（隐藏位） | `(-914/914,430)` | `LivingLifePage.cpp:3261-3270` |

---

## 6. 完整性核对表

- [x] 全局视口/坐标/letterbox/字体/光标/暂停
- [x] 页面组件模型与事件传播
- [x] 全部非编辑器页面控件坐标与信号
- [x] 游戏内 HUD 全部纸片/仪表/覆盖层
- [x] 键盘、鼠标、聊天命令、VOG
- [x] 用户设置键 + 默认值 + 存储格式
- [x] 45 个 contentSettings
- [x] 编辑器 UI 导航
- [x] Godot 复刻映射建议

未覆盖（明确排除）：服务器 Web 前端（`OneLife/photoServer`、`lineageServer` 等 PHP/HTML）、`thermalSim` 独立小工具、音频 DSP 参数细节。这些不属于“游戏客户端 UI 布局与设置”。
