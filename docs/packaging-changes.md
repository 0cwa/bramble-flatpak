# Packaging changes and build details

Maintainer reference for how `io.github._0cwa.Bramble` builds and adapts upstream [Bramble](https://github.com/bramble-sh/bramble). For the user-facing overview and full permission list, see [`README.md`](../README.md#how-this-flatpak-is-configured).

## Runtime and pinned modules

`io.github._0cwa.Bramble.yml` targets `org.gnome.Platform//51` and `org.gnome.Sdk//51` with `org.freedesktop.Sdk.Extension.rust-stable//26.08`. All external archive URLs use HTTPS with pinned 64-character SHA-256 digests (enforced by `tests/check-publication.sh source`).

- **Build-time only (removed by `cleanup: /libexec/flatpak-build-tools`):**
  - `bramble-build-tools`: Node.js 24 (`x86_64` and `aarch64` archives) and `pnpm` (kept in sync with `bramble-release.json` by `scripts/update-bramble.py`).
  - `intltool`: autotools build dependency for `libdbusmenu`.
- **Bundled tray libraries (kept in `/app/lib`):**
  - `libdbusmenu`, `ayatana-ido`, `libayatana-indicator`, and `libayatana-appindicator` compiled from source tarballs.
- **Application binaries (installed to `/app/bin`):**
  - `bramble-desktop` and `bramble-proxy`, built with `cargo build --release --locked --offline --no-default-features --features flatpak` after `pnpm --filter @vault/platform-desktop run build`.

## Source patches (`patches/apply.py`)

`patches/apply.py` uses exact single-match replacements (failing fast if upstream drifts) and adds one file (`flatpak_clipboard.rs`):

- **Disable self-updater and autostart (`Cargo.toml`, `capabilities/default.json`, `src/lib.rs`):**
  - Defines `flatpak = ["proxy-bin", "tauri/custom-protocol"]`, `autostart = ["dep:tauri-plugin-autostart"]`, and `self-updater = ["dep:sigsum", "dep:tauri-plugin-process", "dep:tauri-plugin-updater"]`.
  - Marks `tauri-plugin-updater`, `sigsum`, `tauri-plugin-process`, and `tauri-plugin-autostart` as optional dependencies.
  - Removes `updater:allow-check` and `process:allow-restart` from `capabilities/default.json`.
  - Replaces `mod autostart` with a stub returning `false` / an explanatory error under `feature = "flatpak"`, and gates `update_log`, `updates`, the `APPIMAGE` updater check, and autostart/updater plugin registration and refresh hooks.
- **App identifier and data directory (`tauri.conf.json`, `src/socket_addr.rs`):**
  - Changes `identifier` from `app.bramble.desktop` to `io.github._0cwa.Bramble` and makes `socket_addr.rs` resolve the app data directory under `io.github._0cwa.Bramble`.
- **GTK3 Wayland clipboard backend (`src/flatpak_clipboard.rs`, `src/lib.rs`, `src/index_store.rs`):**
  - Replaces `tauri-plugin-clipboard-manager` (`arboard`, which relies on privileged Wayland data-control protocols withheld by Flatpak and otherwise falls back to X11) with a `clipboard-manager` Tauri plugin backed by GTK3 `GtkClipboard` (`glib-2.0`, `gdk-3`, `gtk-3`).
  - Exposes `write_text`, `write_secret`, `read_text`, and `clear`, dispatching calls onto the GTK main thread, and routes `index_store.rs` clipboard writes/clears through `crate::flatpak_clipboard`.
- **Tray icon temp directory (`src/lifetime.rs`):**
  - Sets `builder.temp_dir_path(...)` to `$XDG_RUNTIME_DIR/app/$FLATPAK_ID/tray-icon` when available (falling back to `app_cache_dir()/tray-icon`) so host StatusNotifierHosts can read the generated icon files.
- **Browser native-messaging pairing (`src/manifest.rs`, `src/socket.rs`, `src/bin/proxy.rs`):**
  - Adds Trivalent to the native Chromium registry (Linux only in the structured upstream registry). Existing Flatpak browser bridge and permission allowlist are unchanged; new upstream browser paths are not automatically granted access.
  - Ignores `XDG_CONFIG_HOME` when locating native browser config directories so manifests target the host `~/.config` mounts instead of `~/.var/app/io.github._0cwa.Bramble/config`.
  - Treats `~/.mozilla/native-messaging-hosts` as sufficient to detect native Firefox.
  - Writes a host-side launcher `bramble-proxy-host` inside `app_data_dir()` running `exec flatpak run --command=bramble-proxy io.github._0cwa.Bramble "$@"`.
  - Declares `FLATPAK_BROWSER_HOSTS` for the 11 Flatpak browsers (Chrome, Chromium, Brave, Edge, Vivaldi, Opera, LibreWolf, Firefox, Zen, Floorp, Waterfox), mapping Firefox-family in-sandbox manifest paths to `.librewolf`, `.mozilla`, `.zen`, `.floorp`, and `.waterfox`.
  - Copies `bramble-proxy` to `.bramble-proxy` (mode `0755`) and writes the native-messaging manifest inside each mounted Flatpak browser directory.
  - Spawns owner-only (mode `0600`) `.bramble.sock` Unix listeners via `/proc/self/fd/<fd>/.bramble.sock` in each mounted Flatpak browser directory (`src/socket.rs`), and teaches `bramble-proxy` to connect to the sibling `.bramble.sock` first while keeping `root` in outer scope for upstream error messages (`src/bin/proxy.rs`).

## Offline preparation (`prepare.py`)

`prepare.py` fetches the exact 40-character commit from `bramble-release.json` (or reads a local checkout via `--repo`), extracts it with `git archive`, runs `patches/apply.py`, checks `tauri.conf.json` (`version` and `identifier`) and `package.json` (`packageManager`), runs `cargo vendor --locked`, writes `.cargo/config.toml` redirecting `crates-io` to `../cargo-vendor`, fetches the frozen `pnpm` store (verifying the `pnpm` tarball SHA-256 when downloading), and writes `PREPARED_FROM`.

When `--offline` is passed, `prepare.py` requires the commit in `--repo` (or `.prepare-cache/upstream.git`), a prefilled Cargo cache (`CARGO_HOME` or `--cargo-home`), and either a matching system `pnpm` or `--pnpm-tarball` (plus an optional `--pnpm-store-seed`).

## Automated updates and verification

- `scripts/update-bramble.py` updates `bramble-release.json`, `io.github._0cwa.Bramble.metainfo.xml`, and (when `packageManager` changes) the `pnpm` archive URL and SHA-256 in `io.github._0cwa.Bramble.yml`. For pnpm 11+, the updater also pins both official architecture-specific native executables. The build and preparation use those verified binaries with the shared pnpm distribution, not the downloading JavaScript wrapper. Offline preparation requires the matching native archive in the prepare cache (named `pnpm-exe.linux-x64-<version>.tgz` or `pnpm-exe.linux-arm64-<version>.tgz`). Node.js and the bundled tray libraries are not updated automatically.
- `bash tests/check-publication.sh source` runs `tests/test_packaging.py`, `scripts/check-pages-artifact-contract.py`, `bash -n`, `desktop-file-validate`, `appstreamcli validate --no-net --pedantic`, and checks `bramble-release.json` / metainfo alignment, icons, required and forbidden manifest permissions, and HTTPS + SHA-256 pinning on all source URLs.
- `bash tests/check-publication.sh installed <bundle.flatpak>` imports the built bundle into a temporary OSTree repo, verifies `ostree fsck`, app ID/command/runtime, `shared` / `filesystems` / session and system bus policies, required installed files, presence of `libayatana-appindicator3.so*`, and absence of leaked `/files/libexec/flatpak-build-tools`.
