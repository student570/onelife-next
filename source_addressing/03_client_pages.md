# 03 客户端页面布局与跳转

本文逐个记录非编辑器页面的**控件清单、坐标、尺寸、绘制文案 key、信号**，并给出 `game.cpp` 中的页面状态机。

通用前提：

- 坐标原点为屏幕中心，`±640 / ±360` 为安全区边界。
- 未特别说明时按钮均调用 `setButtonStyle()`（黑底白字括号边，见 `02`）。
- “信号”指 `GamePage::setSignal` 设置的字符串，由 `game.cpp` 轮询后切页。

---

## 1. 页面跳转总图

来源：`game.cpp:2022-2506`。

```
启动
 └─ LoadingPage
     └─ ExistingAccountPage ──quit──> 退出
         ├─ settings      → SettingsPage ──back──> ExistingAccountPage
         │                     └─editAccount──> ExistingAccountPage
         ├─ friends       → TwinPage ──cancel/done──> RebirthChoicePage / ExistingAccountPage
         ├─ genes         → GeneticHistoryPage ──done──> ExistingAccountPage
         ├─ review        → ReviewPage ──back──> ExistingAccountPage
         ├─ poll          → PollPage ──done──> RebirthChoicePage / LivingLifePage
         ├─ services      → ServicesPage ──back──> ExistingAccountPage
         ├─ ahapSettings  → AHAPSettingsPage ──back──> ExistingAccountPage
         ├─ tutorial/done → LivingLifePage
         └─ relaunchFailed→ FinalMessagePage
LivingLifePage
 ├─ died        → RebirthChoicePage
 ├─ disconnect  → RebirthChoicePage
 ├─ rodeRocket  → AHAPResultPage ──done──> ExistingAccountPage
 ├─ serverShutdown/serverUpdate/serverFull/loginFailed/... → ExtendedMessagePage → ExistingAccountPage
 └─ loadFailure → FinalMessagePage
AutoUpdatePage ── updateDone ──> LoadingPage
             └─ failed/writeError/relaunchFailed → FinalMessagePage
```

---

## 2. ExistingAccountPage（主菜单 / 登录）

文件：`ExistingAccountPage.cpp`。构造见 `:59-97`，绘制见 `:700-830`。

### 2.1 控件

| 控件 | 类型 | 坐标 | 说明 |
|---|---|---|---|
| `mEmailField` | TextField 10 字符 | `(0,128)` | 标签 `email`；禁止空格/引号/反斜杠 |
| `mKeyField` | TextField 15 字符 | `(0,0)` | 标签 `accountKey`；仅允许 `23456789A-Z-`（去掉易混字符） |
| `mAtSignButton` | TextButton `@` | `(100,68)` | 向邮箱插入 `@` |
| `mPasteEmailButton` | TextButton `paste`（快捷键 V） | `(0,68)` | 粘贴邮箱 |
| `mPasteButton` | TextButton `paste`（快捷键 V） | `(0,-60)` | 粘贴 key |
| `mDisableCustomServerButton` | TextButton | `(0,220)` | 关闭自定义服务器 |
| `mLoginButton` | TextButton | `(400,0)` | 黄色强调（`:112-116`） |
| `mFriendsButton` | TextButton | `(400,-80)` | 仅当 `loginSuccess` 为真显示 |
| `mGenesButton` | TextButton | `(550,0)` | 仅当 fitness score 就绪 |
| `mFamilyTreesButton` | TextButton | `(320,-160)` | 外部家谱页 |
| `mTechTreeButton` | TextButton | `(550,-160)` | 外部科技树 |
| `mClearAccountButton` | TextButton | `(400,-280)` | 清除本地账号 |
| `mCancelButton` | TextButton `quit` | `(-400,-280)` | 退出 |
| `mSettingsButton` | TextButton | `(-400,-120)` | → SettingsPage |
| `mReviewButton` | TextButton | `(-400,-200)` | → ReviewPage |
| `mRetryButton` | TextButton | `(-100,198)` | FPS 测量失败后重试 |
| `mRedetectButton` | TextButton | `(100,198)` | 重测刷新率 |
| `mViewAccountButton` | TextButton `view` | `(0,64)` | 切换邮箱/key 明文 |
| `mTutorialButton` | TextButton | `(522,300)` | 教程已完成时显示 |
| `mServicesButton` | TextButton | `(-522,300)` | → ServicesPage |
| `mAHAPSettingsButton` | TextButton | `(-522,0)` | 仅 `isAHAP` 显示 |

