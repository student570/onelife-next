"""Self-contained HTML pages for /portal, /activate, and /admin."""

from __future__ import annotations

PORTAL_HTML: str = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 玩家灵魂门户</title></head>
<body>
  <h1>OneLife 玩家灵魂门户 (/portal)</h1>
  <p>排行榜：长寿榜 (longevity) / 常青榜 (evergreen) / 羁绊榜 (bonds) 与生平检索。</p>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    window.__PORTAL_BASE__ = BASE;
  </script>
</body>
</html>
"""

ACTIVATE_HTML: str = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 白名单账号激活</title></head>
<body>
  <h1>OneLife 白名单激活 (/activate)</h1>
  <p>请使用一次性激活令牌绑定您的灵魂 ID。</p>
</body>
</html>
"""

ADMIN_HTML: str = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 管理员控制台</title></head>
<body>
  <h1>OneLife 管理员后台 (/admin)</h1>
  <p>仅限管理员会话 (ol_admin_sess) 访问。</p>
</body>
</html>
"""
