"""7-column accounts.tsv serialization and parsing helpers."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path

from onelife_schema import RoleLevel

from onelife_server.auth.account_crypto import (
    _CONTROL_CHARS_RE,  # pyright: ignore[reportPrivateUsage]
    MAX_ADMIN_ACCOUNTS,
    VALID_ACCOUNT_STATUSES,
    fsync_dir,
    is_valid_email,
    is_valid_soul_id,
    parse_role,
)
from onelife_server.observability.logging import get_logger

_log = get_logger("account_store")

ParsedAccountTuple = tuple[str, str, RoleLevel, str, int, str, str | None]


def write_accounts_tsv_atomic(
    tsv_path: Path,
    rows: Iterable[Sequence[str]],
) -> tuple[int, int, int]:
    """Atomically write 7-column accounts.tsv with 0o600 permissions and return stat signature."""
    lines = ["email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id"]
    for fields in rows:
        if fields and fields[0].lstrip().startswith("#"):
            raise ValueError("TSV email field cannot start with '#'")
        for idx, val in enumerate(fields):
            if _CONTROL_CHARS_RE.search(val):
                raise ValueError(f"TSV field {idx} contains forbidden control characters")
        lines.append("\t".join(fields))

    payload = ("\n".join(lines) + "\n").encode("utf-8")
    tsv_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(tsv_path.parent),
        prefix=f".{tsv_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            try:
                if hasattr(os, "fchmod"):
                    os.fchmod(fh.fileno(), 0o600)
                else:
                    os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, tsv_path)
        fsync_dir(tsv_path.parent)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    st = tsv_path.stat()
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def parse_accounts_tsv_lines(
    lines: Sequence[str],
) -> tuple[dict[str, ParsedAccountTuple], dict[str, str]]:
    """Parse 7-column accounts.tsv lines with admin cap, email, and soul_id enforcement."""
    new_by_email: dict[str, ParsedAccountTuple] = {}
    new_by_soul: dict[str, str] = {}
    admins = 0
    saw_first_content_line = False
    for line_no, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        is_first_content_line = not saw_first_content_line
        saw_first_content_line = True
        parts = line.split("\t")
        if len(parts) < 4:
            _log.warning("accounts_tsv_malformed_line", line_no=line_no, cols=len(parts))
            continue
        if _CONTROL_CHARS_RE.search(parts[0]):
            _log.warning("accounts_tsv_invalid_email", line_no=line_no)
            continue
        email = parts[0].strip().lower()
        if not email or email.startswith("#") or (is_first_content_line and email == "email"):
            continue
        if not is_valid_email(email):
            _log.warning("accounts_tsv_invalid_email", line_no=line_no, email=email)
            continue
        prev_rec = new_by_email.pop(email, None)
        if prev_rec is not None:
            _log.warning("accounts_tsv_duplicate_email", line_no=line_no, email=email)
            if prev_rec[2] == RoleLevel.ADMIN:
                admins = max(0, admins - 1)
            if prev_rec[6] is not None:
                new_by_soul.pop(prev_rec[6].lower(), None)
        key = parts[1].strip()
        role = parse_role(parts[2])
        if role == RoleLevel.ADMIN:
            if admins >= MAX_ADMIN_ACCOUNTS:
                _log.warning(
                    "accounts_tsv_admin_cap_exceeded",
                    line_no=line_no,
                    email=email,
                    max_admins=MAX_ADMIN_ACCOUNTS,
                )
                role = RoleLevel.PLAYER
            else:
                admins += 1
        status = parts[3].strip().lower() or "active"
        if status not in VALID_ACCOUNT_STATUSES:
            _log.warning(
                "accounts_tsv_invalid_status",
                line_no=line_no,
                email=email,
                status=status,
            )
            status = "disabled"
        created = int(parts[4]) if len(parts) > 4 and parts[4].strip().isdigit() else 0
        note = parts[5].strip() if len(parts) > 5 else ""
        soul = parts[6].strip() if len(parts) > 6 and parts[6].strip() else None
        if soul is not None:
            if not is_valid_soul_id(soul):
                _log.warning(
                    "accounts_tsv_invalid_soul_id",
                    line_no=line_no,
                    email=email,
                    soul_id=soul,
                )
                soul = None
            elif soul.lower() in new_by_soul:
                _log.warning(
                    "accounts_tsv_duplicate_soul_id",
                    line_no=line_no,
                    email=email,
                    soul_id=soul,
                )
                soul = None
        new_by_email[email] = (email, key, role, status, created, note, soul)
        if soul is not None:
            new_by_soul[soul.lower()] = email
    return new_by_email, new_by_soul
