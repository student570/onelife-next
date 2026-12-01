# 05 输入、控制与聊天命令

涵盖全局按键、页面按键、游戏内鼠标语义、聊天/表情/管理命令与 VOG 模式。所有键值为 ASCII（`keyDown`）或 `MG_KEY_*`（`specialKeyDown`，定义在 `minorGems/graphics/openGL/KeyboardHandlerGL.h`）。

---

## 1. 全局层（`game.cpp`）

| 输入 | 行为 | 来源 |
|---|---|---|
| `=` | 保存截图（任意页面、暂停中也生效） | `game.cpp:2675-2679` |
| `Enter`（暂停时） | 解除暂停 | `game.cpp:2689-2696` |
| `m` / `M` | 打印 `mallinfo` 内存（仅 `USE_MALLINFO` 编译） | `game.cpp:2736-2744` |
| 暂停时其它键 | 全部吞掉 | `game.cpp:2698-2705` |
| 暂停时鼠标 | 不转发 | `game.cpp:2646-2665` |

平台把鼠标坐标以**世界坐标**上报（`setMouseReportingMode(true)`，`game.cpp:590`）。

---

## 2. 页面通用输入

- `PageComponent::base_pointerXxx`：先减父中心，再广播给所有可见/active 子控件，最后调用自身（`PageComponent.cpp:120-195`）。
- `base_keyDown` / `base_specialKeyDown`：同上（`:200-260`）。
- 焦点文本控件通过静态 `TextField::isAnyFocused()` 与 `TextField::sFocusTextField` 串行化（`TextField.cpp:1175-1205`）。

### 2.1 TextField

| 键 | 行为 |
|---|---|
| 可打印字符 | 若在允许集内则插入；`forceCaps` 自动大写 |
| Backspace / Delete | 删除；支持长按重复（`game.cpp` 的 `holdDeleteKeySteps` 与平台层） |
| ← / → | 移动光标，长按重复（`TextField.cpp:1132-1158`） |
| Enter | 若 `\r` 不允许则触发 `ActionListener`（提交/切换字段） |
| Tab | 由页面自行处理（多数页面不特殊处理） |

- 文本域 `TextArea` 额外支持 ↑/↓ 滚动、PageUp/PageDown、Home/End（`TextArea.cpp:1306`、`:1424`）。
- 选择：Shift + 方向键（需 `setShiftArrowsCanSelect(true)`）。

---

## 3. 游戏内键盘（LivingLifePage）

### 3.1 `keyDown`（ASCII）

来源：`LivingLifePage.cpp:26796-27380`。

| 键 | 条件 | 行为 |
|---|---|---|
| `V` | 未聚焦聊天、已连接、`vogModeOn` | 切换 VOG 模式；进入时立即把摄像机跳到 `vogPos`，发送 `VOGS 0 0#`；退出发送 `VOGX` |
| `I` | VOG 模式 | 显示/隐藏对象选择器 `Picker` |
| `N` | VOG 模式、已连接 | 发送 `VOGP 0 0#`（上一个 VOG 对象） |
| `M` | VOG 模式、已连接 | 发送 `VOGN 0 0#`（下一个） |
| `S` | `allowSavingSpeech`、未聚焦 | 进入“保存语音”着色/掩码模式 |
| `X` / `x` | 等待双人时的“未开始加载”阶段 | 断开连接、发 `twinCancel` |
| `X` / `x` | 游戏中、未聚焦 | 置 `mXKeyDown`（动作键） |
| `E` / `e` | 未聚焦 | 置 `mEKeyDown`（模拟右键，需 `eKeyForRightClick`） |
| `Z` / `z` | Steam 版、未聚焦 | 置 `mZKeyDown`（Steam 动作） |
| `Space` | 未聚焦 | `shouldMoveCamera = false`（停止摄像机跟随） |
| `Tab` | 有提示对象 | 下一条提示；Shift 反向；Command 键 ×5 跳转（`:26988-27018`） |
| `X` / `x` | 无提示且非双人等待 | 置 `mXKeyDown`（`X` 动作，Steam 下 `Z` 也置位） |
| `/` | 未聚焦 | 打开聊天并预填 `/`（命令/过滤），同时清空 E/Z/X 键状态（`:27020-27032`） |
| `Enter` | 无文本焦点 | 打开聊天输入（清空 E/Z/X） |
| `Enter` | 聊天聚焦 | 发送消息；以 `/` 开头则解析为命令（`:27034-27100`） |
| `%` | 显示 bug 提示时 | 关闭 bug 提示（`:26806-26810`） |

