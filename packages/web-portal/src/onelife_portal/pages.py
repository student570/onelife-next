"""Self-contained interactive HTML pages for /portal, /activate, and /admin."""

from __future__ import annotations

_BASE_CSS = """
body{font-family:system-ui,sans-serif;background:#1e1610;color:#f1e6d2;margin:0;padding:24px}
h1,h2{color:#d99b38;margin:0 0 12px}
.card{background:#2a1f17;border:1px solid #8a6223;border-radius:8px;padding:16px;margin-bottom:16px}
input,button{padding:6px 10px;border-radius:4px;border:1px solid #8a6223;
background:#16100c;color:#f1e6d2}
button{background:#8a6223;color:#fff;cursor:pointer}
button:hover{background:#b8822e}
table{width:100%;border-collapse:collapse;margin-top:8px}
th,td{border-bottom:1px solid #443326;padding:6px 8px;text-align:left;font-size:14px}
th{color:#d99b38}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.msg{margin-top:8px;color:#ffd759}
"""

PORTAL_HTML: str = f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 玩家灵魂门户</title><style>{_BASE_CSS}</style></head>
<body>
  <h1>OneLife 玩家灵魂门户 (/portal)</h1>
  <div class="card">
    <h2>玩家登录</h2>
    <div class="row">
      <input id="id" placeholder="邮箱或灵魂ID">
      <input id="key" type="password" placeholder="密钥">
      <button onclick="login()">登录</button>
      <button onclick="logout()">退出</button>
    </div>
    <div id="me" class="msg"></div>
  </div>
  <div class="card">
    <h2>排行榜</h2>
    <div class="row">
      <button onclick="loadBoards('longevity')">长寿榜</button>
      <button onclick="loadBoards('evergreen')">常青榜</button>
      <button onclick="loadBoards('bonds')">羁绊榜</button>
    </div>
    <table id="boardTbl"><thead></thead><tbody></tbody></table>
  </div>
  <div class="card">
    <h2>生平检索</h2>
    <div class="row">
      <input id="q" placeholder="角色名或灵魂ID">
      <button onclick="loadHistory(1)">查询</button>
    </div>
    <table id="histTbl">
      <thead><tr><th>生命ID</th><th>角色</th><th>灵魂</th>
      <th>享年</th><th>死因</th><th>坐标</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    let boardsCache = null;
    function clearNode(el) {{
      while (el.firstChild) el.removeChild(el.firstChild);
    }}
    function appendRow(parent, cells, tagName) {{
      const tr = document.createElement('tr');
      for (const val of cells) {{
        const cell = document.createElement(tagName || 'td');
        cell.textContent = val == null ? '' : String(val);
        tr.appendChild(cell);
      }}
      parent.appendChild(tr);
    }}
    async function api(p, opt) {{
      const r = await fetch(BASE + p, opt);
      let data = {{}};
      try {{
        data = await r.json();
      }} catch (_e) {{
        data = {{}};
      }}
      return [r.status, data];
    }}
    async function loadMe() {{
      const [s, d] = await api('/api/portal/me');
      document.getElementById('me').textContent = s === 200 ? JSON.stringify(d) : '未登录';
    }}
    async function login() {{
      const id = document.getElementById('id').value;
      const key = document.getElementById('key').value;
      const [s, d] = await api('/api/portal/login', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{identifier: id, key: key}})
      }});
      document.getElementById('me').textContent =
        s === 200 ? '登录成功' : (d.error || '登录失败');
      if (s === 200) loadMe();
    }}
    async function logout() {{
      await api('/api/portal/logout', {{method: 'POST'}});
      loadMe();
    }}
    async function loadBoards(tab) {{
      if (!boardsCache) {{
        const [s, d] = await api('/api/portal/leaderboards');
        if (s === 200) boardsCache = d;
      }}
      if (!boardsCache) return;
      const rows = boardsCache[tab] || [];
      const head = document.querySelector('#boardTbl thead');
      const body = document.querySelector('#boardTbl tbody');
      clearNode(head);
      clearNode(body);
      if (tab === 'bonds') {{
        appendRow(head, ['灵魂ID', '总羁绊', '金色', '伙伴'], 'th');
        for (const r of rows) {{
          appendRow(body, [r.soulId, r.formedCount, r.goldenCoupleCount, r.uniquePartners]);
        }}
      }} else {{
        appendRow(head, ['灵魂ID', '最高龄', '角色', '生命', '年数'], 'th');
        for (const r of rows) {{
          appendRow(body, [r.soulId, r.bestAge, r.bestLifeChar, r.totalLives, r.totalYears]);
        }}
      }}
    }}
    async function loadHistory(page) {{
      const q = encodeURIComponent(document.getElementById('q').value);
      const [s, d] = await api(`/api/portal/history?q=${{q}}&page=${{page}}`);
      if (s !== 200) return;
      const body = document.querySelector('#histTbl tbody');
      clearNode(body);
      for (const i of (d.items || [])) {{
        appendRow(body, [
          i.lifeId,
          i.characterName,
          i.soulId || '',
          i.age,
          i.cause,
          `(${{i.deathX}},${{i.deathY}})`
        ]);
      }}
    }}
    loadMe(); loadBoards('longevity'); loadHistory(1);
  </script>
