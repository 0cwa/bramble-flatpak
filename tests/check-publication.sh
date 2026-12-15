#!/usr/bin/env bash
# Shared gates for candidate updates, release bundles, and the Pages repository.
set -euo pipefail

tests_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$tests_dir/.."

case ${1:-} in
    source)
        [[ $# == 1 ]]
        python3 -m unittest discover -s tests -p 'test_*.py'
        python3 scripts/check-pages-artifact-contract.py
        for script in tests/*.sh; do
            bash -n "$script"
        done
        if command -v desktop-file-validate >/dev/null 2>&1; then
            desktop-file-validate io.github._0cwa.Bramble.desktop
        elif [[ "${CI:-}" == "true" ]]; then
            echo "desktop-file-validate is required in CI." >&2
            exit 1
        else
            echo "Note: desktop-file-validate not installed; skipping desktop-file-validate." >&2
        fi
        if command -v appstreamcli >/dev/null 2>&1; then
            appstreamcli validate --no-net --pedantic io.github._0cwa.Bramble.metainfo.xml
        elif [[ "${CI:-}" == "true" ]]; then
            echo "appstreamcli is required in CI." >&2
            exit 1
        else
            echo "Note: appstreamcli not installed; skipping appstreamcli validate." >&2
        fi
        python3 - <<'PY'
import json
import re
from pathlib import Path
import xml.etree.ElementTree as ET

pin = json.loads(Path("bramble-release.json").read_text(encoding="utf-8"))
version = str(pin["version"])
assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"Invalid version in bramble-release.json: {version!r}"
assert re.fullmatch(r"[0-9a-f]{40}", str(pin["commit"])), "Invalid commit SHA in bramble-release.json"
assert re.fullmatch(r"[0-9a-f]{64}", str(pin["pnpm_sha256"])), "Invalid pnpm_sha256 in bramble-release.json"

metainfo = ET.fromstring(Path("io.github._0cwa.Bramble.metainfo.xml").read_text(encoding="utf-8"))
releases = metainfo.findall("./releases/release")
assert releases, "io.github._0cwa.Bramble.metainfo.xml has no <release> entries"
assert releases[0].get("version") == version, (
    f"Latest metainfo release {releases[0].get('version')!r} != bramble-release.json {version!r}"
)

for size in ("32x32", "64x64", "128x128", "256x256", "512x512"):
    icon = Path(f"icons/hicolor/{size}/apps/io.github._0cwa.Bramble.png")
    assert icon.is_file() and icon.stat().st_size > 0, f"Missing icon: {icon}"

manifest = Path("io.github._0cwa.Bramble.yml").read_text(encoding="utf-8")
for forbidden in ("--filesystem=home", "--filesystem=host", "--filesystem=host-os", "--filesystem=host-etc"):
    assert forbidden not in manifest, f"Forbidden sandbox permission in manifest: {forbidden}"
for required in (
    r"^[ \t]*-[ \t]+--share=network[ \t]*$",
    r"^[ \t]*-[ \t]+--talk-name=org\.freedesktop\.secrets[ \t]*$",
    r"^[ \t]*-[ \t]+--system-talk-name=org\.freedesktop\.login1[ \t]*$",
    r"^[ \t]*-[ \t]+--system-talk-name=net\.reactivated\.Fprint[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=~/\.ssh:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=~/\.mozilla/native-messaging-hosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=xdg-config/google-chrome/NativeMessagingHosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=xdg-config/chromium/NativeMessagingHosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=xdg-config/trivalent/NativeMessagingHosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=~/\.var/app/com\.brave\.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=~/\.var/app/com\.google\.Chrome/config/google-chrome/NativeMessagingHosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=~/\.var/app/io\.gitlab\.librewolf-community/\.librewolf/native-messaging-hosts:create[ \t]*$",
    r"^[ \t]*-[ \t]+--filesystem=~/\.var/app/org\.mozilla\.firefox/\.mozilla/native-messaging-hosts:create[ \t]*$",
):
    assert re.search(required, manifest, re.MULTILINE), (
        f"Missing required sandbox permission in manifest: {required}"
    )

urls = re.findall(r"^[ \t]*url:[ \t]*(\S+)[ \t]*$", manifest, re.MULTILINE)
assert urls, "Manifest has no source URLs"
for url in urls:
    assert url.startswith("https://"), f"Non-HTTPS source URL in manifest: {url}"
    assert not re.search(r"(?:^|/)(?:latest(?:/download)?|download/latest)(?:/|$)", url), (
        f"Unpinned latest URL in manifest: {url}"
    )

blocks = re.split(r"(?m)^[ \t]*-[ \t]+type:[ \t]*\S+[ \t]*$", manifest)[1:]
url_blocks = [b for b in blocks if re.search(r"^[ \t]*url:[ \t]*\S+", b, re.MULTILINE)]
assert len(url_blocks) == len(urls), "Failed to match all url: source blocks in manifest"
for block in url_blocks:
    chunk = re.split(r"(?m)^[ \t]{2,6}(?:build-commands|config-opts|build-options|cleanup|modules):", block)[0]
    assert re.search(r"^[ \t]*sha256:[ \t]*[0-9a-f]{64}[ \t]*$", chunk, re.MULTILINE), (
        f"Source URL block missing 64-hex sha256:\n{chunk.strip()}"
    )
PY
        ;;
    installed)
        if [[ $# != 2 ]]; then
            echo "Usage: bash $0 source | installed /path/to/bramble.flatpak" >&2
            exit 2
        fi
        bundle=$(realpath -- "$2")
        [[ -f "$bundle" ]]
        bundle_digest=$(sha256sum -- "$bundle")

        work_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/bramble-installed-checks.XXXXXXXX")
        trap 'rm -rf -- "$work_dir"' EXIT

        # Hardened hosts may ship a non-executable /usr/bin/ostree; fall back to the
        # copy inside org.flatpak.Builder. CI images have a working ostree on PATH.
        if ! ostree --version >/dev/null 2>&1; then
            if flatpak info org.flatpak.Builder >/dev/null 2>&1; then
                ostree() {
                    flatpak run --filesystem="$work_dir" --command=ostree org.flatpak.Builder "$@"
                }
            else
                echo "ostree is not runnable and org.flatpak.Builder is not installed" >&2
                exit 1
            fi
        fi

        repo_dir="$work_dir/repo"
        ostree init --repo="$repo_dir" --mode=bare-user
        flatpak build-import-bundle "$repo_dir" "$bundle"
        ostree fsck --repo="$repo_dir" --all

        mapfile -t refs < <(ostree refs --repo="$repo_dir" | grep -E '^app/io\.github\._0cwa\.Bramble/[^/]+/master$' || true)
        if [[ ${#refs[@]} != 1 ]]; then
            echo "Expected exactly one app ref in bundle, found: ${refs[*]:-<none>}" >&2
            exit 1
        fi
        ref="${refs[0]}"

        metadata_file="$work_dir/metadata"
        files_listing="$work_dir/files.txt"
        ostree cat --repo="$repo_dir" "$ref" /metadata > "$metadata_file"
        ostree ls --repo="$repo_dir" -R "$ref" /files > "$files_listing"

        python3 - "$metadata_file" "$files_listing" "$ref" <<'PY'
import configparser
from pathlib import Path
import re
import sys

metadata_path, listing_path, ref = sys.argv[1:4]
arch = ref.split("/")[2]

cp = configparser.ConfigParser()
cp.optionxform = str
cp.read(metadata_path, encoding="utf-8")

assert cp.get("Application", "name") == "io.github._0cwa.Bramble"
assert cp.get("Application", "command") == "bramble-desktop"
assert cp.get("Application", "runtime") == f"org.gnome.Platform/{arch}/51"

shared = [s for s in cp.get("Context", "shared", fallback="").split(";") if s]
assert "ipc" in shared, f"Missing ipc in shared context: {shared}"
assert "network" in shared, f"Missing network permission in shared context: {shared}"

filesystems = [s for s in cp.get("Context", "filesystems", fallback="").split(";") if s]
for forbidden in ("home", "host", "host-os", "host-etc"):
    assert not any(fs == forbidden or fs.startswith(f"{forbidden}:") for fs in filesystems), (
        f"Unexpected broad filesystem permission {forbidden!r}: {filesystems}"
    )
assert "~/.ssh:create" in filesystems, (
    f"Missing SSH agent permission in filesystems: {filesystems}"
)
assert "~/.mozilla/native-messaging-hosts:create" in filesystems, (
    f"Missing Firefox native messaging hosts permission in filesystems: {filesystems}"
)
for expected_fs in (
    "xdg-config/google-chrome/NativeMessagingHosts:create",
    "xdg-config/chromium/NativeMessagingHosts:create",
    "xdg-config/trivalent/NativeMessagingHosts:create",
    "~/.var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts:create",
    "~/.var/app/com.google.Chrome/config/google-chrome/NativeMessagingHosts:create",
    "~/.var/app/io.gitlab.librewolf-community/.librewolf/native-messaging-hosts:create",
    "~/.var/app/org.mozilla.firefox/.mozilla/native-messaging-hosts:create",
):
    assert expected_fs in filesystems, f"Missing browser native messaging hosts permission {expected_fs!r}: {filesystems}"

assert cp.get("Session Bus Policy", "org.freedesktop.secrets", fallback="") == "talk", (
    "Missing Session Bus Policy org.freedesktop.secrets=talk in bundle metadata"
)
assert cp.get("System Bus Policy", "org.freedesktop.login1", fallback="") == "talk", (
    "Missing System Bus Policy org.freedesktop.login1=talk in bundle metadata"
)
assert cp.get("System Bus Policy", "net.reactivated.Fprint", fallback="") == "talk", (
    "Missing System Bus Policy net.reactivated.Fprint=talk in bundle metadata"
)

listing = Path(listing_path).read_text(encoding="utf-8")
paths = set()
for line in listing.splitlines():
    parts = line.split()
    if parts:
        paths.add(parts[-1])

required_files = [
    "/files/bin/bramble-desktop",
    "/files/bin/bramble-proxy",
    "/files/share/applications/io.github._0cwa.Bramble.desktop",
    "/files/share/metainfo/io.github._0cwa.Bramble.metainfo.xml",
    "/files/share/icons/hicolor/32x32/apps/io.github._0cwa.Bramble.png",
    "/files/share/icons/hicolor/64x64/apps/io.github._0cwa.Bramble.png",
    "/files/share/icons/hicolor/128x128/apps/io.github._0cwa.Bramble.png",
    "/files/share/icons/hicolor/256x256/apps/io.github._0cwa.Bramble.png",
    "/files/share/icons/hicolor/512x512/apps/io.github._0cwa.Bramble.png",
]
for req in required_files:
    assert req in paths, f"Missing required file in bundle: {req}"

assert any(re.match(r"^/files/lib/libayatana-appindicator3\.so", p) for p in paths), (
    "Missing /files/lib/libayatana-appindicator3.so* in bundle"
)
assert not any(p.startswith("/files/libexec/flatpak-build-tools") for p in paths), (
    "Build tools leaked into /files/libexec/flatpak-build-tools"
)
PY

        test "$(sha256sum -- "$bundle")" = "$bundle_digest"
        ;;
    *)
        echo "Usage: bash $0 source | installed /path/to/bramble.flatpak" >&2
        exit 2
        ;;
esac
