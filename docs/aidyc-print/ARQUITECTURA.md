# AidyC Print — Diagnóstico y propuesta de arquitectura

Estado: **aprobado** el 2026-12-23 con los ajustes de la sección 0. Fase 1 aprobada.
Fases 2 y 3 implementadas el 2026-12-24 (§0.2 y §0.3); el usuario pidió avanzar a la 3
sin haber informado aún de la prueba de la 2 entre dos equipos físicos.
Revisado sobre `main` en `209631e`.

---

## 0. Decisiones aprobadas (2026-12-23)

1. **Compartición CUPS.** Las impresoras USB que se compartan entre equipos pasan por
   AidyC Print y no quedan expuestas por CUPS sin autenticación. Las impresoras de red
   con conectividad propia (`ipp://` de la propia impresora) siguen con CUPS normal.
   No se rompe la configuración actual de Jugoo: el cambio del compartido CUPS llega en
   la Fase 2, junto con la alternativa, y la Fase 1 solo **avisa** (`aidyc-print status`)
   de las colas USB compartidas por CUPS.
2. **Caducidad.** Tickets y comandas: 2 h. Facturas y documentos administrativos: 24 h.
   Un trabajo vencido **nunca se borra en silencio**: pasa al estado `EXPIRADO` con
   fecha, motivo y equipo de origen; se puede consultar y **reenviar a mano**
   (el reenvío crea un trabajo nuevo enlazado al original).
3. **Instalación.** Primero con el instalador del perfil. El script de AidyC Print acepta
   `--destdir` para que un futuro `.deb` use el mismo script sin duplicar lógica.
4. **Compatibilidad con lo existente.** No se modifica ni sustituye: el servicio CUPS
   del overlay, la cola `Tickets`, el papel de 58 mm, `aidycos-cajon` ni la página
   Configuración → Impresoras. AidyC Print solo lee CUPS y envía trabajos; no crea,
   borra ni reconfigura colas.
5. **Idempotencia persistente.** Las claves viven en SQLite con índice único y el
   documento se escribe con `fsync` antes de registrar el trabajo. Sobrevive al reinicio
   de cualquiera de los equipos; nada se controla solo en memoria.
6. **Fases con puerta.** No se pasa a la Fase 2 sin las pruebas de la Fase 1 aprobadas.

### 0.1 Estado de la Fase 1 (2026-12-23)

Implementada en `packaging/aidyc-print/` (ver su `README.md`), pendiente de aprobación:
cola SQLite, motor CUPS (pycups), ESC/POS, API local por socket, biblioteca
`aidyc_print`, CLI, unidad systemd, `sysusers.d` e instalador con `--destdir`.
Desde el 2026-12-23, por decisión del usuario, el instalador del perfil ya lo instala y
activa en cada instalación y actualización (adelanto de la Fase 7). Un fallo de AidyC
Print solo deja un aviso: no detiene la actualización.

Decisiones tomadas durante la implementación:

- **Lista de impresoras guardada** (`/var/lib/aidyc-print/queues.json`). Si CUPS no
  responde cuando llega un trabajo (cupsd reiniciándose), se valida contra la última
  lista conocida y se acepta en vez de rechazarlo; se entrega cuando CUPS vuelve.
- **Fallo de CUPS con o sin envío posible.** Si no se pudo ni conectar, seguro que
  no se creó el trabajo. Si la conexión se cortó a mitad de un envío, antes de
  reintentar se busca en CUPS el título `aidyc:<job_id>`. El envío nunca se repite
  automáticamente dentro de la misma llamada.
- **Un trabajo que no se puede confirmar no se declara EXPIRADO** mientras CUPS no
  responda: podría estar ya en la cola de CUPS e imprimirse después.
- **Reintentos sin ruido**: mientras se reintenta, el trabajo sigue en `RECIBIDO`
  con el motivo en `error`; el historial guarda un solo aviso, no uno por intento.
  `ERROR` queda para fallos definitivos que alguien debe mirar.
- Medido en este equipo: ~33 MB de RAM, 0 ticks de CPU en 10 s de reposo;
  `systemd-analyze security`: exposición 1.7 (OK).

---

## 1. Diagnóstico de la arquitectura actual

### 1.1 Cómo está organizado AidyCOS

| Pieza | Dónde | Qué hace |
|---|---|---|
| CLI `aidycos` | `aidycos/` (Python ≥ 3.11, solo biblioteca estándar) | Lee manifiestos TOML (`aidycos/modules/*/module.toml`), resuelve dependencias y genera un plan `apt`. Los manifiestos solo llevan nombres de paquetes. |
| Instalador del perfil | `scripts/install-debian-profile.sh` (~1900 líneas, bash) | Es el instalador real: instala paquetes que faltan, copia apps a `/usr/local` y `~/.local`, crea unidades systemd y aplica ajustes. Se reaplica en cada actualización (`aidycos-update`, dos etapas: descargar y aplicar). |
| Lista de descargas | `scripts/lib-actualizar.sh` | Todo paquete nuevo del instalador debe estar aquí también (`tests/test_actualizar_etapas.py` lo comprueba). |
| Apps propias | `packaging/<app>/<paquete_python>/` | AidyLink, AidyShare, AidyShip, AidyCalc, AidyReloj, AidyCExplorer. Python + GTK 3 (PyGObject), sin dependencias pip. AidyCPaint vive en su propio repositorio (`aidycsolutions-ctrl/aidypaint`), como Jugoo: `scripts/lib-aidypaint.sh`. |
| Barra y Configuración | `packaging/jugoo-overlay/` | Overlay que AidyCOS aplica sobre Jugoo (`install.py` parchea el menú de Configuración). Servicios en `shell/servicios/`, páginas en `shell/widgets/configuraciones/`. |
| Servicios systemd | `packaging/systemd/`, `packaging/aidylink/*.service` | **Todos son de usuario** (`systemctl --user`): barra Jugoo, comprobación de actualizaciones, AidyLink. No hay ningún servicio de sistema propio todavía. |
| Pruebas | `tests/test_*.py` | `unittest`, sin privilegios; cargan módulos por ruta con `importlib`. |

