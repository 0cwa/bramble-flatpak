#!/usr/bin/env python3
"""Apply the small downstream build adaptations to the pinned Bramble source."""

from pathlib import Path
import sys


def replace_once(path: Path, before: str, after: str) -> None:
	text = path.read_text()
	count = text.count(before)
	if count != 1:
		raise SystemExit(f"expected one source match in {path}, found {count}: {before!r}")
	path.write_text(text.replace(before, after, 1))


root = Path(sys.argv[1]).resolve()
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
for name, version in (
	("tauri-plugin-updater", "2.14.1"),
	("sigsum", "0.4.0"),
	("tauri-plugin-process", "2.3.1"),
	("tauri-plugin-autostart", "2.5.1"),
):
	replace_once(cargo, f'{name} = "{version}"', f'{name} = {{ version = "{version}", optional = true }}')

replace_once(tauri, '"identifier": "app.bramble.desktop"', '"identifier": "io.github._0cwa.BrambleDev"')
replace_once(lib, "mod autostart;", '''#[cfg(not(feature = "flatpak"))]
mod autostart;
#[cfg(feature = "flatpak")]
mod autostart {
	pub const HIDDEN_FLAG: &str = "--hidden";

	pub fn launched_hidden() -> bool {
		false
	}

	#[tauri::command]
	pub fn autostart_is_enabled() -> Result<bool, String> {
		Ok(false)
	}

	#[tauri::command]
	pub fn autostart_set_enabled(_on: bool) -> Result<(), String> {
		Err("Autostart is managed by the desktop environment for Flatpak apps".into())
	}
}''')
replace_once(lib, "#[cfg(desktop)]\nmod update_log;\n#[cfg(desktop)]\nmod updates;", "#[cfg(all(desktop, not(feature = \"flatpak\")))]\nmod update_log;\n#[cfg(all(desktop, not(feature = \"flatpak\")))]\nmod updates;")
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
	'if autostart::launched_hidden() {',
	'if !cfg!(feature = "flatpak") && autostart::launched_hidden() {',
)
replace_once(
	lib,
	'            #[cfg(desktop)]\n            {\n                app.handle()\n                    .plugin(tauri_plugin_updater::Builder::new().build())?;',
	'            #[cfg(all(desktop, not(feature = "flatpak")))]\n            {\n                app.handle()\n                    .plugin(tauri_plugin_updater::Builder::new().build())?;',
)
replace_once(lib, "            manifest::refresh();\n", "")
replace_once(
	lib,
	'#[cfg(any(target_os = "linux", target_os = "macos"))]\n            autostart::refresh(app.handle());',
	'#[cfg(all(any(target_os = "linux", target_os = "macos"), not(feature = "flatpak")))]\n            autostart::refresh(app.handle());',
)
replace_once(
	lib,
	'            #[cfg(desktop)]\n            updates::updates_install,',
	'            #[cfg(all(desktop, not(feature = "flatpak")))]\n            updates::updates_install,',
)
replace_once(
	capabilities,
	'\t\t"updater:allow-check",\n\t\t"process:allow-restart",\n',
	'',
)
