"""Self-contained interactive HTML pages for /portal, /activate, and /admin."""

from __future__ import annotations

from onelife_portal.pages_admin import ADMIN_HTML
from onelife_portal.pages_portal import ACTIVATE_HTML, PORTAL_HTML
from onelife_portal.pages_styles import BASE_CSS as _BASE_CSS

__all__ = ["ACTIVATE_HTML", "ADMIN_HTML", "PORTAL_HTML", "_BASE_CSS"]
