#!/usr/bin/env python3
"""Prepare offline Flatpak build inputs from the pinned Bramble release."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_RELEASE_FILE = REPO_ROOT / "bramble-release.json"
APP_ID = "io.github._0cwa.Bramble"
SDK_REF = "org.gnome.Sdk//51"
SDK_RUST_EXT_REF = "org.freedesktop.Sdk.Extension.rust-stable//26.08"
SDK_CARGO = "/usr/lib/sdk/rust-stable/bin/cargo"


def run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
	"""Execute a subprocess and fail with captured output on non-zero exit."""
	try:
		result = subprocess.run(args, cwd=cwd, env=env, check=True, text=True, capture_output=True)
	except FileNotFoundError as error:
		raise SystemExit(f"required command not found: {args[0]}") from error
	except subprocess.CalledProcessError as error:
		if error.stdout:
			sys.stderr.write(error.stdout)
		if error.stderr:
			sys.stderr.write(error.stderr)
		raise SystemExit(f"command failed ({error.returncode}): {' '.join(args)}") from error
	return result.stdout.strip()


def load_release_metadata(path: Path = DEFAULT_RELEASE_FILE) -> dict[str, str]:
	"""Load and validate the pinned upstream release metadata from JSON."""
	data = json.loads(path.read_text())
	required = (
		"upstream_repo",
		"version",
		"tag",
		"commit",
		"pnpm_version",
		"pnpm_sha256",
	)
	missing = [key for key in required if not isinstance(data.get(key), str) or not data[key]]
	if missing:
		raise SystemExit(f"release file {path} missing required keys: {', '.join(missing)}")
	if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", data["upstream_repo"]):
		raise SystemExit(f"invalid upstream_repo in {path}: {data['upstream_repo']!r}")
	if not re.fullmatch(r"[0-9a-f]{40}", data["commit"]):
		raise SystemExit(f"invalid commit SHA in {path}: {data['commit']!r}")
	if not re.fullmatch(r"[0-9a-f]{64}", data["pnpm_sha256"]):
		raise SystemExit(f"invalid pnpm_sha256 in {path}: {data['pnpm_sha256']!r}")
	if not re.fullmatch(r"\d+\.\d+\.\d+", data["pnpm_version"]):
		raise SystemExit("invalid pnpm version")
	if int(data["pnpm_version"].split(".")[0]) >= 11:
		for target in ("linux_x64", "linux_arm64"):
			key = f"pnpm_{target}_sha256"
			if not re.fullmatch(r"[0-9a-f]{64}", str(data.get(key) or "")):
				raise SystemExit(f"missing or invalid native pnpm digest: {key}")
	return data


def sha256_file(path: Path) -> str:
	"""Compute the lowercase hex SHA-256 digest of a file."""
	digest = hashlib.sha256()
	with path.open("rb") as handle:
		for chunk in iter(lambda: handle.read(65536), b""):
			digest.update(chunk)
	return digest.hexdigest()


def copy_store_file(source: str, destination: str) -> str:
	"""Hard-link pnpm's immutable content blobs; copy mutable indexes and metadata."""
	if "/files/" in source:
		try:
			os.link(source, destination)
			return destination
		except OSError:
			pass
	shutil.copy2(source, destination)
	return destination


def verify_sha256(path: Path, expected: str) -> None:
	"""Verify that a file matches its expected SHA-256 checksum."""
	actual = sha256_file(path)
	if actual != expected:
		raise SystemExit(f"SHA256 mismatch for {path}: expected {expected}, got {actual}")


def download_file(url: str, destination: Path) -> None:
	"""Download a URL atomically to destination."""
	destination.parent.mkdir(parents=True, exist_ok=True)
	fd, tmp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
	os.close(fd)
	tmp_path = Path(tmp_name)
	try:
		with urllib.request.urlopen(url, timeout=120) as response, tmp_path.open("wb") as out:
			shutil.copyfileobj(response, out)
		tmp_path.replace(destination)
	except BaseException:
		tmp_path.unlink(missing_ok=True)
		raise


def git_has_commit(repo: Path, commit: str) -> bool:
	"""Return True if a Git repository already has the given commit object."""
	probe = subprocess.run(
		["git", "-C", str(repo), "cat-file", "-e", f"{commit}^{{commit}}"],
		stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL,
	)
	return probe.returncode == 0


