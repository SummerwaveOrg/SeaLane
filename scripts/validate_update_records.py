#!/usr/bin/env python3
"""Validate newly added package version records."""

from __future__ import annotations

import re
import sys
import urllib.parse
from pathlib import Path

from check_package_updates import ARCH_PATTERNS, SHA256_RE


# 1.0 布局：<包>/_<包>@<版本>.<os>-<arch>。平台与架构在文件名里，不在目录里。
RECORD_RE = re.compile(
    r"^(?P<directory>[^/]+)/_(?P<record>[^@]+)@(?P<version>.+)\."
    r"(?P<os>macos|linux)-(?P<arch>arm64|amd64)$"
)
METADATA_SUFFIX = "@common"
# Fixture packages under test_* are deliberately malformed; the updater skips
# them as well.
TEST_PACKAGE_PREFIX = "test_"

# conda and continuum mirror URLs name the Intel build "osx-64", which the
# shared asset-name patterns do not recognise.
MIRROR_ARCH_PATTERNS = (
    ("arm64", re.compile(r"(?<![A-Za-z0-9])osx-arm64(?![A-Za-z0-9])", re.IGNORECASE)),
    ("amd64", re.compile(r"(?<![A-Za-z0-9])osx-64(?![A-Za-z0-9])", re.IGNORECASE)),
)


def url_arch(url: str) -> str | None:
    """Architecture the download URL declares, or None when it declares none."""
    text = urllib.parse.unquote(urllib.parse.urlparse(url).path)
    declared = {arch for arch, pattern in ARCH_PATTERNS.items() if pattern.search(text)}
    declared |= {arch for arch, pattern in MIRROR_ARCH_PATTERNS if pattern.search(text)}
    return declared.pop() if len(declared) == 1 else None


def validate(path: Path) -> list[str]:
    if path.name.endswith(METADATA_SUFFIX):
        return []
    relative = path.as_posix()
    match = RECORD_RE.fullmatch(relative)
    if match is None:
        return [f"{relative}: not a package version record"]

    directory_name = match.group("directory")
    record_name = match.group("record")
    version = match.group("version")
    arch = match.group("arch")
    if directory_name.startswith(TEST_PACKAGE_PREFIX):
        return []
    errors: list[str] = []
    if directory_name != record_name:
        errors.append(f"{relative}: package directory and record name do not match")
    if not version:
        errors.append(f"{relative}: empty version")

    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        field = re.match(r'^([A-Za-z_][A-Za-z_0-9]*):\s*"([^"]*)"\s*$', line)
        if field:
            fields[field.group(1)] = field.group(2)
    digest = fields.get("sha256", "")
    if not SHA256_RE.fullmatch(digest):
        errors.append(f"{relative}: sha256 must be 64 lowercase hexadecimal characters")
    url = fields.get("url", "")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        errors.append(f"{relative}: URL must be HTTPS")
    else:
        declared = url_arch(url)
        if declared is not None and declared != arch:
            errors.append(
                f"{relative}: URL identifies the {declared} architecture but the record is {arch}"
            )
    # 4.0 的客户端按 file 决定落盘名与解压方式，缺了它安装一定失败 —— 记录能在索引里
    # 存在，却谁都装不上（client 会报 "No file field for <name>@<version>"）。
    if not fields.get("file"):
        errors.append(f"{relative}: missing the file field")

    # install 是可选的：缺省即普通软件包（只取一个可执行文件）。
    # 写错值比不写更危险 —— 客户端会直接拒绝安装，所以这里先拦下。
    install = fields.get("install")
    if install is not None and install not in ("binary", "tree"):
        errors.append(f'{relative}: install must be "binary" or "tree", got {install!r}')
    return errors


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: validate_update_records.py <new-record> [...]", file=sys.stderr)
        return 2
    errors = [error for arg in sys.argv[1:] for error in validate(Path(arg))]
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Validated {len(sys.argv) - 1} new package version record(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
