#!/usr/bin/env python3
"""Strict i18n dictionary symmetry & UI CJK leak gate for DeepReviewer Web (`zh-CN.ts` vs `en-US.ts`).

Verifies:
1. 100% key symmetry (no missing or extra keys in either dictionary).
2. 100% `{placeholder}` interpolation symmetry for every key.
3. Zero empty translation strings.
4. With `--strict-ui`: Zero raw CJK characters in non-comment code/JSX literals under
   `apps/web/src/components/` and `apps/web/src/lib/format.ts` (and `api.ts`).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZH_FILE = ROOT / "apps" / "web" / "src" / "lib" / "i18n" / "zh-CN.ts"
EN_FILE = ROOT / "apps" / "web" / "src" / "lib" / "i18n" / "en-US.ts"

_ENTRY_RE = re.compile(r'^\s*"([^"]+)":\s*"((?:\\.|[^"\\])*)"\s*,?\s*$')
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# Intentional language switcher label (e.g., showing "中文" as the native name of Chinese)
_ALLOWED_LITERAL_TOKENS = {"中文"}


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


def _strip_ts_comments(source: str) -> list[tuple[int, str]]:
    """Return `(1-based line_no, code_without_comments)` while preserving line numbers."""
    lines: list[tuple[int, str]] = []
    in_block_comment = False
    for idx, raw in enumerate(source.splitlines(), start=1):
        i = 0
        n = len(raw)
        out: list[str] = []
        in_str: str | None = None
        while i < n:
            ch = raw[i]
            nxt = raw[i + 1] if i + 1 < n else ""
            if in_block_comment:
                if ch == "*" and nxt == "/":
                    in_block_comment = False
                    i += 2
                else:
                    i += 1
                continue
            if in_str is not None:
                out.append(ch)
                if ch == "\\" and i + 1 < n:
                    out.append(nxt)
                    i += 2
                    continue
                if ch == in_str:
                    in_str = None
                i += 1
                continue
            if ch == "/" and nxt == "*":
                in_block_comment = True
                i += 2
                continue
            if ch == "/" and nxt == "/":
                break
            if ch in {'"', "'", "`"}:
                in_str = ch
            out.append(ch)
            i += 1
        lines.append((idx, "".join(out)))
    return lines


def scan_ui_for_raw_cjk() -> list[str]:
    """Scan frontend UI components & lib helpers for hardcoded CJK strings outside i18n dicts."""
    targets: list[Path] = []
    comp_dir = ROOT / "apps" / "web" / "src" / "components"
    if comp_dir.is_dir():
        targets.extend(sorted(comp_dir.rglob("*.tsx")))
        targets.extend(sorted(comp_dir.rglob("*.ts")))
    for extra in (
        ROOT / "apps" / "web" / "src" / "lib" / "format.ts",
        ROOT / "apps" / "web" / "src" / "lib" / "api.ts",
    ):
        if extra.is_file():
            targets.append(extra)

    violations: list[str] = []
    for path in targets:
        rel = path.relative_to(ROOT)
        for line_no, code in _strip_ts_comments(path.read_text(encoding="utf-8")):
            if not _CJK_RE.search(code):
                continue
            # Remove explicitly allowed native language switcher label
            cleaned = code
            for tok in _ALLOWED_LITERAL_TOKENS:
                cleaned = cleaned.replace(f'"{tok}"', "").replace(f"'{tok}'", "")
            if _CJK_RE.search(cleaned):
                violations.append(f"{rel}:{line_no}: {code.strip()[:120]}")
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeepReviewer i18n symmetry & strict-UI checker")
    parser.add_argument(
        "--strict-ui",
        action="store_true",
        help="Fail if any raw CJK characters remain in apps/web/src/components or format.ts/api.ts",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="With --strict-ui, print per-file counts instead of every line",
    )
    args = parser.parse_args(argv)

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

    if args.strict_ui:
        ui_violations = scan_ui_for_raw_cjk()
        if ui_violations:
            print(
                f"i18n strict-ui check FAILED: {len(ui_violations)} line(s) contain raw CJK outside i18n dictionaries:",
                file=sys.stderr,
            )
            if args.summary:
                counts: dict[str, int] = {}
                for v in ui_violations:
                    fname = v.split(":", 1)[0]
                    counts[fname] = counts.get(fname, 0) + 1
                for fname, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
                    print(f"  {cnt:4d}  {fname}", file=sys.stderr)
            else:
                for v in ui_violations[:80]:
                    print(f"  - {v}", file=sys.stderr)
                if len(ui_violations) > 80:
                    print(f"  ... and {len(ui_violations) - 80} more.", file=sys.stderr)
            return 1

    mode_str = " + strict-ui (0 raw CJK)" if args.strict_ui else ""
    print(
        f"i18n check PASSED{mode_str}: {len(zh)} keys verified across zh-CN.ts and en-US.ts (100% key & placeholder match)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