Paquetes: no se construyen `.deb` propios. AidyC (el POS) sí llega como `.deb`
externo (`aidyc 37.7`, app Python congelada con CustomTkinter en `/opt/aidyc/AidyC`);
su código fuente **no** está en este repositorio.

### 1.2 Impresión que ya existe (reutilizable)

1. **`packaging/jugoo-overlay/shell/servicios/impresoras/service.py`** (1235 líneas):
   lista colas CUPS con `lpstat` (analiza salida en español e inglés), predeterminada,
   activar/desactivar, cancelar trabajos, crear colas con `lpadmin` (IPP Everywhere o raw),
   detecta térmicas por nombre/URI (`_RECEIPT_NAME_RE`), crea la cola raw **`Tickets`**
   para ESC/POS y fija papel 58×210 mm.
2. **Catálogo de impresoras compartidas** (`packaging/printers/shared-printers.json`,
   `scripts/apply-shared-printers.py`): se exporta un JSON con URIs de red y otros PCs
   crean colas CUPS que apuntan a ellas. Es **manual** (copiar el archivo) y, para
   impresoras USB, activa el compartido de CUPS (`cupsctl --share-printers`,
   `printer-is-shared=true`), que **no tiene autenticación**.
3. **ESC/POS y cajón**: `packaging/printers/escpos.json`, `scripts/apply-escpos-printer.py`
   y `scripts/aidycos-cajon`, que escribe el pulso `1B 70 00 19 FA` directo en
   `/dev/usb/lp0` (la Xprinter 0483:070b se atasca con libusb/CUPS). El instalador
   carga `usblp`, añade una regla udev y mete al usuario en `lp` y `lpadmin`.
4. **Página Configuración → Impresoras** (`printers_page.py`, GTK 3): lista, predeterminada,
   activar, vaciar cola, publicar/aplicar catálogo, abrir `system-config-printer`.
   **No existe** una sección «Dispositivos»; la ruta real hoy es Configuración → Impresoras.
5. **Descubrimiento LAN en AidyLink** (`packaging/aidylink/aidylink/discovery.py`,
   `pairing.py`, `netutil.py`): balizas UDP (puerto 47832) + barrido TCP de la subred
   como respaldo, emparejamiento por aprobación con un toque y código de grupo,
   mensajes firmados con HMAC. **No usa mDNS**: se diseñó así porque hay redes Wi-Fi
   que filtran multicast.
6. En el equipo: `cups 2.4.10`, `avahi-daemon 0.8`, `avahi-utils`, `python3-cups 2.0.4`,
   `openssl` y `cups-browsed` activos. El instalador **solo declara `cups-client`**:
   `cups` (servidor) y `avahi-daemon` llegan hoy por dependencias indirectas, no
   están garantizados.

### 1.3 Conclusiones del diagnóstico

- Hay una base CUPS sólida y probada para **gestionar colas locales**; AidyC Print no
  debe reescribirla, sino apoyarse en CUPS para lo local y añadir solo lo que falta:
  **red con autorización, cola persistente, idempotencia y estado de extremo a extremo**.
- AidyC Print será el **primer servicio de sistema** de AidyCOS (no de usuario), porque
  debe funcionar sin sesión abierta. Esto es nuevo en el instalador y hay que hacerlo
  con cuidado (usuario propio, `StateDirectory`, endurecimiento).
- El POS es un binario congelado que imprime por CUPS a la impresora predeterminada.
  La integración que no exige recompilarlo es un **backend de CUPS** (ver §2.5).
- El compartido CUPS actual (`enable_lan_sharing`) contradice el requisito «no permitir
  que cualquier dispositivo imprima libremente». Hay que decidir qué hacer con él (§7, R4).

### 0.2 Estado de la Fase 2 (2026-12-24)

El usuario dio por buena la Fase 1 y pidió empezar la Fase 2. Implementada y
pendiente de aprobación: `security.py` (certificado, tokens, código de
emparejamiento, filtro de LAN, límite de peticiones), `lan_server.py` (API `/v1`),
`lan_client.py`, `discovery.py` (Avahi), `network.py` (comparticiones, equipos,
servidores) y el contrato completo en [`API.md`](API.md). Esquema SQLite v2 (migra
la v1 sin tocar los trabajos).

Probado: 42 pruebas nuevas con dos equipos en la misma máquina (TLS real), y a mano
con dos servicios reales en este equipo: se encontraron por mDNS en la LAN
(192.168.1.57), se emparejaron, imprimieron uno en el otro y el reenvío con la misma
clave no duplicó. Con la LAN activa: ~33 MB de RAM por proceso. `openssl` y
`avahi-publish-service` funcionan con el endurecimiento de la unidad (probado con
`systemd-run`). Falta: probar entre dos equipos físicos distintos.

Decisiones tomadas durante la implementación:

- **El servidor LAN solo existe si hay alguna cola compartida.** Sin compartir nada,
  el servicio no abre ningún puerto (igual que en la Fase 1).
