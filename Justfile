prepare:
    python3 prepare.py --staging .

build:
    flatpak-builder --force-clean --install-deps-from=flathub --repo=repo builddir io.github._0cwa.Bramble.yml

build-bundle:
    flatpak build-bundle repo bramble.flatpak io.github._0cwa.Bramble --runtime-repo=https://flathub.org/repo/flathub.flatpakrepo

check:
    desktop-file-validate io.github._0cwa.Bramble.desktop
    appstreamcli validate --no-net --pedantic io.github._0cwa.Bramble.metainfo.xml
    python3 -m py_compile prepare.py patches/apply.py