### 2.2 绘制

- 操作说明图 `instructionsSprite` 固定在 `(-9,-225)`（`:732-734`）。
- 账号隐藏时（`!mEmailField.isVisible()`），在 `x=-350`、字段同高位置左对齐绘制：
  - `email  <addr>` 或 Steam 账号 `steamID  <id>`
  - `accountKey  <key>`
  - 隐藏模式把字符替换为 `x`/`X`，邮箱超过 13 字符截断（`:738-797`）。
- 生命 token 提示：`drawTokenMessage(emailField.pos + (0,100))`，仅当 token < 5 时显示（`lifeTokens.cpp:201-224`）。
- 基因适应度：`x = (tutorial.x + login.x)/2 - 32`，与 token 同高（`:800-812`）。

### 2.3 行为

- 构造时若已有 `userEmail/accountKey` 自动填入。
- `makeActive`：
  - `mAHAPSettingsButton` 仅 AHAP 可见。
  - 读取 **contentSettings** 的 `tutorialEnabled`，再切回主设置读 `tutorialDone`；只有“已启用且已完成”才显示教程按钮（`:239-265`）。
  - 启动 FPS 测量；失败时状态栏显示 `fpsErrorLogin`，并显示重试/重测按钮（`:700-727`）。
- `loginSuccess` 为真时显示好友按钮。
- 剪贴板不可用时隐藏粘贴按钮（由基类或平台能力决定）。

---

## 3. SettingsPage（设置）

文件：`SettingsPage.cpp`。构造 `:24-160`，绘制 `:472-562`。

### 3.1 控件

| 控件 | 坐标 | 参数 |
|---|---|---|
| `mBackButton` | `(-542,-280)` | `backButton` |
| `mEditAccountButton` | `(-463,129)` | `editAccount` |
| `mRestartButton` | `(128,128)` | `restartButton`，仅在全屏/无边框变化时可见 |
| `mRedetectButton` | `(173,249)` | `redetectButton` |
| `mVsyncBox` | `(0,208)` | Checkbox，scale 4 |
| `mFullscreenBox` | `(0,128)` | Checkbox，scale 4 |
| `mBorderlessBox` | `(0,168)` | Checkbox，scale 4 |
| `mTargetFrameRateField` | `(22,268)` | TextField 3 字符，仅数字，无标签 |
| `mMusicLoudnessSlider` | `(0,40)` | `border=4, w=200, h=30, 0..1`，标签 `musicLoudness` |
| `mSoundEffectsLoudnessSlider` | `(0,-48)` | 同上，标签 `soundLoudness` |
| `mUseCustomServerBox` | `(-168,-148)` | Checkbox，scale 4 |
| `mCustomServerAddressField` | `(306,-150)` | TextField 14 字符，禁止空格，标签 `address` |
| `mCustomServerPortField` | `(84,-208)` | TextField 4 字符，仅数字，标签 `port` |
| `mCopyButton` | `(381,-216)` | `copy` |
| `mPasteButton` | `(518,-216)` | `paste` |
| `mCursorModeSet` | `(561,275)` | RadioButtonSet 3 项：`system/drawn/both`，scale 4 |
| `mCursorScaleSlider` | `(297,155)` | `border=4, w=200, h=30, 1..10`，标签 `scale` |

### 3.2 标签绘制

标签统一画在控件**左侧 24 单位**、下移 2 单位、右对齐（`:477-509`）：

```cpp
pos = box.getPosition();
pos.x -= 24;
pos.y -= 2;
mainFont->drawString( translate("vsyncOn"), pos, alignRight );
```

- `vsyncOn` ← 对齐 `mVsyncBox`
- `fullscreen` ← `mFullscreenBox`
- `useCustomServer` ← `mUseCustomServerBox`
- `borderless` ← `mBorderlessBox`（仅可见时）
- `targetFPS` / `currentFPS`：在 `mFullscreenBox` 位置 `y += 96 + 44` 与 `+= 44`，右对齐
- `cursor`：在单选组位置 `y += 37` 右对齐
- `scale`：在光标缩放滑杆 `x += 72, y -= 2` 右对齐

### 3.3 行为

