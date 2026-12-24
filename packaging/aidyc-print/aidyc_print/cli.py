"""Comando ``aidyc-print``.

    aidyc-print status
    aidyc-print printers
    aidyc-print send factura.pdf --printer HP_Smart_Tank_WiFi --category factura --key FACT-1
    aidyc-print send ticket.txt --printer Tickets --cut --drawer
    aidyc-print jobs [--state EXPIRADO]
    aidyc-print job <id>
    aidyc-print cancel <id>
    aidyc-print resend <id>
    aidyc-print test-page Tickets
    aidyc-print serve            # lo usa systemd

Entre equipos (las acciones marcadas con * piden el grupo lpadmin):

    En el equipo que tiene la impresora:
      aidyc-print share Tickets        * compartirla en la LAN
      aidyc-print requests             * solicitudes de otros equipos (con su código)
      aidyc-print approve 123456       * autorizar si el código coincide
      aidyc-print devices / revoke ID  * equipos autorizados / quitar acceso
    En el equipo que imprime:
      aidyc-print servers --discover   buscar equipos en la red
      aidyc-print pair 192.168.1.20    * emparejar (muestra el código)
      aidyc-print printers             también las de otros equipos
      aidyc-print send ticket.txt --printer "CAJA PRINCIPAL/Tickets"
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from . import __version__
from .client import AidycPrintError, Client

_STATE_TEXT = {
    "PENDIENTE": "pendiente",
    "ENVIANDO": "enviando",
    "RECIBIDO": "recibido",
    "EN_COLA": "en cola de CUPS",
    "IMPRIMIENDO": "imprimiendo",
    "COMPLETADO": "enviado a la impresora",
    "ERROR": "error",
    "CANCELADO": "cancelado",
    "EXPIRADO": "expirado",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aidyc-print", description="AidyC Print")
    parser.add_argument("--version", action="version", version=f"aidyc-print {__version__}")
    parser.add_argument("--json", action="store_true", help="salida JSON")
    parser.add_argument("--socket", help="ruta del socket (por defecto /run/aidyc-print/aidyc-print.sock)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="ejecutar el servicio")
    serve.add_argument("--verbose", "-v", action="store_true")

    sub.add_parser("status", help="estado del servicio y avisos")
    printers = sub.add_parser("printers", help="impresoras de este equipo y de los emparejados")
    printers.add_argument("--local", action="store_true", help="solo las de este equipo")

    send = sub.add_parser("send", help="imprimir un archivo («-» lee de la entrada)")
    send.add_argument("file")
    send.add_argument("--printer", "-p", required=True, help="cola CUPS o printer_id")
    send.add_argument("--format", "-f", help="pdf, text, escpos, raw, ps, png, jpeg (por defecto: detectar)")
    send.add_argument("--category", "-c", help="ticket, comanda, factura o documento")
    send.add_argument("--title", "-t")
    send.add_argument("--key", "-k", dest="idempotency_key", help="clave para no imprimir dos veces")
    send.add_argument("--copies", type=int)
    send.add_argument("--cut", action="store_true", help="cortar papel (térmicas)")
    send.add_argument("--drawer", action="store_true", help="abrir cajón (térmicas)")
    send.add_argument("--wait", action="store_true", help="esperar a que termine")

    jobs = sub.add_parser("jobs", help="historial de trabajos")
    jobs.add_argument("--state", "-s", action="append", help="filtrar por estado (repetible)")
    jobs.add_argument("--limit", "-n", type=int, default=30)

    for name, text in (("job", "detalle e historial de un trabajo"), ("cancel", "cancelar"), ("resend", "reenviar a mano")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("job_id")

    test = sub.add_parser("test-page", help="imprimir una página de prueba")
    test.add_argument("printer")

    share = sub.add_parser("share", help="compartir una cola en la LAN (sin cola: listar)")
    share.add_argument("queue", nargs="?")
    unshare = sub.add_parser("unshare", help="dejar de compartir una cola")
    unshare.add_argument("queue")
    servers = sub.add_parser("servers", help="equipos con impresoras conocidos")
    servers.add_argument("--discover", "-d", action="store_true", help="buscar en la red (mDNS)")
    pair = sub.add_parser("pair", help="emparejar con otro equipo (IP o nombre)")
    pair.add_argument("address")
    pair.add_argument("--no-wait", action="store_true", help="no esperar la aprobación")
    pair_status = sub.add_parser("pair-status", help="seguir un emparejamiento pedido")
    pair_status.add_argument("server")
    pair_status.add_argument("--no-wait", action="store_true")
    forget = sub.add_parser("forget", help="olvidar un equipo emparejado")
    forget.add_argument("server")
    sub.add_parser("requests", help="solicitudes de emparejamiento recibidas")
    for name, text in (("approve", "autorizar una solicitud"), ("reject", "rechazar una solicitud")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("code", help="código de 6 cifras o identificador")
    sub.add_parser("devices", help="equipos autorizados a imprimir aquí")
    revoke = sub.add_parser("revoke", help="quitar el acceso a un equipo")
    revoke.add_argument("device_id")

    args = parser.parse_args(argv)

    if args.command == "serve":
        from .daemon import configure_logging, serve

        configure_logging(args.verbose)
        return serve()

    client = Client(args.socket)
    try:
        return _run(args, client)
    except AidycPrintError as error:
        if args.json:
            _out_json({"error": {"code": error.code, "message": error.message}})
        else:
            print(f"error: {error.message}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace, client: Client) -> int:
    if args.command == "status":
        data = client.status()
        if args.json:
            return _out_json(data)
        cups = "sí" if data["cups"]["reachable"] else "NO"
        print(f"AidyC Print {data['version']} — {data['display_name']} ({data['server_id']})")
        print(f"CUPS disponible: {cups} · impresoras: {data['cups']['printers']}")
        counts = ", ".join(f"{k}={v}" for k, v in sorted(data["jobs"].items())) or "ninguno"
        print(f"Trabajos: {counts}")
        lan = data.get("lan")
        if lan:
            if lan["listening"]:
                print(
                    f"En la red: escuchando en el puerto {lan['port']} · compartidas: "
                    f"{', '.join(lan['shares'])} · equipos autorizados: {lan['devices']}"
                )
                print(f"Huella del certificado: {lan['cert_sha256']}")
            else:
                print("En la red: no comparte impresoras")
            if lan["pending_requests"]:
                print(f"Solicitudes pendientes: {lan['pending_requests']} (aidyc-print requests)")
            if lan["servers"]:
                print(f"Emparejado con {lan['servers']} equipo(s)")
        for warning in data["warnings"]:
            print(f"aviso: {warning['message']}")
        return 0

    if args.command == "printers":
        printers = client.printers()
        remote = [] if args.local else client.remote_printers()
        if args.json:
            return _out_json(printers if args.local else {"printers": printers, "remote": remote})
        for item in printers:
            flags = [item["connection"]]
            if item["escpos"]:
                flags.append(f"ESC/POS {item['escpos']['width_mm']} mm")
            if item["is_system_default"]:
                flags.append("predeterminada del sistema")
            if not item["accepting"]:
                flags.append("no acepta trabajos")
            if item["cups_shared"]:
                flags.append("compartida por CUPS")
            print(f"{item['queue']:<24} {item['state']:<10} {', '.join(flags)}")
            if item["state_message"]:
                print(f"{'':<24} {item['state_message']}")
        if remote:
            print("\nEn otros equipos:")
            for item in remote:
                ref = f"{item['server']['name']}/{item.get('queue', '?')}"
                flags = [item.get("connection") or "?"]
                if item.get("escpos"):
                    flags.append(f"ESC/POS {item['escpos'].get('width_mm')} mm")
                if item.get("reachable") is False:
                    flags.append("NO RESPONDE (datos guardados)")
                print(f"{ref:<36} {item.get('state', '?'):<10} {', '.join(flags)}")
        return 0

    if args.command == "send":
        options: dict[str, Any] = {}
        if args.copies:
            options["copies"] = args.copies
        if args.cut:
            options["cut"] = True
        if args.drawer:
            options["drawer"] = True
        document: Any = sys.stdin.buffer.read() if args.file == "-" else args.file
        job = client.print(
            document,
            args.printer,
            format=args.format,
            category=args.category,
            title=args.title,
            idempotency_key=args.idempotency_key,
            options=options or None,
        )
        if args.wait:
            job = client.wait(job["job_id"], timeout=120)
        if args.json:
            return _out_json(job)
        note = "" if job.get("created", True) else " (ya existía: no se imprime otra vez)"
        print(f"{job['job_id']} {_state(job)}{note}")
        return 0 if job["state"] not in ("ERROR", "CANCELADO", "EXPIRADO") else 1

    if args.command == "jobs":
        items = client.jobs(states=[s.upper() for s in args.state] if args.state else None, limit=args.limit)
        if args.json:
            return _out_json(items)
        for job in items:
            when = time.strftime("%d/%m %H:%M", time.localtime(job["created_at"]))
            arrow = {"out": "→", "in": "←"}.get(job.get("direction"), " ")
            print(f"{when}  {job['job_id']}  {arrow} {job['queue']:<20} {_state(job):<24} {job['title']}")
        return 0

    if args.command == "job":
        job = client.job(args.job_id)
        if args.json:
            return _out_json(job)
        print(f"{job['job_id']}  {job['title']}")
        print(f"  impresora: {job['queue']} · formato: {job['format']} · categoría: {job['category']}")
        print(f"  origen: {job['origin']['name']} ({job['origin']['user'] or '?'})")
        print(f"  estado: {_state(job)} · intentos: {job['attempts']}")
        if job.get("error"):
            print(f"  error: {job['error']['message']}")
        if job.get("next_attempt_at") and job["state"] in ("PENDIENTE", "RECIBIDO", "ERROR"):
            when = time.strftime("%H:%M:%S", time.localtime(job["next_attempt_at"]))
            print(f"  próximo intento: {when}")
        if job.get("printer_message"):
            print(f"  impresora dice: {job['printer_message']}")
        if job.get("can_resend"):
            print(f"  se puede reenviar: aidyc-print resend {job['job_id']}")
        for event in job.get("events", []):
            when = time.strftime("%d/%m %H:%M:%S", time.localtime(event["at"]))
            print(f"  {when}  {event['from'] or '-':>11} → {event['to']:<11} {event['detail']}")
        return 0

    if args.command == "cancel":
        job = client.cancel(args.job_id)
        return _out_json(job) if args.json else _print_line(job)

    if args.command == "resend":
        job = client.resend(args.job_id)
        return _out_json(job) if args.json else _print_line(job)

    if args.command == "test-page":
        job = client.test_page(args.printer)
        return _out_json(job) if args.json else _print_line(job)

    return _run_network(args, client)


def _run_network(args: argparse.Namespace, client: Client) -> int:
    if args.command == "share":
        if args.queue:
            data = client.share(args.queue)
            shares = data["shares"]
        else:
            shares = client.shares()
        if args.json:
            return _out_json(shares)
        if not shares:
            print("No se comparte ninguna impresora. Para compartir: aidyc-print share <cola>")
        for item in shares:
            note = ""
            if item.get("exists") is False:
                note = "  (la cola ya no existe en CUPS)"
            elif item.get("cups_shared"):
                note = "  (aviso: CUPS también la comparte sin autenticación)"
            print(f"{item['queue']}{note}")
        return 0

    if args.command == "unshare":
        data = client.unshare(args.queue)
        return _out_json(data) if args.json else _ok(f"«{args.queue}» ya no se comparte.")

    if args.command == "servers":
        servers = client.discover() if args.discover else client.servers()
        if args.json:
            return _out_json(servers)
        if not servers:
            print("No se conoce ningún equipo. Busca con --discover o empareja: aidyc-print pair <IP>")
        for item in servers:
            if item["paired"]:
                state = "emparejado"
            elif item["pending_code"]:
                state = f"esperando aprobación (código {item['pending_code']})"
            else:
                state = "encontrado en la red"
            printers = ", ".join(item["printers"]) or "-"
            print(f"{item['name']:<24} {item['host']}:{item['port']:<6} {state:<34} {printers}")
            print(f"{'':<24} {item['server_id']}")
        return 0

    if args.command == "pair":
        result = client.pair(args.address)
        if args.json and args.no_wait:
            return _out_json(result)
        print(f"Emparejando con «{result['name']}».")
        print(f"Código: {result['code']}")
        print("Comprueba que el otro equipo muestra el mismo código y apruébalo allí:")
        print(f"  aidyc-print approve {result['code']}")
        if args.no_wait:
            return 0
        return _wait_pairing(client, result["server_id"], args.json)

    if args.command == "pair-status":
        if args.no_wait:
            result = client.pair_check(args.server)
            return _out_json(result) if args.json else _ok(result["status"])
        return _wait_pairing(client, args.server, args.json)

    if args.command == "forget":
        client.forget(args.server)
        return _ok(f"«{args.server}» olvidado.")

    if args.command == "requests":
        requests = client.pairing_requests()
        if args.json:
            return _out_json(requests)
        if not requests:
            print("No hay solicitudes pendientes.")
        for item in requests:
            left = max(0, int((item["expires_at"] - time.time()) / 60))
            print(f"código {item['code']}  «{item['name']}» desde {item['address']}  (vence en {left} min)")
        return 0

    if args.command in ("approve", "reject"):
        result = client.approve(args.code) if args.command == "approve" else client.reject(args.code)
        if args.json:
            return _out_json(result)
        verb = "autorizado" if result["status"] == "approved" else "rechazado"
        return _ok(f"«{result['name']}» {verb}.")

    if args.command == "devices":
        devices = client.devices()
        if args.json:
            return _out_json(devices)
        if not devices:
            print("Ningún equipo autorizado.")
        for item in devices:
            state = "revocado" if item["revoked_at"] else "autorizado"
            seen = (
                time.strftime("%d/%m %H:%M", time.localtime(item["last_seen_at"]))
                if item["last_seen_at"]
                else "nunca"
            )
            print(f"{item['name']:<24} {state:<11} visto: {seen:<12} {item['device_id']}")
        return 0

    if args.command == "revoke":
        client.revoke(args.device_id)
        return _ok("Acceso revocado.")

    return 2


def _wait_pairing(client: Client, server: str, as_json: bool, *, timeout: float = 600.0) -> int:
    deadline = time.monotonic() + timeout
    try:
        while True:
            result = client.pair_check(server)
            if result["status"] != "pending" or time.monotonic() >= deadline:
                break
            time.sleep(2)
    except KeyboardInterrupt:
        print(f"\nSigue pendiente. Para seguir esperando: aidyc-print pair-status {server}")
        return 1
    if as_json:
        _out_json(result)
    elif result["status"] == "paired":
        print(f"Emparejado con «{result['name']}». Sus impresoras: aidyc-print printers")
    elif result["status"] == "pending":
        print(f"Sin respuesta todavía. Para seguir esperando: aidyc-print pair-status {server}")
    else:
        print(f"No se emparejó: {result.get('message') or result['status']}")
    return 0 if result["status"] == "paired" else 1


def _ok(message: str) -> int:
    print(message)
    return 0


def _state(job: dict[str, Any]) -> str:
    text = _STATE_TEXT.get(job["state"], job["state"])
    if job["state"] == "ERROR" and job.get("error"):
        text += f": {job['error']['message']}"
    return text


def _print_line(job: dict[str, Any]) -> int:
    print(f"{job['job_id']} {_state(job)}")
    return 0


def _out_json(data: Any) -> int:
    json.dump(data, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0
