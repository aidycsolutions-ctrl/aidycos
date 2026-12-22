# Corregir fallos de AidyCOS / Jugoo encontrados en un PC de pruebas

Claude: este archivo sale de un diagnóstico hecho el 2026-12-21 en un PC de pruebas
(Debian 13, Hyprland 0.55.2, Celeron N5095, 8 GB de RAM). Aplica las correcciones en
los repositorios de este computador de desarrollo. Todo lo necesario está aquí,
incluido el parche.

- `jugoo`: github.com/aidycsolutions-ctrl/jugoo — revisado en `579b405`
- `aidycos`: github.com/aidycsolutions-ctrl/aidycos — revisado en `5ca7fa0`

**Reglas**
- Antes de editar, mira el estado de git y si `main` avanzó desde esos commits. No pises cambios locales.
- Las rutas y líneas son de esos commits; compruébalas.
- No hagas commit ni push hasta que el usuario lo pida.
- **No ejecutes `apt` en un equipo con la barra Jugoo abierta y sin el arreglo 1**: puede bloquearlo.

Orden: 1 y 2 son urgentes; luego 3, 4 y 5; al final 6 y 7.

---

## 1. URGENTE (jugoo): la barra lanza `apt-get` sin fin y bloquea el PC

**Archivo:** `shell/servicios/descargas/paquetes.py`

**Causa (vista en vivo):** el círculo de descargas busca procesos `apt`/`apt-get`. Por
cada uno lanza `apt-get --print-uris …` y `apt-get -s …` para calcular el plan. En el
siguiente sondeo toma esas consultas por descargas nuevas y lanza otras dos por cada una.

**Medido durante una actualización:** 451 `apt-get`, carga de 0,8 a 401, memoria
disponible de 6 GB a 223 MB en unos 4 minutos. Al cerrar la barra y esos procesos, el
equipo se recuperó.

**Arreglo:** aplica el parche del final. Hace dos cosas:
- `orden_apt` devuelve `None` para consultas (`-s`, `--print-uris`, `--dry-run`…).
- `procesos_por_nombre` ignora los hijos directos de la propia barra (cubre también pacman).

**Comprobado:** consultas por ronda, sin parche 2, 4, 8, 16, 32, 64, 128; con parche
2, 0, 0, 0. Las 4 pruebas nuevas fallan sin el parche y pasan con él. No se ha probado
aún con una barra real abierta y un `apt` real.

**Verificar:** `python3 -m pytest shell/tests/test_descargas.py`. En el PC de pruebas,
`test_barra_cambia_gato_por_circulo` fallaba con y sin parche porque su LayerShellQt no
tiene `activateOnShow`; aquí puede pasar.

## 2. URGENTE (aidycos): proteger la actualización de equipos con la barra vieja

El arreglo 1 no basta para los equipos ya instalados: mientras se actualizan sigue
abierta la barra vieja, y el `apt-get` del instalador puede disparar el bucle.

**Archivos:** `scripts/install-debian-profile.sh`, `scripts/preparar-actualizacion.sh`

**Propuesta (sin probar):** el actualizador viejo ejecuta el instalador recién
descargado, así que la protección puede ir ahí:
- Antes del primer `apt-get` (también el de `preparar-actualizacion.sh`), si la barra
  en marcha no tiene el arreglo 1, cerrarla. No cerrar `--task-watcher`.
- Volver a abrirla al terminar **y también si la actualización falla** (`trap`).
- Ojo: `restart_jugoo_shell` no hace nada si `com.jugoo.Shell` no está en D-Bus. Si la
  barra se cerró antes, hay que llamar a `start_jugoo_bar` directamente.
- Avisar al usuario de que la barra desaparece durante la actualización.

Añade pruebas del cierre, de la reapertura y del caso de fallo.

## 3. (aidycos) Error de Hyprland: falta `config/jugoo_juegos.lua`

Tras actualizar, `hyprctl configerrors` muestra `module 'config.jugoo_juegos' not found`.
`jugoo_gaming.lua:7` lo carga con `pcall(require, …)`, pero Hyprland 0.55 lo marca igual.

**Archivo:** `scripts/apply-hypr-config.py`, diccionario `OPTIONAL_MODULES` (~línea 68).
Añadir:
```python
    "config/jugoo_juegos.lua": "-- Funciones de juego: lo reescribe Jugoo (Configuración → Juegos).\nreturn {}\n",
```
`return {}` deja activas las funciones de juego, como ahora. Comprueba el formato que
escribe `shell/servicios/escritorio/juegos_hypr.py` en jugoo y añade una prueba.

