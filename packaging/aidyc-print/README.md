# AidyC Print

Servicio de impresión de AidyCOS. Arquitectura y decisiones:
[`docs/aidyc-print/ARQUITECTURA.md`](../../docs/aidyc-print/ARQUITECTURA.md).
Contrato de las APIs: [`docs/aidyc-print/API.md`](../../docs/aidyc-print/API.md).

**Estado: Fase 2.** Impresión en las impresoras de este equipo a través de CUPS
(Fase 1) y **entre equipos de la LAN**: compartir una impresora, emparejar
equipos con un código de 6 cifras, imprimir en la impresora de otro equipo y
seguir su estado. Cola persistente, idempotencia, caducidad y reenvío en los dos
casos.

## Qué hace y qué no

- Lee las colas de CUPS y les envía trabajos; sigue su estado hasta el final.
- **No** crea, borra ni reconfigura colas CUPS. La cola `Tickets`, el papel de
  58 mm, `aidycos-cajon` y Configuración → Impresoras siguen como estaban.
- Corre como servicio de sistema (`aidyc-print.service`, usuario `aidyc-print`),
  sin necesidad de sesión abierta. En reposo no gasta CPU; límite de memoria 128 MB.
- Solo escucha en la red si compartes alguna impresora, solo acepta conexiones de
  la LAN, cifra con TLS y exige el token de un equipo aprobado.

## Comandos

```sh
aidyc-print status                       # estado, CUPS y avisos
aidyc-print printers                     # colas de este equipo
aidyc-print send factura.pdf -p HP_Smart_Tank_WiFi -c factura -k FACT-000123
aidyc-print send ticket.txt -p Tickets --cut          # texto → ticket ESC/POS
aidyc-print send ticket.bin -p Tickets -f escpos      # ESC/POS tal cual
aidyc-print jobs --state EXPIRADO
aidyc-print job <id>                     # detalle e historial de estados
aidyc-print cancel <id>
aidyc-print resend <id>                  # reenvío manual (crea un trabajo nuevo)
aidyc-print test-page Tickets
```

Hay que estar en el grupo `aidyc-print` (el instalador añade al usuario).

## Imprimir en otro equipo

En el equipo que **tiene** la impresora (los comandos marcados con * piden el
grupo `lpadmin`, como la administración de CUPS):

```sh
aidyc-print share Tickets          # * compartirla con AidyC Print
aidyc-print requests               # * solicitudes de otros equipos, con su código
aidyc-print approve 629984         # * autorizar si el código coincide con el otro equipo
aidyc-print devices                #   equipos autorizados
aidyc-print revoke <device_id>     # * quitar el acceso a un equipo
aidyc-print unshare Tickets        # * dejar de compartir (el servidor deja de escuchar)
```

En el equipo que **imprime**:

```sh
aidyc-print servers --discover     # buscar por mDNS (Avahi)
aidyc-print pair 192.168.1.20      # * emparejar; muestra el código y espera la aprobación
aidyc-print printers               # también «En otros equipos»
aidyc-print send ticket.txt -p "CAJA PRINCIPAL/Tickets" --cut -k T-123
aidyc-print jobs                   # «→» sale hacia otro equipo, «←» llegó de otro
```

La impresora se nombra `<equipo>/<cola>`, con el nombre visible del equipo o su
`server_id`. Si el otro equipo está apagado, el trabajo espera en `PENDIENTE` y se
entrega solo cuando vuelve, una sola vez. Si el Wi-Fi bloquea mDNS, empareja por IP.

Compartir con AidyC Print no cambia nada en CUPS. Si CUPS también comparte esa
impresora (botón «Compartir con otros PCs»), `aidyc-print status` lo avisa: ese
compartido no pide autenticación.

## Desde Python

```python
import aidyc_print

job = aidyc_print.print("factura.pdf", "HP_Smart_Tank_WiFi",
                        category="factura", idempotency_key="FACT-000123")
job = aidyc_print.wait(job["job_id"], until="EN_COLA", timeout=10)
```

`aidyc_print` solo usa la biblioteca estándar. El `job_id` se genera antes de
enviar: si la conexión se corta, el reintento usa el mismo y no se duplica.

## Estados

| Estado | Significa |
|---|---|
| `RECIBIDO` | El servicio guardó el documento en disco. Si CUPS no responde, sigue aquí y se reintenta (`error` dice por qué). |
| `EN_COLA` | CUPS lo aceptó (`cups_job_id`). |
| `IMPRIMIENDO` | CUPS lo está procesando. |
| `COMPLETADO` | CUPS terminó de enviarlo a la impresora. **No prueba que saliera el papel.** |
| `ERROR` | Falló de forma definitiva (cola borrada, CUPS lo abortó…). Se puede reenviar. |
| `CANCELADO` | Cancelado por un usuario o desde CUPS. Se puede reenviar. |
| `EXPIRADO` | No llegó a CUPS a tiempo (tickets/comandas 2 h; facturas/documentos 24 h). Se conserva con fecha, motivo y origen. Se puede reenviar. |

`PENDIENTE` y `ENVIANDO` son de los trabajos que van a otro equipo: aún no
entregado y entregándose. Ya entregado, el trabajo copia el estado que le da el
equipo que imprime.

