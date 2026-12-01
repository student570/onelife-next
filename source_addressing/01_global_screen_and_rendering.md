# 01 全局屏幕、坐标系与渲染底座

本文覆盖所有页面共享的“画布”层：虚拟分辨率、坐标原点、letterbox、字体、光标、暂停遮罩、全局按键与翻译。页面内部布局见 `03`、`04`。

---

## 1. 虚拟画布：固定 1280×720

`OneLife/gameSource/game.cpp:198-211`：

```cpp
// position of view in world
doublePair lastScreenViewCenter = {0, 0 };

// world width of one view
double viewWidth = 1280;
double viewHeight = 720;

// this is the desired visible width
// if our screen is wider than this (wider than 16:9 aspect ratio)
// then we will put letterbox bars on the sides
double visibleViewWidth = viewWidth;

// fraction of viewWidth visible vertically (aspect ratio)
double viewHeightFraction;
```

- 逻辑单位与像素并非 1:1；OpenGL 层把“1 单位”映射到窗口高度/720。
- 所有页面坐标以**屏幕中心为原点**：`x ∈ [-640, 640]`，`y ∈ [-360, 360]`，`+y` 向上。
- `lastScreenViewCenter` 是当前视口中心的**世界坐标**；HUD 用 `lastScreenViewCenter + offset` 把控件钉在屏幕上（`LivingLifePage.cpp:10752-10754` 等）。

### 1.1 屏幕比例适配（letterbox）

初始化 `initDrawString`（`game.cpp:449-471`）：

```cpp
viewHeightFraction = inHeight / (double)inWidth;

if( viewHeightFraction < 9.0 / 16.0 ) {
    // 屏幕比 16:9 更宽
    viewWidth = viewHeight / viewHeightFraction;
}

setViewSize( viewWidth );
setLetterbox( visibleViewWidth, viewHeight );
```

- **比 16:9 更宽**（如 21:9）：`viewWidth` 扩大，世界可见范围变宽；`letterbox` 仍按 1280 宽的安全区处理，HUD 的 `±640` 仍在安全区内。
- **比 16:9 更高/更窄**（如 4:3）：`viewWidth` 保持 1280，`setLetterbox(1280,720)` 在上下加黑边。
- 窗口尺寸变化时重复同一套计算（`game.cpp:565-579`）。
- 平台 API 声明：`minorGems/game/game.h:459` `setViewCenterPosition`、`:465` `setViewSize`、`:471` `setLetterbox`。

### 1.2 每帧绘制入口

`game.cpp:2574-2584`：

```cpp
if( pauseScreenFade > 0 ) {
    drawPauseScreen();
}
...
currentGamePage->base_draw( lastScreenViewCenter, viewWidth );
```

`PageComponent::base_draw` 会先把视口中心平移到 `oldViewCenter - (mX,mY)`，绘制自身与子控件后再恢复（`PageComponent.cpp:58-78`）。因此：

> **控件的 `(x,y)` 是相对父控件中心的偏移；页面根节点的 `(x,y)` 相对屏幕中心。**

---

## 2. 字体体系

`game.cpp:595-622` 一次性创建全局字体：

| 全局变量 | 字体文件 | 参数 | 用途 |
|---|---|---|---|
| `mainFont` | `getFontTGAFileName()` | `(6,16,false,16)` | 页面标题、按钮、正文（`game.cpp:456`） |
| `mainFontReview` | 同上 | `(4,8,false,16)` | 评测长文（更小字距） |
| `mainFontFixed` | 同上 | `(6,16,true,16)` | 等宽正文 |
| `numbersFontFixed` | 同上 | `(6,16,true,16,16)` | 数字/图表对齐 |
| `smallFont` | 同上 | `(3,8,false,8)` | 小号按钮、音效控件 |
| `handwritingFont` | `font_handwriting_32_32.tga` | `(3,6,false,16)` | HUD 纸片手写体 |
| `pencilFont` | `font_pencil_32_32.tga` | `(3,6,false,16)` | HUD 铅笔字（当前值） |
| `pencilErasedFont` | `font_pencil_erased_32_32.tga` | 同 pencil，`copySpacing` | HUD 铅笔“已擦除”残影 |

`Font` API（`minorGems/game/Font.h`）：

```cpp
Font( const char *inFileName, int inCharSpacing, int inSpaceWidth,
      char inFixedWidth, double inScaleFactor = 1.0, ... );
double drawString( const char *inString, doublePair inPosition,
                   TextAlignment inAlign = alignLeft );
double measureString( const char *inString, int inCharLimit = -1 );
double getFontHeight();
```

`TextAlignment` 取 `alignLeft / alignCenter / alignRight`。`drawString` 返回绘制宽度，常用于右对齐布局（如 `SettingsPage.cpp:477-560` 的标签）。

---

## 3. 绘制工具

`minorGems/game/drawUtils.h` 提供基础图元：

```cpp
void drawRect( double inStartX, double inStartY, double inEndX, double inEndY );
void drawRect( doublePair inCenter, double inHorizontalRadius, double inVerticalRadius );
void drawSquare( doublePair inCenter, double inRadius );
void drawCircle( doublePair inCenter, double inRadius );
```

- 矩形用**中心 + 半径**，不是左上/右下。例：暂停遮罩 `drawSquare(lastScreenViewCenter, viewHeight/3)`（`game.cpp:941`）。
- `drawSprite( SpriteHandle, doublePair, ... )` 绘制图片；HUD 大量使用。
- 颜色：`setDrawColor(r,g,b,a)`；混合：`toggleMultiplicativeBlend`、`toggleAdditiveTextureColoring`（HUD 温度箭头/残影）。

`OneLife/gameSource/message.h` 在 drawUtils 之上提供多行消息：

