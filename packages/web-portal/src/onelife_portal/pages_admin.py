"""Self-contained interactive HTML page for /admin."""

from __future__ import annotations

from onelife_portal.pages_admin_scripts import ADMIN_SCRIPT
from onelife_portal.pages_portal_i18n import render_top_nav
from onelife_portal.pages_styles import BASE_CSS

_ADMIN_NAV: str = render_top_nav("/admin")

ADMIN_HTML: str = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>OneLife 管理员控制台</title>
  <style>{BASE_CSS}</style>
</head>
<body>
<div class="page-wrap">
  {_ADMIN_NAV}
  <h1>OneLife 管理员后台 (/admin)</h1>
  <div class="card">
    <h2>管理员登录</h2>
    <div class="row">
      <input id="admId" placeholder="管理员邮箱或灵魂ID">
      <input id="admKey" type="password" placeholder="管理员密钥">
      <button onclick="admLogin()">登录</button>
      <button onclick="admLogout()">退出</button>
      <button onclick="loadAll(true)">刷新状态</button>
    </div>
    <div id="ov" class="msg">请先登录管理员账号</div>
  </div>
  <div class="card">
    <h2>账号管理</h2>
    <div class="row" style="margin-bottom:8px">
      <input id="newEmail" placeholder="邮箱">
      <input id="newKey" type="password" placeholder="初始密钥">
      <select id="newRole">
        <option value="player">玩家 (player)</option>
        <option value="admin">管理员 (admin)</option>
      </select>
      <select id="newStatus">
        <option value="active">正常 (active)</option>
        <option value="disabled">停用 (disabled)</option>
        <option value="banned">封禁 (banned)</option>
      </select>
      <input id="newSoulId" placeholder="灵魂ID（可选）">
      <input id="newNote" placeholder="备注（可选）">
      <button onclick="createAccount()">创建账号</button>
    </div>
    <div id="acctMsg" class="msg"></div>
    <div class="table-wrap">
      <table id="acctTbl">
        <thead><tr><th>邮箱</th><th>角色</th><th>灵魂ID</th>
        <th>状态</th><th>备注</th><th>操作</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
  <div class="card">
    <h2>在线签发激活码</h2>
    <div class="row">
      <input id="issueEmail" placeholder="目标玩家邮箱">
      <button onclick="issueActivationToken()">签发激活码</button>
      <button onclick="loadActivationTokens(true)">刷新令牌列表</button>
    </div>
    <div id="issuedTokMsg" class="msg"></div>
    <div class="table-wrap">
      <table id="tokTbl">
        <thead><tr><th>目标邮箱</th><th>令牌摘要</th><th>剩余秒数</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
  <div class="card">
    <h2>门户模块管理</h2>
    <div class="row">
      <button onclick="addModuleRow()">新增模块</button>
      <button onclick="savePortalModules()">保存模块配置</button>
    </div>
    <div id="modMsg" class="msg"></div>
    <div id="modList"></div>
  </div>
  <div class="card">
    <h2>备份状态</h2>
    <div id="backupBox" class="muted">登录后查看备份状态</div>
  </div>
  <div class="card">
    <h2>审计日志</h2>
    <div class="table-wrap">
      <table id="audTbl">
        <thead><tr><th>时间</th><th>类型</th><th>内容</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
</div>
{ADMIN_SCRIPT}</body>
</html>
"""