def resolve_git_repo(
	*,
	repo_arg: Path | None,
	upstream_repo: str,
	tag: str,
	commit: str,
	cache_dir: Path,
	offline: bool,
) -> Path:
	"""Return a local Git repository guaranteed to contain the pinned commit."""
	if repo_arg is not None:
		repo = repo_arg.resolve()
		if not repo.exists():
			raise SystemExit(f"local Git repository does not exist: {repo}")
		run(["git", "-C", str(repo), "rev-parse", "--git-dir"])
		if not git_has_commit(repo, commit):
			raise SystemExit(f"commit {commit} not found in local Git repo: {repo}")
		return repo

	bare_repo = cache_dir / "upstream.git"
	if bare_repo.exists() and git_has_commit(bare_repo, commit):
		return bare_repo

	if offline:
		raise SystemExit(
			f"--offline requires --repo or a cached commit {commit} in {bare_repo}"
		)

	bare_repo.parent.mkdir(parents=True, exist_ok=True)
	if not bare_repo.exists():
		run(["git", "init", "--bare", str(bare_repo)])

	remote_url = f"https://github.com/{upstream_repo}.git"
	fetch = subprocess.run(
		["git", "-C", str(bare_repo), "fetch", "--depth=1", remote_url, commit],
		text=True,
		capture_output=True,
	)
	if fetch.returncode != 0 or not git_has_commit(bare_repo, commit):
		run(
			[
				"git",
				"-C",
				str(bare_repo),
				"fetch",
				"--depth=1",
				remote_url,
				f"refs/tags/{tag}:refs/tags/{tag}",
			]
		)
	if not git_has_commit(bare_repo, commit):
		raise SystemExit(f"could not fetch pinned commit {commit} from {remote_url}")
	return bare_repo


def extract_git_archive(repo: Path, commit: str, destination: Path) -> None:
	"""Export the pinned commit via git archive into destination."""
	destination.mkdir(parents=True, exist_ok=True)
	archive = subprocess.Popen(
		["git", "-C", str(repo), "archive", "--format=tar", commit],
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
	)
	assert archive.stdout is not None
	extract = subprocess.Popen(
		["tar", "-xf", "-", "-C", str(destination)],
		stdin=archive.stdout,
		stdout=subprocess.DEVNULL,
		stderr=subprocess.PIPE,
	)
	archive.stdout.close()
	_, extract_error = extract.communicate()
	archive_error = archive.stderr.read() if archive.stderr else b""
	archive_status = archive.wait()
	if archive_status or extract.returncode:
		shutil.rmtree(destination, ignore_errors=True)
		if archive_error:
			sys.stderr.buffer.write(archive_error)
		if extract_error:
			sys.stderr.buffer.write(extract_error)
		raise SystemExit(f"could not extract commit {commit} from {repo}")


def verify_patched_source(source: Path, release: dict[str, str]) -> None:
	"""Verify version, app identifier, and packageManager after patching."""
	tauri_conf = source / "clients/desktop/src-tauri/tauri.conf.json"
	tauri_data = json.loads(tauri_conf.read_text())
	if tauri_data.get("version") != release["version"]:
		raise SystemExit(
			f"unexpected version in {tauri_conf}: expected {release['version']!r}, "
			f"got {tauri_data.get('version')!r}"
		)
	if tauri_data.get("identifier") != APP_ID:
		raise SystemExit(
			f"unexpected identifier in {tauri_conf}: expected {APP_ID!r}, "
			f"got {tauri_data.get('identifier')!r}"
		)

	pkg_json = source / "package.json"
	pkg_data = json.loads(pkg_json.read_text())
	expected_pm = f"pnpm@{release['pnpm_version']}"
	if pkg_data.get("packageManager") != expected_pm:
		raise SystemExit(
			f"unexpected packageManager in {pkg_json}: expected {expected_pm!r}, "
			f"got {pkg_data.get('packageManager')!r}"
		)