- **Compartir con AidyC Print no toca CUPS.** El compartido de CUPS de la cola (botón
  «Compartir con otros PCs» de Configuración → Impresoras) sigue como esté;
  `aidyc-print status` avisa si una USB está compartida por CUPS. Quitarlo es un cambio
  de configuración de CUPS: queda para cuando el usuario lo decida (§0, punto 4).
- **Emparejamiento con compromiso** (`commitment = sha256(nonce)` antes de conocer el
  `server_nonce`) y código de 6 cifras que incluye la huella TLS: un intermediario no
  puede buscar valores que den el mismo código. Detalle en `API.md` §5.4.
- **Administración = grupo `lpadmin`** (o root), comprobado con `SO_PEERCRED`: el mismo
  permiso que ya pide CUPS para administrar impresoras. Consultar no lo exige.
- **El token en claro se guarda en el servidor solo hasta que el cliente lo usa** por
  primera vez o vence la solicitud (10 min); después, solo su SHA-256.
- **La conversión a ESC/POS la hace el equipo que imprime**, con el ancho y la página
  de códigos de su impresora. El cliente manda el documento tal cual.
- **Caducidad en relativo** (`expires_in`): los relojes de dos equipos pueden no coincidir.
- **Entrega con reintentos básicos ya en la Fase 2**: el despachador de la Fase 1 ya
  tenía espera creciente y caducidad, y sin ellos un equipo apagado dejaba trabajos
  colgados. `PUT /v1/jobs/{job_id}` es idempotente. Se distingue «no llegó a conectar»
  (seguro que no llegó) de «se cortó después» (pudo llegar: antes de caducar o
  cancelar se pregunta al otro equipo). La Fase 3 añade las pruebas de red adversas
  (proxy que corta en cada punto) y lo que salga de ellas.
- **Los reintentos no llenan el historial**: el ciclo PENDIENTE ⇄ ENVIANDO deja un
  solo evento y un solo aviso.
- **Nueva IP por DHCP**: si un equipo emparejado no responde, se busca otra vez por
  mDNS (como mucho una vez por minuto); se identifica por `server_id`, no por IP.
- **Pendiente para la Fase 6**: mientras un trabajo remoto está activo se consulta su
  estado cada 2 s (una conexión TLS por consulta). Si una impresora se queda horas
  detenida con un trabajo, conviene espaciar las consultas.

### 0.3 Estado de la Fase 3 (2026-12-24)

- **Outbox en su propio hilo** con su propio cerrojo. Antes, la entrega a otro equipo
  y CUPS compartían hilo y cerrojo: un equipo apagado (hasta 10 s por intento) retrasaba
  los tickets locales. Ahora no (prueba `test_slow_network_never_delays_local_printing`).
- **Un equipo que no responde se intenta una vez por vuelta**, no una vez por trabajo
  pendiente; los demás trabajos hacia él reciben el mismo próximo intento y el mismo aviso.
- **Proxy de pruebas** (`FlakyProxy` en `tests/test_aidyc_print_red.py`) entre los dos
  equipos, que corta antes del TLS, a mitad del documento, tras la petición perdiendo la
  respuesta, o retrasa la respuesta más que el tiempo de espera. En todos los casos y
  encadenándolos todos: un solo trabajo en el servidor y uno solo en CUPS.
- **El servidor no registra nada si el documento llega cortado** y no deja restos en el
  spool; un corte de red ya no deja una traza de error en el log, solo una línea informativa.
- **Sin tickets de sesión TLS 1.3** en el servidor (`num_tickets = 0`): cada petición
  abre su conexión y no reanuda sesiones; así no gasta bytes ni CPU en ellos.
- `next_attempt_at` en la API y en `aidyc-print job`.
- Cubierto también: reinicio del cliente con trabajos pendientes, caída del servidor entre
  «enviar a CUPS» y «guardar el id», espera creciente hasta el tope, respuesta
  reintentable (429) frente a definitiva (415), cancelar tras perder la respuesta y
  cancelar algo que ya terminó allí (409 con el estado real).

---

## 2. Propuesta de arquitectura

### 2.1 Principios

1. **CUPS sigue siendo el dueño de las impresoras locales.** AidyC Print nunca habla
   con el hardware: entrega trabajos a CUPS y lee su estado.
2. **Un solo proceso, ambos roles.** `aidyc-print-service` es servidor y cliente a la vez;
   cada rol se activa por configuración (compartir ≥ 1 impresora → escucha en la LAN).
3. **La cola persistente es la única fuente de verdad** del estado de un trabajo.
4. **Nada se imprime dos veces por un reintento**: identificadores generados por el
   cliente y guardados antes del primer envío.
5. **Honestidad del estado**: «recibido», «en cola de CUPS» y «completado» son estados
   distintos, y «completado» no se presenta como «papel impreso» (§2.4).
6. **Ligero**: biblioteca estándar de Python + `python3-cups`; sin consumo en reposo.

### 2.2 Componentes

```text
aidyc-print-service  (systemd, usuario de sistema «aidyc-print»)
├─ cups_local    Lista colas, envía trabajos y lee su estado (pycups → cupsd local)
├─ store         SQLite (WAL): trabajos de salida, de entrada, equipos, comparticiones
├─ lan_server    HTTPS en la LAN (solo si se comparte algo). API /v1 para otros PCs
├─ outbox        Hilo que entrega trabajos pendientes a servidores remotos, con reintentos
├─ discovery     Publica y busca _aidyc-print._tcp con Avahi; caché por server_id
├─ pairing       Emparejamiento, tokens por equipo, certificado TLS propio
├─ escpos        Construye ESC/POS (texto, corte, cajón, ancho 58/80 mm)
└─ local_api     HTTP sobre socket Unix /run/aidyc-print/aidyc-print.sock

Clientes locales del socket:
├─ aidyc-print (CLI)          aidyc-print send / jobs / cancel / pair / status
├─ aidyc_print (biblioteca)   aidyc_print.print(documento, printer_id)
├─ backend CUPS «aidycprint»  colas locales que reenvían a impresoras remotas
└─ Configuración → Impresoras (overlay de Jugoo, GTK 3)
```

