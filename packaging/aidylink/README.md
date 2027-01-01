# AidyLink

Comunicación interna entre máquinas AidyC-OS: **LAN primero**, AidyChat como **relay cloud**.

## Modelo

```
Misma red                         Fuera de LAN
─────────────────────             ──────────────────────
UDP discovery + TCP JSON     →    AidyChat REST (Bearer)
Notificaciones Jugoo/FDO          polling new-messages
```

Cada equipo corre un daemon de usuario. Los pares se anuncian en la LAN;
si el destinatario no está online localmente y hay token AidyChat, el
mensaje se enruta por la API `/aidychat`.

## Teléfonos

| Puerto | Quién | Qué ofrece |
| --- | --- | --- |
| 47835 HTTP | Navegador del teléfono (QR) | Chat y adjuntos de hasta 15 MB; sesión de 12 h |
| 47836 TLS | AidyC_launcher | Lo anterior, más portapapeles compartido y archivos de hasta 4 GB en `Descargas/Del móvil` |

El certificado se crea solo en `~/.local/share/aidylink/tls/` (necesita `openssl`) y el
teléfono recuerda su huella. Si se borra esa carpeta, hay que emparejar de nuevo.

Si Jugoo tiene su IA encendida y el modelo instalado, la mascota del launcher le pregunta lo que no
entiende (`assistant.py`): solo por 47836, de una en una y sin mezclarse con la conversación del PC.
Un teléfono sin uso caduca a los 90 días. Cinco códigos fallidos desde un equipo,
o veinte en total, bloquean el emparejamiento 10 minutos.

```bash
aidylink phones               # teléfonos con acceso
aidylink phones --forget ID   # quitarle el acceso a uno
```

Las imágenes del chat se ven en miniatura en el PC, en el aviso y en el teléfono
(`/media/<id>?mini=1`). Se hacen una vez (`thumbs.py`) y quedan en `~/.cache/aidylink/thumbs`.

### Instalar AidyC_launcher en un celular

AidyChat → ajustes → **Instalar AidyC en un celular**. En el celular: Depuración inalámbrica →
Vincular dispositivo con código QR. El PC lo empareja, instala o actualiza el launcher y lo abre.
Con cable, o si ya estaba vinculado, aparece en la misma ventana sin escanear nada.

- `launcher_install.py` habla con `adb`; `launcher_dialog.py` es la ventana.
- La app va en `launcher/AidyC_launcher.apk`: es la versión `completa` del proyecto AidyC_launcher.
  Para publicar otra, compílala con `assembleCompletaRelease`, cópiala ahí y firma siempre con la
  misma clave; con otra, Android no deja actualizar. `AIDYC_LAUNCHER_APK=ruta` prueba una sin copiarla.
- `adb` solo queda abierto mientras lo está la ventana, salvo que ya lo estuviera.

El portapapeles solo se vigila con un teléfono conectado que lo haya activado, y no
comparte lo que un gestor de contraseñas marque como secreto. Necesita `wl-clipboard`.

## Aplicación de escritorio y notificaciones

En el PC de desarrollo (o una máquina ya instalada):

```bash
sudo ./scripts/instalar-aidylink.sh
```

Sin sudo (solo tu usuario): el wrapper queda en `~/.local/bin/aidylink` y el
acceso en `~/.local/share/applications/aidylink.desktop`.

El instalador de AidyCOS añade **AidyChat** al menú y al escritorio, con icono
propio. En QEMU / ISO: `sudo ./scripts/actualizar-qemu.sh` copia
`/opt/aidyc/aidylink`, `/usr/local/bin/aidylink` y el acceso.

Abrir: icono **AidyChat** o `aidylink ui`. La primera pantalla pide solo el
nombre visible del computador; después puedes elegir un equipo cercano en una
tarjeta o iniciar sesión con Google. El inicio de sesión ocurre en el navegador
del sistema y vuelve automáticamente a AidyChat.

AidyCOS instala un timer de usuario que inicia el daemon 20 segundos después
de que la sesión gráfica esté lista. Las actualizaciones de AidyCOS actualizan
el código en `/opt/aidyc/aidylink`, migran el servicio de inicio inmediato al
timer diferido y conservan la identidad y configuración de cada usuario. La
ventana puede cerrarse y el daemon sigue consultando mensajes y mostrando
notificaciones con el remitente y el texto recibido. Al pulsar la acción de
abrir, AidyChat enfoca su propia ventana y selecciona la conversación LAN o
cloud asociada al aviso. En avisos cloud también aparece **Responder**: abre un
cuadro pequeño para contestar sin cargar la ventana principal. Los avisos LAN
permiten abrir el chat.

Las acciones dependen de que el servicio de notificaciones del escritorio las
presente y conserve en el centro de notificaciones. FreeDesktop define botones
de acción, pero no un campo de texto inline universal; por eso **Responder**
abre el cuadro compacto de AidyChat. Si el host oculta acciones, la respuesta
rápida no estará disponible. Al cerrar la sesión o apagar el equipo, systemd
detiene el proceso. El inicio diferido de 20 segundos se conserva para no
añadir carga al arranque.

Verifica el inicio automático y el servicio con:

```bash
systemctl --user list-timers aidylink.timer
systemctl --user status aidylink.service
journalctl --user -u aidylink.service -b
```

El daemon relee `~/.config/aidylink/config.json` en cada consulta: iniciar
sesión o renovar el token en la ventana activa los avisos sin reiniciarlo. Un
fallo de red no detiene las consultas; el journal muestra una línea
`cloud poll falló (se reintenta): …` con la causa (por ejemplo `HTTP 401`
cuando hay que volver a iniciar sesión). No aparece aviso del chat que tienes
abierto y enfocado en la ventana.

