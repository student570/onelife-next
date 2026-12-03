"""Shared CSS styles for Web Portal HTML pages."""

from __future__ import annotations

BASE_CSS: str = """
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