</body>
</html>
"""

ACTIVATE_HTML: str = f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 白名单账号激活</title><style>{_BASE_CSS}</style></head>
<body>
  <h1>OneLife 白名单激活 (/activate)</h1>
  <div class="card">
    <div class="row">
      <input id="tok" placeholder="激活令牌 token">
      <input id="soul" placeholder="灵魂 ID">
      <input id="key" type="password" placeholder="设置登录密钥">
      <button onclick="activate()">激活绑定</button>
    </div>
    <div id="res" class="msg"></div>
  </div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    const hashParams = new URLSearchParams(location.hash.replace(/^#/, ''));
    const queryParams = new URLSearchParams(location.search);
    const urlTok = hashParams.get('token') || queryParams.get('token');
    if (urlTok) {{
      document.getElementById('tok').value = urlTok;
      if (window.history && window.history.replaceState) {{
        window.history.replaceState(null, '', location.pathname);
      }}
    }}
    async function activate() {{
      const r = await fetch(BASE + '/api/activate', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{
          token: document.getElementById('tok').value,
          soulId: document.getElementById('soul').value,
          key: document.getElementById('key').value
        }})
      }});
      let d = {{}};
      try {{
        d = await r.json();
      }} catch (_e) {{
        d = {{}};
      }}
      document.getElementById('res').textContent =
        r.ok ? '激活成功，可返回客户端登录' : ('失败: ' + (d.error || r.status));
    }}
  </script>
</body>
</html>
"""

ADMIN_HTML: str = f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 管理员控制台</title><style>{_BASE_CSS}</style></head>
<body>
  <h1>OneLife 管理员后台 (/admin)</h1>
  <div class="card">
    <h2>管理员登录</h2>
    <div class="row">
      <input id="admId" placeholder="管理员邮箱或灵魂ID">
      <input id="admKey" type="password" placeholder="管理员密钥">
      <button onclick="admLogin()">登录</button>
      <button onclick="admLogout()">退出</button>
      <button onclick="loadAll()">刷新状态</button>
    </div>
    <div id="ov" class="msg"></div>
  </div>
  <div class="card">
    <h2>账号管理</h2>
    <table id="acctTbl">
      <thead><tr><th>邮箱</th><th>角色</th><th>灵魂ID</th><th>状态</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <div class="card">
    <h2>审计日志</h2>
    <table id="audTbl">
      <thead><tr><th>时间</th><th>类型</th><th>内容</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    function clearNode(el) {{
      while (el.firstChild) el.removeChild(el.firstChild);
    }}
    function appendRow(parent, cells) {{
      const tr = document.createElement('tr');
      for (const val of cells) {{
        const td = document.createElement('td');
        td.textContent = val == null ? '' : String(val);
        tr.appendChild(td);
      }}
      parent.appendChild(tr);
    }}
    async function safeJson(r) {{
      try {{
        return await r.json();
      }} catch (_e) {{
        return {{}};
      }}
    }}
    async function admLogin() {{
      const r = await fetch(BASE + '/api/admin/login', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{
          identifier: document.getElementById('admId').value,
          key: document.getElementById('admKey').value
        }})
      }});
      const d = await safeJson(r);
      document.getElementById('ov').textContent =
        r.ok ? '管理员登录成功' : (d.error || '登录失败');
      if (r.ok) loadAll();
    }}
    async function admLogout() {{
      await fetch(BASE + '/api/admin/logout', {{method: 'POST'}});
      document.getElementById('ov').textContent = '已退出登录';
      clearNode(document.querySelector('#acctTbl tbody'));
      clearNode(document.querySelector('#audTbl tbody'));
    }}
    async function loadAll() {{
      const ov = await fetch(BASE + '/api/overview');
      if (ov.ok) document.getElementById('ov').textContent = JSON.stringify(await safeJson(ov));
      const ac = await fetch(BASE + '/api/accounts');
      if (ac.ok) {{
        const d = await safeJson(ac);
        const body = document.querySelector('#acctTbl tbody');
        clearNode(body);
        for (const a of (d.accounts || [])) {{
          appendRow(body, [a.email, a.role, a.soulId || '', a.status]);
        }}
      }}
      const au = await fetch(BASE + '/api/audit');
      if (au.ok) {{
        const d = await safeJson(au);
        const body = document.querySelector('#audTbl tbody');
        clearNode(body);
        for (const x of (d.items || [])) {{
          const ts = x.tsMs || x.ts_ms || '';
          const act = x.action || x.event_type || '';
          const detail = {{}};
          const skip = new Set(['seq', 'tsMs', 'ts_ms', 'action', 'event_type']);
          for (const [k, v] of Object.entries(x)) {{
            if (!skip.has(k)) {{
              detail[k] = v;
            }}
          }}
          appendRow(body, [ts, act, JSON.stringify(detail)]);
        }}
      }}
    }}
    loadAll();
  </script>
</body>
</html>
"""
