#!/usr/bin/env bash
# Publica packaging/aidypaint en github.com/aidycsolutions-ctrl/aidypaint.
#
# El código de AidyPaint vive SOLO en AidyCOS/packaging/aidypaint. Este script
# copia los archivos actuales de esa carpeta al repo público, como un commit
# nuevo, y crea una release con el .deb y el .tar.gz.
#
#   scripts/publicar-aidypaint.sh -m "Qué cambió"     # código + release de la versión actual
#   scripts/publicar-aidypaint.sh -m "…" --sin-release
#   scripts/publicar-aidypaint.sh -m "…" --ensayo     # muestra qué subiría, sin subir nada
#
# Para una release nueva, sube antes __version__ en packaging/aidypaint/aidypaint/__init__.py.
set -euo pipefail

REPO="aidycsolutions-ctrl/aidypaint"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/packaging/aidypaint"
RELEASE=1
DRY=0
MESSAGE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    -m) MESSAGE="${2:?falta el texto de -m}"; shift ;;
    --sin-release) RELEASE=0 ;;
    --ensayo) DRY=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; exit 2 ;;
  esac
  shift
done
[[ -n "$MESSAGE" ]] || { echo 'Di qué cambió: -m "…"' >&2; exit 2; }

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$SRC/aidypaint/__init__.py")"
[[ -n "$VERSION" ]] || { echo "No encontré __version__." >&2; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
git clone -q "https://github.com/${REPO}.git" "$WORK/repo"
git -C "$WORK/repo" symbolic-ref HEAD refs/heads/main

# Reemplazar todo: así también desaparece lo que se borró aquí.
find "$WORK/repo" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
(cd "$SRC" && git ls-files -z --cached --others --exclude-standard \
  | while IFS= read -r -d '' file; do [[ ! -e "$file" ]] || printf '%s\0' "$file"; done \
  | tar --null -T - -cf -) | tar -x -C "$WORK/repo"

cd "$WORK/repo"
git add -A
git status --short
if [[ "$DRY" == 1 ]]; then
  echo "Ensayo: no se subió nada (AidyPaint $VERSION)."
  exit 0
fi
if git diff --cached --quiet; then
  echo "El código publicado ya está al día."
else
  git -c user.name="$(git -C "$ROOT" config user.name)" -c user.email="$(git -C "$ROOT" config user.email)" \
    commit -q -m "$MESSAGE"
  echo "==> Subiendo a github.com/$REPO (main)…"
  git push -q origin HEAD:refs/heads/main
fi

[[ "$RELEASE" == 1 ]] || { echo "Código publicado (sin release)."; exit 0; }
if gh release view "v${VERSION}" --repo "$REPO" >/dev/null 2>&1; then
  echo "La release v${VERSION} ya existe: queda sin cambios. Para otra, sube __version__."
  exit 0
fi

OUT="$WORK/dist" ./build-dist.sh >/dev/null
NOTES="$(sed '/^Co-Authored-By:/d' <<<"$MESSAGE")

**Instalar o actualizar (cualquier Linux):**
\`\`\`bash
curl -fsSL https://raw.githubusercontent.com/${REPO}/main/install.sh | bash
\`\`\`
**Debian / Ubuntu / Mint:** descarga \`aidypaint_${VERSION}_all.deb\` y ejecuta \`sudo apt install ./aidypaint_${VERSION}_all.deb\`.
**Otros Linux:** descarga \`aidypaint-${VERSION}.tar.gz\`, descomprímelo y ejecuta \`./install.sh\`."
echo "==> Creando release v${VERSION}…"
gh release create "v${VERSION}" --repo "$REPO" --target "$(git rev-parse HEAD)" \
  --title "AidyPaint ${VERSION}" --notes "$NOTES" \
  "$WORK/dist/aidypaint_${VERSION}_all.deb" "$WORK/dist/aidypaint-${VERSION}.tar.gz"
