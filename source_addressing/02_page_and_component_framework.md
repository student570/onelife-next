# 02 页面与控件框架

本文描述 `OneLife/gameSource` 自建的 UI 对象模型。`minorGems/ui/GUIComponent.h` 实际是**空类**（`GUIComponent.h:22-24`），所有行为由 `PageComponent` 实现；`ActionListener/ActionListenerList` 仍在 `minorGems/ui/event/` 中提供事件回调。

---

## 1. 类层次

```
PageComponent                     ← 位置、子控件、绘制平移、事件广播
├── GamePage                      ← 状态文字、提示、等待图标、信号、暂停警告
│   ├── ExistingAccountPage
│   ├── SettingsPage
│   ├── LivingLifePage
│   └── ...（几乎所有页面）
└── 控件
    ├── Button (abstract)         ← 边框/填充/悬停/内容偏移
    │   ├── TextButton            ← 文本标签
    │   ├── KeyEquivalentTextButton ← 文本 + 快捷键提示
    │   └── SpriteButton          ← 图片
    ├── SpriteToggleButton
    │   └── CheckboxButton
    ├── TextField
    ├── TextArea
    ├── ValueSlider
    ├── RadioButtonSet            ← 组合多个 CheckboxButton
    ├── SoundWidget               ← 组合按钮 + 滑杆
    └── Picker                    ← 对象选择器（VOG/编辑器）
```

所有控件都实现 `ActionListener` 回调：构造后需 `addComponent(&c)`、`c.addActionListener(this)`，在 `actionPerformed(GUIComponent *inTarget)` 中分派。

---

## 2. PageComponent：定位、绘制、事件

### 2.1 位置模型

`PageComponent(double inX, double inY)`（`PageComponent.h:78-81`）：

- `(x,y)` 是控件**中心**，不是左上角。
- `getPosition()` / `setPosition(x,y)` 读写该中心。
- 子控件坐标**相对父控件中心**（`PageComponent.h:78` 注释）。
- 根页面自身坐标通常为 `(0,0)`，即屏幕中心。

### 2.2 绘制

`PageComponent::base_draw`（`PageComponent.cpp:58-78`）：

```cpp
doublePair oldViewCenter = getViewCenterPosition();
setViewCenterPosition( oldViewCenter.x - mX, oldViewCenter.y - mY );

for each visible child:
    child->base_draw( inViewCenter, inViewSize );

draw();

setViewCenterPosition( oldViewCenter.x, oldViewCenter.y );
```

要点：

- **先画子控件，再画自身**（父级内容覆盖子级）。这与常见 GUI 相反，HUD 的“纸片盖住世界”依赖它。
- 只检查 `isVisible()`，不检查 `isActive()`。
- 页面通过重写 `draw()` 绘制背景/文案；`GamePage` 另外提供 `drawUnderComponents()` 在子控件之前绘制。

### 2.3 事件

`base_pointerMove/Down/Drag/Up`（`PageComponent.cpp:120-195`）与 `base_keyDown`（`:200-215`）：

1. 若 `mIgnoreEvents`，直接返回（仅 `pointerUp` 不检查）。
2. 指针坐标先减去本控件中心：`inX -= mX; inY -= mY`。
3. 若有 `mMouseEventHog`，只发给它；否则**广播给所有可见且 active 的子控件**。
4. 最后调用自身的 `pointerXxx(inX,inY)` / `keyDown()`。

> 没有 Z 序命中测试，也没有“事件被消费”的返回值。控件必须自行判断坐标（如 `Button::isInside`）。Godot 移植时需用 `Control` 层级或显式命中重建。

### 2.4 显隐与状态

- `setVisible(char)` / `isVisible()`（`PageComponent.h:32-40`）。
- `isActive()` 默认 `true`；`Button` 用 active 控制可点击与灰化遮罩。
- `setIgnoreEvents(char)`：忽略并向上传递（`PageComponent.h:47-50`）。
- `base_clearState()` 递归清除 hover/按下状态（`PageComponent.cpp:100-117`）。

### 2.5 ToolTip

