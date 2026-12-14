#!/usr/bin/env bash
# Construye dist/aidyship_<versión>_all.deb (Debian/Ubuntu).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
VERSION="$(python3 -c "import re,sys; print(re.search(r'__version__ = \"([^\"]+)\"', open(sys.argv[1]).read()).group(1))" "$ROOT/aidyship/__init__.py")"
OUT="$ROOT/dist"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
chmod 0755 "$STAGE"

install -d "$STAGE/DEBIAN" "$STAGE/opt/aidyc/aidyship/aidyship" "$STAGE/usr/bin" \
  "$STAGE/usr/share/applications" "$STAGE/usr/share/pixmaps" "$STAGE/usr/share/doc/aidyship"
install -m 0644 "$ROOT"/aidyship/*.py "$STAGE/opt/aidyc/aidyship/aidyship/"
install -m 0644 "$ROOT/aidyship.png" "$STAGE/opt/aidyc/aidyship/aidyship.png"
install -m 0644 "$ROOT/aidyship.png" "$STAGE/usr/share/pixmaps/aidyship.png"
install -m 0644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/aidyship/copyright"
sed "s|/usr/local/bin/aidyship|/usr/bin/aidyship|g" "$ROOT/aidyship.desktop" \
  >"$STAGE/usr/share/applications/aidyship.desktop"
for size in 16 24 32 48 64 128 256 512; do
  install -D -m 0644 "$ROOT/icons/aidyship-${size}.png" \
    "$STAGE/usr/share/icons/hicolor/${size}x${size}/apps/aidyship.png"
done
cat >"$STAGE/usr/bin/aidyship" <<'EOF'
#!/bin/sh
set -eu
export PYTHONPATH=/opt/aidyc/aidyship${PYTHONPATH:+:$PYTHONPATH}
exec python3 -m aidyship "$@"
EOF
chmod 0755 "$STAGE/usr/bin/aidyship"

cat >"$STAGE/DEBIAN/control" <<EOF
Package: aidyship
Version: ${VERSION}
Section: devel
Priority: optional
Architecture: all
Depends: python3, python3-gi, gir1.2-gtk-3.0, git
Recommends: gh, libnotify-bin
Maintainer: AidyC Solutions <noreply@github.com>
Homepage: https://github.com/aidycsolutions-ctrl/aidyship
Description: Commit y push rápido a GitHub con interfaz GTK
 AidyShip permite marcar cambios, escribir un mensaje y hacer commit/push
 a GitHub desde una ventana, usando la sesión de GitHub CLI (gh) de cada usuario.
EOF
cat >"$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

mkdir -p "$OUT"
fakeroot dpkg-deb --build "$STAGE" "$OUT/aidyship_${VERSION}_all.deb"
echo "$OUT/aidyship_${VERSION}_all.deb"