Al abrir una conversación, AidyChat la marca como leída en el servidor
(`POST /api/chats/<id>/read`): desaparece el contador verde, el remitente ve
los ticks de leído y deja de llegar el aviso. Los mensajes que llegan con la
ventana sin foco se marcan cuando vuelves a ella.

Con una cuenta AidyChat vinculada, `aidylink ui` abre la nueva ventana nativa
GTK: conversaciones a la izquierda, mensajes, búsqueda, adjuntos e imágenes en
el chat, grabación de notas de voz, llamadas de voz/vídeo y botón de
intercomunicador (mantener pulsado para hablar). Los adjuntos usan el límite
del servidor AidyChat (50 MB).

Las llamadas usan WebRTC de GStreamer con ICE/STUN. Si la red bloquea la
conexión directa, configura un relay TURN desde el botón de cuenta de la
ventana. El servidor debe proporcionar credenciales TURN válidas. Para voz y
vídeo, AidyC-OS instala los componentes GStreamer junto con la imagen; los
imprescindibles son `gir1.2-gst-plugins-bad-1.0` (bindings GstWebRTC) y
`gstreamer1.0-nice` (ICE). Si faltan, AidyChat lo dice al pulsar llamar y
muestra el comando `sudo apt install …` exacto.

Durante una llamada aparece una franja sobre la conversación (sigue visible al
cambiar de chat) con duración, **Silenciar** y **Colgar**; en videollamadas el
vídeo remoto se ve dentro de la ventana con tu cámara en miniatura (la cámara
se escala a 640×480 como máximo para no retrasar la imagen). Las llamadas
entrantes suenan y ofrecen **Contestar**/**Rechazar** sin bloquear la ventana;
si quien llama cuelga, el aviso desaparece solo.

**Intercomunicador**: pulsa el botón para conectar con el contacto abierto;
cuando la franja diga «Mantén para hablar», mantenlo pulsado (ratón o barra
espaciadora) y suelta para cerrar el micrófono. El otro equipo también entra en
modo intercomunicador con el micrófono cerrado. Si la ventana pierde el foco,
el micrófono se cierra.

## Uso rápido

```bash
# Ventana gráfica: la primera apertura solicita solo el nombre del computador.
aidylink ui

# CLI opcional
aidylink peers
aidylink send <peer-id|nombre> "¿Libre en caja?"
```

## Layout

| Ruta | Rol |
|------|-----|
| `/opt/aidyc/aidylink/` | Código |
| `~/.config/aidylink/config.json` | Identidad, team key, cloud |
| `~/.local/share/aidylink/` | Estado / inbox local |
| `/run/user/$UID/aidylink.sock` | Control socket CLI ↔ daemon |

## Puertos LAN

| Puerto | Protocolo |
|--------|-----------|
| `47832/udp` | Beacons de presencia (broadcast) |
| `47833/tcp` | Mensajes + hello de presencia (JSON lines + team HMAC) |

Si el Wi‑Fi bloquea broadcasts entre clientes, AidyLink también escanea la
subred por `47833/tcp` y hace un handshake `presence_hello` firmado.

## Conectar equipos de la red local

Cada PC tiene su propia IP: eso es normal y no impide el emparejado.

En la ventana, **Emparejar**:
1. Un computador pulsa **Mostrar código** (6 dígitos).
2. El otro pulsa **Ingresar código** y escribe esos dígitos.

Así copian el mismo grupo/código local automáticamente. No hace falta
compartir IPs ni secretos largos. El menú solo muestra **AidyChat** (el
acceso antiguo «AidyLink» se elimina al instalar).

## Usar con el servidor (AidyChat cloud)

Cuando el peer **no** está en la misma LAN, AidyLink enruta por AidyChat.

1. Cada persona inicia sesión con Google desde la ventana de AidyLink.
2. Para abrir un chat nuevo, usa **+** y busca a la persona por su nombre.

El mapeo de nombres a `user_id` queda disponible solo para el comando CLI
opcional `aidylink send`; el chat gráfico usa la lista de conversaciones de
AidyChat.

```bash
# Mapeo opcional para el comando aidylink send
aidylink cloud map Qemu 42
aidylink cloud map Host 17
systemctl --user restart aidylink
```

Orden de envío: **LAN si el peer está online** → si no, **cloud** con el mapeo.

## Probar host real ↔ QEMU

Con `probar-qemu.sh` (NAT + `hostfwd`):

| Dirección | Comando |
|-----------|---------|
| VM → host | En la VM: `aidylink send --host 10.0.2.2 "hola host"` |
| Host → VM | En el host: `aidylink send --host 127.0.0.1 --port 47834 "hola vm"` |

1. Cierra QEMU → `sudo ./scripts/actualizar-qemu.sh` (copia `/opt/aidyc/aidylink`)
2. Host: mismo `--team` / `--team-secret` que la VM → `aidylink daemon`
3. `./probar-qemu.sh` → en la VM `aidylink init …` + `aidylink daemon`
4. Prueba los dos envíos de la tabla (el discovery UDP **no** lista peers cruzando NAT)

## Alcance actual

- Chat local LAN existente y enlace con AidyChat para conversaciones remotas.
- Interfaz GTK nativa estilo mensajería, lista de chats, búsqueda y envío de
  texto, imágenes, audio, vídeo y documentos mediante AidyChat.
- Grabación de notas de voz con PipeWire y reproducción con el reproductor
  predeterminado del escritorio.
- Llamadas WebRTC de audio y vídeo con señalización de AidyChat; el
  intercomunicador mantiene el micrófono silenciado hasta que se mantiene
  pulsado el botón.