## 4. (aidycos) `aidylink.timer` crea un ciclo en systemd

En casi todos los arranques revisados: `Job timers.target/start deleted to break ordering cycle`.

**Archivo:** `packaging/aidylink/aidylink.timer`. Borrar de `[Unit]`:
```
Wants=graphical-session.target
After=graphical-session.target
```
Probado con `systemd-analyze --user verify` sobre copias: antes hay ciclo, después no.
`OnActiveSec=20s` conserva la espera. Comprueba en un arranque real que AidyLink inicia.
Existe otro ciclo con `foot-server.socket`; no se investigó.

## 5. (aidycos / hyprConfig) `hyprpm reload -n` queda colgado en cada sesión

`config/hyprfocus.lua:65` (repo CarlosJGO/hyprConfig) lo ejecuta al iniciar. Si no existe
`/var/cache/hyprpm/$USER`, hyprpm llama a `sudo mkdir` y espera una contraseña que nadie ve.

**Propuesta (sin probar):** ejecutarlo solo si esa carpeta existe. Puede hacerse en
hyprConfig o en `COMPAT_PATCHES` de `scripts/apply-hypr-config.py`, que ya modifica ese archivo:
```python
        ('hl.exec_cmd("hyprpm reload -n")',
         'hl.exec_cmd("[ ! -d /var/cache/hyprpm/$USER ] || hyprpm reload -n")'),
```

## 6. (jugoo) Fuga de memoria de la barra — causa NO encontrada

`python3 -m shell.qt` crece en reposo:
- Versión vieja (`d35861d`): 316 → 398 MB en 9,5 min (~8,6 MB/min), casi todo en `[heap]`,
  sin aumentar hilos ni descriptores.
- Versión nueva (`579b405`): 221 → 314 MB en unos 12,5 min (~7,5 MB/min). Sigue presente.

**Descartado con pruebas fuera de pantalla** (`QT_QPA_PLATFORM=offscreen`, render por software):
- 1.650 `bar.state` completos seguidos: memoria estable. También con `bar.live`.
- 1.500 cuadros de las funciones Cairo + `QImage` del fondo, aisladas: estable.

**No probado:** el dibujo real con Wayland/EGL. Empieza por:
1. `shell/qt/runtime/theme_background.py`: `_SceneClock` repinta cada 48 ms. Compara el
   crecimiento con `starfield` activado y desactivado.
2. El aviso de `qt-center.log`: `eglSwapBuffers failed with 0x300d, surface: 0x0`, que
   sugiere una ventana dibujándose sin superficie. Su relación con la fuga no está probada.
3. Si no aparece, `heaptrack` o cargar las ventanas de una en una.

Mide al menos 5 minutos tras el arranque y no des por buena una corrección sin comparar antes y después.

## 7. (jugoo / aidycos) Si la barra se cae, nada la vuelve a abrir

Hyprland la lanza al iniciar sesión (`autostart.lua:11` y `jugoo_autostart.lua:6`; revisa
si ambos se ejecutan). El proceso principal reabre a su hijo Qt si muere, pero nadie
vigila al principal. No se registró una caída así; es un riesgo visto en el código.

**Propuesta:** un servicio de usuario con `Restart=on-failure` y límite de reintentos.
Revisa `runtime_relaunch.py`, que cierra con `os._exit(0)` y lanza otra copia: dentro de un
servicio, systemd podría matar esa copia. Guarda también `qt-center.log` en
`~/.local/state/jugoo/` con tamaño limitado; hoy vive en `/run` y se borra al apagar.

---

## Prueba final en un PC de pruebas

Con 1 y 2 publicados, actualiza un solo equipo y vigila desde otra terminal:
```
watch -n2 'pgrep -c apt-get; cat /proc/loadavg; free -m'
```
Debe haber solo unos pocos `apt-get`, la barra debe volver sola y `hyprctl configerrors`
debe salir vacío. Si `apt-get` empieza a duplicarse, cierra la barra.

Al terminar, dile al usuario qué cambiaste, qué probaste y qué quedó pendiente.

---

## Parche del punto 1

