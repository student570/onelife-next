"""Shared CSS styles for Web Portal HTML pages."""

from __future__ import annotations

BASE_CSS: str = """
*{box-sizing:border-box}
body{font-family:system-ui,sans-serif;background:#1e1610;color:#f1e6d2;margin:0;padding:24px}
.page-wrap{max-width:1080px;margin:0 auto}
.top-nav{display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:10px 14px;
margin-bottom:18px;background:#2a1f17;border:1px solid #8a6223;border-radius:8px}
.nav-brand{font-weight:700;color:#d99b38;margin-right:auto;letter-spacing:.5px}
.top-nav a{color:#f1e6d2;text-decoration:none;padding:5px 10px;border-radius:4px;font-size:14px}
.top-nav a:hover{background:#3d2d20;color:#ffd759}
.top-nav a.active{background:#8a6223;color:#fff;font-weight:600}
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
.tab-btn{background:#3a2b1f;border-color:#6d4e1f;color:#e8d6b8}
.tab-btn.active{background:#c2872b;border-color:#ffd759;color:#1a120c;font-weight:700}
.table-wrap{overflow-x:auto;width:100%}
table{width:100%;border-collapse:collapse;margin-top:8px}
th,td{border-bottom:1px solid #443326;padding:6px 8px;text-align:left;font-size:14px;
vertical-align:top;white-space:nowrap}
th{color:#d99b38}
.empty-row{text-align:center;color:#b8a890;padding:14px 8px;white-space:normal}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.msg{margin-top:8px;color:#ffd759;word-break:break-word}
.muted{color:#b8a890;font-size:13px}
.summary-bar{margin-top:8px;padding:6px 10px;background:#221913;border:1px solid #443326;
border-radius:6px;font-size:13px}
.stats-grid{display:grid;grid-template-columns:repeat(4,minmax(120px,1fr));gap:10px;margin-top:10px}
.stat-card{background:#221913;border:1px solid #443326;border-radius:6px;padding:10px 12px}
.stat-label{color:#b8a890;font-size:12px}
.stat-val{color:#ffd759;font-size:20px;font-weight:700;margin-top:2px}
.account-meta{display:flex;gap:12px;flex-wrap:wrap;align-items:center;color:#f1e6d2;font-size:14px}
.badge{display:inline-block;padding:2px 6px;border-radius:4px;background:#5e4217;
color:#ffd759;font-size:12px;margin-left:6px}
.mod-item{border:1px solid #443326;border-radius:6px;padding:10px;margin-top:8px;
background:#221913}
.mod-content{margin-top:6px;white-space:pre-wrap;line-height:1.5}
.actions{display:flex;gap:6px;flex-wrap:wrap}
a{color:#ffd759}
.cta-link{display:inline-block;margin-top:8px;padding:6px 12px;border-radius:4px;
background:#8a6223;color:#fff;text-decoration:none;font-weight:600}
.cta-link:hover{background:#b8822e}
label.chk{display:inline-flex;align-items:center;gap:4px;font-size:14px}
@media (max-width:640px){
  body{padding:12px}
  .card{padding:12px}
  .stats-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .row input:not([type=checkbox]),.row select,.row button{flex:1 1 100%}
  .top-nav{gap:6px}
}
"""