### 2.3 Identificadores

- `server_id`: UUID generado en la instalación y guardado en `/var/lib/aidyc-print`.
  Identifica al equipo aunque cambie de IP o de nombre. Evita duplicados.
- `display_name`: nombre visible configurable («CAJA PRINCIPAL»); por defecto el hostname.
- `printer_id`: `<server_id>/<cola_cups>` (ej. `4f1c…/Tickets`). Una impresora local
  usa el `server_id` propio, así la API es la misma para locales y remotas.
- `job_id`: UUID v4 generado **por el cliente** y guardado en SQLite antes del primer envío.
- `idempotency_key` (opcional): la pone el módulo que imprime (ej. `FACT-000123`).
  Si el POS pide dos veces la misma factura con la misma clave, se devuelve el trabajo
  existente en vez de crear otro.

### 2.4 Estados de un trabajo

El enunciado pide siete estados; propongo **uno más, `EN_COLA`**, porque es la única
forma de cumplir el requisito de distinguir «recibido por el servidor» de «aceptado
por CUPS».

| Estado | Significado exacto | Quién lo fija |
|---|---|---|
| `PENDIENTE` | Guardado en el cliente; aún no entregado | cliente |
| `ENVIANDO` | Transferencia en curso | cliente |
| `RECIBIDO` | El servidor lo guardó en disco y respondió 201/200 | servidor |
| `EN_COLA` | CUPS aceptó el trabajo y le dio un id (`job-state` pending/held) | servidor |
| `IMPRIMIENDO` | CUPS lo está procesando (`job-state` = processing) | servidor |
| `COMPLETADO` | CUPS terminó de enviar los datos a la impresora (`job-state` = completed) | servidor |
| `ERROR` | Falló; `error_code` dice si es reintentable o definitivo | ambos |
| `CANCELADO` | Cancelado por el usuario | ambos |
| `EXPIRADO` | Venció antes de llegar a CUPS; se conserva con fecha, motivo y origen, y se puede reenviar | ambos |

**`COMPLETADO` no garantiza papel impreso.** CUPS da un trabajo por terminado cuando
el backend entregó los bytes. Una térmica sin papel o una láser atascada pueden no
imprimirlo. La interfaz dirá «Enviado a la impresora», nunca «Impreso». Cuando el
hardware lo permita (IPP con `printer-state-reasons`, o ESC/POS `DLE EOT` en térmicas
que respondan), se mostrará además el aviso de la impresora (sin papel, tapa abierta).

Transiciones válidas (cualquier otra se rechaza en código y en pruebas):

```text
PENDIENTE → ENVIANDO → RECIBIDO → EN_COLA → IMPRIMIENDO → COMPLETADO
ENVIANDO  → PENDIENTE   (fallo de red: se reintenta)
cualquiera no terminal → ERROR | CANCELADO
PENDIENTE | RECIBIDO | ERROR (reintentable) → EXPIRADO   (solo antes de llegar a CUPS)
ERROR (reintentable) → PENDIENTE | RECIBIDO
```

Un trabajo local (Fase 1) nace en `RECIBIDO`: el servicio ya lo tiene en disco.
`PENDIENTE` y `ENVIANDO` son del trabajo que sale hacia otro equipo (desde la Fase 2).

Categorías y caducidad: `ticket` y `comanda` 2 h; `factura` y `documento` 24 h.
Si el módulo no indica categoría: `ticket` para colas ESC/POS y `documento` para el resto.
El POS debe enviar `factura` cuando imprime una factura en la térmica.

### 2.5 Integración con AidyC POS y otros módulos (tres vías, mismo núcleo)

1. **Backend de CUPS `aidycprint`** (recomendado para el POS actual, sin recompilarlo).
   AidyC Print crea en el cliente una cola CUPS normal, p. ej.
   `Tickets_CAJA_PRINCIPAL`, con URI `aidycprint://<server_id>/Tickets`. Cualquier app
   que imprima por CUPS (AidyC, Firefox, OnlyOffice) la ve en su diálogo. El backend
   (un script Python pequeño en `/usr/lib/cups/backend/`) entrega los bytes al socket
   local y espera la confirmación `RECIBIDO` del servidor hasta un tiempo límite; los
   reintentos los hace solo `outbox`, nunca CUPS, para no tener dos colas reintentando.
2. **Biblioteca `aidyc_print`** para módulos Python de AidyCOS:
   ```python
   import aidyc_print
   job = aidyc_print.print("factura.pdf", printer_id, idempotency_key="FACT-000123",
                           options={"copies": 1})
   job.wait(until="EN_COLA", timeout=10)   # o job.status()
   ```
   Solo biblioteca estándar; habla con el socket local. Se puede copiar dentro de
   AidyC cuando se recompile.
3. **CLI** `aidyc-print send --printer <id> --key FACT-000123 factura.pdf` para scripts
   y para apps en otros lenguajes.

### 2.6 Formatos y conversión

