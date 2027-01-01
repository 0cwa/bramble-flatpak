#!/usr/bin/env python3
"""Check upstream Bramble desktop releases and update pinned Flatpak inputs."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


DESKTOP_TAG_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)-desktop$")
PNPM_VERSION_RE = re.compile(r"^pnpm@(\d+\.\d+\.\d+)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
PNPM_SOURCE_RE = re.compile(
    r"(?P<prefix>url:\s*https://registry\.npmjs\.org/pnpm/-/pnpm-)"
    r"(?P<ver>\d+\.\d+\.\d+)"
    r"(?P<mid>\.tgz[ \t]*\n[ \t]*sha256:[ \t]*)"
    r"(?P<sha>[0-9a-f]{64})"
)

PNPM_NATIVE_TARGETS = ("linux-x64", "linux-arm64")


def native_pin_key(target: str) -> str:
    return "pnpm_" + target.replace("-", "_") + "_sha256"


def native_archive_url(target: str, version: str) -> str:
    return f"https://registry.npmjs.org/@pnpm/exe.{target}/-/exe.{target}-{version}.tgz"


def update_manifest_native_pnpm(manifest_text: str, version: str, pins: dict[str, str]) -> str:
    """Update exactly one architecture-specific native pnpm source per target."""
    for target in PNPM_NATIVE_TARGETS:
        digest = pins[native_pin_key(target)]
        if not SHA256_RE.fullmatch(digest):
            raise ValueError(f"Invalid pnpm {target} digest")
        prefix = native_archive_url(target, "")
        prefix = prefix.removesuffix(".tgz")
        pattern = re.compile(
            r"(?P<prefix>url:[ \t]*" + re.escape(prefix) + r")"
            r"\d+\.\d+\.\d+"
            r"(?P<mid>\.tgz[ \t]*\n[ \t]*sha256:[ \t]*)"
            r"[0-9a-f]{64}"
        )
        matches = list(pattern.finditer(manifest_text))
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one pnpm {target} source, found {len(matches)}")
        m = matches[0]
        replacement = f"{m.group('prefix')}{version}{m.group('mid')}{digest}"
        manifest_text = manifest_text[:m.start()] + replacement + manifest_text[m.end():]
    return manifest_text


def parse_desktop_version(tag_name: str) -> tuple[int, int, int] | None:
    """Return (major, minor, patch) for `<semver>-desktop` tags, else None."""
    match = DESKTOP_TAG_RE.fullmatch(tag_name.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def select_latest_desktop_release(releases: list[dict]) -> dict:
    """Return the highest-semver non-draft, non-prerelease desktop release."""
    best_release: dict | None = None
    best_version: tuple[int, int, int] | None = None
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        tag_name = str(release.get("tag_name") or "")
        version = parse_desktop_version(tag_name)
        if version is None:
            continue
        if best_version is None or version > best_version:
            best_version = version
            best_release = release
    if best_release is None:
        raise ValueError("No stable *-desktop releases found in upstream release feed")
    return best_release


def parse_pnpm_version(package_json_text: str) -> str:
    """Extract the pinned pnpm semver from `packageManager` in package.json."""
    data = json.loads(package_json_text)
    package_manager = str(data.get("packageManager") or "")
    match = PNPM_VERSION_RE.fullmatch(package_manager)
    if not match:
        raise ValueError(f"Expected packageManager='pnpm@X.Y.Z', got {package_manager!r}")
    return match.group(1)


def update_manifest_pnpm(manifest_text: str, pnpm_version: str, pnpm_sha256: str) -> str:
    """Update the single pinned pnpm archive URL and sha256 in the Flatpak manifest."""
    if not SHA256_RE.fullmatch(pnpm_sha256):
        raise ValueError(f"Invalid pnpm sha256 digest: {pnpm_sha256!r}")
    matches = list(PNPM_SOURCE_RE.finditer(manifest_text))
    if len(matches) != 1:
        raise ValueError(f"Expected exactly 1 pinned pnpm registry archive in manifest, found {len(matches)}")
    match = matches[0]
    replacement = f"{match.group('prefix')}{pnpm_version}{match.group('mid')}{pnpm_sha256}"
    return manifest_text[: match.start()] + replacement + manifest_text[match.end() :]


def update_metainfo_xml(xml_text: str, version: str, release_date: str) -> str:
    """Prepend `<release version=... date=.../>` under `<releases>` if missing."""
    root = ET.fromstring(xml_text)
    releases_elem = root.find("releases")
    if releases_elem is not None:
        for existing in releases_elem.findall("release"):
            if existing.get("version") == version:
                return xml_text

    self_closing = re.search(r"^(?P<indent>[ \t]*)<releases\s*/>\s*$", xml_text, re.MULTILINE)
    if self_closing:
        indent = self_closing.group("indent")
        child_indent = indent + "  "
        replacement = f'{indent}<releases>\n{child_indent}<release version="{version}" date="{release_date}"/>\n{indent}</releases>'
        updated = xml_text[: self_closing.start()] + replacement + xml_text[self_closing.end() :]
        ET.fromstring(updated)
        return updated

    opening = re.search(r"^(?P<indent>[ \t]*)<releases>(?P<tail>[ \t]*\n)", xml_text, re.MULTILINE)
    if opening:
        indent = opening.group("indent")
        existing_child = re.search(
            r"^(?P<cindent>[ \t]*)<release\b",
            xml_text[opening.end() :],
            re.MULTILINE,
        )
        child_indent = existing_child.group("cindent") if existing_child else indent + "  "
        entry = f'{child_indent}<release version="{version}" date="{release_date}"/>\n'
        updated = xml_text[: opening.end()] + entry + xml_text[opening.end() :]
        ET.fromstring(updated)
        return updated

    closing_component = re.search(r"^(?P<indent>[ \t]*)</component>", xml_text, re.MULTILINE)
    if not closing_component:
        raise ValueError("Metainfo XML missing </component> closing tag")
    indent = closing_component.group("indent") + "  "
    child_indent = indent + "  "
    block = (
        f"{indent}<releases>\n"
        f'{child_indent}<release version="{version}" date="{release_date}"/>\n'
        f"{indent}</releases>\n"
    )
    updated = xml_text[: closing_component.start()] + block + xml_text[closing_component.start() :]
    ET.fromstring(updated)
    return updated


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "bramble-flatpak-updater",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def http_get_bytes(url: str, headers: dict[str, str] | None = None) -> bytes:
    """Perform an HTTPS GET request and return raw response bytes."""
    request = urllib.request.Request(url, headers=headers or {"User-Agent": "bramble-flatpak-updater"})
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status >= 400:
            raise RuntimeError(f"HTTP {response.status} for {url}")
        return response.read()


def http_get_json(url: str) -> dict | list:
    """Fetch and decode JSON from the GitHub API, falling back to gh on unauthenticated rate limits."""
    try:
        payload = http_get_bytes(url, headers=_github_headers())
    except urllib.error.HTTPError as error:
        has_env_token = bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
        if (
            not has_env_token
            and error.code in (403, 429)
            and url.startswith("https://api.github.com/")
            and shutil.which("gh") is not None
        ):
            endpoint = url.removeprefix("https://api.github.com/")
            try:
                result = subprocess.run(
                    ["gh", "api", endpoint],
                    check=True,
                    capture_output=True,
                    text=True,
                )
            except subprocess.CalledProcessError:
                raise error
            return json.loads(result.stdout)
        raise
    return json.loads(payload.decode("utf-8"))


def resolve_tag_commit(upstream_repo: str, tag: str, fetch_json=http_get_json) -> str:
    """Resolve an upstream Git tag (lightweight or annotated) to its 40-char commit SHA."""
    encoded_tag = urllib.parse.quote(tag, safe="")
    ref = fetch_json(f"https://api.github.com/repos/{upstream_repo}/git/ref/tags/{encoded_tag}")
    obj = ref["object"]
    while obj.get("type") == "tag":
        tag_sha = obj["sha"]
        tag_obj = fetch_json(f"https://api.github.com/repos/{upstream_repo}/git/tags/{tag_sha}")
        obj = tag_obj["object"]
    if obj.get("type") != "commit":
        raise ValueError(f"Tag {tag} resolved to unexpected object type {obj.get('type')!r}")
    commit = str(obj.get("sha") or "")
    if not COMMIT_RE.fullmatch(commit):
        raise ValueError(f"Invalid commit SHA for {tag}: {commit!r}")
    return commit


def fetch_package_json(upstream_repo: str, commit: str, fetch_json=http_get_json) -> str:
    """Fetch `package.json` at the exact pinned upstream commit."""
    data = fetch_json(f"https://api.github.com/repos/{upstream_repo}/contents/package.json?ref={commit}")
    if data.get("encoding") == "base64":
        return base64.b64decode(data["content"]).decode("utf-8")
    return str(data["content"])


def fetch_pnpm_sha256(pnpm_version: str, fetch_bytes=http_get_bytes) -> str:
    """Download the pnpm npm tarball and return its lowercase SHA-256 hex digest."""
    url = f"https://registry.npmjs.org/pnpm/-/pnpm-{pnpm_version}.tgz"
    return hashlib.sha256(fetch_bytes(url)).hexdigest()


def run_update(
    root: Path,
    *,
    check_only: bool = False,
    fetch_json=http_get_json,
    fetch_bytes=http_get_bytes,
) -> dict[str, str]:
    """Check upstream releases and update local pins, metainfo, and manifest."""
    pin_path = root / "bramble-release.json"
    metainfo_path = root / "io.github._0cwa.Bramble.metainfo.xml"
    manifest_path = root / "io.github._0cwa.Bramble.yml"

    pin_text = pin_path.read_text(encoding="utf-8")
    pin_data = json.loads(pin_text)
    upstream_repo = str(pin_data.get("upstream_repo") or "bramble-sh/bramble")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", upstream_repo):
        raise ValueError(f"Invalid upstream_repo in {pin_path}: {upstream_repo!r}")

    releases = fetch_json(f"https://api.github.com/repos/{upstream_repo}/releases?per_page=100")
    if not isinstance(releases, list):
        raise ValueError("Unexpected GitHub releases payload")
    latest = select_latest_desktop_release(releases)
    upstream_tag = str(latest["tag_name"])
    version_tuple = parse_desktop_version(upstream_tag)
    assert version_tuple is not None
    version = ".".join(str(part) for part in version_tuple)

    timestamp = str(latest.get("published_at") or latest.get("created_at") or "")
    if not re.match(r"^\d{4}-\d{2}-\d{2}", timestamp):
        raise ValueError(f"Release {upstream_tag} missing valid published_at timestamp: {timestamp!r}")
    release_date = timestamp[:10]

    commit = resolve_tag_commit(upstream_repo, upstream_tag, fetch_json=fetch_json)
    package_json_text = fetch_package_json(upstream_repo, commit, fetch_json=fetch_json)
    pnpm_version = parse_pnpm_version(package_json_text)

    if pnpm_version != pin_data.get("pnpm_version") or not SHA256_RE.fullmatch(str(pin_data.get("pnpm_sha256") or "")):
        pnpm_sha256 = fetch_pnpm_sha256(pnpm_version, fetch_bytes=fetch_bytes)
    else:
        pnpm_sha256 = str(pin_data["pnpm_sha256"])

    new_pin = {
        "upstream_repo": upstream_repo,
        "version": version,
        "tag": upstream_tag,
        "commit": commit,
        "release_date": release_date,
        "pnpm_version": pnpm_version,
        "pnpm_sha256": pnpm_sha256,
    }
    if int(pnpm_version.split(".")[0]) >= 11:
        for target in PNPM_NATIVE_TARGETS:
            key = native_pin_key(target)
            old = str(pin_data.get(key) or "")
            new_pin[key] = (
                old if pnpm_version == pin_data.get("pnpm_version") and SHA256_RE.fullmatch(old)
                else hashlib.sha256(fetch_bytes(native_archive_url(target, pnpm_version))).hexdigest()
            )
    new_pin_text = json.dumps(new_pin, indent=2) + "\n"

    metainfo_text = metainfo_path.read_text(encoding="utf-8")
    new_metainfo_text = update_metainfo_xml(metainfo_text, version, release_date)

    manifest_text = manifest_path.read_text(encoding="utf-8")
    new_manifest_text = update_manifest_pnpm(manifest_text, pnpm_version, pnpm_sha256)

    if int(pnpm_version.split(".")[0]) >= 11:
        new_manifest_text = update_manifest_native_pnpm(new_manifest_text, pnpm_version, new_pin)

    updates = (
        (pin_path, pin_text, new_pin_text),
        (metainfo_path, metainfo_text, new_metainfo_text),
        (manifest_path, manifest_text, new_manifest_text),
    )
    changed = any(old != new for _, old, new in updates)

    if not check_only:
        for path, old, new in updates:
            if old != new:
                path.write_text(new, encoding="utf-8")

    return {
        "version": version,
        "tag": f"bramble-v{version}",
        "upstream_tag": upstream_tag,
        "commit": commit,
        "changed": "true" if changed else "false",
        "release_date": release_date,
    }


def write_github_outputs(outputs: dict[str, str], output_path: Path | None) -> None:
    """Append key=value outputs for GitHub Actions if configured."""
    if output_path is None:
        return
    with output_path.open("a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Repository root directory")
    parser.add_argument("--check", action="store_true", help="Inspect upstream without modifying local files")
    parser.add_argument("--github-output", type=Path, help="Path to GitHub Actions output file")
    args = parser.parse_args()

    outputs = run_update(args.root.resolve(), check_only=args.check)
    output_env = os.environ.get("GITHUB_OUTPUT")
    output_path = args.github_output or (Path(output_env) if output_env else None)
    write_github_outputs(outputs, output_path)
    print(
        f"Bramble {outputs['version']} ({outputs['upstream_tag']} @ {outputs['commit'][:12]}): "
        f"changed={outputs['changed']}"
    )


if __name__ == "__main__":
    main()