`Tab` 细节：`skip = 1`；非 Steam 且 Shift → `-1`；Steam 且 `mZKeyDown` → `-1`；Command 且 `num > 5` → `skip *= 5`；之后对 `mNextHintIndex` 做 `[0,num)` 环绕（`:26988-27018`）。

补充：

- 所有 `keyDown` 先调用 `registerTriggerKeyCommand(inASCII, this)`，用于 live triggers（`LivingLifePage.cpp:26798`）。
- `keyDown` 在 `mServerSocket == -1`（已死/已断）时直接返回（`:26800-26804`）；`showBugMessage` 时只接受 `%`。
- `case` 中还有一批被 `/* */` 注释掉的调试键（`+`/`_`/`-`/`~` 改年龄、`b/B` 边框、`a/m/n` 混合参数），不属于正式输入。
- 移动**不是**键盘 WASD；角色通过鼠标点击寻路移动。`game.cpp:255-258` 的 `upKey/leftKey/downKey/rightKey` 与 `upLeftDownRightKeys` 设置只在 `editor.cpp:159-162`、`thermalSim.cpp:93-96` 中被消费，`LivingLifePage` 全仓库无引用。
- `game.cpp:1507-1521`：`upLeftDownRightKeys` 为 4 字符字符串，先转小写；长度必须为 4 且不等于 `"wasd"` 才覆盖默认值（`"wasd"` 表示默认）。`editor.cpp:1031-1045` 复用同一逻辑。

### 3.2 `specialKeyDown`（MG_KEY_*）

来源：`LivingLifePage.cpp:27539-27690`。开头同样在 `showBugMessage` 或 `mServerSocket == -1` 时直接返回。

| 键 | 条件 | 行为 |
|---|---|---|
| ↑/↓/←/→ | VOG 模式且无文本焦点 | 移动 VOG 摄像机；`jump` 默认 1，Command ×2，Shift ×5（可叠乘 10）；发送 `VOGM <x> <y>#`（`:27548-27585`） |
| ↑ | 聊天未聚焦 | 打开聊天并填入最后一条发送内容（`mSentChatPhrases` 末尾），无历史则清空（`:27588-27606`） |
| ↑/↓ | 聊天聚焦 | 在发送历史中前后浏览（`:27608-27688`） |

> VOG 的坐标经过 `sendX/sendY` 加上 `mMapGlobalOffset`（`:11806-11820`），因此远距离 VOG 位置与服务端世界坐标一致。

### 3.3 `keyUp`

清除 `mEKeyDown`、`mZKeyDown`、`mXKeyDown`；`Space` 释放恢复 `shouldMoveCamera = true`（`LivingLifePage.cpp:27704-27735`）。

---

## 4. 鼠标语义

`pointerDown`（`LivingLifePage.cpp:24896+`）：

```cpp
char modClick = false;
if( ( mEKeyDown && mEKeyEnabled ) || isLastMouseButtonRight() ) {
    modClick = true;
}
```

| 操作 | 语义 |
|---|---|
| 左键点地面/远处 | 寻路移动；按住可连续移动，松开时若仍在移动则对“下一格”再点一次（`pointerUp`，`:26590-26625`） |
| 左键点物体 | 拾取/使用/交互（由 `checkForPointerHit` 与转移表决定） |
| 右键 | `modClick`：对目标/自身执行“使用/动作”（吃、穿、用工具等） |
| `E` + 左键 | 当 `eKeyForRightClick=1` 时等价右键 |
| Shift + 右键 + 致命武器 | 进入击杀模式（`KILL`），若未命中则寻找最近的人（`:25040-25120`） |
| 点击婴儿 | 抱起/使用（`tryingToPickUpBaby` / `useOnBabyLater`） |
| 拖拽 | 仅更新鼠标位置，不移动摄像机（`:26579-26588`） |

其它：

