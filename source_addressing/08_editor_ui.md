# 08 官方编辑器 UI（Editor*Page）

官方仓库另带一个独立可执行 `editor`（`makeEditor.sh`），用于编辑 `OneLifeData7` 的精灵、对象、动画、场景、转移、分类与导入/导出。它复用同一套 `PageComponent/GamePage/Button/TextField/ValueSlider/RadioButtonSet`，但**坐标系与游戏不同**。

---

## 1. 与游戏客户端的差异

| 项 | 游戏客户端 | 编辑器 |
|---|---|---|
| 入口 | `game.cpp` | `editor.cpp` |
| 视口宽 | 固定 `viewWidth=1280`（宽屏时扩展） | `viewWidth = inWidth`（窗口像素宽） |
| 高度 | `720` 逻辑单位 | `viewHeightFraction * viewWidth` |
| 坐标 | 1280×720 中心原点 | 以实际像素为逻辑单位，中心原点 |
| 页面 | 登录/HUD 等 | 8 个编辑页 |

来源：`editor.cpp:134-138`、`:337-343`、`:416-423`。

> 因为 `viewWidth = inWidth`，编辑器控件的 `(x,y)` 在不同窗口尺寸下**不会**自动缩放；布局按常见 1920×1080 左右设计。

---

## 2. 页面与导航

```
LoadingPage
 └─ EditorImportPage (Sprites)
     ├─ EditorSpriteTrimPage (Trim)
     ├─ EditorObjectPage (Objects)
     │   ├─ EditorTransitionPage (Trans)
     │   ├─ EditorAnimationPage (Anim)
     │   └─ EditorExportPage (Export)
     ├─ EditorCategoryPage (Categories)
     └─ EditorScenePage (Scene)
```

顶部导航按钮统一在 **y=260**（主字体按钮），保存/删除等操作按钮在 **y=-260 附近**（小字体）。

---

## 3. 各页面布局

### 3.1 EditorImportPage（精灵/线条导入）

`EditorImportPage.cpp:43-98`：

| 控件 | 坐标 |
|---|---|
| `mImportButton` | `(170,280)` |
| `mImportLinesButton` | `(170,240)` |
| `mNextSpriteImportButton` / `mPrev...` | `(240,280)` / `(100,280)` |
| `mNextLinesImportButton` / `mPrev...` | `(240,240)` / `(100,240)` |
| `mXTopLinesButton` | `(280,240)` |
| `mImportOverlayButton` | `(370,260)` |
| `mShadowSlider` | `(90,200)` |
| `mBlackLineThresholdSlider` | `(90,170)`，默认按钮 `(305,170)` |
| `mPaperThresholdSlider` | `(90,140)`，默认按钮 `(305,140)` |
| `mSaturationSlider` | `(90,110)`，默认按钮 `(305,110)` |
| `mSpriteTagField` | 见 `:80` |
| `mSaveSpriteButton` | `(210,-260)` |
| `mSaveOverlayButton` | `(310,-260)` |
| `mInvertButton` | `(210,-320)` |
| `mSpriteTrimEditorButton` | `(-460,260)` |
| `mObjectEditorButton` | `(0,260)` |
| `mClearRotButton` / `mClearScaleButton` | `(-400,-280)` / `(-400,-240)` |
| `mFlipOverlayButton` / `mClearOverlayButton` | `(-330,-280)` / `(-330,-240)` |

### 3.2 EditorSpriteTrimPage（裁剪）

`EditorSpriteTrimPage.cpp:33-37`：

| 控件 | 坐标 |
|---|---|
| `mImportEditorButton` | `(-310,260)` |
| `mSaveButton` | `(400,64)` |
| `mClearRectButton` | `(400,-65)` |
| `mFreehandSplitButton` | `(400,192)` |
| `mBrushSizeSlider` | `(400,292)` |

交互：拖拽矩形裁剪、自由手绘分割；`X Rect` 清除；`Save` 写回。

