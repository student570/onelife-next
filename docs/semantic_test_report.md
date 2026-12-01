# Phase 1《语义与工程门控验收报告》

## 1. 静态质量与类型安全门控总览

| 检查项 | 执行命令 | 实测结果 |
| --- | --- | --- |
| **Ruff 代码规范检查** | `uv run ruff check .` | **通过**（`All checks passed!`） |
| **Ruff 格式化检查** | `uv run ruff format --check .` | **通过**（`31 files already formatted`） |
| **BasedPyright 严格类型检查** | `uv run basedpyright` | **通过**（`0 errors, 0 warnings, 0 notes`，`typeCheckingMode = "strict"`） |
| **单文件行数门槛检查** | `uv run python scripts/check_loc.py` | **非阻断通过**：仅 `objects_parser.py` 为 `468` 行（处于 `400–500` 审查区间，其余全部 `<= 400` 行） |
| **Pytest 全量测试** | `uv run pytest -v` | **通过**（`13 passed in 7.55s`） |

---

## 2. 协议线格式与黄金夹具测试（`packages/schema` & `tests/golden/`）

| 用例名 | 所属文件 | 验证内容 | 结果 |
| --- | --- | --- | --- |
| `test_map_based_tagged_wire_format_no_array_like` | [test_schema_wire.py](file:///home/antigravity/student570/onelife-next/packages/schema/tests/test_schema_wire.py) | 断言编码后为 MessagePack Map（非 Array），含字符串鉴别字段 `"t"` | **PASSED** |
| `test_unknown_fields_ignored_for_forward_compatibility` | [test_schema_wire.py](file:///home/antigravity/student570/onelife-next/packages/schema/tests/test_schema_wire.py) | 注入未知未来字段 `future_v450_hint`，确认解码器安全忽略实现前向兼容 | **PASSED** |
| `test_int64_and_float64_bounds_enforced` | [test_schema_wire.py](file:///home/antigravity/student570/onelife-next/packages/schema/tests/test_schema_wire.py) | 验证 signed int64 (`-2^63..2^63-1`) 边界与越界拒绝、非有限 `NaN` float64 拒绝 | **PASSED** |
| `test_golden_fixtures_round_trip_semantic_equality` | [test_schema_wire.py](file:///home/antigravity/student570/onelife-next/packages/schema/tests/test_schema_wire.py) | 全量 20 个客户端/服务端协议消息编码->解码->重编码语义完全等价 | **PASSED** |
| `test_gdscript_codegen_contains_all_tags` | [test_schema_wire.py](file:///home/antigravity/student570/onelife-next/packages/schema/tests/test_schema_wire.py) | GDScript 生成器输出 `"t"` 鉴别键及完整 Tag 表 | **PASSED** |
| `test_golden_msgpack_fixtures_match_schema_round_trip` | [test_protocol_fixtures.py](file:///home/antigravity/student570/onelife-next/tests/golden/test_protocol_fixtures.py) | 校验已落盘的 20 份 `tests/golden/fixtures/*.msgpack` 均满足 Map-tag 语义等价 | **PASSED** |
| `test_generated_gdscript_constants_in_sync` | [test_protocol_fixtures.py](file:///home/antigravity/student570/onelife-next/tests/golden/test_protocol_fixtures.py) | 验证 GDScript 协议常量与 `protocol.py` 同步 | **PASSED** |

---

## 3. C++ 语义对齐测试（Semantic Parity Tests）

位于 [test_semantic_parity.py](file:///home/antigravity/student570/onelife-next/packages/asset-compiler/tests/test_semantic_parity.py)，直接加载真实 `../OneLifeData7` 资产并逐项对照旧版 C++ 源码行号校验语义：

| 语义维度 | 测试用例 | 外部 C++ 溯源依据 | 实测验证点 | 结果 |
| --- | --- | --- | --- | --- |
| **`lastUse` (`_LA`/`_LT`/`_L`) 与使用次数耗尽分支** | `test_last_use_la_lt_and_legacy_l_countdown` | [transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L114-L124)、[objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L2345-L2428) | `0_30_L.txt`（家养醋栗灌木 `numUses=6`）生成 5 个 `useDummy`，从满使用递减至末个 dummy `5023` 后耗尽为 `279`；并校验 `1121_-1_LA.txt` `_LA` 标志 | **PASSED** |
| **`reverseUseActor` 与 `reverseUseTarget`** | `test_reverse_use_actor_and_reverse_use_target` | [transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L962-L1161)、[transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L1357-L1386) | `1300_1287.txt` 原记录按 C++ 规则移除并生成反向递增链 `dummy[0]->...->1300`；`-1_3128.txt` 映射 `newTarget` 至 `3132.use_dummy_ids[0]` | **PASSED** |
| **`-1` / `-2` 哨兵 ID 语义** | `test_sentinel_ids_minus_one_and_minus_two` | [transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L165-L167)、[transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L1920-L1965) | `-1_1006.txt` 正数自动衰减、` -1_1011.txt` 负数 `epochAutoDecay=1`、`-2_141.txt` 通用玩家触发行为 | **PASSED** |
| **`Category` / `Pattern` 展开与优先级** | `test_category_pattern_expansion_and_override_priority` | [transitionBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/transitionBank.cpp#L388-L708) | 具体手写转变覆盖父类转变、先列父类别覆盖后列父类别、`pattern` 集合按索引同步展开 | **PASSED** |
| **容器槽位与嵌套属性** | `test_container_slots_and_nesting_attributes` | [objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L1156-L1170)、[objectBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/objectBank.cpp#L1531-L1585) | `1521` 轨道推车 `8` 槽/`slotSize=2.0`/截断 `parent=` 兜底 `-1`；`292` 篮子与 `31` 浆果 `containable`/`containSize` | **PASSED** |
| **`multiplicativeBlend` 白底与 `sprites_hd` 回退** | `test_multiplicative_blend_and_sprites_hd_fallback` | [spriteBank.cpp](file:///home/antigravity/student570/OneLife/gameSource/spriteBank.cpp#L191-L230)、[restyle_world.py](file:///home/antigravity/student570/OneLifeData7/art/restyle_world.py#L147-L170) | 414 张 `multiplicativeBlend=1` 精灵 `alpha < 24` 区域全部严格为 `(255,255,255)`；验证 `sprites_hd` 优先与 `.tga` 自动回退 | **PASSED** |

---

## 4. 阶段范围合规确认
* **Phase 2 (`packages/server`)、Phase 3 (`client/`)、Phase 4 (`packages/web-portal` / `packages/analytics`)**：均严格保持未编写业务代码状态。
* 现已暂停等待人工审核上述两份报告后放行进入 **Phase 2**。
