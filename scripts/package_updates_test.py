#!/usr/bin/env python3
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from build_index_release import release_notes
from check_package_updates import (
    classify_arch,
    discover_updates,
    installable_asset_name,
    matching_asset,
    MACOS_RE,
    LINUX_RE,
    parse_github_release_url,
    version_from_tag,
    version_tuple,
)
from validate_update_records import validate


class PackageUpdateTests(unittest.TestCase):
    def test_architecture_keywords(self):
        self.assertEqual(classify_arch("bat-v1.2-aarch64-apple-darwin.tar.gz"), "arm64")
        self.assertEqual(classify_arch("fzf-1.2-darwin_arm64.tar.gz"), "arm64")
        self.assertEqual(classify_arch("tool-macos-x86_64.zip"), "amd64")
        self.assertEqual(classify_arch("tool-darwin-amd64"), "amd64")
        self.assertIsNone(classify_arch("tool-universal-macos.zip"))
        self.assertIsNone(classify_arch("tool-arm64-x86_64-macos.zip"))
        self.assertEqual(classify_arch("tool-linux-aarch64.tar.gz"), "arm64")
        self.assertIsNotNone(MACOS_RE.search("tool-mac-arm64.zip"))
        self.assertIsNotNone(MACOS_RE.search("tool-macos-arm64.zip"))
        # linux 资产的命名比 macOS 乱：gnu / musl / unknown-linux 都算同一个平台
        self.assertIsNotNone(LINUX_RE.search("ripgrep-16.0.0-x86_64-unknown-linux-gnu.tar.gz"))
        self.assertIsNotNone(LINUX_RE.search("tool-x86_64-unknown-linux-musl.tar.gz"))
        self.assertIsNone(LINUX_RE.search("tool-darwin-arm64.tar.gz"))

    def test_non_archive_assets_are_not_candidates(self):
        # 上游 release 里混着 .deb/.rpm/.sha256，它们也可能命中「架构 + 平台 + 名字形状」，
        # 但装上去是个包格式（bat 的 musl .deb 真被选中过一次）—— 先按扩展名筛掉。
        self.assertTrue(installable_asset_name("bat-v0.27.0-x86_64-unknown-linux-gnu.tar.gz"))
        self.assertTrue(installable_asset_name("jq-linux-amd64"))
        self.assertFalse(installable_asset_name("bat-musl_0.27.0_musl-linux-amd64.deb"))
        self.assertFalse(installable_asset_name("tool_1.2.3_amd64.rpm"))
        self.assertFalse(installable_asset_name("tool-linux-amd64.tar.gz.sha256"))
        self.assertFalse(installable_asset_name("tool-linux-amd64.sig"))

    def test_version_parsing_is_conservative(self):
        self.assertEqual(version_from_tag("v1.2.3"), "1.2.3")
        self.assertEqual(version_from_tag("jq-1.8.3"), "1.8.3")
        self.assertEqual(version_from_tag("3.1.738"), "3.1.738")
        self.assertIsNone(version_from_tag("v1.0-macwaveteam2"))
        self.assertEqual(version_tuple("1.2.3"), (1, 2, 3))
        self.assertIsNone(version_tuple("1.2.3-procursus7"))

    def test_only_github_release_urls_are_supported(self):
        self.assertEqual(
            parse_github_release_url(
                "https://github.com/junegunn/fzf/releases/download/v1.2/fzf-darwin_arm64.tar.gz"
            ),
            "junegunn/fzf",
        )
        self.assertIsNone(parse_github_release_url("https://raw.githubusercontent.com/a/b/v1/file"))
        self.assertIsNone(parse_github_release_url("http://github.com/a/b/releases/download/v1/file"))

    def test_asset_matching_uses_architecture_and_existing_filename_shape(self):
        assets = [
            {"name": "fzf-0.74.6-darwin_amd64.tar.gz"},
            {"name": "fzf-0.74.6-darwin_arm64.tar.gz"},
            {"name": "fzf-0.74.6-darwin_universal.tar.gz"},
            {"name": "fzf-0.74.6-darwin_arm64.tar.gz.sha256"},
        ]
        old_url = "https://github.com/junegunn/fzf/releases/download/v0.74.5/fzf-0.74.5-darwin_arm64.tar.gz"
        match, reason = matching_asset(assets, old_url, "0.74.5", "0.74.6", "arm64")
        self.assertEqual(match["name"], "fzf-0.74.6-darwin_arm64.tar.gz")
        self.assertEqual(reason, "")
        match, _ = matching_asset(assets, old_url, "0.74.5", "0.74.6", "amd64")
        self.assertEqual(match["name"], "fzf-0.74.6-darwin_amd64.tar.gz")

    def test_ambiguous_asset_set_is_rejected(self):
        assets = [
            {"name": "tool-2.1-macos-arm64.tar.gz"},
            {"name": "tool-2.1-macos-arm64.tar.gz"},
        ]
        old_url = "https://github.com/example/tool/releases/download/v2.0/tool-2.0-macos-arm64.tar.gz"
        match, reason = matching_asset(assets, old_url, "2.0", "2.1", "arm64")
        self.assertIsNone(match)
        self.assertIn("2 arm64", reason)

    def test_versionless_asset_names_can_match_exactly(self):
        assets = [{"name": "jq-macos-arm64"}]
        old_url = "https://github.com/jqlang/jq/releases/download/jq-1.8.2/jq-macos-arm64"
        match, reason = matching_asset(assets, old_url, "1.8.2", "1.9.0", "arm64")
        self.assertEqual(match["name"], "jq-macos-arm64")
        self.assertEqual(reason, "")

    def test_discovery_creates_records_for_both_architectures(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            digest = "a" * 64
            old_digest = "b" * 64
            assets = []
            package_dir = root / "tool"
            package_dir.mkdir(parents=True)
            for arch, asset_arch in (("arm64", "arm64"), ("amd64", "x86_64")):
                (package_dir / f"_tool@1.2.0.macos-{arch}").write_text(
                    f'sha256: "{old_digest}"\n'
                    f'url: "https://github.com/example/tool/releases/download/v1.2.0/tool-1.2.0-macos-{asset_arch}.zip"\n',
                    encoding="utf-8",
                )
                (package_dir / "_tool@common").write_text(
                    'hom: "https://github.com/example/tool"\n',
                    encoding="utf-8",
                )
                asset_name = f"tool-1.3.0-macos-{asset_arch}.zip"
                assets.append(
                    {
                        "name": asset_name,
                        "digest": f"sha256:{digest}",
                        "browser_download_url": (
                            f"https://github.com/example/tool/releases/download/v1.3.0/{asset_name}"
                        ),
                    }
                )

            release = {"tag_name": "v1.3.0", "assets": assets}
            with patch("check_package_updates.github_json", return_value=release) as fetch:
                updates, skipped = discover_updates(root)

        self.assertEqual(
            {(item["package"], item["version"], item["arch"], item["os"]) for item in updates},
            {("tool", "1.3.0", "arm64", "macos"), ("tool", "1.3.0", "amd64", "macos")},
        )
        self.assertEqual(skipped, [])
        fetch.assert_called_once()

    def test_new_records_carry_the_upstream_file_name(self):
        # 4.0 的客户端靠 file 决定落盘名与解压方式：少了它，记录能进索引，
        # 但客户端会在 resolve_payload 处直接拒绝安装。
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            digest = "a" * 64
            package_dir = root / "tool"
            package_dir.mkdir(parents=True)
            (package_dir / "_tool@1.2.0.macos-arm64").write_text(
                f'sha256: "{"b" * 64}"\n'
                'url: "https://github.com/example/tool/releases/download/v1.2.0/tool-1.2.0-macos-arm64.zip"\n',
                encoding="utf-8",
            )
            (package_dir / "_tool@common").write_text(
                'hom: "https://github.com/example/tool"\n', encoding="utf-8"
            )
            release = {
                "tag_name": "v1.3.0",
                "assets": [
                    {
                        "name": "tool-1.3.0-macos-arm64.zip",
                        "digest": f"sha256:{digest}",
                        "browser_download_url": (
                            "https://github.com/example/tool/releases/download/"
                            "v1.3.0/tool-1.3.0-macos-arm64.zip"
                        ),
                    }
                ],
            }
            with patch("check_package_updates.github_json", return_value=release):
                updates, _ = discover_updates(root)

        self.assertEqual(len(updates), 1)
        self.assertIn('file: "tool-1.3.0-macos-arm64.zip"', updates[0]["content"])

    def test_one_failing_package_does_not_abort_the_run(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            digest = "b" * 64
            for name in ("broken", "fine"):
                package_dir = root / name
                package_dir.mkdir(parents=True)
                (package_dir / f"_{name}@1.2.0.macos-arm64").write_text(
                    f'sha256: "{digest}"\n'
                    f'url: "https://github.com/example/{name}/releases/download/v1.2.0/'
                    f'{name}-1.2.0-macos-arm64.zip"\n',
                    encoding="utf-8",
                )
                (package_dir / f"_{name}@common").write_text(
                    f'hom: "https://github.com/example/{name}"\n', encoding="utf-8"
                )

            def fake_github_json(url: str) -> object:
                if "/example/broken/" in url:
                    raise RuntimeError("simulated transient failure")
                return {
                    "tag_name": "v1.3.0",
                    "assets": [
                        {
                            "name": "fine-1.3.0-macos-arm64.zip",
                            "digest": f"sha256:{'a' * 64}",
                            "browser_download_url": (
                                "https://github.com/example/fine/releases/download/"
                                "v1.3.0/fine-1.3.0-macos-arm64.zip"
                            ),
                        }
                    ],
                }

            with patch("check_package_updates.github_json", side_effect=fake_github_json):
                updates, skipped = discover_updates(root)

        self.assertEqual([(item["package"], item["version"]) for item in updates], [("fine", "1.3.0")])
        self.assertEqual(len(skipped), 1)
        self.assertIn("broken", skipped[0])
        self.assertIn("simulated transient failure", skipped[0])

    def test_a_total_api_outage_still_fails_loudly(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            package_dir = root / "tool"
            package_dir.mkdir(parents=True)
            (package_dir / "_tool@1.2.0.macos-arm64").write_text(
                f'sha256: "{"b" * 64}"\n'
                'url: "https://github.com/example/tool/releases/download/v1.2.0/tool-1.2.0-macos-arm64.zip"\n',
                encoding="utf-8",
            )
            (package_dir / "_tool@common").write_text(
                'hom: "https://github.com/example/tool"\n', encoding="utf-8"
            )
            with patch("check_package_updates.github_json", side_effect=RuntimeError("outage")):
                with self.assertRaises(RuntimeError):
                    discover_updates(root)


class IndexReleaseNotesTests(unittest.TestCase):
    def test_metadata_records_are_not_versions(self):
        notes = release_notes(
            [
                "tool/_tool@1.3.0.macos-arm64",
                "tool/_tool@1.3.0.linux-amd64",
                "tool/_tool@common",
                "README.md",
            ]
        )
        self.assertIn("`tool (1.3.0)`", notes)
        self.assertNotIn("common", notes)

    def test_notes_are_bilingual_english_first(self):
        notes = release_notes(["jq/_jq@1.9.0.macos-arm64"])
        self.assertIn("Index Update", notes)
        self.assertIn("增加软件包的新版本", notes)
        # 英文在前、中文在后：中文那一段必须排在整个英文部分之后。
        self.assertLess(notes.index("Add new versions"), notes.index("增加软件包的新版本"))
        self.assertLess(notes.index("you do not need to update"), notes.index("## 中文"))

    def test_only_metadata_paths_are_an_error(self):
        with self.assertRaises(ValueError):
            release_notes(["tool/_tool@common"])


class UpdateRecordValidationTests(unittest.TestCase):
    def setUp(self):
        self._previous_directory = os.getcwd()
        self._temporary_directory = tempfile.TemporaryDirectory()
        os.chdir(self._temporary_directory.name)

    def tearDown(self):
        os.chdir(self._previous_directory)
        self._temporary_directory.cleanup()

    def write_record(self, relative: str, text: str) -> Path:
        path = Path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_metadata_records_are_not_version_records(self):
        path = self.write_record(
            "tool/_tool@common", 'hom: "https://example.com"\n'
        )
        self.assertEqual(validate(path), [])

    def test_fixture_packages_are_not_validated(self):
        path = self.write_record(
            "test_no_sha256/_test_no_sha256@1.0.0.macos-arm64",
            'url: "https://raw.githubusercontent.com/SummerwaveOrg/Summerwave/main/test_no_sha256"\n',
        )
        self.assertEqual(validate(path), [])

    def test_conda_style_architecture_in_the_url_path_is_accepted(self):
        path = self.write_record(
            "tree/_tree@2.2.1.macos-amd64",
            f'sha256: "{"a" * 64}"\n'
            'file: "tree-2.2.1-h6e16a3a_0.conda"\n'
            'url: "https://conda.anaconda.org/conda-forge/osx-64/tree-2.2.1-h6e16a3a_0.conda"\n',
        )
        self.assertEqual(validate(path), [])

    def test_records_without_a_file_field_are_rejected(self):
        # 这类记录装不上，但索引里看着完全正常 —— 只能在这里拦。
        path = self.write_record(
            "tool/_tool@1.3.0.macos-arm64",
            f'sha256: "{"c" * 64}"\n'
            'url: "https://github.com/example/tool/releases/download/v1.3.0/tool-macos-arm64.zip"\n',
        )
        errors = validate(path)
        self.assertEqual(len(errors), 1)
        self.assertIn("missing the file field", errors[0])

    def test_contradictory_architecture_is_rejected(self):
        path = self.write_record(
            "tool/_tool@1.3.0.macos-amd64",
            f'sha256: "{"b" * 64}"\n'
            'file: "tool-macos-arm64.zip"\n'
            'url: "https://github.com/example/tool/releases/download/v1.3.0/tool-macos-arm64.zip"\n',
        )
        self.assertTrue(validate(path))


if __name__ == "__main__":
    unittest.main()