def resolve_pnpm_command(
	*,
	pnpm_version: str,
	pnpm_sha256: str,
	cache_dir: Path,
	native_pins: dict[str, str] | None = None,
	pnpm_tarball: Path | None,
	offline: bool,
) -> list[str]:
	"""Return a command prefix executing the exact pinned pnpm version."""
	native = int(pnpm_version.split(".")[0]) >= 11
	system_pnpm = None if native else shutil.which("pnpm")
	if system_pnpm is not None:
		probe = subprocess.run(
			[system_pnpm, "--version"],
			text=True,
			capture_output=True,
		)
		if probe.returncode == 0 and probe.stdout.strip() == pnpm_version:
			return [system_pnpm]

	if shutil.which("node") is None:
		raise SystemExit(
			f"node is required to run pinned pnpm {pnpm_version} when system pnpm is absent or mismatched"
		)

	extract_dir = cache_dir / f"pnpm-{pnpm_version}"
	entrypoint = extract_dir / ("package/bin/pnpm.mjs" if native else "package/bin/pnpm.cjs")
	if native or not entrypoint.is_file():
		if pnpm_tarball is not None:
			tarball = pnpm_tarball.resolve()
			if not tarball.is_file():
				raise SystemExit(f"provided pnpm tarball does not exist: {tarball}")
			verify_sha256(tarball, pnpm_sha256)
		else:
			tarball = cache_dir / f"pnpm-{pnpm_version}.tgz"
			if not tarball.is_file():
				if offline:
					raise SystemExit(
						f"pnpm {pnpm_version} not found and --offline prevented download; "
						f"pass --pnpm-tarball"
					)
				url = f"https://registry.npmjs.org/pnpm/-/pnpm-{pnpm_version}.tgz"
				download_file(url, tarball)
			try:
				verify_sha256(tarball, pnpm_sha256)
			except SystemExit:
				tarball.unlink(missing_ok=True)
				raise

		extract_dir.parent.mkdir(parents=True, exist_ok=True)
		tmp_dir = Path(tempfile.mkdtemp(prefix=f".pnpm-{pnpm_version}-", dir=extract_dir.parent))
		try:
			with tarfile.open(tarball, "r:gz") as archive:
				archive.extractall(tmp_dir, filter="data")
			if extract_dir.exists():
				shutil.rmtree(extract_dir)
			tmp_dir.replace(extract_dir)
		except BaseException:
			shutil.rmtree(tmp_dir, ignore_errors=True)
			raise

	if not entrypoint.is_file():
		raise SystemExit(f"pinned pnpm entrypoint missing after extraction: {entrypoint}")
	if not native:
		return ["node", str(entrypoint)]

	# pnpm 11+ ships a JS bootstrapping wrapper which can download an executable.
	# Use the exact pinned native archive instead; never run that downloading wrapper.
	target = {"x86_64": "linux-x64", "aarch64": "linux-arm64"}.get(platform.machine())
	if platform.system() != "Linux" or target is None:
		raise SystemExit("native pnpm preparation requires Linux x86_64 or aarch64")
	key = "pnpm_" + target.replace("-", "_") + "_sha256"
	digest = (native_pins or {}).get(key, "")
	if not re.fullmatch(r"[0-9a-f]{64}", digest):
		raise SystemExit(f"missing or invalid native pnpm digest: {key}")
	archive_path = cache_dir / f"pnpm-exe.{target}-{pnpm_version}.tgz"
	if not archive_path.is_file():
		if offline:
			raise SystemExit(f"offline native pnpm archive missing: {archive_path.name}")
		download_file(
			f"https://registry.npmjs.org/@pnpm/exe.{target}/-/exe.{target}-{pnpm_version}.tgz",
			archive_path,
		)
	verify_sha256(archive_path, digest)
	binary = extract_dir / "package/pnpm-native"
	fd, temporary = tempfile.mkstemp(prefix=".pnpm-native.", dir=binary.parent)
	try:
		with os.fdopen(fd, "wb") as out, tarfile.open(archive_path, "r:gz") as archive:
			member = archive.getmember("package/pnpm")
			if not member.isfile():
				raise SystemExit("native pnpm archive has no regular package/pnpm")
			with archive.extractfile(member) as executable:
				shutil.copyfileobj(executable, out)
		os.chmod(temporary, 0o755)
		os.replace(temporary, binary)
	finally:
		Path(temporary).unlink(missing_ok=True)
	if run([str(binary), "--version"]) != pnpm_version:
		raise SystemExit("native pnpm version mismatch")
	return [str(binary)]


def detect_sdk_installation() -> list[str]:
	"""Return ['--user'] or ['--system'] for the installed GNOME SDK + rust-stable extension."""
	for flags in (["--user"], ["--system"], []):
		if all(
			subprocess.run(
				["flatpak", "info", *flags, ref],
				stdout=subprocess.DEVNULL,
				stderr=subprocess.DEVNULL,
			).returncode
			== 0
			for ref in (SDK_REF, SDK_RUST_EXT_REF)
		):
			return flags
	raise SystemExit(
		f"cargo not on PATH and Flatpak SDK {SDK_REF} + {SDK_RUST_EXT_REF} are not installed together"
	)


