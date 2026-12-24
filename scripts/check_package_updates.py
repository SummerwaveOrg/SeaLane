#!/usr/bin/env python3
"""Find safe GitHub Release updates and write package index records."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
# 1.0 的索引布局：<包>/_<包>@<版本>.<os>-<arch>。
# 平台与架构都是**文件名里的字段**，不再是目录层级 —— 所以「哪个包有哪些平台」
# 只能靠扫文件名得到，不能靠遍历 pkg/pkginfo_{arch}/。
PLATFORMS = ("macos", "linux")
ARCHES = ("arm64", "amd64")
RECORD_RE = re.compile(r"^_(?P<package>[^@]+)@(?P<version>.+)\.(?P<os>macos|linux)-(?P<arch>arm64|amd64)$")
MAX_DOWNLOAD_SIZE = 512 * 1024 * 1024
RETRY_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 5
VERSION_TAG_PATTERNS = (
    re.compile(r"^v?(\d+(?:\.\d+){1,3})$", re.IGNORECASE),
    re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*[-_]v?(\d+(?:\.\d+){1,3})$", re.IGNORECASE),
)
VERSION_ONLY_RE = re.compile(r"\d+(?:\.\d+){1,3}")
ARCH_PATTERNS = {
    "arm64": re.compile(r"(?<![A-Za-z0-9])(?:arm64|aarch64)(?![A-Za-z0-9])", re.IGNORECASE),
    "amd64": re.compile(r"(?<![A-Za-z0-9])(?:amd64|x86_64|x86-64|x64)(?![A-Za-z0-9])", re.IGNORECASE),
}
MACOS_RE = re.compile(r"(?<![A-Za-z0-9])(?:mac(?:os)?|darwin|osx)(?![A-Za-z0-9])", re.IGNORECASE)
# linux 资产的命名比 macOS 乱：gnu/musl、unknown-linux、linux_amd64、Linux-x86_64 都有。
# 只认「整词」出现，避免把 musl 之类的发行版标记误当成平台。
LINUX_RE = re.compile(r"(?<![A-Za-z0-9])(?:linux|gnu|musl)(?![A-Za-z0-9])", re.IGNORECASE)


def platform_pattern(os_name: str) -> re.Pattern[str]:
    return LINUX_RE if os_name == "linux" else MACOS_RE
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def classify_arch(text: str) -> str | None:
    matches = [arch for arch, pattern in ARCH_PATTERNS.items() if pattern.search(text)]
    return matches[0] if len(matches) == 1 else None


def version_tuple(version: str) -> tuple[int, ...] | None:
    if not VERSION_ONLY_RE.fullmatch(version):
        return None
    return tuple(int(part) for part in version.split("."))


def version_from_tag(tag: str) -> str | None:
    for pattern in VERSION_TAG_PATTERNS:
        match = pattern.fullmatch(tag)
        if match:
            version = match.group(1)
            return version if version_tuple(version) is not None else None
    return None


def parse_github_release_url(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        return None
    parts = parsed.path.strip("/").split("/")
    if len(parts) < 5 or parts[2:4] != ["releases", "download"]:
        return None
    return f"{parts[0]}/{parts[1]}"


def github_home_repo(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        return None
    parts = parsed.path.strip("/").split("/")
    if len(parts) < 2:
        return None
    return f"{parts[0]}/{parts[1]}"


def parse_record(path: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r'^([A-Za-z_][A-Za-z_0-9]*):\s*"([^"]*)"\s*$', line)
        if match:
            fields[match.group(1)] = match.group(2)
        elif re.match(r"^deps\s*:", line):
            fields["deps"] = line.partition(":")[2].strip()
    return fields


def latest_record(directory: Path, package: str, os_name: str, arch: str) -> tuple[str, Path] | None:
    """该包在 (平台, 架构) 这一格上最新的「纯数字版本」记录。

    同一格里可能有 `0.1.2-procursus7` 这类自建版本，version_tuple 认不出来就跳过 ——
    自动更新只往标准版本号那一支上加。
    """
    candidates: list[tuple[tuple[int, ...], str, Path]] = []
    prefix = f"_{package}@"
    suffix = f".{os_name}-{arch}"
    for path in directory.iterdir():
        if not path.is_file() or not path.name.startswith(prefix) or not path.name.endswith(suffix):
            continue
        version = path.name[len(prefix) : -len(suffix)]
        parsed = version_tuple(version)
        if parsed is not None:
            candidates.append((parsed, version, path))
    if not candidates:
        return None
    _, version, path = max(candidates, key=lambda item: (item[0], item[1]))
    return version, path


# 上游的一个 release 里往往混着各种「不是给包管理器用的」资产：.deb/.rpm 安装包、
# SBOM、校验和、签名。它们也可能命中「架构 + 平台 + 文件名形状」的匹配逻辑
# （`bat-musl_0.27.0_musl-linux-amd64.deb` 就命中过一次），所以先按扩展名筛一遍：
# 只留「解出来就是文件」的东西，以及没有扩展名的单文件二进制。
ARCHIVE_SUFFIXES = (
    ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".tar.zst", ".tzst",
    ".tar", ".zip", ".gz", ".bz2", ".xz", ".zst", ".conda",
)


def installable_asset_name(name: str) -> bool:
    lowered = name.lower()
    if lowered.endswith(ARCHIVE_SUFFIXES):
        return True
    # 无扩展名的单文件二进制（jq-linux-amd64、docker-compose-linux-x86_64 这种）。
    # 有扩展名但不是归档的一律拒：.deb/.rpm/.pkg/.dmg/.exe/.sig/.sha256/.json…
    return "." not in lowered


def normalized_asset_name(name: str, version: str) -> str:
    normalized = name.lower().replace(version.lower(), "{version}")
    for pattern in ARCH_PATTERNS.values():
        normalized = pattern.sub("{arch}", normalized)
    return normalized


def matching_asset(
    assets: list[dict[str, object]],
    current_url: str,
    old_version: str,
    new_version: str,
    arch: str,
    os_name: str = "macos",
) -> tuple[dict[str, object] | None, str]:
    parsed = urllib.parse.urlparse(current_url)
    old_name = Path(urllib.parse.unquote(parsed.path)).name
    if not old_name:
        return None, "current URL has no asset filename"

    expected = normalized_asset_name(old_name, old_version)
    published = platform_pattern(os_name)
    candidates: list[dict[str, object]] = []
    for asset in assets:
        name = asset.get("name")
        if not isinstance(name, str) or classify_arch(name) != arch or not published.search(name):
            continue
        if not installable_asset_name(name):
            continue
        if normalized_asset_name(name, new_version) == expected:
            candidates.append(asset)

    if len(candidates) == 1:
        return candidates[0], ""
    if not candidates:
        return None, f"no unambiguous {arch} {os_name} asset matches the existing filename format"
    return None, f"{len(candidates)} {arch} {os_name} assets match the existing filename format"


def github_json(url: str) -> object:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Summerwave-package-index-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            body = error.read(500).decode("utf-8", errors="replace")
            if error.code < 500 or attempt == RETRY_ATTEMPTS:
                raise RuntimeError(
                    f"GitHub API request failed ({error.code}) for {url}: {body}"
                ) from error
        except urllib.error.URLError as error:
            if attempt == RETRY_ATTEMPTS:
                raise RuntimeError(f"GitHub API request failed for {url}: {error}") from error
        time.sleep(RETRY_DELAY_SECONDS * attempt)
    raise RuntimeError(f"GitHub API request failed for {url}")


def download_sha256(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise RuntimeError(f"refusing to download asset from an untrusted host: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "Summerwave-package-index-updater"})
    digest = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD_SIZE:
                    raise RuntimeError(f"asset exceeds the {MAX_DOWNLOAD_SIZE}-byte checksum limit: {url}")
                digest.update(chunk)
    except urllib.error.URLError as error:
        raise RuntimeError(f"failed to download asset for checksum: {url}: {error}") from error
    if total == 0:
        raise RuntimeError(f"downloaded an empty asset: {url}")
    return digest.hexdigest()


def asset_sha256(asset: dict[str, object], url: str) -> str:
    digest = asset.get("digest")
    if isinstance(digest, str) and digest.startswith("sha256:"):
        value = digest.removeprefix("sha256:")
        if SHA256_RE.fullmatch(value):
            return value
        raise RuntimeError(f"GitHub returned an invalid SHA-256 digest for {url}")
    return download_sha256(url)


def is_dependency_record(fields: dict[str, str]) -> bool:
    return "deps" in fields


def is_tree_record(fields: dict[str, str]) -> bool:
    # install: "tree" = 整树软件包（自建包常见）。自动更新只会生成单文件记录，
    # 那会把 install 丢掉、把整树当单二进制装，所以这类记录一律不动。
    return fields.get("install") == "tree"


def report_text(updates: list[dict[str, str]], skipped: list[str]) -> str:
    if updates:
        lines = ["## Candidate package updates", ""]
        for item in updates:
            lines.append(
                f"- `{item['package']}@{item['version']}` ({item['os']}-{item['arch']})"
            )
        lines.append("")
    else:
        lines = ["No safe GitHub Release updates were found.", ""]
    if skipped:
        lines.extend(["<details>", "<summary>Skipped packages</summary>", ""])
        lines.extend(f"- {item}" for item in skipped)
        lines.extend(["", "</details>", ""])
    lines.extend(
        [
            "",
            "Generated by the package-index updater. Please review every version, architecture, URL, and checksum before merging.",
            "",
            "<!-- summerwave-package-index-updates -->",
            "",
        ]
    )
    return "\n".join(lines)


def _consider(
    package: str,
    package_dir: Path,
    os_name: str,
    arch: str,
    homepage: str,
    homepage_url: object,
    release_cache: dict[str, object],
    planned: list[dict[str, str]],
    skipped: list[str],
) -> int:
    """看一个包的 (平台, 架构) 这一格要不要出新记录；返回 1 表示有 API 失败。

    一个包四个格子（macos|linux × arm64|amd64），任何一格出问题都只影响它自己 ——
    整次运行不该因为某个上游的 release 格式变了就什么都不产出。
    """
    current = latest_record(package_dir, package, os_name, arch)
    if current is None:
        return 0
    old_version, record_path = current
    fields = parse_record(record_path)
    current_url = fields.get("url", "")
    release_repo = parse_github_release_url(current_url)
    if release_repo is None:
        return 0
    if is_dependency_record(fields):
        skipped.append(f"`{package}` ({os_name}-{arch}): dependency metadata needs manual review")
        return 0
    if is_tree_record(fields):
        skipped.append(f"`{package}` ({os_name}-{arch}): tree package needs manual review")
        return 0

    if homepage_url.scheme != "https" or not homepage_url.hostname:
        skipped.append(f"`{package}` ({os_name}-{arch}): package homepage is missing or not HTTPS")
        return 0
    home_repo = github_home_repo(homepage)
    if home_repo is not None and home_repo.casefold() != release_repo.casefold():
        skipped.append(f"`{package}` ({os_name}-{arch}): release repository differs from package homepage")
        return 0

    if release_repo not in release_cache:
        try:
            release_cache[release_repo] = github_json(
                f"https://api.github.com/repos/{release_repo}/releases/latest"
            )
        except RuntimeError as error:
            skipped.append(f"`{package}` ({os_name}-{arch}): {error}")
            return 1
    release = release_cache[release_repo]
    if release is None:
        skipped.append(f"`{package}` ({os_name}-{arch}): upstream has no published stable GitHub Release")
        return 0
    if not isinstance(release, dict):
        skipped.append(f"`{package}` ({os_name}-{arch}): unexpected GitHub Release response for {release_repo}")
        return 0
    tag = release.get("tag_name")
    assets = release.get("assets")
    if not isinstance(tag, str) or not isinstance(assets, list):
        skipped.append(f"`{package}` ({os_name}-{arch}): GitHub Release response has no tag/assets for {release_repo}")
        return 0
    new_version = version_from_tag(tag)
    if new_version is None:
        skipped.append(f"`{package}` ({os_name}-{arch}): release tag {tag!r} is not a plain numeric version")
        return 0
    old_key = version_tuple(old_version)
    new_key = version_tuple(new_version)
    assert old_key is not None and new_key is not None
    if new_key <= old_key:
        return 0

    asset, reason = matching_asset(assets, current_url, old_version, new_version, arch, os_name)
    if asset is None:
        skipped.append(f"`{package}` ({os_name}-{arch}) {new_version}: {reason}")
        return 0
    url = asset.get("browser_download_url")
    if not isinstance(url, str):
        skipped.append(f"`{package}` ({os_name}-{arch}) {new_version}: asset has no browser download URL")
        return 0
    asset_name = asset.get("name")
    if not isinstance(asset_name, str) or not asset_name:
        skipped.append(f"`{package}` ({os_name}-{arch}) {new_version}: asset has no name")
        return 0
    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme != "https" or parsed_url.hostname != "github.com":
        skipped.append(f"`{package}` ({os_name}-{arch}) {new_version}: asset URL is not a github.com release URL")
        return 0

    version_path = package_dir / f"_{package}@{new_version}.{os_name}-{arch}"
    if version_path.exists():
        skipped.append(f"`{package}@{new_version}` ({os_name}-{arch}): version record already exists")
        return 0
    try:
        digest = asset_sha256(asset, url)
    except RuntimeError as error:
        skipped.append(f"`{package}` ({os_name}-{arch}) {new_version}: {error}")
        return 0
    planned.append(
        {
            "package": package,
            "version": new_version,
            "arch": arch,
            "os": os_name,
            "path": str(version_path.relative_to(package_dir.parent)),
            # file 不能省：客户端按它决定落盘名与解压方式，
            # 缺了它 resolve_payload 直接拒绝安装（见 docs/DATA-LAYER.md）。
            "content": f'sha256: "{digest}"\nfile: "{asset_name}"\nurl: "{url}"\n',
            "url": url,
            "sha256": digest,
        }
    )

    return 0


def discover_updates(root: Path) -> tuple[list[dict[str, str]], list[str]]:
    release_cache: dict[str, object] = {}
    api_failures = 0
    planned: list[dict[str, str]] = []
    skipped: list[str] = []

    for package_dir in sorted(root.iterdir()):
        if not package_dir.is_dir() or package_dir.name.startswith(("test_", ".", "scripts")):
            continue
        if not (package_dir / f"_{package_dir.name}@common").exists() \
                and not any(package_dir.glob(f"_{package_dir.name}@*")):
            continue
        package = package_dir.name
        common_path = package_dir / f"_{package}@common"
        common = parse_record(common_path) if common_path.exists() else {}
        homepage = common.get("hom", "")
        homepage_url = urllib.parse.urlparse(homepage)
        for os_name in PLATFORMS:
            for arch in ARCHES:
                api_failures += _consider(
                    package, package_dir, os_name, arch, homepage, homepage_url,
                    release_cache, planned, skipped,
                )
    if api_failures and not release_cache:
        raise RuntimeError(
            f"every GitHub API request failed ({api_failures}); check the token and the network"
        )
    return planned, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="write discovered records to the index")
    parser.add_argument("--report-file", type=Path, help="write a Markdown report to this path")
    args = parser.parse_args()

    try:
        updates, skipped = discover_updates(ROOT)
        if args.write:
            for item in updates:
                path = ROOT / item["path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(item["content"], encoding="utf-8")
                print(f"Added {item['path']}")
        else:
            for item in updates:
                print(f"Candidate {item['path']} {item['sha256']} {item['url']}")
        for item in skipped:
            print(f"Skipped {item}", file=sys.stderr)
        report = report_text(updates, skipped)
        if args.report_file:
            args.report_file.write_text(report, encoding="utf-8")
        if not updates:
            print("No package index changes found.")
        return 0
    except (OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
