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


def append_once(path: Path, block: str) -> None:
	"""Append a block to a file unless it is already there."""
	text = path.read_text()
	if block in text:
		raise SystemExit(f"block already present in {path}")
	if not text.endswith("\n"):
		text += "\n"
	path.write_text(text + block)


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
	socket = root / "clients/desktop/src-tauri/src/socket.rs"
	proxy = root / "clients/desktop/src-tauri/src/bin/proxy.rs"
	socket_addr = root / "clients/desktop/src-tauri/src/socket_addr.rs"
	lifetime = root / "clients/desktop/src-tauri/src/lifetime.rs"
	index_store = root / "clients/desktop/src-tauri/src/index_store.rs"
	flatpak_clipboard = root / "clients/desktop/src-tauri/src/flatpak_clipboard.rs"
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
		'#[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		"mod flatpak_clipboard;\n"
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
		'    let builder = builder\n'
		'        .plugin(tauri_plugin_clipboard_manager::init())',
		'    #[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'    let builder = builder.plugin(flatpak_clipboard::plugin());\n'
		'    #[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
		'    let builder = builder.plugin(tauri_plugin_clipboard_manager::init());\n'
		'    let builder = builder',
	)
	replace_once(
		index_store,
		"use tauri_plugin_clipboard_manager::ClipboardExt;",
		'#[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
		"use tauri_plugin_clipboard_manager::ClipboardExt;",
	)
	replace_once(
		index_store,
		'    app.clipboard()\n'
		'        .write_text(text)\n'
		'        .map_err(|e| format!("clipboard: {e}"))?;',
		'    #[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'    crate::flatpak_clipboard::write_text(app, text)\n'
		'        .map_err(|e| format!("clipboard: {e}"))?;\n'
		'    #[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
		'    app.clipboard()\n'
		'        .write_text(text)\n'
		'        .map_err(|e| format!("clipboard: {e}"))?;',
	)
	replace_once(
		index_store,
		"            let _ = handle.clipboard().clear();",
		'            #[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		"            let _ = crate::flatpak_clipboard::clear(&handle);\n"
		'            #[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
		"            let _ = handle.clipboard().clear();",
	)
	if flatpak_clipboard.exists():
		raise SystemExit(f"unexpected existing file: {flatpak_clipboard}")
	flatpak_clipboard.write_text(
		'//! GTK3 clipboard backend for Flatpak on Linux.\n'
		'//!\n'
		'//! `tauri-plugin-clipboard-manager` uses `arboard` (`wl-clipboard-rs` + `x11rb`), which\n'
		'//! requires privileged Wayland data-control protocols withheld from Flatpak sandboxes\n'
		'//! and then falls back to X11 (unavailable under `--socket=fallback-x11` on Wayland).\n'
		'//! GTK3\'s `GtkClipboard` uses the standard unprivileged `wl_data_device` protocol on\n'
		'//! the app\'s own Wayland connection (and X11 when running under X11).\n'
		'\n'
		'use std::ffi::{c_char, c_int, c_void, CStr};\n'
		'use std::sync::{mpsc, OnceLock};\n'
		'use std::thread::ThreadId;\n'
		'use tauri::{AppHandle, Runtime};\n'
		'\n'
		'static MAIN_THREAD: OnceLock<ThreadId> = OnceLock::new();\n'
		'\n'
		'type GtkClipboardTextReceivedFunc =\n'
		'    extern "C" fn(clipboard: *mut c_void, text: *const c_char, user_data: *mut c_void);\n'
		'\n'
		'#[link(name = "glib-2.0")]\n'
		'extern "C" {\n'
		'    fn g_main_context_default() -> *mut c_void;\n'
		'    fn g_main_context_is_owner(context: *mut c_void) -> c_int;\n'
		'}\n'
		'\n'
		'#[link(name = "gdk-3")]\n'
		'extern "C" {\n'
		'    fn gdk_display_get_default() -> *mut c_void;\n'
		'}\n'
		'\n'
		'#[link(name = "gtk-3")]\n'
		'extern "C" {\n'
		'    fn gtk_clipboard_get_default(display: *mut c_void) -> *mut c_void;\n'
		'    fn gtk_clipboard_set_text(clipboard: *mut c_void, text: *const c_char, len: c_int);\n'
		'    fn gtk_clipboard_clear(clipboard: *mut c_void);\n'
		'    fn gtk_clipboard_request_text(\n'
		'        clipboard: *mut c_void,\n'
		'        callback: GtkClipboardTextReceivedFunc,\n'
		'        user_data: *mut c_void,\n'
		'    );\n'
		'}\n'
		'\n'
		'fn default_clipboard() -> Result<*mut c_void, String> {\n'
		'    let display = unsafe { gdk_display_get_default() };\n'
		'    if display.is_null() {\n'
		'        return Err("no default GDK display".into());\n'
		'    }\n'
		'    let clipboard = unsafe { gtk_clipboard_get_default(display) };\n'
		'    if clipboard.is_null() {\n'
		'        return Err("no default GTK clipboard".into());\n'
		'    }\n'
		'    Ok(clipboard)\n'
		'}\n'
		'\n'
		'fn is_main_thread() -> bool {\n'
		'    if let Some(&main_id) = MAIN_THREAD.get() {\n'
		'        if std::thread::current().id() == main_id {\n'
		'            return true;\n'
		'        }\n'
		'    }\n'
		'    unsafe { g_main_context_is_owner(g_main_context_default()) != 0 }\n'
		'}\n'
		'\n'
		'fn run_on_gtk_main<R, T, F>(app: &AppHandle<R>, f: F) -> Result<T, String>\n'
		'where\n'
		'    R: Runtime,\n'
		'    T: Send + \'static,\n'
		'    F: FnOnce() -> Result<T, String> + Send + \'static,\n'
		'{\n'
		'    if is_main_thread() {\n'
		'        return f();\n'
		'    }\n'
		'    let (tx, rx) = mpsc::sync_channel(1);\n'
		'    app.run_on_main_thread(move || {\n'
		'        let _ = tx.send(f());\n'
		'    })\n'
		'    .map_err(|e| format!("failed to dispatch clipboard operation: {e}"))?;\n'
		'    rx.recv()\n'
		'        .map_err(|_| "clipboard main-thread task did not complete".to_string())?\n'
		'}\n'
		'\n'
		'pub fn write_text<R: Runtime>(app: &AppHandle<R>, text: String) -> Result<(), String> {\n'
		'    let len = c_int::try_from(text.len()).map_err(|_| "clipboard text too large".to_string())?;\n'
		'    run_on_gtk_main(app, move || {\n'
		'        let clipboard = default_clipboard()?;\n'
		'        let ptr = if text.is_empty() {\n'
		'            b"\\0".as_ptr().cast::<c_char>()\n'
		'        } else {\n'
		'            text.as_ptr().cast::<c_char>()\n'
		'        };\n'
		'        unsafe {\n'
		'            gtk_clipboard_set_text(clipboard, ptr, len);\n'
		'        }\n'
		'        Ok(())\n'
		'    })\n'
		'}\n'
		'\n'
		'extern "C" fn on_text_received(\n'
		'    _clipboard: *mut c_void,\n'
		'    text: *const c_char,\n'
		'    user_data: *mut c_void,\n'
		') {\n'
		'    let tx = unsafe { Box::from_raw(user_data.cast::<tokio::sync::oneshot::Sender<Result<String, String>>>()) };\n'
		'    let result = if text.is_null() {\n'
		'        Err("clipboard is empty".into())\n'
		'    } else {\n'
		'        Ok(unsafe { CStr::from_ptr(text) }.to_string_lossy().into_owned())\n'
		'    };\n'
		'    let _ = tx.send(result);\n'
		'}\n'
		'\n'
		'pub async fn read_text<R: Runtime>(app: &AppHandle<R>) -> Result<String, String> {\n'
		'    let (tx, rx) = tokio::sync::oneshot::channel::<Result<String, String>>();\n'
		'    run_on_gtk_main(app, move || {\n'
		'        let clipboard = default_clipboard()?;\n'
		'        let user_data = Box::into_raw(Box::new(tx)).cast::<c_void>();\n'
		'        unsafe {\n'
		'            gtk_clipboard_request_text(clipboard, on_text_received, user_data);\n'
		'        }\n'
		'        Ok(())\n'
		'    })?;\n'
		'    rx.await\n'
		'        .map_err(|_| "clipboard read cancelled".to_string())?\n'
		'}\n'
		'\n'
		'pub fn clear<R: Runtime>(app: &AppHandle<R>) -> Result<(), String> {\n'
		'    run_on_gtk_main(app, || {\n'
		'        let clipboard = default_clipboard()?;\n'
		'        unsafe {\n'
		'            gtk_clipboard_clear(clipboard);\n'
		'        }\n'
		'        Ok(())\n'
		'    })\n'
		'}\n'
		'\n'
		'mod commands {\n'
		'    use tauri::{AppHandle, Runtime};\n'
		'\n'
		'    #[tauri::command]\n'
		'    pub fn write_text<R: Runtime>(\n'
		'        app: AppHandle<R>,\n'
		'        text: String,\n'
		'        #[allow(unused_variables)] label: Option<String>,\n'
		'    ) -> Result<(), String> {\n'
		'        super::write_text(&app, text)\n'
		'    }\n'
		'\n'
		'    #[tauri::command]\n'
		'    pub fn write_secret<R: Runtime>(app: AppHandle<R>, text: String) -> Result<(), String> {\n'
		'        super::write_text(&app, text)\n'
		'    }\n'
		'\n'
		'    #[tauri::command]\n'
		'    pub async fn read_text<R: Runtime>(app: AppHandle<R>) -> Result<String, String> {\n'
		'        super::read_text(&app).await\n'
		'    }\n'
		'\n'
		'    #[tauri::command]\n'
		'    pub fn clear<R: Runtime>(app: AppHandle<R>) -> Result<(), String> {\n'
		'        super::clear(&app)\n'
		'    }\n'
		'}\n'
		'\n'
		'pub fn plugin<R: Runtime>() -> tauri::plugin::TauriPlugin<R> {\n'
		'    tauri::plugin::Builder::new("clipboard-manager")\n'
		'        .setup(|_app, _api| {\n'
		'            let _ = MAIN_THREAD.set(std::thread::current().id());\n'
		'            Ok(())\n'
		'        })\n'
		'        .invoke_handler(tauri::generate_handler![\n'
		'            commands::write_text,\n'
		'            commands::write_secret,\n'
		'            commands::read_text,\n'
		'            commands::clear,\n'
		'        ])\n'
		'        .build()\n'
		'}\n',
		encoding="utf-8",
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
	flatpak_browser_support = (
		'/// Flatpak-packaged browsers: (display name, host hosts dir relative to HOME,\n'
		'/// browser-sandbox hosts dir relative to HOME, uses Firefox manifest schema).\n'
		'#[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'pub(crate) const FLATPAK_BROWSER_HOSTS: &[(&str, &str, &str, bool)] = &[\n'
		'    (\n'
		'        "Chrome (Flatpak)",\n'
		'        ".var/app/com.google.Chrome/config/google-chrome/NativeMessagingHosts",\n'
		'        ".var/app/com.google.Chrome/config/google-chrome/NativeMessagingHosts",\n'
		'        false,\n'
		'    ),\n'
		'    (\n'
		'        "Chromium (Flatpak)",\n'
		'        ".var/app/org.chromium.Chromium/config/chromium/NativeMessagingHosts",\n'
		'        ".var/app/org.chromium.Chromium/config/chromium/NativeMessagingHosts",\n'
		'        false,\n'
		'    ),\n'
		'    (\n'
		'        "Brave (Flatpak)",\n'
		'        ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts",\n'
		'        ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts",\n'
		'        false,\n'
		'    ),\n'
		'    (\n'
		'        "Edge (Flatpak)",\n'
		'        ".var/app/com.microsoft.Edge/config/microsoft-edge/NativeMessagingHosts",\n'
		'        ".var/app/com.microsoft.Edge/config/microsoft-edge/NativeMessagingHosts",\n'
		'        false,\n'
		'    ),\n'
		'    (\n'
		'        "Vivaldi (Flatpak)",\n'
		'        ".var/app/com.vivaldi.Vivaldi/config/vivaldi/NativeMessagingHosts",\n'
		'        ".var/app/com.vivaldi.Vivaldi/config/vivaldi/NativeMessagingHosts",\n'
		'        false,\n'
		'    ),\n'
		'    (\n'
		'        "Opera (Flatpak)",\n'
		'        ".var/app/com.opera.Opera/config/opera/NativeMessagingHosts",\n'
		'        ".var/app/com.opera.Opera/config/opera/NativeMessagingHosts",\n'
		'        false,\n'
		'    ),\n'
		'    (\n'
		'        "LibreWolf (Flatpak)",\n'
		'        ".var/app/io.gitlab.librewolf-community/.librewolf/native-messaging-hosts",\n'
		'        ".librewolf/native-messaging-hosts",\n'
		'        true,\n'
		'    ),\n'
		'    (\n'
		'        "Firefox (Flatpak)",\n'
		'        ".var/app/org.mozilla.firefox/.mozilla/native-messaging-hosts",\n'
		'        ".mozilla/native-messaging-hosts",\n'
		'        true,\n'
		'    ),\n'
		'    (\n'
		'        "Zen (Flatpak)",\n'
		'        ".var/app/app.zen_browser.zen/.zen/native-messaging-hosts",\n'
		'        ".zen/native-messaging-hosts",\n'
		'        true,\n'
		'    ),\n'
		'    (\n'
		'        "Floorp (Flatpak)",\n'
		'        ".var/app/one.ablaze.floorp/.floorp/native-messaging-hosts",\n'
		'        ".floorp/native-messaging-hosts",\n'
		'        true,\n'
		'    ),\n'
		'    (\n'
		'        "Waterfox (Flatpak)",\n'
		'        ".var/app/net.waterfox.waterfox/.waterfox/native-messaging-hosts",\n'
		'        ".waterfox/native-messaging-hosts",\n'
		'        true,\n'
		'    ),\n'
		'];\n\n'
		'/// Copy the standalone `bramble-proxy` binary into each mounted Flatpak browser\n'
		'/// native-messaging directory and point the manifest at its in-sandbox path.\n'
		'#[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'fn install_flatpak_browsers(home: &Path) -> Vec<&\'static str> {\n'
		'    use std::os::unix::fs::OpenOptionsExt;\n'
		'    let Some(proxy_bin) = std::env::current_exe()\n'
		'        .ok()\n'
		'        .and_then(|exe| exe.parent().map(|p| p.join("bramble-proxy")))\n'
		'        .filter(|p| p.is_file())\n'
		'    else {\n'
		'        return Vec::new();\n'
		'    };\n'
		'    let mut installed = Vec::new();\n'
		'    for (name, host_rel, sandbox_rel, is_firefox) in FLATPAK_BROWSER_HOSTS {\n'
		'        let host_hosts = home.join(host_rel);\n'
		'        if !host_hosts.is_dir() {\n'
		'            continue;\n'
		'        }\n'
		'        let proxy_dest = host_hosts.join(".bramble-proxy");\n'
		'        let proxy_tmp = host_hosts.join(".bramble-proxy.tmp");\n'
		'        let _ = fs::remove_file(&proxy_tmp);\n'
		'        let copy_res = fs::File::open(&proxy_bin).and_then(|mut src| {\n'
		'            let mut dst = fs::OpenOptions::new()\n'
		'                .write(true)\n'
		'                .create_new(true)\n'
		'                .mode(0o755)\n'
		'                .open(&proxy_tmp)?;\n'
		'            std::io::copy(&mut src, &mut dst)?;\n'
		'            drop(dst);\n'
		'            fs::rename(&proxy_tmp, &proxy_dest)\n'
		'        });\n'
		'        if let Err(e) = copy_res {\n'
		'            let _ = fs::remove_file(&proxy_tmp);\n'
		'            log::warn!("native messaging proxy for {name}: {e}");\n'
		'            continue;\n'
		'        }\n'
		'        let sandbox_proxy = home.join(sandbox_rel).join(".bramble-proxy");\n'
		'        let schema = if *is_firefox { Schema::Firefox } else { Schema::Chromium };\n'
		'        match write_manifest(&host_hosts.join(format!("{HOST_NAME}.json")), &sandbox_proxy, schema) {\n'
		'            Ok(()) => installed.push(*name),\n'
		'            Err(e) => log::warn!("native messaging manifest for {name}: {e}"),\n'
		'        }\n'
		'    }\n'
		'    installed\n'
		'}'
	)
	browsers = manifest.with_name("browsers.rs")
	structured_browser_registry = browsers.exists()
	if structured_browser_registry:
		# The 0.31 registry has per-platform paths instead of Linux tuples.
		replace_once(
			browsers,
			'        windows: None,\n    },\n];\n\n/// A browser that reads Firefox',
			'        windows: None,\n    },\n'
			'    Chromium {\n'
			'        name: "Trivalent",\n'
			'        macos: None,\n'
			'        linux: Some("trivalent"),\n'
			'        windows: None,\n'
			'    },\n];\n\n/// A browser that reads Firefox',
		)
		replace_once(
			manifest,
			'#[cfg(target_os = "linux")]\nconst FIREFOX_HOSTS: &str = "native-messaging-hosts";',
			'#[cfg(target_os = "linux")]\nconst FIREFOX_HOSTS: &str = "native-messaging-hosts";\n\n'
			+ flatpak_browser_support,
		)
	else:
		replace_once(
			manifest,
			'    ("Opera", "opera"),\n];',
			'    ("Opera", "opera"),\n'
			'    ("Trivalent", "trivalent"),\n];\n\n'
			+ flatpak_browser_support,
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
	if structured_browser_registry:
		replace_once(
			manifest,
			'        .any(|dir| dir.is_dir());\n    if !present {',
			'        .any(|dir| dir.is_dir())\n'
			'        || (cfg!(feature = "flatpak") && home.join(FIREFOX_HOSTS).is_dir());\n'
			'    if !present {',
		)
		replace_once(
			manifest,
			'                installed.extend(install_own_folders(Path::new(&home), &root, &proxy));',
			'                installed.extend(install_own_folders(Path::new(&home), &root, &proxy));\n'
			'                #[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
			'                installed.extend(install_flatpak_browsers(Path::new(&home)));',
		)
	else:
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
			'                installed.extend(install_flatpak_browsers(Path::new(&home)));\n'
			'                #[cfg(target_os = "macos")]\n'
			'                if install_orion(Path::new(&home), &proxy) {\n'
			'                    installed.push("Orion");\n'
			'                }',
		)
	replace_once(
		socket,
		'    let root = root.to_path_buf();\n'
		'    thread::spawn(move || {',
		'    let root = root.to_path_buf();\n'
		'    #[cfg(all(target_os = "linux", feature = "flatpak", not(test)))]\n'
		'    spawn_flatpak_browser_bridges(&root);\n'
		'    thread::spawn(move || {',
	)
	replace_once(
		socket,
		'        }\n'
		'    });\n'
		'    Ok(())\n'
		'}',
		'        }\n'
		'    });\n'
		'    Ok(())\n'
		'}\n\n'
		'/// Bind owner-only `.bramble.sock` listeners inside mounted Flatpak browser\n'
		'/// native-messaging directories so sandboxed browsers can reach Bramble without\n'
		'/// host `flatpak` access or WebExtensions portal support.\n'
		'#[cfg(all(target_os = "linux", feature = "flatpak", not(test)))]\n'
		'fn spawn_flatpak_browser_bridges(root: &Path) {\n'
		'    use std::os::unix::{fs::PermissionsExt, io::AsRawFd, net::UnixListener};\n'
		'    let Some(home) = std::env::var_os("HOME").map(PathBuf::from) else {\n'
		'        return;\n'
		'    };\n'
		'    for (name, host_rel, _, _) in crate::manifest::FLATPAK_BROWSER_HOSTS {\n'
		'        let host_hosts = home.join(host_rel);\n'
		'        if !host_hosts.is_dir() {\n'
		'            continue;\n'
		'        }\n'
		'        let Ok(dir_file) = std::fs::File::open(&host_hosts) else {\n'
		'            continue;\n'
		'        };\n'
		'        let proc_sock = format!("/proc/self/fd/{}/.bramble.sock", dir_file.as_raw_fd());\n'
		'        let _ = std::fs::remove_file(&proc_sock);\n'
		'        let listener = match UnixListener::bind(&proc_sock) {\n'
		'            Ok(listener) => listener,\n'
		'            Err(e) => {\n'
		'                log::warn!("flatpak browser bridge bind for {name}: {e}");\n'
		'                continue;\n'
		'            }\n'
		'        };\n'
		'        if let Err(e) = std::fs::set_permissions(&proc_sock, std::fs::Permissions::from_mode(0o600)) {\n'
		'            log::warn!("flatpak browser bridge chmod for {name}: {e}");\n'
		'            let _ = std::fs::remove_file(&proc_sock);\n'
		'            continue;\n'
		'        }\n'
		'        drop(dir_file);\n'
		'        let root = root.to_path_buf();\n'
		'        thread::spawn(move || {\n'
		'            for stream in listener.incoming() {\n'
		'                let mut stream = match stream {\n'
		'                    Ok(stream) => stream,\n'
		'                    Err(e) => {\n'
		'                        log::warn!("flatpak browser bridge accept ({name}): {e}");\n'
		'                        continue;\n'
		'                    }\n'
		'                };\n'
		'                let root = root.clone();\n'
		'                thread::spawn(move || {\n'
		'                    if let Err(e) = serve(&root, &mut stream) {\n'
		'                        if e == NOT_LINKED {\n'
		'                            log::debug!("socket connection refused ({name}): {e}");\n'
		'                        } else {\n'
		'                            log::warn!("socket connection refused ({name}): {e}");\n'
		'                        }\n'
		'                    }\n'
		'                });\n'
		'            }\n'
		'        });\n'
		'    }\n'
		'}',
	)
	replace_once(
		proxy,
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
		'    };',
		'    #[cfg(all(target_os = "linux", feature = "flatpak"))]\n'
		'    let sibling_socket = std::env::current_exe()\n'
		'        .ok()\n'
		'        .and_then(|exe| exe.parent().map(std::path::Path::to_path_buf))\n'
		'        .and_then(|dir| {\n'
		'            if !dir.join(".bramble.sock").exists() {\n'
		'                return None;\n'
		'            }\n'
		'            use std::os::unix::io::AsRawFd;\n'
		'            let dir_file = std::fs::File::open(&dir).ok()?;\n'
		'            let proc_path = format!("/proc/self/fd/{}/.bramble.sock", dir_file.as_raw_fd());\n'
		'            let stream = std::os::unix::net::UnixStream::connect(&proc_path).ok()?;\n'
		'            Some((stream, dir))\n'
		'        });\n'
		'    #[cfg(not(all(target_os = "linux", feature = "flatpak")))]\n'
		'    let sibling_socket: Option<(ipc::Stream, std::path::PathBuf)> = None;\n\n'
		'    // `root` stays in scope: later upstream checks name it in their messages.\n'
		'    let (socket, root) = if let Some(found) = sibling_socket {\n'
		'        found\n'
		'    } else {\n'
		'        let Some(root) = ipc::client_root() else {\n'
		'            eprintln!("bramble-proxy: unsupported platform");\n'
		'            report_unavailable();\n'
		'            return ExitCode::FAILURE;\n'
		'        };\n\n'
		'        let Ok(socket) = ipc::connect(&root) else {\n'
		'            // The ordinary case when Bramble is not running, not an error worth shouting about.\n'
		'            eprintln!("bramble-proxy: no app listening for {}", root.display());\n'
		'            report_unavailable();\n'
		'            return ExitCode::FAILURE;\n'
		'        };\n'
		'        (socket, root)\n'
		'    };',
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
		"    builder.build(app)?;\n",
		'    #[cfg(feature = "flatpak")]\n'
		"    if let Some(dir) = flatpak_tray_icon_dir(app) {\n"
		"        builder = builder.temp_dir_path(dir);\n"
		"    }\n\n"
		"    builder.build(app)?;\n",
	)
	append_once(
		lifetime,
		'\n#[cfg(feature = "flatpak")]\n'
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
		"}\n",
	)


def main(argv: list[str] | None = None) -> None:
	args = sys.argv[1:] if argv is None else argv
	if len(args) != 1:
		raise SystemExit("usage: apply.py <bramble-source-root>")
	apply(Path(args[0]))


if __name__ == "__main__":
	main()
