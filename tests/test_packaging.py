"""Unit and contract tests for Bramble Flatpak automation, workflows, and packaging."""

from __future__ import annotations

import base64
import configparser
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import urllib.error
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, relative_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update_bramble = load_module("update_bramble", "scripts/update-bramble.py")
contract = load_module("check_pages_artifact_contract", "scripts/check-pages-artifact-contract.py")
prepare = load_module("prepare", "prepare.py")


class PnpmNativePreparationTests(unittest.TestCase):
    def test_verified_native_archive_without_bootstrap_or_network(self):
        def archive(path, filename, content):
            with tarfile.open(path, "w:gz") as tar:
                member = tarfile.TarInfo(filename)
                member.size = len(content)
                tar.addfile(member, io.BytesIO(content))
            return hashlib.sha256(path.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            version = "12.29.0"
            wrapper = cache / "pnpm.tgz"
            wrapper_sha = archive(wrapper, "package/bin/pnpm.mjs", b"throw Error('must not run');")
            for target, machine in (("linux-x64", "x86_64"), ("linux-arm64", "aarch64")):
                filename = cache / f"pnpm-exe.{target}-{version}.tgz"
                binary_sha = archive(filename, "package/pnpm", b"#!/bin/sh\nprintf '12.29.0\\n'\n")
                key = update_bramble.native_pin_key(target)
                options = dict(
                    pnpm_version=version, pnpm_sha256=wrapper_sha, cache_dir=cache,
                    pnpm_tarball=wrapper, native_pins={key: binary_sha}, offline=True,
                )
                with mock.patch.object(prepare.platform, "system", return_value="Linux"), \
                     mock.patch.object(prepare.platform, "machine", return_value=machine), \
                     mock.patch.object(prepare, "download_file") as download:
                    command = prepare.resolve_pnpm_command(**options)
                    self.assertEqual(len(command), 1)
                    self.assertEqual(Path(command[0]).name, "pnpm-native")
                    self.assertEqual(subprocess.check_output([*command, "--version"], text=True).strip(), version)
                    download.assert_not_called()
                    with self.assertRaisesRegex(SystemExit, "SHA256 mismatch"):
                        prepare.resolve_pnpm_command(**{**options, "native_pins": {key: "0" * 64}})
                    download.assert_not_called()


class UpdateBrambleTests(unittest.TestCase):
    def test_parse_desktop_version_filters_non_desktop_tags(self):
        self.assertEqual(update_bramble.parse_desktop_version("0.25.1-desktop"), (0, 25, 1))
        self.assertEqual(update_bramble.parse_desktop_version("1.2.10-desktop"), (1, 2, 10))
        for tag in (
            "1.47.2-chromium",
            "1.44.2-firefox",
            "0.38.1-android",
            "v0.25.1-desktop",
            "0.25.1",
            "0.25.1-desktop-rc1",
        ):
            with self.subTest(tag=tag):
                self.assertIsNone(update_bramble.parse_desktop_version(tag))

    def test_select_latest_desktop_release_ignores_drafts_prereleases_and_sorts_semver(self):
        releases = [
            {"tag_name": "1.47.2-chromium", "draft": False, "prerelease": False},
            {"tag_name": "0.99.0-desktop", "draft": True, "prerelease": False},
            {"tag_name": "0.98.0-desktop", "draft": False, "prerelease": True},
            {"tag_name": "0.25.2-desktop", "draft": False, "prerelease": False},
            {"tag_name": "0.25.10-desktop", "draft": False, "prerelease": False},
            {"tag_name": "0.25.1-desktop", "draft": False, "prerelease": False},
        ]
        selected = update_bramble.select_latest_desktop_release(releases)
        self.assertEqual(selected["tag_name"], "0.25.10-desktop")

        with self.assertRaises(ValueError):
            update_bramble.select_latest_desktop_release([
                {"tag_name": "1.47.2-chromium", "draft": False, "prerelease": False},
                {"tag_name": "0.25.1-desktop", "draft": False, "prerelease": True},
            ])

    def test_parse_pnpm_version(self):
        self.assertEqual(
            update_bramble.parse_pnpm_version('{"packageManager": "pnpm@10.33.0"}'),
            "10.33.0",
        )
        for bad in ("{}", '{"packageManager": "npm@10.0.0"}', '{"packageManager": "pnpm@10.33"}'):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    update_bramble.parse_pnpm_version(bad)

    def test_update_metainfo_xml_prepends_and_is_idempotent(self):
        base_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<component type="desktop-application">\n'
            '  <id>io.github._0cwa.Bramble</id>\n'
            '  <releases>\n'
            '    <release version="0.25.0" date="2026-12-04"/>\n'
            '  </releases>\n'
            '</component>\n'
        )
        updated = update_bramble.update_metainfo_xml(base_xml, "0.25.1", "2026-12-05")
        root = ET.fromstring(updated)
        versions = [(r.get("version"), r.get("date")) for r in root.findall("./releases/release")]
        self.assertEqual(versions, [("0.25.1", "2026-12-05"), ("0.25.0", "2026-12-04")])
        self.assertEqual(update_bramble.update_metainfo_xml(updated, "0.25.1", "2026-12-05"), updated)

    def test_update_metainfo_xml_handles_self_closing_or_missing_releases(self):
        for body in (
            '<component type="desktop-application">\n  <releases/>\n</component>\n',
            '<component type="desktop-application">\n  <id>io.github._0cwa.Bramble</id>\n</component>\n',
        ):
            updated = update_bramble.update_metainfo_xml(body, "0.25.1", "2026-12-05")
            root = ET.fromstring(updated)
            versions = [r.get("version") for r in root.findall("./releases/release")]
            self.assertEqual(versions, ["0.25.1"])

    def test_update_manifest_pnpm_updates_url_and_sha256_only(self):
        old_sha = "a" * 64
        new_sha = "b" * 64
        manifest = (
            "      - type: archive\n"
            "        url: https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz\n"
            f"        sha256: {'c' * 64}\n"
            "      - type: archive\n"
            "        url: https://registry.npmjs.org/pnpm/-/pnpm-10.33.0.tgz\n"
            f"        sha256: {old_sha}\n"
        )
        updated = update_bramble.update_manifest_pnpm(manifest, "10.34.0", new_sha)
        self.assertIn("https://registry.npmjs.org/pnpm/-/pnpm-10.34.0.tgz", updated)
        self.assertIn(f"sha256: {new_sha}", updated)
        self.assertIn(f"sha256: {'c' * 64}", updated)
        with self.assertRaises(ValueError):
            update_bramble.update_manifest_pnpm(manifest + manifest, "10.34.0", new_sha)

    def test_update_manifest_native_pnpm_pins_both_architectures(self):
        pins = {
            update_bramble.native_pin_key("linux-x64"): "b" * 64,
            update_bramble.native_pin_key("linux-arm64"): "c" * 64,
        }
        manifest = "".join(
            f"        url: {update_bramble.native_archive_url(target, '12.29.0')}\n"
            f"        sha256: {'a' * 64}\n"
            for target in update_bramble.PNPM_NATIVE_TARGETS
        )
        updated = update_bramble.update_manifest_native_pnpm(manifest, "12.30.0", pins)
        for target in update_bramble.PNPM_NATIVE_TARGETS:
            self.assertIn(update_bramble.native_archive_url(target, "12.30.0"), updated)
            self.assertIn(pins[update_bramble.native_pin_key(target)], updated)
        with self.assertRaises(ValueError):
            update_bramble.update_manifest_native_pnpm(manifest + manifest, "12.30.0", pins)
        with self.assertRaises(ValueError):
            update_bramble.update_manifest_native_pnpm(manifest.splitlines()[0], "12.30.0", pins)

    def test_run_update_dereferences_annotated_tag_and_updates_pnpm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_pnpm_sha = "a" * 64
            new_tarball = b"synthetic pnpm 10.34.0 tarball"
            new_pnpm_sha = hashlib.sha256(new_tarball).hexdigest()
            new_commit = "1" * 40
            tag_object_sha = "2" * 40

            (root / "bramble-release.json").write_text(
                json.dumps(
                    {
                        "upstream_repo": "bramble-sh/bramble",
                        "version": "0.25.0",
                        "tag": "0.25.0-desktop",
                        "commit": "0" * 40,
                        "release_date": "2026-12-04",
                        "pnpm_version": "10.33.0",
                        "pnpm_sha256": old_pnpm_sha,
                    },
                    indent=2,
                ) + "\n",
                encoding="utf-8",
            )
            (root / "io.github._0cwa.Bramble.metainfo.xml").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<component type="desktop-application">\n'
                '  <id>io.github._0cwa.Bramble</id>\n'
                '  <releases>\n'
                '    <release version="0.25.0" date="2026-12-04"/>\n'
                '  </releases>\n'
                '</component>\n',
                encoding="utf-8",
            )
            (root / "io.github._0cwa.Bramble.yml").write_text(
                "      - type: archive\n"
                "        url: https://registry.npmjs.org/pnpm/-/pnpm-10.33.0.tgz\n"
                f"        sha256: {old_pnpm_sha}\n",
                encoding="utf-8",
            )

            pkg_b64 = base64.b64encode(b'{"packageManager": "pnpm@10.34.0"}').decode("ascii")

            def fake_json(url: str):
                if url == "https://api.github.com/repos/bramble-sh/bramble/releases?per_page=100":
                    return [
                        {"tag_name": "1.47.2-chromium", "draft": False, "prerelease": False, "published_at": "2026-12-05T05:00:00Z"},
                        {"tag_name": "0.25.1-desktop", "draft": False, "prerelease": False, "published_at": "2026-12-05T05:45:43Z"},
                    ]
                if url == "https://api.github.com/repos/bramble-sh/bramble/git/ref/tags/0.25.1-desktop":
                    return {"object": {"type": "tag", "sha": tag_object_sha}}
                if url == f"https://api.github.com/repos/bramble-sh/bramble/git/tags/{tag_object_sha}":
                    return {"object": {"type": "commit", "sha": new_commit}}
                if url == f"https://api.github.com/repos/bramble-sh/bramble/contents/package.json?ref={new_commit}":
                    return {"encoding": "base64", "content": pkg_b64}
                raise AssertionError(f"Unexpected JSON URL: {url}")

            def fake_bytes(url: str) -> bytes:
                self.assertEqual(url, "https://registry.npmjs.org/pnpm/-/pnpm-10.34.0.tgz")
                return new_tarball

            check_out = update_bramble.run_update(root, check_only=True, fetch_json=fake_json, fetch_bytes=fake_bytes)
            self.assertEqual(check_out["changed"], "true")
            self.assertEqual(json.loads((root / "bramble-release.json").read_text())["version"], "0.25.0")

            apply_out = update_bramble.run_update(root, check_only=False, fetch_json=fake_json, fetch_bytes=fake_bytes)
            self.assertEqual(apply_out, {
                "version": "0.25.1",
                "tag": "bramble-v0.25.1",
                "upstream_tag": "0.25.1-desktop",
                "commit": new_commit,
                "changed": "true",
                "release_date": "2026-12-05",
            })
            pin = json.loads((root / "bramble-release.json").read_text())
            self.assertEqual(pin["version"], "0.25.1")
            self.assertEqual(pin["commit"], new_commit)
            self.assertEqual(pin["pnpm_version"], "10.34.0")
            self.assertEqual(pin["pnpm_sha256"], new_pnpm_sha)
            self.assertIn("pnpm-10.34.0.tgz", (root / "io.github._0cwa.Bramble.yml").read_text())
            self.assertIn(new_pnpm_sha, (root / "io.github._0cwa.Bramble.yml").read_text())

            noop_out = update_bramble.run_update(
                root,
                check_only=False,
                fetch_json=fake_json,
                fetch_bytes=lambda u: (_ for _ in ()).throw(AssertionError(f"Should not fetch {u} on unchanged pnpm")),
            )
            self.assertEqual(noop_out["changed"], "false")

    def test_http_get_json_falls_back_to_gh_on_unauthenticated_rate_limit(self):
        url = "https://api.github.com/repos/bramble-sh/bramble/releases?per_page=30"
        rate_limit = urllib.error.HTTPError(url, 403, "rate limit exceeded", hdrs=None, fp=None)
        fake_proc = subprocess.CompletedProcess(["gh", "api", "repos/bramble-sh/bramble/releases?per_page=30"], 0, stdout='[{"tag_name": "0.25.1-desktop"}]', stderr="")

        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(update_bramble, "http_get_bytes", side_effect=rate_limit),
            mock.patch.object(update_bramble.shutil, "which", return_value="/usr/bin/gh"),
            mock.patch.object(update_bramble.subprocess, "run", return_value=fake_proc) as mock_run,
        ):
            data = update_bramble.http_get_json(url)
            self.assertEqual(data, [{"tag_name": "0.25.1-desktop"}])
            mock_run.assert_called_once_with(
                ["gh", "api", "repos/bramble-sh/bramble/releases?per_page=30"],
                check=True,
                capture_output=True,
                text=True,
            )

        with (
            mock.patch.dict(os.environ, {"GITHUB_TOKEN": "present"}, clear=True),
            mock.patch.object(update_bramble, "http_get_bytes", side_effect=rate_limit),
            mock.patch.object(update_bramble.subprocess, "run") as mock_run,
        ):
            with self.assertRaises(urllib.error.HTTPError):
                update_bramble.http_get_json(url)
            mock_run.assert_not_called()


