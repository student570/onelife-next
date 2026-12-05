"""Shared i18n JS helpers and top navigation bar for Web Portal HTML pages."""

from __future__ import annotations

PORTAL_I18N_JS: str = """
    const CAUSE_ZH = {
      old_age: '寿终正寝',
      starvation: '饥饿',
      bleeding: '失血过多',
      hazard: '野外危险',
      snake_bite: '蛇毒',
      murder: '遇害',
      combat: '战斗身亡',
      suicide: '主动离世',
      apocalypse: '世界末日',
      fever: '黄热病',
      disconnect: '离线超时',
      kicked: '被移出'
    };
    const BOND_ZH = {
      lover: '恋人',
      bestie: '朋友',
      bro: '兄弟',
      family: '家人'
    };
    const REL_EVENT_ZH = {
      formed: '结缘',
      golden_couple: '金婚恋人',
      dissolved: '解除关系'
    };
    const ROLE_ZH = {
      player: '玩家',
      admin: '管理员'
    };
    const ERR_ZH = {
      invalid_credentials: '账号或密钥不正确',
      rate_limited: '操作过于频繁，请稍后再试',
      invalid_json: '请求格式无效',
      missing_soul_id_or_key: '请填写完整的灵魂 ID 与登录密钥',
      invalid_or_expired_token: '激活令牌无效或已过期，请联系管理员重新签发',
      player_auth_required: '请先登录后再继续操作',
      account_inactive_or_missing: '账号不存在或已被停用/封禁',
      invalid_soul_id: '灵魂名称必须为 2～4 个简体汉字',
      bind_soul_failed: '灵魂名称绑定失败，可能已被占用或格式不合法'
        + '（灵魂名称必须为 2～4 个简体汉字）',
      bind_soul_unavailable: '灵魂绑定服务暂时不可用，请稍后重试',
      soul_already_bound: '该灵魂 ID 已被其他账号绑定',
      admin_upstream_unreachable: '无法连接游戏服务器，请稍后再试',
      upstream_unavailable: '上游服务暂不可用，请稍后再试',
      admin_server_error: '游戏服务器返回异常，请稍后再试',
      admin_server_unreachable: '游戏服务器当前不可达，请稍后再试',
      invalid_upstream_json: '上游响应格式异常',
      invalid_upstream_account: '账号信息异常，请联系管理员',
      admin_auth_required: '请先登录管理员账号',
      admin_auth_failed: '管理员账号或密钥验证失败',
      admin_account_revoked: '管理员权限已被撤销',
      server_busy: '服务器繁忙，请稍后重试',
      bad_request: '请求参数有误',
      payload_too_large: '请求内容过大',
      not_found: '请求的资源不存在'
    };
    function fmtTs(ms) {
      const n = Number(ms);
      if (!Number.isFinite(n) || n <= 0) return '-';
      const d = new Date(n);
      if (Number.isNaN(d.getTime())) return '-';
      const pad = (v) => String(v).padStart(2, '0');
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
        + `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
    function errText(code, status) {
      if (typeof code === 'string' && code.trim()) {
        const key = code.trim();
        if (ERR_ZH[key]) return ERR_ZH[key];
        return key;
      }
      if (status) return `请求失败 (HTTP ${status})`;
      return '请求失败，请稍后重试';
    }
    function clearNode(el) {
      while (el.firstChild) el.removeChild(el.firstChild);
    }
    function appendRow(parent, cells, tagName) {
      const tr = document.createElement('tr');
      for (const val of cells) {
        const cell = document.createElement(tagName || 'td');
        cell.textContent = val == null ? '' : String(val);
        tr.appendChild(cell);
      }
      parent.appendChild(tr);
    }
    function appendEmptyRow(parent, colSpan, text) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.colSpan = colSpan;
      td.className = 'empty-row';
      td.textContent = text;
      tr.appendChild(td);
      parent.appendChild(tr);
    }
    function bindEnter(ids, fn) {
      for (const id of ids) {
        const el = document.getElementById(id);
        if (el) el.addEventListener('keydown', (e) => { if (e.key === 'Enter') fn(); });
      }
    }
    function renderAccountCard(container, data) {
      clearNode(container);
      const acc = (data && data.account) || {};
      const stats = acc.stats || {};
      const meta = document.createElement('div');
      meta.className = 'account-meta';
      const emailSpan = document.createElement('span');
      emailSpan.textContent = '邮箱: ' + (acc.email || '-');
      const soulSpan = document.createElement('span');
      soulSpan.textContent = '灵魂 ID: ' + (acc.soulId || '未绑定');
      const roleBadge = document.createElement('span');
      roleBadge.className = 'badge';
      roleBadge.textContent = ROLE_ZH[acc.role] || acc.role || '玩家';
      meta.appendChild(emailSpan);
      meta.appendChild(soulSpan);
      meta.appendChild(roleBadge);
      container.appendChild(meta);
      const grid = document.createElement('div');
      grid.className = 'stats-grid';
      const items = [
        ['历世数', stats.lifeCount ?? 0],
        ['最高享年', stats.maxAgeYears ?? 0],
        ['累计年数', stats.totalYears ?? 0],
        ['夏娃次数', stats.eveCount ?? 0]
      ];
      for (const [label, val] of items) {
        const card = document.createElement('div');
        card.className = 'stat-card';
        const lEl = document.createElement('div');
        lEl.className = 'stat-label';
        lEl.textContent = label;
        const vEl = document.createElement('div');
        vEl.className = 'stat-val';
        vEl.textContent = String(val);
        card.appendChild(lEl);
        card.appendChild(vEl);
        grid.appendChild(card);
      }
      container.appendChild(grid);
    }
"""


def render_top_nav(active_path: str) -> str:
    """Render shared top navigation links with active highlight."""
    items = (
        ("/portal", "玩家门户"),
        ("/activate", "白名单激活"),
        ("/admin", "管理后台"),
    )
    links: list[str] = []
    for href, label in items:
        cls = ' class="active"' if href == active_path else ""
        links.append(f'<a href="{href}"{cls}>{label}</a>')
    return '<nav class="top-nav"><span class="nav-brand">OneLife</span>' + "".join(links) + "</nav>"
