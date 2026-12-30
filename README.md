# AidyCOS

AidyCOS adapta una instalación Linux existente al perfil de escritorio del proyecto, sin construir una ISO. El primer perfil automático es Debian 13; Arch, Ubuntu y Fedora están previstos en la arquitectura, pero todavía no tienen un instalador de perfil.

## Estado

La versión inicial prepara Debian 13 con Hyprland, SDDM, Wayland, NetworkManager, PipeWire, UPower, Firefox ESR, utilidades y Jugoo. AidyCOS migra el Wi-Fi del instalador (ifupdown) a NetworkManager y, tras el arranque, recupera el adaptador si ifupdown lo dejó bloqueado. La barra de Jugoo incluye los indicadores de Wi-Fi/red, Bluetooth, volumen y batería (la batería se oculta cuando el equipo no tiene una); `Super+Space` abre el cajón de aplicaciones. El panel de Bluetooth (clic en el icono) permite activar/desactivar el adaptador, buscar, emparejar, conectar, desconectar y olvidar dispositivos vía BlueZ. El escritorio usa `swaybg` con el fondo AidyCOS (cambiable en **Configuración → Tema → Escritorio**). Los iconos del escritorio se activan al instalar (AidyChat, Firefox, AidyCExplorer, Terminal, Instalar paquetes y OnlyOffice) y se gestionan en **Accesos directos**. Synaptic y Flatpak/Flathub permiten instalar OnlyOffice u otras apps; el icono **OnlyOffice** las descarga desde Flathub la primera vez. La página **Atajos** muestra y gestiona atajos de teclado. **Configuración → Impresoras** lista las impresoras CUPS (predeterminada, activar/desactivar, vaciar cola), exporta/importa un catálogo JSON para otros PCs AidyCOS y abre el gestor del sistema; también aparece **Gestor de impresoras** en el menú de aplicaciones. `Alt+F4` abre el menú de apagado de la barra. En la barra, la cuadrícula abre el cajón de aplicaciones (`Super+Space`) y el **+** del dock sirve para anclar; Print abre la captura, que permite tomar una imagen o grabar un video de pantalla completa o una región, con audio opcional y la cámara en un círculo flotante si hay una webcam. La cámara se puede arrastrar durante la grabación. También instala AidyChat, una aplicación GTK nativa con acceso e icono en el escritorio (`Super+C` queda para Cursor). Incluye **AidyShip** (`Super+G`): commit/push rápido a GitHub con sesión `gh` por usuario. Incluye **AidyShare**: respaldo sencillo a AidyCShare del negocio con login AidyC (puente mientras se organiza AidyCloud). Incluye **Calculadora** (`Super+K`): aritmética con porcentajes de calculadora (`200+10%` = 220), memoria, historial y funciones científicas en grados o radianes. Incluye **Reloj**: alarmas (una vez o por días), cronómetro con vueltas y varios temporizadores; siguen corriendo con la ventana cerrada y también se piden por voz con `Super+I` («pon un temporizador de cinco minutos», «inicia el cronómetro», «despiértame a las seis»). Incluye **AidyCExplorer** (`Super+E`): explorador de archivos del perfil, con papelera, copiar y pegar. Las carpetas se abren con él en cada equipo donde se aplica el perfil. Como Jugoo, vive en su propio repositorio ([aidycsolutions-ctrl/aidycexplorer](https://github.com/aidycsolutions-ctrl/aidycexplorer)): el perfil instala su última release, ya compilada, al instalar y al actualizar, y `aidycos-update` avisa cuando hay una versión nueva (`AIDYCOS_AIDYCEXPLORER_REF=<etiqueta>` elige otra; `AIDYCOS_AIDYCEXPLORER_SOURCE=<carpeta>` instala una copia local). Igual **AidyCPaint** ([aidycsolutions-ctrl/aidypaint](https://github.com/aidycsolutions-ctrl/aidypaint)): dibujo, visor y recorte de imágenes (`AIDYCOS_AIDYPAINT_SOURCE=<carpeta>` instala una copia local). El perfil conserva los ajustes de GRUB y `cups-browsed` usados en AidyC-OS.


El perfil instala también la acción **Cambiar etiqueta de la USB…** dentro de Nemo, para cambiar la etiqueta de memorias USB sin formatearlas. El explorador del menú es solo **AidyCExplorer** (`Super+E`); no se instala un segundo lanzador. AidyCOS instala Nemo y sus utilidades mediante el módulo del perfil, y registra las imágenes XDG de usuario en GTK para que Explorer aparezca con su icono en el cajón de aplicaciones.

La instalación agrega fuentes oficiales de Debian solo cuando faltan paquetes esenciales, y usa `trixie-backports` para Hyprland. Selecciona SDDM como pantalla de acceso para que el usuario pueda iniciar Hyprland y Jugoo; guarda el nombre del gestor anterior en `/var/lib/aidycos/previous-display-manager`. Mantiene el usuario, la contraseña y el autologin existentes (no configura autologin). Hace una copia de la configuración Hyprland antes de añadir sus ajustes.

NumLock se activa en SDDM y en Hyprland (`numlock_by_default` en `hyprland.conf`/`aidycos.conf`, más `aidycos-numlock` al entrar por si el teclado llega tarde). SDDM muestra el logo AidyCOS y el formulario de acceso en todas las pantallas; el teclado virtual de accesibilidad queda apagado por defecto. Hyprland queda como sesión para elegir en el primer inicio. Si se necesita el teclado virtual, se puede habilitar expresamente en `/etc/sddm.conf.d/99-aidycos.conf` cambiando `InputMethod=` por `InputMethod=qtvirtualkeyboard`. `aidylink init --name NOMBRE --team EQUIPO` configura el daemon de usuario para que mantenga las notificaciones activas con la ventana cerrada; al hacer clic en una notificación, se abre el chat. GRUB no muestra el menú durante el arranque normal, fuerza salida gráfica (`gfxterm`) con una lista de resoluciones de respaldo y pasa opciones silenciosas al kernel; si al aplicar el perfil hay un monitor externo conectado, su resolución va primero en `GRUB_GFXMODE` (`aidycos-boot-gfxmode`). El perfil escribe `/etc/default/grub.d/zz-aidycos.cfg` y desactiva drop-ins legados de AidyC para que el logo y `quiet splash` queden fijos en cada actualización (`packaging/boot/apply-aidycos-boot.sh`). Plymouth muestra el logo AidyCOS sobre fondo negro y lo recentra si cambia el modo de vídeo. La pantalla del firmware BIOS/UEFI ocurre antes de GRUB y depende del fabricante; GRUB/Plymouth suelen usar el conector que el firmware marca como primario.

Hyprland incluye botones de cerrar, maximizar y minimizar en las barras de título de las ventanas; doble clic en la barra maximiza o restaura. Firefox abre maximizado y `Alt+Tab`/`Alt+Shift+Tab` cambia entre ventanas del escritorio actual. `Alt+F4` abre el menú de sesión/apagado de Jugoo. `Super+Alt+Flecha arriba` maximiza, `Super+Shift+Espacio` minimiza y `Ctrl+Alt+R` restaura la ventana minimizada; `Ctrl+Alt+G` organiza las ventanas en cuadrícula y `Ctrl+Alt+2/4` las divide en dos o cuatro espacios. `Ctrl+Alt+PageUp/PageDown` cambia de escritorio y, al añadir `Shift`, mueve la ventana. `Super+Flecha izquierda/derecha` divide la ventana (como Windows); `Super+Ctrl+Flechas` o `Ctrl+Alt+PageUp/PageDown` cambian de escritorio; `Super+Y` abre el siguiente si aún no existe. Arrastra desde la barra de título sin Super y suelta en un borde para dividir. `Super+E` abre AidyCExplorer y `Imprimir` abre el selector de captura: la imagen se copia al portapapeles y pregunta si quieres guardarla, o puedes grabar un video de pantalla completa o una región, activar el audio y mostrar una webcam como círculo flotante arrastrable. El diálogo para guardar una captura se cierra como “No guardar” si pierde el foco. AidyCOS unifica `Descargas`/`Downloads` (XDG) y refresca Thunar cuando el navegador termina un `.crdownload`/`.part`, para que el archivo final se vea sin pulsar F5. Si hay una pantalla interna y otra externa conectadas, el inicio de sesión enfoca la externa y desactiva la interna para equipos cuyo panel integrado no funciona. En una instalación nueva, el dock incluye AidyC; al pulsar su icono se descarga e instala la versión Linux publicada si todavía no está instalada. En **Configuración → General → AidyC** puedes activar **Abrir AidyC al iniciar sesión** para que se abra sola tras entrar al escritorio. AidyC tiene su propio espacio, aparte de los escritorios normales: se abre siempre ahí (también desde el dock), y `Super+Ctrl+A` entra y sale de él sin mover nada del escritorio en el que estabas; si AidyC no está abierta, el atajo la abre en su espacio. Al entrar, el atajo también recoge ventanas de AidyC que hubieran quedado minimizadas o en otro escritorio.

Al entrar al escritorio suena **aidycsound** (`aidycos-login-sound`, lanzado por Hyprland). El sonido está en `packaging/sounds/aidycsound.<ext>` (`.oga`, `.ogg`, `.wav`, `.flac` o `.mp3`); para cambiarlo en todos los equipos basta con reemplazar ese archivo y actualizar (ver `packaging/sounds/README.md`). Se apaga en **Configuración → General → Sonido al iniciar sesión**.

Al aplicar este perfil, se quita la versión anterior de AidyC si está instalada como paquete Debian; sus datos de usuario se conservan. Para quitarla de inmediato sin volver a aplicar el perfil, ejecuta `sudo apt remove aidyc`. El icono del dock abre AidyC si ya está instalada; para actualizarla, usa **Actualizar AidyC** en el menú de aplicaciones o ejecuta `aidyc-update`. El actualizador consulta el último release Linux publicado, compara la versión Debian instalada y pide confirmación antes de instalar una versión más nueva. No uses `purge` si quieres conservar los datos de la aplicación.

AidyCOS comprueba GitHub diariamente y muestra una ventana de confirmación cuando detecta un commit nuevo en `main`; solo descarga y reaplica el perfil si aceptas. También puedes iniciar la comprobación desde **Actualizar AidyCOS** en el menú o con `Super+Shift+U` (avisará al instante mientras consulta GitHub). Al aceptar, pide la contraseña de administrador en un diálogo y descarga e instala el perfil en segundo plano, sin abrir una consola. Al terminar avisa con una notificación. El registro queda en `~/.local/share/aidycos/update.log`. Requiere conexión a Internet.

### Quitar AidyCOS y volver atrás

Si pruebas el perfil y no te sirve, puedes deshacerlo. Restaura el gestor de pantalla, GRUB/Plymouth y la red cuando hay respaldos `*.aidycos-backup*`, y quita Jugoo/tema/lanzadores del perfil. Conserva tus archivos y los datos de AidyC/AidyChat. Por defecto no hace `apt remove` de paquetes (el equipo sigue pudiendo arrancar); usa `--remove-packages` si también quieres quitar Hyprland (y SDDM si había otro gestor).

Desde el menú: **Quitar AidyCOS**. En terminal:

```sh
aidycos-uninstall
# o
aidycos uninstall
```

Vista previa sin cambios: `aidycos uninstall --dry-run`. Sin reinicio: `--no-reboot`. Remoto (pide confirmación escribiendo `quitar`):

```sh
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycos/main/uninstall.sh | bash
```

Si el equipo quedó sin escritorio gráfico, instala uno de Debian (`sudo apt install task-gnome-desktop`, por ejemplo) y reinicia.

El perfil replica la base funcional que se definió para la ISO, no los mecanismos propios de un sistema live. No instala live-boot, no crea usuarios temporales y no configura contraseñas. El equipo conserva su instalación Debian y los archivos personales. Antes de añadir atajos de Hyprland, el instalador guarda una copia de la configuración existente.

## Probar desde el checkout

Requiere Python 3.11 o posterior. Desde la raíz del repositorio:

```sh
python3 -m aidycos modules
python3 -m aidycos doctor
python3 -m aidycos plan desktop-runtime
```

`install` también es de solo lectura por defecto. Para ejecutar el plan en Debian 13, revisa primero los paquetes mostrados y luego confirma explícitamente:

```sh
python3 -m aidycos install desktop-runtime
python3 -m aidycos install desktop-runtime --apply
```

El modo `--apply` llama `apt-get update` y `apt-get install --no-install-recommends` con argumentos separados, usando `sudo` cuando no se ejecuta como root. La instalación de paquetes es repetible. AidyCOS no añade repositorios, no descarga scripts y no modifica archivos de configuración en esta versión.

Para instalar el comando de forma aislada en el usuario actual desde un checkout:

```sh
./scripts/install-local.sh
aidycos modules
```

El instalador crea un entorno virtual en `~/.local/share/aidycos/venv` y enlaza `aidycos` en `~/.local/bin`; no instala paquetes del sistema. Si Debian no tiene soporte de `venv`, el script indica el paquete requerido.

### Instalar el perfil con un comando

En el instalador de Debian 13 marca solo **Utilidades estándar del sistema** (sin GNOME, sin «Entorno de escritorio de Debian», sin blends). Luego, con internet:

```sh
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycos/main/install.sh | bash
```

Si aún no tienes `sudo`/`curl` (instalación mínima), entra como root una sola vez y lanza el mismo comando:

```sh
su -
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycos/main/install.sh | bash
```

El perfil instala `sudo`/`curl` si faltan, añade tu usuario al grupo `sudo` y continúa la instalación como ese usuario. Si hay varios usuarios, fuerza el destino con `AIDYCOS_USER=yurle` delante del `curl`.

El instalador pide la contraseña de administrador cuando hace falta. Se puede revisar la vista previa sin aplicar cambios:

```sh
bash <(curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycos/main/install.sh) --dry-run
```

Al completar correctamente, el equipo se reinicia automáticamente tras una cuenta regresiva de 15 segundos; pulsa `Ctrl+C` durante la cuenta para cancelarlo. Para posponer el reinicio, ejecuta:

```sh
curl -fsSL https://raw.githubusercontent.com/aidycsolutions-ctrl/aidycos/main/install.sh | bash -s -- --no-reboot
```

#### Usar el checkout de Jugoo en desarrollo

El subrepositorio `jugoo/` es para desarrollo y puede estar en una rama de
trabajo. Las instalaciones normales toman Jugoo del `main` del fork
`aidycsolutions-ctrl/jugoo`, que sigue los cambios revisados de `CarlosJGO/jugoo`.
Jugoo se instala en `~/.config/jugoo` y Hyprland en `~/.config/hypr`, con permisos
del usuario. AidyCOS guarda la ruta activa de Jugoo en `~/.config/aidycos/jugoo-source`; el lanzador,
los atajos y el observador de tareas usan esa única ruta. Para seleccionar un
checkout de integración concreto durante la instalación, indica su ruta así:

```sh
AIDYCOS_JUGOO_SOURCE="$HOME/Documentos/Proyectos_AidyC/AidyCOS/jugoo" \
  ./scripts/install-debian-profile.sh --no-reboot
```

La ruta indicada se copia a `~/.config/jugoo`; sin esa variable, se clona `main` del fork. Los equipos que tenían Jugoo en `/opt/aidyc/jugoo` (o entre los datos de AidyCOS) pasan a `~/.config/jugoo` en la siguiente actualización: se llevan las notas y las fotos de perfil, y la copia de `/opt` se quita cuando la barra ya usa la nueva. Si la barra usaba una carpeta de desarrollo, esa carpeta no se toca y la barra pasa al `main` de GitHub en `~/.config/jugoo`; para ver una rama de trabajo en la barra, usa «Probar en la barra» de AidyShip. Si ya existía un `~/.config/jugoo` que no instaló AidyCOS, se conserva como `~/.config/jugoo.aidycos-preserved`. Cada actualización reemplaza la copia que instala AidyCOS; si la editaste, la versión con tus cambios queda en `~/.config/jugoo.aidycos-cambios-<fecha>`. Puedes forzar otra rama con `AIDYCOS_JUGOO_REF`.

### Actualizar

La actualización (`Super+Shift+U` o `aidycos-update`) va en dos etapas:

1. **Descargar.** Baja todo a `~/.cache/aidycos/actualizacion` con la prioridad más baja: AidyCOS, Jugoo, Hyprland, la voz y los paquetes que falten. El sistema no cambia; si se cae la red, el equipo queda como estaba.
2. **Aplicar.** Avisa «Todo descargado. Aplicando…» e instala de una vez lo descargado. Al final dice si hace falta reiniciar, cerrar sesión o nada; el equipo solo se reinicia si eliges «Reiniciar ahora».

Solo se instalan los paquetes que faltan: los que ya están no suben de versión con AidyCOS, sino con `sudo apt upgrade`. Si añades un paquete al instalador, ponlo también en `scripts/lib-actualizar.sh` para que se descargue en la primera etapa (`tests/test_actualizar_etapas.py` lo comprueba).

En SDDM elige **Hyprland** como sesión; normalmente quedará recordada para los siguientes inicios. Si las fuentes de APT del equipo están incompletas, AidyCOS agrega archivos dedicados y no reemplaza archivos de terceros.

El nombre `aidycos` y la ruta se deben ajustar si se publica con otro nombre. Primero ejecuta `plan` en esa máquina y revisa la lista antes de usar `--apply`.

## Añadir un módulo

Crea `aidycos/modules/<nombre>/module.toml`:

```toml
name = "mi-modulo"
description = "Descripción corta"
depends_on = ["desktop-runtime"]

[packages]
apt = ["paquete-debian"]
```

Los manifiestos solo contienen nombres de paquetes. El cargador valida el formato para evitar que un manifiesto convierta nombres de paquetes en argumentos de shell. Cada adaptador decide cómo mapear el módulo en su gestor.

## Diseño

```text
CLI → detección /etc/os-release → adaptador de paquetes
  └─ manifiestos TOML → resolución de dependencias → plan auditable → aplicación explícita
```

- `aidycos/distro.py`: parsea la identidad estándar de Linux y la familia.
- `aidycos/adapters/`: un adaptador por gestor (por ahora, APT para Debian 13).
- `modules/`: capacidades independientes declaradas en TOML.
- `aidycos/plan.py`: resuelve dependencias y deduplica paquetes antes de actuar.
- `tests/`: pruebas sin privilegios ni cambios en el sistema.

## Comandos iniciales

- `aidycos modules`: lista módulos disponibles.
- `aidycos doctor`: informa distribución y soporte.
- `aidycos plan <módulo...>`: muestra el plan sin cambios.
- `aidycos install <módulo...>`: muestra el plan; `--apply` lo ejecuta.
- `aidycos uninstall`: quita el perfil y restaura respaldos del sistema anterior.

## Camino al repositorio público

El instalador de una línea descarga el archivo fuente público de la rama `main` y ejecuta el perfil. Para instalaciones administradas o repetibles en muchos equipos, el siguiente paso recomendado es publicar versiones etiquetadas y sumar verificación criptográfica.
