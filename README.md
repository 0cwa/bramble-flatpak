# Bramble Flatpak

An experimental x86_64 package for Bramble's local vault. It builds Bramble
`0.22.0-desktop` from source commit `9ca9e1c4e131680cf8be1487f20bac3caf77da72`.
Flatpak manages updates. The package runs offline with its own app data directory.
Device sync, cloud backup, browser integration, and login autostart are outside
this build's scope.

## Build from local inputs

Use Flatpak Builder, GNOME Platform and SDK 51, and the SDK's matching
`org.freedesktop.Sdk.Extension.rust-stable`. Preparation uses Python 3, Git,
tar, Cargo, and pnpm 10.33.0 running on a compatible host Node.js. The build
uses Node.js 24.22.3 and the Rust compiler supplied by the Flatpak SDK extension.

Prepare these inputs before starting the offline build.

- A local Bramble Git checkout containing the pinned source commit.
- A Cargo home prefilled for `clients/desktop/src-tauri/Cargo.lock` and a pnpm
  store prefilled for the pinned source's `pnpm-lock.yaml` on x86_64. Populate
  the caches while online from a checkout of that commit with
  `cargo fetch --locked --manifest-path clients/desktop/src-tauri/Cargo.toml`
  and `pnpm --store-dir "$pnpm_cache" fetch --frozen-lockfile`. Use the same
  store base directory for `--pnpm-store-seed`.
- A directory with the archives below. Save each under the listed filename.
  The preparation script checks their SHA-256 hashes against the manifest.

| Filename | Download |
| --- | --- |
| `node-v24.22.3-linux-x64.tar.xz` | [Node.js](https://nodejs.org/dist/v24.22.3/node-v24.22.3-linux-x64.tar.xz) |
| `pnpm-10.33.0.tgz` | [npm registry](https://registry.npmjs.org/pnpm/-/pnpm-10.33.0.tgz) |
| `intltool-0.51.0.tar.gz` | [Launchpad](https://launchpad.net/intltool/trunk/0.51.0/+download/intltool-0.51.0.tar.gz), [Ubuntu mirror](https://archive.ubuntu.com/ubuntu/pool/main/i/intltool/intltool_0.51.0.orig.tar.gz) |
| `libdbusmenu-16.04.0.tar.gz` | [Launchpad](https://launchpad.net/libdbusmenu/16.04/16.04.0/+download/libdbusmenu-16.04.0.tar.gz) |
| `ayatana-ido-0.10.4.tar.gz` | [Ayatana Indicators](https://codeload.github.com/AyatanaIndicators/ayatana-ido/tar.gz/refs/tags/0.10.4) |
| `libayatana-indicator-0.9.5.tar.gz` | [Ayatana Indicators](https://codeload.github.com/AyatanaIndicators/libayatana-indicator/tar.gz/refs/tags/0.9.5) |
| `libayatana-appindicator-0.6.1.tar.gz` | [Ayatana Indicators](https://codeload.github.com/AyatanaIndicators/libayatana-appindicator/tar.gz/refs/tags/0.6.1) |

From the root of this packaging repo, set the input paths and use an empty
staging directory.

```sh
bramble_src="$HOME/Dev/bramble"
archive_dir=/path/to/pinned-archives
cargo_cache=/path/to/cargo-home
pnpm_cache=/path/to/pnpm-store
work="$HOME/agent-scratch/bramble/flatpak-build"
stage="$work/staging"

mkdir -p "$stage/tarballs"
cp io.github._0cwa.BrambleDev.yml "$stage/"
cp "$archive_dir"/* "$stage/tarballs/"
python3 prepare.py \
  --repo "$bramble_src" \
  --staging "$stage" \
  --cargo-home "$cargo_cache" \
  --pnpm-store-seed "$pnpm_cache"

flatpak run --filesystem="$work":rw org.flatpak.Builder --force-clean \
  --repo="$work/repo" \
  --state-dir="$work/state" \
  "$work/build" "$stage/io.github._0cwa.BrambleDev.yml"
```

The build runs pnpm frozen and offline, compiles the Vite frontend, and embeds it
in the release binary with Cargo locked and offline. Local inputs can be reused
for subsequent builds.

## Install the local export

With GNOME Platform 51 installed, add the unsigned development export as a
local Flatpak remote.

```sh
flatpak remote-add --user --no-gpg-verify bramble-local "file://$work/repo"
flatpak install --user --no-deps --no-related bramble-local io.github._0cwa.BrambleDev
flatpak run --user io.github._0cwa.BrambleDev
```

## Bramble source license

The patcher uses excerpts from the pinned Bramble source, which is licensed
under GPL-3.0-only. [Bramble license](COPYING.Bramble)
