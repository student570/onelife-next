# 04 游戏内 HUD（LivingLifePage）

`LivingLifePage.cpp` 共约 28,000 行，是唯一同时负责“世界渲染 + 全部 HUD”的页面。本文按**屏幕层级与绘制顺序**拆解。

- 类声明：`LivingLifePage.h`
- 构造/HUD 偏移：`LivingLifePage.cpp:2970-3450`
- 主绘制：`LivingLifePage.cpp:6940-11900`
- 世界绘制常量：`CELL_D = 128`（`groundSprites.h:6`），地图 `64×64` 格（`LivingLifePage.cpp:69-70`）

---

## 1. 屏幕分区

```
┌──────────────────────────────────────────────────────────────┐  y=+360
│ 教程纸(左/右, y≈330)        全局消息(顶部居中)     教程纸(右) │
│                                                              │
│                        世 界 渲 影 区                        │
│                  （摄像机居中，64×64 格地图）                │
│                                                              │
│                     [FPS/网络调试 左上]                      │
│ 提示纸(右下滑入)                                             │
│ 房子纸(底部中)      描述/工具提示 (0,-313)                   │
│ 饥饿纸(左下)   [信息面板 y=-296]      温度箭头(右侧)          │
│ 聊天纸(左下滑入)  饥饿格(-590..)      诅咒标记(621,-316)      │
└──────────────────────────────────────────────────────────────┘  y=-360
      x=-640                                                  x=+640
```

---

## 2. 绘制顺序（从底到顶）

`LivingLifePage::draw`（`:6940`）依次：

1. 连接/等待/出生消息与黑幕（`:6972-7085`）。
2. 世界地图格子（`drawMapCell`，`:8256`、`:8305`）。
3. 长路径标记、鼠标悬停格子高亮（`:7822-8100`）。
4. 玩家/物体、持握物、动画、掉落物（`:8400-8920`）。
5. 提示箭头 `hintArrow.tga`，每个提示目标一支（`:8920-9010`）。
6. 角色对话气泡（`drawChalkBackgroundString`，`:9030-9090`）。
7. 屏幕外声源箭头（`drawOffScreenSounds`，`:9095`）。
8. 家方向箭头（`:9104`）、点击调试记录、`mapPullMode` 地图拉取（`:9199`）、`teaserVideo` 预告片模式（`:9269`）、`apocalypseInProgress` 天灾覆盖（`:9730`）、`takingPhoto` 拍照隐藏 HUD（`:9741`）。
9. `hideGameUI` 早退：`:9867` 处 `if( hideGuiPanel ) return;`，**其后所有 HUD 全部不画**。
10. 火箭动画（`:9873-9875`）。
11. FPS / 耗时图（`:9879`）、网络（`:10049`）、Ping（`:10142`）。
12. 房子纸 `homeSlip`（`:10186`）。
13. 提示纸 `hintSheet1-4`（`:10195-10320`）。
14. 教程纸（`:10328-10375`）。
15. 照片纸 `photoDisplay1-4`（`:10383-10405`）。
16. 饥饿纸 `full/hungry/starvingSlip`（`:10425-10490`）。
17. Yum 纸 `yumSlip1-4`（`:10492-10530`）。
18. Craving 纸（复用 hintSheet，`:10531-10560`）。
19. **聊天纸** `notePaper.tga`（最后画，盖住 craving，`:10565-10750`）。
20. 信息面板 `guiPanel.tga` + 血液 + 饥饿格 + 温度箭头 + 文字（`:10756-11020`）。
21. 悬停描述/工具提示（`:11025-11610`）。
22. `showBugMessage` 调试框（`:11598-11650`）。
23. VOG 模式重画一遍 `PageComponent::base_draw` 以显示 Picker（`:11652-11656`）。
24. 幽灵玩家：整屏反色（`:11656-11670`）。

> 注意：`PageComponent` 先画子控件再画自身；HUD 的层级由上述代码顺序手工控制，不依赖子控件顺序。

---

## 3. 信息面板与饥饿

### 3.1 面板

```cpp
// LivingLifePage.cpp:10756-10759
doublePair panelPos = lastScreenViewCenter;
panelPos.y -= 242 + 32 + 16 + 6;   // = -296
drawSprite( mGuiPanelSprite, panelPos );
```

