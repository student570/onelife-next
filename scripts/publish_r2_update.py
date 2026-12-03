"""Publish incremental client assets, PCK, and update_manifest.json to Cloudflare R2.

Zero ``os.environ`` usage: R2 credentials are loaded exclusively from ``--config`` JSON
(chmod 600), matching ``onelife_server.persistence.r2_backup``.
Supports passing ``--manifest`` multiple times to merge Windows & Linux platform entries
into a single unified ``updates/update_manifest.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import urlparse

from onelife_server.persistence.r2_backup import R2BackupClient, R2Config

CONTENT_ADDRESSED_PREFIX: str = "assets/blobs/"

_SHARED_METADATA_FIELDS: tuple[str, ...] = (
    "schema_version",
    "client_version",
    "min_compatible_version",
    "protocol_version",
    "asset_schema_version",
    "data_version",
    "engine_version",
    "r2_public_base_url",
)


class _R2PutClient(Protocol):
    def put_file(
        self,
        key: str,
        file_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> object: ...


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def is_content_addressed_key(r2_key: str) -> bool:
    """Return True only for immutable content-addressed blob keys (e.g. assets/blobs/...)."""
    return r2_key.startswith(CONTENT_ADDRESSED_PREFIX)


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


def _normalize_assets_signature(manifest: dict[str, Any]) -> dict[str, tuple[int, str, str]]:
    """Build a canonical {path: (size, sha256, r2_key)} map for cross-manifest consistency."""
    assets_raw: object = manifest.get("assets", [])
    if not isinstance(assets_raw, list):
        raise ValueError("Manifest 'assets' field must be a list")
    sig: dict[str, tuple[int, str, str]] = {}
    for entry in cast(list[object], assets_raw):
        if not isinstance(entry, dict):
            raise ValueError("Manifest asset entry must be a JSON object")
        ed = cast(dict[str, object], entry)
        rel = str(ed.get("path", "")).strip()
        raw_size = ed.get("size", 0)
        size = int(raw_size) if isinstance(raw_size, int) and not isinstance(raw_size, bool) else 0
        sha = str(ed.get("sha256", "")).strip().lower()
        r2_key = str(ed.get("r2_key", "")).strip()
        if rel in sig:
            raise ValueError(f"Duplicate asset path {rel!r} in manifest")
        sig[rel] = (size, sha, r2_key)
    return sig


def merge_update_manifests(manifests: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge one or more per-platform update_manifest dicts into a unified manifest.

    Validates that shared metadata fields and shared asset lists match across all inputs.
    """
    if not manifests:
        raise ValueError("At least one update_manifest.json is required")
    base = manifests[0]
    merged: dict[str, Any] = dict(base)
    merged_platforms: dict[str, Any] = {}
    base_assets_sig = _normalize_assets_signature(base)

    for idx, m in enumerate(manifests):
        for field in _SHARED_METADATA_FIELDS:
            if m.get(field) != base.get(field):
                raise ValueError(
                    f"Manifest {field} mismatch at index {idx}: "
                    f"{m.get(field)!r} != {base.get(field)!r}"
                )
        if idx > 0:
            cur_assets_sig = _normalize_assets_signature(m)
            if cur_assets_sig != base_assets_sig:
                missing_in_cur = sorted(set(base_assets_sig) - set(cur_assets_sig))
                extra_in_cur = sorted(set(cur_assets_sig) - set(base_assets_sig))
                differing = sorted(
                    k
                    for k in (set(base_assets_sig) & set(cur_assets_sig))
                    if cur_assets_sig[k] != base_assets_sig[k]
                )
                raise ValueError(
                    f"Manifest shared assets mismatch at index {idx}: "
                    f"missing={missing_in_cur[:5]}, extra={extra_in_cur[:5]}, "
                    f"differing={differing[:5]}"
                )
        plats_raw: object = m.get("platforms", {})
        if isinstance(plats_raw, dict):
            for plat_k, plat_v in cast(dict[str, object], plats_raw).items():
                if plat_k in merged_platforms and merged_platforms[plat_k] != plat_v:
                    raise ValueError(f"Conflicting duplicate platform entry for {plat_k!r}")
                merged_platforms[plat_k] = plat_v
    merged["platforms"] = merged_platforms
    return merged


def _resolve_full_package_entry(
    plat_dict: dict[str, object],
    *,
    base_url: str,
) -> tuple[str, str, str] | None:
    """Extract (filename, r2_key, declared_sha256) for a platform's full_package if present."""
    fp_raw = plat_dict.get("full_package")
    if isinstance(fp_raw, dict):
        fp_d = cast(dict[str, object], fp_raw)
        fname = str(fp_d.get("filename", "") or fp_d.get("path", "")).strip()
        r2_key = str(fp_d.get("r2_key", "")).strip()
        sha = str(fp_d.get("sha256", "")).strip().lower()
        if fname and r2_key:
            return fname, r2_key, sha

    explicit_key = str(plat_dict.get("full_package_r2_key", "")).strip()
    explicit_name = str(plat_dict.get("full_package_filename", "")).strip()
    if explicit_key:
        fname = explicit_name or Path(explicit_key).name
        return fname, explicit_key, ""

    full_url = str(plat_dict.get("full_package_url", "")).strip()
    if not full_url:
        return None

    r2_key = full_url
    cleaned_base = base_url.rstrip("/")
    if cleaned_base and full_url.startswith(f"{cleaned_base}/"):
        r2_key = full_url[len(cleaned_base) + 1 :]
    elif "://" in full_url:
        r2_key = urlparse(full_url).path.lstrip("/")
    r2_key = r2_key.lstrip("/")
    if not r2_key:
        return None
    fname = explicit_name or Path(r2_key).name
    return fname, r2_key, ""