- **PDF, PostScript, imágenes, texto**: se envían tal cual con su `document-format`;
  CUPS aplica sus filtros solo si la impresora lo necesita. AidyC Print no convierte.
- **ESC/POS**: se entrega como `application/vnd.cups-raw` a una cola raw (la `Tickets`
  que ya crea AidyCOS). Los bytes llegan intactos al hardware.
- **Texto para térmica**: si el destino es una cola ESC/POS, `escpos` lo maqueta
  (32 columnas a 58 mm, 48 a 80 mm, página de códigos configurable) y añade las
  opciones pedidas: `cut` (`GS V`), `drawer` (`ESC p`), `feed`.
- El servidor declara por impresora qué formatos acepta (`formats`) y si es ESC/POS
  (`escpos: {width_mm, cut, drawer}`); el cliente rechaza antes de enviar (415) lo
  que no corresponde.

---

## 3. Diagramas de comunicación

### 3.1 Componentes entre dos equipos

```mermaid
flowchart LR
  subgraph PC1["PC 1 · CAJA 2 (cliente)"]
    POS["AidyC POS"] -->|lp / diálogo de impresión| CUPS1["cupsd local"]
    CUPS1 -->|backend aidycprint| SOCK1["socket Unix<br/>/run/aidyc-print/aidyc-print.sock"]
    LIB["Módulos AidyCOS<br/>aidyc_print.print()"] --> SOCK1
    UI1["Configuración → Impresoras"] --> SOCK1
    SOCK1 --> SVC1["aidyc-print-service"]
    SVC1 --- DB1[("SQLite<br/>outbox")]
  end

  subgraph PC2["PC 2 · CAJA PRINCIPAL (servidor)"]
    SVC2["aidyc-print-service"] --- DB2[("SQLite<br/>inbox")]
    SVC2 -->|pycups / IPP local| CUPS2["cupsd local"]
    CUPS2 -->|USB raw| TERM["EPSON TM-T20"]
    CUPS2 -->|IPP| HP["HP LaserJet"]
  end

  SVC1 <-->|"mDNS _aidyc-print._tcp<br/>(descubrimiento)"| SVC2
  SVC1 ==>|"HTTPS /v1 · token por equipo<br/>certificado fijado al emparejar"| SVC2
```

### 3.2 Secuencia de un trabajo con caída de red

```mermaid
sequenceDiagram
  participant POS as AidyC POS (PC 1)
  participant C as aidyc-print (PC 1)
  participant S as aidyc-print (PC 2)
  participant K as CUPS (PC 2)

  POS->>C: imprimir factura (key FACT-123)
  C->>C: guarda job_id=J1, PENDIENTE
  C-->>POS: J1 aceptado
  C->>S: PUT /v1/jobs/J1 (ENVIANDO)
  Note over C,S: se corta la red: no llega respuesta
  C->>C: vuelve a PENDIENTE, espera (2 s, 5 s, 15 s…)
  Note over C,S: mDNS ve que PC 2 vuelve
  C->>S: PUT /v1/jobs/J1 (mismo id, mismo hash)
  alt S ya lo tenía
    S-->>C: 200 estado actual (no se crea otro)
  else primera vez
    S->>S: guarda en disco
    S-->>C: 201 RECIBIDO
    S->>K: enviar (título "aidyc:J1")
    K-->>S: job 57 → EN_COLA
  end
  loop mientras esté activo
    C->>S: GET /v1/jobs/J1
    S-->>C: IMPRIMIENDO → COMPLETADO
  end
```

---

## 4. Estructura de directorios propuesta

Sigue la convención de las demás apps (`packaging/<app>/<paquete>/`). No se toca
`aidycos/` salvo para añadir el manifiesto del módulo.

```text
packaging/aidyc-print/
├── README.md
├── aidyc_print/                 # paquete Python (servicio + biblioteca cliente)
│   ├── __init__.py              # API pública: print(), jobs(), cancel(), printers()
│   ├── __main__.py              # python3 -m aidyc_print
│   ├── cli.py                   # aidyc-print send|jobs|cancel|pair|status|serve
│   ├── config.py  paths.py
│   ├── models.py                # estados, transiciones, dataclasses
│   ├── store.py                 # SQLite, esquema y migraciones versionadas
│   ├── cups_local.py            # interfaz CupsBackend + implementación pycups
│   ├── escpos.py
│   ├── lan_server.py            # API /v1 (HTTPS)
│   ├── outbox.py                # entrega, reintentos, sondeo de estado
│   ├── discovery.py             # Avahi: publicar y buscar
│   ├── pairing.py               # tokens, emparejamiento, certificado
│   ├── local_api.py             # socket Unix
│   └── client.py                # cliente del socket (usado por __init__ y cli)
├── backend/aidycprint           # backend de CUPS
├── systemd/aidyc-print.service
├── sysusers.d/aidyc-print.conf
└── tmpfiles.d/aidyc-print.conf

packaging/jugoo-overlay/shell/servicios/impresoras/aidyc_print.py   # cliente para la UI
packaging/jugoo-overlay/shell/widgets/configuraciones/printers_page.py  # se amplía

aidycos/modules/aidyc-print/module.toml
scripts/install-aidyc-print.sh   scripts/uninstall-aidyc-print.sh
tests/test_aidyc_print_*.py      tests/aidyc_print_fakes.py   # CUPS y red simulados
docs/aidyc-print/ARQUITECTURA.md  docs/aidyc-print/API.md
```

Datos en el equipo:

