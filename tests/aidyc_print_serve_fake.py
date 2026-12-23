"""Arranca el servicio real (``daemon.serve``) con CUPS simulado.

Lo usa test_aidyc_print_service.py como proceso aparte:
    python3 aidyc_print_serve_fake.py rejecting|normal
"""

from __future__ import annotations

import sys

from aidyc_print_fakes import FakeCups

from aidyc_print.cups_local import CupsRejected
from aidyc_print.daemon import serve

mode = sys.argv[1] if len(sys.argv) > 1 else "normal"
cups = FakeCups()
if mode == "rejecting":
    cups.submit_errors = [CupsRejected("not-accepting-jobs", retryable=True) for _ in range(1000)]
raise SystemExit(serve(cups=cups, socket_mode=0o600))
