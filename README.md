# OneLife-Next

Modernized Python + Godot 4 re-implementation of *One Hour One Life* (OneLifeData7 v441 compatibility baseline).

## Repository Layout

- `packages/schema/`: Shared `msgspec` protocol, asset, and bundle schemas plus GDScript codegen (`onelife_schema.codegen`).
- `packages/asset-compiler/`: Compiles upstream `OneLifeData7` raw assets into deterministic server/client bundles, sprite atlases, and audio.
- `packages/server/`: Authoritative 20 Hz simulation core, world tick engine, WebSocket gateway, SQLite WAL persistence, and R2 backup tooling.
- `packages/web-portal/`: Read-only SQLite player portal and loopback-proxied admin console.
- `client/`: Godot 4.3-stable GDScript client, UI panels, editor asset-audit plugin, and headless test suite.
- `scripts/` & `deploy/`: Deterministic release packaging, verification, and hardened systemd service units.
- `docs/`: Architecture notes and phase acceptance reports.

## Quick Verification

```bash
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync basedpyright
uv run --no-sync python -m onelife_schema.codegen --check client/scripts/protocol/generated_protocol.gd
uv run --no-sync pytest -q
```
