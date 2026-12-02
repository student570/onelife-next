"""Publish incremental client assets, PCK, and update_manifest.json to Cloudflare R2.

Zero ``os.environ`` usage: R2 credentials are loaded exclusively from ``--config`` JSON
(chmod 600), matching ``onelife_server.persistence.r2_backup``.
Supports passing ``--manifest`` multiple times to merge Windows & Linux platform entries
into a single unified ``updates/update_manifest.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, cast

from onelife_server.persistence.r2_backup import R2BackupClient, R2Config


def load_r2_client(config_path: Path) -> R2BackupClient:
    """Load R2BackupClient strictly from a chmod 600 JSON config file."""
    raw_cfg: object = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw_cfg, dict):
        raise ValueError("R2 config must be a JSON object")
    cfg = {str(k): v for k, v in cast(dict[object, object], raw_cfg).items()}
    access_key_id = str(cfg.get("access_key_id", "")).strip()
    secret_access_key = str(cfg.get("secret_access_key", "")).strip()
    if not access_key_id or not secret_access_key:
        raise ValueError("R2 credentials missing in --config JSON")
    raw_allow = cfg.get("allow_insecure_http", False)
    if not isinstance(raw_allow, bool):
        raise ValueError("allow_insecure_http must be a boolean")
    return R2BackupClient(
        R2Config(
            endpoint_url=str(cfg.get("endpoint_url", "")).strip(),
            bucket=str(cfg.get("bucket", "")).strip(),
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region=str(cfg.get("region", "auto")).strip() or "auto",
            prefix=str(cfg.get("prefix", "")),
            timeout_sec=float(str(cfg.get("timeout_sec", 60.0))),
            allow_insecure_http=raw_allow,
        )
    )


def merge_update_manifests(manifests: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge one or more per-platform update_manifest dicts into a unified manifest."""
    if not manifests:
        raise ValueError("At least one update_manifest.json is required")
    merged: dict[str, Any] = dict(manifests[0])
    merged_platforms: dict[str, Any] = {}
    base_version = str(merged.get("client_version", ""))
    for m in manifests:
        if str(m.get("client_version", "")) != base_version:
            raise ValueError(
                f"Manifest client_version mismatch: {m.get('client_version')!r} != {base_version!r}"
            )
        plats_raw: object = m.get("platforms", {})
        if isinstance(plats_raw, dict):
            for plat_k, plat_v in cast(dict[str, object], plats_raw).items():
                merged_platforms[plat_k] = plat_v
    merged["platforms"] = merged_platforms
    return merged


def collect_upload_items(
    manifest_pairs: list[tuple[dict[str, Any], Path]],
    *,
    assets_dir: Path,
) -> list[tuple[Path, str]]:
    """Collect deduplicated (local_path, r2_key) pairs referenced across manifests."""
    seen_keys: set[str] = set()
    items: list[tuple[Path, str]] = []

    def _add(local_path: Path, r2_key: str) -> None:
        if r2_key in seen_keys:
            return
        seen_keys.add(r2_key)
        items.append((local_path, r2_key))

    for manifest, release_dir in manifest_pairs:
        platforms_raw: object = manifest.get("platforms", {})
        if isinstance(platforms_raw, dict):
            for plat_val in cast(dict[str, object], platforms_raw).values():
                if not isinstance(plat_val, dict):
                    continue
                pck_raw = cast(dict[str, object], plat_val).get("pck")
                if isinstance(pck_raw, dict):
                    pck_d = cast(dict[str, object], pck_raw)
                    pck_name = str(pck_d.get("filename", "") or pck_d.get("path", "")).strip()
                    r2_key = str(pck_d.get("r2_key", "")).strip()
                    if pck_name and r2_key:
                        local_pck = release_dir / pck_name
                        if local_pck.is_file():
                            _add(local_pck, r2_key)

        assets_raw: object = manifest.get("assets", [])
        if isinstance(assets_raw, list):
            for entry in cast(list[object], assets_raw):
                if not isinstance(entry, dict):
                    continue
                ed = cast(dict[str, object], entry)
                rel = str(ed.get("path", "")).strip()
                r2_key = str(ed.get("r2_key", "")).strip()
                if not rel or not r2_key:
                    continue
                local_asset = assets_dir / rel
                if not local_asset.is_file():
                    raise FileNotFoundError(f"Asset listed in manifest not found: {local_asset}")
                _add(local_asset, r2_key)
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Upload incremental delta assets, PCK, and update_manifest.json to R2"
    )
    parser.add_argument(
        "--config", type=Path, required=True, help="Path to chmod 600 R2 JSON config"
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        action="append",
        required=True,
        help="Path to update_manifest.json (repeatable to merge windows + linux)",
    )
    parser.add_argument(
        "--assets-dir", type=Path, required=True, help="Path to staged client_assets dir"
    )
    parser.add_argument(
        "--manifest-r2-key",
        type=str,
        default="updates/update_manifest.json",
        help="Target R2 object key for latest update_manifest.json",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Print planned uploads without sending"
    )
    args = parser.parse_args(argv)

    assets_dir: Path = args.assets_dir.resolve()
    manifest_pairs: list[tuple[dict[str, Any], Path]] = []
    for mp in args.manifest:
        resolved = Path(mp).resolve()
        raw_manifest: object = json.loads(resolved.read_text(encoding="utf-8"))
        if not isinstance(raw_manifest, dict):
            print(f"[R2 PUBLISH ERROR] {resolved} must be a JSON object", file=sys.stderr)
            return 1
        manifest_pairs.append((cast(dict[str, Any], raw_manifest), resolved.parent))

    merged = merge_update_manifests([m for m, _ in manifest_pairs])
    items = collect_upload_items(manifest_pairs, assets_dir=assets_dir)
    merged_bytes = (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    if args.dry_run:
        total_bytes = sum(p.stat().st_size for p, _ in items) + len(merged_bytes)
        plats = sorted(cast(dict[str, Any], merged.get("platforms", {})).keys())
        print(
            f"[R2 DRY-RUN] platforms={plats} files={len(items) + 1} "
            f"total_bytes={total_bytes} manifest_key={args.manifest_r2_key}"
        )
        return 0

    client = load_r2_client(args.config)
    existing_keys = {obj.key for obj in client.list_objects(prefix="")}
    uploaded = 0
    skipped = 0
    for local_path, r2_key in items:
        if r2_key in existing_keys:
            skipped += 1
            continue
        client.put_file(r2_key, local_path)
        uploaded += 1

    with tempfile.NamedTemporaryFile(mode="wb", suffix=".json", delete=False) as tf:
        tf.write(merged_bytes)
        tmp_manifest = Path(tf.name)
    try:
        client.put_file(args.manifest_r2_key, tmp_manifest, content_type="application/json")
    finally:
        tmp_manifest.unlink(missing_ok=True)
    print(
        f"[R2 PUBLISH OK] uploaded={uploaded} skipped_existing={skipped} "
        f"manifest_key={args.manifest_r2_key}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
