"""AidyChat → instalar AidyC_launcher en un celular."""

from __future__ import annotations

import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidylink"))

from aidylink import launcher_install as li  # noqa: E402

GUID = "adb-SERIE-abc"
CONNECT = f"{GUID}\t_adb-tls-connect._tcp\t192.0.2.5:40001\n"


class FakeAdb:
    def __init__(self, **outputs) -> None:
        self.outputs, self.calls = outputs, []

    def __call__(self, *args, timeout=0, text=None):
        self.calls.append((args, text))
        key = next((a for a in args if a in self.outputs), "")
        out = self.outputs.get(key, "")
        return out(args) if callable(out) else out


class LauncherInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch.object(li.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)
        browse = mock.patch.object(li, "_browse", return_value="")
        self.browse = browse.start()
        self.addCleanup(browse.stop)

    def test_qr_uses_fresh_credentials_that_need_no_escaping(self) -> None:
        name, password = li.new_credentials()
        self.assertNotEqual((name, password), li.new_credentials())
        self.assertRegex(li.qr_text(name, password), r"^WIFI:T:ADB;S:aidyc-[A-Za-z0-9]{8};P:[A-Za-z0-9]{12};;$")

    def test_device_list_skips_emulators_and_keeps_state(self) -> None:
        found = li.parse_devices(
            "List of devices attached\n* daemon started\nemulator-5554 device model:x\n"
            "R5CT device usb:1-2 product:a model:SM_A54 device:a\nABC unauthorized usb:1-3\n")
        self.assertEqual([(p.serial, p.model, p.ready) for p in found], [("R5CT", "SM A54", True), ("ABC", "Celular", False)])

    def test_pairs_only_the_phone_that_scanned_our_code(self) -> None:
        other = "aidyc-otro\t_adb-tls-pairing._tcp\t192.0.2.9:1\n"
        fake = FakeAdb(
            services=f"List of discovered mdns services\n{other}aidyc-mio\t_adb-tls-pairing._tcp.\t192.0.2.5:37000\n{CONNECT}",
            pair=f"Enter pairing code: Successfully paired to 192.0.2.5:37000 [guid={GUID}]\n",
            devices=f"List of devices attached\nOTRO device model:B\n{GUID}._adb-tls-connect._tcp device model:A\n")
        with mock.patch.object(li, "adb", fake):
            self.assertEqual(li.pair("aidyc-mio", "clave", lambda: False, lambda _t: None), f"{GUID}._adb-tls-connect._tcp")
        self.assertIn((("pair", "192.0.2.5:37000"), "clave\n"), fake.calls)
        self.assertFalse(any("clave" in " ".join(args) for args, _ in fake.calls))

    def test_connects_by_address_when_adb_does_not_do_it_alone(self) -> None:
        online: list[str] = []
        fake = FakeAdb(services=CONNECT, connect=lambda a: online.append(a[1]) or "",
                       devices=lambda _a: "".join(f"{s} device\n" for s in online))
        with mock.patch.object(li, "adb", fake):
            self.assertEqual(li._connected(GUID, lambda: False), "192.0.2.5:40001")

    def test_reconnects_a_known_phone_that_changed_port(self) -> None:
        # Lo que anunció el Redmi al apagar y encender la depuración inalámbrica.
        old, new = "192.0.2.5:36401", "192.0.2.5:34755"
        self.browse.return_value = (
            f"=;wlo1;IPv4;{GUID};_adb-tls-connect._tcp;local;a.local;192.0.2.5;36401;\n"
            f"=;wlo1;IPv4;{GUID}\\032\\0402\\041;_adb-tls-connect._tcp;local;a.local;192.0.2.5;34755;\n")
        online: list[str] = []

        def connect(args):
            if args[1] == old:
                return f"failed to connect to '{old}': Connection refused"
            online.append(args[1])
            return f"connected to {new}"
        fake = FakeAdb(connect=connect, devices=lambda _a: "".join(f"{s} device\n" for s in online))
        failed: dict[str, float] = {}
        with mock.patch.object(li, "adb", fake):
            li.reconnect(failed)
            self.assertEqual((online, list(failed)), ([new], [old]))
            li.reconnect(failed)
            self.assertEqual(online, [new])     # ya está: no se repite
            online.clear()
            self.assertEqual(li._connected(GUID, lambda: False), new)

    def test_says_when_a_phone_is_there_but_asleep(self) -> None:
        self.browse.return_value = f"+;wlo1;IPv4;{GUID};_adb-tls-connect._tcp;local\n"
        with mock.patch.object(li, "adb", FakeAdb()):
            self.assertTrue(li.reconnect({}))
        with mock.patch.object(li, "adb", FakeAdb(devices="USB1 device model:A\n")):
            self.assertFalse(li.reconnect({}))
        self.browse.return_value = ""
        with mock.patch.object(li, "adb", FakeAdb()):
            self.assertFalse(li.reconnect({}))

    def test_the_system_search_covers_for_adb(self) -> None:
        self.assertEqual(li.parse_avahi(
            "+;wlo1;IPv4;x;_adb-tls-pairing._tcp;local\n"
            "=;wlo1;IPv6;x;_adb-tls-pairing._tcp;local;a.local;fe80::1;37000;\n"
            "=;wlo1;IPv4;aidyc\\032mio;_adb-tls-pairing._tcp;local;a.local;192.0.2.5;37000;\n"),
            [("aidyc mio", "_adb-tls-pairing._tcp", "192.0.2.5:37000")])
        self.browse.return_value = "=;wlo1;IPv4;x;_adb-tls-pairing._tcp;local;a.local;192.0.2.5;1;\n"
        with mock.patch.object(li, "adb", FakeAdb()):
            self.assertEqual(li.services(li._PAIRING), [("x", li._PAIRING, "192.0.2.5:1")])

    def test_closing_or_waiting_too_long_stops(self) -> None:
        with mock.patch.object(li, "adb", FakeAdb()):
            with self.assertRaises(li.Cancelled):
                li.pair("a", "b", lambda: True, lambda _t: None)
            with self.assertRaises(li.InstallError):
                li.pair("a", "b", lambda: False, lambda _t: None, seconds=0)

    def test_install_targets_one_phone_and_opens_the_launcher(self) -> None:
        fake = FakeAdb(install="Performing Streamed Install\nSuccess\n", dumpsys="  versionName=0.7.0\n")
        with mock.patch.object(li, "adb", fake), mock.patch.object(li, "apk_path", return_value=Path("/x.apk")):
            self.assertEqual(li.install("S1"), "0.7.0")
        self.assertTrue(all(args[:2] == ("-s", "S1") for args, _ in fake.calls))
        self.assertTrue(any("start" in args for args, _ in fake.calls))

    def test_failures_are_explained(self) -> None:
        for output, word in (("Failure [INSTALL_FAILED_USER_RESTRICTED: x]", "Xiaomi"),
                             ("[INSTALL_FAILED_UPDATE_INCOMPATIBLE: x]", "otra clave"),
                             ("[INSTALL_FAILED_VERSION_DOWNGRADE]", "más nueva"),
                             ("[INSTALL_FAILED_RARO]", "INSTALL_FAILED_RARO")):
            with mock.patch.object(li, "adb", FakeAdb(install=output)), \
                    mock.patch.object(li, "apk_path", return_value=Path("/x.apk")), \
                    self.assertRaises(li.InstallError) as caught:
                li.install("S1")
            self.assertIn(word, str(caught.exception))

    def test_aidycos_ships_the_full_launcher(self) -> None:
        with zipfile.ZipFile(ROOT / "packaging/aidylink/launcher" / li.APK_NAME) as apk:
            self.assertIn("classes.dex", apk.namelist())
            self.assertIn("BIND_ACCESSIBILITY_SERVICE".encode("utf-16-le"), apk.read("AndroidManifest.xml"))
        for script in ("install-debian-profile.sh", "actualizar-aidylink.sh"):
            text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
            self.assertIn(f"launcher/{li.APK_NAME}", text)
            self.assertRegex(text, r"\badb\b")


if __name__ == "__main__":
    unittest.main()