def _verify_local_sha256(
    local_path: Path,
    *,
    r2_key: str,
    declared_sha256: str = "",
) -> None:
    """Verify local file SHA-256 against declared hash and content-addressed blob key."""
    needs_check = bool(declared_sha256) or is_content_addressed_key(r2_key)
    if not needs_check:
        return
    actual = _sha256_file(local_path)
    if declared_sha256 and actual != declared_sha256.lower():
        raise ValueError(
            f"SHA-256 mismatch for {local_path} (key={r2_key}): "
            f"actual={actual} != declared={declared_sha256.lower()}"
        )
    if is_content_addressed_key(r2_key):
        expected_key = f"{CONTENT_ADDRESSED_PREFIX}{actual[:2]}/{actual}"
        if r2_key != expected_key:
            raise ValueError(
                f"Content-addressed R2 key mismatch for {local_path}: "
                f"key={r2_key!r} != expected={expected_key!r}"
            )


def collect_upload_items(
    manifest_pairs: list[tuple[dict[str, Any], Path]],
    *,
    assets_dir: Path,
) -> list[tuple[Path, str]]:
    """Collect deduplicated (local_path, r2_key) pairs referenced across manifests.

    Raises FileNotFoundError if any referenced PCK, full_package, or asset file is missing,
    and ValueError if any local file fails SHA-256 verification.
    """
    seen_keys: set[str] = set()
    items: list[tuple[Path, str]] = []

    def _add(local_path: Path, r2_key: str) -> None:
        if r2_key in seen_keys:
            return
        seen_keys.add(r2_key)
        items.append((local_path, r2_key))

    for manifest, release_dir in manifest_pairs:
        base_url = str(manifest.get("r2_public_base_url", "")).strip()
        platforms_raw: object = manifest.get("platforms", {})
        if isinstance(platforms_raw, dict):
            for plat_val in cast(dict[str, object], platforms_raw).values():
                if not isinstance(plat_val, dict):
                    continue
                plat_d = cast(dict[str, object], plat_val)
                pck_raw = plat_d.get("pck")
                if isinstance(pck_raw, dict):
                    pck_d = cast(dict[str, object], pck_raw)
                    pck_name = str(pck_d.get("filename", "") or pck_d.get("path", "")).strip()
                    r2_key = str(pck_d.get("r2_key", "")).strip()
                    pck_sha = str(pck_d.get("sha256", "")).strip().lower()
                    if pck_name and r2_key:
                        local_pck = release_dir / pck_name
                        if not local_pck.is_file():
                            raise FileNotFoundError(
                                f"PCK listed in manifest not found: {local_pck}"
                            )
                        _verify_local_sha256(local_pck, r2_key=r2_key, declared_sha256=pck_sha)
                        _add(local_pck, r2_key)

                full_pkg = _resolve_full_package_entry(plat_d, base_url=base_url)
                if full_pkg is not None:
                    fp_name, fp_key, fp_sha = full_pkg
                    local_fp = release_dir / fp_name
                    if not local_fp.is_file():
                        raise FileNotFoundError(
                            f"Full package listed in manifest not found: {local_fp}"
                        )
                    _verify_local_sha256(local_fp, r2_key=fp_key, declared_sha256=fp_sha)
                    _add(local_fp, fp_key)

        assets_raw: object = manifest.get("assets", [])
        if isinstance(assets_raw, list):
            for entry in cast(list[object], assets_raw):
                if not isinstance(entry, dict):
                    continue
                ed = cast(dict[str, object], entry)
                rel = str(ed.get("path", "")).strip()
                r2_key = str(ed.get("r2_key", "")).strip()
                declared_sha = str(ed.get("sha256", "")).strip().lower()
                if not rel or not r2_key:
                    continue
                local_asset = assets_dir / rel
                if not local_asset.is_file():
                    raise FileNotFoundError(f"Asset listed in manifest not found: {local_asset}")
                _verify_local_sha256(local_asset, r2_key=r2_key, declared_sha256=declared_sha)
                _add(local_asset, r2_key)
    return items


def upload_items(
    client: _R2PutClient,
    items: list[tuple[Path, str]],
    existing_keys: set[str],
) -> tuple[int, int]:
    """Upload items to R2, skipping only existing content-addressed blob keys."""
    uploaded = 0
    skipped = 0
    for local_path, r2_key in items:
        if is_content_addressed_key(r2_key) and r2_key in existing_keys:
            skipped += 1
            continue
        client.put_file(r2_key, local_path)
        uploaded += 1
    return uploaded, skipped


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
    uploaded, skipped = upload_items(client, items, existing_keys)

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