- `makeActive`：读取 `cursorMode`，同步单选组；`cursorMode>0` 才显示缩放滑杆；读取缩放值（`:577-600`）。
- 全屏/无边框切换后，需要重启才生效，因此显示 `mRestartButton`（`checkRestartButtonVisibility`）。
- 目标 FPS：`-1` 表示自动；输入框失焦/变更时写入 `targetFrameRate` 并重启生效。
- 音频滑杆实时写 `musicLoudness` / `soundEffectsLoudness`；音乐滑杆拖动时播放测试音（`mTestSound`）。
- 自定义服务器：勾选后写 `useCustomServer=1`，地址/端口写入 `customServerAddress` / `customServerPort`；复制/粘贴直接操作剪贴板。
- 编辑账号 → 信号 `editAccount`，`game.cpp:2027-2034` 返回登录页并进入编辑态。
- 返回 → `back`。

### 3.4 相关设置键

`fullscreen`、`borderless`、`countingOnVsync`、`targetFrameRate`、`musicLoudness`、`soundEffectsLoudness`、`useCustomServer`、`customServerAddress`、`customServerPort`、`cursorMode`、`emulatedCursorScale`。完整默认值见 `06`。

---

## 4. TwinPage（双人码）

文件：`TwinPage.cpp:28-249`。

| 控件 | 坐标 |
|---|---|
| `mCodeField` | `(0,128)`，13 字符，标签 `twinCode` |
| `mGenerateButton` | `(0,49)`，`generate` |
| `mCopyButton` | `(400,170)`，`copy` |
| `mPasteButton` | `(400,86)`，`paste` |
| `mLoginButton` | `(400,-280)`，`loginButton`，初始隐藏 |
| `mCancelButton` | `(-400,-280)`，`cancel` |
| `mPlayerCountRadioButtonSet` | `(0,-100)`，4 项：`twins/triplets/quadruplets/sameFam`，scale 4 |

绘制：

- 顶部提示 `twinTip` 于 `(0,278)`（`:237-239`）。
- 选择 `sameFam` 时，底部 `(0,-280)` 显示 `sameFamExplain`（`:241-246`）。

行为：

- 生成码：从 `wordList.txt` 随机取词组成 code；词表不足 20 条时隐藏生成按钮（`:99-110`）。
- 登录：写入 `twinCode` 设置，并按选项设置 `userTwinCount`（0/2/3/4），发 `done` 信号。
- 取消：`cancel`，回 RebirthChoice 或登录页（`game.cpp:2053-2061`）。

---

## 5. ReviewPage（评测）

文件：`ReviewPage.cpp:21-370`。

| 控件 | 坐标 / 尺寸 |
|---|---|
| `mReviewNameField` | `(-242,250)`，10 字符，最大 20，标签 `reviewName` |
| `mReviewTextArea` | `(0,0)`，800×320，最大 5000，标签 `reviewText` |
| `mSpellcheckButton` | `(396,-200)`，scale 4 |
| `mBackButton` | `(-526,-140)` |
| `mPostButton` | `(526,-140)` |
| `mRemoveButton` | `(526,-40)` |
| `mCopyButton` | `(-526,140)` |
| `mPasteButton` | `(-526,40)` |
| `mClearButton` | `(526,140)` |
| `mRecommendChoice` | `(396,258)`，2 项 `recommendYes/recommendNo`，scale 4 |

绘制（`:323-352`）：

- `recommend` 标签：单选组位置 `x += 12, y += 32`，右对齐。
- 文本达到上限时，`(0,-193)` 居中显示 `charLimit`。
- `spellCheck` 标签：拼写按钮 `x -= 24, y -= 2` 右对齐。

行为：

- 姓名非空才允许发布（`checkCanPost`，`:355+`）。
- Enter 在姓名字段中跳到文本域，不提交（注释 `:104-106`）。
- 发布走 `ServerActionPage` 的 `submit_review`；成功后写 `reviewPosted=1`。
- 删除评测走 `remove_review`；成功后清 `reviewPosted`。
- 复制/粘贴/清空直接操作文本域与剪贴板。

---

## 6. PollPage（投票）

文件：`PollPage.cpp`。

| 控件 | 坐标 |
|---|---|
| `mSubmitButton` | `(526,-300)`，`submit` |
| 答案单选组 `mAnswerButtons` | `(-400, 100 - 30*questionLines)`，右标签，scale 4（`:346-357`） |

