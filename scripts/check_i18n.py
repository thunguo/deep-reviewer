#!/usr/bin/env python3
"""Strict i18n dictionary symmetry gate for DeepReviewer Web (`zh-CN.ts` vs `en-US.ts`).

Verifies:
1. 100% key symmetry (no missing or extra keys in either dictionary).
2. 100% `{placeholder}` interpolation symmetry for every key.
3. Zero empty translation strings.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZH_FILE = ROOT / "apps" / "web" / "src" / "lib" / "i18n" / "zh-CN.ts"
EN_FILE = ROOT / "apps" / "web" / "src" / "lib" / "i18n" / "en-US.ts"

_ENTRY_RE = re.compile(r'^\s*"([^"]+)":\s*"((?:\\.|[^"\\])*)"\s*,?\s*$')
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def parse_ts_dict(path: Path) -> dict[str, str]:
    if not path.exists():
        raise FileNotFoundError(f"Missing i18n dictionary: {path}")
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _ENTRY_RE.match(line)
        if m:
            key, val = m.group(1), m.group(2)
            if key in entries:
                raise ValueError(f"Duplicate i18n key `{key}` in {path.name}")
            entries[key] = val
    return entries


def main() -> int:
    zh = parse_ts_dict(ZH_FILE)
    en = parse_ts_dict(EN_FILE)

    errors: list[str] = []
    if not zh or not en:
        errors.append("Parsed empty dictionary — check TypeScript formatting.")

    missing_in_en = sorted(set(zh.keys()) - set(en.keys()))
    missing_in_zh = sorted(set(en.keys()) - set(zh.keys()))
    if missing_in_en:
        errors.append(f"Keys missing in en-US.ts ({len(missing_in_en)}): {missing_in_en}")
    if missing_in_zh:
        errors.append(f"Keys missing in zh-CN.ts ({len(missing_in_zh)}): {missing_in_zh}")

    for key in sorted(set(zh.keys()) & set(en.keys())):
        if not zh[key].strip():
            errors.append(f"Empty zh-CN value for key `{key}`")
        if not en[key].strip():
            errors.append(f"Empty en-US value for key `{key}`")
        zh_ph = sorted(set(_PLACEHOLDER_RE.findall(zh[key])))
        en_ph = sorted(set(_PLACEHOLDER_RE.findall(en[key])))
        if zh_ph != en_ph:
            errors.append(
                f"Placeholder mismatch for `{key}`: zh-CN={zh_ph} vs en-US={en_ph}"
            )

    if errors:
        print("i18n symmetry check FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"i18n symmetry check PASSED: {len(zh)} keys verified across zh-CN.ts and en-US.ts (100% key & placeholder match)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