def run_cargo_vendor(
	*,
	source: Path,
	vendor: Path,
	staging: Path,
	cache_dir: Path,
	cargo_home: Path | None,
	offline: bool,
) -> None:
	"""Vendor Rust crates using host cargo or the GNOME Flatpak SDK rust-stable extension."""
	vendor_args = [
		"vendor",
		"--locked",
		*(["--offline"] if offline else []),
		"--manifest-path",
		str(source / "clients/desktop/src-tauri/Cargo.toml"),
		str(vendor),
	]

	if shutil.which("cargo") is not None:
		cargo_env = os.environ.copy()
		if cargo_home is not None:
			if offline and not cargo_home.is_dir():
				raise SystemExit(f"Cargo cache does not exist: {cargo_home}")
			cargo_home.mkdir(parents=True, exist_ok=True)
			cargo_env["CARGO_HOME"] = str(cargo_home)
		elif offline:
			default_home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")).resolve()
			if not default_home.is_dir():
				raise SystemExit(f"Cargo cache does not exist: {default_home}")
		if offline:
			cargo_env["CARGO_NET_OFFLINE"] = "true"
		run(["cargo", *vendor_args], cwd=source, env=cargo_env)
		return

	if shutil.which("flatpak") is None:
		raise SystemExit("required command not found: cargo (and flatpak is unavailable)")

	install_flags = detect_sdk_installation()
	effective_cargo_home = cargo_home or (cache_dir / "cargo-home")
	if offline and not effective_cargo_home.is_dir():
		raise SystemExit(f"Cargo cache does not exist: {effective_cargo_home}")
	effective_cargo_home.mkdir(parents=True, exist_ok=True)
	# Pre-create vendor dir outside bwrap: inside containers running as root over a
	# runner-owned bind mount, flatpak run drops CAP_DAC_OVERRIDE so cargo cannot
	# mkdir directly under staging.
	vendor.mkdir(parents=True, exist_ok=True)

	fs_paths = {str(staging), str(source.parent), str(vendor), str(effective_cargo_home)}
	flatpak_args = [
		"flatpak",
		"run",
		*install_flags,
		*([] if offline else ["--share=network"]),
		*[f"--filesystem={path}" for path in sorted(fs_paths)],
		f"--env=CARGO_HOME={effective_cargo_home}",
		"--env=RUSTC=/usr/lib/sdk/rust-stable/bin/rustc",
		*(["--env=CARGO_NET_OFFLINE=true"] if offline else []),
		f"--command={SDK_CARGO}",
		SDK_REF,
		*vendor_args,
	]
	run(flatpak_args, cwd=source)


def write_cargo_config(source: Path) -> None:
	"""Write Cargo offline vendor configuration inside the prepared source tree."""
	config = source / ".cargo/config.toml"
	config.parent.mkdir(parents=True, exist_ok=True)
	config.write_text(
		'[source.crates-io]\nreplace-with = "vendored-sources"\n\n'
		'[source.vendored-sources]\ndirectory = "../cargo-vendor"\n\n'
		"[net]\noffline = true\n"
	)