Los trabajos nunca se borran. El documento de un trabajo terminado sin éxito
se guarda 7 días para poder reenviarlo; el de uno completado se borra enseguida.

## Formatos

| Envías | Cola de tickets raw (`Tickets`) | Térmica con controlador | Otra impresora |
|---|---|---|---|
| PDF, PostScript, PNG, JPEG | rechazado (415) | CUPS lo convierte | CUPS lo convierte |
| Texto | se convierte a ticket ESC/POS (32/48 columnas) | CUPS lo convierte | CUPS lo convierte |
| ESC/POS (`-f escpos`) | **tal cual** | tal cual (raw) | rechazado (415) |

Solo se convierte lo imprescindible. `cut` y `drawer` añaden `GS V` y el
mismo pulso `ESC p` que `aidycos-cajon`; solo valen en impresoras de tickets.

## API local

HTTP/1.1 sobre el socket Unix `/run/aidyc-print/aidyc-print.sock`
(`0660`, grupo `aidyc-print`). Prefijo `/local/v1`. Respuestas JSON.
Resumen de la impresión local; las rutas de red y la API entre equipos están en
[`API.md`](../../docs/aidyc-print/API.md).

| Método y ruta | Respuesta |
|---|---|
| `GET /health` | 200 `{ok, version, server_id, display_name}` |
| `GET /status` | 200 `{version, server_id, cups{reachable, printers}, jobs{estado: n}, warnings[]}` |
| `GET /printers` | 200 `{printers: [...]}` · 503 CUPS caído |
| `POST /print` | 201 creado · 200 ya existía (idempotente) · ver errores |
| `GET /jobs?state=EXPIRADO,ERROR&limit=50&before=<epoch>` | 200 `{jobs: [...]}` |
| `GET /jobs/{id}` | 200 `{job, events}` · 404 |
| `POST /jobs/{id}/cancel` | 200 `{job}` · 404 · 409 ya terminado · 503 |
| `POST /jobs/{id}/resend` | 201 `{job}` · 409 estado no reenviable · 410 documento ya no guardado |
| `POST /test-page` `{"printer": "Tickets"}` | 201 `{job}` |

`POST /print`: el cuerpo son los bytes del documento (`Content-Length`
obligatorio). Los metadatos van en la cabecera `AidyC-Job`, JSON ASCII ≤ 8 KB:

```json
{"printer": "Tickets", "format": "escpos", "category": "factura",
 "title": "Factura FACT-000123", "idempotency_key": "FACT-000123",
 "job_id": "1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b",
 "options": {"cut": true, "drawer": false, "copies": 1}}
```

Solo `printer` es obligatorio. `options`: `copies` (1–20), `cut`, `drawer`,
`sides` (`one-sided`, `two-sided-long-edge`, `two-sided-short-edge`), `fit_to_page`.

Errores con cuerpo `{"error": {"code", "message", "retryable"}}`:
400 petición mal formada · 404 `printer_not_found`/`job_not_found` ·
409 `idempotency_conflict` (mismo id o clave con otro contenido) o `invalid_state` ·
410 `document_gone` · 411 falta `Content-Length` · 413 `too_large` ·
415 `unsupported_format` · 422 metadatos u opciones no válidos ·
431 cabecera demasiado grande · 503 `cups_unavailable`.

## Instalar

```sh
scripts/install-aidyc-print.sh            # paquetes, usuario, servicio y comprobación
scripts/uninstall-aidyc-print.sh          # conserva /etc/aidyc-print y /var/lib/aidyc-print
scripts/uninstall-aidyc-print.sh --purge  # borra también configuración e historial
```

`--destdir DIR` solo copia archivos: es lo que usaría un futuro `.deb`.
El instalador del perfil (`install-debian-profile.sh`) lo llama en cada instalación y
actualización de AidyCOS; si falla, avisa y el perfil sigue. `aidycos-uninstall` lo
quita conservando configuración e historial.

| Ruta | Contenido |
|---|---|
| `/usr/local/lib/aidyc-print/aidyc_print/` | código |
| `/usr/local/bin/aidyc-print` | comando |
| `/usr/local/lib/systemd/system/aidyc-print.service` | unidad |
| `/etc/aidyc-print/config.toml` | configuración (ver `config.toml.example`) |
| `/var/lib/aidyc-print/` | `aidyc-print.db`, `spool/`, `server_id`, `tls/` (certificado propio) |
| `/run/aidyc-print/aidyc-print.sock` | API local |

Logs: `journalctl -u aidyc-print`.

## Desarrollo

```sh
cd packaging/aidyc-print
AIDYC_PRINT_STATE_DIR=/tmp/ap/state AIDYC_PRINT_RUNTIME_DIR=/tmp/ap/run \
AIDYC_PRINT_CONFIG_DIR=/tmp/ap/etc AIDYC_PRINT_SOCKET_MODE=600 \
  python3 -m aidyc_print serve -v
# en otra terminal
AIDYC_PRINT_SOCKET=/tmp/ap/run/aidyc-print.sock python3 -m aidyc_print printers
```

Pruebas: `python3 -m unittest discover -s tests -p 'test_aidyc_print*'` desde la raíz.
La prueba con CUPS real (`tests/test_aidyc_print_cups_e2e.py`) solo corre con
`AIDYC_PRINT_E2E=1`: crea una cola temporal hacia una impresora simulada y la borra.
