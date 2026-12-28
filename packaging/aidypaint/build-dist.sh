#!/usr/bin/env bash
# Construye los paquetes para distribuir AidyPaint fuera de AidyCOS:
#
#   dist/aidypaint_<versión>_all.deb   Debian, Ubuntu, Mint… (sudo apt install ./archivo.deb)
#   dist/aidypaint-<versión>.tar.gz    cualquier Linux (descomprimir y ./install.sh)
#
# Uso: ./build-dist.sh [--deb-only | --tar-only]     OUT=carpeta cambia el destino
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/aidypaint/__init__.py")"
[[ -n "$VERSION" ]] || { echo "No se pudo leer la versión." >&2; exit 1; }
OUT="${OUT:-$ROOT/dist}"
BUILD_DEB=1
BUILD_TAR=1
case "${1:-}" in
  --deb-only) BUILD_TAR=0 ;;
  --tar-only) BUILD_DEB=0 ;;
  "") ;;
  -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
  *) echo "Opción desconocida: $1" >&2; exit 2 ;;
esac
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

build_deb() {
  command -v dpkg-deb >/dev/null || { echo "Falta dpkg-deb (paquete dpkg)." >&2; exit 1; }
  local stage="$WORK/deb" doc size entry
  doc="$stage/usr/share/doc/aidypaint"
  install -d -m 0755 "$stage" "$stage/DEBIAN" "$stage/opt/aidyc/aidypaint/aidypaint" "$stage/usr/bin" \
    "$stage/usr/share/applications" "$stage/usr/share/pixmaps" "$doc"
  install -m 0644 "$ROOT"/aidypaint/*.py "$stage/opt/aidyc/aidypaint/aidypaint/"
  install -m 0644 "$ROOT/aidypaint.png" "$stage/opt/aidyc/aidypaint/aidypaint.png"
  install -m 0644 "$ROOT/aidypaint.png" "$stage/usr/share/pixmaps/aidypaint.png"
  for entry in aidypaint.desktop aidypaint-visor.desktop; do
    install -m 0644 "$ROOT/$entry" "$stage/usr/share/applications/$entry"
  done
  install -m 0644 "$ROOT/README.md" "$doc/README.md"
  install -m 0644 "$ROOT/LICENSE" "$doc/copyright"
  printf 'aidypaint (%s) stable; urgency=low\n\n  * Versión %s.\n\n -- AidyC Solutions <noreply@github.com>  %s\n' \
    "$VERSION" "$VERSION" "$(LC_ALL=C date -R)" | gzip -9n >"$doc/changelog.gz"
  chmod 0644 "$doc/changelog.gz"
  for size in 16 24 32 48 64 128 256 512; do
    install -D -m 0644 "$ROOT/icons/aidypaint-${size}.png" \
      "$stage/usr/share/icons/hicolor/${size}x${size}/apps/aidypaint.png"
  done
  cat >"$stage/usr/bin/aidypaint" <<'EOF'
#!/bin/sh
set -eu
export PYTHONPATH="/opt/aidyc/aidypaint${PYTHONPATH:+:$PYTHONPATH}"
# No importar .py sueltos de la carpeta desde la que se abre (Python 3.11+).
export PYTHONSAFEPATH=1
exec python3 -m aidypaint "$@"
EOF
  chmod 0755 "$stage/usr/bin/aidypaint"

  cat >"$stage/DEBIAN/control" <<EOF
Package: aidypaint
Version: ${VERSION}
Section: graphics
Priority: optional
Architecture: all
Installed-Size: $(du -sk "$stage" | cut -f1)
Depends: python3 (>= 3.9), python3-gi, python3-gi-cairo, python3-cairo, gir1.2-gtk-3.0
Recommends: python3-pil, librsvg2-common, adwaita-icon-theme
Maintainer: AidyC Solutions <noreply@github.com>
Homepage: https://github.com/aidycsolutions-ctrl/aidypaint
Description: Visor de imágenes y editor de dibujo ligero (GTK 3)
 AidyPaint abre las imágenes en un visor rápido, con zoom y paso entre las
 de la carpeta, y las edita con capas, pinceles, formas y texto. Recorta en
 cuadrado, 16:9, 9:16 y otras proporciones, enseña a dibujar paso a paso y
 crea animaciones.
EOF
  cat >"$stage/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
EOF
  cat >"$stage/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
# Python deja aquí sus cachés cuando lo abre root.
rm -rf /opt/aidyc/aidypaint/aidypaint/__pycache__
EOF
  cp "$stage/DEBIAN/postinst" "$stage/DEBIAN/postrm"
  chmod 0755 "$stage"/DEBIAN/{postinst,prerm,postrm}

  local deb="$OUT/aidypaint_${VERSION}_all.deb"
  dpkg-deb --root-owner-group --build "$stage" "$deb" >/dev/null
  echo "$deb"
}

build_tar() {
  local name="aidypaint-${VERSION}"
  local stage="$WORK/$name" file
  install -d -m 0755 "$stage/aidypaint" "$stage/icons"
  install -m 0644 "$ROOT"/aidypaint/*.py "$stage/aidypaint/"
  install -m 0644 "$ROOT"/icons/aidypaint-*.png "$stage/icons/"
  for file in aidypaint.desktop aidypaint-visor.desktop aidypaint.png LICENSE README.md; do
    install -m 0644 "$ROOT/$file" "$stage/$file"
  done
  install -m 0755 "$ROOT/install.sh" "$ROOT/uninstall.sh" "$stage/"
  local tarball="$OUT/${name}.tar.gz"
  tar -C "$WORK" --owner=0 --group=0 --sort=name -czf "$tarball" "$name"
  echo "$tarball"
}

[[ "$BUILD_DEB" == 0 ]] || build_deb
[[ "$BUILD_TAR" == 0 ]] || build_tar
