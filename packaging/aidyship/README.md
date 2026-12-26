# AidyShip

Commit y push rápido a GitHub desde una ventana. Cada usuario conecta **su** cuenta con GitHub CLI (`gh`).
Funciona en cualquier Linux con GTK 3: **no necesitas AidyCOS**.

![AidyShip](aidyship.png)

## Instalar

### Opción 1 — una línea (cualquier distro)

```bash
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidyship/main/install.sh | bash
```

Instala las dependencias (`git`, `gh`, GTK 3 + PyGObject) con el gestor de tu distro
(apt, dnf, pacman o zypper) y deja AidyShip en tu usuario (`~/.local`), con su icono en el menú.

- Para todo el sistema: `... | bash -s -- --system`
- Sin tocar dependencias: `... | bash -s -- --no-deps`

### Opción 2 — paquete .deb (Debian / Ubuntu / Mint)

Descarga `aidyship_<versión>_all.deb` de la página de
[Releases](https://github.com/aidycsolutions-ctrl/aidyship/releases/latest) e instálalo:

```bash
sudo apt install ./aidyship_*_all.deb
```

> Si tu versión de Debian/Ubuntu no trae el paquete `gh`, instálalo desde https://cli.github.com.

### Opción 3 — desde el código

```bash
git clone https://github.com/aidycsolutions-ctrl/aidyship.git
cd aidyship
./install.sh
```

## Primer uso

1. Abre **AidyShip** desde el menú (o `aidyship ui`).
2. Pulsa **Conectar GitHub** (o `aidyship login`) y completa el login en el navegador.
3. Añade tus repos favoritos.
4. Marca los cambios → escribe el mensaje → **Commit** o **Commit + Push**.

## Comandos

```bash
aidyship ui                    # ventana gráfica
aidyship status                # ¿hay sesión GitHub?
aidyship login | logout
aidyship repo .                # estado git de una carpeta
aidyship add-favorite /ruta/al/repo
aidyship publish -m "mensaje" [ruta]
aidyship espacio [ruta]         # espacio de artifacts en GitHub
aidyship espacio --limpiar     # borrar los más viejos para que quepa otra compilación
```

## Para quien desarrolla AidyShip

El código vive **solo** en el repo de AidyCOS, en `packaging/aidyship`.
Este repo (`aidyship`) es una copia que se publica desde allí; no lo edites a mano.

```bash
scripts/actualizar-aidyship.sh   # reinstala en este PC desde AidyCOS
scripts/publicar-aidyship.sh     # sube a github.com/aidycsolutions-ctrl/aidyship + release
```

Para una release nueva, sube `__version__` en `aidyship/__init__.py`, haz commit y publica.
Para el `.deb` a mano: `./build-deb.sh` (deja el paquete en `dist/`).

## Dónde se instala

| Ruta | Rol |
|------|-----|
| `/opt/aidyc/aidyship/` | Código (instalación de sistema, `.deb` o AidyCOS) |
| `~/.local/share/aidyship/` | Código (instalación de usuario) |
| `/usr/local/bin/aidyship` o `~/.local/bin/aidyship` | Comando |
| `~/.config/aidyship/config.json` | Favoritos |

En AidyCOS el atajo es `Super+G`.

## Desinstalar

```bash
./uninstall.sh          # o: sudo apt remove aidyship  (si usaste el .deb)
```

Tu configuración (`~/.config/aidyship/config.json`) y tu sesión de `gh` se conservan.

## Requisitos

- Python 3.10+
- `git` y `gh` (GitHub CLI)
- GTK 3 + PyGObject (`python3-gi`, `gir1.2-gtk-3.0` en Debian/Ubuntu)

## Licencia

MIT
