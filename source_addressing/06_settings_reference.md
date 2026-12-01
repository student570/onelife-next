# 06 设置系统与全部设置键

本文覆盖 `minorGems/util/SettingsManager` 的存储格式、API，以及 OneLife 客户端与 minorGems 运行时读取的**全部设置键**。内容目录 `contentSettings/` 的 45 个文件见 `07`。

---

## 1. 存储模型：一键一文件

`SettingsManager` 不是单一 `config.ini`，而是：

```
<settingsDir>/<name>.ini      ← 原始值
<settingsDir>/<name>.hash     ← 可选 SHA-1 校验
```

实现：`SettingsManager.cpp:609-640`。

```cpp
char *SettingsManager::getSettingsFileName( const char *inSettingName ) {
    return getSettingsFileName( inSettingName, "ini" );
}
// 目录 + "/" + name + "." + ext
```

### 1.1 三个目录

`OneLife/gameSource/settingsToggle.cpp:9-47`：

| 目录 | 常量 | 用途 |
|---|---|---|
| `settings` | `mainSettingsDir` | 普通用户设置（默认） |
| `contentSettings` | `contentSettingsDir` | 数据驱动内容参数（来自 OneLifeData7） |
| `serverSettings` | `serverSettingsDir` | 仅当该目录存在时，服务器/本地测试使用 |

切换 API：

```cpp
void useContentSettings();   // SettingsManager::setDirectoryName("contentSettings")
void useMainSettings();      // 若 serverSettings 存在则用它，否则 "settings"
void setUseServerSettings(); // 启动时探测 serverSettings 是否存在
```

> 代码中常见模式：`useContentSettings(); 读取; useMainSettings();`。读取完必须切回，否则后续设置写到错误目录。

### 1.2 解析规则

- `getSettingContents(name)`：返回**整个文件内容**，不做分词（`SettingsManager.cpp:217-280`）。适合多行文本（评测正文、单词表）。
- `getSetting(name)`：用 `tokenizeString` 按空白分词（`SettingsManager.cpp:106-123`）。
- `getStringSetting(name)`：只返回**第一个 token**（`SettingsManager.cpp:292-315`）。因此字符串值不能含空格；含空格的内容请用 `getSettingContents`。
- `getIntSetting` / `getFloatSetting` / `getDoubleSetting`：取第一个 token 后 `sscanf`；失败则返回默认值。
- `getIntSettingMulti` / `getFloatSettingMulti` / `getDoubleSettingMulti`：返回所有可解析 token 的数组。
- `setSetting(name, value)`：原样写入（`%s`），不自动加换行；`setSetting(name, SimpleVector<char*>)` 用 `\n` 连接（`SettingsManager.cpp:482-540`）。

### 1.3 哈希校验

- `setHashingOn(char)` / `getHashSalt()`（`SettingsManager.h:113-133`）。
- 写入时：`SHA1(value + salt)` 存入 `<name>.hash`（`SettingsManager.cpp:501-525`）。
- 读取时：若开启哈希且 `.hash` 缺失或不匹配，返回 `NULL`（视为未设置），并打印 `Hash missing for setting ...`（`SettingsManager.cpp:230-280`）。
- **默认关闭**：`SettingsManager.cpp:69` 为 `mHashingOn = false`，全仓库没有任何 `SettingsManager::setHashingOn(...)` 调用。因此 `settings/*.ini` 默认可以直接手改，`.hash` 不参与校验。
- 盐有两套：`SettingsManager` 静态默认 `"default_salt"`（`SettingsManager.cpp:646`）；OneLife/editor/thermalSim 在 `game.cpp:393` 定义 `#define SETTINGS_HASH_SALT "another_loss"`，由 `getHashSalt()`（`game.cpp:442-445`）返回并传给 `ScreenGL`（`gameSDL.cpp:2222`），用于**录像/回放的完整性校验**，与设置文件哈希是两条路径。
- 若未来打开 `setHashingOn(true)`：手改 `.ini` 而不更新 `.hash` 会被静默忽略；调试时需关闭哈希或同步删除 `.hash`。

### 1.4 API 速查

