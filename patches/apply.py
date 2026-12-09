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
	if not re.fullmatch(r"[A-Za-z0-9_.-]+", app_id):
		raise SystemExit(f"invalid Flatpak app_id: {app_id!r}")
	root = root.resolve()
	cargo = root / "clients/desktop/src-tauri/Cargo.toml"
	lib = root / "clients/desktop/src-tauri/src/lib.rs"
	manifest = root / "clients/desktop/src-tauri/src/manifest.rs"
	socket_addr = root / "clients/desktop/src-tauri/src/socket_addr.rs"
	lifetime = root / "clients/desktop/src-tauri/src/lifetime.rs"
	tauri = root / "clients/desktop/src-tauri/tauri.conf.json"
	capabilities = root / "clients/desktop/src-tauri/capabilities/default.json"

	replace_once(
		cargo,
		'[features]\ndefault = ["proxy-bin"]\n',
		'[features]\n'
		'default = ["proxy-bin", "autostart", "self-updater"]\n'
		'autostart = ["dep:tauri-plugin-autostart"]\n'
		'flatpak = ["proxy-bin", "tauri/custom-protocol"]\n'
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
	replace_once(
		socket_addr,
		"        Some(base.join(APP_IDENTIFIER))",
		f'        let dir_name = if cfg!(feature = "flatpak") {{\n'
		f'            "{app_id}"\n'
		f'        }} else {{\n'
		f'            APP_IDENTIFIER\n'
		f'        }};\n'
		f'        Some(base.join(dir_name))',
	)
	replace_once(
		manifest,
		'    ("Opera", "opera"),\n];',
		'    ("Opera", "opera"),\n'
		'    ("Trivalent", "trivalent"),\n'
		'];\n\n'
		'/// Flatpak-packaged Chromium-family browsers, relative to HOME.\n'
		'#[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'const FLATPAK_BROWSERS: &[(&str, &str)] = &[\n'
		'    ("Chrome (Flatpak)", ".var/app/com.google.Chrome/config/google-chrome"),\n'
		'    ("Chromium (Flatpak)", ".var/app/org.chromium.Chromium/config/chromium"),\n'
		'    ("Brave (Flatpak)", ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser"),\n'
		'    ("Edge (Flatpak)", ".var/app/com.microsoft.Edge/config/microsoft-edge"),\n'
		'    ("Vivaldi (Flatpak)", ".var/app/com.vivaldi.Vivaldi/config/vivaldi"),\n'
		'    ("Opera (Flatpak)", ".var/app/com.opera.Opera/config/opera"),\n'
		'];\n\n'
		'#[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'fn install_flatpak_browsers(home: &Path, proxy: &Path) -> Vec<&\'static str> {\n'
		'    let mut installed = Vec::new();\n'
		'    for (name, relative) in FLATPAK_BROWSERS {\n'
		'        let dir = home.join(relative);\n'
		'        if !dir.join("NativeMessagingHosts").is_dir() {\n'
		'            continue;\n'
		'        }\n'
		'        match install_into(&dir, proxy) {\n'
		'            Ok(()) => installed.push(*name),\n'
		'            Err(e) => log::warn!("native messaging manifest for {name}: {e}"),\n'
		'        }\n'
		'    }\n'
		'    installed\n'
		'}',
	)
	replace_once(
		manifest,
		'    let xdg = std::env::var_os("XDG_CONFIG_HOME");',
		'    let xdg = if cfg!(feature = "flatpak") {\n'
		'        None\n'
		'    } else {\n'
		'        std::env::var_os("XDG_CONFIG_HOME")\n'
		'    };',
	)
	replace_once(
		manifest,
		'        // Set by the AppImage runtime to the image\'s own path, and by nothing else.\n'
		'        if std::env::var_os("APPIMAGE").is_some() {\n'
		'            return durable_copy(&beside);\n'
		'        }',
		'        if cfg!(feature = "flatpak") {\n'
		'            return flatpak_proxy_wrapper();\n'
		'        }\n'
		'        // Set by the AppImage runtime to the image\'s own path, and by nothing else.\n'
		'        if std::env::var_os("APPIMAGE").is_some() {\n'
		'            return durable_copy(&beside);\n'
		'        }',
	)
	replace_once(
		manifest,
		'#[cfg(target_os = "linux")]\n'
		'fn durable_copy(mounted: &Path) -> Option<PathBuf> {\n'
		'    copy_into(&crate::socket_addr::app_data_dir()?, mounted)\n'
		'}',
		'#[cfg(target_os = "linux")]\n'
		'fn durable_copy(mounted: &Path) -> Option<PathBuf> {\n'
		'    copy_into(&crate::socket_addr::app_data_dir()?, mounted)\n'
		'}\n\n'
		'/// Write a host-side launcher script that invokes the bundled `bramble-proxy` inside Flatpak.\n'
		'#[cfg(target_os = "linux")]\n'
		'fn flatpak_proxy_wrapper() -> Option<PathBuf> {\n'
		'    use std::os::unix::fs::PermissionsExt;\n'
		'    let dir = crate::socket_addr::app_data_dir()?;\n'
		'    fs::create_dir_all(&dir).ok()?;\n'
		'    let dest = dir.join("bramble-proxy-host");\n'
		'    let tmp = dest.with_extension("tmp");\n'
		f'    let script = "#!/bin/sh\\nexec flatpak run --command=bramble-proxy {app_id} \\"$@\\"\\n";\n'
		'    fs::write(&tmp, script).ok()?;\n'
		'    fs::set_permissions(&tmp, fs::Permissions::from_mode(0o755)).ok()?;\n'
		'    fs::rename(&tmp, &dest).ok()?;\n'
		'    Some(dest)\n'
		'}',
	)
	replace_once(
		manifest,
		'    FIREFOX_FAMILY.iter().any(|dir| home.join(dir).is_dir())\n'
		'        || config.join("mozilla/firefox").is_dir()',
		'    FIREFOX_FAMILY.iter().any(|dir| home.join(dir).is_dir())\n'
		'        || config.join("mozilla/firefox").is_dir()\n'
		'        || (cfg!(feature = "flatpak") && home.join(FIREFOX_HOSTS).is_dir())',
	)
	replace_once(
		manifest,
		'                #[cfg(target_os = "macos")]\n'
		'                if install_orion(Path::new(&home), &proxy) {\n'
		'                    installed.push("Orion");\n'
		'                }',
		'                #[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'                installed.extend(install_flatpak_browsers(Path::new(&home), &proxy));\n'
		'                #[cfg(target_os = "macos")]\n'
		'                if install_orion(Path::new(&home), &proxy) {\n'
		'                    installed.push("Orion");\n'
		'                }',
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
	replace_once(
		lifetime,
		"    builder.build(app)?;\n    Ok(())\n}",
		'    #[cfg(feature = "flatpak")]\n'
		"    if let Some(dir) = flatpak_tray_icon_dir(app) {\n"
		"        builder = builder.temp_dir_path(dir);\n"
		"    }\n\n"
		"    builder.build(app)?;\n"
		"    Ok(())\n"
		"}\n\n"
		'#[cfg(feature = "flatpak")]\n'
		"fn flatpak_tray_icon_dir(app: &AppHandle) -> Option<std::path::PathBuf> {\n"
		"    let dir = match (\n"
		'        std::env::var_os("XDG_RUNTIME_DIR"),\n'
		'        std::env::var_os("FLATPAK_ID"),\n'
		"    ) {\n"
		"        (Some(runtime_dir), Some(app_id)) if !runtime_dir.is_empty() && !app_id.is_empty() => {\n"
		"            let app_runtime_dir = std::path::PathBuf::from(runtime_dir)\n"
		'                .join("app")\n'
		"                .join(app_id);\n"
		"            if app_runtime_dir.is_dir() {\n"
		'                app_runtime_dir.join("tray-icon")\n'
		"            } else {\n"
		'                app.path().app_cache_dir().ok()?.join("tray-icon")\n'
		"            }\n"
		"        }\n"
		'        _ => app.path().app_cache_dir().ok()?.join("tray-icon"),\n'
		"    };\n"
		"    std::fs::create_dir_all(&dir).ok()?;\n"
		"    Some(dir)\n"
		"}",
	)


def main(argv: list[str] | None = None) -> None:
	args = sys.argv[1:] if argv is None else argv
	if len(args) != 1:
		raise SystemExit("usage: apply.py <bramble-source-root>")
	apply(Path(args[0]))


if __name__ == "__main__":
	main()
