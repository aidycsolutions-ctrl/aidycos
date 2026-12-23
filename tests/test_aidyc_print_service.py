"""Servicio como proceso real, instalador y garantías de compatibilidad."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from aidyc_print_fakes import PACKAGE_DIR, ROOT

from aidyc_print.client import Client, ServiceUnavailable

TESTS = Path(__file__).resolve().parent
PDF = b"%PDF-1.4\nreinicio\n%%EOF\n"


class ServiceProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.env = dict(os.environ)
        self.env.update(
            AIDYC_PRINT_STATE_DIR=str(base / "state"),
            AIDYC_PRINT_RUNTIME_DIR=str(base / "run"),
            AIDYC_PRINT_CONFIG_DIR=str(base / "etc"),
            PYTHONPATH=os.pathsep.join([str(TESTS), str(PACKAGE_DIR)]),
        )
        self.env.pop("NOTIFY_SOCKET", None)
        self.socket = base / "run" / "aidyc-print.sock"
        self.proc: subprocess.Popen | None = None

    def tearDown(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self.tmp.cleanup()

    def start(self, mode: str) -> Client:
        self.proc = subprocess.Popen(
            [sys.executable, str(TESTS / "aidyc_print_serve_fake.py"), mode],
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        client = Client(self.socket, timeout=5)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                client.health()
                return client
            except ServiceUnavailable:
                time.sleep(0.05)
        self.fail("el servicio no arrancó: " + (self.proc.stderr.read().decode() if self.proc.stderr else ""))

    def stop(self) -> int:
        assert self.proc is not None
        self.proc.send_signal(signal.SIGTERM)
        rc = self.proc.wait(timeout=15)
        self.proc.stderr.close()
        return rc

    def test_sigterm_stops_cleanly_and_restart_resumes_queue(self) -> None:
        client = self.start("rejecting")
        server_id = client.health()["server_id"]
        job = client.print(PDF, "HP_Smart_Tank_WiFi", idempotency_key="REINICIO-1")
        time.sleep(0.3)
        self.assertEqual(client.job(job["job_id"])["state"], "RECIBIDO")
        self.assertEqual(self.stop(), 0)
        self.assertFalse(self.socket.exists(), "el socket se borra al parar")

        client = self.start("normal")
        self.assertEqual(client.health()["server_id"], server_id, "el equipo conserva su id")
        again = client.print(PDF, "HP_Smart_Tank_WiFi", idempotency_key="REINICIO-1")
        self.assertFalse(again["created"])
        self.assertEqual(again["job_id"], job["job_id"])
        done = client.wait(job["job_id"], until="EN_COLA", timeout=10, interval=0.1)
        self.assertEqual(done["state"], "EN_COLA")
        self.assertEqual(self.stop(), 0)


class InstallerTests(unittest.TestCase):
    def test_destdir_stages_files_with_paths_and_no_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as dest:
            result = subprocess.run(
                ["bash", str(ROOT / "scripts" / "install-aidyc-print.sh"), "--destdir", dest],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            root = Path(dest) / "usr" / "local"
            unit = (root / "lib/systemd/system/aidyc-print.service").read_text()
            self.assertIn("ExecStart=/usr/local/bin/aidyc-print serve", unit)
            self.assertNotIn("@", unit.replace("@system-service", ""))
            for line in (
                "User=aidyc-print",
                "Type=notify",
                "Restart=on-failure",
                "StateDirectory=aidyc-print",
                "RuntimeDirectory=aidyc-print",
                "ProtectSystem=strict",
                "ProtectHome=yes",
                "NoNewPrivileges=yes",
                "MemoryMax=128M",
                "WantedBy=multi-user.target",
            ):
                self.assertIn(line, unit)
            self.assertIn("u aidyc-print", (root / "lib/sysusers.d/aidyc-print.conf").read_text())
            self.assertTrue((root / "lib/aidyc-print/aidyc_print/engine.py").is_file())
            self.assertTrue((root / "share/aidyc-print/config.toml.example").is_file())
            self.assertTrue((root / "share/doc/aidyc-print/ARQUITECTURA.md").is_file())
            # Nada fuera del destino: ni /etc ni /var.
            self.assertEqual(sorted(p.name for p in Path(dest).iterdir()), ["usr"])
            launcher = root / "bin/aidyc-print"
            self.assertTrue(os.access(launcher, os.X_OK))
            env = dict(os.environ, PYTHONPATH=str(root / "lib/aidyc-print"))
            version = subprocess.run([str(launcher), "--version"], capture_output=True, text=True, env=env)
            self.assertIn("aidyc-print 0.1.0", version.stdout)

    def test_module_manifest_loads_and_plans(self) -> None:
        sys.path.insert(0, str(ROOT))
        from aidycos.distro import Distribution
        from aidycos.modules import load_modules
        from aidycos.plan import build_plan

        modules = load_modules()
        plan = build_plan(["aidyc-print"], modules, Distribution("debian", "13"), "apt")
        packages = {p for m in plan.modules for p in m.packages.get("apt", ())}
        self.assertTrue({"cups", "cups-client", "python3-cups"} <= packages)


class CompatibilityTests(unittest.TestCase):
    """AidyC Print no modifica la configuración de impresión existente."""

    FORBIDDEN_CUPS_ADMIN = (
        "addPrinter", "deletePrinter", "setDefault", "enablePrinter", "disablePrinter",
        "acceptJobs", "rejectJobs", "setPrinterShared", "adminSetServerSettings",
        "setPrinterDevice", "addPrinterOptionDefault", "setPrinterInfo",
    )
    FORBIDDEN_TOOLS = re.compile(r"\b(lpadmin|cupsctl|cupsaccept|cupsreject|cupsenable|cupsdisable|lpoptions)\b")

    def test_service_never_reconfigures_cups(self) -> None:
        for path in (PACKAGE_DIR / "aidyc_print").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            for name in self.FORBIDDEN_CUPS_ADMIN:
                self.assertNotIn(f'"{name}"', code, f"{path.name} usa {name}")
                self.assertNotIn(f".{name}(", code, f"{path.name} usa {name}")
            self.assertIsNone(self.FORBIDDEN_TOOLS.search(code.split('"""', 2)[-1]), path.name)

    def test_installers_do_not_touch_cups_queues(self) -> None:
        for name in ("install-aidyc-print.sh", "uninstall-aidyc-print.sh"):
            text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
            self.assertIsNone(self.FORBIDDEN_TOOLS.search(code), name)

    def test_existing_printing_files_are_untouched_by_profile_installer(self) -> None:
        # Fase 1: el instalador del perfil todavía no llama a AidyC Print.
        profile = (ROOT / "scripts" / "install-debian-profile.sh").read_text(encoding="utf-8")
        self.assertNotIn("install-aidyc-print", profile)


if __name__ == "__main__":
    unittest.main()