def prepare(
	*,
	staging: Path,
	release_file: Path = DEFAULT_RELEASE_FILE,
	repo_arg: Path | None = None,
	cache_dir: Path | None = None,
	cargo_home: Path | None = None,
	pnpm_store_seed: Path | None = None,
	pnpm_tarball: Path | None = None,
	offline: bool = False,
) -> dict[str, str]:
	"""Stage source, vendored Cargo crates, and pnpm store for offline Flatpak build."""
	release = load_release_metadata(release_file)
	staging = staging.resolve()
	staging.mkdir(parents=True, exist_ok=True)
	effective_cache = (cache_dir or (staging / ".prepare-cache")).resolve()

	for output in ("source", "cargo-vendor", "pnpm-store", "PREPARED_FROM"):
		path = staging / output
		if path.exists() or path.is_symlink():
			raise SystemExit(f"refusing to replace existing generated input: {path}")

	if pnpm_store_seed is not None:
		pnpm_seed = pnpm_store_seed.resolve()
		if not pnpm_seed.is_dir():
			raise SystemExit(f"pnpm store seed does not exist: {pnpm_seed}")
	else:
		pnpm_seed = None

	resolved_cargo_home = cargo_home.resolve() if cargo_home is not None else None
	repo = resolve_git_repo(
		repo_arg=repo_arg,
		upstream_repo=release["upstream_repo"],
		tag=release["tag"],
		commit=release["commit"],
		cache_dir=effective_cache,
		offline=offline,
	)

	source = staging / "source"
	vendor = staging / "cargo-vendor"
	store = staging / "pnpm-store"
	marker = staging / "PREPARED_FROM"
	try:
		extract_git_archive(repo, release["commit"], source)
		patcher = REPO_ROOT / "patches/apply.py"
		run([sys.executable, str(patcher), str(source)])
		verify_patched_source(source, release)

		run_cargo_vendor(
			source=source,
			vendor=vendor,
			staging=staging,
			cache_dir=effective_cache,
			cargo_home=resolved_cargo_home,
			offline=offline,
		)
		write_cargo_config(source)

		pnpm_cmd = resolve_pnpm_command(
			pnpm_version=release["pnpm_version"],
			pnpm_sha256=release["pnpm_sha256"],
			native_pins=release,
			cache_dir=effective_cache,
			pnpm_tarball=pnpm_tarball,
			offline=offline,
		)
		if pnpm_seed is not None:
			shutil.copytree(pnpm_seed, store, symlinks=True, copy_function=copy_store_file)
		else:
			store.mkdir(parents=True, exist_ok=True)

		fetch_args = [
			*pnpm_cmd,
			"fetch",
			"--frozen-lockfile",
			*(["--offline"] if offline else []),
			"--store-dir",
			str(store),
		]
		# Native pnpm uses runtime-directory operation locks. Keep them private,
		# writable and separate from any host-session lock during preparation.
		with tempfile.TemporaryDirectory(prefix="bramble-pnpm-runtime-") as runtime_dir:
			run(fetch_args, cwd=source, env={**os.environ, "XDG_RUNTIME_DIR": runtime_dir})

		# The SDK installs from the store at a different path inside Flatpak.
		modules = source / "node_modules"
		if modules.is_dir():
			shutil.rmtree(modules)

		with marker.open("x") as prepared:
			prepared.write(
				f"bramble {release['commit']}\n"
				f"version {release['version']}\n"
				f"tag {release['tag']}\n"
				f"pnpm {release['pnpm_version']}\n"
			)
	except BaseException:
		for generated in (marker, store, vendor, source):
			if generated.is_dir():
				shutil.rmtree(generated, ignore_errors=True)
			elif generated.exists():
				generated.unlink()
		raise

	return release


def build_parser() -> argparse.ArgumentParser:
	"""Build CLI argument parser for prepare.py."""
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument(
		"--staging",
		type=Path,
		default=REPO_ROOT,
		help="staging directory for generated source/, cargo-vendor/, pnpm-store/ (defaults to repo root)",
	)
	parser.add_argument(
		"--release-file",
		type=Path,
		default=DEFAULT_RELEASE_FILE,
		help="path to bramble-release.json",
	)
	parser.add_argument(
		"--repo",
		type=Path,
		help="local Bramble Git checkout containing the pinned commit",
	)
	parser.add_argument(
		"--cache-dir",
		type=Path,
		help="reusable cache directory for bare upstream repo and pnpm tarball (defaults to <staging>/.prepare-cache)",
	)
	parser.add_argument(
		"--cargo-home",
		type=Path,
		help="Cargo cache directory (defaults to CARGO_HOME or ~/.cargo)",
	)
	parser.add_argument(
		"--pnpm-store-seed",
		type=Path,
		help="existing pnpm store directory to seed before fetching",
	)
	parser.add_argument(
		"--pnpm-tarball",
		type=Path,
		help="pre-downloaded pnpm-<version>.tgz tarball to use instead of downloading",
	)
	parser.add_argument(
		"--offline",
		action="store_true",
		help="disable all network downloads and require local repo/caches",
	)
	return parser


def main(argv: list[str] | None = None) -> None:
	args = build_parser().parse_args(argv)
	release = prepare(
		staging=args.staging,
		release_file=args.release_file,
		repo_arg=args.repo,
		cache_dir=args.cache_dir,
		cargo_home=args.cargo_home,
		pnpm_store_seed=args.pnpm_store_seed,
		pnpm_tarball=args.pnpm_tarball,
		offline=args.offline,
	)
	print(
		f"Prepared {release['tag']} ({release['commit']}) with offline Cargo and pnpm inputs in {args.staging.resolve()}"
	)


if __name__ == "__main__":
	main()