```cpp
void setMessageAlign( TextAlignment inAlign );
void drawMessage( const char *inTranslationKey, doublePair inCenter,
                  char inRed = false, double inFade = 1.0 );
```

消息内用 `##` 分行，首行以 `inCenter` 为中心（`message.h:10-14`）。

---

## 4. 光标

平台层 API（`minorGems/game/game.h:489-499`）：

```cpp
void setCursorMode( int inMode );      // 0 系统, 1 绘制, 2 两者
int  getCursorMode();
void setEmulatedCursorScale( double inScale );
double getEmulatedCursorScale();
void setMouseReportingMode( char inWorldCoordinates );
void getLastMouseScreenPos( int *outX, int *outY );
```

- `game.cpp:590` 启动时 `setMouseReportingMode(true)`，页面收到的是**世界坐标**。
- 设置页把光标模式暴露为三选一：`system / drawn / both`（`SettingsPage.cpp:60-68`），并仅当模式 > 0 时显示缩放滑杆（`SettingsPage.cpp:586`）。
- 缩放范围 `1.0–10.0`（`SettingsPage.cpp:56-58`）。
- `forceBigPointer`、`cursorMode`、`emulatedCursorScale` 也是 minorGems 运行时读取的设置键（见 `06`）。

---

## 5. 暂停遮罩

全局暂停由 `pauseGame()` 切换，`pauseScreenFade` 以 `1/30` 每帧淡入/淡出（`game.cpp:1440-1473`）。

绘制 `drawPauseScreen()`（`game.cpp:930-1230`）：

| 元素 | 几何 |
|---|---|
| 外层白边 | `drawSquare(center, 1.05 * viewHeight/3)`，白色 `alpha=0.5*fade` |
| 内层深灰面板 | `drawSquare(center, viewHeight/3)`，`(0.2,0.2,0.2,0.85*fade)` |
| 标题 1 | `y += 4.5 * (viewHeight/15)` |
| 标题 2 | `y -= 1.25 * (viewHeight/15)` |
| 左栏（操作说明） | 起点 `x=-600, y=+320`；半透明框中心 `x=-445, y=0`，半径 `(182,362)`；内框 `(170,350)` |
| 右栏（命令提示） | 起点 `x=+285, y=+320`；框中心 `x=+445, y=0`，半径 `(187,362)`；内框 `(175,350)` |
| 底部提示 | `y -= 3.75*(viewHeight/15)` 等（`game.cpp:1220-1228`） |

暂停期间：**只响应 Enter 解除暂停**，其它键全部吞掉；截图键 `=` 例外，始终生效（`game.cpp:2673-2716`）。

---

## 6. 全局输入入口

`game.cpp` 把平台事件转发给当前页面：

```cpp
void keyDown( unsigned char inASCII )        // game.cpp:2673
void keyUp( unsigned char inASCII )          // game.cpp:2721
void specialKeyDown( int inKey )             // game.cpp:2775
void specialKeyUp( int inKey )               // game.cpp:2785
void pointerMove/Down/Drag/Up( float,float ) // game.cpp:2600+
```

规则：

1. `=`：任意时刻保存截图（`game.cpp:2675-2679`）。
2. 暂停时：除 Enter 外不向页面转发（`game.cpp:2689-2705`）。
3. 未暂停时：先 `currentGamePage->base_keyDown(inASCII)`，再执行全局 `m/M` 内存调试（`game.cpp:2733-2748`）。
4. 指针在暂停时不转发（`game.cpp:2646-2665`）。

页面内部的具体绑定见 `05_input_and_controls.md`。

---

## 7. 翻译与文案

- 运行时入口：`translate( const char *inTranslationKey )`（`minorGems/game/game.h:543-544`）。
- 平台实现：`minorGems/game/platforms/SDL/gameSDL.cpp:4489`。
- 翻译管理器：`minorGems/util/TranslationManager.h`
  - `setDirectoryName()` 默认 `languages`
  - `getAvailableLanguages()`
  - `setLanguage( name, clearOldKeys=true )`
  - `translate( key )`：缺失时**原样返回 key**，便于渐进补全。
- 游戏语言文件：`OneLife/gameSource/languages/English.txt`；当前语言由 `OneLife/gameSource/language.txt` 指定，内容为 `English`。
- 因此文档中所有“文案”都以 **key** 记录；实际显示文本在 `English.txt` 中维护。

---

## 8. 帧率/性能显示（全局相关）

- `getRecentFrameRate()`（`minorGems/game/game.h:265`）供设置页显示当前 FPS（`SettingsPage.cpp:530-533`）。
- 游戏内 FPS/网络图由 `LivingLifePage` 自己绘制，受 `skipFPSMeasure` 与聊天命令 `/fps`、`/net` 控制（见 `04`、`05`）。
- `targetFrameRate`、`countingOnVsync`、`halfFrameRate` 由平台层读取；UI 侧只在设置页暴露前两者。

---

## 9. 复刻要点（Godot）

1. 建立 `1280×720` 的 `SubViewport`/`CanvasLayer`，使用 `content_scale_mode = canvas_items` + `aspect = keep`；宽屏时扩展水平可视区，窄屏时上下黑边。
2. 所有旧坐标可直接作为 Godot 控件中心坐标使用；容器改为锚点或显式 `position = center - size/2`。
3. 旧的“广播事件”模型不能照搬；用 Godot 的 `mouse_filter`/`Control` 层级重建，但保留旧坐标与绘制顺序。
4. 字体先用占位 TTF，按上表字号/行高映射；手写体/铅笔体作为 HUD 专用字体资源。
5. 暂停遮罩与截图快捷键应放在全局 `CanvasLayer`，不要放进单个页面。
