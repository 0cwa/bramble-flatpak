#!/usr/bin/env python3
"""Apply the small downstream build adaptations to the pinned Bramble source."""

from __future__ import annotations

from pathlib import Path
import re
import sys

APP_ID = "io.github._0cwa.Bramble"

OPTIONAL_CARGO_DEPS = (
	"tauri-plugin-updater",
	"sigsum",
	"tauri-plugin-process",
	"tauri-plugin-autostart",
)


def replace_once(path: Path, before: str, after: str) -> None:
	"""Replace an exact single occurrence in a file, failing fast on drift."""
	text = path.read_text()
	count = text.count(before)
	if count != 1:
		raise SystemExit(f"expected one source match in {path}, found {count}: {before!r}")
	path.write_text(text.replace(before, after, 1))


def replace_regex_once(path: Path, pattern: str, replacement: str, *, flags: int = 0) -> None:
	"""Replace an exact single regex match in a file, failing fast on drift."""
	text = path.read_text()
	matches = list(re.finditer(pattern, text, flags))
	if len(matches) != 1:
		raise SystemExit(
			f"expected one regex match in {path}, found {len(matches)}: {pattern!r}"
		)
	updated = re.sub(pattern, replacement, text, count=1, flags=flags)
	path.write_text(updated)


def make_cargo_dep_optional(path: Path, dep_name: str) -> None:
	"""Mark a Cargo dependency version string optional while keeping its upstream version."""
	pattern = rf'^({re.escape(dep_name)}\s*=\s*)"([^"]+)"(\s*(?:#.*)?)$'
	replace_regex_once(
		path,
		pattern,
		r'\1{ version = "\2", optional = true }\3',
		flags=re.MULTILINE,
	)


def apply(root: Path, *, app_id: str = APP_ID) -> None:
	"""Apply Flatpak build adaptations to an extracted Bramble source tree."""
	root = root.resolve()
	cargo = root / "clients/desktop/src-tauri/Cargo.toml"
	lib = root / "clients/desktop/src-tauri/src/lib.rs"
	tauri = root / "clients/desktop/src-tauri/tauri.conf.json"
	capabilities = root / "clients/desktop/src-tauri/capabilities/default.json"

	replace_once(
		cargo,
		'[features]\ndefault = ["proxy-bin"]\n',
		'[features]\n'
		'default = ["proxy-bin", "autostart", "self-updater"]\n'
		'autostart = ["dep:tauri-plugin-autostart"]\n'
		'flatpak = ["tauri/custom-protocol"]\n'
		'self-updater = ["dep:sigsum", "dep:tauri-plugin-process", "dep:tauri-plugin-updater"]\n',
	)
	for dep_name in OPTIONAL_CARGO_DEPS:
		make_cargo_dep_optional(cargo, dep_name)

	replace_once(
		tauri,
		'"identifier": "app.bramble.desktop"',
		f'"identifier": "{app_id}"',
	)
	replace_once(
		lib,
		"mod autostart;",
		'#[cfg(not(feature = "flatpak"))]\n'
		"mod autostart;\n"
		'#[cfg(feature = "flatpak")]\n'
		"mod autostart {\n"
		'\tpub const HIDDEN_FLAG: &str = "--hidden";\n\n'
		"\tpub fn launched_hidden() -> bool {\n"
		"\t\tfalse\n"
		"\t}\n\n"
		"\t#[tauri::command]\n"
		"\tpub fn autostart_is_enabled() -> Result<bool, String> {\n"
		"\t\tOk(false)\n"
		"\t}\n\n"
		"\t#[tauri::command]\n"
		"\tpub fn autostart_set_enabled(_on: bool) -> Result<(), String> {\n"
		'\t\tErr("Autostart is managed by the desktop environment for Flatpak apps".into())\n'
		"\t}\n"
		"}",
	)
	replace_once(
		lib,
		"#[cfg(desktop)]\nmod update_log;\n#[cfg(desktop)]\nmod updates;",
		'#[cfg(all(desktop, not(feature = "flatpak")))]\n'
		"mod update_log;\n"
		'#[cfg(all(desktop, not(feature = "flatpak")))]\n'
		"mod updates;",
	)
	replace_once(
		lib,
		'    !cfg!(target_os = "linux") || std::env::var_os("APPIMAGE").is_some()',
		'    !cfg!(feature = "flatpak") && (!cfg!(target_os = "linux") || std::env::var_os("APPIMAGE").is_some())',
	)
	replace_once(
		lib,
		'#[cfg(not(target_os = "macos"))]\n    let builder = builder.plugin(autostart::plugin());',
		'#[cfg(all(not(target_os = "macos"), not(feature = "flatpak")))]\n    let builder = builder.plugin(autostart::plugin());',
	)
	replace_once(
		lib,
		"if autostart::launched_hidden() {",
		'if !cfg!(feature = "flatpak") && autostart::launched_hidden() {',
	)
	replace_once(
		lib,
		"            #[cfg(desktop)]\n            {\n                app.handle()\n                    .plugin(tauri_plugin_updater::Builder::new().build())?;",
		'            #[cfg(all(desktop, not(feature = "flatpak")))]\n            {\n                app.handle()\n                    .plugin(tauri_plugin_updater::Builder::new().build())?;',
	)
	replace_regex_once(
		lib,
		r"(?:^[ \t]*//[^\n]*\r?\n)*^[ \t]*manifest::refresh\(\);\r?\n",
		"",
		flags=re.MULTILINE,
	)
	replace_once(
		lib,
		'#[cfg(any(target_os = "linux", target_os = "macos"))]\n            autostart::refresh(app.handle());',
		'#[cfg(all(any(target_os = "linux", target_os = "macos"), not(feature = "flatpak")))]\n            autostart::refresh(app.handle());',
	)
	replace_once(
		lib,
		"            #[cfg(desktop)]\n            updates::updates_install,",
		'            #[cfg(all(desktop, not(feature = "flatpak")))]\n            updates::updates_install,',
	)
	replace_once(
		capabilities,
		'\t\t"updater:allow-check",\n\t\t"process:allow-restart",\n',
		"",
	)


def main(argv: list[str] | None = None) -> None:
	args = sys.argv[1:] if argv is None else argv
	if len(args) != 1:
		raise SystemExit("usage: apply.py <bramble-source-root>")
	apply(Path(args[0]))


if __name__ == "__main__":
	main()