`SettingsManager.h` 公共静态方法：

```cpp
setDirectoryName(name) / getDirectoryName()
setHashSalt(salt) / getHashSalt()
setHashingOn(bool)

getSetting(name) -> SimpleVector<char*>*
getIntSettingMulti / getFloatSettingMulti / getDoubleSettingMulti
getStringSetting(name[, default])
getSettingContents(name[, default])
getFloatSetting(name, default) / getFloatSetting(name, char *found)
getDoubleSetting(name, default)
getIntSetting(name, default)
getTimeSetting(name, default)

setSetting(name, string)
setSetting(name, int) / setSetting(name, char)
setDoubleSetting(name, double)
setSetting(name, float) / setSetting(name, SimpleVector<char*>*)
getSettingsFile(name, mode)
```

---

## 2. 显示与窗口

| 键 | 类型 | 默认 | 读取位置 | 说明 |
|---|---|---|---|---|
| `fullscreen` | int | `1` | `SettingsPage.cpp:186`、`game.cpp`、minorGems | 全屏开关；改动需重启 |
| `borderless` | int | `0` | 同上 | 无边框窗口；仅全屏时可切换 |
| `countingOnVsync` | int | `-1` | `SettingsPage.cpp`、`game.cpp` | `-1` 未测；0 否；1 是 |
| `targetFrameRate` | int | `-1` | `SettingsPage.cpp`、minorGems | `-1` 自动；正整数为上限 |
| `targetFramesPerSecond` | int | 测量值 | `game.cpp` 写入 | 平台实际目标 FPS |
| `halfFrameRate` | int | 计算值 | `game.cpp` 写入 | 半帧率模式 |
| `skipFPSMeasure` | int | `0` | `ExistingAccountPage.cpp` | 跳过启动 FPS 测量 |
| `manualScreenResolution` | int | `0` | minorGems | 手动分辨率 |
| `screenWidth` / `screenHeight` | int | 桌面值 | minorGems | 手动分辨率尺寸 |
| `useLargestWindow` | int | `0` | minorGems | 窗口模式最大化 |
| `borderlessHeightAdjust` | int | `0` | minorGems | 无边框高度补偿 |
| `hideGameUI` | int | `0` | `LivingLifePage.cpp:3094` | 隐藏 HUD（截图/录制用） |

---

## 3. 音频

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `musicLoudness` | float | `1.0` | 音乐音量 0–1；设置页滑杆 |
| `soundEffectsLoudness` | float | `1.0` | 音效音量 0–1；设置页滑杆 |
| `musicOff` | int | `0` | 静音音乐（启动读取，`game.cpp:626-630`） |
| `soundEffectsOff` | int | `0` | 静音音效 |
| `soundSampleRate` | int | 平台值 | minorGems 输出采样率 |
| `soundBufferSize` | int | 平台值 | 音频缓冲 |
| `recordAudio` | int | `0` | minorGems 录制音频 |
| `recordAudioLengthInSeconds` | int | 平台值 | 录制长度 |
| `blendOutputFrameFraction` / `blendOutputFramePairs` | int | 平台值 | 录制帧混合 |
| `outputAllFrames` | int | `0` | 录制输出所有帧 |

---

## 4. 光标与鼠标

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `cursorMode` | int | `0` | 0 系统光标 / 1 绘制光标 / 2 两者 |
| `emulatedCursorScale` | double | `1.0` | 绘制光标缩放 1–10 |
| `mouseSpeed` | float | `1.0` | 鼠标灵敏度（`game.cpp:658-665`） |
| `forceBigPointer` | int | `0` | minorGems 强制大指针 |
| `showMouseOverHighlights` | int | `1` | HUD 悬停高亮 |
| `eKeyForRightClick` | int | `0` | `E` 模拟右键 |
| `enableSpeedControlKeys` | int | `0` | minorGems 播放速度快捷键 |
| `upLeftDownRightKeys` | string | `"wasd"` | 4 字符；**仅编辑器使用**，游戏内移动为鼠标寻路 |