- 被成年人抱着时点击 → 发送 `JUMP` 并播放扭动，不移动。
- 年龄 < `noMoveAge` → 发送 `JUMP`，不移动。
- `playerActionPending` 为真时忽略新点击，直到服务器确认上一动作（防连点）。
- 手持 `speedMult == 0` 且无地面转移的物体时忽略点击。
- 鼠标悬停高亮：`showMouseOverHighlights=1`（`LivingLifePage.cpp:3390-3392`）。

---

## 5. 聊天与命令

### 5.1 打开方式

- `Enter`：空输入框。
- `/`：输入框预填 `/`，可直接输入命令或表情词。
- `↑`：历史记录。

发送时：

1. 按空白分词再以单空格重组，去除首尾/全空格（`LivingLifePage.cpp:26940-26975`）。
2. 以 `/` 开头 → 本地命令解析，不发给服务器。
3. 其它 → 作为 `SAY` 发送。
4. 输入历史保存在 `mSentChatPhrases`。

### 5.2 命令表

来源：`LivingLifePage.cpp:27101-27380`；实际文本在 `languages/English.txt:540-566`。

| 命令（英文） | key | 作用 |
|---|---|---|
| `/DIE` | `dieCommand` | 仅当 `computeCurrentAge < 2` 时发 `DIE 0 0#`（`:27100-27109`） |
| `/FPS` | `fpsCommand` | 切换 `showFPS`，重置 30 帧统计批次（`:27111-27123`） |
| `/NETWORK` | `netCommand` | 切换 `showNet`，清零消息/字节计数（`:27125-27139`） |
| `/PING` | `pingCommand` | 置 `waitingForPong`、发 `PING`、`showPing=true`（`:27141-27152`） |
| `/DISCONNECT` | `disconnectCommand` | `forceDisconnect = true` |
| `/FAM` | `familyCommand` | 对同 `getTopLeader` 的基因家庭成员 `showPlayerLabel(..., familyLabel)`，`+FAMILY+` 3 秒 |
| `/LEADER` | `leaderCommand` | 显示 `+LEADER+` 标签并发 `LEAD 0 0#` |
| `/MOTHER` | `motherCommand` | 发 `MOTH 0 0#` |
| `/FOLLOWER` | `followerCommand` | 统计 `followingUs` 并发 `displayGlobalMessage`（0/1/N 三种文案） |
| `/ALLY` | `allyCommand` | 统计同顶级领导且互不流放的玩家，显示 `+ALLY+` + 计数消息 |
| `/UNFOLLOW` | `unfollowCommand` | 发 `UNFOL 0 0#` |
| `/PROPERTY` | `propertyCommand` | 发 `PROP 0 0#` |
| `/ORDER` | `orderCommand` | 发 `ORDR 0 0#`；随后普通发言若以 `orderPrefix`（`ORDER,`）开头，会给所有 follower 打 `+FOLLOWER+` |
| `/BLACKLIST <name>` | `blacklistCommand` | 取第一个空格后的整串调用 `addToBlacklist`（前缀匹配，允许带参数） |
| `/NOCHAT [pw]` | `noChatCommand` | 若原本 `noChat=0`，写 `noChat=1`，有空格则写 `noChatPW=<pw>`；随后把空格截断以隐藏密码 |
| `/YESCHAT <pw>` | `yesChatCommand` | 校验 `noChatPW`，匹配则清空 `noChatPW`、`noChat=0` |

> 命令比较是**前缀匹配**且默认要求长度完全相等（`commandTyped(..., inLengthMustMatch=true)`）；`/BLACKLIST`、`/NOCHAT`、`/YESCHAT` 显式传 `false` 允许带参数。
> 命令之前会先跑 `getEmotionIndex(typedText)`（`:27087-27099`），所以 `/happy` 这类表情优先于命令匹配。

### 5.3 表情

