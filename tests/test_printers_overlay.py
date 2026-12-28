from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_service():
    service_path = (
        ROOT
        / "packaging"
        / "jugoo-overlay"
        / "shell"
        / "servicios"
        / "impresoras"
        / "service.py"
    )
    spec = importlib.util.spec_from_file_location("aidycos_printers_service", service_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PrintersOverlayTests(unittest.TestCase):
    def test_overlay_installs_printers_category(self) -> None:
        overlay = _load_overlay()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            schema = root / "shell" / "settings" / "schema.py"
            pages = root / "shell" / "widgets" / "configuraciones" / "pages.py"
            pane = root / "shell" / "widgets" / "configuraciones" / "pane.py"
            settings_overlay = root / "shell" / "widgets" / "configuraciones" / "overlay.py"
            style = root / "shell" / "style.css"
            for path in (schema, pages, pane, settings_overlay, style):
                path.parent.mkdir(parents=True, exist_ok=True)

            schema.write_text(
                'class CategoryId(str, Enum):\n'
                '    GENERAL = "general"\n'
                '    ATAJOS = "atajos"\n'
                '    AVANZADO = "avanzado"\n'
                "\n"
                "CATEGORY_META: dict[CategoryId, tuple[str, str]] = {\n"
                '    CategoryId.ATAJOS: ("Atajos", "Atajos de teclado activos (solo lectura)"),\n'
                '    CategoryId.AVANZADO: ("Avanzado", "Rendimiento e integraciones"),\n'
                "}\n",
                encoding="utf-8",
            )
            pages.write_text(
                "from .shortcuts_page import build_shortcuts_page\n"
                "\n"
                "def build_category_page(manager, category, *, on_change):\n"
                "    if category is CategoryId.ATAJOS:\n"
                "        return build_shortcuts_page()\n"
                "    return Gtk.Box()\n",
                encoding="utf-8",
            )
            pane.write_text(
                "def ordered_categories(manager: SettingsManager) -> tuple[CategoryId, ...]:\n"
                '    """Nav order for the live Settings UI (launcher settings mode).\n'
                "\n"
                "    ``CategoryId.ATAJOS`` is catalog-free (no SettingDef) so it never appears in\n"
                "    ``categories_present()``; insert it once before Avanzado for the real menu.\n"
                '    """\n'
                "    ordered = (CategoryId.GENERAL,) + tuple(\n"
                "        category\n"
                "        for category in manager.categories_present()\n"
                "        if category is not CategoryId.GENERAL\n"
                "    )\n"
                "    if CategoryId.ATAJOS in ordered:\n"
                "        return ordered\n"
                "    insert_at = len(ordered)\n"
                "    for index, category in enumerate(ordered):\n"
                "        if category is CategoryId.AVANZADO:\n"
                "            insert_at = index\n"
                "            break\n"
                "    return ordered[:insert_at] + (CategoryId.ATAJOS,) + ordered[insert_at:]\n",
                encoding="utf-8",
            )
            settings_overlay.write_text(
                "        ordered = (CategoryId.GENERAL,)\n"
                "        # Atajos is catalog-free (read-only registry page); always offer it.\n"
                "        if CategoryId.ATAJOS not in ordered:\n"
                "            insert_at = len(ordered)\n"
                "            for index, cat in enumerate(ordered):\n"
                "                if cat is CategoryId.AVANZADO:\n"
                "                    insert_at = index\n"
                "                    break\n"
                "            ordered = ordered[:insert_at] + (CategoryId.ATAJOS,) + ordered[insert_at:]\n"
                "        for category in ordered:\n"
                "            pass\n",
                encoding="utf-8",
            )
            style.write_text("/* base */\n", encoding="utf-8")

            overlay.install_printers(root)

            self.assertTrue(
                (root / "shell/servicios/impresoras/service.py").is_file()
            )
            self.assertTrue(
                (root / "shell/widgets/configuraciones/printers_page.py").is_file()
            )
            schema_text = schema.read_text(encoding="utf-8")
            self.assertIn('IMPRESORAS = "impresoras"', schema_text)
            self.assertIn('"Impresoras"', schema_text)
            self.assertIn("catálogo", schema_text)
            pages_text = pages.read_text(encoding="utf-8")
            self.assertIn("build_printers_page", pages_text)
            self.assertIn("CategoryId.IMPRESORAS", pages_text)
            self.assertIn("IMPRESORAS", pane.read_text(encoding="utf-8"))
            self.assertIn("IMPRESORAS", settings_overlay.read_text(encoding="utf-8"))
            self.assertIn("settings-printer-row", style.read_text(encoding="utf-8"))
            page_text = (
                root / "shell/widgets/configuraciones/printers_page.py"
            ).read_text(encoding="utf-8")
            self.assertIn("Compartir con otros PCs", page_text)
            self.assertIn("Aplicar catálogo", page_text)
            self.assertIn("ensure_shared_printers", page_text)

    def test_service_parses_spanish_lpstat(self) -> None:
        service = _load_service()
        calls = {
            ("lpstat", "-d"): "destino predeterminado del sistema: HP_Smart_Tank_WiFi\n",
            ("lpstat", "-a"): (
                "HP_Smart_Tank_585 aceptando peticiones desde mié 04 nov 2026 22:58:27\n"
                "HP_Smart_Tank_WiFi aceptando peticiones desde mié 04 nov 2026 23:05:19\n"
            ),
            ("lpstat", "-p"): (
                "la impresora HP_Smart_Tank_585 está inactiva.  activada desde mié 04 nov 2026 22:58:27\n"
                "la impresora HP_Smart_Tank_WiFi está inactiva.  desactivada desde mié 04 nov 2026 23:05:19\n"
            ),
            ("lpstat", "-v"): (
                "dispositivo para HP_Smart_Tank_585: ipp://localhost:60000/ipp/print\n"
                "dispositivo para HP_Smart_Tank_WiFi: ipp://HP644ED794640E.local:631/ipp/print\n"
                "dispositivo para Xprinter_XP58: usb://YICHIP3121/POS-58?serial=1\n"
            ),
        }

        def fake_run(argv, **_kwargs):
            tool = Path(argv[0]).name
            key = (tool, *argv[1:])

            class Result:
                returncode = 0
                stdout = calls[key]
                stderr = ""

            return Result()

        original_run = service.subprocess.run
        original_which = service.shutil.which
        original_access = service.os.access
        service.subprocess.run = fake_run
        service.shutil.which = lambda _name: None
        service.os.access = lambda _path, _mode: True
        try:
            snapshot = service.list_printers()
        finally:
            service.subprocess.run = original_run
            service.shutil.which = original_which
            service.os.access = original_access

        self.assertIsNone(snapshot.error)
        self.assertEqual(snapshot.default_name, "HP_Smart_Tank_WiFi")
        by_name = {item.name: item for item in snapshot.printers}
        self.assertTrue(by_name["HP_Smart_Tank_585"].enabled)
        self.assertFalse(by_name["HP_Smart_Tank_WiFi"].enabled)
        self.assertTrue(by_name["HP_Smart_Tank_WiFi"].is_default)
        self.assertEqual(
            by_name["HP_Smart_Tank_WiFi"].device_uri,
            "ipp://HP644ED794640E.local:631/ipp/print",
        )
        self.assertEqual(
            by_name["HP_Smart_Tank_585"].device_uri,
            "ipp://localhost:60000/ipp/print",
        )
        self.assertTrue(service.is_loopback_uri(by_name["HP_Smart_Tank_585"].device_uri))
        self.assertTrue(
            service.is_directly_shareable_uri(by_name["HP_Smart_Tank_WiFi"].device_uri)
        )

    def test_export_import_share_catalog(self) -> None:
        service = _load_service()
        snapshot = service.PrintersSnapshot(
            printers=(
                service.PrinterInfo(
                    name="HP_Smart_Tank_585",
                    enabled=True,
                    accepting=True,
                    is_default=False,
                    state_text="idle",
                    device_uri="ipp://localhost:60000/ipp/print",
                ),
                service.PrinterInfo(
                    name="HP_Smart_Tank_WiFi",
                    enabled=True,
                    accepting=True,
                    is_default=True,
                    state_text="idle",
                    device_uri="ipp://HP644ED794640E.local:631/ipp/print",
                ),
                service.PrinterInfo(
                    name="Xprinter_XP58",
                    enabled=True,
                    accepting=True,
                    is_default=False,
                    state_text="idle",
                    device_uri="usb://YICHIP3121/POS-58?serial=1",
                ),
            ),
            default_name="HP_Smart_Tank_WiFi",
        )
        entries = service.shareable_entries(snapshot)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].name, "HP_Smart_Tank_WiFi")

        with_local = service.shareable_entries(snapshot, include_local_via_cups=True)
        self.assertEqual(len(with_local), 3)
        local_names = {
            item.name for item in with_local if item.share_kind == "cups-shared"
        }
        self.assertEqual(local_names, {"HP_Smart_Tank_585", "Xprinter_XP58"})

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "shared-printers.json"
            catalog = service.build_share_catalog(entries)
            path.write_text(
                json.dumps(service.catalog_to_dict(catalog), indent=2) + "\n",
                encoding="utf-8",
            )
            loaded = service.load_share_catalog(path)
            self.assertEqual(
                loaded.printers[0].device_uri,
                "ipp://HP644ED794640E.local:631/ipp/print",
            )

            recorded: list[tuple[str, ...]] = []

            def fake_run(argv, **_kwargs):
                recorded.append(tuple(argv))

                class Result:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Result()

            original_run = service.subprocess.run
            original_which = service.shutil.which
            original_list = service.list_printers
            original_access = service.os.access
            service.subprocess.run = fake_run
            service.shutil.which = lambda _name: None
            service.os.access = lambda _path, _mode: True
            service.list_printers = lambda: service.PrintersSnapshot(
                printers=(),
                default_name=None,
            )
            try:
                result = service.import_share_catalog(path)
            finally:
                service.subprocess.run = original_run
                service.shutil.which = original_which
                service.os.access = original_access
                service.list_printers = original_list

            self.assertEqual(result.added, ("HP_Smart_Tank_WiFi",))
            self.assertEqual(result.default_set, "HP_Smart_Tank_WiFi")
            self.assertTrue(
                any(cmd and str(cmd[0]).endswith("lpadmin") for cmd in recorded),
                recorded,
            )
            self.assertTrue(
                any(
                    len(cmd) >= 3
                    and str(cmd[0]).endswith("lpoptions")
                    and cmd[1:] == ("-d", "HP_Smart_Tank_WiFi")
                    for cmd in recorded
                ),
                recorded,
            )

    def _apply_catalog_on(self, service, hostname, printers, entries):
        """Apply a catalog on a fake PC; returns (result, needs_apply, lpadmin calls)."""
        recorded: list[tuple[str, ...]] = []

        def fake_run(argv, **_kwargs):
            recorded.append(tuple(argv))

            class Result:
                returncode = 0
                stdout = ""
                stderr = ""

            return Result()

        snapshot = service.PrintersSnapshot(printers=tuple(printers), default_name="Tickets")
        catalog = service.ShareCatalog(
            printers=tuple(entries), source_host="CANDYCAJERO1.local", exported_at=""
        )
        saved = (
            service.subprocess.run,
            service.shutil.which,
            service.os.access,
            service.list_printers,
            service.socket.gethostname,
            service.load_share_catalog,
            service.resolve_catalog_path,
        )
        service.subprocess.run = fake_run
        service.shutil.which = lambda _name: None
        service.os.access = lambda _path, _mode: True
        service.list_printers = lambda: snapshot
        service.socket.gethostname = lambda: hostname
        service.load_share_catalog = lambda _path=None: catalog
        service.resolve_catalog_path = lambda _path=None: Path("/nonexistent/shared-printers.json")
        try:
            needs = service.catalog_needs_apply()
            result = service.import_share_catalog(catalog=catalog)
        finally:
            (
                service.subprocess.run,
                service.shutil.which,
                service.os.access,
                service.list_printers,
                service.socket.gethostname,
                service.load_share_catalog,
                service.resolve_catalog_path,
            ) = saved
        lpadmin = [cmd for cmd in recorded if cmd and str(cmd[0]).endswith("lpadmin")]
        return result, needs, lpadmin

    def _printer(self, service, name, uri):
        return service.PrinterInfo(
            name=name, enabled=True, accepting=True, is_default=False,
            state_text="idle", device_uri=uri,
        )

    def test_catalog_never_points_a_pc_at_itself(self) -> None:
        """CANDYCAJERO1 comparte su XPRINTER USB y luego abre la página: no se toca."""
        service = _load_service()
        usb = "usb://YICHIP3121/POS-58%20Printer?serial=B120300001"
        own = service.SharedPrinterEntry(
            "XPRINTER", "ipp://CANDYCAJERO1.local/printers/XPRINTER", True, "cups-shared"
        )
        hp = service.SharedPrinterEntry(
            "HP_Smart_Tank_WiFi", "ipp://HP644ED794640E.local:631/ipp/print"
        )
        result, needs, lpadmin = self._apply_catalog_on(
            service,
            "CANDYCAJERO1",
            [self._printer(service, "XPRINTER", usb)],
            [own, hp],
        )
        self.assertEqual(result.protected, ("XPRINTER",))
        self.assertEqual(result.added, ("HP_Smart_Tank_WiFi",))
        self.assertIsNone(result.default_set, "la predeterminada de este PC no cambia")
        self.assertTrue(needs)  # por la HP, no por la XPRINTER
        self.assertFalse(any("XPRINTER" in cmd for cmd in lpadmin), lpadmin)

        # Solo su propia entrada: nada que aplicar, la página ni lo intenta.
        result, needs, lpadmin = self._apply_catalog_on(
            service, "candycajero1", [self._printer(service, "XPRINTER", usb)], [own]
        )
        self.assertFalse(needs)
        self.assertEqual((result.protected, lpadmin), (("XPRINTER",), []))

    def test_catalog_still_reaches_the_other_pcs(self) -> None:
        service = _load_service()
        own = service.SharedPrinterEntry(
            "XPRINTER", "ipp://CANDYCAJERO1.local/printers/XPRINTER", True, "cups-shared"
        )
        result, needs, lpadmin = self._apply_catalog_on(service, "CAJA2", [], [own])
        self.assertTrue(needs)
        self.assertEqual(result.added, ("XPRINTER",))
        self.assertEqual(result.default_set, "XPRINTER")
        self.assertTrue(any("ipp://CANDYCAJERO1.local/printers/XPRINTER" in cmd for cmd in lpadmin))

    def test_catalog_does_not_replace_a_usb_queue_of_another_pc(self) -> None:
        """Otro PC con su propia térmica USB del mismo nombre la conserva."""
        service = _load_service()
        own = service.SharedPrinterEntry(
            "XPRINTER", "ipp://CANDYCAJERO1.local/printers/XPRINTER", False, "cups-shared"
        )
        result, needs, lpadmin = self._apply_catalog_on(
            service, "CAJA2", [self._printer(service, "XPRINTER", "usb://Otra/POS?serial=9")], [own]
        )
        self.assertFalse(needs)
        self.assertEqual((result.protected, lpadmin), (("XPRINTER",), []))

    def test_points_to_this_pc(self) -> None:
        service = _load_service()
        original = service.socket.gethostname
        service.socket.gethostname = lambda: "CANDYCAJERO1"
        try:
            for uri in (
                "ipp://CANDYCAJERO1.local/printers/XPRINTER",
                "ipp://candycajero1.local.:631/printers/XPRINTER",
                "ipps://CANDYCAJERO1/printers/XPRINTER",
                "ipp://localhost:631/printers/XPRINTER",
                "dnssd://XPRINTER%20%40%20CANDYCAJERO1._ipp._tcp.local/cups?uuid=1",
            ):
                self.assertTrue(service.points_to_this_pc(uri), uri)
            for uri in (
                "ipp://YurlePC.local/printers/Tickets",
                "dnssd://Tickets%20%40%20YurlePC._ipp._tcp.local/cups?uuid=1",
                "ipp://HP644ED794640E.local:631/ipp/print",
                "usb://YICHIP3121/POS-58?serial=1",
                "",
            ):
                self.assertFalse(service.points_to_this_pc(uri), uri)
        finally:
            service.socket.gethostname = original

    def test_looping_queues(self) -> None:
        service = _load_service()
        snapshot = service.PrintersSnapshot(
            printers=(
                self._printer(service, "XPRINTER", "ipp://CANDYCAJERO1.local/printers/XPRINTER"),
                self._printer(service, "Tickets", "usb://YICHIP3121/POS-58?serial=1"),
                self._printer(service, "HP_Smart_Tank_585", "ipp://localhost:60000/ipp/print"),
                self._printer(service, "Otra", "ipp://YurlePC.local/printers/Otra"),
            ),
            default_name="Tickets",
        )
        original = service.socket.gethostname
        service.socket.gethostname = lambda: "CANDYCAJERO1"
        try:
            self.assertEqual(service.looping_queues(snapshot), ("XPRINTER",))
        finally:
            service.socket.gethostname = original

    def test_cups_bin_finds_sbin_tools(self) -> None:
        service = _load_service()
        self.assertTrue(service.cups_bin("lpadmin").endswith("/lpadmin"))
        self.assertIn("/sbin/", service.cups_bin("lpadmin").replace("\\", "/"))

    def test_catalog_rejects_local_uri(self) -> None:
        service = _load_service()
        with self.assertRaises(service.PrintersError):
            service.catalog_from_dict(
                {
                    "version": 1,
                    "source_host": "pc",
                    "exported_at": "",
                    "printers": [
                        {
                            "name": "USB",
                            "device_uri": "usb://HP/Tank",
                            "is_default": False,
                        }
                    ],
                }
            )

    def test_link_local_uri_not_directly_shareable(self) -> None:
        service = _load_service()
        link_local = "ipp://[fe80::664e:d7ff:fe94:640e%25wlo1]:631/ipp/print"
        portable = "ipp://HP644ED794640E.local:631/ipp/print"
        self.assertTrue(service.is_link_local_uri(link_local))
        self.assertFalse(service.is_directly_shareable_uri(link_local))
        self.assertTrue(service.is_directly_shareable_uri(portable))

        snapshot = service.PrintersSnapshot(
            printers=(
                service.PrinterInfo(
                    name="HP_Smart_Tank_WiFi",
                    enabled=True,
                    accepting=True,
                    is_default=True,
                    state_text="idle",
                    device_uri=link_local,
                ),
            ),
            default_name="HP_Smart_Tank_WiFi",
        )
        original_discover = service.discover_catalog_candidates
        try:
            service.discover_catalog_candidates = lambda: ()
            self.assertEqual(service.shareable_entries(snapshot), ())

            with tempfile.TemporaryDirectory() as temp:
                catalog_path = Path(temp) / "shared-printers.json"
                catalog_path.write_text(
                    json.dumps(
                        {
                            "version": 1,
                            "source_host": "AidyCSO.local",
                            "exported_at": "2026-11-12T00:00:00+00:00",
                            "printers": [
                                {
                                    "name": "HP_Smart_Tank_WiFi",
                                    "device_uri": portable,
                                    "is_default": True,
                                    "share_kind": "network",
                                }
                            ],
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                service.discover_catalog_candidates = lambda: (catalog_path,)
                entries = service.shareable_entries(snapshot)
        finally:
            service.discover_catalog_candidates = original_discover
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].device_uri, portable)


class EscposQueueTests(unittest.TestCase):
    def test_parse_lpinfo_skips_backend_names_and_placeholders(self) -> None:
        service = _load_service()
        text = "\n".join(
            [
                "network socket",
                "network ipp",
                "direct usb://Xprinter/XP-58?serial=ABC",
                "network socket://IP-DE-LA-TERMICA:9100",
                "direct usb://…",
            ]
        )
        self.assertEqual(
            service.parse_lpinfo_uris(text),
            ("usb://Xprinter/XP-58?serial=ABC",),
        )

    def test_choose_named_thermal_over_office_usb(self) -> None:
        service = _load_service()
        chosen = service.choose_escpos_uri(
            (
                "usb://Hewlett-Packard/Smart%20Tank",
                "usb://EPSON/TM-T20II?serial=1",
            )
        )
        self.assertEqual(chosen, "usb://EPSON/TM-T20II?serial=1")

    def test_choose_single_unknown_usb(self) -> None:
        service = _load_service()
        self.assertEqual(
            service.choose_escpos_uri(("usb://Unknown/Printer",)),
            "usb://Unknown/Printer",
        )
        self.assertIsNone(
            service.choose_escpos_uri(
                ("usb://Unknown/Printer", "usb://Generic/Other")
            )
        )
        self.assertIsNone(
            service.choose_escpos_uri(("usb://Hewlett-Packard/DeskJet",))
        )

    def test_choose_never_picks_a_queue_of_this_pc(self) -> None:
        service = _load_service()
        original = service.socket.gethostname
        service.socket.gethostname = lambda: "AidyCSO"
        self.addCleanup(setattr, service.socket, "gethostname", original)
        own = "dnssd://Tickets%20%40%20AidyCSO._ipp._tcp.local/cups?uuid=1"
        other = "dnssd://Tickets%20%40%20CANDYCAJERO1._ipp._tcp.local/cups?uuid=2"
        usb = "usb://YICHIP3121/POS-58%20Printer?serial=B1"
        self.assertIsNone(service.choose_escpos_uri((own,)))
        self.assertEqual(service.choose_escpos_uri((own, other)), other)
        self.assertEqual(service.choose_escpos_uri((own, other, usb)), usb)

    def test_ensure_keeps_a_working_remote_queue_and_repairs_a_loop(self) -> None:
        service = _load_service()
        original = service.socket.gethostname
        service.socket.gethostname = lambda: "AidyCSO"
        self.addCleanup(setattr, service.socket, "gethostname", original)
        own = "dnssd://Tickets%20%40%20AidyCSO._ipp._tcp.local/cups?uuid=1"
        other = "dnssd://XPRINTER%20%40%20CANDYCAJERO1._ipp._tcp.local/cups?uuid=2"
        remote = "ipp://CANDYCAJERO1.local:631/printers/Tickets"
        added: list[str] = []
        service.add_raw_printer = lambda _name, uri: added.append(uri)
        service.set_default_printer = lambda _name: None

        def ensure(current: str):
            service.list_printers = lambda: service.PrintersSnapshot(
                printers=(
                    service.PrinterInfo(
                        name="Tickets",
                        enabled=True,
                        accepting=True,
                        is_default=True,
                        state_text="idle",
                        device_uri=current,
                    ),
                ),
                default_name="Tickets",
            )
            return service.ensure_escpos_printer(
                service.EscposConfig(), device_uris=(own, other)
            )

        self.assertFalse(ensure(remote).applied)
        self.assertEqual(added, [])
        self.assertTrue(ensure(own).applied)
        self.assertEqual(added, [other])

    def test_choose_rejects_sample_uri(self) -> None:
        service = _load_service()
        with self.assertRaises(service.PrintersError):
            service.choose_escpos_uri((), explicit="socket://IP-DE-LA-TERMICA:9100")

    def test_ensure_creates_raw_queue_and_sets_default(self) -> None:
        service = _load_service()
        recorded: list[tuple[str, ...]] = []

        def fake_run(argv, **_kwargs):
            recorded.append(tuple(argv))

        service._run = fake_run
        service.list_printers = lambda: service.PrintersSnapshot(
            printers=(
                service.PrinterInfo(
                    name="Tickets",
                    enabled=True,
                    accepting=True,
                    is_default=False,
                    state_text="idle",
                    device_uri="socket://IP-DE-LA-TERMICA:9100",
                ),
            ),
            default_name=None,
        )
        service.set_printer_enabled = lambda *_args, **_kwargs: None
        service.set_default_printer = lambda name: recorded.append(("default", name))
        result = service.ensure_escpos_printer(
            service.EscposConfig(queue="Tickets", set_default=True),
            device_uris=("usb://Xprinter/XP-58",),
        )
        self.assertTrue(result.applied)
        self.assertTrue(result.default_set)
        self.assertEqual(result.device_uri, "usb://Xprinter/XP-58")
        raw = [cmd for cmd in recorded if "-m" in cmd]
        self.assertEqual(len(raw), 1)
        self.assertIn("raw", raw[0])
        self.assertIn("usb://Xprinter/XP-58", raw[0])
        self.assertIn(("default", "Tickets"), recorded)

    def test_ensure_removes_placeholder_when_nothing_is_plugged_in(self) -> None:
        service = _load_service()
        recorded: list[tuple[str, ...]] = []
        service._run = lambda argv, **_kwargs: recorded.append(tuple(argv))
        service.list_printers = lambda: service.PrintersSnapshot(
            printers=(
                service.PrinterInfo(
                    name="Tickets",
                    enabled=True,
                    accepting=False,
                    is_default=False,
                    state_text="idle",
                    device_uri="socket://IP-DE-LA-TERMICA:9100",
                ),
            ),
            default_name=None,
        )
        result = service.ensure_escpos_printer(
            service.EscposConfig(),
            device_uris=(),
        )
        self.assertFalse(result.applied)
        self.assertTrue(result.removed_placeholder)
        self.assertTrue(any(cmd[-2:] == ("-x", "Tickets") for cmd in recorded), recorded)

    def test_choose_receipt_page_size(self) -> None:
        service = _load_service()
        text = (
            "PageSize/Media Size: *X48MMY65MM X48MMY105MM X48MMY210MM "
            "X48MMY297MM Custom.WIDTHxHEIGHT\n"
            "Resolution/Resolution: *203x203dpi\n"
        )
        self.assertEqual(service.choose_receipt_page_size(text), ("X48MMY210MM", False))
        self.assertEqual(
            service.choose_receipt_page_size(text.replace("*X48MMY65MM", "X48MMY65MM").replace("X48MMY210MM", "*X48MMY210MM")),
            ("X48MMY210MM", True),
        )
        self.assertIsNone(service.choose_receipt_page_size("PageSize/Media: *Letter A4\n"))
        self.assertIsNone(service.choose_receipt_page_size(""))

    def test_receipt_printer_detection_skips_office_inkjets(self) -> None:
        service = _load_service()
        self.assertTrue(service.is_receipt_printer("Xprinter_XP58", "usb://YICHIP3121/POS-58"))
        self.assertFalse(service.is_receipt_printer("HP_Smart_Tank_585", "ipp://localhost/ipp/print"))

    def test_ensure_receipt_page_size_sets_only_when_needed(self) -> None:
        service = _load_service()
        recorded: list[tuple[str, ...]] = []
        service._run = lambda argv, **_kwargs: recorded.append(tuple(argv))
        service.cups_bin = lambda name: name
        service._read_page_size_options = lambda queue: (
            "PageSize/Media Size: *X48MMY65MM X48MMY210MM\n"
            if queue == "Xprinter_XP58"
            else "PageSize/Media Size: X48MMY65MM *X48MMY210MM\n"
        )
        changed = service.ensure_receipt_page_size(("Xprinter_XP58", "Other_58"))
        self.assertEqual(changed, ("Xprinter_XP58",))
        self.assertEqual(len(recorded), 1)
        self.assertIn("PageSize=X48MMY210MM", recorded[0])
        self.assertIn("PageRegion=X48MMY210MM", recorded[0])


if __name__ == "__main__":
    unittest.main()