- 子控件 `setToolTip` 默认向上传递给父级（`PageComponent.cpp:26-31`）。
- `GamePage` 重写为真正显示（`GamePage.h:38-40`），默认位置屏幕底部。

---

## 3. GamePage：所有页面的公共外壳

`GamePage.h` 在 `PageComponent` 上增加：

| 能力 | API | 行为 |
|---|---|---|
| 状态文字 | `setStatus(key, isError)` / `setStatusDirect(text,isError)` / `isStatusShowing()` | 默认底部居中，错误变红 |
| 状态位置 | `setStatusPosition(char inTop)` | 切到顶部 |
| 提示 | `setToolTip` / `clearToolTip` | 默认底部居中，可切顶部 |
| 等待图标 | `setWaiting(bool)`、`canShowWaitingIcon()`、`makeWaitingIconSmall()` | 转圈动画 |
| 信号 | `setSignal(name)` / `checkSignal(name)` / `clearSignal()` / `isAnySignalSet()` | 每页至多一个字符串信号 |
| 生命周期 | `base_makeActive(char inFresh)` / `base_makeNotActive()` | `inFresh=true` 时清信号 |
| 绘制钩子 | `drawUnderComponents` / `draw` / `step` | 子类重写 |
| 输入钩子 | `pointer*` / `keyDown` / `specialKeyDown` | 子类重写 |
| 关机警告 | `showShutdownPendingWarning()` | 覆盖层，空格关闭 |

### 3.1 固定坐标

| 元素 | 坐标 | 来源 |
|---|---|---|
| 关机警告文字 | `(0, 200)` | `GamePage.cpp:190-200` |
| 状态文字（默认/顶部） | `(0,-300)` / `(0,300)` | `GamePage.cpp:215/225` |
| 提示文字 | `(0,-300)` / 顶部 | `GamePage.cpp:239` |
| 等待图标 | `(0,310)` | `GamePage.cpp:257` |

### 3.2 动画常量

- 提示淡出：`mLastTipFade -= 0.025 * frameRateFactor`（`GamePage.cpp:337`）。
- 等待图标淡入/淡出：`±0.05 * frameRateFactor`（`:351-359`）。
- 等待图标帧交叉淡入：`0.025 * frameRateFactor`（`:368`）。

---

## 4. Button 族

### 4.1 Button 基类

构造：`Button(x, y, wide, high, pixWidth)`（`Button.h:18`）。

绘制（`Button.cpp:122-184`）：

1. 背景（`mDrawBackground`）：
   - hover 且非拖拽：边框色 `mHoverBorderColor`
   - 拖拽：边框 `(0.25,0.25,0.25,1)`
   - 普通：边框 `(0.5,0.5,0.5,1)`
2. 边框 `drawBorder()`：
   - `mBracketCoverLength >= 0`：左右各画一段矩形（“括号”样式）
   - `< 0`：整块实心矩形
3. 填充：`mDragOverFillColor` 或 `mFillColor`，内缩 `mPixWidth`。
4. 内容颜色：拖拽色 / hover 色 / 普通色。
5. **内容整体偏移 `mContentsShift`**（默认 `(0,0)`；标准样式为 `(0,-2)`）。
6. 若 `!mActive`，叠一层 `(0,0,0,0.5)` 灰化。

尺寸：`TextButton` 自动设为 `宽 = measureString + fontHeight`、`高 = 2*fontHeight`（`TextButton.cpp:36-44`）；`setPadding` 可改为显式内边距（`:47-56`）。

### 4.2 标准按钮样式

`buttonStyle.cpp` 全量：

```cpp
setHoverColor(1,1,1,1);
setNoHoverColor(1,1,1,1);
setDragOverColor(1,1,1,1);
setFillColor(0,0,0,1);
setDragOverFillColor(0,0,0,1);
setBracketCoverLength(16);
setHoverBorderColor(1,1,1,1);
setContentsShift({0,-2});
```

即：**黑底、白字、16 单位括号边、文字下移 2**。登录页的“登录”按钮额外用黄色强调（`ExistingAccountPage.cpp:112-116`）。