`cursorMode` 在 `SettingsPage` 中显示为 `system/drawn/both` 三项，`cursorMode>0` 才显示缩放滑杆（`SettingsPage.cpp:577-600`）。

---

## 5. 服务器与网络

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `useCustomServer` | int | `0` | 使用自定义服务器 |
| `customServerAddress` | string | `"localhost"` | 自定义地址（不能含空格） |
| `customServerPort` | int | `8005` | 自定义端口 |
| `serverAddress` | string | 无 | 官方/当前服务器地址（运行期写入） |
| `serverPort` | int | `5077` | 服务器端口 |
| `serverPassword` | string | 无 | 服务器密码 |
| `reflectorURL` | string | 编译期 localhost | 反射器/服务器发现 |
| `ahapReflectorURL` | string | 无 | AHAP 反射器 |
| `reviewServerURL` | string | `""` | 评测/投票服务 |
| `ahapReviewServerURL` | string | `""` | AHAP 评测服务 |
| `lineageServerURL` | string | `""` | 家谱服务 |
| `ahapLineageServerURL` | string | `""` | AHAP 家谱 |
| `techTreeURL` | string | `""` | 科技树 |
| `ahapTechTreeURL` | string | `""` | AHAP 科技树 |
| `fitnessServerURL` | string | `""` | 基因适应度/排行榜 |
| `photoServerURL` | string | `""` | 照片服务 |
| `ahapPhotoServerURL` | string | `""` | AHAP 照片 |
| `ahapGateServerURL` | string | `""` | AHAP 报名入口 |
| `webRetrySeconds` | int | `10` | Web 请求重试间隔 |
| `useFitnessServer` | int | `0` | 启用适应度服务 |
| `useLifeTokenServer` | int | `1` | 启用生命 token 服务 |
| `useSteamUpdate` | int | `0` | 通过 Steam 更新 |
| `ahapSkipDataUpdate` | int | `0` | 跳过 AHAP 数据更新 |
| `webProxy` | string | 无 | minorGems HTTP 代理 |

`useCustomServer=1` 时 `game.cpp` 用 `customServerAddress/customServerPort` 覆盖 `serverAddress/serverPort`；设置页的复制/粘贴按钮直接操作这两个字段。

---

## 6. 账号、登录与社交

| 键 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `email` | string | 无 | 账号邮箱 |
| `accountKey` | string | 无 | 账号 key（ticket） |
| `loginSuccess` | int | `0` | 曾成功登录；控制好友按钮显隐 |
| `autoLogIn` | int | `0` | 自动登录 |
| `twinCode` | string | 无 | 双人码 |
| `githubUsername` | string | `""` | AHAP GitHub 名 |
| `paypalEmail` | string | `""` | AHAP 收款邮箱 |
| `contentLeaderVote` | string | `""` | AHAP 内容领袖投票 |
| `reviewName` | string | 无 | 评测署名（`getSettingContents`） |
| `reviewText` | string | 无 | 评测正文（`getSettingContents`） |
| `reviewPosted` | int | `0` | 是否已发布 |
| `reviewRecommend` | int | `1` | 是否推荐（1 是 / 0 否） |
| `noChat` | int | `0` | 关闭聊天 |
| `noChatPW` | string | 无 | 重新开启聊天的密码 |
| `spellCheckOn` | int | `1` | 评测拼写检查 |
| `wordBlacklist` | string | `""` | 聊天/命名本地屏蔽词（空格分隔） |

`email`/`accountKey` 通过 `SettingsManager::getStringSetting` 读取，因此不能含空格；账号 key 只允许 `23456789A-Z-`。

---

## 7. 玩法与 HUD