- `/` + 表情词：`getEmotionIndex(typedText)` 命中后发送 `EMOT 0 0 <index>#`。
- 匹配规则：转大写后**整句完全等于**触发词（`emotion.cpp:110-130` 的 `strstr(upperSpeech, trigger) == upperSpeech` 且长度相等）。
- 表情词表来自 `OneLifeData7/contentSettings/emotionWords.ini`（39 行，含 `/happy`、`*yellowFever` 等），对象映射来自 `emotionObjects.ini`（39 行 × 7 个整数）。
- 可用范围由服务器 `allowedEmotRange` 限制、禁用词在 `forbiddenEmots`（见 `07`）；客户端只负责发送索引。
- 表情默认持续 `emotDuration=10` 秒（`:3092`），服务端 `EMOT` 消息可带 TTL 覆盖。

### 5.4 数字词表（非快捷键）

`LivingLifePage.cpp:6272-6295` 定义了 `numberKeys[21]`（`zero`…`twenty`，`NUM_NUMBER_KEYS=21`）。它**不是**表情或命令快捷键，只用于把年龄/数量拼成英文单词（`getSmallNumberString`/`getNumberString`，`:6315-6445`），再由 `translate()` 本地化：

- 0–20：直接查 `numberKeys[n]`（`:6337`、`:6345`、`:6372`）。
- 21–99：十位用 `numberTenKeys[tens-2]`（`twenty`…`ninety`），个位再查 `numberKeys[ones]`。
- 100+：`numberKeys[hundreds] + " hundred"`，余数递归 `getSmallNumberString`，中间按需插 `and`。
- 调用点：`deathPhrase` 的年龄串（`:11312`）、HUD 年龄显示（`:6442`）。

复刻时这 21 个词是**本地化词条**，不是输入映射，别和 WASD/表情表混在一起。

### 5.5 聊天过滤/提示

- 输入 `/` 后若未命中任何命令或表情，剩余文本作为**提示过滤串**：`mHintFilterString = trimWhitespace(typedText+1)`，非空则设、空则清；同时 `mForceHintRefresh = true`、`mNextHintIndex = 0`（`:27410-27440`）。
- 过滤串进入 `getNumHints` 的排序/过滤逻辑（`:12074-12140`），切换过滤会清空所有提示书签。
- `noChat=1` 时本地不显示聊天纸（`mNotePaperPosTargetOffset` 直接回隐藏位），但仍可输入命令。
- 输入历史 `mSentChatPhrases` 只保存非命令的正常发言；带密码的 `/NOCHAT` 会把空格截断，避免密码进入历史（`:27354-27358`）。

---

## 6. VOG 模式（观察者/管理员）

- 由设置 `vogModeOn` 控制是否允许进入（`LivingLifePage.cpp:26830-26860`）。
- `V` 进入/退出；进入后：
  - 摄像机瞬移到 `vogPos`。
  - 方向键平移，发送 `VOGM`。
  - `I` 打开 `Picker` 选择对象，向服务器发 `VOGP/VOGN`。
  - 退出 `VOGX`。
- VOG 模式下 `pointerDown` 直接返回（`:24906-24908`）。

---

## 7. 触屏/无键盘场景

- 所有交互都可由鼠标完成：点击移动/使用，右键（或 E）动作。
- 聊天必须键盘；无键盘时可用外部输入法/系统键盘。
- 关闭聊天可用 `noChat` 设置或 `/NOCHAT`。

---

## 8. 复刻对照表（Godot）

| 旧输入 | Godot |
|---|---|
| `keyDown` ASCII | `_unhandled_input` + `InputEventKey`，用 `unicode` 判断 |
| `MG_KEY_*` | `KEY_UP/KEY_DOWN/KEY_LEFT/KEY_RIGHT` |
| 右键 | `MOUSE_BUTTON_RIGHT` |
| `E` 模拟右键 | 输入动作 `mod_click` |
| `=` 截图 | 全局快捷键 |
| Enter 暂停恢复 | `ui_accept` |
| 聊天 `/` | `LineEdit` 前缀命令解析 |
| FPS/网络/Ping | 调试 HUD，默认 `/` 命令开关 |

验收时必须覆盖：

- [ ] 左键移动/拾取、右键使用、Shift+右键击杀
- [ ] E 键等价右键开关
- [ ] 空格停摄像机
- [ ] Tab 提示翻页（Shift 反向、Command ×5）
- [ ] 聊天历史 ↑/↓
- [ ] 15 条命令与 3 条带参数命令
- [ ] VOG 全部按键
- [ ] 暂停时只响应 Enter，截图除外
