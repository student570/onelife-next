"""Parser & validator for English.txt, Chinese.txt, and objects_Chinese.txt."""

from __future__ import annotations

import re
from pathlib import Path

from onelife_schema.assets import I18nBundle

_KV_LINE_RE = re.compile(r'^([A-Za-z0-9_]+)\s+"(.*)"\s*$')
_PRINTF_RE = re.compile(
    r"%(?:(?:\d+\$)?[-+ #0]*(?:\*|\d+)?(?:\.(?:\*|\d+))?"
    r"(?:hh|h|ll|l|j|z|t|L)?[diuoxXfFeEgGaAcspn]|%)"
)


def parse_translation_table(
    text: str,
    *,
    errors: list[str] | None = None,
    source_name: str = "translation",
) -> dict[str, str]:
    """Parse OneLife language file (`key "value"`), recording malformed/duplicate lines."""
    table: dict[str, str] = {}
    cleaned = text.lstrip("\ufeff")
    for line_no, raw_line in enumerate(cleaned.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _KV_LINE_RE.match(stripped)
        if match is None:
            if errors is not None:
                errors.append(f"{source_name} line {line_no} malformed entry: {stripped!r}")
            continue
        key = match.group(1)
        if key in table:
            if errors is not None:
                errors.append(f"{source_name} line {line_no} duplicate key {key!r}")
            continue
        table[key] = match.group(2)
    return table


def parse_objects_chinese(text: str) -> tuple[dict[int, str], list[str]]:
    """Parse objects_Chinese.txt (`<id>\\t<zh_name>`)."""
    mapping: dict[int, str] = {}
    errors: list[str] = []
    cleaned = text.lstrip("\ufeff")
    for line_no, raw_line in enumerate(cleaned.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" not in stripped:
            errors.append(f"objects_Chinese.txt line {line_no} missing tab separator")
            continue
        id_str, name = stripped.split("\t", 1)
        try:
            obj_id = int(id_str.strip())
        except ValueError:
            errors.append(f"objects_Chinese.txt line {line_no} invalid id {id_str!r}")
            continue
        if obj_id in mapping:
            errors.append(f"objects_Chinese.txt line {line_no} duplicate id {obj_id}")
            continue
        mapping[obj_id] = name.strip()
    return mapping, errors


def _extract_printf_tokens(value: str) -> list[str]:
    return [tok for tok in _PRINTF_RE.findall(value) if tok != "%%"]


def _read_text_safe(
    path: Path,
    errors: list[str],
    *,
    allow_missing: bool = False,
) -> str | None:
    if allow_missing and not path.exists():
        return None
    try:
        return path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, UnicodeDecodeError, OSError) as exc:
        errors.append(f"Failed to read {path.name}: {exc}")
        return None


def load_i18n_bundle(
    lang_dir: Path | None,
    *,
    allow_missing: bool = False,
) -> tuple[I18nBundle, list[str]]:
    """Load English/Chinese UI tables and Chinese object dictionary, verifying parity."""
    errors: list[str] = []
    if lang_dir is None or not lang_dir.is_dir():
        if not allow_missing:
            errors.append(f"Missing language directory: {lang_dir}")
        return I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}), errors

    en_path = lang_dir / "English.txt"
    zh_path = lang_dir / "Chinese.txt"
    obj_zh_path = lang_dir / "objects_Chinese.txt"

    en_text = _read_text_safe(en_path, errors, allow_missing=allow_missing)
    zh_text = _read_text_safe(zh_path, errors, allow_missing=allow_missing)
    obj_zh_text = _read_text_safe(obj_zh_path, errors, allow_missing=allow_missing)

    en_table = (
        parse_translation_table(en_text, errors=errors, source_name="English.txt")
        if en_text is not None
        else {}
    )
    zh_table = (
        parse_translation_table(zh_text, errors=errors, source_name="Chinese.txt")
        if zh_text is not None
        else {}
    )
    if obj_zh_text is not None:
        obj_zh, obj_errors = parse_objects_chinese(obj_zh_text)
        errors.extend(obj_errors)
    else:
        obj_zh = {}

    if en_text is not None and zh_text is not None:
        missing_in_zh = sorted(set(en_table) - set(zh_table))
        extra_in_zh = sorted(set(zh_table) - set(en_table))
        if missing_in_zh:
            errors.append(f"Chinese.txt missing {len(missing_in_zh)} keys: {missing_in_zh[:5]}")
        if extra_in_zh:
            errors.append(f"Chinese.txt has {len(extra_in_zh)} extra keys: {extra_in_zh[:5]}")

        for key in sorted(set(en_table) & set(zh_table)):
            en_fmt = _extract_printf_tokens(en_table[key])
            zh_fmt = _extract_printf_tokens(zh_table[key])
            if en_fmt != zh_fmt:
                errors.append(
                    f"Printf placeholder mismatch for key {key!r}: en={en_fmt} zh={zh_fmt}"
                )

    return I18nBundle(english_ui=en_table, chinese_ui=zh_table, objects_chinese=obj_zh), errors
