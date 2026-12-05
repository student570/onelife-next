"""Self-contained interactive HTML pages for /portal and /activate."""

from __future__ import annotations

from onelife_portal.pages_portal_i18n import PORTAL_I18N_JS, render_top_nav
from onelife_portal.pages_styles import BASE_CSS

_PORTAL_NAV: str = render_top_nav("/portal")
_ACTIVATE_NAV: str = render_top_nav("/activate")

PORTAL_HTML: str = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>OneLife 玩家灵魂门户</title>
  <style>{BASE_CSS}</style>
</head>
<body>
<div class="page-wrap">
  {_PORTAL_NAV}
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
        <input id="bindSoulInput" placeholder="输入 2～4 个简体汉字作为灵魂名称">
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
      <button class="tab-btn active" data-tab="longevity"
        onclick="loadBoards('longevity')">长寿榜</button>
      <button class="tab-btn" data-tab="evergreen" onclick="loadBoards('evergreen')">常青榜</button>
      <button class="tab-btn" data-tab="bonds" onclick="loadBoards('bonds')">羁绊榜</button>
      <button id="refreshBoardsBtn" onclick="loadBoards(currentBoardTab, true)">刷新榜单</button>
    </div>
    <div id="boardSummary" class="summary-bar muted"></div>
    <div class="table-wrap"><table id="boardTbl"><thead></thead><tbody></tbody></table></div>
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
    <div class="table-wrap">
      <table id="histTbl">
        <thead><tr><th>生命ID</th><th>角色</th><th>灵魂</th>
        <th>享年</th><th>死因</th><th>坐标</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
    <h3 style="margin-top:16px">关系记录</h3>
    <div id="relMeta" class="muted"></div>
    <div class="table-wrap">
      <table id="relTbl">
        <thead><tr><th>时间</th><th>灵魂A</th><th>灵魂B</th>
        <th>羁绊类型</th><th>事件</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