### 4.3 子类差异

| 类 | 内容 | 备注 |
|---|---|---|
| `TextButton` | `drawString(label, {0,0}, alignCenter)` | 最常用 |
| `KeyEquivalentTextButton` | 文本 + 右侧快捷键提示 | 编辑器/提示用 |
| `SpriteButton` | 居中绘制 `SpriteHandle` | 图标按钮 |
| `SpriteToggleButton` | 两张图切换 + `setToggled` | 复选/开关 |
| `CheckboxButton` | `checkMarkOff.tga` / `checkMark.tga` | 宽高各取一半（`CheckboxButton.cpp:9-16`） |

---

## 5. TextField

构造（`TextField.h:17-24`）：

```cpp
TextField( Font*, double x, double y, int charsWide,
           char forceCaps=false,
           const char *label=NULL,
           const char *allowedChars=NULL,
           const char *forbiddenChars=NULL );
```

### 5.1 几何

`TextField.cpp:74-110`：

```cpp
mCharWidth  = font->getFontHeight();
mBorderWide = mCharWidth * 0.25;
mHigh       = font->getFontHeight() + 2 * mBorderWide;
// 宽度按 charsWide 个“最宽允许字符”测量
```

- 标签默认在左侧；可 `setLabelOnRight` / `setLabelOnTop`。
- 光标闪烁周期由 `frameRateFactor` 控制。
- 隐藏内容（密码）使用 `hiddenFieldTexture.tga`。

### 5.2 行为

| 能力 | API |
|---|---|
| 设置/读取文本 | `setText` / `getText`（返回新分配字符串） |
| 最大长度 | `setMaxLength(-1=无限制)` / `getMaxLength` / `isAtLimit` |
| 选择 | `isAnythingSelected` / `getSelectedText` / `setShiftArrowsCanSelect` |
| 插入 | `insertCharacter` / `insertString` |
| 焦点 | `focus()` / `unfocus()` / `isFocused()` / `isAnyFocused()` |
| 回调时机 | `setFireOnAnyTextChange` / `setFireOnLoseFocus` |
| 鼠标/方向键 | `setIgnoreMouse` / `setIgnoreArrowKeys` |
| 隐藏 | `setContentsHidden` / `setCursorHidden` |

`\r` 默认禁止；若列入 `allowedChars` 才会插入换行并在 Enter 时不触发回调。

---

## 6. TextArea（多行）

构造（`ReviewPage.cpp:29-37` 实例）：

```cpp
TextArea( Font *labelFont, Font *displayFont,
          double x, double y, double wide, double high,
          char forceCaps, const char *label, const char *allowedChars,
          ... );
```

绘制（`TextArea.cpp:168-230`）：

- 外框：`drawRect({0,0}, mWide/2 + 3*pixWidth, mHigh/2 + 3*pixWidth)`，`pixWidth = mCharWidth/8`。
- 标签在框上方：`y += mHigh/2 + 7*pixWidth`，`x -= mWide/2 + 2*pixWidth`，左对齐。
- 内框：`(mWide/2 + 2*pixWidth, mHigh/2 + 2*pixWidth)`，颜色 `(0.25,0.25,0.25,1)`。
- 文本按词换行，支持滚动（`mVertSlideOffset`）、选择、光标闪烁。
- 行高 = `font->getFontHeight()`；可见行数 = `floor(mHigh / fontHeight)`（`:543`）。

---

## 7. ValueSlider

构造（`ValueSlider.cpp:11-45`）：

```cpp
ValueSlider( Font*, x, y,
             double border, double width, double height,
             double low, double high, const char *label );
```

几何（相对控件中心）：

- 数值文本框在 `(0,0)`，宽 5 字符。
- `mBarStartX = valueField.getRightEdgeX() + 20`
- `mBarEndX   = mBarStartX + width`
- `mBarStartY = -height/2`，`mBarEndY = mBarStartY + height`

绘制（`:156-177`）：

1. 白色外框矩形。
2. 黑色内填充，内缩 `border`。
3. 填充色 `(0.8,0.8,0,1)`，宽度按 `(value-low)/(high-low)` 比例。