- 面板贴图：`guiPanel.tga`（`LivingLifePage.cpp:2983`）。
- 玩家濒死且非生病时，在面板左下 `(-32,-32)` 叠加 `guiBlood.tga`，乘法混合（`:10758-10767`）。
- `hideGameUI=1` 时整个 HUD 在 `:9867` 提前 `return`，面板也不会画。

### 3.2 饥饿格

```cpp
// LivingLifePage.cpp:10813-10824
doublePair pos = { center.x - 590, center.y - 334 };
pos.x += i * 30;
drawSprite( mHungerBoxSprites[ i % 20 ], pos );
```

- 共 `NUM_HUNGER_BOX_SPRITES = 20` 个循环贴图（`LivingLifePage.h:28`）。
- 当前 `foodCapacity` 内：空格 → `hungerBoxes`；有食物 → `hungerBoxFills`；已扩容但未填 → `hungerBoxFillsErased`。
- `foodCapacity..maxFoodCapacity`：`hungerBoxesErased`（半透明上限提示）。
- 每格间距 **30**，起点 **(-590,-334)**。

### 3.3 饥饿纸片

| 纸片 | 贴图 | 隐藏位 | 显示位 |
|---|---|---|---|
| Full | `fullSlip.tga` | `(-558,-370)` | `(-558,-232)` |
| Hungry | `hungrySlip.tga` | `(-558,-370)` | `(-558,-280)` |
| Starving | `starvingSlip.tga` | `(-558,-390)` | `(-558,-280)` |

来源：`:3118-3184`。显示位 = 基础 `(-558,-250)` 加各自偏移（`:3161-3178`）：

```cpp
mHungerSlipShowOffsets[2].y += 20;  // -230
mHungerSlipHideOffsets[2].y -= 20;  // -390
mHungerSlipShowOffsets[2].y -= 50;  // -280
mHungerSlipShowOffsets[1].y -= 30;  // -280
mHungerSlipShowOffsets[0].y += 18;  // -232
```

动画（`:10425-10490`）：

- 偏移量 `mHungerSlipPosOffset[i].y - mHungerSlipHideOffsets[i].y` 作为振幅倍数，`0.5*(1-cos(t))*amp*dist` 形成谐波。
- `mHungerSlipWiggleAmp[1]=0.5`、`[2]=0.5`；速度 `[0]/[1]` 为 `0.05`，`[2]` 为 `0.075`（`:3177-3182`）。
- Starving（index 2）在谐波由升转降的峰顶播放 `hunger.aiff`，音量取 `getSoundEffectsLoudness()`，声像 0.5（`:10464-10480`）。
- 三张纸都会再叠加 `lrint( highestCravingYOffset / 1.75 )`，避免被 Craving 纸盖住（`:10488`）。

### 3.4 文本

| 文本 | 位置 | 字体 | 说明 |
|---|---|---|---|
| 描述/提示 | `(0,-313)` 居中对齐 | `pencilFont` | 悬停物体、温度计时；旧值以 `pencilErasedFont` 淡出（`:10914-10923`, `:11533-11551`） |
| Yum 加成 | `(-480,-313)` 左对齐 | `pencilFont` | `+N`，旧值同样淡出（`:10925-10947`） |
| 最后进食 | `(0,-347)` 左对齐 | `pencilFont` | 当前值 + 旧值残影（`:10949-11015`） |

> 注意：早期版本把 Yum/最后进食的 x 记在 `-480`/`0`；`最后进食` 是**左对齐**，所以文字从屏幕中心向右延伸，不是居中。

#### 最大饥饿填充线

`drawHungerMaxFillLine`（`:5968-6032`）在最后进食文字下方画：

- 条位置：`(-590-12, -334-10) + (30 * maxFill, 0)` = `(-602,-344) + 30*maxFill`。
- 条贴图：`hungerBars.tga` / `hungerBarsErased.tga`，`inMaxFill % NUM_HUNGER_DASHES` 取帧。
- 虚线：从 `atePos` 每 **15** 单位向左画 `hungerDashes`，每满 6 帧右移 3 补偿帧宽；最后在 `barPos.x + 6` 补一格连接条。
- 旧值只画一次虚线（`inSkipDashes`），当前值画条 + 虚线。

---

## 4. 温度与诅咒

```cpp
// LivingLifePage.cpp:10853-10858
doublePair pos = { center.x + 546, center.y - 319 };
pos.x += ( heat - 0.5 ) * 120;   // heat ∈ [0,1] → x ∈ [486,606]
pos.x = round( pos.x );          // 不允许亚像素
drawSprite( mTempArrowSprites[ mCurrentArrowI ], pos );
```

