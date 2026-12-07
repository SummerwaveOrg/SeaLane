#!/usr/bin/env python3
"""Build the bilingual Index Update notes from changed package version paths."""

from __future__ import annotations

import re
import sys
from collections import defaultdict


# 1.0 布局：<包>/_<包>@<版本>.<os>-<arch>
PATH_RE = re.compile(
    r"^(?P<package>[^/]+)/_[^@]+@(?P<version>.+)\.(?:macos|linux)-(?:arm64|amd64)$"
)
METADATA_SUFFIX = "@common"


def version_sort(version: str) -> tuple[tuple[int, ...], str]:
    if re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        return tuple(int(part) for part in version.split(".")), version
    return (), version


def release_notes(paths: list[str]) -> str:
    packages: dict[str, set[str]] = defaultdict(set)
    for path in paths:
        stripped = path.strip()
        if stripped.endswith(METADATA_SUFFIX):
            continue
        match = PATH_RE.fullmatch(stripped)
        if match:
            package, version = match.group("package"), match.group("version")
            packages[package].add(version)
    if not packages:
        raise ValueError("the merged pull request contains no package version records")

    entries = [
        f"`{name} ({', '.join(sorted(versions, key=version_sort))})`"
        for name, versions in sorted(packages.items())
    ]
    package_list = " ".join(entries)
    # 英文在前、中文在后：读的人多半先看英文，中文版本跟在后面当对照。
    return (
        "# Index Update 索引更新\n\n"
        f"Add new versions of packages: {package_list}\n\n"
        "Because `wave install` automatically pulls the latest data, you do not need to "
        "update anything by hand.\n\n"
        "---\n\n"
        "## 中文\n\n"
        f"增加软件包的新版本：{package_list}\n\n"
        "由于 `wave install` 会自动拉取最新数据，你无需手动更新。\n"
    )


def main() -> int:
    try:
        print(release_notes(sys.stdin.read().splitlines()), end="")
        return 0
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
