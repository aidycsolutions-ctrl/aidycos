# AidyC Print — Contrato de la API

Hay dos APIs con las mismas reglas de estados e idempotencia:

| API | Transporte | Quién la usa |
|---|---|---|
| **Local** `/local/v1` | HTTP/1.1 sobre el socket Unix `/run/aidyc-print/aidyc-print.sock` | CLI `aidyc-print`, biblioteca `aidyc_print`, Configuración |
| **Entre equipos** `/v1` | HTTPS en la LAN, puerto `8631/tcp` (configurable) | El servicio AidyC Print de otro equipo |

Todas las respuestas son JSON. Los errores tienen siempre esta forma:

```json
{"error": {"code": "printer_not_shared", "message": "…", "retryable": false}}
```

`retryable: true` significa que la misma petición puede funcionar más tarde
(CUPS reiniciándose, otro equipo apagado, límite de peticiones).

---

## 1. Estados de un trabajo

| Estado | Significado |
|---|---|
| `PENDIENTE` | Guardado en el equipo que imprime en otro; aún no entregado |
| `ENVIANDO` | Transferencia hacia el otro equipo en curso |
| `RECIBIDO` | El equipo que imprime lo tiene en disco |
| `EN_COLA` | CUPS lo aceptó (`cups_job_id`) |
| `IMPRIMIENDO` | CUPS lo está procesando |
| `COMPLETADO` | CUPS terminó de enviarlo a la impresora. **No prueba que saliera el papel** |
| `ERROR` | Falló; `retryable` dice si se reintentará |
| `CANCELADO` | Cancelado |
| `EXPIRADO` | Venció antes de llegar a CUPS. Se conserva y se puede reenviar a mano |

Un trabajo local nace en `RECIBIDO`. Uno hacia otro equipo nace en `PENDIENTE`
y, ya entregado, copia el estado que le da el equipo que imprime.

Caducidad por categoría: `ticket` y `comanda` 2 h; `factura` y `documento` 24 h.

## 2. Objeto «trabajo»

```json
{
  "job_id": "6f2d44ca-a4e8-41c7-9400-a489898793cc",
  "direction": "out",
  "origin": {"id": "<server_id del que lo pidió>", "name": "CAJA 2", "user": "cajero"},
  "printer_id": "4232c6e5-…/Tickets",
  "queue": "Tickets",
  "format": "text/plain",
  "category": "ticket",
  "title": "Ticket 123",
  "idempotency_key": "T-123",
  "sha256": "…", "size": 31,
  "options": {"cut": true},
  "state": "EN_COLA",
  "retryable": false,
  "attempts": 1,
  "error": null,
  "cups_job_id": null,
  "printer_message": null,
  "created_at": 1798100000.0, "updated_at": 1798100002.0,
  "expires_at": 1798107200.0, "finished_at": null,
  "delivered_at": 1798100001.0,
  "resent_from": null,
  "can_resend": false
}
```

`direction`: `local` (impreso aquí, pedido aquí), `out` (pedido aquí, se imprime en
otro equipo), `in` (llegó de otro equipo). En un trabajo `out`, `cups_job_id` es
`null`: el id de CUPS es del otro equipo y aparece en el historial.

## 3. Identificadores e idempotencia

- `printer_id` = `<server_id>/<cola>`. En la API local también vale `<nombre del equipo>/<cola>`
  (si el nombre es único) o solo `<cola>` para las de este equipo.
- `job_id`: UUID que genera **el cliente** antes del primer envío. Reenviar la misma
  petición con el mismo `job_id` devuelve el trabajo existente (`200`, `created: false`),
  también después de reiniciar cualquiera de los dos equipos.
- `idempotency_key` (opcional, ≤ 128 caracteres): única por equipo de origen. Pedir
  dos veces la misma factura con la misma clave devuelve el primer trabajo.
- Mismo `job_id` o misma clave con **otro contenido** → `409 idempotency_conflict`.

---

## 4. API local (`/local/v1`)

Acceso: el socket es `0660`, grupo `aidyc-print`. Cada petición registra el
usuario (`SO_PEERCRED`). Las marcadas con **admin** exigen además el grupo
`lpadmin` (o root); si no, `403 forbidden`.