- 贴图：`tempArrows.tga` / `tempArrowsErased.tga`，各 `NUM_TEMP_ARROWS = 6` 帧。
- 旧箭头：热值变化时把上一帧压入 `mOldArrows`，每帧 `fade -= 0.01`，用 `1-fade` 作为灰度、加法混合绘制，x 同样按各自 `heat` 偏移（`:10860-10886`）。
- 悬停热区：`mouse.x ∈ (tipPos.x+480, tipPos.x+607)` 且 `mouse.y < tipPos.y+13`（`tipPos=(0,-313)`，即 `x∈(480,607)`、`y<-300`）；命中且 `foodDrainTime>0` 时显示 `foodTimeFormatString`，有室内加成再拼 `indoorBonusFormatString`（`:11025-11090`）。
- 诅咒标记：`C+` 画在 `(621,-316)`（`C` 与 `+` 同点叠加），`X` 再右移 6；`excessCursePoints>0` 时在 `y-22`、`x-3` 居中画数字（`:10787-10806`）。`curseTokenCount==0` 时用 `pencilErasedFont` 半透明。

---

## 5. 纸片系统（Hint / Tutorial / Photo / Craving）

四套纸片共用 `NUM_HINT_SHEETS = 4` 个循环槽位与 `hintSheet1-4.tga`。

### 5.1 提示纸（Hint）

- 隐藏位：`(900,-370)`（右侧屏外）。
- 显示：`y += 100` → `-270`；若有过滤串再 `+30` → `-240`（`:14140-14145`）。
- 水平位置通过 `mHintExtraOffset[i].x = -getLongestLine(message)` 把纸片从右侧拉回屏内（`:14180`）。
- 文本：黑色 `handwritingFont`，从纸片 `x-280, y+30` 左对齐；行距 `fontHeight/2 + 5`；`#` 分行，第二/三行前缀 `+` / `=`（`:10235-10300`）。
- 右下角页码 + `shiftHint` / `tabHint`；Steam 下 `shiftHintKey = "zHint"`（`:10195-10198`）。
- 手动微调：`mHintSheetXTweak[1] = -6`、`[2] = -4`（`:3217-3218`）。

### 5.2 教程纸（Tutorial）

- 隐藏位：偶数槽 `(-914, 430)`，奇数槽 `(914, 430)`（左右交替，`:3260-3272`）。
- 显示：`y -= 100` → `330`；文本最长行用于水平推入（`:13223-13231`）。
- 奇数槽纸片旋转 180°，文本起点 `x -= 289`；偶数槽 `x += 289`（`:10334-10358`）。
- 行距 `fontHeight/2 + 16`，`##` 分行。
- 触发：靠近地图中 `description` 含 `tutorial <n>` 的物体；`tutorialDone` 写入当前教程编号（`:14319-14440`）。
- 全局消息也复用教程纸：`displayGlobalMessage()` 显示 10 秒（`:13189-13230`, `:13562-13575`）。

### 5.3 照片纸（Photo）

- 贴图：`photoDisplay1-4.tga`（`:3410-3413`）。
- 隐藏位：`(430 - i*10, 560)`（右上，层层错开）。
- 显示：`y -= 400` → `160`（`:13615-13618`）。
- 照片内容乘法混合叠在纸片上（`:10395-10400`）。
- 显示 10 秒或切到下一张后自动收回（`:13596-13612`）。

### 5.4 Craving 纸

- 隐藏位：`(-932,-370)`（左侧屏外）。
- 显示：`y += 64` → `-306`；`mCravingExtraOffset.x = longestLine` 把纸片推入屏内（`:13277-13285`）。
- 文本：`craving: <FOOD> (+N)`，从纸片 `x+298, y+26` 左对齐（`:10540-10558`）。

---

## 6. 房子纸（Home Slips）

```cpp
// LivingLifePage.cpp:3134-3141
mHomeSlipHideOffset[0] = {-41, -360};
mHomeSlipHideOffset[1] = { 30, -360};
mHomeSlipShowDelta[0] = 68;
mHomeSlipShowDelta[1] = 68;
```

