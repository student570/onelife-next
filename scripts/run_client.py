"""Cross-platform OneLife-Next Godot 4.3 client launcher with automatic class-cache sync.

Prevents blank black screens from stale/missing `client/.godot/global_script_class_cache.cfg`
after pulling commits that add new `class_name` GDScript files.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from _build_release_helpers import find_godot_bin

REPO_ROOT = Path(__file__).resolve().parents[1]
CLIENT_DIR = REPO_ROOT / "client"
CLASS_NAME_RE = re.compile(r"^\s*class_name\s+([A-Za-z_][A-Za-z0-9_]*)\b", re.MULTILINE)
CACHED_CLASS_RE = re.compile(r'"class":\s*&"([A-Za-z_][A-Za-z0-9_]*)"')


def collect_declared_class_names(scripts_dir: Path) -> set[str]:
    """Return all GDScript `class_name` identifiers declared under `scripts_dir`."""
    declared: set[str] = set()
    if not scripts_dir.is_dir():
        return declared
    for gd_file in scripts_dir.rglob("*.gd"):
        match = CLASS_NAME_RE.search(gd_file.read_text(encoding="utf-8"))
        if match is not None:
            declared.add(match.group(1))
    return declared


def needs_godot_import(client_dir: Path) -> tuple[bool, str]:
    """Return `(True, reason)` if `.godot/global_script_class_cache.cfg` is missing or stale."""
    cache_file = client_dir / ".godot" / "global_script_class_cache.cfg"
    if not cache_file.is_file():
        return True, "global_script_class_cache.cfg missing"

    cache_text = cache_file.read_text(encoding="utf-8", errors="replace")
    cached_classes = set(CACHED_CLASS_RE.findall(cache_text))
    declared_classes = collect_declared_class_names(client_dir / "scripts")
    missing = sorted(declared_classes - cached_classes)
    if missing:
        preview = ", ".join(missing[:5])
        suffix = f" (+{len(missing) - 5} more)" if len(missing) > 5 else ""
        return True, f"missing class_name entries: {preview}{suffix}"

    cache_mtime = cache_file.stat().st_mtime
    for gd_file in (client_dir / "scripts").rglob("*.gd"):
        if gd_file.stat().st_mtime > cache_mtime:
            return True, f"script newer than cache: {gd_file.name}"

    return False, "cache up to date"


def refresh_godot_import(godot_bin: Path, client_dir: Path) -> int:
    """Run headless Godot `--import --quit` to rebuild `.godot` class and resource caches."""
    cmd = [str(godot_bin), "--headless", "--path", str(client_dir), "--import", "--quit"]
    print(f"[run_client] Refreshing Godot class cache: {' '.join(cmd)}")
    proc = subprocess.run(cmd, check=False)  # noqa: S603
    return proc.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Launch OneLife-Next Godot 4.3 client after ensuring class cache is up to date."
    )
    parser.add_argument(
        "--godot-bin",
        type=Path,
        default=None,
        help="Explicit path to Godot 4.3 executable.",
    )
    parser.add_argument(
        "--client-dir",
        type=Path,
        default=CLIENT_DIR,
        help="Path to the Godot client project directory.",
    )
    parser.add_argument(
        "--force-import",
        action="store_true",
        help="Always run headless --import --quit before launching.",
    )
    parser.add_argument(
        "--import-only",
        action="store_true",
        help="Refresh cache if needed and exit without launching the GUI window.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args, extra_args = parser.parse_known_args(argv)
    client_dir: Path = args.client_dir.resolve()
    godot_bin = find_godot_bin(args.godot_bin)

    stale, reason = needs_godot_import(client_dir)
    if args.force_import or stale:
        why = "--force-import" if args.force_import else reason
        print(f"[run_client] Import required ({why}).")
        rc = refresh_godot_import(godot_bin, client_dir)
        if rc != 0:
            print(f"[run_client] Godot --import failed with exit code {rc}.", file=sys.stderr)
            return rc
    else:
        print(f"[run_client] Class cache OK ({reason}).")

    if args.import_only:
        return 0

    launch_cmd = [str(godot_bin), "--path", str(client_dir), *extra_args]
    print(f"[run_client] Launching client: {' '.join(launch_cmd)}")
    return subprocess.run(launch_cmd, check=False).returncode  # noqa: S603


if __name__ == "__main__":
    raise SystemExit(main())