| Método y ruta | Uso |
|---|---|
| `GET health` | `{ok, version, server_id, display_name}` |
| `GET status` | Estado, contadores, avisos y `lan` (ver abajo) |
| `GET printers[?remote=1]` | Colas de este equipo; con `remote=1`, también `remote`: impresoras de los equipos emparejados (se consultan en el momento, 3 s por equipo) |
| `POST print` | Imprimir. Cuerpo = bytes del documento; metadatos en la cabecera `AidyC-Job` (JSON ≤ 8 KB): `printer` (obligatorio), `job_id`, `format`, `category`, `title`, `idempotency_key`, `options` (`copies`, `cut`, `drawer`, `sides`, `fit_to_page`). `201` creado, `200` ya existía |
| `GET jobs?state=&limit=&before=` | Historial |
| `GET jobs/{id}` | Trabajo y su historial de eventos |
| `POST jobs/{id}/cancel` | Cancelar. En un trabajo que ya salió hacia otro equipo, avisa a ese equipo; si no responde, `503` y el trabajo no cambia |
| `POST jobs/{id}/resend` | Reenviar a mano (expirados, cancelados, con error definitivo): crea un trabajo nuevo enlazado |
| `POST test-page` | `{"printer": …}`; vale también para la impresora de otro equipo |
| `GET shares` | Colas compartidas en la LAN |
| `PUT shares/{cola}` | **admin**. Compartir. Arranca el servidor LAN si no estaba. `422 not_shareable` si la cola es de otro equipo |
| `DELETE shares/{cola}` | **admin**. Dejar de compartir. Sin colas compartidas, el servidor LAN se para |
| `GET pairing` | **admin**. Solicitudes de emparejamiento pendientes, con su `code` |
| `POST pairing/{código o id}/approve` | **admin**. Autorizar |
| `POST pairing/{código o id}/reject` | **admin**. Rechazar |
| `GET devices` | Equipos autorizados a imprimir aquí |
| `DELETE devices/{device_id}` | **admin**. Revocar: su token deja de valer al instante |
| `GET servers` | Equipos con impresoras conocidos (emparejados, pendientes o encontrados) |
| `POST discover` | Buscar en la red por mDNS (`avahi-browse`, ~6 s) |
| `POST servers` | **admin**. `{"address": "192.168.1.20[:8631]"}`: pedir emparejamiento. Devuelve `{server_id, name, code, status: "pending"}` |
| `POST servers/{equipo}/pair-check` | **admin**. Recoger el resultado: `pending`, `paired`, `rejected`, `expired` |
| `DELETE servers/{equipo}` | **admin**. Olvidar un equipo |

`lan` en `status`:

```json
{"enabled": true, "listening": true, "port": 8631, "cert_sha256": "5158a7…",
 "announced": true, "shares": ["Tickets"], "devices": 1,
 "pending_requests": 0, "servers": 1}
```

---

## 5. API entre equipos (`/v1`, HTTPS)

### 5.1 Reglas

- **Solo LAN**: se cortan, antes del TLS, las conexiones que no vienen de
  `10/8`, `172.16/12`, `192.168/16`, enlace local, ULA IPv6 o la propia máquina.
- **TLS** con un certificado autofirmado P-256 que cada equipo crea una vez
  (`/var/lib/aidyc-print/tls/`). El cliente **fija su huella SHA-256** al emparejar;
  si cambia, corta la conexión antes de enviar nada (`certificate_mismatch`).
- **Token por equipo**: `Authorization: Bearer <token>`. 32 bytes aleatorios; el
  servidor guarda solo su SHA-256. Sin token o con uno revocado → `401`.
- **Cada equipo solo ve sus trabajos**: el de otro equipo responde `404`.
- **Límites**: 16 conexiones simultáneas; 20 peticiones/s por IP (ráfaga 60);
  emparejamiento 10 por minuto por IP; 20 solicitudes abiertas como mucho;
  documento ≤ 20 MB (ESC/POS ≤ 1 MB). `429` lleva `Retry-After`.
- El servidor LAN **solo escucha si hay alguna cola compartida**.

### 5.2 Rutas