- 显示位 `y = -360 + 68 = -292`。
- 距离 > 1000 时再 `y += 20`；临时家、或“人物/地图提示曾画过且距离远”时再 `y += 20`（`:13895-13920`）。
- 贴图：`homeSlip.tga` / `homeSlip2.tga`（`:2990-2991`）。
- 箭头：`homeArrows.tga` / `homeArrowsErased.tga`，8 方向（`NUM_HOME_ARROWS=8`），画在纸片 `y+35`（`:6606-6613`）。
- 方向由 `getHomeDir` 计算；太近显示 `tooClose`，临时家显示对应 key（`:6625-6660`）。
- `apocalypseInProgress` 时两只纸都强制隐藏（`:13907`）。

---

## 7. 聊天纸（Note Paper）

- 贴图：`notePaper.tga`；隐藏位 `(-282,-420)`（`:3130-3131`）。
- 聚焦输入时：目标 `y = -420 + 58 = -362`，每多一行再 `+20`（`:10600-10608`）。
- 纸面文本起点：`x -= 160, y += 79`，行距 **20**，`pencilFont` 左对齐（`:10645-10660`）。
- 右上角 `enterHint`：`x += 160+27, y += 79+22`，右对齐（`:10580-10596`）。
- 输入内容自动转大写，按 345 像素宽换行（`:10598-10610`）。
- 未聚焦但历史内容存在时，纸片仍保持显示并绘制残影字符（`mErasedNoteChars`，`:10620-10645`）。
- `mSayField` 是一个不可见的 `TextField`，挂在页面 `(0,0)` 用于接收键盘（`:3125-3128`）。

---

## 8. 调试显示

### 8.1 FPS / 时间

- 位置：`(-600, +300)`；有教程/全局消息时 `y -= 50`（`:9879-9886`）。
- 每 30 帧统计一次，显示：
  - `fps` 字符串 + 黄色曲线（`fpsHistoryGraph`）
  - 3 个耗时分类 `timeMeasureNames`（毫秒/帧，`timeMeasureHistoryGraph`）
  - `spritesDrawn`、`uniqueSprites`、`pixelsDrawn`（各自一条曲线）
- 图例：`drawGraph`（`:6136`、`:6173`），颜色数组 `timeMeasureGraphColors`（`:208`）。
- 未凑满 30 帧时显示 `fpsPending`（`FPS...`）。

### 8.2 网络

- 位置同为 `(-600,+300)`；若 FPS 正在显示则 `y -= 50`，若教程/全局消息再 `y -= 50`（`:10049-10060`）。
- 显示 `netStringA`（`MSG/SEC: %3d UP : %4d DN`）、`netStringB`（`BYTES/SEC: ...`），各带一条黄色曲线（`messagesOut/InHistoryGraph`、`bytesOut/InHistoryGraph`）。
- 未凑满统计批时显示 `netPending`（`NET...`）。

### 8.3 Ping

- 位置 `(+300,+300)`，教程/全局消息时 `y -= 50`（`:10142-10155`）。
- 文案 `PING <ms> MS`；等待 pong 时显示 `PING...`；收到后 10 秒自动 `showPing = false`（`:10162-10178`）。

### 8.4 开关

- `/FPS`、`/NETWORK`、`/PING` 聊天命令（见 `05`）：`showFPS/showNet/showPing` 是 `LivingLifePage.cpp:191/533/559` 的静态变量。
- `skipFPSMeasure` 设置可跳过启动 FPS 测量（`ExistingAccountPage.cpp:285`）。
- `hideGameUI=1` 时连调试块一起被跳过（`:9867` 早退）。

---

## 9. 世界内覆盖层

### 9.1 鼠标悬停/选中

- 悬停格：`mCellFillSprite` / `mCellBorderSprite`（`cellFill.tga` / `cellBorder.tga`），淡入速率 `0.04`（`:3066-3067`, `:7826-7850`）。
- 已点击过的格子：`mPrevMouseClickCells` 逐个画 `cellBorder`，白色 `alpha=0.75*fade`（`:7930-7965`）。
- 提示箭头：`hintArrow.tga`，目标格 `y += 64`，再叠加 `16*cos(bounce)` 浮动；双箭头相差 `π/2`（`:8960-9010`）。

### 9.2 对话气泡

- 每个说话者：`getSpeechOffset` 返回 `{0, 84 + headPos.y}`（`:6408-6434`）。
- 文本宽上限 **250**，超过自动换行；`drawChalkBackgroundString` 画粉笔底 + 手写体（`:9039-9056`）。
- 地点语音：世界坐标 `y += 84`（`:9060-9088`）。

### 9.3 屏幕外声源

