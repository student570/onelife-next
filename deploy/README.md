# OneLife-Next 公网开服操作手册（Cloudflare Tunnel 方案）

本方案无需在云服务器防火墙开放 `80`/`443` 或 `8005`/`8008`/`8009` 端口：所有服务端仅监听 `127.0.0.1`，通过 `cloudflared` 出站隧道加密接入 Cloudflare，并绑定高熵随机二级域名对外提供 `wss://` 服务。

---

## 1. 服务端与白名单初始化

1. 准备运行用户、目录与已编译世界资产（`/opt/onelife-next/dist/assets/v441/server_world.msgpack`）：

```bash
sudo useradd --system --create-home --shell /usr/sbin/nologin onelife || true
sudo mkdir -p /opt/onelife-next/data/backups
sudo chown -R onelife:onelife /opt/onelife-next
```

2. 创建 7 列白名单账号表 `/opt/onelife-next/data/accounts.tsv`（`chmod 600`）与管理令牌 `/opt/onelife-next/data/admin.token`（`chmod 600`）：

```bash
sudo cp /opt/onelife-next/examples/accounts.tsv.example /opt/onelife-next/data/accounts.tsv
# 使用 `openssl rand -base64 18` 为每位玩家生成独立密钥并填入第 2 列 pure_key
sudo chown onelife:onelife /opt/onelife-next/data/accounts.tsv
sudo chmod 600 /opt/onelife-next/data/accounts.tsv

openssl rand -hex 32 | sudo tee /opt/onelife-next/data/admin.token >/dev/null
sudo chown onelife:onelife /opt/onelife-next/data/admin.token
sudo chmod 600 /opt/onelife-next/data/admin.token
```

3. （可选）创建 R2 备份配置 `/opt/onelife-next/data/r2_backup.json`（`chmod 600`，零环境变量）：

```json
{
  "endpoint_url": "https://<ACCOUNT_ID>.r2.cloudflarestorage.com",
  "bucket": "onelife-backups",
  "access_key_id": "<R2_ACCESS_KEY_ID>",
  "secret_access_key": "<R2_SECRET_ACCESS_KEY>",
  "region": "auto",
  "prefix": "prod-world/",
  "db_path": "/opt/onelife-next/data/world.sqlite",
  "status_path": "/opt/onelife-next/data/r2_backup_status.json",
  "keep_latest": 24
}
```

```bash
sudo chown onelife:onelife /opt/onelife-next/data/r2_backup.json
sudo chmod 600 /opt/onelife-next/data/r2_backup.json
```

4. 安装并启动 `onelife-server` 与 `onelife-backup.timer`（编辑 `onelife-server.service` 替换 `REPLACE_WITH_ADMIN_TOKEN`）：

```bash
sudo cp /opt/onelife-next/deploy/systemd/onelife-server.service /etc/systemd/system/
sudo cp /opt/onelife-next/deploy/systemd/onelife-portal.service /etc/systemd/system/
sudo cp /opt/onelife-next/deploy/systemd/onelife-backup.service /etc/systemd/system/
sudo cp /opt/onelife-next/deploy/systemd/onelife-backup.timer /etc/systemd/system/

sudo systemctl daemon-reload
sudo systemctl enable --now onelife-server.service
sudo systemctl enable --now onelife-backup.timer
# 如需本机维护查看榜单/后台，再按需启用（仅监听 127.0.0.1:8009，不暴露公网）：
# sudo systemctl enable --now onelife-portal.service
```

5. 本机健康检查验收：

```bash
curl -s http://127.0.0.1:8008/health
```

---

## 2. 接入 Cloudflare Tunnel（无需开 `80`/`443`）

1. 云主机防火墙仅保留 SSH（如 `22/tcp`），**无需放行任何 Web/WS 入站端口**。
2. 登录 **Cloudflare Zero Trust -> Networks -> Tunnels**，新建一个 Tunnel。
3. 复制控制台提供的安装命令并在云主机执行，直至 Tunnel 状态变为 **Healthy**：

```bash
sudo cloudflared service install <TUNNEL_TOKEN>
sudo systemctl status cloudflared
```

---

## 3. 绑定随机二级域名

1. 生成高熵随机前缀（避免被公网扫描器探测）：

```bash
WS_SUBDOMAIN="ws-$(openssl rand -hex 12)"
echo "${WS_SUBDOMAIN}.你的域名.com"
```

2. 在该 Tunnel 的 **Public Hostname** 中新增一条规则：
   - **Subdomain / Domain**：`ws-<随机HEX>` `.` `你的域名.com`
   - **Service Type**：`HTTP`
   - **URL**：`127.0.0.1:8005`
3. Cloudflare 会自动在边缘节点终止 TLS 并透传 WebSocket，客户端直接通过 `wss://ws-<随机HEX>.你的域名.com` 连接（无需路径剥离）。

---

## 4. 导出带默认地址的客户端并上传 R2

在装有 Godot 4.3 与导出模板的机器上，注入默认 `wss://` 端点导出双端安装包：

```bash
# 1. 暂存客户端纯洁资产
uv run python scripts/build_release.py \
  --version 0.4.0 \
  --stage-from dist/assets/v441 \
  --assets-dir dist/client_assets/v441 \
  --output-dir dist/release/v0.4.0/assets \
  --check-only

# 2. 导出 Linux/X11 客户端
uv run python scripts/build_release.py \
  --version 0.4.0 \
  --assets-dir dist/client_assets/v441 \
  --output-dir dist/release/v0.4.0/linux \
  --preset "Linux/X11" \
  --default-ws-url "wss://ws-<随机HEX>.你的域名.com" \
  --export --archive

# 3. 导出 Windows Desktop 客户端
uv run python scripts/build_release.py \
  --version 0.4.0 \
  --assets-dir dist/client_assets/v441 \
  --output-dir dist/release/v0.4.0/windows \
  --preset "Windows Desktop" \
  --default-ws-url "wss://ws-<随机HEX>.你的域名.com" \
  --export --archive
```

按各平台输出目录下的 `release_manifest.json`（其中 `artifacts[].r2_key` 已约定好目标路径）与 `SHA256SUMS.txt`，将压缩包上传至 Cloudflare R2 分发给玩家。

### 日常运维与排障

```bash
# 启停服务端（SIGTERM 会触发 SQLite WAL 安全刷盘）
sudo systemctl restart onelife-server.service
sudo systemctl stop onelife-server.service

# 实时查看日志
sudo journalctl -u onelife-server.service -f
sudo journalctl -u onelife-backup.service -n 50 --no-pager

# 增删账号：直接编辑 /opt/onelife-next/data/accounts.tsv（服务端自动热重载）
# - 新增玩家：追加一行 7 列记录（status 填 active）
# - 封禁玩家：将第 4 列 status 改为 banned 或删除该行
```
