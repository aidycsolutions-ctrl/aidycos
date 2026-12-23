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
    sub.add_parser("printers", help="impresoras de este equipo")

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
        for warning in data["warnings"]:
            print(f"aviso: {warning['message']}")
        return 0

    if args.command == "printers":
        printers = client.printers()
        if args.json:
            return _out_json(printers)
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
            print(f"{when}  {job['job_id']}  {job['queue']:<20} {_state(job):<24} {job['title']}")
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

    return 2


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
