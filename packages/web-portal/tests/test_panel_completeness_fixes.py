"""Unit and integration tests for web-portal panel completeness, logging, tokens, and /health."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import cast

import anyio
import h11
import pytest
from onelife_portal.cli import _configure_logging, build_parser  # pyright: ignore[reportPrivateUsage]
from onelife_portal.pages import ACTIVATE_HTML, ADMIN_HTML, PORTAL_HTML
from onelife_portal.server import WebPortalServer
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import PersistenceWorker


async def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    json_body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, object]]:
    body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    hdrs: list[tuple[bytes, bytes]] = [
        (b"host", f"127.0.0.1:{port}".encode("ascii")),
        (b"connection", b"close"),
    ]
    for k, v in (headers or {}).items():
        hdrs.append((k.encode("latin-1"), v.encode("latin-1")))
    if json_body is not None:
        hdrs.append((b"content-type", b"application/json"))
        hdrs.append((b"content-length", str(len(body)).encode("ascii")))

    conn = h11.Connection(h11.CLIENT)
    wire = conn.send(
        h11.Request(method=method.encode("ascii"), target=path.encode("ascii"), headers=hdrs)
    )
    if body:
        wire += conn.send(h11.Data(data=body))
    wire += conn.send(h11.EndOfMessage())

    stream = await anyio.connect_tcp("127.0.0.1", port)
    status = 0
    resp_hdrs: dict[str, str] = {}
    resp_body = bytearray()
    async with stream:
        await stream.send(wire)
        while True:
            ev = conn.next_event()
            if ev is h11.NEED_DATA:
                data = await stream.receive(4096)
                if not data:
                    break
                conn.receive_data(data)
                continue
            if isinstance(ev, h11.Response):
                status = ev.status_code
                resp_hdrs = {
                    k.decode("latin-1").lower(): v.decode("latin-1") for k, v in ev.headers
                }
            elif isinstance(ev, h11.Data):
                resp_body.extend(ev.data)
            elif isinstance(ev, h11.EndOfMessage):
                break
    try:
        raw_dec: object = json.loads(resp_body.decode("utf-8")) if resp_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raw_dec = {}
    if isinstance(raw_dec, dict):
        return (
            status,
            resp_hdrs,
            {str(k): v for k, v in cast(dict[object, object], raw_dec).items()},
        )
    return status, resp_hdrs, {}


def test_health_endpoint_ok_and_degraded(tmp_path: Path) -> None:
    db_path = tmp_path / "health.sqlite"
    missing_db = tmp_path / "missing.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    worker.shutdown_and_flush()

    async def _scenario() -> None:
        async with anyio.create_task_group() as tg:
            portal_ok = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=1,
                admin_token="tok",  # noqa: S106
            )
            port_ok = int(await tg.start(portal_ok.serve))

            portal_bad = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=missing_db,
                admin_port=1,
                admin_token="tok",  # noqa: S106
            )
            port_bad = int(await tg.start(portal_bad.serve))

            s1, _, b1 = await _http_req(port_ok, "GET", "/health")
            assert s1 == 200
            assert b1 == {"status": "ok", "db": "ok"}

            s2, _, b2 = await _http_req(port_ok, "GET", "/admin/health")
            assert s2 == 200
            assert b2 == {"status": "ok", "db": "ok"}

            s3, _, b3 = await _http_req(port_bad, "GET", "/health")
            assert s3 == 503
            assert b3["status"] == "degraded"
            assert b3["db"] == "unavailable"

            tg.cancel_scope.cancel()

    anyio.run(_scenario)


def test_activation_tokens_online_issuance_and_field_compat(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db_path = tmp_path / "portal.sqlite"
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    store.upsert_account("admin@test.com", "ADMKEY", role=RoleLevel.ADMIN, soul_id="AdminSoul")
    store.upsert_account("player@test.com", "PLYKEY", role=RoleLevel.PLAYER, soul_id="PlayerSoul")

    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="secret-tok",  # noqa: S106
            account_store=store,
            persistence=worker,
            status_provider=lambda: AdminStatusSnapshot(tick=1, connections=0),
        )

        async def _scenario() -> None:
            async with anyio.create_task_group() as tg:
                admin_port = int(await tg.start(admin_srv.serve))
                portal = WebPortalServer(
                    host="127.0.0.1",
                    port=0,
                    db_path=db_path,
                    admin_port=admin_port,
                    admin_token="secret-tok",  # noqa: S106
                )
                portal_port = int(await tg.start(portal.serve))

                # 1. /api/portal/login accepts "email" alias
                s_pl, hdrs_pl, b_pl = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"email": "player@test.com", "key": "PLYKEY"},
                )
                assert s_pl == 200 and b_pl.get("ok") is True
                player_cookie = hdrs_pl["set-cookie"].split(";", 1)[0]

                # 2. Unauthenticated & player access to /api/activation-tokens denied
                s_unauth, _, _ = await _http_req(portal_port, "GET", "/api/activation-tokens")
                assert s_unauth == 401
                s_pl_tok, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/activation-tokens",
                    json_body={"email": "invitee@test.com"},
                    headers={"cookie": player_cookie},
                )
                assert s_pl_tok == 401

                # 3. Admin login
                s_al, hdrs_al, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/admin/login",
                    json_body={"identifier": "admin@test.com", "key": "ADMKEY"},
                )
                assert s_al == 200
                admin_cookie = hdrs_al["set-cookie"].split(";", 1)[0]

                # 4. CSRF check on POST /api/activation-tokens
                s_csrf, _, b_csrf = await _http_req(
                    portal_port,
                    "POST",
                    "/api/activation-tokens",
                    json_body={"email": "invitee@test.com"},
                    headers={"cookie": admin_cookie, "origin": "https://evil.example"},
                )
                assert s_csrf == 403 and b_csrf.get("error") == "csrf_origin_mismatch"

                # 5. Admin issues activation token online (auto high-entropy)
                with caplog.at_level(logging.INFO, logger="onelife_portal.server"):
                    s_iss, _, b_iss = await _http_req(
                        portal_port,
                        "POST",
                        "/api/activation-tokens",
                        json_body={"email": "Invitee@Test.com"},
                        headers={"cookie": admin_cookie},
                    )
                assert s_iss == 200
                assert b_iss.get("ok") is True
                assert b_iss.get("email") == "invitee@test.com"
                issued_tok = str(b_iss["token"])
                assert len(issued_tok) >= 24
                assert b_iss.get("activateUrl") == f"/activate#token={issued_tok}"
                assert any(
                    "portal_admin_audit" in rec.message and "activation_token_issue" in rec.message
                    for rec in caplog.records
                )

                # 6. Admin lists active unconsumed tokens (masked preview)
                s_list, _, b_list = await _http_req(
                    portal_port,
                    "GET",
                    "/api/activation-tokens",
                    headers={"cookie": admin_cookie},
                )
                assert s_list == 200
                assert b_list.get("total") == 1
                items = cast(list[dict[str, object]], b_list["items"])
                assert items[0]["email"] == "invitee@test.com"
                assert items[0]["tokenPreview"] != issued_tok
                assert "..." in str(items[0]["tokenPreview"])

                # 7. Invitee activates account using the issued token
                s_act, _, b_act = await _http_req(
                    portal_port,
                    "POST",
                    "/api/activate",
                    json_body={"token": issued_tok, "soulId": "InviteeSoul", "key": "INVKEY"},
                )
                assert s_act == 200 and b_act.get("ok") is True

                # Token consumed -> list is now empty
                s_list2, _, b_list2 = await _http_req(
                    portal_port,
                    "GET",
                    "/api/activation-tokens",
                    headers={"cookie": admin_cookie},
                )
                assert s_list2 == 200 and b_list2.get("total") == 0

                # 8. /api/accounts/status accepts "email" alias when "identifier" is omitted
                s_st, _, b_st = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/status",
                    json_body={"email": "player@test.com", "status": "banned"},
                    headers={"cookie": admin_cookie},
                )
                assert s_st == 200 and b_st.get("ok") is True
                # Player session should be revoked immediately after ban
                s_me_after, _, _ = await _http_req(
                    portal_port,
                    "GET",
                    "/api/portal/me",
                    headers={"cookie": player_cookie},
                )
                assert s_me_after == 401

                tg.cancel_scope.cancel()

        anyio.run(_scenario)
    finally:
        worker.shutdown_and_flush()


def test_cli_log_level_argument_and_logging_setup(tmp_path: Path) -> None:
    parser = build_parser()
    args_default = parser.parse_args(["--db", str(tmp_path / "x.sqlite"), "--admin-token", "t"])
    assert args_default.log_level == "INFO"

    args_debug = parser.parse_args(
        ["--db", str(tmp_path / "x.sqlite"), "--admin-token", "t", "--log-level", "debug"]
    )
    assert args_debug.log_level == "DEBUG"

    _configure_logging("INFO")
    assert logging.getLogger().level == logging.INFO


def test_portal_and_admin_html_completeness_and_csp_safety() -> None:
    # Strict CSP / XSS safety: zero innerHTML in any page
    for html in (PORTAL_HTML, ACTIVATE_HTML, ADMIN_HTML):
        assert "innerHTML" not in html

    # Player portal (/portal) required features and session/cache fixes
    for expected in (
        "bindSoulBox",
        "/api/portal/bind-soul",
        "/api/portal/modules",
        "isSafeUrl",
        "refreshBoardsBtn",
        "minAge",
        "eveOnly",
        "prevPageBtn",
        "nextPageBtn",
        "relTbl",
        "clearHistoryView",
        "initPortal()",
        "请先登录",
    ):
        assert expected in PORTAL_HTML, f"Missing {expected!r} in PORTAL_HTML"

    # Ensure unauthenticated init no longer unconditionally calls loadHistory(1) at top level
    assert "loadMe(); loadBoards('longevity'); loadHistory(1);" not in PORTAL_HTML

    # Admin console (/admin) required panels & controls
    for expected in (
        "async function api(",
        "/api/accounts/create",
        "/api/accounts/status",
        "/api/accounts/update",
        "/api/accounts/delete",
        "window.confirm(",
        "a.note",
        "/api/portal-modules",
        "addModuleRow()",
        "savePortalModules()",
        "/api/backup-status",
        "backupBox",
        "/api/activation-tokens",
        "issueActivationToken()",
        "tokTbl",
        "请先登录管理员账号",
    ):
        assert expected in ADMIN_HTML, f"Missing {expected!r} in ADMIN_HTML"
