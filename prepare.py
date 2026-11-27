#!/usr/bin/env python3
"""Prepare the offline Flatpak inputs from a local Bramble Git object and caches."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


SOURCE_COMMIT = "9ca9e1c4e131680cf8be1487f20bac3caf77da72"
PNPM_VERSION = "10.33.0"


def run(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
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


def verify_archives(staging: Path) -> None:
	manifest = (staging / "io.github._0cwa.BrambleDev.yml").read_text()
	pinned = re.findall(r"path:\s*(tarballs/[^\s]+)\s*\n\s*sha256:\s*([0-9a-f]{64})", manifest)
	if not pinned:
		raise SystemExit("manifest has no pinned local archive sources")
	for relative, expected in pinned:
		path = staging / relative
		if not path.is_file():
			raise SystemExit(f"missing pinned archive: {path}")
		digest = hashlib.sha256(path.read_bytes()).hexdigest()
		if digest != expected:
			raise SystemExit(f"SHA256 mismatch for {path}: expected {expected}, got {digest}")


def extract_git_archive(repo: Path, destination: Path) -> None:
	destination.mkdir()
	archive = subprocess.Popen(
		["git", "-C", str(repo), "archive", "--format=tar", SOURCE_COMMIT],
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
		shutil.rmtree(destination)
		if archive_error:
			sys.stderr.buffer.write(archive_error)
		if extract_error:
			sys.stderr.buffer.write(extract_error)
		raise SystemExit("could not extract the pinned source from local Git objects")


def main() -> None:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--repo", required=True, type=Path, help="local Bramble Git checkout containing the pinned commit")
	parser.add_argument("--staging", required=True, type=Path, help="staging directory containing the manifest and pinned tarballs")
	parser.add_argument("--cargo-home", type=Path, help="Cargo cache directory (defaults to CARGO_HOME or ~/.cargo)")
	parser.add_argument("--pnpm-store-seed", required=True, type=Path, help="base directory passed to pnpm --store-dir when filling the cache")
	args = parser.parse_args()
	repo = args.repo.resolve()
	staging = args.staging.resolve()
	if not (repo / ".git").exists():
		raise SystemExit(f"not a local Git checkout: {repo}")
	run(["git", "-C", str(repo), "cat-file", "-e", f"{SOURCE_COMMIT}^{{commit}}"])
	for output in ("source", "cargo-vendor", "pnpm-store", "PREPARED_FROM"):
		path = staging / output
		if path.exists() or path.is_symlink():
			raise SystemExit(f"refusing to replace existing generated input: {path}")
	verify_archives(staging)

	cargo_home = (args.cargo_home or Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo"))).resolve()
	if not cargo_home.is_dir():
		raise SystemExit(f"Cargo cache does not exist: {cargo_home}")
	pnpm_seed = args.pnpm_store_seed.resolve()
	if not pnpm_seed.is_dir():
		raise SystemExit(f"pnpm store seed does not exist: {pnpm_seed}")

	source = staging / "source"
	vendor = staging / "cargo-vendor"
	store = staging / "pnpm-store"
	marker = staging / "PREPARED_FROM"
	try:
		extract_git_archive(repo, source)
		pnpm_version = run(["pnpm", "--version"], cwd=source)
		if pnpm_version != PNPM_VERSION:
			raise SystemExit(f"pnpm {PNPM_VERSION} is required to seed the offline store; found {pnpm_version}")
		patcher = Path(__file__).resolve().parent / "patches/apply.py"
		run([sys.executable, str(patcher), str(source)])

		flatpak_data = source / "packaging/flatpak"
		flatpak_data.mkdir(parents=True, exist_ok=True)
		for name in ("io.github._0cwa.BrambleDev.desktop", "io.github._0cwa.BrambleDev.metainfo.xml"):
			shutil.copy2(Path(__file__).resolve().parent / name, flatpak_data / name)

		cargo_env = os.environ.copy()
		cargo_env["CARGO_HOME"] = str(cargo_home)
		cargo_env["CARGO_NET_OFFLINE"] = "true"
		run(
			[
				"cargo",
				"vendor",
				"--locked",
				"--offline",
				"--manifest-path",
				"clients/desktop/src-tauri/Cargo.toml",
				str(vendor),
			],
			cwd=source,
			env=cargo_env,
		)
		config = source / ".cargo/config.toml"
		config.parent.mkdir(parents=True, exist_ok=True)
		config.write_text(
			'[source.crates-io]\nreplace-with = "vendored-sources"\n\n'
			'[source.vendored-sources]\ndirectory = "../cargo-vendor"\n\n'
			'[net]\noffline = true\n'
		)

		shutil.copytree(pnpm_seed, store, symlinks=True, copy_function=copy_store_file)
		run(["pnpm", "fetch", "--offline", "--store-dir", str(store)], cwd=source)
		# The SDK installs from the store at a different path inside Flatpak.
		modules = source / "node_modules"
		if modules.is_dir():
			shutil.rmtree(modules)
		with marker.open("x") as prepared:
			prepared.write(f"bramble {SOURCE_COMMIT}\npnpm {PNPM_VERSION}\n")
	except BaseException:
		for generated in (marker, store, vendor, source):
			if generated.is_dir():
				shutil.rmtree(generated, ignore_errors=True)
			elif generated.exists():
				generated.unlink()
		raise
	print(f"Prepared {SOURCE_COMMIT} with offline Cargo and pnpm inputs in {staging}")


if __name__ == "__main__":
	main()
