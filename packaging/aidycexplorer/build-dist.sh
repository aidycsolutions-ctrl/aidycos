#!/usr/bin/env bash
# Construye los paquetes para distribuir AidyCExplorer fuera de AidyCOS:
#
#   dist/aidycexplorer_<versión>_all.deb   Debian, Ubuntu, Mint… (sudo apt install ./archivo.deb)
#   dist/aidycexplorer-<versión>.tar.gz    cualquier Linux (descomprimir y ./install.sh)
#
# Uso: ./build-dist.sh [--deb-only | --tar-only]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
VERSION="$(python3 -c "import re,sys; print(re.search(r'__version__ = \"([^\"]+)\"', open(sys.argv[1]).read()).group(1))" "$ROOT/aidycexplorer/__init__.py")"
OUT="$ROOT/dist"
BUILD_DEB=1
BUILD_TAR=1
case "${1:-}" in
  --deb-only) BUILD_TAR=0 ;;
  --tar-only) BUILD_DEB=0 ;;
  "") ;;
  -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
  *) echo "Opción desconocida: $1" >&2; exit 2 ;;
esac
mkdir -p "$OUT"

# Archivos del programa (sin cachés ni la imagen fuente de los iconos).
APP_FILES=(aidycexplorer.desktop aidycexplorer.png LICENSE README.md install.sh uninstall.sh)

build_deb() {
  command -v dpkg-deb >/dev/null || { echo "Falta dpkg-deb (paquete dpkg)." >&2; exit 1; }
  local stage
  stage="$(mktemp -d)"
  trap 'rm -rf "$stage"' RETURN
  chmod 0755 "$stage"

  install -d "$stage/DEBIAN" "$stage/opt/aidyc/aidycexplorer/aidycexplorer" "$stage/usr/bin" \
    "$stage/usr/share/applications" "$stage/usr/share/pixmaps" "$stage/usr/share/doc/aidycexplorer"
  install -m 0644 "$ROOT"/aidycexplorer/*.py "$stage/opt/aidyc/aidycexplorer/aidycexplorer/"
  install -m 0644 "$ROOT/aidycexplorer.png" "$stage/opt/aidyc/aidycexplorer/aidycexplorer.png"
  install -m 0644 "$ROOT/aidycexplorer.png" "$stage/usr/share/pixmaps/aidycexplorer.png"
  install -m 0644 "$ROOT/aidycexplorer.desktop" "$stage/usr/share/applications/aidycexplorer.desktop"
  install -m 0644 "$ROOT/README.md" "$stage/usr/share/doc/aidycexplorer/README.md"
  install -m 0644 "$ROOT/LICENSE" "$stage/usr/share/doc/aidycexplorer/copyright"
  printf 'aidycexplorer (%s) stable; urgency=low\n\n  * Versión %s.\n\n -- AidyC Solutions <noreply@github.com>  %s\n' \
    "$VERSION" "$VERSION" "$(LC_ALL=C date -R)" | gzip -9n >"$stage/usr/share/doc/aidycexplorer/changelog.gz"
  chmod 0644 "$stage/usr/share/doc/aidycexplorer/changelog.gz"
  for size in 16 24 32 48 64 128 256 512; do
    install -D -m 0644 "$ROOT/icons/aidycexplorer-${size}.png" \
      "$stage/usr/share/icons/hicolor/${size}x${size}/apps/aidycexplorer.png"
  done
  cat >"$stage/usr/bin/aidycexplorer" <<'EOF'
#!/bin/sh
set -eu
export PYTHONPATH=/opt/aidyc/aidycexplorer${PYTHONPATH:+:$PYTHONPATH}
exec python3 -m aidycexplorer "$@"
EOF
  chmod 0755 "$stage/usr/bin/aidycexplorer"

  local installed_kb
  installed_kb="$(du -sk "$stage" | cut -f1)"
  cat >"$stage/DEBIAN/control" <<EOF
Package: aidycexplorer
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: all
Installed-Size: ${installed_kb}
Depends: python3 (>= 3.9), python3-gi, gir1.2-gtk-3.0
Recommends: gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-gtk3, gstreamer1.0-plugins-good, libarchive-tools, 7zip | p7zip-full, adwaita-icon-theme
Suggests: gstreamer1.0-libav
Maintainer: AidyC Solutions <noreply@github.com>
Description: Explorador de archivos ligero y moderno (GTK 3)
 AidyCExplorer es un explorador de archivos pensado para equipos modestos:
 barra de ruta con migas, vista de lista o iconos, panel de detalles con
 previsualización, tamaño de carpetas calculado en segundo plano, papelera,
 arrastrar y soltar, copiar y pegar con otras aplicaciones y un reproductor
 de audio y video integrado (con GStreamer).
EOF
  cat >"$stage/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
EOF
  cp "$stage/DEBIAN/postinst" "$stage/DEBIAN/postrm"
  chmod 0755 "$stage/DEBIAN/postinst" "$stage/DEBIAN/postrm"

  local deb="$OUT/aidycexplorer_${VERSION}_all.deb"
  if command -v fakeroot >/dev/null; then
    fakeroot dpkg-deb --build "$stage" "$deb" >/dev/null
  else
    dpkg-deb --root-owner-group --build "$stage" "$deb" >/dev/null
  fi
  echo "$deb"
}

build_tar() {
  local stage name="aidycexplorer-${VERSION}"
  stage="$(mktemp -d)"
  trap 'rm -rf "$stage"' RETURN
  install -d "$stage/$name/aidycexplorer" "$stage/$name/icons"
  install -m 0644 "$ROOT"/aidycexplorer/*.py "$stage/$name/aidycexplorer/"
  for file in "${APP_FILES[@]}"; do
    install -m 0644 "$ROOT/$file" "$stage/$name/$file"
  done
  chmod 0755 "$stage/$name/install.sh" "$stage/$name/uninstall.sh"
  install -m 0644 "$ROOT"/icons/aidycexplorer-*.png "$stage/$name/icons/"
  local tarball="$OUT/${name}.tar.gz"
  tar -C "$stage" --owner=0 --group=0 --sort=name -czf "$tarball" "$name"
  echo "$tarball"
}

[[ "$BUILD_DEB" == 1 ]] && build_deb
[[ "$BUILD_TAR" == 1 ]] && build_tar
exit 0
