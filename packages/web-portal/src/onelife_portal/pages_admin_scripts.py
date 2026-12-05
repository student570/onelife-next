"""Client-side JavaScript for the /admin console page."""

from __future__ import annotations

ADMIN_SCRIPT: str = """  <script>
    const BASE = location.pathname.startsWith('/admin') ? '/admin' : '';
    let adminAuthed = false;
    let portalModules = [];
    function clearNode(el) {
      while (el.firstChild) el.removeChild(el.firstChild);
    }
    function isSafeUrl(raw) {
      if (typeof raw !== 'string') return false;
      const u = raw.trim();
      if (!u) return false;
      if (/^https?:\\/\\//i.test(u)) return true;
      return u.startsWith('/') && !u.startsWith('//') && !u.startsWith('/\\\\');
    }
    function appendRow(parent, cells) {
      const tr = document.createElement('tr');
      for (const val of cells) {
        const td = document.createElement('td');
        td.textContent = val == null ? '' : String(val);
        tr.appendChild(td);
      }
      parent.appendChild(tr);
    }
    async function api(p, opt) {
      let r;
      try {
        r = await fetch(BASE + p, opt);
      } catch (_e) {
        return [0, {error: '网络请求失败，请检查连接后重试'}];
      }
      let data = {};
      try {
        data = await r.json();
      } catch (_e) {
        data = {};
      }
      return [r.status, data];
    }
    function clearAdminPanels() {
      clearNode(document.querySelector('#acctTbl tbody'));
      clearNode(document.querySelector('#audTbl tbody'));
      clearNode(document.querySelector('#tokTbl tbody'));
      clearNode(document.getElementById('modList'));
      portalModules = [];
      document.getElementById('acctMsg').textContent = '';
      document.getElementById('modMsg').textContent = '';
      document.getElementById('issuedTokMsg').textContent = '';
      document.getElementById('backupBox').textContent = '登录后查看备份状态';
    }
    async function admLogin() {
      const [s, d] = await api('/api/admin/login', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({
          identifier: document.getElementById('admId').value,
          key: document.getElementById('admKey').value
        })
      });
      if (s === 200) {
        adminAuthed = true;
        document.getElementById('ov').textContent = '管理员登录成功';
        await loadAll(false);
      } else {
        adminAuthed = false;
        document.getElementById('ov').textContent = d.error || '登录失败';
      }
    }
    async function admLogout() {
      await api('/api/admin/logout', {method: 'POST'});
      adminAuthed = false;
      document.getElementById('ov').textContent = '已退出登录';
      clearAdminPanels();
    }
    async function createAccount() {
      if (!adminAuthed) {
        document.getElementById('acctMsg').textContent = '请先登录管理员账号';
        return;
      }
      const payload = {
        email: document.getElementById('newEmail').value.trim(),
        key: document.getElementById('newKey').value,
        role: document.getElementById('newRole').value,
        status: document.getElementById('newStatus').value,
        note: document.getElementById('newNote').value
      };
      const soulId = document.getElementById('newSoulId').value.trim();
      if (soulId) payload.soulId = soulId;
      const [s, d] = await api('/api/accounts/create', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify(payload)
      });
      if (s === 200) {
        document.getElementById('acctMsg').textContent = '账号创建成功: ' + payload.email;
        document.getElementById('newEmail').value = '';
        document.getElementById('newKey').value = '';
        document.getElementById('newSoulId').value = '';
        document.getElementById('newNote').value = '';
        await loadAccounts();
        await loadAudit();
      } else {
        document.getElementById('acctMsg').textContent = '创建失败: ' + (d.error || s);
      }
    }
    async function setAccountStatus(email, nextStatus) {
      const [s, d] = await api('/api/accounts/status', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({identifier: email, status: nextStatus})
      });
      if (s === 200) {
        document.getElementById('acctMsg').textContent =
          `已更新 ${email} 状态为 ${nextStatus}`;
        await loadAccounts();
        await loadAudit();
      } else {
        document.getElementById('acctMsg').textContent = '更新状态失败: ' + (d.error || s);
      }
    }
    async function toggleAccountRole(email, nextRole) {
      const [s, d] = await api('/api/accounts/update', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({email: email, role: nextRole})
      });
      if (s === 200) {
        document.getElementById('acctMsg').textContent =
          `已更新 ${email} 角色为 ${nextRole}`;
        await loadAccounts();
        await loadAudit();
      } else {
        document.getElementById('acctMsg').textContent = '切换角色失败: ' + (d.error || s);
      }
    }
    async function deleteAccount(email) {
      if (!window.confirm('确认删除账号 ' + email + ' 吗？此操作不可撤销。')) {
        return;
      }
      const [s, d] = await api('/api/accounts/delete', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({email: email})
      });
      if (s === 200) {
        document.getElementById('acctMsg').textContent = '已删除账号: ' + email;
        await loadAccounts();
        await loadAudit();
      } else {
        document.getElementById('acctMsg').textContent = '删除失败: ' + (d.error || s);
      }
    }
    async function loadAccounts() {
      const [s, d] = await api('/api/accounts');
      if (s !== 200) return;
      const body = document.querySelector('#acctTbl tbody');
      clearNode(body);
      for (const a of (d.accounts || [])) {
        const tr = document.createElement('tr');
        for (const val of [a.email, a.role, a.soulId || '', a.status, a.note || '']) {
          const td = document.createElement('td');
          td.textContent = val == null ? '' : String(val);
          tr.appendChild(td);
        }
        const actionTd = document.createElement('td');
        const wrap = document.createElement('div');
        wrap.className = 'actions';

        const statusBtn = document.createElement('button');
        const isActive = a.status === 'active';
        statusBtn.textContent = isActive ? '封禁' : '解封';
        statusBtn.addEventListener('click', () => {
          setAccountStatus(a.email, isActive ? 'banned' : 'active');
        });
        wrap.appendChild(statusBtn);

        const roleBtn = document.createElement('button');
        const nextRole = a.role === 'admin' ? 'player' : 'admin';
        roleBtn.textContent = a.role === 'admin' ? '降为玩家' : '设为管理员';
        roleBtn.addEventListener('click', () => {
          toggleAccountRole(a.email, nextRole);
        });
        wrap.appendChild(roleBtn);

        const delBtn = document.createElement('button');
        delBtn.className = 'danger';
        delBtn.textContent = '删除';
        delBtn.addEventListener('click', () => {
          deleteAccount(a.email);
        });
        wrap.appendChild(delBtn);

        actionTd.appendChild(wrap);
        tr.appendChild(actionTd);
        body.appendChild(tr);
      }
    }
    async function loadAudit() {
      const [s, d] = await api('/api/audit');
      if (s !== 200) return;
      const body = document.querySelector('#audTbl tbody');
      clearNode(body);
      for (const x of (d.items || [])) {
        const ts = x.tsMs || x.ts_ms || '';
        const act = x.action || x.event_type || (x.cmd ? 'ingame_cmd' : '');
        const detail = {};
        const skip = new Set(['seq', 'tsMs', 'ts_ms', 'action', 'event_type']);
        for (const [k, v] of Object.entries(x)) {
          if (!skip.has(k)) {
            detail[k] = v;
          }
        }
        appendRow(body, [ts, act, JSON.stringify(detail)]);
      }
    }
    async function loadBackupStatus() {
      const [s, d] = await api('/api/backup-status');
      const box = document.getElementById('backupBox');
      if (s !== 200) {
        box.textContent = '备份状态加载失败: ' + (d.error || s);
        return;
      }
      box.textContent = JSON.stringify(d);
    }
    async function loadActivationTokens(interactive) {
      if (!adminAuthed) {
        if (interactive) {
          document.getElementById('issuedTokMsg').textContent = '请先登录管理员账号';
        }
        return;
      }
      const [s, d] = await api('/api/activation-tokens');
      if (s !== 200) return;
      const body = document.querySelector('#tokTbl tbody');
      clearNode(body);
      for (const item of (d.items || [])) {
        appendRow(body, [item.email, item.tokenPreview, item.expiresInSec]);
      }
    }
    async function issueActivationToken() {
      if (!adminAuthed) {
        document.getElementById('issuedTokMsg').textContent = '请先登录管理员账号';
        return;
      }
      const email = document.getElementById('issueEmail').value.trim();
      if (!email) {
        document.getElementById('issuedTokMsg').textContent = '请输入目标邮箱';
        return;
      }
      const [s, d] = await api('/api/activation-tokens', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({email: email})
      });
      const msgEl = document.getElementById('issuedTokMsg');
      clearNode(msgEl);
      if (s === 200 && d.ok) {
        const fullUrl = (location.origin || '') + BASE + (d.activateUrl || '');
        const textNode = document.createTextNode(
          `签发成功 (${d.email}) 令牌: ${d.token} 链接: `
        );
        msgEl.appendChild(textNode);
        if (isSafeUrl(fullUrl)) {
          const link = document.createElement('a');
          link.href = fullUrl;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.textContent = fullUrl;
          msgEl.appendChild(link);
        } else {
          msgEl.appendChild(document.createTextNode(fullUrl));
        }
        document.getElementById('issueEmail').value = '';
        await loadActivationTokens(false);
      } else {
        msgEl.textContent = '签发失败: ' + (d.error || s);
      }
    }
    function renderPortalModules() {
      const list = document.getElementById('modList');
      clearNode(list);
      portalModules.forEach((mod, idx) => {
        const box = document.createElement('div');
        box.className = 'mod-item';

        const row1 = document.createElement('div');
        row1.className = 'row';

        const idIn = document.createElement('input');
        idIn.placeholder = '模块ID';
        idIn.value = mod.id || '';
        idIn.addEventListener('input', () => { mod.id = idIn.value; });
        row1.appendChild(idIn);

        const titleIn = document.createElement('input');
        titleIn.placeholder = '标题';
        titleIn.value = mod.title || '';
        titleIn.addEventListener('input', () => { mod.title = titleIn.value; });
        row1.appendChild(titleIn);

        const badgeIn = document.createElement('input');
        badgeIn.placeholder = '徽标（可选）';
        badgeIn.value = mod.badge || '';
        badgeIn.addEventListener('input', () => { mod.badge = badgeIn.value; });
        row1.appendChild(badgeIn);

        const typeSel = document.createElement('select');
        for (const optVal of ['markdown', 'link']) {
          const opt = document.createElement('option');
          opt.value = optVal;
          opt.textContent = optVal;
          if ((mod.type || 'markdown') === optVal) opt.selected = true;
          typeSel.appendChild(opt);
        }
        typeSel.addEventListener('change', () => { mod.type = typeSel.value; });
        row1.appendChild(typeSel);

        const enLbl = document.createElement('label');
        enLbl.className = 'chk';
        const enChk = document.createElement('input');
        enChk.type = 'checkbox';
        enChk.checked = mod.enabled !== false;
        enChk.addEventListener('change', () => { mod.enabled = enChk.checked; });
        enLbl.appendChild(enChk);
        enLbl.appendChild(document.createTextNode('启用'));
        row1.appendChild(enLbl);

        const rmBtn = document.createElement('button');
        rmBtn.className = 'danger';
        rmBtn.textContent = '删除模块';
        rmBtn.addEventListener('click', () => {
          portalModules.splice(idx, 1);
          renderPortalModules();
        });
        row1.appendChild(rmBtn);
        box.appendChild(row1);

        const row2 = document.createElement('div');
        row2.className = 'row';
        row2.style.marginTop = '6px';

        const urlIn = document.createElement('input');
        urlIn.placeholder = '链接 URL（type=link 时使用）';
        urlIn.value = mod.url || '';
        urlIn.addEventListener('input', () => { mod.url = urlIn.value; });
        row2.appendChild(urlIn);

        const contentIn = document.createElement('textarea');
        contentIn.placeholder = '内容正文';
        contentIn.value = mod.content || '';
        contentIn.addEventListener('input', () => { mod.content = contentIn.value; });
        row2.appendChild(contentIn);

        box.appendChild(row2);
        list.appendChild(box);
      });
    }
    function addModuleRow() {
      if (!adminAuthed) {
        document.getElementById('modMsg').textContent = '请先登录管理员账号';
        return;
      }
      portalModules.push({
        id: 'mod-' + (portalModules.length + 1),
        title: '',
        badge: '',
        type: 'markdown',
        content: '',
        url: '',
        enabled: true
      });
      renderPortalModules();
    }
    async function loadPortalModules() {
      const [s, d] = await api('/api/portal-modules');
      if (s !== 200) return;
      portalModules = (d.modules || []).map((m) => ({
        id: m.id || '',
        title: m.title || '',
        badge: m.badge || '',
        type: m.type === 'link' ? 'link' : 'markdown',
        content: m.content || '',
        url: m.url || '',
        enabled: m.enabled !== false
      }));
      renderPortalModules();
    }
    async function savePortalModules() {
      if (!adminAuthed) {
        document.getElementById('modMsg').textContent = '请先登录管理员账号';
        return;
      }
      const [s, d] = await api('/api/portal-modules', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({modules: portalModules})
      });
      if (s === 200) {
        document.getElementById('modMsg').textContent =
          `已保存 ${(d.modules || []).length} 个门户模块`;
        await loadPortalModules();
        await loadAudit();
      } else {
        document.getElementById('modMsg').textContent = '保存失败: ' + (d.error || s);
      }
    }
    async function loadAll(interactive) {
      const [sOv, dOv] = await api('/api/overview');
      if (sOv === 401) {
        adminAuthed = false;
        clearAdminPanels();
        document.getElementById('ov').textContent =
          interactive ? '请先登录管理员账号后再刷新' : '请先登录管理员账号';
        return;
      }
      if (sOv !== 200) {
        document.getElementById('ov').textContent = '状态加载失败: ' + (dOv.error || sOv);
        return;
      }
      adminAuthed = true;
      document.getElementById('ov').textContent = JSON.stringify(dOv);
      await Promise.all([
        loadAccounts(),
        loadAudit(),
        loadPortalModules(),
        loadBackupStatus(),
        loadActivationTokens(false)
      ]);
    }
    loadAll(false);
  </script>
"""
