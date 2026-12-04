"""Self-contained interactive HTML pages for /portal and /activate."""

from __future__ import annotations

from onelife_portal.pages_styles import BASE_CSS

PORTAL_HTML: str = f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>OneLife 玩家灵魂门户</title><style>{BASE_CSS}</style></head>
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
      return u.startsWith('/') && !u.startsWith('//') && !u.startsWith('/\\\\');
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
      let r;
      try {{
        r = await fetch(BASE + p, opt);
      }} catch (_e) {{
        return [0, {{error: '网络请求失败，请检查连接后重试'}}];
      }}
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
      document.getElementById('me').textContent = s === 0 ? (d.error || '网络请求失败') : '未登录';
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
      const relationsTotal = Number(
        d.relationsTotal != null ? d.relationsTotal : (d.relations ? d.relations.length : 0)
      );
      const pageSize = Math.max(1, Number(d.pageSize || 20));
      currentHistPage = Number(d.page || targetPage);
      currentHistTotalPages = Math.max(1, Math.ceil(Math.max(total, relationsTotal) / pageSize));
      document.getElementById('histMeta').textContent =
        `共 ${{total}} 条生平 / ${{relationsTotal}} 条关系，`
        + `第 ${{currentHistPage}} / ${{currentHistTotalPages}} 页`;
      document.getElementById('prevPageBtn').disabled = currentHistPage <= 1;
      document.getElementById('nextPageBtn').disabled = currentHistPage >= currentHistTotalPages;
      document.getElementById('relMeta').textContent = `共 ${{relationsTotal}} 条关系记录`;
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
<head><meta charset="utf-8"><title>OneLife 白名单账号激活</title><style>{BASE_CSS}</style></head>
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
      let r;
      try {{
        r = await fetch(BASE + '/api/activate', {{
          method: 'POST', headers: {{'content-type': 'application/json'}},
          body: JSON.stringify({{
            token: document.getElementById('tok').value,
            soulId: document.getElementById('soul').value,
            key: document.getElementById('key').value
          }})
        }});
      }} catch (_e) {{
        document.getElementById('res').textContent = '网络请求失败，请检查连接后重试';
        return;
      }}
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