绘制（`:113-143`）：

- 标题 `poll` 于 `(0,200)`。
- 问题正文从 `(0,150)` 开始；若含 `##` 则改为 `x=-450` 左对齐多行。
- 问题按 900 像素宽自动换行（`measureSplitQuestion`，`:207+`）。

行为：

- `makeActive` 用 `check_for_poll` 拉取问题；未登录直接 `done`。
- 回答后 `submit_poll`，按钮隐藏、等待图标显示，完成后 `done`。
- 结果页可选进入 `RebirthChoicePage` 或 `LivingLifePage`（`game.cpp:2492-2506`）。

---

## 7. GeneticHistoryPage（基因历史）

文件：`GeneticHistoryPage.cpp:27-162`。

| 控件 | 坐标 |
|---|---|
| `mBackButton` | `(-522,300)` |
| `mRefreshButton` | `(542,300)`，初始隐藏 |
| `mLeaderboardButton` | `(322,300)`，初始隐藏；硬核退出模式下不添加 |

绘制：

- 详情列表从 `(0,300)` 开始向下绘制（`drawFitnessScoreDetails(pos, mSkip)`，`:101-103`）。
- 可滚动时在 `(570,0)` 显示 `scrollTip`（`:92-110`）。

行为：

- 10 秒刷新节流；`refresh` 拉取 `triggerFitnessScoreDetailsUpdate`。
- 排行榜按钮打开 `fitnessServerURL?action=show_leaderboard`（AHAP 用 `ahapFitnessServerURL`）。
- 上下方向键滚动列表。

---

## 8. ServicesPage（外部服务）

文件：`ServicesPage.cpp:26-200`。

| 控件 | 坐标 |
|---|---|
| `mChallengeField` | `(0,0)`，16 字符，标签 `serviceChallengeField` |
| `mCopyEmailButton` | `(0,188)` |
| `mViewEmailButton` | `(-250,188)` |
| `mPasteButton` | `(0,60)` |
| `mCopyHashButton` | `(0,-188)`，初始隐藏 |
| `mBackButton` | `(-542,-280)` |

绘制（`:141-196`）：

- 邮箱行：标签在 `(-400,128)` 右对齐，值在 `(-384,128)` 左对齐；隐藏时显示 `xxxxxxxxxxxxxxxxxxxxx`。
- 哈希行：标签在 `(-400,-128)` 右对齐，值在 `(-384,-128)` 左对齐。
- 哈希 = `hmac_sha1(accountKey, challenge)`，挑战为空时隐藏复制按钮。

---

## 9. RebirthChoicePage（死亡后选择）

文件：`RebirthChoicePage.cpp:30-160`。

| 控件 | 坐标 | 条件 |
|---|---|---|
| `mQuitButton` | `(-150,-128)` | 非硬核退出模式 |
| `mReviewButton` | `(150,64)` | 非硬核 |
| `mRebornButton` | `(150,-128)`；硬核下改为 `(0,-200)` | 始终 |
| `mGenesButton` | `(-300,64)` | 非硬核 |
| `mTutorialButton` | `(522,300)` | 非硬核 |
| `mMenuButton` | `(-522,300)` | 非硬核 |
| `mFriendsButton` | `(-360,0)` | 仅硬核模式，未添加组件（预留） |

绘制：

- 非硬核：`drawTokenMessage(0,200)`，`drawFitnessScore(0,304)`（`:140-147`）。
- 硬核：`kioskMessage` 于 `(0,300)`，操作说明图于 `(360,-225)`（`:128-151`）。
- `reviewPosted` 为真时按钮文案改为 `updateReviewButton`。

---

## 10. AHAPSettingsPage（AHAP 报名）

文件：`AHAPSettingsPage.cpp:27-230`。

| 控件 | 坐标 |
|---|---|
| `mGithubAccountNameField` | `(200,120)`，10 字符，标签 `githubAccountName` |
| `mPaypalEmailField` | `(200,-20)`，10 字符，标签 `paypalEmail` |
| `mContentLeaderVoteField` | `(200,-160)`，10 字符，标签 `contentLeaderVote` |
| `mPasteGithubButton` | `(200,60)` |
| `mPastePaypalButton` | `(200,-80)` |
| `mPasteLeaderButton` | `(200,-220)` |
| `mBackButton` | `(-526,-280)` |
| `mPostButton` | `(526,-280)`，`voteButton`，tooltip `postAHAPSettingsTip` |