Guárdalo como `jugoo-apt-en-bucle.patch` y ejecuta dentro de `jugoo`:
`git apply --check jugoo-apt-en-bucle.patch && git apply jugoo-apt-en-bucle.patch`.
Si no aplica porque el código cambió, haz el mismo cambio a mano.

````diff
diff --git a/shell/servicios/descargas/paquetes.py b/shell/servicios/descargas/paquetes.py
index fd8dff8..f8f0305 100644
--- a/shell/servicios/descargas/paquetes.py
+++ b/shell/servicios/descargas/paquetes.py
@@ -45,7 +45,10 @@ _FRONTENDS = {"yay": "yay", "paru": "paru", "pamac": "pamac"}
 
 def procesos_por_nombre(nombres: set[str], proc: Path = Path("/proc")) -> list[tuple[int, list[str]]]:
     lector = Lector(proc)
-    return [(p.pid, lector.argv(p.pid)) for p in tabla(proc).values() if p.comm in nombres]
+    # Lo que lanza la propia barra (el plan de apt o pacman) no es una descarga.
+    propio = os.getpid()
+    return [(p.pid, lector.argv(p.pid)) for p in tabla(proc).values()
+            if p.comm in nombres and p.ppid != propio]
 
 
 def _ancestros(pid: int, proc: Path = Path("/proc"), niveles: int = 6) -> list[tuple[str, str]]:
@@ -155,7 +158,28 @@ def orden_pacman(argv: list[str]) -> Orden | None:
     return Orden(plan + extra + ["--"] + objetivos, None)
 
 
+# Consultas de apt que no descargan ni instalan. Son las que lanza la propia barra
+# para calcular el plan: seguirlas lanzaba otras dos por cada una, sin fin.
+_APT_CONSULTA = {"--print-uris", "--simulate", "--just-print", "--dry-run", "--recon", "--no-act"}
+
+
+def _apt_solo_consulta(argv: list[str]) -> bool:
+    i = 1
+    while i < len(argv):
+        arg = argv[i]
+        i += 1
+        if arg in _APT_VALOR:
+            i += 1
+        elif arg in _APT_CONSULTA:
+            return True
+        elif re.fullmatch(r"-[a-zA-Z]+", arg) and arg[1] not in "oct" and "s" in arg:
+            return True  # -s, también agrupada: -qqs
+    return False
+
+
 def orden_apt(argv: list[str]) -> Orden | None:
+    if _apt_solo_consulta(argv):
+        return None
     programa = Path(argv[0]).name if argv else ""
     operacion = None
     banderas: list[str] = []
diff --git a/shell/tests/test_descargas.py b/shell/tests/test_descargas.py
index dc82f8a..2265b57 100644
--- a/shell/tests/test_descargas.py
+++ b/shell/tests/test_descargas.py
@@ -273,6 +273,31 @@ def test_apt_desde_aidycos(tmp_path, monkeypatch):
 
 # ------------------------------------------------------------ externos y servicio
 
+@pytest.mark.parametrize("argv", [
+    ["apt-get", "-y", "install", "curl"],
+    ["apt-get", "install", "--download-only", "-o", "DPkg::Lock::Timeout=300", "-y", "pipx"],
+    ["apt", "upgrade"],
+])
+def test_apt_no_sigue_sus_propias_consultas(argv):
+    """Cada consulta lanzaba otras dos: cientos de apt-get hasta trabar el equipo."""
+    orden = orden_apt(argv)
+    assert orden is not None
+    assert orden_apt(orden.plan) is None and orden_apt(orden.contar) is None
+    assert orden_apt(["apt-get", "-qqs", "install", "curl"]) is None
+
+
+def test_ignora_lo_que_lanza_la_propia_barra(tmp_path):
+    import os
+
+    from shell.servicios.descargas.paquetes import procesos_por_nombre
+
+    proc = _proc(tmp_path, {
+        70: ("pacman", ["pacman", "-Syu"], 1),
+        71: ("pacman", ["pacman", "-Sup"], os.getpid()),
+    })
+    assert procesos_por_nombre({"pacman"}, proc) == [(70, ["pacman", "-Syu"])]
+
+
 def test_carpeta_progreso(tmp_path):
     (tmp_path / "aidycos.json").write_text('{"titulo": "AidyCOS", "progreso": 0.4}')
     (tmp_path / "otro.json").write_text('{"titulo": "Otro"}')
````