| Método y ruta | Auth | Respuestas |
|---|---|---|
| `GET /v1/health` | no | `200 {server_id, name, version, api: 1}` |
| `POST /v1/pair` | no | `202 {request_id, server_nonce, server_id, name, expires_in}`; `422`, `429` |
| `POST /v1/pair/{id}/confirm` | no | `200 {status: "pending"}`; `403` compromiso inválido, `409` ya confirmada, `410` vencida |
| `POST /v1/pair/{id}/token` | no (exige `client_nonce`) | `200 {status: "approved", token, server_id, name}`; `202` pendiente; `403` rechazada; `410` vencida o token ya recogido y usado |
| `GET /v1/printers` | token | `200 {printers: [...]}`: solo las compartidas, sin la URI del dispositivo |
| `PUT /v1/jobs/{job_id}` | token | `201` creado, `200` ya existía, `401`, `404 printer_not_shared`, `409`, `411`, `413`, `415`, `422`, `431`, `429` |
| `GET /v1/jobs/{job_id}` | token | `200 {job}`, `404` |
| `POST /v1/jobs/{job_id}/cancel` | token | `200 {job}`, `404`, `409` ya terminado, `503` CUPS no confirma |
| `GET /v1/jobs?limit=&before=` | token | Historial de **ese** equipo |

### 5.3 `PUT /v1/jobs/{job_id}`

Cuerpo: los bytes del documento (sin base64). Metadatos en `AidyC-Job` (JSON ≤ 8 KB):

```json
{
  "printer": "Tickets",
  "format": "text/plain",
  "category": "ticket",
  "title": "Ticket 123",
  "idempotency_key": "T-123",
  "options": {"cut": true},
  "sha256": "9f2c…",
  "size": 31,
  "expires_in": 7190,
  "user": "cajero"
}
```

- `sha256` y `size`, si vienen, se comprueban (`422 checksum_mismatch` / `size_mismatch`).
- `expires_in`: segundos que le quedan al trabajo en el equipo de origen. El servidor
  usa el menor entre eso y su propia caducidad. Va en relativo porque los relojes de
  dos equipos pueden no coincidir.
- El servidor decide cómo mandarlo a su CUPS: el texto para una térmica se convierte
  allí a ESC/POS con el ancho y la página de códigos de esa impresora.

### 5.4 Emparejamiento

```text
Cliente                                     Servidor (tiene la impresora)
  GET /v1/health  ─────────────────────────▶  server_id, nombre; el cliente anota la huella TLS
  POST /v1/pair {device_id, name,
                 commitment=sha256(nonce_c)} ▶  guarda; responde server_nonce
  POST /v1/pair/{id}/confirm {nonce_c}  ───▶  comprueba el compromiso; calcula el código
  código = H(huella TLS | server_nonce | nonce_c) mod 10⁶, en las dos pantallas
                                              persona: aidyc-print approve <código>
  POST /v1/pair/{id}/token {nonce_c}  ─────▶  token (una vez aprobada)
```

Cada parte fija su valor antes de conocer el del otro, y el código incluye la huella
del certificado que ve el cliente. Un intermediario mostraría otro código: acierta
con probabilidad de 1 entre un millón. Las solicitudes vencen a los 10 minutos.

---

## 6. Entrega a otro equipo (qué hace el cliente)

La hace un hilo propio (outbox), separado del que habla con CUPS: un equipo apagado
o una red lenta no retrasan la impresión en las impresoras de este equipo.

1. `POST /local/v1/print` con `printer` = `<equipo>/<cola>` → trabajo `PENDIENTE`, con el documento en disco.
2. El despachador marca «pudo llegar», pasa a `ENVIANDO` y hace `PUT /v1/jobs/{job_id}`.
3. Respuesta `201`/`200` → `RECIBIDO` (y el estado que dé el servidor). Desde ahí sondea
   `GET /v1/jobs/{id}` cada 2 s mientras el trabajo está activo.
4. Sin respuesta → vuelve a `PENDIENTE` y reintenta (2, 5, 15, 30 y luego cada 60 s hasta
   que caduque). Repetir el `PUT` con el mismo `job_id` nunca crea otro trabajo. Si ni
   siquiera conectó (ni TLS), se sabe que no llegó. Un equipo que no responde se intenta
   una vez por vuelta, no una vez por trabajo; `next_attempt_at` dice cuándo será el próximo.
5. Error definitivo (`401`, `404`, `415`, `422`…) → `ERROR` con el mensaje del otro equipo.
6. Si vence y pudo llegar, primero pregunta al otro equipo: si lo tiene, adopta su
   estado; si no responde, **no lo declara EXPIRADO**; si confirma que no lo tiene → `EXPIRADO`.
7. Si el otro equipo no responde, se busca de nuevo por mDNS (como mucho una vez por
   minuto), por si cambió de IP.