交互：

- 命中区在 x 方向额外放宽 `2*border`（`:181-188`）。
- 点击/拖拽直接按 x 比例设值并夹紧（`:192-220`）。
- 可隐藏数值框（`toggleField(false)`），此时只显示滑杆。

---

## 8. RadioButtonSet

构造（`RadioButtonSet.cpp:9-33`）：

```cpp
RadioButtonSet( Font*, x, y, int numItems, const char **names,
                char rightLabels, double drawScale );
```

- 每个选项是一个 `CheckboxButton(0, -10*scale*i, scale)`，即**纵向排列，间距 `10*scale`**。
- 复选框自身 `6*scale` 的标签间距（`baseCheckboxSep = 6`）。
- 始终有且仅有一个选中项；`setSelectedItem(i)` 会取消其它项。
- 标签可在复选框右侧（`rightLabels=true`）或左侧。

设置页实例：`(561,275)`，3 项，`drawScale=4`（`SettingsPage.cpp:60-68`）。

---

## 9. SoundWidget（编辑器/音效试听）

构造（`SoundWidget.cpp:26-47`），所有坐标相对控件中心：

| 控件 | 坐标 |
|---|---|
| `<` 上一个子音效 | `(-90, 0)` |
| `>` 下一个子音效 | `(-46, 0)` |
| `x` 删除子音效 | `(-68, 0)` |
| 录音 | `(-85, -30)` |
| 停止 | `(-85, -30)`（与录音同位，按添加顺序决定覆盖） |
| 播放 | `(-51, -30)` |
| 随机播放 | `(-17, 0)` |
| 清空 | `(17, 0)` |
| 复制 | `(51, 0)` |
| 粘贴 | `(85, 0)` |
| 音量滑杆 | `(10, -30)`，宽 44 高 20，范围 0–1，标签 `V` |
| 默认音量 | `(118, -30)`，标签 `D` |

按钮使用 `smallFont`，`setPixelSize(2)`（`SoundWidget.cpp:19-23`）。

---

## 10. Picker（对象选择器）

`Picker.cpp:25-70`：

- 每页 5 条结果（`PER_PAGE 5`）。
- 背景 `drawRect(bgPos, 80, 160)`（`:617`）。
- 选中行高亮 `drawRect(selPos, 80, 32)`（`:632/638/718`）。
- 翻页：`Next (60,-290)`、`Prev (-60,-290)`、删除 `x (15,-290)`、确认 `! (-15,-290)`。
- 搜索框：`(0,100)`，4 字符宽。
- 支持右键选择、拖拽到世界。

---

## 11. 自定义页面时的最小模板

```cpp
class MyPage : public GamePage, public ActionListener {
    TextButton mBack;
  public:
    MyPage()
      : mBack(mainFont, -542, -280, translate("backButton")) {
        setButtonStyle(&mBack);
        addComponent(&mBack);
        mBack.addActionListener(this);
    }
    void actionPerformed(GUIComponent *t) override {
        if (t == &mBack) setSignal("back");
    }
    void draw(doublePair c, double s) override {
        mainFont->drawString(translate("title"), {0, 280}, alignCenter);
    }
};
```

页面切换由 `game.cpp` 轮询 `checkSignal()` 完成（见 `03` 的跳转图）。

---

## 12. Godot 对照建议

| 旧 | Godot 4 |
|---|---|
| `PageComponent` 中心坐标 | `Control` + `position = center - size/2`，或自定义 `_draw` |
| `Button` 括号边框 | 自绘 `_draw()`（两个矩形）或九宫格 StyleBox |
| `TextField` | `LineEdit`（需重做字符白名单/回调时机） |
| `TextArea` | `TextEdit`（按词换行、滚动需配置） |
| `ValueSlider` | `HSlider` + `LineEdit` 组合 |
| `RadioButtonSet` | `VBoxContainer` + `CheckBox`（`button_group`） |
| `GamePage` 状态/提示/等待 | 全局 `HUDLayer` 单例 + 信号 |
| `checkSignal` | Godot `signal` 或状态机 |
