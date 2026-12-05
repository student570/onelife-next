"""Regression tests for Wave 2 Track UX-Impl-C Web Portal UX & i18n upgrades."""

from __future__ import annotations

from onelife_portal.pages import ACTIVATE_HTML, ADMIN_HTML, PORTAL_HTML
from onelife_portal.pages_portal_i18n import PORTAL_I18N_JS, render_top_nav
from onelife_portal.pages_styles import BASE_CSS


def test_viewport_top_nav_and_csp_safety_across_all_pages() -> None:
    for html in (PORTAL_HTML, ACTIVATE_HTML, ADMIN_HTML):
        assert 'name="viewport"' in html
        assert 'class="top-nav"' in html
        assert 'class="page-wrap"' in html
        assert "innerHTML" not in html
        assert "/portal" in html
        assert "/activate" in html
        assert "/admin" in html

    assert 'href="/portal" class="active"' in render_top_nav("/portal")
    assert 'href="/activate" class="active"' in render_top_nav("/activate")
    assert 'href="/admin" class="active"' in render_top_nav("/admin")


def test_styles_contain_responsive_layout_and_component_classes() -> None:
    for css_token in (
        "max-width:1080px",
        ".top-nav",
        ".stats-grid",
        ".stat-card",
        ".tab-btn.active",
        ".table-wrap{overflow-x:auto",
        ".empty-row",
        "@media (max-width:640px)",
    ):
        assert css_token in BASE_CSS


def test_portal_i18n_mappings_and_helpers_present() -> None:
    for token in (
        "CAUSE_ZH",
        "BOND_ZH",
        "REL_EVENT_ZH",
        "ERR_ZH",
        "function fmtTs(ms)",
        "function errText(code, status)",
        "寿终正寝",
        "金婚恋人",
        "账号或密钥不正确",
    ):
        assert token in PORTAL_I18N_JS
        assert token in PORTAL_HTML
        assert token in ACTIVATE_HTML


def test_portal_structured_account_card_boards_enter_and_anchors() -> None:
    # Structured account card instead of raw JSON.stringify(d)
    assert "JSON.stringify(d)" not in PORTAL_HTML
    for expected in (
        "renderAccountCard",
        "stats-grid",
        "stat-card",
        "历世数",
        "最高享年",
        "累计年数",
        "夏娃次数",
        "boardSummary",
        "排名",
        "empty-row",
        "bindEnter",
        "e.key === 'Enter'",
        "errText(d.error",
        "CAUSE_ZH[i.cause]",
        "BOND_ZH[r.type]",
        "REL_EVENT_ZH[r.event]",
        "fmtTs(r.ts)",
        # Existing test anchors preserved
        "Math.max(total, relationsTotal)",
        "条关系，",
        "isSafeUrl",
        "bindSoulBox",
        "clearHistoryView",
        "initPortal()",
    ):
        assert expected in PORTAL_HTML, f"Missing {expected!r} in PORTAL_HTML"


def test_activate_success_portal_cta_and_enter_submit() -> None:
    for expected in (
        "cta-link",
        "前往玩家门户 (/portal)",
        "e.key === 'Enter'",
        "errText(d.error, r.status)",
    ):
        assert expected in ACTIVATE_HTML


def test_admin_table_wrap_and_bilingual_dropdowns() -> None:
    for expected in (
        'class="table-wrap"',
        "玩家 (player)",
        "管理员 (admin)",
        "正常 (active)",
        "停用 (disabled)",
        "封禁 (banned)",
    ):
        assert expected in ADMIN_HTML