```text
/etc/aidyc-print/config.toml        # rol, puerto, límites (conffile, no se pisa)
/var/lib/aidyc-print/aidyc-print.db # SQLite: trabajos, equipos, comparticiones
/var/lib/aidyc-print/spool/         # documentos en tránsito (se borran al terminar)
/var/lib/aidyc-print/tls/           # certificado y clave propios (0600)
/run/aidyc-print/aidyc-print.sock   # API local (0660, grupo aidyc-print)
```

---

## 5. Selección tecnológica justificada

| Necesidad | Elección | Por qué | Descartado |
|---|---|---|---|
| Lenguaje | **Python 3 (stdlib)** | Todo AidyCOS es Python; el trabajo es de E/S, no de CPU; sin cadena de compilación ni binarios por arquitectura; las pruebas siguen el estilo del repo. Consumo estimado: 25–35 MB RSS, ~0 % CPU en reposo. | **Rust**: menos RAM (~5 MB), pero añade toolchain, compilación cruzada y un segundo lenguaje que mantener, sin ganancia visible en una cola de pocos trabajos por minuto. |
| Impresoras locales | **CUPS vía `python3-cups`** (pycups) | Da `job-state` y `job-state-reasons` exactos sin analizar texto traducido de `lpstat`; envío con `document-format` y opciones; cancelar por id. Paquete Debian pequeño, ya instalado aquí. | Analizar `lpstat` (lo hace la UI actual): depende del idioma y no da el estado de un trabajo con precisión. |
| Descubrimiento | **Avahi**: publicar con `avahi-publish-service` (proceso hijo) y buscar con `avahi-browse -prk` | El anuncio muere con el servicio, así los otros equipos ven la baja enseguida; salida parseable y fácil de simular en pruebas; `avahi-utils` es mínimo. | D-Bus de Avahi con GLib: añade el bucle de GLib al demonio. Balizas UDP propias (AidyLink): se dejan solo como posible respaldo (R1). |
| Transporte | **HTTPS** con `http.server` + `ssl` de la stdlib | Sin dependencias; TLS protege facturas (datos personales) y tokens en Wi-Fi. Certificado autofirmado generado con `openssl` al instalar y **fijado** en el cliente al emparejar. | HTTP plano: los tokens y documentos viajarían legibles en la red. IPP directo entre equipos: no da autorización por equipo ni idempotencia. |
| Persistencia | **SQLite** (`sqlite3`, WAL) | Transacciones atómicas para el cambio de estado; un archivo; viene con Python. | — |
| Servicio | **systemd de sistema** | Funciona sin sesión; `Restart=on-failure`; `StateDirectory`/`RuntimeDirectory`; logs en journald; endurecimiento (`ProtectSystem=strict`, `NoNewPrivileges`, etc.). | Servicio de usuario como AidyLink: no cumple «sin sesión abierta». |

Dependencias nuevas a declarar: `cups`, `cups-client`, `avahi-daemon`, `avahi-utils`,
`libnss-mdns`, `python3-cups`, `openssl`. Todas son paquetes oficiales de Debian 13 y
la mayoría ya están en un equipo AidyCOS.

### 5.1 Seguridad

- **Emparejamiento**: el cliente pide acceso (`POST /v1/pair`); el servidor muestra la
  solicitud en Configuración → Impresoras (o `aidyc-print pair approve`) con un código
  de 6 dígitos que ambos equipos muestran. Al aprobar, el servidor emite un **token
  aleatorio de 32 bytes por equipo** (se guarda solo su hash) y el cliente fija la
  huella del certificado del servidor.
- **Control de acceso por impresora**: cada compartición lista qué equipos pueden usarla
  (por defecto: todos los emparejados). Revocar un equipo invalida su token.
- **Validación**: tamaño máximo (20 MB general, 1 MB ESC/POS, configurable), formatos
  permitidos por impresora, metadatos con esquema estricto, hash SHA-256 del contenido.
- **Repetición y abuso**: TLS impide reutilizar peticiones capturadas; la idempotencia
  impide duplicados; límite de peticiones por equipo y por IP (429); `/v1/pair` con
  límite más estricto.
- **Fuera de Internet**: escucha solo en interfaces de LAN y rechaza origen fuera de
  rangos privados (RFC 1918, link-local, ULA IPv6). El anuncio mDNS no sale de la subred.
- **API local**: socket Unix `0660`, grupo `aidyc-print`; las operaciones de
  administración (compartir, aprobar equipos) exigen además el grupo `lpadmin`
  (comprobado con `SO_PEERCRED`).
- **Mínimo privilegio**: el servicio corre como `aidyc-print`, sin root; no crea ni
  borra colas CUPS del sistema (eso sigue en la UI con `lpadmin`), solo envía y cancela
  sus propios trabajos.

---

## 6. API de comunicación (resumen; contrato completo en `API.md` en la Fase 2)

### 6.1 Entre equipos (HTTPS, puerto 8631/tcp configurable, prefijo `/v1`)

| Método y ruta | Auth | Uso | Respuestas |
|---|---|---|---|
| `GET /v1/health` | no | Disponibilidad: `{server_id, name, version, api}` | 200 |
| `POST /v1/pair` | no (limitado) | Pedir emparejamiento | 202 `{request_id, code}`, 429 |
| `GET /v1/pair/{request_id}` | no | Recoger token al aprobarse | 200 `{token, cert_sha256}`, 202 pendiente, 403 rechazado, 410 caducado |
| `GET /v1/printers` | token | Impresoras compartidas con este equipo | 200, 401 |
| `PUT /v1/jobs/{job_id}` | token | Registrar trabajo (idempotente) | 201 creado, 200 ya existía, 401, 403, 404 impresora, 409 mismo id con otro contenido, 413, 415, 422, 429, 503 CUPS caído |
| `GET /v1/jobs/{job_id}` | token | Estado | 200, 404 |
| `POST /v1/jobs/{job_id}/cancel` | token | Cancelar | 200, 404, 409 ya terminado |
| `GET /v1/jobs?since=&limit=` | token | Historial de **ese** equipo | 200 |