| 键 | 类型 | 默认 | 读取位置 | 说明 |
|---|---|---|---|---|
| `tutorialEnabled` | int | `0` | **contentSettings** | 是否启用教程 |
| `tutorialDone` | int | `0` | settings | 已完成教程编号；0 未完成 |
| `allowSavingSpeech` | int | `0` | settings | `S` 保存语音 |
| `vogModeOn` | int | `0` | settings | 允许 VOG 模式 |
| `emotDuration` | float | `10` | settings | 表情持续时间（秒） |
| `mapPullMode` | int | `0` | settings | 地图拉取模式 |
| `mapPullStartX/Y` | int | `-10` | settings | 拉取起点 |
| `mapPullEndX/Y` | int | `10` | settings | 拉取终点 |
| `recordGame` | int | `0` | settings | 录制游戏 |
| `reportWildBugToUser` | int | `1` | settings | 显示野 bug 提示 |
| `fullX` | int | `0` | **contentSettings** | 满 X 对象 ID |
| `compressExports` | int | `1` | settings | 编辑器导出压缩 |
| `editorImportPath` | string | 无 | settings | 编辑器导入路径 |
| `enableLiveTriggers` | int | `0` | settings | 启用 live triggers |
| `hideGameUI` | int | `0` | settings | 隐藏 HUD |

> `tutorialEnabled` 与 `fullX` 是“内容设置”，必须用 `useContentSettings()` 读取；`LivingLifePage.cpp:3037-3049` 读完立即 `useMainSettings()`。

---

## 8. minorGems 运行时/开发键

这些键由平台层/录制工具读取，普通玩家界面不暴露，但在调试构建中有效：

| 键 | 默认 | 用途 |
|---|---|---|
| `fullscreen` / `borderless` | 1 / 0 | 窗口模式 |
| `countingOnVsync` | -1 | 垂直同步测量 |
| `targetFrameRate` / `halfFrameRate` | -1 / 计算 | 帧率限制 |
| `manualScreenResolution` / `screenWidth` / `screenHeight` | 0 / 桌面 | 手动分辨率 |
| `useLargestWindow` / `borderlessHeightAdjust` | 0 | 窗口布局 |
| `cursorMode` / `emulatedCursorScale` | 0 / 1 | 光标 |
| `mouseSpeed` | 1 | 鼠标 |
| `forceBigPointer` | 0 | 指针 |
| `enableSpeedControlKeys` | 0 | 播放速度 |
| `keepPastRecordings` | 0 | 保留旧录制 |
| `pauseOnMinimize` | 1 | 最小化暂停 |
| `hardToQuitMode` | 0 | 街机模式（隐藏退出） |
| `hidePlaybackDisplay` | 0 | 回放不显示 UI |
| `blendOutputFrameFraction` / `blendOutputFramePairs` | 平台值 | 录制混合 |
| `outputAllFrames` | 0 | 录制所有帧 |
| `recordAudio` / `recordAudioLengthInSeconds` | 0 / 平台值 | 录音 |
| `soundBufferSize` / `soundSampleRate` | 平台值 | 音频 |
| `webProxy` | 无 | HTTP 代理 |

---

## 9. 读取方式与默认值陷阱

1. **字符串不能带空格**：`getStringSetting` 只取第一个 token。URL 一般无空格，安全；`reviewText` 必须用 `getSettingContents`。
2. **`-1` 是常见哨兵**：`targetFrameRate=-1`（自动）、`countingOnVsync=-1`（未测）。
3. **`0` 与“未设置”不同**：`tutorialDone=0` 表示未完成；`loginSuccess=0` 表示没成功过。
4. **哈希默认关闭**：`mHashingOn=false`，手改 `.ini` 直接生效；只有未来显式 `setHashingOn(true)` 后才需同步删 `.hash`。`SETTINGS_HASH_SALT="another_loss"` 只用于录像校验，不影响设置文件。
5. **目录切换必须成对**：`useContentSettings()` 后务必 `useMainSettings()`，否则后续写入落到 contentSettings。
6. **布尔值统一用 int 0/1**，没有 true/false 字符串。

---

## 10. 最小复刻清单

- [ ] 设定文件读写：`settings/<key>.ini`，首 token 解析
- [ ] 内容设置目录切换
- [ ] `-1` 哨兵处理
- [ ] 设置页 11 个键的读写与重启提示
- [ ] 光标三模式 + 1–10 缩放
- [ ] 自定义服务器覆盖逻辑
- [ ] 教程开关/完成度
- [ ] 聊天屏蔽与密码
- [ ] 评测草稿持久化（多行）
- [ ] 音频/音乐分离音量
