"""AidyLink ↔ AidyC_launcher: cifrado, teléfonos recordados, portapapeles y archivos."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import socket
import ssl
import stat
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging" / "aidylink"))

from aidylink import assistant, mobile_clipboard, mobile_gateway, thumbs  # noqa: E402
from aidylink.mobile_gateway import MobileGateway, free_name  # noqa: E402
from aidylink.mobile_security import (  # noqa: E402
    DEVICE_TTL_S, DeviceStore, PinGuard, make_proof, match_proof,
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeClipboard:
    def __init__(self) -> None:
        self.text, self.watching = "", False

    async def write(self, text):
        self.text = text
        return bool(text)

    def watch(self, wanted):
        self.watching = wanted

    async def send_current(self, deliver):
        if self.text:
            await deliver(self.text)

    async def stop(self):
        self.watching = False


class Phone:
    """Lo mínimo de un cliente WebSocket."""

    def __init__(self, reader, writer):
        self.r, self.w = reader, writer

    @classmethod
    async def open(cls, port, secure=True):
        ctx = None
        if secure:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
        phone = cls(r, w)
        if secure:
            der = w.get_extra_info("ssl_object").getpeercert(True)
            phone.fingerprint = hashlib.sha256(der).hexdigest()
        key = base64.b64encode(os.urandom(16)).decode()
        w.write(f"GET /ws HTTP/1.1\r\nUpgrade: websocket\r\nSec-WebSocket-Key: {key}\r\n\r\n".encode())
        await r.readuntil(b"\r\n\r\n")
        return phone

    def send(self, **data):
        raw = json.dumps(data).encode()
        head = bytes([0x81, 0x80 | 126]) + struct.pack("!H", len(raw))
        self.w.write(head + b"\0\0\0\0" + raw)

    async def recv(self, wanted=None):
        while True:
            _, n = await asyncio.wait_for(self.r.readexactly(2), 5)
            if n == 126:
                n = struct.unpack("!H", await self.r.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await self.r.readexactly(8))[0]
            data = json.loads(await self.r.readexactly(n))
            if wanted is None or data["type"] == wanted:
                return data

    async def pair(self, code="123456", name="Redmi"):
        self.send(type="hello", name=name, proof=make_proof(code, self.fingerprint, "telefono"))
        return await self.recv()


async def _post(port, token, body, name, length=None):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    w.write(
        f"POST /api/archivo HTTP/1.1\r\nAuthorization: Bearer {token}\r\nX-Aidy-Filename: {name}\r\n"
        f"X-Aidy-Mime: image/png\r\nContent-Length: {length or len(body)}\r\n\r\n".encode() + body
    )
    if length:
        w.close()
        return 0, {}
    raw = await asyncio.wait_for(r.read(), 10)
    head, _, payload = raw.partition(b"\r\n\r\n")
    return int(head.split()[1]), json.loads(payload)


class GatewayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.received = []
        await self.boot()

    async def asyncTearDown(self):
        await asyncio.wait_for(self.gw.stop(), 5)
        self.tmp.cleanup()

    async def boot(self):
        async def receive(node, name, path, mime):
            self.received.append((node, name, path, mime))
            return {}

        self.gw = MobileGateway(
            types.SimpleNamespace(display_name="PC", team_id="t", node_id="pc"),
            check_pin=lambda p: p == "123456",
            list_lan_peers=lambda: [],
            send_from_mobile=mock.AsyncMock(return_value={"ok": True}),
            port=_free_port(), tls_port=_free_port(),
            state_dir=self.dir / "state", downloads_dir=self.dir / "bajadas",
            pair_codes=lambda: ["123456"], receive_file=receive,
        )
        self.gw.clipboard = FakeClipboard()
        await self.gw.start()

    async def test_empareja_y_recuerda_tras_reiniciar(self):
        phone = await Phone.open(self.gw.tls_port)
        ok = await phone.pair()
        self.assertEqual(ok["type"], "hello_ok")
        self.assertEqual(ok["proof"], make_proof("123456", phone.fingerprint, "pc"))
        saved = self.dir / "state" / "phones.json"
        self.assertNotIn(ok["token"], saved.read_text())
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.dir / "state/tls/key.pem").stat().st_mode), 0o600)

        await asyncio.wait_for(self.gw.stop(), 5)
        await self.boot()
        again = await Phone.open(self.gw.tls_port)
        self.assertEqual(again.fingerprint, phone.fingerprint)
        again.send(type="hello", token=ok["token"], name="Redmi")
        back = await again.recv()
        self.assertEqual((back["type"], back["self_id"]), ("hello_ok", ok["self_id"]))

    async def test_miniatura_para_el_telefono(self):
        phone = await Phone.open(self.gw.tls_port)
        token = (await phone.pair())["token"]
        photo, small = self.dir / "foto.jpg", self.dir / "mini.img"
        photo.write_bytes(b"grande")
        small.write_bytes(b"mini")
        self.gw._media_index["m1"] = photo

        async def get(path, auth=token):
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            r, w = await asyncio.open_connection("127.0.0.1", self.gw.tls_port, ssl=ctx)
            w.write(f"GET {path} HTTP/1.1\r\nAuthorization: Bearer {auth}\r\n\r\n".encode())
            head, _, body = (await asyncio.wait_for(r.read(), 5)).partition(b"\r\n\r\n")
            w.close()
            return int(head.split()[1]), body

        with mock.patch.object(mobile_gateway, "thumbnail", return_value=small) as make:
            self.assertEqual(await get("/media/m1"), (200, b"grande"))
            make.assert_not_called()
            self.assertEqual(await get("/media/m1?mini=1"), (200, b"mini"))
            self.assertEqual((await get("/media/m1?mini=1", "otro"))[0], 401)
            make.return_value = None
            self.assertEqual((await get("/media/m1?mini=1"))[0], 404)

    async def test_el_token_no_vale_sin_cifrar(self):
        phone = await Phone.open(self.gw.tls_port)
        ok = await phone.pair()
        plain = await Phone.open(self.gw.port, secure=False)
        plain.send(type="hello", token=ok["token"], name="Redmi")
        self.assertEqual((await plain.recv())["type"], "error")

    async def test_la_pagina_del_navegador_sigue_igual(self):
        web = await Phone.open(self.gw.port, secure=False)
        web.send(type="hello", pin="123456", name="Web")
        ok = await web.recv()
        self.assertEqual(ok["type"], "hello_ok")
        self.assertEqual(self.gw.devices.public_list(), [])
        web.send(type="clipboard", text="x")
        web.send(type="send", text="hola")
        await asyncio.sleep(0.1)
        self.assertEqual(self.gw.clipboard.text, "")
        self.gw.send_from_mobile.assert_awaited_once()

    async def test_bloquea_tras_cinco_codigos_malos(self):
        phone = await Phone.open(self.gw.tls_port)
        for _ in range(5):
            self.assertIn("incorrecto", (await phone.pair("000000"))["error"])
        self.assertIn("Demasiados", (await phone.pair())["error"])
        web = await Phone.open(self.gw.port, secure=False)
        web.send(type="hello", pin="123456", name="Web")
        self.assertIn("Demasiados", (await web.recv())["error"])

    async def test_olvidar_corta_el_acceso(self):
        phone = await Phone.open(self.gw.tls_port)
        ok = await phone.pair()
        self.assertTrue(self.gw.forget_device(ok["self_id"]))
        with self.assertRaises(asyncio.IncompleteReadError):
            await phone.recv()
        code, _ = await _post(self.gw.tls_port, ok["token"], b"x", "a.txt")
        self.assertEqual(code, 401)

    async def test_portapapeles_en_los_dos_sentidos(self):
        phone = await Phone.open(self.gw.tls_port)
        await phone.pair()
        phone.send(type="clipboard", text="del móvil")
        await phone.recv("clipboard_ok")
        self.assertEqual(self.gw.clipboard.text, "del móvil")
        await self.gw._clipboard_changed("no debe llegar")
        self.gw.clipboard.text = "del PC"
        phone.send(type="clipboard_sync", on=True)
        self.assertEqual((await phone.recv())["text"], "del PC")
        await self.gw._clipboard_changed("otro")
        self.assertEqual((await phone.recv())["text"], "otro")
        self.assertTrue(self.gw.clipboard.watching)
        phone.w.close()
        for _ in range(50):
            await asyncio.sleep(0.02)
            if not self.gw.clipboard.watching:
                break
        self.assertFalse(self.gw.clipboard.watching)

    async def test_la_mascota_pregunta_a_la_ia_sin_parar_el_canal(self):
        seguir = asyncio.Event()

        async def run(mode, payload, timeout):
            if mode == "check":
                return {"ready": True}
            await seguir.wait()
            self.pedido = payload
            return {"text": "Porque sí", "ai": True}

        with mock.patch.object(assistant, "_run", run):
            phone = await Phone.open(self.gw.tls_port)
            self.assertTrue((await phone.pair())["ai"])
            phone.send(type="ask", id="1", text="por qué", history=[
                {"role": "user", "content": "hola"}, {"role": "system", "content": "no"}, "basura"])
            phone.send(type="ask", id="2", text="otra")
            self.assertEqual((await phone.recv("ask_ok"))["id"], "2")
            phone.send(type="clipboard", text="sigue vivo")
            await phone.recv("clipboard_ok")
            seguir.set()
            self.assertEqual(await phone.recv("ask_ok"), {"type": "ask_ok", "id": "1", "text": "Porque sí"})
        self.assertEqual(self.pedido["history"], [{"role": "user", "content": "hola"}])

    async def test_la_ia_no_se_ofrece_ni_contesta_sin_cifrar(self):
        with mock.patch.object(assistant, "_run", mock.AsyncMock(return_value={"ready": True})) as run:
            web = await Phone.open(self.gw.port, secure=False)
            web.send(type="hello", pin="123456", name="Web")
            self.assertNotIn("ai", await web.recv())
            web.send(type="ask", id="1", text="hola")
            await asyncio.sleep(0.05)
            run.assert_not_called()

    async def test_archivo_grande_y_nombres(self):
        phone = await Phone.open(self.gw.tls_port)
        token = (await phone.pair())["token"]
        body = os.urandom(20 * 1024 * 1024)
        for expected in ("ñandú.png", "ñandú (2).png"):
            code, data = await _post(self.gw.tls_port, token, body, "..%2F..%2F%C3%B1and%C3%BA.png")
            self.assertEqual((code, data["filename"]), (200, expected))
        folder = self.dir / "bajadas"
        self.assertEqual((folder / "ñandú.png").read_bytes(), body)
        self.assertEqual(len(self.received), 2)

        await _post(self.gw.tls_port, token, b"medio", "corte.bin", length=9999)
        await asyncio.sleep(0.3)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["ñandú (2).png", "ñandú.png"])
        with mock.patch.object(mobile_gateway, "MAX_FILE_BYTES", 3):
            self.assertEqual((await _post(self.gw.tls_port, token, b"abcd", "a"))[0], 413)

    async def test_un_extrano_no_puede_mandar_tramas_grandes(self):
        phone = await Phone.open(self.gw.tls_port)
        phone.w.write(bytes([0x81, 0x80 | 127]) + struct.pack("!Q", 2**40) + b"\0\0\0\0")
        self.assertEqual(await asyncio.wait_for(phone.r.read(), 5), b"")


class UnitTest(unittest.TestCase):
    def test_prueba_del_codigo(self):
        fp = "ab" * 32
        proof = make_proof("123456", fp, "telefono")
        self.assertEqual(match_proof(proof, ["999999", "123456"], fp), "123456")
        self.assertIsNone(match_proof(proof, ["123456"], "cd" * 32))
        self.assertIsNone(match_proof(make_proof("123456", fp, "pc"), ["123456"], fp))
        self.assertIsNone(match_proof("ñ", ["123456"], fp))
        # El mismo vector está en las pruebas del launcher.
        self.assertEqual(proof, VECTOR)

    def test_el_freno_se_levanta_solo(self):
        now = [0.0]
        guard = PinGuard(lambda: now[0])
        for _ in range(5):
            self.assertEqual(guard.wait_seconds("a"), 0)
            guard.fail("a")
        self.assertEqual(guard.wait_seconds("a"), 600)
        self.assertEqual(guard.wait_seconds("b"), 0)
        now[0] = 601
        self.assertEqual(guard.wait_seconds("a"), 0)
        for i in range(20):
            guard.fail(f"h{i}")
        self.assertGreater(guard.wait_seconds("nuevo"), 0)

    def test_un_telefono_sin_uso_caduca(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as tmp:
            store = DeviceStore(Path(tmp) / "p.json", lambda: now[0])
            _, token = store.add("Redmi")
            self.assertIsNotNone(store.find(token))
            self.assertIsNone(store.find(""))
            now[0] += DEVICE_TTL_S + 1
            self.assertIsNone(store.find(token))

    def test_no_comparte_contrasenas_ni_archivos(self):
        self.assertTrue(mobile_clipboard.shareable(["text/plain;charset=utf-8"]))
        self.assertFalse(mobile_clipboard.shareable(["text/plain", "x-kde-passwordManagerHint"]))
        self.assertFalse(mobile_clipboard.shareable(["text/plain", "text/uri-list"]))
        self.assertFalse(mobile_clipboard.shareable(["image/png"]))

    def test_nombre_libre(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.txt").touch()
            self.assertEqual(free_name(Path(tmp), "a.txt").name, "a (2).txt")


class WlClipboardTest(unittest.IsolatedAsyncioTestCase):
    """ClipboardBridge con wl-copy/wl-paste de mentira."""

    async def test_vigila_sin_devolver_lo_que_llego_del_telefono(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Path(tmp)
            (box / "clip").write_text("inicial")
            (box / "wl-copy").write_text(f"#!/bin/sh\ncat > {box}/clip\n")
            (box / "wl-paste").write_text(
                "#!/bin/sh\ncase \"$1\" in\n--list-types) echo text/plain;;\n"
                f"--watch) old=; while :; do new=$(cat {box}/clip); [ \"$new\" = \"$old\" ] || echo; old=$new; sleep 0.05; done;;\n"
                f"*) cat {box}/clip;;\nesac\n"
            )
            for name in ("wl-copy", "wl-paste"):
                (box / name).chmod(0o755)
            got = []

            async def on_text(text):
                got.append(text)

            with mock.patch.dict(os.environ, {"PATH": f"{box}:{os.environ['PATH']}"}):
                bridge = mobile_clipboard.ClipboardBridge(on_text)
                self.assertTrue(await bridge.write("del móvil"))
                bridge.watch(True)
                await asyncio.sleep(0.4)
                self.assertEqual(got, [])
                (box / "clip").write_text("del PC")
                await asyncio.sleep(0.4)
                self.assertEqual(got, ["del PC"])
                await asyncio.wait_for(bridge.stop(), 3)


class MiniaturasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.dir / "cache")})
        env.start()
        self.addCleanup(env.stop)

    def _photo(self, name="foto.jpg", size=(1600, 1200), turn=0):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("hace falta Pillow para crear la foto")
        path, exif = self.dir / name, Image.Exif()
        if turn:
            exif[0x0112] = turn
        Image.new("RGB", size, "navy").save(path, exif=exif)
        return path

    def _size(self, path):
        from PIL import Image

        with Image.open(path) as image:
            return image.size

    def test_reducida_girada_y_guardada(self):
        photo = self._photo(turn=6)  # el móvil la guarda tumbada con una marca de giro
        self.assertIsNone(thumbs.cached(photo))
        small = thumbs.thumbnail(photo)
        self.assertEqual(self._size(small), (360, 480))
        self.assertEqual(thumbs.cached(photo), small)
        self.assertEqual(list(small.parent.glob(".*")), [])

    def test_sin_pillow(self):
        try:
            import gi

            gi.require_version("GdkPixbuf", "2.0")
        except (ImportError, ValueError):
            self.skipTest("sin GdkPixbuf")
        photo = self._photo(turn=6)
        with mock.patch.object(thumbs, "_with_pillow", side_effect=ImportError):
            self.assertEqual(self._size(thumbs.thumbnail(photo)), (360, 480))

    def test_lo_que_no_es_imagen(self):
        fake = self.dir / "rota.jpg"
        fake.write_bytes(b"no soy una foto")
        self.assertIsNone(thumbs.thumbnail(fake))
        self.assertIsNone(thumbs.thumbnail(self.dir / "no-existe.png"))
        self.assertTrue(thumbs.is_image("file", "", "a.JPG"))
        self.assertTrue(thumbs.is_image("image"))
        self.assertFalse(thumbs.is_image("file", "application/pdf", "a.pdf"))
        self.assertFalse(thumbs.is_image("text"))

    def test_aviso_con_imagen(self):
        from aidylink import notify

        with mock.patch.object(notify.shutil, "which", return_value="notify-send"), \
                mock.patch.object(notify.subprocess, "check_output", return_value=b"7") as run:
            notify._notify_send("a", "b", urgency="normal", image="/x/mini.img")
        self.assertIn("string:image-path:/x/mini.img", run.call_args[0][0])


class DaemonTest(unittest.IsolatedAsyncioTestCase):
    async def test_el_archivo_queda_en_el_chat_y_avisa(self):
        from aidylink import daemon
        from aidylink.config import LinkConfig

        with tempfile.TemporaryDirectory() as tmp:
            env = {k: tmp for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR")}
            (Path(tmp) / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Descargas"\n')
            with mock.patch.dict(os.environ, env), mock.patch.object(daemon, "notify") as notify:
                d = daemon.AidylinkDaemon(
                    LinkConfig(node_id="n", display_name="PC", team_id="t", team_secret="s")
                )
                self.assertEqual(d.mobile._downloads_dir, Path.home() / "Descargas" / "Del móvil")
                photo = Path(tmp) / "foto.png"
                photo.write_bytes(b"x")
                await d._receive_mobile_file("mobile:1", "Redmi", photo, "image/png")
                notify.assert_called_once()
                last = d._read_inbox(1)[0]
                self.assertEqual((last["kind"], last["media_path"]), ("image", str(photo)))
                self.assertEqual(await d._dispatch({"cmd": "phones"}), {"ok": True, "phones": []})
                self.assertFalse((await d._dispatch({"cmd": "phone_forget", "node_id": "x"}))["ok"])

    async def test_el_pc_escribe_al_telefono(self):
        from aidylink import daemon
        from aidylink.config import LinkConfig

        with tempfile.TemporaryDirectory() as tmp:
            env = {k: tmp for k in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR")}
            with mock.patch.dict(os.environ, env):
                d = daemon.AidylinkDaemon(
                    LinkConfig(node_id="pc", display_name="PC", team_id="t", team_secret="s")
                )
                gw = d.mobile
                gw.port, gw.tls_port = _free_port(), _free_port()
                gw.clipboard = FakeClipboard()
                gw._pair_codes = lambda: ["123456"]
                await gw.start()
                try:
                    phone = await Phone.open(gw.tls_port)
                    ok = await phone.pair()
                    peer = gw.list_sessions()[0]
                    # Lo mismo que manda la ventana, con host y puerto del contacto.
                    base = {"cmd": "send", "to": peer["node_id"],
                            "host": peer["host"], "port": peer["message_port"] or ""}

                    sent = await d._dispatch({**base, "text": "genial"})
                    self.assertEqual((sent["ok"], sent["route"]), (True, "mobile"))
                    self.assertEqual((await phone.recv("message"))["message"]["text"], "genial")

                    photo = Path(tmp) / "foto.png"
                    photo.write_bytes(b"png")
                    sent = await d._dispatch({**base, "text": "", "file": str(photo)})
                    self.assertTrue(sent["ok"])
                    photo.unlink()  # la ventana borra las capturas pegadas
                    got = (await phone.recv("message"))["message"]
                    self.assertEqual(got["kind"], "image")
                    self.assertEqual(gw._media_index[got["msg_id"]].read_bytes(), b"png")

                    other = await Phone.open(gw.tls_port)
                    other_ok = await other.pair(name="Otro")
                    self.assertEqual(other_ok["history"], [])

                    phone.w.close()
                    for _ in range(50):
                        await asyncio.sleep(0.02)
                        if ok["self_id"] not in gw._sessions:
                            break
                    sent = await d._dispatch({**base, "text": "luego"})
                    self.assertEqual((sent["ok"], sent["route"]), (True, "pending"))
                    back = await Phone.open(gw.tls_port)
                    back.send(type="hello", token=ok["token"], name="Redmi")
                    self.assertEqual((await back.recv())["history"][-1]["text"], "luego")

                    lost = await d._dispatch({**base, "to": "mobile:nadie", "text": "x"})
                    self.assertFalse(lost["ok"])
                    self.assertEqual(len(d._read_inbox(10)), 3)
                finally:
                    await asyncio.wait_for(gw.stop(), 5)


VECTOR = "53eaf154ef753cf9164275456c7772f3753bca3a15284fd2b72b92edeb658264"

if __name__ == "__main__":
    unittest.main()