</div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
{PORTAL_I18N_JS}
    let boardsCache = null;
    let currentBoardTab = 'longevity';
    let playerAuthed = false;
    let currentHistPage = 1;
    let currentHistTotalPages = 1;
    function isSafeUrl(raw) {{
      if (typeof raw !== 'string') return false;
      const u = raw.trim();
      if (!u) return false;
      if (/^https?:\\/\\//i.test(u)) return true;
      return u.startsWith('/') && !u.startsWith('//') && !u.startsWith('/\\\\');
    }}
    function clearHistoryView(msg) {{
      const hBody = document.querySelector('#histTbl tbody');
      const rBody = document.querySelector('#relTbl tbody');
      clearNode(hBody);
      clearNode(rBody);
      appendEmptyRow(hBody, 6, msg || '暂无生平记录');
      appendEmptyRow(rBody, 5, '暂无关系记录');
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
      const meBox = document.getElementById('me');
      if (s === 200) {{
        playerAuthed = true;
        renderAccountCard(meBox, d);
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
      clearNode(meBox);
      meBox.textContent = s === 0 ? errText(d.error, s) : '未登录';
      return false;
    }}
    async function login() {{
      const id = document.getElementById('id').value;
      const key = document.getElementById('key').value;
      const [s, d] = await api('/api/portal/login', {{
        method: 'POST', headers: {{'content-type': 'application/json'}},
        body: JSON.stringify({{identifier: id, key: key}})
      }});
      const meBox = document.getElementById('me');
      clearNode(meBox);
      meBox.textContent = s === 200 ? '登录成功' : errText(d.error, s);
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
      if (!/^[\u4e00-\u9fff]{{2,4}}$/.test(soulId)) {{
        document.getElementById('bindMsg').textContent = '灵魂名称必须为 2～4 个简体汉字';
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
        document.getElementById('bindMsg').textContent = '绑定失败: ' + errText(d.error, s);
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
        const contentWrap = document.createElement('div');
        contentWrap.className = 'mod-content';
        if (m.type === 'link') {{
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
        }} else {{
          contentWrap.textContent = m.content == null ? '' : String(m.content);
        }}
        box.appendChild(contentWrap);
        container.appendChild(box);
      }}
    }}
    async function loadBoards(tab, forceRefresh) {{
      currentBoardTab = tab || currentBoardTab || 'longevity';
      for (const btn of document.querySelectorAll('.tab-btn')) {{
        btn.classList.toggle('active', btn.dataset.tab === currentBoardTab);
      }}
      if (forceRefresh || !boardsCache) {{
        const [s, d] = await api('/api/portal/leaderboards');
        if (s === 200) boardsCache = d;
      }}
      if (!boardsCache) return;
      const sum = boardsCache.summary || {{}};
      document.getElementById('boardSummary').textContent =
        `全服总览：累计 ${{sum.totalLives ?? 0}} 世生平 · `
        + `${{sum.totalSouls ?? 0}} 位灵魂 · ${{sum.totalRelations ?? 0}} 条羁绊记录`;
      const rows = boardsCache[currentBoardTab] || [];
      const head = document.querySelector('#boardTbl thead');
      const body = document.querySelector('#boardTbl tbody');
      clearNode(head);
      clearNode(body);
      if (currentBoardTab === 'bonds') {{
        appendRow(head, ['排名', '灵魂ID', '总羁绊', '金婚', '伙伴数'], 'th');
        if (!rows.length) {{
          appendEmptyRow(body, 5, '暂无羁绊榜单数据');
        }} else {{
          rows.forEach((r, idx) => {{
            appendRow(body, [
              idx + 1, r.soulId, r.formedCount, r.goldenCoupleCount, r.uniquePartners
            ]);
          }});
        }}
      }} else {{
        appendRow(head, ['排名', '灵魂ID', '最高享年', '代表角色', '历世数', '累计年数'], 'th');
        if (!rows.length) {{
          appendEmptyRow(body, 6, '暂无榜单数据');
        }} else {{
          rows.forEach((r, idx) => {{
            appendRow(body, [
              idx + 1, r.soulId, r.bestAge, r.bestLifeChar || '-', r.totalLives, r.totalYears
            ]);
          }});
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
        document.getElementById('histMeta').textContent = '查询失败: ' + errText(d.error, s);
        return;
      }}
      const body = document.querySelector('#histTbl tbody');
      clearNode(body);
      const items = d.items || [];
      if (!items.length) {{
        appendEmptyRow(body, 6, '未找到符合条件的生平记录');
      }} else {{
        for (const i of items) {{
          appendRow(body, [
            i.lifeId,
            i.characterName || '-',
            i.soulId || '-',
            i.age,
            CAUSE_ZH[i.cause] || i.cause || '-',
            `(${{i.deathX}},${{i.deathY}})`
          ]);
        }}
      }}
      const relBody = document.querySelector('#relTbl tbody');
      clearNode(relBody);
      const rels = d.relations || [];
      if (!rels.length) {{
        appendEmptyRow(relBody, 5, '暂无相关羁绊记录');
      }} else {{
        for (const r of rels) {{
          appendRow(relBody, [
            fmtTs(r.ts),
            r.soulA || '-',
            r.soulB || '-',
            BOND_ZH[r.type] || r.type || '-',
            REL_EVENT_ZH[r.event] || r.event || '-'
          ]);
        }}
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
      bindEnter(['id', 'key'], login);
      bindEnter(['bindSoulInput'], bindSoul);
      bindEnter(['q', 'minAge'], () => loadHistory(1, true));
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
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>OneLife 白名单账号激活</title>
  <style>{BASE_CSS}</style>
</head>
<body>
<div class="page-wrap">
  {_ACTIVATE_NAV}
  <h1>OneLife 白名单激活 (/activate)</h1>
  <div class="card">
    <div class="row">
      <input id="tok" placeholder="激活令牌 token">
      <input id="soul" placeholder="灵魂名称（2～4 个简体汉字）">
      <input id="key" type="password" placeholder="设置登录密钥">
      <button onclick="activate()">激活绑定</button>
    </div>
    <div id="res" class="msg"></div>
  </div>
</div>
  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
{PORTAL_I18N_JS}
    const hashParams = new URLSearchParams(location.hash.replace(/^#/, ''));
    const queryParams = new URLSearchParams(location.search);
    const urlTok = hashParams.get('token') || queryParams.get('token');
    if (urlTok) {{
      document.getElementById('tok').value = urlTok;
      if (window.history && window.history.replaceState) {{
        window.history.replaceState(null, '', location.pathname);
      }}
    }}
    bindEnter(['tok', 'soul', 'key'], activate);
    async function activate() {{
      const resBox = document.getElementById('res');
      const soulVal = document.getElementById('soul').value.trim();
      if (!/^[\u4e00-\u9fff]{{2,4}}$/.test(soulVal)) {{
        resBox.textContent = '灵魂名称必须为 2～4 个简体汉字';
        return;
      }}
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
        resBox.textContent = '网络请求失败，请检查连接后重试';
        return;
      }}
      let d = {{}};
      try {{
        d = await r.json();
      }} catch (_e) {{
        d = {{}};
      }}
      while (resBox.firstChild) resBox.removeChild(resBox.firstChild);
      if (r.ok) {{
        const tip = document.createElement('div');
        tip.textContent = '激活成功，可返回客户端登录，或前往玩家门户查看灵魂档案：';
        const link = document.createElement('a');
        link.href = BASE + '/portal';
        link.className = 'cta-link';
        link.textContent = '前往玩家门户 (/portal)';
        resBox.appendChild(tip);
        resBox.appendChild(link);
      }} else {{
        resBox.textContent = '失败: ' + errText(d.error, r.status);
      }}
    }}
  </script>
</body>
</html>
"""
