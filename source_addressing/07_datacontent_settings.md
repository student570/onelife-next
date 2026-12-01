# 07 数据驱动内容设置（OneLifeData7/contentSettings）

`OneLifeData7/contentSettings/` 共 **45** 个 `.ini`。它们不是普通用户设置，而是**内容/玩法参数**，由客户端与服务器在 `useContentSettings()` 后读取。本文给出分类、格式、消费端与关键示例。

> 存储机制与读取 API 见 `06_settings_reference.md`。这些文件的路径由服务器/客户端启动时把 `SettingsManager` 目录切换到 `contentSettings` 决定。

---

## 1. 总体规律

| 规律 | 说明 |
|---|---|
| 一键一文件 | `emotionWords.ini` 对应 `SettingsManager::getSettingContents("emotionWords")` |
| 空白分词 | 大多数文件用空格/换行分隔，`getIntSettingMulti` / `getSetting` |
| 多行文本 | 每条一行，如 `emotionWords.ini`、`periodicPlacements.ini` |
| 单个标量 | 一行一个值，如 `tutorialEnabled.ini` = `1` |
| 对象 ID | 引用 `OneLifeData7/objects/` 中的对象编号 |
| 服务器/客户端共享 | 客户端只读其中一部分；世界生成类仅服务器读 |

---

## 2. 总表（45）

### 2.1 教程、表情与社交（客户端 + 服务器）

| 文件 | 值示例 | 消费端 | 作用 |
|---|---|---|---|
| `tutorialEnabled.ini` | `1` | 客户端 `ExistingAccountPage.cpp:250`、服务器 | 是否强制/提供教程 |
| `allowedEmotRange.ini` | `38` | 服务器 `server.cpp:28973` | 允许的表情最大索引 |
| `forbiddenEmots.ini` | `7 8 16 ...` | 服务器 `server.cpp:28977` | 禁用的表情索引列表 |
| `emotionWords.ini` | `/happy` 每行一个 | 客户端 `emotion.cpp:16` | 聊天触发表情的关键词 |
| `emotionObjects.ini` | 每行 7 个整数 | 客户端 `emotion.cpp:45` | 表情对应的眼/嘴/其他/脸/身/头/额外动画 |
| `ghostEmotionIndex.ini` | `39` | 服务器 `server.cpp:20024` | 见鬼表情索引 |
| `homeEmotionIndex.ini` | `19` | 服务器 `server.cpp:24429` | 回家表情 |
| `homesickEmotionIndex.ini` | `28` | 服务器 `server.cpp:24407` | 想家表情 |
| `killEmotionIndex.ini` | `16` | 服务器 `server.cpp:20007` | 击杀表情 |
| `refuseFoodEmotionIndex.ini` | `30` | 服务器 `server.cpp:19422` | 拒食表情 |
| `satisfiedEmotionIndex.ini` | `32` | 服务器 `server.cpp:20020` | 满足表情 |
| `starvingEmotionIndex.ini` | `31` | 服务器 `server.cpp:20017` | 饥饿表情 |
| `victimEmotionIndex.ini` | `15` | 服务器 `server.cpp:20010` | 受害者表情 |
| `victimTerrifiedEmotionIndex.ini` | `27` | 服务器 `server.cpp:20013` | 受害者惊恐表情 |

### 2.2 角色年龄/骨骼渲染

| 文件 | 值 | 消费端 | 作用 |
|---|---|---|---|
| `babyBodyDownFactor.ini` | `0.75` | `ageControl.cpp:27` | 婴儿身体下移比例 |
| `babyHeadDownFactor.ini` | `.54` | `ageControl.cpp:24` | 婴儿头部下移比例 |
| `oldHeadDownFactor.ini` | `0.35` | `ageControl.cpp:30` | 老年头部下移 |
| `oldHeadForwardFactor.ini` | `3` | `ageControl.cpp:33` | 老年头部前移 |
| `babyBones.ini` | `1920` | 服务器 `server.cpp:22750` | 婴儿死亡后“抱着的骨头”对象 ID |
| `babyBonesGround.ini` | `3053` | 服务器 `server.cpp:22870` | 婴儿死亡落地骨头对象 ID |
| `fullX.ini` | `3418` | 客户端 `LivingLifePage.cpp:3047` | “满 X”标记对象 ID |

> `ageControl.cpp` 在 `initAgeControl()` 内切换 contentSettings 读取这 4 个因子，用于把头部/身体按年龄偏移。

### 2.3 HUD / 领导徽章 / 石头

| 文件 | 值 | 消费端 | 作用 |
|---|---|---|---|
| `badgeObjects.ini` | 9 个对象 ID | `LivingLifePage.cpp:3033-3044` | 领导等级徽章（基础） |
| `badgeObjectsHalfX.ini` | 9 个 ID | 同上 | 半 X 徽章 |
| `badgeObjectsFullX.ini` | 9 个 ID | 同上 | 满 X 徽章 |
| `culvertStoneSprites.ini` | 8 个 sprite ID | `LivingLifePage.cpp:3371` | 涵洞石头贴图变体 |

