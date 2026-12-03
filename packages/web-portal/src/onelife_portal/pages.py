"""Self-contained interactive HTML pages for /portal, /activate, and /admin."""

from __future__ import annotations

_BASE_CSS = """
body{font-family:system-ui,sans-serif;background:#1e1610;color:#f1e6d2;margin:0;padding:24px}
h1,h2,h3{color:#d99b38;margin:0 0 12px}
.card{background:#2a1f17;border:1px solid #8a6223;border-radius:8px;padding:16px;margin-bottom:16px}
input,select,textarea,button{padding:6px 10px;border-radius:4px;border:1px solid #8a6223;
background:#16100c;color:#f1e6d2;font-family:inherit;font-size:14px}
textarea{min-width:220px;min-height:44px}
button{background:#8a6223;color:#fff;cursor:pointer}
button:hover{background:#b8822e}
button:disabled{opacity:.5;cursor:not-allowed}
button.danger{background:#8c2d2d;border-color:#b34747}
button.danger:hover{background:#a83838}
table{width:100%;border-collapse:collapse;margin-top:8px}
th,td{border-bottom:1px solid #443326;padding:6px 8px;text-align:left;font-size:14px;
vertical-align:top}
th{color:#d99b38}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.msg{margin-top:8px;color:#ffd759;word-break:break-all}
.muted{color:#b8a890;font-size:13px}
.badge{display:inline-block;padding:2px 6px;border-radius:4px;background:#5e4217;
color:#ffd759;font-size:12px;margin-left:6px}
.mod-item{border:1px solid #443326;border-radius:6px;padding:10px;margin-top:8px;
background:#221913}
.mod-content{margin-top:6px;white-space:pre-wrap;line-height:1.5}
.actions{display:flex;gap:6px;flex-wrap:wrap}
a{color:#ffd759}
label.chk{display:inline-flex;align-items:center;gap:4px;font-size:14px}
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
    <div id="bindSoulBox" class="mod-item" style="display:none">
      <h3>绑定灵魂 ID</h3>
      <div class="row">
        <input id="bindSoulInput" placeholder="输入要绑定的灵魂ID">
        <button onclick="bindSoul()">绑定灵魂 ID</button>
      </div>
      <div id="bindMsg" class="msg"></div>
    </div>
  </div>
  <div id="modulesCard" class="card">
    <h2>公告与快捷入口</h2>
    <div id="modulesList" class="muted">加载中...</div>
  </div>
  <div class="card">
    <h2>排行榜</h2>
    <div class="row">
      <button onclick="loadBoards('longevity')">长寿榜</button>
      <button onclick="loadBoards('evergreen')">常青榜</button>
      <button onclick="loadBoards('bonds')">羁绊榜</button>
      <button id="refreshBoardsBtn" onclick="loadBoards(currentBoardTab, true)">刷新榜单</button>
    </div>
    <table id="boardTbl"><thead></thead><tbody></tbody></table>
  </div>
  <div class="card">
    <h2>生平检索</h2>
    <div class="row">
      <input id="q" placeholder="角色名或灵魂ID">
      <input id="minAge" type="number" min="0" placeholder="最低享年">
      <label class="chk"><input id="eveOnly" type="checkbox">仅看夏娃</label>
      <button onclick="loadHistory(1, true)">查询</button>
    </div>
    <div class="row" style="margin-top:8px">
      <button id="prevPageBtn" onclick="changeHistoryPage(-1)" disabled>上一页</button>
      <button id="nextPageBtn" onclick="changeHistoryPage(1)" disabled>下一页</button>
      <span id="histMeta" class="muted"></span>
    </div>
    <table id="histTbl">
      <thead><tr><th>生命ID</th><th>角色</th><th>灵魂</th>
      <th>享年</th><th>死因</th><th>坐标</th></tr></thead>
      <tbody></tbody>
    </table>
    <h3 style="margin-top:16px">关系记录</h3>
    <div id="relMeta" class="muted"></div>
    <table id="relTbl">
      <thead><tr><th>时间</th><th>灵魂A</th><th>灵魂B</th>
      <th>羁绊类型</th><th>事件</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    let boardsCache = null;
    let currentBoardTab = 'longevity';
    let playerAuthed = false;
    let currentHistPage = 1;
    let currentHistTotalPages = 1;
    function clearNode(el) {{
      while (el.firstChild) el.removeChild(el.firstChild);
    }}
    function isSafeUrl(raw) {{
      if (typeof raw !== 'string') return false;
      const u = raw.trim();
      if (!u) return false;
      if (/^https?:\\/\\//i.test(u)) return true;
      return u.startsWith('/') && !u.startsWith('//');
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
    function clearHistoryView(msg) {{
      clearNode(document.querySelector('#histTbl tbody'));
      clearNode(document.querySelector('#relTbl tbody'));
      currentHistPage = 1;
      currentHistTotalPages = 1;
      document.getElementById('prevPageBtn').disabled = true;
      document.getElementById('nextPageBtn').disabled = true;
      document.getElementById('histMeta').textContent = msg || '';
      document.getElementById('relMeta').textContent = '';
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
      const bindBox = document.getElementById('bindSoulBox');
      if (s === 200) {{
        playerAuthed = true;
        document.getElementById('me').textContent = JSON.stringify(d);
        const soulId = d && d.account ? d.account.soulId : '';
        if (!soulId) {{
          bindBox.style.display = 'block';
        }} else {{
          bindBox.style.display = 'none';
          document.getElementById('bindMsg').textContent = '';
        }}
        return true;
      }}
      playerAuthed = false;
      bindBox.style.display = 'none';
      document.getElementById('me').textContent = '未登录';
      return false;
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
      if (s === 200) {{
        const ok = await loadMe();
        if (ok) await loadHistory(1);
      }}
    }}
    async function logout() {{
      await api('/api/portal/logout', {{method: 'POST'}});
      playerAuthed = false;
      document.getElementById('bindSoulBox').style.display = 'none';
      document.getElementById('bindMsg').textContent = '';
      clearHistoryView('已退出登录，请先登录后查询生平记录');
      await loadMe();
    }}
    async function bindSoul() {{
      if (!playerAuthed) {{
        document.getElementById('bindMsg').textContent = '请先登录';
        return;
      }}
      const soulId = document.getElementById('bindSoulInput').value.trim();
      if (!soulId) {{
        document.getElementById('bindMsg').textContent = '请输入灵魂 ID';
        return;
      }}
      const [s, d] = await api('/api/portal/bind-soul', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{soulId: soulId}})
      }});
      if (s === 200) {{
        document.getElementById('bindMsg').textContent = '绑定成功';
        document.getElementById('bindSoulInput').value = '';
        const ok = await loadMe();
        if (ok) await loadHistory(1);
      }} else {{
        document.getElementById('bindMsg').textContent = '绑定失败: ' + (d.error || s);
      }}
    }}
    async function loadModules() {{
      const container = document.getElementById('modulesList');
      const [s, d] = await api('/api/portal/modules');
      clearNode(container);
      if (s !== 200) {{
        const err = document.createElement('div');
        err.className = 'muted';
        err.textContent = '暂无法加载公告模块';
        container.appendChild(err);
        return;
      }}
      const mods = (d.modules || []).filter((m) => m && m.enabled !== false);
      if (!mods.length) {{
        const empty = document.createElement('div');
        empty.className = 'muted';
        empty.textContent = '暂无启用的公告或链接模块';
        container.appendChild(empty);
        return;
      }}
      for (const m of mods) {{
        const box = document.createElement('div');
        box.className = 'mod-item';
        const header = document.createElement('div');
        const titleEl = document.createElement('strong');
        titleEl.textContent = m.title || m.id || '模块';
        header.appendChild(titleEl);
        if (m.badge) {{
          const badgeEl = document.createElement('span');
          badgeEl.className = 'badge';
          badgeEl.textContent = String(m.badge);
          header.appendChild(badgeEl);
        }}
        box.appendChild(header);
        if (m.type === 'link') {{
          const contentWrap = document.createElement('div');
          contentWrap.className = 'mod-content';
          if (isSafeUrl(m.url)) {{
            const a = document.createElement('a');
            a.href = m.url.trim();
            a.target = '_blank';
            a.rel = 'noopener noreferrer';
            a.textContent = m.content || m.title || m.url.trim();
            contentWrap.appendChild(a);
          }} else {{
            contentWrap.textContent = m.content || '链接协议不安全，已拦截';
          }}
          box.appendChild(contentWrap);
        }} else {{
          const bodyEl = document.createElement('div');
          bodyEl.className = 'mod-content';
          bodyEl.textContent = m.content == null ? '' : String(m.content);
          box.appendChild(bodyEl);
        }}
        container.appendChild(box);
      }}
    }}
    async function loadBoards(tab, forceRefresh) {{
      currentBoardTab = tab || currentBoardTab || 'longevity';
      if (forceRefresh || !boardsCache) {{
        const [s, d] = await api('/api/portal/leaderboards');
        if (s === 200) boardsCache = d;
      }}
      if (!boardsCache) return;
      const rows = boardsCache[currentBoardTab] || [];
      const head = document.querySelector('#boardTbl thead');
      const body = document.querySelector('#boardTbl tbody');
      clearNode(head);
      clearNode(body);
      if (currentBoardTab === 'bonds') {{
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
    function changeHistoryPage(delta) {{
      const next = currentHistPage + delta;
      if (next < 1 || next > currentHistTotalPages) return;
      loadHistory(next, true);
    }}
    async function loadHistory(page, interactive) {{
      if (!playerAuthed) {{
        if (interactive) {{
          clearHistoryView('请先登录后再查询生平记录');
        }}
        return;
      }}
      const targetPage = Math.max(1, page || 1);
      const q = encodeURIComponent(document.getElementById('q').value || '');
      const minAgeRaw = (document.getElementById('minAge').value || '').trim();
      const minAge = minAgeRaw ? encodeURIComponent(minAgeRaw) : '0';
      const eveOnly = document.getElementById('eveOnly').checked ? '1' : '0';
      const url = `/api/portal/history?q=${{q}}&minAge=${{minAge}}`
        + `&eveOnly=${{eveOnly}}&page=${{targetPage}}`;
      const [s, d] = await api(url);
      if (s === 401) {{
        playerAuthed = false;
        clearHistoryView('请先登录后再查询生平记录');
        return;
      }}
      if (s !== 200) {{
        document.getElementById('histMeta').textContent = '查询失败: ' + (d.error || s);
        return;
      }}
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
      const relBody = document.querySelector('#relTbl tbody');
      clearNode(relBody);
      for (const r of (d.relations || [])) {{
        appendRow(relBody, [r.ts, r.soulA || '', r.soulB || '', r.type || '', r.event || '']);
      }}
      const total = Number(d.total || 0);
      const pageSize = Math.max(1, Number(d.pageSize || 20));
      currentHistPage = Number(d.page || targetPage);
      currentHistTotalPages = Math.max(1, Math.ceil(total / pageSize));
      document.getElementById('histMeta').textContent =
        `共 ${{total}} 条生平，第 ${{currentHistPage}} / ${{currentHistTotalPages}} 页`;
      document.getElementById('prevPageBtn').disabled = currentHistPage <= 1;
      document.getElementById('nextPageBtn').disabled = currentHistPage >= currentHistTotalPages;
      const relTotal = Number(d.relationsTotal || (d.relations ? d.relations.length : 0));
      document.getElementById('relMeta').textContent = `共 ${{relTotal}} 条关系记录`;
    }}
    async function initPortal() {{
      loadModules();
      loadBoards('longevity', true);
      const ok = await loadMe();
      if (ok) {{
        await loadHistory(1);
      }} else {{
        clearHistoryView('请先登录后查询生平与关系记录');
      }}
    }}
    initPortal();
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
        <option value="player">player</option>
        <option value="admin">admin</option>
      </select>
      <select id="newStatus">
        <option value="active">active</option>
        <option value="disabled">disabled</option>
        <option value="banned">banned</option>
      </select>
      <input id="newSoulId" placeholder="灵魂ID（可选）">
      <input id="newNote" placeholder="备注（可选）">
      <button onclick="createAccount()">创建账号</button>
    </div>
    <div id="acctMsg" class="msg"></div>
    <table id="acctTbl">
      <thead><tr><th>邮箱</th><th>角色</th><th>灵魂ID</th>
      <th>状态</th><th>备注</th><th>操作</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <div class="card">
    <h2>在线签发激活码</h2>
    <div class="row">
      <input id="issueEmail" placeholder="目标玩家邮箱">
      <button onclick="issueActivationToken()">签发激活码</button>
      <button onclick="loadActivationTokens(true)">刷新令牌列表</button>
    </div>
    <div id="issuedTokMsg" class="msg"></div>
    <table id="tokTbl">
      <thead><tr><th>目标邮箱</th><th>令牌摘要</th><th>剩余秒数</th></tr></thead>
      <tbody></tbody>
    </table>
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
    <table id="audTbl">
      <thead><tr><th>时间</th><th>类型</th><th>内容</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    let adminAuthed = false;
    let portalModules = [];
    function clearNode(el) {{
      while (el.firstChild) el.removeChild(el.firstChild);
    }}
    function isSafeUrl(raw) {{
      if (typeof raw !== 'string') return false;
      const u = raw.trim();
      if (!u) return false;
      if (/^https?:\\/\\//i.test(u)) return true;
      return u.startsWith('/') && !u.startsWith('//');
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
    function clearAdminPanels() {{
      clearNode(document.querySelector('#acctTbl tbody'));
      clearNode(document.querySelector('#audTbl tbody'));
      clearNode(document.querySelector('#tokTbl tbody'));
      clearNode(document.getElementById('modList'));
      portalModules = [];
      document.getElementById('acctMsg').textContent = '';
      document.getElementById('modMsg').textContent = '';
      document.getElementById('issuedTokMsg').textContent = '';
      document.getElementById('backupBox').textContent = '登录后查看备份状态';
    }}
    async function admLogin() {{
      const [s, d] = await api('/api/admin/login', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{
          identifier: document.getElementById('admId').value,
          key: document.getElementById('admKey').value
        }})
      }});
      if (s === 200) {{
        adminAuthed = true;
        document.getElementById('ov').textContent = '管理员登录成功';
        await loadAll(false);
      }} else {{
        adminAuthed = false;
        document.getElementById('ov').textContent = d.error || '登录失败';
      }}
    }}
    async function admLogout() {{
      await api('/api/admin/logout', {{method: 'POST'}});
      adminAuthed = false;
      document.getElementById('ov').textContent = '已退出登录';
      clearAdminPanels();
    }}
    async function createAccount() {{
      if (!adminAuthed) {{
        document.getElementById('acctMsg').textContent = '请先登录管理员账号';
        return;
      }}
      const payload = {{
        email: document.getElementById('newEmail').value.trim(),
        key: document.getElementById('newKey').value,
        role: document.getElementById('newRole').value,
        status: document.getElementById('newStatus').value,
        note: document.getElementById('newNote').value
      }};
      const soulId = document.getElementById('newSoulId').value.trim();
      if (soulId) payload.soulId = soulId;
      const [s, d] = await api('/api/accounts/create', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify(payload)
      }});
      if (s === 200) {{
        document.getElementById('acctMsg').textContent = '账号创建成功: ' + payload.email;
        document.getElementById('newEmail').value = '';
        document.getElementById('newKey').value = '';
        document.getElementById('newSoulId').value = '';
        document.getElementById('newNote').value = '';
        await loadAccounts();
        await loadAudit();
      }} else {{
        document.getElementById('acctMsg').textContent = '创建失败: ' + (d.error || s);
      }}
    }}
    async function setAccountStatus(email, nextStatus) {{
      const [s, d] = await api('/api/accounts/status', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{identifier: email, status: nextStatus}})
      }});
      if (s === 200) {{
        document.getElementById('acctMsg').textContent =
          `已更新 ${{email}} 状态为 ${{nextStatus}}`;
        await loadAccounts();
        await loadAudit();
      }} else {{
        document.getElementById('acctMsg').textContent = '更新状态失败: ' + (d.error || s);
      }}
    }}
    async function toggleAccountRole(email, nextRole) {{
      const [s, d] = await api('/api/accounts/update', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{email: email, role: nextRole}})
      }});
      if (s === 200) {{
        document.getElementById('acctMsg').textContent =
          `已更新 ${{email}} 角色为 ${{nextRole}}`;
        await loadAccounts();
        await loadAudit();
      }} else {{
        document.getElementById('acctMsg').textContent = '切换角色失败: ' + (d.error || s);
      }}
    }}
    async function deleteAccount(email) {{
      if (!window.confirm('确认删除账号 ' + email + ' 吗？此操作不可撤销。')) {{
        return;
      }}
      const [s, d] = await api('/api/accounts/delete', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{email: email}})
      }});
      if (s === 200) {{
        document.getElementById('acctMsg').textContent = '已删除账号: ' + email;
        await loadAccounts();
        await loadAudit();
      }} else {{
        document.getElementById('acctMsg').textContent = '删除失败: ' + (d.error || s);
      }}
    }}
    async function loadAccounts() {{
      const [s, d] = await api('/api/accounts');
      if (s !== 200) return;
      const body = document.querySelector('#acctTbl tbody');
      clearNode(body);
      for (const a of (d.accounts || [])) {{
        const tr = document.createElement('tr');
        for (const val of [a.email, a.role, a.soulId || '', a.status, a.note || '']) {{
          const td = document.createElement('td');
          td.textContent = val == null ? '' : String(val);
          tr.appendChild(td);
        }}
        const actionTd = document.createElement('td');
        const wrap = document.createElement('div');
        wrap.className = 'actions';

        const statusBtn = document.createElement('button');
        const isActive = a.status === 'active';
        statusBtn.textContent = isActive ? '封禁' : '解封';
        statusBtn.addEventListener('click', () => {{
          setAccountStatus(a.email, isActive ? 'banned' : 'active');
        }});
        wrap.appendChild(statusBtn);

        const roleBtn = document.createElement('button');
        const nextRole = a.role === 'admin' ? 'player' : 'admin';
        roleBtn.textContent = a.role === 'admin' ? '降为玩家' : '设为管理员';
        roleBtn.addEventListener('click', () => {{
          toggleAccountRole(a.email, nextRole);
        }});
        wrap.appendChild(roleBtn);

        const delBtn = document.createElement('button');
        delBtn.className = 'danger';
        delBtn.textContent = '删除';
        delBtn.addEventListener('click', () => {{
          deleteAccount(a.email);
        }});
        wrap.appendChild(delBtn);

        actionTd.appendChild(wrap);
        tr.appendChild(actionTd);
        body.appendChild(tr);
      }}
    }}
    async function loadAudit() {{
      const [s, d] = await api('/api/audit');
      if (s !== 200) return;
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
    async function loadBackupStatus() {{
      const [s, d] = await api('/api/backup-status');
      const box = document.getElementById('backupBox');
      if (s !== 200) {{
        box.textContent = '备份状态加载失败: ' + (d.error || s);
        return;
      }}
      box.textContent = JSON.stringify(d);
    }}
    async function loadActivationTokens(interactive) {{
      if (!adminAuthed) {{
        if (interactive) {{
          document.getElementById('issuedTokMsg').textContent = '请先登录管理员账号';
        }}
        return;
      }}
      const [s, d] = await api('/api/activation-tokens');
      if (s !== 200) return;
      const body = document.querySelector('#tokTbl tbody');
      clearNode(body);
      for (const item of (d.items || [])) {{
        appendRow(body, [item.email, item.tokenPreview, item.expiresInSec]);
      }}
    }}
    async function issueActivationToken() {{
      if (!adminAuthed) {{
        document.getElementById('issuedTokMsg').textContent = '请先登录管理员账号';
        return;
      }}
      const email = document.getElementById('issueEmail').value.trim();
      if (!email) {{
        document.getElementById('issuedTokMsg').textContent = '请输入目标邮箱';
        return;
      }}
      const [s, d] = await api('/api/activation-tokens', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{email: email}})
      }});
      const msgEl = document.getElementById('issuedTokMsg');
      clearNode(msgEl);
      if (s === 200 && d.ok) {{
        const fullUrl = (location.origin || '') + BASE + (d.activateUrl || '');
        const textNode = document.createTextNode(
          `签发成功 (${{d.email}}) 令牌: ${{d.token}} 链接: `
        );
        msgEl.appendChild(textNode);
        if (isSafeUrl(fullUrl)) {{
          const link = document.createElement('a');
          link.href = fullUrl;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.textContent = fullUrl;
          msgEl.appendChild(link);
        }} else {{
          msgEl.appendChild(document.createTextNode(fullUrl));
        }}
        document.getElementById('issueEmail').value = '';
        await loadActivationTokens(false);
      }} else {{
        msgEl.textContent = '签发失败: ' + (d.error || s);
      }}
    }}
    function renderPortalModules() {{
      const list = document.getElementById('modList');
      clearNode(list);
      portalModules.forEach((mod, idx) => {{
        const box = document.createElement('div');
        box.className = 'mod-item';

        const row1 = document.createElement('div');
        row1.className = 'row';

        const idIn = document.createElement('input');
        idIn.placeholder = '模块ID';
        idIn.value = mod.id || '';
        idIn.addEventListener('input', () => {{ mod.id = idIn.value; }});
        row1.appendChild(idIn);

        const titleIn = document.createElement('input');
        titleIn.placeholder = '标题';
        titleIn.value = mod.title || '';
        titleIn.addEventListener('input', () => {{ mod.title = titleIn.value; }});
        row1.appendChild(titleIn);

        const badgeIn = document.createElement('input');
        badgeIn.placeholder = '徽标（可选）';
        badgeIn.value = mod.badge || '';
        badgeIn.addEventListener('input', () => {{ mod.badge = badgeIn.value; }});
        row1.appendChild(badgeIn);

        const typeSel = document.createElement('select');
        for (const optVal of ['markdown', 'link']) {{
          const opt = document.createElement('option');
          opt.value = optVal;
          opt.textContent = optVal;
          if ((mod.type || 'markdown') === optVal) opt.selected = true;
          typeSel.appendChild(opt);
        }}
        typeSel.addEventListener('change', () => {{ mod.type = typeSel.value; }});
        row1.appendChild(typeSel);

        const enLbl = document.createElement('label');
        enLbl.className = 'chk';
        const enChk = document.createElement('input');
        enChk.type = 'checkbox';
        enChk.checked = mod.enabled !== false;
        enChk.addEventListener('change', () => {{ mod.enabled = enChk.checked; }});
        enLbl.appendChild(enChk);
        enLbl.appendChild(document.createTextNode('启用'));
        row1.appendChild(enLbl);

        const rmBtn = document.createElement('button');
        rmBtn.className = 'danger';
        rmBtn.textContent = '删除模块';
        rmBtn.addEventListener('click', () => {{
          portalModules.splice(idx, 1);
          renderPortalModules();
        }});
        row1.appendChild(rmBtn);
        box.appendChild(row1);

        const row2 = document.createElement('div');
        row2.className = 'row';
        row2.style.marginTop = '6px';

        const urlIn = document.createElement('input');
        urlIn.placeholder = '链接 URL（type=link 时使用）';
        urlIn.value = mod.url || '';
        urlIn.addEventListener('input', () => {{ mod.url = urlIn.value; }});
        row2.appendChild(urlIn);

        const contentIn = document.createElement('textarea');
        contentIn.placeholder = '内容正文';
        contentIn.value = mod.content || '';
        contentIn.addEventListener('input', () => {{ mod.content = contentIn.value; }});
        row2.appendChild(contentIn);

        box.appendChild(row2);
        list.appendChild(box);
      }});
    }}
    function addModuleRow() {{
      if (!adminAuthed) {{
        document.getElementById('modMsg').textContent = '请先登录管理员账号';
        return;
      }}
      portalModules.push({{
        id: 'mod-' + (portalModules.length + 1),
        title: '',
        badge: '',
        type: 'markdown',
        content: '',
        url: '',
        enabled: true
      }});
      renderPortalModules();
    }}
    async function loadPortalModules() {{
      const [s, d] = await api('/api/portal-modules');
      if (s !== 200) return;
      portalModules = (d.modules || []).map((m) => ({{
        id: m.id || '',
        title: m.title || '',
        badge: m.badge || '',
        type: m.type === 'link' ? 'link' : 'markdown',
        content: m.content || '',
        url: m.url || '',
        enabled: m.enabled !== false
      }}));
      renderPortalModules();
    }}
    async function savePortalModules() {{
      if (!adminAuthed) {{
        document.getElementById('modMsg').textContent = '请先登录管理员账号';
        return;
      }}
      const [s, d] = await api('/api/portal-modules', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{modules: portalModules}})
      }});
      if (s === 200) {{
        document.getElementById('modMsg').textContent =
          `已保存 ${{(d.modules || []).length}} 个门户模块`;
        await loadPortalModules();
        await loadAudit();
      }} else {{
        document.getElementById('modMsg').textContent = '保存失败: ' + (d.error || s);
      }}
    }}
    async function loadAll(interactive) {{
      const [sOv, dOv] = await api('/api/overview');
      if (sOv === 401) {{
        adminAuthed = false;
        clearAdminPanels();
        document.getElementById('ov').textContent =
          interactive ? '请先登录管理员账号后再刷新' : '请先登录管理员账号';
        return;
      }}
      if (sOv !== 200) {{
        document.getElementById('ov').textContent = '状态加载失败: ' + (dOv.error || sOv);
        return;
      }}
      adminAuthed = true;
      document.getElementById('ov').textContent = JSON.stringify(dOv);
      await Promise.all([
        loadAccounts(),
        loadAudit(),
        loadPortalModules(),
        loadBackupStatus(),
        loadActivationTokens(false)
      ]);
    }}
    loadAll(false);
  </script>
</body>
</html>
"""
