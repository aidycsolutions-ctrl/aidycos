"""AidyC Print: impresión local y en red para AidyCOS.

API para módulos de AidyCOS (solo biblioteca estándar; habla con el servicio
``aidyc-print`` por su socket local)::

    import aidyc_print
    job = aidyc_print.print("factura.pdf", "Tickets", category="factura",
                            idempotency_key="FACT-000123")
    aidyc_print.wait(job["job_id"], until="EN_COLA")

«COMPLETADO» significa que CUPS terminó de enviar el documento a la
impresora; no prueba que el papel saliera.
"""

from __future__ import annotations

__version__ = "0.1.0"

from typing import Any

from .client import AidycPrintError, Client, ServiceUnavailable

__all__ = [
    "AidycPrintError",
    "Client",
    "ServiceUnavailable",
    "cancel",
    "job",
    "jobs",
    "print",
    "printers",
    "resend",
    "status",
    "test_page",
    "wait",
]


def _client() -> Client:
    return Client()


def print(document, printer: str, **kwargs: Any) -> dict[str, Any]:  # noqa: A001 - nombre pedido por la API
    """Envía ``document`` (bytes, ruta o archivo abierto) a ``printer`` (cola o printer_id)."""
    return _client().print(document, printer, **kwargs)


def printers() -> list[dict[str, Any]]:
    return _client().printers()


def jobs(**kwargs: Any) -> list[dict[str, Any]]:
    return _client().jobs(**kwargs)


def job(job_id: str) -> dict[str, Any]:
    return _client().job(job_id)


def cancel(job_id: str) -> dict[str, Any]:
    return _client().cancel(job_id)


def resend(job_id: str) -> dict[str, Any]:
    return _client().resend(job_id)


def status() -> dict[str, Any]:
    return _client().status()


def test_page(printer: str) -> dict[str, Any]:
    return _client().test_page(printer)


def wait(job_id: str, **kwargs: Any) -> dict[str, Any]:
    return _client().wait(job_id, **kwargs)
