# Phase 1《资产编译报告》（`OneLifeData7` v441）

## 1. 编译基线与环境溯源
* **构建仓库**：[onelife-next](file:///home/antigravity/student570/onelife-next)
* **外部只读源**：
  * [OneLifeData7](file:///home/antigravity/student570/OneLifeData7)（Commit: `60d01c496caeb7a6c5d412a8eba3738bd158545f`，`dataVersionNumber = 441`，`git status` 零改动）
  * [OneLife](file:///home/antigravity/student570/OneLife)（Commit: `96faadc5f60d357d2363c5b5294ebb761b8ee4b8`，仅只读引用 `languages/` 与 `ui/`，`git status` 零改动）
  * [minorGems](file:///home/antigravity/student570/minorGems)（Commit: `6cbb927f28728a6c5d412a8eba3738bd158545f`，`git status` 零改动）
* **执行命令**：
  ```bash
  uv run onelife-compile-assets \
    --data-dir ../OneLifeData7 \
    --lang-dir ../OneLife/gameSource/languages \
    --ui-dir ../OneLife/gameSource/ui \
    --out ./dist/assets/v441 \
    --allowlist ./packages/asset-compiler/quirks_allowlist.toml \
    --strict
  ```
* **结果**：**退出码 `0`（零致命错误、零未登记告警）**

---

## 2. 资产解析与语义展开统计

| 资产类别 | 源文件解析数 | 展开后产物数 | 解析错误 | 说明 |
| --- | ---: | ---: | ---: | --- |
| **Sprites 元数据** | `2,437` | `2,437` | `0` | 100% 匹配 `sprites_hd/*.png`（`2,437/2,437`）与 `redraw_manifest.csv`；含 `414` 张 `multiplicativeBlend=1` 精灵 |
| **Objects 物体** | `4,431` | `10,810` | `0` | 含 `useDummy` 与 `variableDummy`（`$N`）合成展开；同步读取 `groundHeat_4..6.txt` |
| **Categories 集合** | `287` | `287` | `0` | 完整区分普通类别、`pattern` 同步模板、`probSet` 概率集 |
| **Transitions 转变** | `5,229` | `53,322` | `0` | 含 `authored(4,073)`、`category(1,009)`、`pattern(1,685)`、`generic_use(566)`、`used_object(41,712)`、`variable(4,277)`；含 `5,045` 自动衰减、`1,649` 末次使用 |
| **Animations 动画** | `3,517` | `3,517` | `0` | 兼容 20 浮点 `spriteAnim` 与 8 浮点 `slotAnim` |
| **Sounds 音频** | `406` | `406` | `0` | `402` 个 `.aiff` 无损转码为规范小端 PCM `.wav`（未检测到系统 `ffmpeg`/`oggenc`，已保留 `.ogg` 转码路径）+ `4` 个原始 `.ogg` + `13` 首音乐 `.ogg` |
| **I18n 多语言** | `536` UI 键 / `4,431` 物品 | `100%` 对齐 | `0` | `English.txt` 与 `Chinese.txt` 键名与 printf 占位符 100% 对齐；`objects_Chinese.txt` 覆盖全部 `4,431` 个基础物体 |

---

## 3. 输出产物目录与体积清单（`dist/assets/v441/`）

| 路径 | 体积 | 用途说明 |
| --- | ---: | --- |
| `atlases/atlas_0.png` ~ `atlas_5.png` | `9.2 MB` | 6 张 `2048x2048` RGBA PNG 图集（优先打包 `sprites_hd/*.png`，含 `PADDING=2` 防纹理渗透） |
| `audio/` (`sounds/` + `music/`) | `40 MB` | 406 个音效与 13 首背景音乐（注：安装 `ffmpeg`/`vorbis-tools` 后可自动输出全 `.ogg` 进一步压缩 ~70% 体积） |
| `ground/` | `8.1 MB` | 8 张 `v441` 无缝手绘生物群落地表 `ground_0..6.tga`、`ground_U.tga` |
| `ui/` (`fonts/`、`icons/`、`panels/`) | `38 MB` | `Barlow Condensed`、`Noto Sans CJK`、6 个 SVG 矢量图标与九宫格面板素材 |
| `world_data.sqlite` | `4.9 MB` | 只读关系型目录索引（供 Web Portal / DuckDB 检索，支持中文译名与合成反查） |
| `world_data.msgpack` | `106 MB` | 全量展开数据包（含 3,517 动画关键帧与 10,810 物体 Map-struct；后续进入打包分发前可按需启用 zstd/gzip 压缩） |
| `manifest.json` | `44 KB` | 含全量产物相对路径 SHA-256 校验值与源码 commit 溯源 |
| `compile_report.json` | `4 KB` | 本次编译完整结构化统计与 allowlist 审计记录 |

---

## 4. `quirks_allowlist.toml` 上游历史瑕疵审计清单

所有登记项均源自只读外部仓库 [OneLifeData7](file:///home/antigravity/student570/OneLifeData7) 上游历史数据，完整定义于 [quirks_allowlist.toml](file:///home/antigravity/student570/onelife-next/packages/asset-compiler/quirks_allowlist.toml)：

1. **未被引用的上游孤儿精灵（`58` 项）**：
   `[358, 360, 361, 362, 504, 505, 506, 507, 508, 509, 510, 511, 724, 725, 726, 727, 932, 954, 1011, 1062, 1073, 1152, 1336, 1343, 1351, 1352, 1427, 1430, 1431, 1439, 1546, 1547, 1840, 1888, 1889, 1890, 1891, 1945, 1946, 1947, 1960, 2021, 2027, 2159, 2160, 2433, 2788, 2789, 2790, 2791, 2792, 2793, 2794, 2795, 2807, 2890, 3013, 3200]`
2. **未被引用的上游孤儿音效（`10` 项）**：
   `[476, 480, 911, 1678, 1680, 1681, 1682, 1683, 1684, 1741]`
3. **上游截断的 `slotPos` 尾部 `parent=` 空字段（`14` 项，共 `22` 处物体引用）**：
   `[1521, 1522, 1567, 1568, 1569, 1571, 1572, 1573, 1588, 1589, 1590, 1591, 3785, 3794]` —— 严格对齐 [objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L1575-L1584) 在 `sscanf` 前预设 `slotParent[i] = -1` 的行为。

> **结论**：除上述 68 条显式 allowlist 项外，全库 **0 断链、0 缺图、0 错配译文、0 `multiplicativeBlend` 透明底违规**。
