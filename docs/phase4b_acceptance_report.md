# Phase 4B 验收报告与生产发布操作手册（含 Phase 4B.5 定向加固）

> **阶段状态**: 已完成全部 P0/P1 定向修复并通过全量门控（待最终人工复查结项）
> **交付范围**: 多平台导出预设 `client/export_presets.cfg`、隔离工作区构建与清单脚本 `scripts/build_release.py`、PCK v2 目录表解析与预检模块 `scripts/release_verify.py`、自动化验收测试 `tests/integration/test_phase4b_release_packaging.py`

---

## 一、从零到上线发布命令流（Runbook）

### 1. 编译客户端与服务端资产（只读消费外部三仓）
```bash
uv run onelife-compile --data-dir ../OneLifeData7 --out-dir dist/assets/v441
```

### 2. 启动权威服务端（与 `world_data.sqlite` / `accounts.tsv` 隔离在服务端目录）
```bash
uv run python -m onelife_server.cli \
  --world dist/assets/v441/server_world.msgpack \
  --db data/world.sqlite \
  --accounts-tsv data/accounts.tsv \
  --ws-host 0.0.0.0 --ws-port 8005 \
  --admin-host 127.0.0.1 --admin-port 8006 \
  --data-version 441
```

### 3. 暂存客户端纯洁资产 + 预检 + 生成清单与校验和
```bash
uv run python scripts/build_release.py \
  --version 0.4.0 \
  --stage-from dist/assets/v441 \
  --assets-dir dist/client_assets/v441 \
  --output-dir dist/release/v0.4.0/assets \
  --check-only \
  --archive
```

### 4. 导出多平台客户端（自动隔离临时工作区 + 注入 `importer="keep"` + `--import` + PCK v2 校验）
```bash
# Linux/X11 (x86_64)
uv run python scripts/build_release.py \
  --version 0.4.0 \
  --assets-dir dist/client_assets/v441 \
  --output-dir dist/release/v0.4.0/linux \
  --preset "Linux/X11" \
  --export --archive

# Windows Desktop (x86_64)
uv run python scripts/build_release.py \
  --version 0.4.0 \
  --assets-dir dist/client_assets/v441 \
  --output-dir dist/release/v0.4.0/windows \
  --preset "Windows Desktop" \
  --export --archive
```
> 说明：`prepare_export_workspace()` 会在 `tempfile.TemporaryDirectory()` 中隔离复制 `client/`（物理排除 `addons/onelife_tools`、`tests`、`assets`、`.godot`），注入 `assets/` 并为全部 `.png`/`.wav`/`.ogg` 生成 `[remap]\n\nimporter="keep"\n` sidecar；所有传给 Godot 的路径均 `.resolve()` 为绝对路径，原始 `client/` 全程零修改。

### 5. Cloudflare R2 分平台桶目录约定
`release_manifest.json` 按平台/用途生成互不覆盖的 `r2_prefix`：
- **Linux/X11**: `releases/<release_version>/linux-x86_64/`
  - `releases/0.4.0/linux-x86_64/OneLifeNext-0.4.0.x86_64`
  - `releases/0.4.0/linux-x86_64/OneLifeNext-0.4.0.pck`
  - `releases/0.4.0/linux-x86_64/OneLifeNext-0.4.0-linux-x86_64.tar.gz`
  - `releases/0.4.0/linux-x86_64/release_manifest.json` & `SHA256SUMS.txt`
- **Windows Desktop**: `releases/<release_version>/windows-x86_64/`
  - `releases/0.4.0/windows-x86_64/OneLifeNext-0.4.0.exe`
  - `releases/0.4.0/windows-x86_64/OneLifeNext-0.4.0.pck`
  - `releases/0.4.0/windows-x86_64/OneLifeNext-0.4.0-windows-x86_64.zip`
  - `releases/0.4.0/windows-x86_64/release_manifest.json` & `SHA256SUMS.txt`
- **纯资产预检归档**: `releases/<release_version>/assets/`

---

## 二、`export_presets.cfg` 过滤规则与本机导出模板状态

| 预设名称 | 平台 / 架构 | 渲染器 / 主场景 | `include_filter` | `exclude_filter` |
| :--- | :--- | :--- | :--- | :--- |
| `Linux/X11` | `Linux` / `x86_64` | `GL Compatibility` / `res://scenes/main.tscn` | `*.msgpack, *.png, *.wav, *.ogg` | `addons/onelife_tools/*, tests/*, *server_world*, *.md, *.py, *.sqlite*, *.tsv, .env, .env.*, *.db` |
| `Windows Desktop` | `Windows Desktop` / `x86_64` | `GL Compatibility` / `res://scenes/main.tscn` | `*.msgpack, *.png, *.wav, *.ogg` | `addons/onelife_tools/*, tests/*, *server_world*, *.md, *.py, *.sqlite*, *.tsv, .env, .env.*, *.db` |

- **本机导出模板状态**：当前 VM `~/.local/share/godot/export_templates/` 为空（未安装 `4.3.stable` 模板）。`--export` 在模板缺失时返回退出码 `2` 并报告 `[EXPORT TEMPLATE ERROR]`；同时已通过 `--godot-bin` + `--templates-dir` Stub 集成测试完整验证隔离工作区、`importer="keep"`、绝对路径解析、`--import`、`--export-release`、PCK v2 目录表校验与 `--archive` 全链路闭环。

---

## 三、新增与改动文件清单（仓库相对路径与精确行数）

| 文件 | 行数 | 说明 |
| :--- | :---: | :--- |
| `client/export_presets.cfg` | 53 | Godot 4.3 `Linux/X11` 与 `Windows Desktop` Release 导出预设（含 `.env` / `*.db` 排除） |
| `scripts/build_release.py` | 398 | 隔离工作区构建、`importer="keep"` sidecar、`--import` + `--export`、分平台 R2 清单与 SHA256 |
| `scripts/release_verify.py` | 259 | 预设/绝对路径/架构校验、敏感文件扫描、动画/目录版本校验、Godot 4 PCK v2 二进制目录表解析器 |
| `tests/integration/test_phase4b_release_packaging.py` | 533 | 12 项自动化测试：PCK v2 反假绿/剥离/泄漏检测、隔离工作区、Stub 全链路 `--export`、互斥/重叠/同目录防护 |

---

## 四、全量门控实测输出

- `uv run ruff check .`: `All checks passed!`（0 errors）
- `uv run ruff format --check .`: `120 files already formatted`
- `uv run basedpyright`: `0 errors, 0 warnings, 0 notes`
- `uv run pytest -q -rs --tb=short`: `322 passed in 88.09s`（0 failed, 0 skipped）
- `uv run python scripts/check_loc.py`: `scripts/build_release.py`（398 行）与 `scripts/release_verify.py`（259 行）均 `<= 400` 行，零新增告警
- 外部三仓状态：`git -C ../OneLife status -s`、`git -C ../OneLifeData7 status -s`、`git -C ../minorGems status -s` 均为空
