"""Regression tests for Web Portal soul naming (2-4 simplified Chinese) and i18n updates."""

from __future__ import annotations

import pytest
from onelife_portal.pages_portal import ACTIVATE_HTML, PORTAL_HTML
from onelife_portal.pages_portal_i18n import PORTAL_I18N_JS
from onelife_portal.routes_portal import SOUL_ID_ERROR_MSG, is_valid_soul_id


def test_portal_i18n_bestie_renamed_to_friend_and_soul_hint_present() -> None:
    assert "bestie: '朋友'" in PORTAL_I18N_JS
    assert "bestie: '挚友'" not in PORTAL_I18N_JS
    assert SOUL_ID_ERROR_MSG in PORTAL_I18N_JS
    assert SOUL_ID_ERROR_MSG in PORTAL_HTML
    assert SOUL_ID_ERROR_MSG in ACTIVATE_HTML


@pytest.mark.parametrize(
    "bad_soul",
    [
        "",
        "风",
        "一二三四五",
        "Soul",
        "1234",
        "风1",
        "风_月",
        "风 月",
        "龍馬",
        "愛國",
        "繁體",
    ],
)
def test_portal_is_valid_soul_id_rejects_invalid_and_traditional(bad_soul: str) -> None:
    assert is_valid_soul_id(bad_soul) is False


@pytest.mark.parametrize("good_soul", ["清风", "李小龙", "清风明月"])
def test_portal_is_valid_soul_id_accepts_2_to_4_simplified_chinese(good_soul: str) -> None:
    assert is_valid_soul_id(good_soul) is True
