"""Round-2 web-portal fixes: createOnly 409 Conflict and bounded session version caches."""

from __future__ import annotations

import json
from pathlib import Path

import anyio
from onelife_portal.server import (
    _MAX_SUBJECT_MIN_VERSIONS,  # pyright: ignore[reportPrivateUsage]
    WebPortalServer,
)
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import PersistenceWorker


def test_r2_portal_create_account_409_and_min_version_cache_cap(tmp_path: Path) -> None:
    db_path = tmp_path / "portal.sqlite"
    # 1. Bounded LRU cap on _player_min_versions & _admin_min_versions
    srv = WebPortalServer(
        db_path=db_path,
        admin_port=1,
        admin_token="tok",  # noqa: S106
    )
    for i in range(_MAX_SUBJECT_MIN_VERSIONS + 25):
        srv._revoke_subject_sessions(f"user{i}@example.com", kinds=("player", "admin"))  # pyright: ignore[reportPrivateUsage]
    assert len(srv._player_min_versions) == _MAX_SUBJECT_MIN_VERSIONS  # pyright: ignore[reportPrivateUsage]
    assert len(srv._admin_min_versions) == _MAX_SUBJECT_MIN_VERSIONS  # pyright: ignore[reportPrivateUsage]
    assert "user0@example.com" not in srv._player_min_versions  # pyright: ignore[reportPrivateUsage]
    assert f"user{_MAX_SUBJECT_MIN_VERSIONS + 24}@example.com" in srv._player_min_versions  # pyright: ignore[reportPrivateUsage]

    # 2. /api/accounts/create forwards createOnly=True and returns 409 on duplicate email
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    store.upsert_account("admin@test.com", "adminkey", role=RoleLevel.ADMIN, soul_id="AdminSoul")
    store.upsert_account("dup@test.com", "origkey", role=RoleLevel.PLAYER, soul_id="DupSoul")
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="secret-tok",  # noqa: S106
            account_store=store,
            persistence=worker,
            status_provider=lambda: AdminStatusSnapshot(tick=0, connections=0),
        )

        async def _run() -> tuple[int, dict[str, object]]:
            status_out = 0
            body_out: dict[str, object] = {}
            async with anyio.create_task_group() as tg:
                admin_port = await tg.start(admin_srv.serve)
                portal = WebPortalServer(
                    host="127.0.0.1",
                    port=0,
                    db_path=db_path,
                    admin_port=admin_port,
                    admin_token="secret-tok",  # noqa: S106
                )
                portal_port = await tg.start(portal.serve)

                async def _http(
                    method: str, path: str, body: dict[str, object], cookie: str = ""
                ) -> tuple[int, dict[str, str], dict[str, object]]:
                    raw = json.dumps(body).encode("utf-8")
                    hdrs = (
                        f"{method} {path} HTTP/1.1\r\n"
                        f"Host: 127.0.0.1:{portal_port}\r\n"
                        "Content-Type: application/json\r\n"
                        f"Content-Length: {len(raw)}\r\n"
                        "Connection: close\r\n"
                    )
                    if cookie:
                        hdrs += f"Cookie: {cookie}\r\n"
                    async with await anyio.connect_tcp("127.0.0.1", portal_port) as s:
                        await s.send(hdrs.encode("ascii") + b"\r\n" + raw)
                        chunks: list[bytes] = []
                        while True:
                            try:
                                data = await s.receive(65536)
                            except anyio.EndOfStream:
                                break
                            if not data:
                                break
                            chunks.append(data)
                    full = b"".join(chunks)
                    head, _, bdy = full.partition(b"\r\n\r\n")
                    lines = head.decode("latin1").split("\r\n")
                    code = int(lines[0].split(" ", 2)[1])
                    resp_hdrs: dict[str, str] = {}
                    for ln in lines[1:]:
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            resp_hdrs[k.strip().lower()] = v.strip()
                    return code, resp_hdrs, json.loads(bdy.decode("utf-8"))

                st_l, hdrs_l, _ = await _http(
                    "POST", "/api/admin/login", {"identifier": "admin@test.com", "key": "adminkey"}
                )
                assert st_l == 200
                cookie_val = hdrs_l["set-cookie"].split(";", 1)[0]
                status_out, _, body_out = await _http(
                    "POST",
                    "/api/accounts/create",
                    {"email": "dup@test.com", "key": "overwrite_attempt", "role": "player"},
                    cookie=cookie_val,
                )
                tg.cancel_scope.cancel()
            return status_out, body_out

        status_c, resp_c = anyio.run(_run)
        assert status_c == 409
        assert resp_c.get("error") == "account_already_exists"
        assert store.authenticate("dup@test.com", "origkey").ok is True
    finally:
        worker.shutdown_and_flush()
