# Bramble Flatpak

<img src="icons/hicolor/128x128/apps/io.github._0cwa.Bramble.png" alt="Bramble icon" width="96" align="right">

[Bramble](https://github.com/bramble-sh/bramble) packaged as a Flatpak built from upstream source (`io.github._0cwa.Bramble`), for `x86_64` and `aarch64` Linux systems.

> **Unofficial Community-Maintained Flatpak**
>
> Per [`bramble-sh/bramble#285`](https://github.com/bramble-sh/bramble/issues/285), this package is maintained independently by the community under `io.github._0cwa.Bramble` rather than as an official upstream build.
>
> - **Flatpak, sandbox, or packaging issues:** report to [`0cwa/bramble-flatpak/issues`](https://github.com/0cwa/bramble-flatpak/issues).
> - **Upstream Bramble application bugs:** report to [`bramble-sh/bramble`](https://github.com/bramble-sh/bramble).

## How this Flatpak is configured

### Base and changes from upstream

- Built from the pinned upstream desktop commit in `bramble-release.json` on GNOME `51` (`org.gnome.Platform` / `org.gnome.Sdk`) with `org.freedesktop.Sdk.Extension.rust-stable//26.08` for `x86_64` and `aarch64`, compiling out the self-updater and login autostart so updates arrive through Flatpak.
- Uses the `io.github._0cwa.Bramble` app ID for desktop integration and app data storage so this community package stays separate from upstream installs.
- Replaces `tauri-plugin-clipboard-manager` with a GTK3 clipboard backend so copying and pasting work natively on Wayland without privileged data-control protocols.
- Bundles `libayatana-appindicator` (and its tray dependencies) and writes temporary tray icon files under the app's runtime directory (falling back to cache) so the status icon appears on host panels.
- Bridges browser-extension pairing for native browsers (including Trivalent) and Flatpak-packaged browsers without browser overrides or WebExtensions portal support. Maintainer-level patch and build details live in [`docs/packaging-changes.md`](docs/packaging-changes.md).

### Default permissions

These are all 32 `finish-args` entries in `io.github._0cwa.Bramble.yml`:

| Permission | Why |
|---|---|
| `--share=ipc` | Shared memory for X11/GTK rendering |
| `--share=network` | Multi-device vault sync, cloud backups, and email aliases |
| `--socket=wayland` | Native Wayland display |
| `--socket=fallback-x11` | X11 display when no Wayland session is available |
| `--device=dri` | GPU rendering |
| `--talk-name=org.freedesktop.secrets` | Secret Service credential store access |
| `--talk-name=org.kde.StatusNotifierWatcher` | System tray / status notifier integration |
| `--system-talk-name=org.freedesktop.login1` | Locks Bramble when the screen locks, another user switches in, or the system sleeps |
| `--system-talk-name=net.reactivated.Fprint` | Session-only fingerprint quick unlock via `fprintd` once upstream Bramble releases it |
| `--filesystem=~/.ssh:create` | Bramble's built-in SSH agent config under `~/.ssh/bramble/`, one-click `Include` setup in `~/.ssh/config`, and `known_hosts` server labels |
| `--filesystem=~/.mozilla/native-messaging-hosts:create` | Native Firefox native-messaging host manifest for browser-extension pairing |
| `--filesystem=xdg-config/google-chrome/NativeMessagingHosts:create`, `xdg-config/google-chrome-beta/NativeMessagingHosts:create`, `xdg-config/google-chrome-unstable/NativeMessagingHosts:create`, `xdg-config/chromium/NativeMessagingHosts:create`, `xdg-config/BraveSoftware/Brave-Browser/NativeMessagingHosts:create`, `xdg-config/BraveSoftware/Brave-Browser-Beta/NativeMessagingHosts:create`, `xdg-config/microsoft-edge/NativeMessagingHosts:create`, `xdg-config/vivaldi/NativeMessagingHosts:create`, `xdg-config/opera/NativeMessagingHosts:create`, `xdg-config/trivalent/NativeMessagingHosts:create` | Native Chromium-family browser native-messaging host directories (Chrome, Chrome Beta, Chrome Unstable, Chromium, Brave, Brave Beta, Edge, Vivaldi, Opera, Trivalent) |
| `--filesystem=~/.var/app/com.google.Chrome/config/google-chrome/NativeMessagingHosts:create`, `~/.var/app/org.chromium.Chromium/config/chromium/NativeMessagingHosts:create`, `~/.var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts:create`, `~/.var/app/com.microsoft.Edge/config/microsoft-edge/NativeMessagingHosts:create`, `~/.var/app/com.vivaldi.Vivaldi/config/vivaldi/NativeMessagingHosts:create`, `~/.var/app/com.opera.Opera/config/opera/NativeMessagingHosts:create` | Flatpak Chromium-family browser native-messaging directories (places `.bramble-proxy` and an owner-only `.bramble.sock` inside each mounted directory) |
| `--filesystem=~/.var/app/io.gitlab.librewolf-community/.librewolf/native-messaging-hosts:create`, `~/.var/app/org.mozilla.firefox/.mozilla/native-messaging-hosts:create`, `~/.var/app/app.zen_browser.zen/.zen/native-messaging-hosts:create`, `~/.var/app/one.ablaze.floorp/.floorp/native-messaging-hosts:create`, `~/.var/app/net.waterfox.waterfox/.waterfox/native-messaging-hosts:create` | Flatpak Firefox-family browser native-messaging directories (LibreWolf, Firefox, Zen, Floorp, Waterfox; places `.bramble-proxy` and an owner-only `.bramble.sock` inside each mounted directory) |

### Left out by default

| Omitted or optional | Details / how to change |
|---|---|
| Broad home and host filesystems (`home`, `host`, `host-os`, `host-etc`) | Intentionally excluded and blocked by `tests/check-publication.sh` |
| Built-in self-updater and login autostart | Compiled out via the `flatpak` Cargo feature; use Flatpak updates ([Installation and automatic updates](#installation-and-automatic-updates)) and your desktop environment's startup settings |
| Host command execution and agent sockets (`org.freedesktop.Flatpak`, `ssh-auth`, `gpg-agent`) | Not granted; Bramble manages its own SSH agent config under `~/.ssh/bramble/` |
| Broad device access, audio, and other D-Bus services (`--device=all`, PulseAudio) | Not granted; only `--device=dri` and the four D-Bus names above are allowed |
| Offline-only mode (optional restriction) | Network access is on by default; run `flatpak override --user --unshare=network io.github._0cwa.Bramble` and restart to restrict Bramble to offline-only use |

### Where data is stored

- App-private state stays under `~/.var/app/io.github._0cwa.Bramble/` (using `io.github._0cwa.Bramble` as the app data directory name). Temporary tray icon files use `$XDG_RUNTIME_DIR/app/io.github._0cwa.Bramble/tray-icon` (falling back to the app cache directory's `tray-icon/`).
- Host-side writes are limited to `~/.ssh` and the mounted browser native-messaging directories listed above (see [Default permissions](#default-permissions)).

### How it is updated

- **Application:** Installed from the signed GitHub Pages repo (`https://0cwa.github.io/bramble-flatpak/`) and updated with `flatpak update --user io.github._0cwa.Bramble`. An hourly workflow checks stable `*-desktop` releases from `bramble-sh/bramble`, verifies `x86_64` and `aarch64` candidate bundles, pushes to `main` and tags `bramble-v<version>`, then triggers release and opted-in Pages publishing (see [Installation and automatic updates](#installation-and-automatic-updates) and [CI and automatic update publishing](#ci-and-automatic-update-publishing)).
- **Build-time tools and tray libraries:** `pnpm` updates automatically when upstream `package.json` changes `packageManager`; Node.js `24` and the bundled tray libraries are pinned manually in `io.github._0cwa.Bramble.yml`. Build tools (`node`, `pnpm`, `intltool`) are stripped from the finished Flatpak.

## Installation and automatic updates

This repository publishes a signed multi-architecture (`x86_64` and `aarch64`) Flatpak repository at:

<https://0cwa.github.io/bramble-flatpak/>

Add the remote and install Bramble with:

```bash
flatpak remote-add --user --if-not-exists bramble https://0cwa.github.io/bramble-flatpak/bramble.flatpakrepo
flatpak install --user bramble io.github._0cwa.Bramble
```

After installation, normal Flatpak updates discover new Bramble releases from the same signed remote:

```bash
flatpak update --user io.github._0cwa.Bramble
```

The standalone app reference is also available for one-click installation:

```bash
flatpak install --user https://0cwa.github.io/bramble-flatpak/bramble.flatpakref
```

This repository publishes `app/io.github._0cwa.Bramble/x86_64/master` and `app/io.github._0cwa.Bramble/aarch64/master`.

> **Note for early prototype testers:** The earlier experimental app ID `io.github._0cwa.BrambleDev` was renamed to `io.github._0cwa.Bramble` for the community repository. Uninstall any older `BrambleDev` prototype (`flatpak uninstall --user io.github._0cwa.BrambleDev`) before installing `io.github._0cwa.Bramble`.

## Building locally

You can build `io.github._0cwa.Bramble` locally either in the CI container image using Podman, or directly with `org.flatpak.Builder` and the `Justfile` targets.

### Container build (Podman)

Install Podman and run the Flathub GNOME 51 build image from the repository root. The named `bramble-flatpak-build` volume keeps Flatpak's SDK, build state, and OSTree repository between runs, and writes the bundle to `out/bramble.flatpak`.

```bash
mkdir -p out
podman run --rm --privileged \
  -v "$PWD":/src \
  -v "$PWD/out":/out \
  -v bramble-flatpak-build:/build \
  -e FLATPAK_USER_DIR=/build/flatpak \
  ghcr.io/flathub-infra/flatpak-github-actions:gnome-51 \
  sh -euxc '
    cd /src
    flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
    flatpak install --user -y --noninteractive flathub \
      org.gnome.Platform//51 \
      org.gnome.Sdk//51 \
      org.freedesktop.Sdk.Extension.rust-stable//26.08
    python3 prepare.py
    flatpak-builder --user --force-clean --install-deps-from=flathub --disable-rofiles-fuse \
      --state-dir=/build/state --repo=/build/repo \
      /build/builddir io.github._0cwa.Bramble.yml
    flatpak build-bundle /build/repo /out/bramble.flatpak io.github._0cwa.Bramble master \
      --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo
  '
```

`--privileged` is required by the supplied build image for Flatpak's bubblewrap/OSTree setup. To clear cached SDKs and build state, run `podman volume rm bramble-flatpak-build`.

### Host `org.flatpak.Builder` and offline mode

With `org.flatpak.Builder`, Node.js 24, Python 3, Cargo, and `just` installed on your host:

```bash
flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo
flatpak install --user -y --noninteractive flathub \
  org.gnome.Platform//51 \
  org.gnome.Sdk//51 \
  org.freedesktop.Sdk.Extension.rust-stable//26.08

python3 prepare.py
FLATPAK_BUILDER="flatpak run org.flatpak.Builder" just build
```

`just build` runs plain `flatpak-builder` unless `FLATPAK_BUILDER` is set, so a host with a native `flatpak-builder` can omit the variable.

To build completely offline from an existing local Bramble Git checkout and prefilled caches (a populated Cargo cache plus matching `pnpm` or `--pnpm-tarball`), pass `--repo` / `--offline` to `prepare.py` (for example `python3 prepare.py --repo "$HOME/Dev/bramble" --offline`), then run `flatpak-builder` or `just` targets.

## GitHub Pages publishing setup

The `Publish Flatpak Repository to GitHub Pages` workflow builds unsigned `x86_64` and `aarch64` OSTree repositories in separate unprivileged jobs, transfers each as a short-lived artifact (`bramble-ostree-x86_64` and `bramble-ostree-aarch64`), and uses a separate trusted `aggregate` job to validate, sign, and publish only the exact application refs. It generates `repo/`, `bramble.flatpakrepo`, `bramble.flatpakref`, `bramble.gpg`, `bramble-icon.png`, and `index.html` under the Pages site.

Before the first publish:

1. Create a dedicated GPG key for this Flatpak repository. Back up the private key securely; users trust its public key from the generated descriptors and `bramble.gpg`.
2. Add `FLATPAK_GPG_PRIVATE_KEY` as an ASCII-armored GitHub Actions secret.
3. Add `FLATPAK_GPG_KEY_ID` as the signing key ID or fingerprint secret.
4. The Bramble updater uses the default `github.token` to push commits and tags, then explicitly dispatches downstream CI and release workflows. It dispatches Pages only when `PUBLISH_FLATPAK_REPO` is `true`. Optionally add `GH_TOKEN` as a token authorized to push commits and tags; its pushes trigger downstream workflows automatically instead. Set the repository's default branch to `main` so scheduled workflows use the same maintained branch as builds and publishing.
5. Set the public repository variable `PUBLISH_FLATPAK_REPO` to `true` after the signing secrets are ready. Automatic publication is restricted to `refs/heads/main`; manual dispatch is also restricted to that ref.
6. Optionally set `FLATPAK_REPO_URL` to a custom HTTPS Pages site root without the trailing slash or `/repo/`. The workflow appends `/repo/` when it generates repository metadata. To keep the documented URL when the GitHub repository slug is not `bramble-flatpak`, set it to `https://0cwa.github.io/bramble-flatpak`.
7. In repository **Settings → Pages**, set the source to **GitHub Actions**. A branch/folder Pages source will not deploy this workflow's artifact.

Do not rotate or replace the repository signing key casually. Existing clients that trusted the generated `.flatpakrepo` may reject future updates after a key change; plan rotation as a migration while the old key remains available.

The workflow keeps branch-scoped Actions caches for each architecture's unsigned build repository (`repo-x86_64`, `repo-aarch64`) and the final signed repository (`site/repo`). Cache hits preserve OSTree history and static-delta inputs; a cache miss is safe because both current refs are rebuilt. The final repository is not pruned, so reachable update history is not discarded between successful publishes.

## CI and automatic update publishing

- **`Update Bramble` (`.github/workflows/update-bramble.yml`):** Runs hourly (`cron: "23 * * * *"`) and on manual dispatch. `scripts/update-bramble.py` queries `bramble-sh/bramble` releases, filters out drafts, prereleases, and non-desktop tags (`*-chromium`, `*-firefox`, `*-android`), selects the highest stable `*-desktop` semver release, resolves the exact 40-character commit SHA from the Git tag, checks `packageManager` (`pnpm@...`) in `package.json`, and updates `bramble-release.json`, `io.github._0cwa.Bramble.metainfo.xml`, and (when `pnpm` changes) `io.github._0cwa.Bramble.yml`. Any candidate change must pass `tests/check-publication.sh source`, full `x86_64` and `aarch64` Flatpak builds, and `tests/check-publication.sh installed` before `publish` atomically pushes to `main` (compare-and-swap via `--force-with-lease="refs/heads/main:$BASE_SHA"`, using `--allow-empty` if recreating a missing tag for unchanged inputs) and tags `bramble-v<version>`, then reconciles `release.yml`, `build.yml`, and (when `PUBLISH_FLATPAK_REPO=true`) `pages-flatpak-repo.yml`.
- **`CI Build Flatpak` (`.github/workflows/build.yml`):** Builds and verifies both `x86_64` and `aarch64` bundles on pushes to `main`, pull requests, and manual dispatches.
- **`Release Flatpak` (`.github/workflows/release.yml`):** Triggers on `v*` and `bramble-v*` tags (or manual dispatch with `tag`), verifies pinned inputs and both architecture bundles, and publishes `bramble-x86_64.flatpak`, `bramble-aarch64.flatpak`, `.sha256`, `.verification.txt`, and `SHA256SUMS` to the GitHub Release.
- **`Publish Flatpak Repository to GitHub Pages` (`.github/workflows/pages-flatpak-repo.yml`):** Trust-separated `build` → `aggregate` → `deploy` pipeline publishing signed `x86_64` and `aarch64` OSTree refs to GitHub Pages.
- **`Validate Pages artifact handoff (unsigned)` (`.github/workflows/pages-artifact-handoff-test.yml`):** Round-trips unsigned `x86_64` and `aarch64` fixture artifacts and runs `scripts/check-pages-artifact-contract.py` whenever the Pages workflow or contract checker changes.

## License

The downstream patcher and packaging adaptations for Bramble are licensed under `GPL-3.0-only`. See [COPYING.Bramble](COPYING.Bramble).