三个 badge 文件按索引对应领导链等级；`LivingLifePage` 把三组都读入 `mLeadershipBadges[3]`。`fullX` 对象用于表示“满级”。

### 2.4 世界生成 / 生物群系（主要服务器）

| 文件 | 值示例 | 消费端 | 作用 |
|---|---|---|---|
| `barrierObjects.ini` | `3097 3101 ...` | `map.cpp:3353` | 不可穿越的屏障对象 |
| `biomeOrder.ini` | `1 0 2 3 6 5 4` | `map.cpp:4126` | 群系排列顺序 |
| `biomeWeights.ini` | `0.32 0.12 ...` | `map.cpp:4129` | 群系权重（与 order 对应） |
| `edgeObject.ini` | `366` | `map.cpp:3334` | 地图边缘对象 |
| `noCullItemList.ini` | 9 个对象 ID | `map.cpp:10360` | 永不剔除的物品 |
| `specialBiomes.ini` | `6 5 4` | `map.cpp:4169` | 特殊群系编号 |
| `specialBiomeBandOrder.ini` | `4 3 6 5` | `map.cpp:4200` | 特殊群系带顺序 |
| `specialBiomeBandThickness.ini` | `200` | `map.cpp:4196` | 带厚度 |
| `specialBiomeBandYCenter.ini` | `320 120 -80 -282` | `map.cpp:4236` | 每条带的 Y 中心 |
| `specialBiomeBandDefault.ini` | `3` | `map.cpp:4223` | 默认带编号 |
| `specialBiomeBandMode.ini` | 运行期设置 | `map.cpp:4190` | 带模式（主设置，不在 contentSettings） |
| `raceSpecialBiomes.ini` | `A 5 NAME C 6 NAME ...` | `specialBiomes.cpp:118` | 种族 → 特殊群系/坏群系名 |
| `specialBiomeSicknesses.ini` | `5 3259 19 ...` | `specialBiomes.cpp:148` | 群系 → 疾病对象 → 缓解索引（每 3 个一组） |
| `specialMapPlacements.ini` | `0_0_3112` 每行 | `map.cpp:4529` | 固定坐标放置（x_y_objectID） |
| `valleySpacing.ini` | `40` | `server.cpp:31766` | 山谷间距 |

### 2.5 火箭 / 周期事件

| 文件 | 值示例 | 消费端 | 作用 |
|---|---|---|---|
| `rocketObject.ini` | `4960` | 服务器 `server.cpp:19668` | 火箭对象 ID |
| `rocketLaunchLength.ini` | `38` | 服务器 `server.cpp:19671` | 发射时长（秒/参数） |
| `postRocketStatueObject.ini` | `5013` | 服务器 `server.cpp:19594` | 火箭后雕像对象 |
| `statueObject.ini` | `5013` | 服务器 | 普通雕像对象 |
| `periodicPlacements.ini` | 见下 | `periodicPlacements.cpp:114` | 周期事件（火箭/天灾） |

`periodicPlacements.ini` 每行：

```
<首次延迟秒> <间隔秒> <对象ID> <半径>#<广播消息>#<可选消息>
```

示例：

```
18000.0 0.0 4998 2000#ORBITAL ALIGNMENT WITH ANOTHER PLANET DETECTED.**ROCKET CONSTRUCTION LOCATION IDENTIFIED.
432000.0 172800.0 2466 2000#DARK NOSAJ HAS RISEN.**APOCALYPSE IS POSSIBLE.
```

### 2.6 其它

| 文件 | 值 | 消费端 | 作用 |
|---|---|---|---|
| `eveStartsHolding.ini` | `0` | 服务器 `server.cpp:11501` | 夏娃初始手持物（0 无） |

---

## 3. 关键文件详解

### 3.1 `emotionWords.ini` + `emotionObjects.ini`

客户端 `emotion.cpp`：

1. `getSettingContents("emotionWords")`，按 `\n` 分行，每行转大写作为触发词（`emotion.cpp:16-37`）。
2. `getSettingContents("emotionObjects")`，按 `\n` 分行，每行 7 个整数（`emotion.cpp:45-100`）：

```
eyeEmot mouthEmot otherEmot faceEmot bodyEmot headEmot extraAnimIndex
```

3. 行数可多于词数：多余行生成 `DUMMY*TRIGGER` 占位（不可输入），供服务器端额外表情索引使用。
4. 匹配规则：`strstr(upperSpeech, trigger) == upperSpeech` 且长度完全相等（`emotion.cpp:110-125`），即**整句必须等于触发词**。

### 3.2 `allowedEmotRange.ini` + `forbiddenEmots.ini`

服务器处理 `EMOT`：