`PUT /v1/jobs/{job_id}`: el cuerpo son los bytes del documento (sin base64, para no
duplicar memoria) y los metadatos van en la cabecera `AidyC-Job` (JSON, ≤ 8 KB):

```json
{
  "printer": "Tickets",
  "format": "application/vnd.cups-raw",
  "sha256": "9f2c…",
  "size": 1834,
  "title": "Factura FACT-000123",
  "idempotency_key": "FACT-000123",
  "options": {"copies": 1, "cut": true, "drawer": false},
  "created_at": "2026-12-23T15:04:05Z"
}
```

Respuesta de estado (igual en 200/201 y en `GET`):

```json
{
  "job_id": "1b4e…",
  "printer": "Tickets",
  "state": "EN_COLA",
  "cups_job_id": 57,
  "attempts": 1,
  "printer_message": null,
  "error": null,
  "updated_at": "2026-12-23T15:04:06Z"
}
```

Errores con cuerpo uniforme: `{"error": {"code": "printer_not_shared", "message": "…", "retryable": false}}`.

### 6.2 Local (HTTP sobre `/run/aidyc-print/aidyc-print.sock`, prefijo `/local/v1`)

`GET servers` (descubiertos, con estado), `GET printers` (locales + remotas),
`POST print`, `GET jobs`, `GET jobs/{id}`, `POST jobs/{id}/cancel`, `POST discover`,
`POST test-page`, `PUT default`; administración: `PUT shares/{cola}`,
`GET/POST pairing/…`, `DELETE devices/{id}`.

---

## 7. Riesgos técnicos

| # | Riesgo | Mitigación |
|---|---|---|
| R1 | **mDNS bloqueado** en Wi-Fi con aislamiento de clientes o filtro multicast (por eso AidyLink usa balizas UDP + barrido TCP). | Añadir servidor a mano por IP o nombre; caché de la última dirección por `server_id`; si en pruebas reales falla a menudo, reutilizar el barrido de `aidylink/netutil.py` como respaldo. |
| R2 | **Doble impresión** si el servidor envía a CUPS y se cae antes de guardar el id de CUPS. | Estado intermedio guardado antes de llamar a CUPS; título del trabajo `aidyc:<job_id>`; al arrancar, reconciliar buscando ese título en CUPS antes de reenviar. Prueba específica que mata el proceso en ese punto. |
| R3 | **`COMPLETADO` ≠ impreso** (sin papel, atasco). Las térmicas USB raw no devuelven estado por CUPS. | Lenguaje honesto en la UI; mostrar `printer-state-reasons`; consulta `DLE EOT` opcional solo en modelos probados. |
| R4 | **El compartido CUPS actual no tiene autenticación** (`enable_lan_sharing`, catálogo `cups-shared`) y deja imprimir a cualquiera, saltándose AidyC Print. | Propuesta: las impresoras compartidas con AidyC Print no se comparten por CUPS; el botón actual se mantiene solo para impresoras de red directas (`ipp://` de la propia impresora). Requiere tu decisión. |
| R5 | **`cups-browsed`** crea colas automáticas de impresoras remotas: el usuario vería la misma impresora dos veces. | La UI agrupa por equipo y oculta las colas de `cups-browsed` que apuntan a un servidor AidyC Print conocido. |
| R6 | **Cajón y Xprinter**: `aidycos-cajon` escribe directo en `/dev/usb/lp0` mientras CUPS puede estar usando el mismo dispositivo. | El cajón remoto se envía como trabajo ESC/POS por la misma cola raw (serializado por CUPS); no se abre el dispositivo en paralelo. Probar con la Xprinter 0483:070b real antes de activarlo. |
| R7 | **Primer servicio de sistema**: errores de permisos, usuario, `StateDirectory`; desinstalación que borre el historial. | `sysusers.d`/`tmpfiles.d`; `uninstall` conserva `/var/lib/aidyc-print` salvo `--purge`; migraciones de esquema versionadas y probadas. |
| R8 | **Trabajos viejos que salen horas después** (factura impresa al día siguiente al volver el servidor). | Caducidad por categoría (2 h tickets/comandas, 24 h facturas/documentos) → `EXPIRADO` con fecha, motivo y origen; nunca se borra; reenvío manual. El documento se guarda 7 días en el spool para poder reenviarlo. |
| R9 | **Nombres repetidos** (`aidycos-pc` en varios equipos) o cambios de IP por DHCP. | Todo se indexa por `server_id`; el nombre es solo visual y editable. |
| R10 | **Memoria en equipos de 8 GB**: documentos grandes en RAM. | Lectura y escritura en streaming al spool; nunca base64; un hilo de envío; sondeo de estado solo mientras hay trabajos activos. |
| R11 | La UI vive en el overlay de Jugoo; Jugoo y su `main` los coordina Carlos. | Todo cambio de UI va en `packaging/jugoo-overlay` de AidyCOS, no en el repositorio de Jugoo. |

---

## 8. Plan de integración con AidyCOS

1. **Módulo**: `aidycos/modules/aidyc-print/module.toml` con sus paquetes; añadirlos
   también a `scripts/lib-actualizar.sh`.