`drawOffScreenSounds`（`:4293-4400`）：

- `addOffScreenSound`（`:4255-4291`）记录 `pos / fade / fadeETATime / red / specialChar / sourcePlayerID`；默认 4 秒后开始淡出。
- 描述串里 `offScreenSound_red` → 红底白字；`offScreenSound_X` → 画字符 `X`；否则画 `!`。
- 追玩家的角色（`chasingUs`）显示 `! !`。
- 淡出：过期后每帧 `fade -= 0.05`，收敛到 0 后删除（`:4300-4310`）。
- 位置：`xRadius = visibleViewWidth/2 - 32`、`yRadius = viewHeight/2 - 32`，沿单位方向先按 x 推到边，若超出上下边再改按 y 推；`edgeV.y` 最低夹到 `-270`（`:4315-4351`）。
- 绘制：`drawChalkBackgroundString`，粉笔底 + 手写体，宽度上限 100。

### 9.4 火箭

- `isRocketAnimationRunning()` 时调用 `drawRocketAnimation()`（`:9873-9875`）。
- 火箭相关对象/时长由 contentSettings 控制（见 `07`）。

---

## 10. 死亡与离开

- 玩家死亡：`handleOurDeath`（`:11819-11860`）把死亡原因格式化为 `"<age>####<reason>"`，发信号 `died`，停音乐、淡出音效、静音。
- `game.cpp:1343-1360` 收到 `died` 后切换到 `ExtendedMessagePage`：
  - 主文案 `youDied`
  - 副文案为死亡原因（含年龄）
- 断线：`reasonDisconnected`，发 `disconnect`。
- 濒死但未死：HUD 面板叠加血液，描述改为 `youWith <item>`（`:11115-11130`）。

---

## 11. HUD 贴图资源清单

| 资源 | 用途 |
|---|---|
| `guiPanel.tga` | 底部信息面板 |
| `guiBlood.tga` | 濒死血液 |
| `notePaper.tga` | 聊天纸 |
| `hintSheet1-4.tga` | 提示/教程/craving 纸 |
| `photoDisplay1-4.tga` | 照片纸 |
| `fullSlip.tga` / `hungrySlip.tga` / `starvingSlip.tga` | 饥饿状态纸 |
| `yumSlip1-4.tga` | Yum 加成纸 |
| `homeSlip.tga` / `homeSlip2.tga` | 家方向纸 |
| `homeArrows.tga` / `homeArrowsErased.tga` | 8 方向箭头 |
| `hungerBoxes.tga` / `hungerBoxFills.tga` / `hungerBoxesErased.tga` / `hungerBoxFillsErased.tga` | 饥饿格（各 20 帧） |
| `hungerBars.tga` / `hungerBarsErased.tga` | 最大饥饿线（6 帧） |
| `hungerDashes.tga` / `hungerDashesErased.tga` | 虚线（6 帧） |
| `tempArrows.tga` / `tempArrowsErased.tga` | 温度箭头（6 帧） |
| `hintArrow.tga` | 提示目标浮动箭头 |
| `cellFill.tga` / `cellBorder.tga` | 悬停格填充/边框 |
| `chalkBlot.tga` | 对话粉笔底 |
| `pathMark.tga` | 路径标记 |
| `floorSplit.tga` | 地板分层 |
| `teaserArrowLong/Med/Short/VeryShort.tga`、`lineSegment.tga` | 预告片模式 |

---

## 12. 复刻检查清单（HUD）

- [ ] 信息面板 y=-296，饥饿格起点 (-590,-334)/间距 30
- [ ] 饥饿 20 帧循环 + 扩容半透明格
- [ ] 最大饥饿线 + 15 单位虚线
- [ ] 三种饥饿纸的隐藏/显示位与摆动
- [ ] 温度箭头 x=546±60，热区 (480,607)
- [ ] 诅咒 `C+X` 与多余点数
- [ ] 4 套纸片槽位复用与滑入/滑出动画
- [ ] 提示纸 `x=900` + 文本长度回拉
- [ ] 教程纸左右交替 + 180° 旋转
- [ ] 照片纸 10 秒自动收回
- [ ] 聊天纸 y=-420→-362，行距 20
- [ ] 房子纸双槽 + 8 方向箭头
- [ ] 对话气泡 250 宽 + 头高偏移
- [ ] FPS/网络/Ping 三块调试显示
- [ ] 死亡 → `youDied` + 年龄/原因