```cpp
if( m.i <= getIntSetting("allowedEmotRange", 6) ) {
    forbidden = getIntSettingMulti("forbiddenEmots");
    if( forbidden->getElementIndex(m.i) == -1 ) { ...允许... }
}
```

- 即先限制最大索引，再用黑名单排除。
- 客户端不做此限制，只发送索引；最终由服务器裁决。

### 3.3 领导徽章三件套

`LivingLifePage.cpp:3033-3044`：

```cpp
const char *badgeSettingsNames[3] = { "badgeObjects",
                                      "badgeObjectsHalfX",
                                      "badgeObjectsFullX" };
useContentSettings();
for( int i=0; i<3; i++ ) {
    SimpleVector<int> *badgeSetting =
        SettingsManager::getIntSettingMulti( badgeSettingsNames[i] );
    mLeadershipBadges[i].push_back_other( badgeSetting );
}
mFullXObjectID = SettingsManager::getIntSetting( "fullX", 0 );
useMainSettings();
```

- 每个文件 9 个对象 ID，对应领导链 8 级 + 特殊。
- 绘制在角色头顶/身份区域，具体由 `mLeadershipBadges` 与 `fullX` 决定。

### 3.4 特殊群系带

`map.cpp:4160-4240`：

```cpp
specialBiomes     = getIntSettingMulti("specialBiomes");       // 如 6 5 4
bandOrder         = getIntSettingMulti("specialBiomeBandOrder");
bandThickness     = getIntSetting("specialBiomeBandThickness", 200);
bandDefault       = getIntSetting("specialBiomeBandDefault", 0);
bandYCenter       = getIntSettingMulti("specialBiomeBandYCenter"); // 320 120 -80 -282
bandMode          = getIntSetting("specialBiomeBandMode", 0);
```

- 生成水平带状特殊群系；`yCenter` 与 `order` 一一对应。
- `raceSpecialBiomes.ini` 每 3 个 token 一组：`种族字母 群系编号 坏群系显示名`；编号 `-1` 表示多语言种族。

### 3.5 固定放置

`specialMapPlacements.ini` 每行 `x_y_objectID`：

```
0_0_3112
1_0_4950
```

服务器在地图初始化时按坐标放置对象（`map.cpp:4529`）。

---

## 4. 客户端实际读取的 contentSettings（汇总）

| 键 | 读取点 | 用途 |
|---|---|---|
| `tutorialEnabled` | `ExistingAccountPage.cpp:250`、`RebirthChoicePage.cpp:177` | 教程按钮/强制教程 |
| `emotionWords` | `emotion.cpp:16` | 表情触发词 |
| `emotionObjects` | `emotion.cpp:45` | 表情动画参数 |
| `babyBodyDownFactor` | `ageControl.cpp:27` | 年龄渲染 |
| `babyHeadDownFactor` | `ageControl.cpp:24` | 年龄渲染 |
| `oldHeadDownFactor` | `ageControl.cpp:30` | 年龄渲染 |
| `oldHeadForwardFactor` | `ageControl.cpp:33` | 年龄渲染 |
| `badgeObjects` / `HalfX` / `FullX` | `LivingLifePage.cpp:3033` | 领导徽章 |
| `fullX` | `LivingLifePage.cpp:3047` | 满级标记 |
| `culvertStoneSprites` | `LivingLifePage.cpp:3371` | 涵洞石头贴图 |

其余 35 个主要/仅由服务器读取；客户端复刻时可只导入与 UI/渲染相关的 10 个键，但资产编译应保留全部 45 个文件以便服务器复刻。

---

## 5. 格式陷阱

1. **`getStringSetting` 只取第一个 token**：`eveStartsHolding` 是单值；多值必须用 `getIntSettingMulti` / `getSettingContents`。
2. **有些文件名像“开关”但内容是对象 ID**：`babyBones.ini` 是 `1920`，不是布尔。
3. **行尾注释不存在**：`#` 在 `periodicPlacements.ini` 中是**消息分隔符**，不是注释。
4. **`specialMapPlacements` 用下划线**，不是空格。
5. **大小写/空白**：`emotionWords` 每行以 `/` 开头，匹配时会转大写；不要给行加空格。
6. **服务器/客户端目录可能不同**：服务器读取自己的 `contentSettings` 副本；改数据后两边都要同步。

---

## 6. 复刻检查清单

- [ ] 45 个 `.ini` 全部进入资产编译清单
- [ ] 客户端 10 个 UI 相关键有强类型访问器
- [ ] 表情词/对象表按行解析，支持行数不等
- [ ] 领导徽章 3×9 + fullX
- [ ] 教程开关
- [ ] 年龄 4 因子
- [ ] 服务器群系/火箭/周期事件参数完整迁移
- [ ] `periodicPlacements` 的 `#` 消息解析
- [ ] `specialMapPlacements` 下划线解析