### 3.3 EditorObjectPage（对象）

`EditorObjectPage.cpp:61-130+`：

- 顶部导航：
  - `mImportEditorButton (-210,260)`、`mTransEditorButton (210,260)`、`mAnimEditorButton (330,260)`、`mExportEditorButton (470,260)`。
- 左侧对象操作：`Blank (-260,200)`、`H Flip (260,160)`、`0 Rot (-260,120)`、`Bake (-260,160)`。
- 底部：`Save New (210,-260)`、`Replace (310,-260)`。
- 右侧属性字段（小字体，x 约 -55~?）：
  - `Biomes (-55,-220,8)`
  - 描述、`MapChance`、`HeatValue`、`RValue`、`FoodValue`、`SpeedMult`、`ContainSize`、`SlotSize`、`SlotTimeStretch`、`DeadlyDistance`、`UseDistance`、`MinPickupAge`、`Race`
  - `More` 槽位按钮 `(-280,-110)`

所有数值字段使用 `TextField`，Enter 提交；保存时写对象记录。

### 3.4 EditorTransitionPage（转移）

`EditorTransitionPage.cpp:78-120`：

| 控件 | 坐标 |
|---|---|
| `mSaveTransitionButton` | `(-320,0)` |
| `mObjectEditorButton` | `(410,260)` |
| `mCategoryEditorButton` | `(-410,260)` |
| `mProducedByNext/Prev` | `(180,260)` / `(-180,260)` |
| `mProducesNext/Prev` | `(180,-260)` / `(-180,-260)` |
| `mDelButton` / `mDelConfirmButton` | `(150,0)` / `(150,40)` |
| `mMovementButtons` | `(240,40)` 一组方向按钮 |
| `mAutoDecayTimeField`、`mDesiredMoveDistField`、`mActorMinUseFractionField`、`mTargetMinUseFractionField`、`mCommentField` | 见 `:78-117` |

交互：选择 actor/target、设置产出、移动、衰减、使用比例；`Delete` 需二次确认。

### 3.5 EditorAnimationPage（动画）

`EditorAnimationPage.cpp:46-118`：

| 控件 | 坐标 |
|---|---|
| `mObjectEditorButton` | `(0,260)` |
| `mSceneEditorButton` | `(-150,260)` |
| `mSaveButton` / `mDeleteButton` | `(0,200)` / `(140,200)` |
| `mSoundWidget` | `(-120,-200)` |
| `mSoundRepeatPerSecSlider` | `(-120,-264)` |
| `mSoundRepeatPhaseSlider` | `(-120,-296)` |
| `mSoundAgeInField` / `mSoundAgeOutField` | 见 `:58-65` |
| `mSoundAgePunchIn/OutButton` | `(-130,-328)` / `(0,-328)` |
| `mPersonAgeSlider` | `(100,-212)`，播放按钮 `(264,-212)` |
| `mTestSpeedSlider` | `(100,-170)` |
| `mPrevExtraButton` / `mNextExtraButton` / `mDelExtraButton` | `(250,-65)` / `(310,-65)` / `(280,-65)` |
| `mPickSlotDemoButton` / `mClearSlotDemoButton` | `(280,90)` / `(280,-100)` |
| `mPickClothingButton` / `mClearClothingButton` | `(280,100)` / `(280,140)` |
| `mPickHeldButton` / `mClearHeldButton` | `(280,-100)` / `(280,-140)` |
| `mPickSceneryButton` / `mClearSceneryButton` | `(280,180)` / `(280,220)` |

交互：逐帧编辑动画、绑定音效、年龄区间、服装/手持/场景槽位预览。

### 3.6 EditorCategoryPage（分类）

`EditorCategoryPage.cpp:81-84`：

- `mTransEditorButton (0,260)`
- `mMakeUniformButton (220,-80)`

分类列表 + 转移集合；`Make Uniform` 把分类内对象统一。