绘制：

- `contentLeaderExplain` 与当前 leader 的 GitHub 名（`mCurrentLeaderGithub`）在 `:214-217` 附近绘制。
- 提交走 `submit_ahap_settings`，成功后 `back`。

---

## 11. AHAPResultPage（AHAP 通关）

文件：`AHAPResultPage.cpp:22-114`。

| 控件 | 坐标 |
|---|---|
| `mCopyAccountURLButton` | `(0,64)` |
| `mSteamKeyField` | `(0,-64)`，15 字符，强制大写，标签 `steamKey`，内容隐藏 |
| `mCopySteamKeyButton` | `(0,-128)` |
| `mOKButton` | `(0,-300)`，`okay` |

绘制：

- `youWin` 于复制按钮 `y += 200`（`:98-102`）。
- `ahapAccess` 于复制按钮 `y += 64`（`:105-109`）。

行为：复制账号 URL / Steam key；`OK` 关闭音乐并 `done`。

---

## 12. 消息/更新类页面

### 12.1 FinalMessagePage
`FinalMessagePage.cpp:74-88`：主文案 `(0,100)`，副文案 `(0,-100)`。用于 `manualRestartMessage`、更新失败等。

### 12.2 LoadingPage
`LoadingPage.cpp:19-52`：
- `LOADING` 于 `(0,0)`。
- 阶段名于 `(0,-100)`。
- 进度条外框 `(-100,-220)-(100,-200)`，内框 `(-98,-218)-(98,-202)`，填充 `0.8` 灰。

### 12.3 ExtendedMessagePage
`ExtendedMessagePage.cpp:67-81`：主文案 `(0,200)`，副文案 `(0,50)`，`OK` 关闭。

### 12.4 AutoUpdatePage
`AutoUpdatePage.cpp:19-70`：
- 文案 `(0,100)`，key 由进度决定：`downloadingUpdate(AHAP)` / `applyingUpdate(AHAP)`。
- 进度条 `(-100,-10)-(100,10)`，内框 `(-98,-8)-(98,8)`。

### 12.5 ServerActionPage
`ServerActionPage.cpp`：无独立布局，作为 `submit_*` 请求基类；通过 `setStatus` / 等待图标显示进度，结果由子类读取。

---

## 13. 页面级信号总表

| 页面 | 信号 | 去向 |
|---|---|---|
| ExistingAccountPage | `quit` / `settings` / `friends` / `genes` / `review` / `poll` / `services` / `ahapSettings` / `tutorial` / `relaunchFailed` | 见跳转图 |
| SettingsPage | `back` / `editAccount` / `relaunchFailed` | 登录页 / FinalMessage |
| TwinPage | `cancel` / `done` | RebirthChoice / 登录页 / LivingLife |
| ReviewPage | `back` | 登录页 |
| PollPage | `done` | RebirthChoice / LivingLife |
| GeneticHistoryPage | `done` | 登录页 |
| ServicesPage | `back` | 登录页 |
| AHAPSettingsPage | `back` | 登录页 |
| AHAPResultPage | `done` | 登录页 |
| LivingLifePage | `died` / `disconnect` / `rodeRocket` / `loginFailed` / `versionMismatch` / `serverFull` / `serverShutdown` / `serverUpdate` / `loadFailure` / `twinCancel` / `connectionFailed` / `reconnectFailed` / `noLifeTokens` | 见跳转图 |
| AutoUpdatePage | `updateDone` / `failed` / `writeError` / `relaunchFailed` | Loading / FinalMessage |

---

## 14. 复刻检查清单

- [ ] 登录页 22 个控件的坐标与显隐条件
- [ ] 设置页 17 个控件 + 5 个标签 + 目标 FPS/当前 FPS 两行
- [ ] 双人码页 4 项人数选择与 `sameFam` 解释
- [ ] 评测页 800×320 文本域、5000 字上限、拼写按钮
- [ ] 投票页动态答案行高 `30*questionLines`
- [ ] 基因页 10 秒刷新节流与滚动
- [ ] 服务页 HMAC 哈希链路
- [ ] 死亡页硬核/非硬核两套布局
- [ ] AHAP 两页
- [ ] 所有状态的底部 `(0,-300)` 文案与顶部 `(0,310)` 等待图标
