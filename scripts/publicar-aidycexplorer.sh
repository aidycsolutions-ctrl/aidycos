#!/usr/bin/env bash
# Publica packaging/aidycexplorer en github.com/aidycsolutions-ctrl/aidycexplorer.
#
# El código de AidyCExplorer vive SOLO en AidyCOS/packaging/aidycexplorer. Este
# script copia esa carpeta (lo que esté commiteado) al repo público
# `aidycexplorer` y crea una release con el .deb y el .tar.gz para instalar en
# PCs sin AidyCOS.
#
#   scripts/publicar-aidycexplorer.sh            # sube código + release de la versión actual
#   scripts/publicar-aidycexplorer.sh --sin-release
#
# Antes de publicar una versión nueva, sube __version__ en
# packaging/aidycexplorer/aidycexplorer/__init__.py y haz commit.
set -euo pipefail

REPO="aidycsolutions-ctrl/aidycexplorer"
PREFIX="packaging/aidycexplorer"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RELEASE=1
FORCE=""

for arg in "$@"; do
  case "$arg" in
    --sin-release) RELEASE=0 ;;
    --force) FORCE="--force" ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
  esac
done

cd "$ROOT"
if [[ -n "$(git status --porcelain -- "$PREFIX")" ]]; then
  echo "Hay cambios sin commit en $PREFIX. Haz commit primero (lo que se publica es lo commiteado)." >&2
  exit 1
fi

VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$PREFIX/aidycexplorer/__init__.py")"
[[ -n "$VERSION" ]] || { echo "No encontré __version__." >&2; exit 1; }

echo "==> Separando $PREFIX (AidyCExplorer $VERSION)…"
SPLIT="$(git subtree split -q --prefix="$PREFIX" HEAD)"

echo "==> Subiendo a github.com/$REPO (main)…"
git push $FORCE "https://github.com/${REPO}.git" "${SPLIT}:refs/heads/main"

if [[ "$RELEASE" != 1 ]]; then
  echo "Código publicado (sin release)."
  exit 0
fi

if gh release view "v${VERSION}" --repo "$REPO" >/dev/null 2>&1; then
  echo "La release v${VERSION} ya existe: código subido, release sin cambios."
  echo "Para una release nueva, sube __version__ en $PREFIX/aidycexplorer/__init__.py."
  exit 0
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/src"
git archive "$SPLIT" | tar -x -C "$WORK/src"
bash "$WORK/src/build-dist.sh" >/dev/null

NOTES="$(git log -1 --format=%B "$SPLIT" | sed '/^Co-Authored-By:/d')

**Instalar o actualizar (cualquier Linux):**
\`\`\`bash
curl -fsSL https://raw.githubusercontent.com/${REPO}/main/install.sh | bash
\`\`\`
**Debian / Ubuntu:** descarga \`aidycexplorer_${VERSION}_all.deb\` y ejecuta \`sudo apt install ./aidycexplorer_${VERSION}_all.deb\`.
**Otro Linux sin internet en el equipo:** descarga \`aidycexplorer-${VERSION}.tar.gz\`, descomprímelo y ejecuta \`./install.sh\`."

echo "==> Creando release v${VERSION}…"
gh release create "v${VERSION}" --repo "$REPO" --target main \
  --title "AidyCExplorer ${VERSION}" --notes "$NOTES" \
  "$WORK/src/dist/aidycexplorer_${VERSION}_all.deb" \
  "$WORK/src/dist/aidycexplorer-${VERSION}.tar.gz"