### 3.7 EditorScenePage（场景）

`EditorScenePage.cpp:64-114`：

| 控件 | 坐标 |
|---|---|
| `mAnimEditorButton` | `(210,260)` |
| `mSaveNewButton` / `mReplaceButton` | `(-300,260)` / `(-500,260)` |
| `mDeleteButton` | `(500,260)` |
| `mSaveTestMapButton` / `mLoadTestMapButton` | `(-300,200)` / `(-500,200)` |
| `mNextSceneButton` / `mPrevSceneButton` | `(-420,260)` / `(-580,260)` |
| `mClearSceneButton` | `(350,260)` |
| `mPersonAgeSlider` | `(-55,-220)` |
| `mCellAnimRadioButtons` | `(-200,-250)` |
| `mPersonAnimRadioButtons` | `(-55,-250)` |
| `mCellAnimFreezeSlider` / `mPersonAnimFreezeSlider` | `(-450,-340)` / `(50,-340)` |
| `mCellSpriteVanishSlider` / `mCellSpriteVarSlider` | `(-450,-310)` / `(-250,-310)` |
| `mCellXOffsetSlider` / `mCellYOffsetSlider` | `(-450,-230)` / `(-450,-260)` |
| `mPersonXOffsetSlider` / `mPersonYOffsetSlider` | `(200,-230)` / `(200,-260)` |
| `mCellMoveDelayField` / `mPersonMoveDelayField` | `(-450,-290)` / `(200,-290)` |
| `mPersonEmotField` | `(360,-290)` |

场景编辑器把“地面格子动画 + 人物动画 + 偏移 + 移动延迟 + 表情”组合成预览，并导出测试地图。

### 3.8 EditorExportPage（导出）

`EditorExportPage.cpp:45-51`：

| 控件 | 坐标 |
|---|---|
| `mObjectEditorButton` | `(0,260)` |
| `mExportButton` / `mClearButton` | `(210,-260)` / `(-450,-260)` |
| `mCopyHashButton` | `(400,-290)` |
| `mCopyIDListButton` / `mPasteIDListButton` | `(-300,-230)` / `(-300,-290)` |
| `mExportTagField` | 见 `:51` |

导出对象/精灵变更集，带 hash 与 ID 列表，便于服务器/其他客户端同步。

---

## 4. 编辑器通用交互

- 顶部导航按钮一律 `mainFont`、y=260；操作按钮 `smallFont`。
- 所有 `TextField` Enter 提交；`ValueSlider` 支持拖拽。
- 左右方向键在大量页面用于切换对象/帧/场景（`specialKeyDown`，如 `EditorObjectPage.cpp:6126`、`EditorImportPage.cpp:1638`）。
- `EditorExportPage.cpp:627` 也处理 `MG_KEY_UP`。
- 删除类操作普遍需要二次确认（`mDelButton` → `mDelConfirmButton`）。

---

## 5. 复刻取舍

`onelife-next` 若不复刻编辑器：

- 只需保证 **编辑器产出的资产格式**（对象/动画/转移/场景）可被导入。
- 本文档可用于写数据导入器时的字段对照。

若要复刻编辑器：

- 不建议照搬像素坐标；用 Godot 的 `HSplitContainer/VSplitContainer` + `GridContainer` 重建。
- 保留“顶部导航 y=260 / 底部操作 y=-260”的布局习惯即可。
- 重点复刻：对象属性字段集合、动画音效/年龄区间、场景偏移参数、导出 hash/ID 列表。

---

## 6. 检查清单

- [ ] 8 个编辑器页面入口与返回路径
- [ ] 对象页 14 个属性字段
- [ ] 动画页音效/年龄/服装/手持/场景槽位
- [ ] 场景页 12 个滑杆/字段
- [ ] 导出页 hash 与 ID 列表
- [ ] 删除二次确认
- [ ] 编辑器坐标系为像素宽（非 1280 固定）