class PagesArtifactContractTests(unittest.TestCase):
    def test_real_pages_workflow_satisfies_contract(self):
        contract.check_contract(ROOT / ".github/workflows/pages-flatpak-repo.yml")

    def test_rejects_unsafe_mutations(self):
        real_text = (ROOT / ".github/workflows/pages-flatpak-repo.yml").read_text(encoding="utf-8")
        mutations = [
            real_text.replace("          - arch: aarch64\n            runner: ubuntu-24.04-arm\n", ""),
            real_text.replace("name: bramble-ostree-x86_64", "pattern: bramble-ostree-*"),
            real_text.replace("path: inputs/bramble-ostree-aarch64", "path: inputs\n          merge-multiple: true"),
            real_text.replace(
                'flatpak build-sign',
                'flatpak build-sign\n            # moved\n',
            ).replace(
                'test "$(ostree rev-parse --repo=site/repo "$expected_ref")" = "$validated_commit"',
                'flatpak build-sign --early\n            test "$(ostree rev-parse --repo=site/repo "$expected_ref")" = "$validated_commit"',
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for idx, mutated in enumerate(mutations):
                with self.subTest(idx=idx):
                    path = Path(tmp) / f"pages-{idx}.yml"
                    path.write_text(mutated, encoding="utf-8")
                    with self.assertRaises(AssertionError):
                        contract.check_contract(path)


class WorkflowAndTemplateContractTests(unittest.TestCase):
    def test_flatpak_templates_contain_required_fields_and_placeholders(self):
        repo_tpl = (ROOT / "bramble.flatpakrepo.in").read_text(encoding="utf-8")
        ref_tpl = (ROOT / "bramble.flatpakref.in").read_text(encoding="utf-8")

        for line in (
            "[Flatpak Repo]",
            "Title=Bramble Flatpak",
            "Url=@FLATPAK_REPO_URL@/repo/",
            "Homepage=https://github.com/@GITHUB_REPOSITORY@",
            "DefaultBranch=master",
            "DeploySideloadCollectionID=io.github._0cwa.Bramble.Repository",
            "GPGKey=@GPG_KEY@",
        ):
            self.assertIn(line, repo_tpl)

        for line in (
            "[Flatpak Ref]",
            "Title=Bramble",
            "Name=io.github._0cwa.Bramble",
            "Branch=master",
            "Url=@FLATPAK_REPO_URL@/repo/",
            "SuggestRemoteName=bramble",
            "Homepage=https://github.com/@GITHUB_REPOSITORY@",
            "RuntimeRepo=https://flathub.org/repo/flathub.flatpakrepo",
            "IsRuntime=false",
            "GPGKey=@GPG_KEY@",
        ):
            self.assertIn(line, ref_tpl)

    def test_workflows_enforce_multiarch_and_least_privilege(self):
        for rel in (
            ".github/workflows/build.yml",
            ".github/workflows/release.yml",
            ".github/workflows/pages-flatpak-repo.yml",
            ".github/workflows/update-bramble.yml",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            with self.subTest(workflow=rel):
                self.assertIn("arch: x86_64", text)
                self.assertIn("arch: aarch64", text)
                self.assertIn("ubuntu-24.04-arm", text)
                self.assertIn("ghcr.io/flathub-infra/flatpak-github-actions:gnome-51", text)
                self.assertIn("bash tests/check-publication.sh source", text)
                self.assertIn("bash tests/check-publication.sh installed", text)
                self.assertRegex(text, r"(?m)^permissions:\n  contents: read\s*$")

        updater = (ROOT / ".github/workflows/update-bramble.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "23 * * * *"', updater)
        self.assertIn('git push --atomic --force-with-lease="refs/heads/main:$BASE_SHA"', updater)
        self.assertIn("release.yml", updater)
        self.assertIn("build.yml", updater)
        self.assertIn("pages-flatpak-repo.yml", updater)
        # Ensure untrusted update & validate jobs never reference secrets.
        publish_idx = updater.index("\n  publish:")
        self.assertNotIn("secrets.", updater[:publish_idx])


class PublicationGateTests(unittest.TestCase):
    def test_installed_gate_rejects_missing_bundle(self):
        result = subprocess.run(
            ["bash", str(ROOT / "tests/check-publication.sh"), "installed", "/nonexistent/bramble.flatpak"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)


@unittest.skipUnless((ROOT / "bramble-release.json").exists(), "waiting for packaging lane files")
class PackagingConsistencyTests(unittest.TestCase):
    def test_release_pin_and_metainfo_match(self):
        pin = json.loads((ROOT / "bramble-release.json").read_text(encoding="utf-8"))
        for key in ("upstream_repo", "version", "tag", "commit", "release_date", "pnpm_version", "pnpm_sha256"):
            self.assertIn(key, pin)
        self.assertRegex(pin["version"], r"^\d+\.\d+\.\d+$")
        self.assertEqual(pin["tag"], f"{pin['version']}-desktop")
        self.assertRegex(pin["commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(pin["pnpm_sha256"], r"^[0-9a-f]{64}$")
        manifest = (ROOT / "io.github._0cwa.Bramble.yml").read_text()
        self.assertEqual(
            update_bramble.update_manifest_pnpm(manifest, pin["pnpm_version"], pin["pnpm_sha256"]),
            manifest,
        )
        if int(pin["pnpm_version"].split(".")[0]) >= 11:
            self.assertEqual(
                update_bramble.update_manifest_native_pnpm(manifest, pin["pnpm_version"], pin),
                manifest,
            )

        metainfo = ET.fromstring((ROOT / "io.github._0cwa.Bramble.metainfo.xml").read_text(encoding="utf-8"))
        self.assertEqual(metainfo.findtext("id"), "io.github._0cwa.Bramble")
        self.assertEqual(metainfo.findtext("project_license"), "GPL-3.0-only")
        launchable = metainfo.find("launchable")
        self.assertIsNotNone(launchable)
        assert launchable is not None
        self.assertEqual(launchable.text, "io.github._0cwa.Bramble.desktop")
        releases = metainfo.findall("./releases/release")
        self.assertTrue(releases)
        self.assertEqual(releases[0].get("version"), pin["version"])
        urls = [u.text or "" for u in metainfo.findall("url")]
        self.assertTrue(any("github.com/0cwa/bramble-flatpak/issues" in u for u in urls), urls)

    def assert_desktop_entry(self, text: str) -> None:
        desktop = configparser.ConfigParser(delimiters=("=",), interpolation=None)
        desktop.optionxform = str
        desktop.read_string(text)
        entry = desktop["Desktop Entry"]
        self.assertEqual(entry.get("Name"), "Bramble", "[Desktop Entry] Name")
        self.assertEqual(entry.get("Type"), "Application", "[Desktop Entry] Type")
        self.assertEqual(entry.get("Icon"), "io.github._0cwa.Bramble", "[Desktop Entry] Icon")
        command = entry.get("Exec", "").split(maxsplit=1)
        self.assertEqual(command[0] if command else None, "bramble-desktop", "[Desktop Entry] Exec")

    def test_desktop_entry_checks_main_launcher(self):
        desktop = (
            "[Desktop Entry]\nName=Bramble\nType=Application\nActions=Open;\n"
            "Exec=bramble-desktop %U\nIcon=io.github._0cwa.Bramble\n"
            "[Desktop Action Open]\nName=Open\n"
            "Exec=bramble-desktop\nIcon=io.github._0cwa.Bramble\n"
        )
        self.assert_desktop_entry(desktop)
        for key, value in (("Exec", "bramble-desktop"), ("Icon", "io.github._0cwa.Bramble")):
            with self.subTest(key=key):
                broken = desktop.replace(f"{key}={value}", f"{key}={value}-old", 1)
                with self.assertRaisesRegex(AssertionError, rf"\[Desktop Entry\] {key}"):
                    self.assert_desktop_entry(broken)

    def test_desktop_entry_and_icons(self):
        desktop = (ROOT / "io.github._0cwa.Bramble.desktop").read_text(encoding="utf-8")
        self.assert_desktop_entry(desktop)

        for size in (32, 64, 128, 256, 512):
            icon = ROOT / f"icons/hicolor/{size}x{size}/apps/io.github._0cwa.Bramble.png"
            self.assertTrue(icon.is_file(), f"Missing icon: {icon}")
            data = icon.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), (size, size))

    def test_manifest_sandbox_and_pinned_urls(self):
        manifest = (ROOT / "io.github._0cwa.Bramble.yml").read_text(encoding="utf-8")
        self.assertIn("app-id: io.github._0cwa.Bramble", manifest)
        self.assertIn("runtime: org.gnome.Platform", manifest)
        self.assertIn("runtime-version: '51'", manifest)
        for forbidden in ("--filesystem=home", "--filesystem=host", "--filesystem=host-os", "--filesystem=host-etc"):
            self.assertNotIn(forbidden, manifest)
        for required in (
            r"(?m)^[ \t]*-[ \t]+--share=network[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--talk-name=org\.freedesktop\.secrets[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--system-talk-name=org\.freedesktop\.login1[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--system-talk-name=net\.reactivated\.Fprint[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=~/\.ssh:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=~/\.mozilla/native-messaging-hosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=xdg-config/google-chrome/NativeMessagingHosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=xdg-config/chromium/NativeMessagingHosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=xdg-config/trivalent/NativeMessagingHosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=~/\.var/app/com\.brave\.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=~/\.var/app/com\.google\.Chrome/config/google-chrome/NativeMessagingHosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=~/\.var/app/io\.gitlab\.librewolf-community/\.librewolf/native-messaging-hosts:create[ \t]*$",
            r"(?m)^[ \t]*-[ \t]+--filesystem=~/\.var/app/org\.mozilla\.firefox/\.mozilla/native-messaging-hosts:create[ \t]*$",
        ):
            self.assertRegex(manifest, required)
        urls = re.findall(r"^[ \t]*url:[ \t]*(\S+)[ \t]*$", manifest, re.MULTILINE)
        self.assertTrue(urls)
        for url in urls:
            self.assertTrue(url.startswith("https://"), url)
            self.assertNotRegex(url, r"(?:^|/)(?:latest(?:/download)?|download/latest)(?:/|$)")

    def test_patches_apply_on_synthetic_source(self):
        self._check_patches_apply_on_synthetic_source(structured=False)

    def test_patches_apply_on_structured_browser_source(self):
        self._check_patches_apply_on_synthetic_source(structured=True)

    def _check_patches_apply_on_synthetic_source(self, *, structured):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "bramble"
            (src / "clients/desktop/src-tauri/src/bin").mkdir(parents=True)
            (src / "clients/desktop/src-tauri/capabilities").mkdir(parents=True)
            (src / "clients/desktop/src-tauri/Cargo.toml").write_text(
                '[package]\nname = "bramble-desktop"\n\n'
                '[features]\ndefault = ["proxy-bin"]\n\n'
                '[dependencies]\n'
                'tauri-plugin-updater = "2.14.1"\n'
                'sigsum = "0.4.0"\n'
                'tauri-plugin-process = "2.3.1"\n'
                'tauri-plugin-autostart = "2.5.1"\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/tauri.conf.json").write_text(
                '{\n  "identifier": "app.bramble.desktop"\n}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/capabilities/default.json").write_text(
                '{\n  "permissions": [\n\t\t"updater:allow-check",\n\t\t"process:allow-restart",\n\t\t"core:default"\n  ]\n}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/lib.rs").write_text(
                'mod autostart;\n'
                '#[cfg(desktop)]\nmod update_log;\n#[cfg(desktop)]\nmod updates;\n'
                'fn f() {\n'
                '    !cfg!(target_os = "linux") || std::env::var_os("APPIMAGE").is_some();\n'
                '    let builder = builder\n'
                '        .plugin(tauri_plugin_clipboard_manager::init())\n'
                '        .plugin(tauri_plugin_dialog::init());\n'
                '#[cfg(not(target_os = "macos"))]\n    let builder = builder.plugin(autostart::plugin());\n'
                'if autostart::launched_hidden() {}\n'
                '            #[cfg(desktop)]\n            {\n                app.handle()\n                    .plugin(tauri_plugin_updater::Builder::new().build())?;\n            }\n'
                '            manifest::refresh();\n'
                '#[cfg(any(target_os = "linux", target_os = "macos"))]\n            autostart::refresh(app.handle());\n'
                '            #[cfg(desktop)]\n            updates::updates_install,\n'
                '}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/socket_addr.rs").write_text(
                'pub const APP_IDENTIFIER: &str = "app.bramble.desktop";\n'
                'fn data_dir_from(base: std::path::PathBuf) -> Option<std::path::PathBuf> {\n'
                '        Some(base.join(APP_IDENTIFIER))\n'
                '}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/manifest.rs").write_text(
                'const BROWSERS: &[(&str, &str)] = &[\n'
                '    ("Opera", "opera"),\n'
                '];\n'
                'fn browser_root() {\n'
                '    let xdg = std::env::var_os("XDG_CONFIG_HOME");\n'
                '}\n'
                'fn proxy_path() {\n'
                '        // Set by the AppImage runtime to the image\'s own path, and by nothing else.\n'
                '        if std::env::var_os("APPIMAGE").is_some() {\n'
                '            return durable_copy(&beside);\n'
                '        }\n'
                '}\n'
                '#[cfg(target_os = "linux")]\n'
                'fn durable_copy(mounted: &Path) -> Option<PathBuf> {\n'
                '    copy_into(&crate::socket_addr::app_data_dir()?, mounted)\n'
                '}\n'
                'fn firefox_present(home: &Path, config: &Path) -> bool {\n'
                '    FIREFOX_FAMILY.iter().any(|dir| home.join(dir).is_dir())\n'
                '        || config.join("mozilla/firefox").is_dir()\n'
                '}\n'
                'pub fn refresh() {\n'
                '                #[cfg(target_os = "macos")]\n'
                '                if install_orion(Path::new(&home), &proxy) {\n'
                '                    installed.push("Orion");\n'
                '                }\n'
                '}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/socket.rs").write_text(
                'pub fn listen(root: &Path) -> std::io::Result<()> {\n'
                '    let listener = ipc::Listener::bind(root)?;\n'
                '    let root = root.to_path_buf();\n'
                '    thread::spawn(move || {\n'
                '        for stream in listener.incoming() {\n'
                '        }\n'
                '    });\n'
                '    Ok(())\n'
                '}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/bin/proxy.rs").write_text(
                'fn main() -> ExitCode {\n'
                '    let Some(root) = ipc::client_root() else {\n'
                '        eprintln!("bramble-proxy: unsupported platform");\n'
                '        report_unavailable();\n'
                '        return ExitCode::FAILURE;\n'
                '    };\n\n'
                '    let Ok(socket) = ipc::connect(&root) else {\n'
                '        // The ordinary case when Bramble is not running, not an error worth shouting about.\n'
                '        eprintln!("bramble-proxy: no app listening for {}", root.display());\n'
                '        report_unavailable();\n'
                '        return ExitCode::FAILURE;\n'
                '    };\n'
                '}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/lifetime.rs").write_text(
                'pub fn install_tray(app: &AppHandle) -> tauri::Result<()> {\n'
                '    builder.build(app)?;\n'
                '    #[cfg(windows)]\n'
                '    watch_taskbar(app.clone());\n'
                '    Ok(())\n'
                '}\n',
                encoding="utf-8",
            )
            (src / "clients/desktop/src-tauri/src/index_store.rs").write_text(
                'use tauri::AppHandle;\n'
                'use tauri_plugin_clipboard_manager::ClipboardExt;\n'
                'fn copy_for_a_while(app: &AppHandle, text: String) -> Result<(), String> {\n'
                '    app.clipboard()\n'
                '        .write_text(text)\n'
                '        .map_err(|e| format!("clipboard: {e}"))?;\n'
                '            let _ = handle.clipboard().clear();\n'
                '    Ok(())\n'
                '}\n',
                encoding="utf-8",
            )
            if structured:
                manifest_path = src / "clients/desktop/src-tauri/src/manifest.rs"
                text = manifest_path.read_text()
                text = text.replace(
                    'const BROWSERS: &[(&str, &str)] = &[\n    ("Opera", "opera"),\n];',
                    '#[cfg(target_os = "linux")]\nconst FIREFOX_HOSTS: &str = "native-messaging-hosts";',
                ).replace(
                    '    FIREFOX_FAMILY.iter().any(|dir| home.join(dir).is_dir())\n'
                    '        || config.join("mozilla/firefox").is_dir()',
                    '        .any(|dir| dir.is_dir());\n    if !present {',
                ).replace(
                    '                #[cfg(target_os = "macos")]\n'
                    '                if install_orion(Path::new(&home), &proxy) {\n'
                    '                    installed.push("Orion");\n'
                    '                }',
                    '                installed.extend(install_own_folders(Path::new(&home), &root, &proxy));',
                )
                manifest_path.write_text(text)
                manifest_path.with_name("browsers.rs").write_text(
                    'pub const CHROMIUM: &[Chromium] = &[\n    Chromium {\n'
                    '        name: "Opera",\n        windows: None,\n    },\n];\n\n'
                    '/// A browser that reads Firefox'
                )
            subprocess.run([sys.executable, str(ROOT / "patches/apply.py"), str(src)], check=True)
            self.assertIn(
                '"identifier": "io.github._0cwa.Bramble"',
                (src / "clients/desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"),
            )
            self.assertIn(
                'flatpak = ["proxy-bin", "tauri/custom-protocol"]',
                (src / "clients/desktop/src-tauri/Cargo.toml").read_text(encoding="utf-8"),
            )
            self.assertIn(
                "manifest::refresh();",
                (src / "clients/desktop/src-tauri/src/lib.rs").read_text(encoding="utf-8"),
            )
            self.assertIn(
                '"io.github._0cwa.Bramble"',
                (src / "clients/desktop/src-tauri/src/socket_addr.rs").read_text(encoding="utf-8"),
            )
            manifest_rs = (src / "clients/desktop/src-tauri/src/manifest.rs").read_text(encoding="utf-8")
            self.assertIn("flatpak_proxy_wrapper()", manifest_rs)
            self.assertIn("exec flatpak run --command=bramble-proxy io.github._0cwa.Bramble", manifest_rs)
            if structured:
                browsers = (src / "clients/desktop/src-tauri/src/browsers.rs").read_text()
                self.assertIn('name: "Trivalent",\n        macos: None,\n        linux: Some("trivalent"),\n        windows: None,', browsers)
                self.assertIn("install_own_folders(Path::new(&home), &root, &proxy)", manifest_rs)
            else:
                self.assertIn('("Trivalent", "trivalent")', manifest_rs)
            self.assertIn('pub(crate) const FLATPAK_BROWSER_HOSTS: &[(&str, &str, &str, bool)]', manifest_rs)
            self.assertIn('fn install_flatpak_browsers(home: &Path)', manifest_rs)
            self.assertIn('installed.extend(install_flatpak_browsers(Path::new(&home)));', manifest_rs)
            socket_rs = (src / "clients/desktop/src-tauri/src/socket.rs").read_text(encoding="utf-8")
            self.assertIn("spawn_flatpak_browser_bridges(&root);", socket_rs)
            self.assertIn("crate::manifest::FLATPAK_BROWSER_HOSTS", socket_rs)
            proxy_rs = (src / "clients/desktop/src-tauri/src/bin/proxy.rs").read_text(encoding="utf-8")
            self.assertIn("/proc/self/fd/{}/.bramble.sock", proxy_rs)
            # Upstream code after the connect names `root`, so it must stay in the outer scope.
            self.assertIn("let (socket, root) = if let Some(found) = sibling_socket {", proxy_rs)
            self.assertIn('let xdg = if cfg!(feature = "flatpak") {', manifest_rs)
            self.assertIn('cfg!(feature = "flatpak") && home.join(FIREFOX_HOSTS).is_dir()', manifest_rs)
            patched_lifetime = (src / "clients/desktop/src-tauri/src/lifetime.rs").read_text(encoding="utf-8")
            self.assertIn("builder = builder.temp_dir_path(dir);", patched_lifetime)
            self.assertIn("fn flatpak_tray_icon_dir(app: &AppHandle)", patched_lifetime)
            self.assertIn('std::env::var_os("FLATPAK_ID")', patched_lifetime)
            patched_lib = (src / "clients/desktop/src-tauri/src/lib.rs").read_text(encoding="utf-8")
            self.assertIn("mod flatpak_clipboard;", patched_lib)
            self.assertIn("builder.plugin(flatpak_clipboard::plugin())", patched_lib)
            self.assertIn(
                '#[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
                '    let builder = builder.plugin(tauri_plugin_clipboard_manager::init());',
                patched_lib,
            )
            patched_index = (src / "clients/desktop/src-tauri/src/index_store.rs").read_text(encoding="utf-8")
            self.assertIn(
                '#[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
                'use tauri_plugin_clipboard_manager::ClipboardExt;',
                patched_index,
            )
            self.assertIn("crate::flatpak_clipboard::write_text(app, text)", patched_index)
            self.assertIn("crate::flatpak_clipboard::clear(&handle)", patched_index)
            clipboard_rs = (src / "clients/desktop/src-tauri/src/flatpak_clipboard.rs").read_text(encoding="utf-8")
            self.assertIn('tauri::plugin::Builder::new("clipboard-manager")', clipboard_rs)
            self.assertIn("commands::write_text,", clipboard_rs)
            self.assertIn("commands::write_secret,", clipboard_rs)
            self.assertIn("commands::read_text,", clipboard_rs)
            self.assertIn("commands::clear,", clipboard_rs)
            self.assertIn("gtk_clipboard_set_text", clipboard_rs)
            self.assertIn("gtk_clipboard_request_text", clipboard_rs)
            self.assertIn("gtk_clipboard_clear", clipboard_rs)


if __name__ == "__main__":
    unittest.main()