2. **Instalador**: `scripts/install-aidyc-print.sh`, llamado desde
   `install-debian-profile.sh` como las demás apps. Pasos: paquetes → `sysusers`/`tmpfiles`
   → copiar el paquete a `/usr/local/lib/aidyc-print` → backend CUPS → certificado TLS
   si no existe → unidad systemd → `enable --now` → comprobación
   (`aidyc-print status` contra el socket). Idempotente: se reaplica en cada actualización
   sin perder `/etc/aidyc-print` ni `/var/lib/aidyc-print`.
3. **Usuarios**: el usuario de escritorio entra en el grupo `aidyc-print` (ya está en
   `lpadmin`). Hay que cerrar sesión una vez, como ya pasa con `lp`/`lpadmin`.
4. **Desinstalación**: `uninstall-debian-profile.sh` llama a `uninstall-aidyc-print.sh`
   (para y quita el servicio, el backend y las colas `aidycprint://`; conserva datos
   salvo `--purge`).
5. **Configuración → Impresoras**: se amplía la página existente con pestañas
   «En este equipo», «En la red», «Trabajos» y «Equipos autorizados», con el mismo
   estilo GTK/CSS que ya usa (`settings-page`, etc.). Si quieres la ruta
   «Configuración → Dispositivos → Impresoras», hay que crear esa sección en el
   overlay; hoy no existe.
6. **Paquete Debian**: el repositorio no construye `.deb` propios. Fase 7 instala con
   el script del perfil (convención actual). `scripts/install-aidyc-print.sh --destdir DIR`
   solo copia archivos (lo que haría `debian/rules`); sin `--destdir` además crea el
   usuario, activa el servicio y lo comprueba (lo que haría `postinst`). Una sola lógica.

---

## 9. Plan de pruebas

Todas con `unittest`, sin root ni hardware, siguiendo `tests/`.

**Dobles de prueba**
- `FakeCups`: implementa la interfaz `CupsBackend` con colas en memoria; se le puede
  ordenar «rechaza», «cuelga», «pasa a completed tras N sondeos», «CUPS caído».
- `FakeAvahi`: alimenta `discovery` con salida grabada de `avahi-browse -prk`
  (altas, bajas, duplicados IPv4/IPv6, mismo nombre con distinto `server_id`).
- Dos instancias reales del servicio en `127.0.0.1` con puertos y directorios
  temporales distintos.
- `FlakyProxy`: proxy TCP entre ambas que corta la conexión antes de enviar, tras
  enviar la petición o **tras recibir la respuesta del servidor y antes de entregarla**
  (el caso que provoca dobles impresiones).

| Área | Casos |
|---|---|
| Descubrimiento | alta, baja, cambio de IP, sin duplicados, nombre repetido |
| Impresoras | listar locales, compartir/dejar de compartir, formatos por cola |
| Cliente-servidor | health, printers, envío PDF/ESC/POS/texto, consulta de estado |
| Cola persistente | reinicio del cliente con trabajos `PENDIENTE`/`ENVIANDO` |
| Red | servidor apagado → `PENDIENTE` → vuelve → se entrega una sola vez |
| Reintentos | backoff, tope, caducidad, error definitivo vs reintentable |
| Idempotencia | mismo `job_id` 2×, misma `idempotency_key` 2×, mismo id con otro hash → 409, corte tras respuesta perdida |
| Autenticación | sin token, token revocado, equipo sin acceso a esa impresora, certificado distinto al fijado |
| Validación | 413, 415, 422, cabecera demasiado grande, origen no privado |
| Cancelación | antes de enviar, en `EN_COLA`, ya completado (409) |
| Errores de CUPS | CUPS caído (503 y reintento), trabajo abortado/detenido |
| Reinicio | matar el servidor entre «enviar a CUPS» y «guardar id» → reconciliación sin duplicar |
| ESC/POS | ancho 58/80 mm, corte, cajón, página de códigos |
| Instalador | el script no pisa `config.toml` ni la base de datos; paquetes también en `lib-actualizar.sh` |

**Integración manual** (Fase 6), en dos equipos reales: Celeron N5095/8 GB con la
Xprinter USB como servidor y otro AidyCOS por Wi-Fi como cliente; medir RSS y CPU en
reposo y con 100 tickets seguidos.

---

## 10. Fases

| Fase | Entrega | Criterio de hecho |
|---|---|---|
| 0 | Este documento | Aprobado |
| 1 | `models`, `store`, `cups_local`, `escpos`, servicio systemd y CLI local | Imprime en una cola local por la API local; pruebas con `FakeCups` y con CUPS real (**aprobada**) |
| 2 | `lan_server`, `discovery`, emparejamiento básico, `API.md` | Dos instancias se descubren e imprimen entre sí (**hecho, pendiente de aprobación**; §0.2) |
| 3 | `outbox`, reintentos, idempotencia, reconciliación | Todas las pruebas de red y de idempotencia en verde (**hecho, pendiente de aprobación**; §0.3) |
| 4 | Backend CUPS `aidycprint`, biblioteca `aidyc_print`, prueba con AidyC POS | Una factura del POS sale en la térmica de otro PC sin recompilar AidyC |
| 5 | Configuración → Impresoras ampliada | Todas las acciones del punto 8 del enunciado desde la UI |
| 6 | Endurecimiento, límites, pruebas de integración, medición en equipo modesto | RSS < 40 MB, CPU en reposo ≈ 0 |
| 7 | Instalador, desinstalador, actualización sin pérdida | Instalar, actualizar y quitar en un Debian 13 limpio conservando historial |
