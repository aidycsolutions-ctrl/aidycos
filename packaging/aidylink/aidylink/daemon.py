"""AidyLink user daemon: discovery + LAN + cloud poll + control socket."""

from __future__ import annotations

import asyncio
import base64
import fcntl
import json
import logging
import os
import re
import signal
import sys
import threading
from pathlib import Path
from typing import IO, Any

from .cloud import AidyChatBridge
from .config import LinkConfig, load_config, save_config
from .discovery import DiscoveryService
from .focus import focused_chat_id
from .lan import LanTransport
from .messages import LinkMessage
from .mobile_gateway import MobileGateway
from .notify import (
    notify,
    notify_incoming_call,
    start_ringtone,
    stop_ringtone,
    ui_instance_running,
)
from .pairing import PairingService
from .paths import config_path, control_socket_path, data_dir, downloads_dir, runtime_dir
from .thumbs import thumbnail
from .router import MessageRouter

LOGGER = logging.getLogger(__name__)
EXIT_NO_CONFIG = 78

# Incoming AidyChat calls while the window is closed. A call rings ~45 s and
# each request to PythonAnywhere takes ~0.5 s, so 3 s is responsive enough.
CALL_POLL_SECONDS = 3.0
_NOTIFIED_CALLS_KEPT = 200


def _cloud_chat_id(from_id: str) -> int | None:
    match = re.fullmatch(r"cloud:(\d+)", str(from_id or ""))
    return int(match.group(1)) if match else None


class AidylinkDaemon:
    def __init__(self, cfg: LinkConfig) -> None:
        self.cfg = cfg
        self.discovery = DiscoveryService(cfg)
        self.pairing = PairingService(cfg)
        self.lan = LanTransport(
            cfg,
            on_message=self._on_lan_message,
            on_presence=self.discovery.accept_presence,
            presence_body=self.discovery.presence_body,
            on_pair_request=self.pairing.handle_request,
            on_pair_ask=self._on_pair_ask,
        )
        self.cloud = AidyChatBridge(cfg)
        self.router = MessageRouter(cfg, self.discovery, self.lan, self.cloud)
        self.mobile = MobileGateway(
            cfg,
            check_pin=self.pairing.verify_pin,
            list_lan_peers=self._mobile_peer_list,
            send_from_mobile=self._send_from_mobile,
            state_dir=data_dir(),
            pair_codes=self.pairing.active_codes,
            receive_file=self._receive_mobile_file,
            downloads_dir=downloads_dir() / "Del móvil",
        )
        self._control_server: asyncio.AbstractServer | None = None
        self._inbox_path = data_dir() / "inbox.jsonl"
        self._media_dir = data_dir() / "media"
        self._media_dir.mkdir(parents=True, exist_ok=True)
        self._mobile_fanout_task: asyncio.Task | None = None
        self._last_cloud_notify_key = ""
        self._config_mtime = self._read_config_mtime()
        self._init_call_watch()

    # ------------------------------------------------------ incoming calls
    def _init_call_watch(self) -> None:
        self._call_lock = threading.Lock()
        self._notified_call_ids: list[int] = []
        self._ringing_call_id = 0
        self._ringtone: Any = None
        self._call_task: asyncio.Task | None = None

    def _poll_incoming_call(self) -> None:
        """One background check for a ringing call (runs off the event loop).

        The open AidyChat window polls calls itself and shows Contestar /
        Rechazar, so the daemon only steps in while no window is running.
        Each call id produces a single notification.
        """
        if not self.cloud.enabled or ui_instance_running():
            self._stop_call_alert()
            return
        try:
            call = self.cloud.incoming_call().get("call")
        except RuntimeError as exc:
            LOGGER.debug("incoming call poll: %s", exc)
            return
        if not isinstance(call, dict) or not call.get("id"):
            self._stop_call_alert()
            return
        try:
            call_id = int(call["id"])
        except (TypeError, ValueError):
            return
        with self._call_lock:
            if call_id == self._ringing_call_id:
                return
        self._stop_call_alert()
        with self._call_lock:
            if call_id in self._notified_call_ids:
                return
            self._notified_call_ids.append(call_id)
            del self._notified_call_ids[:-_NOTIFIED_CALLS_KEPT]
            self._ringing_call_id = call_id
        try:
            chat_id = int(call.get("chat_id") or 0)
        except (TypeError, ValueError):
            chat_id = 0
        caller = str(call.get("caller_name") or "Contacto")
        LOGGER.info("llamada entrante %s de %s (ventana cerrada)", call_id, caller)
        notify_incoming_call(
            caller,
            video=call.get("call_type") == "video",
            target=f"cloud:{chat_id}" if chat_id > 0 else "",
            on_action=lambda action: self._on_call_action(call_id, action),
        )
        ringtone = start_ringtone()
        with self._call_lock:
            if self._ringing_call_id == call_id:
                self._ringtone = ringtone
                ringtone = None
        stop_ringtone(ringtone)  # the call was answered meanwhile

    def _on_call_action(self, call_id: int, action: str) -> None:
        """Contestar / Rechazar from the notification (notify action thread)."""
        with self._call_lock:
            if self._ringing_call_id == call_id:
                self._ringing_call_id = 0
                ringtone, self._ringtone = self._ringtone, None
            else:
                ringtone = None
        stop_ringtone(ringtone)
        if action == "decline":
            try:
                self.cloud.hangup_call(call_id, "declined")
            except RuntimeError as exc:
                LOGGER.warning("no se pudo rechazar la llamada %s: %s", call_id, exc)
        # "answer": notify opens AidyChat on the chat; its own call poll shows
        # the ringing call with Contestar / Rechazar in the call panel.

    def _stop_call_alert(self) -> None:
        with self._call_lock:
            self._ringing_call_id = 0
            ringtone, self._ringtone = self._ringtone, None
        stop_ringtone(ringtone)

    async def _call_poll_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._poll_incoming_call)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("incoming call poll: ciclo fallido, se reintenta")
            await asyncio.sleep(CALL_POLL_SECONDS)

    async def _on_pair_ask(self, body: dict[str, Any], peer_host: str) -> dict[str, Any]:
        name = str(body.get("display_name") or peer_host or "PC")
        notify(
            "AidyChat",
            f"{name} quiere conectarse. Ábrelo para aprobar.",
            kind="important",
        )
        return await self.pairing.wait_ask(body, peer_host)

    def _apply_pair_result(self, result: dict[str, Any]) -> dict[str, Any]:
        if not result.get("ok"):
            return result
        self.cfg.team_id = str(result["team_id"])
        self.cfg.team_secret = str(result["team_secret"])
        save_config(self.cfg)
        self.discovery.peers.clear()
        self.discovery.mismatches.clear()
        host = str(result.get("host") or "").strip()
        if host and host not in ("local",):
            self.discovery.remember_host(host)
        self.discovery.request_rescan()
        if not result.get("already_member"):
            notify(
                "AidyChat",
                f"Emparejado con {result.get('host_name') or 'otro PC'}",
                kind="important",
            )
        return result

    def _on_lan_message(self, message: LinkMessage) -> None:
        self._materialize_media(message)
        self._persist(message)
        preview = message.display_text() or message.filename or "Mensaje"
        # Skip echoes / own outbound so the host does not notify itself.
        if message.from_id != self.cfg.node_id:
            notify(
                message.from_name or "AidyChat",
                preview,
                kind="message",
                target=f"lan:{message.from_id}",
            )
        LOGGER.info("lan msg from %s: %s", message.from_name, preview[:80])
        self._schedule_mobile_fanout(message)

    @staticmethod
    def _read_config_mtime() -> float:
        try:
            return config_path().stat().st_mtime
        except OSError:
            return 0.0

    def _reload_cloud_config(self) -> None:
        """Pick up a login, logout or new token saved by the AidyChat window.

        The daemon starts 20 s after the session. If the user signs in later,
        or the window renews the token, the old copy here would never poll (or
        poll with a revoked token) and background notifications stay silent.
        """
        mtime = self._read_config_mtime()
        if not mtime or mtime == getattr(self, "_config_mtime", 0.0):
            return
        self._config_mtime = mtime
        fresh = load_config()
        if fresh is None:
            return
        before = (self.cfg.cloud.enabled, self.cfg.cloud.base_url, self.cfg.cloud.bearer_token)
        self.cfg.cloud = fresh.cloud
        after = (fresh.cloud.enabled, fresh.cloud.base_url, fresh.cloud.bearer_token)
        if before != after:
            self.cloud._self_user_id = fresh.cloud.peer_user_ids.get("self")
            self.cloud._last_poll_fingerprint = ""
            self.cloud._last_poll_count = 0
            LOGGER.info(
                "cloud config recargada: enabled=%s base=%s",
                fresh.cloud.enabled,
                fresh.cloud.base_url,
            )

    def _on_cloud_batch(self, batch: list[LinkMessage]) -> None:
        fresh: list[LinkMessage] = []
        reading = focused_chat_id()
        for message in batch:
            self._persist(message)
            self._schedule_mobile_fanout(message)
            # The bridge already surfaces each new message once. The window
            # marks the open conversation read; don't pop a bubble over it.
            if reading and _cloud_chat_id(message.from_id) == reading:
                continue
            fresh.append(message)
        if not fresh:
            return
        by_conversation: dict[str, LinkMessage] = {}
        for message in fresh:
            by_conversation[message.from_id] = message
        if len(by_conversation) == 1:
            message = next(iter(by_conversation.values()))
            notify(
                f"{message.from_name} (cloud)",
                message.display_text() or "Mensaje",
                kind="message",
                target=f"cloud:{message.from_id.removeprefix('cloud:')}"
                if message.from_id.startswith("cloud:")
                else "",
                reply_chat_id=_cloud_chat_id(message.from_id),
            )
            return
        for message in by_conversation.values():
            chat_id = _cloud_chat_id(message.from_id)
            notify(
                f"{message.from_name} (cloud)",
                message.display_text() or "Mensaje",
                kind="message",
                target=f"cloud:{chat_id}" if chat_id else "",
                reply_chat_id=chat_id,
            )

    def _mobile_peer_list(self) -> list[dict[str, Any]]:
        return [
            {
                "node_id": p.node_id,
                "display_name": p.display_name,
                "host": p.host,
            }
            for p in self.discovery.list_online()
        ]

    def _schedule_mobile_fanout(self, message: LinkMessage) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.mobile.broadcast_message(message))

    async def _receive_mobile_file(
        self, from_id: str, from_name: str, path: Path, mime: str
    ) -> dict[str, Any]:
        """A file AidyC_launcher left in the downloads folder: log it and tell."""
        kind = mime.split("/", 1)[0]
        message = LinkMessage.create(
            from_id=from_id,
            from_name=f"{from_name} (móvil)",
            to_id=self.cfg.node_id,
            text="",
            team_id=self.cfg.team_id,
            via="lan",
            kind=kind if kind in ("image", "video") else "file",
            filename=path.name,
            mime=mime,
            media_path=str(path),
        )
        self._persist(message)
        await self.mobile.broadcast_message(message)
        photo = message.kind == "image"
        preview = await asyncio.to_thread(thumbnail, path) if photo else None
        await asyncio.to_thread(
            notify,
            f"{'Imagen' if photo else 'Archivo'} de {from_name}",
            f"{path.name} está en Descargas/Del móvil",
            image=str(preview or ""),
        )
        return {}

    async def _send_from_mobile(
        self,
        from_id: str,
        from_name: str,
        to_id: str,
        text: str,
        *,
        media_b64: str = "",
        filename: str = "",
        mime: str = "",
    ) -> dict[str, Any]:
        from .messages import MAX_ATTACHMENT_BYTES

        text = (text or "").strip()
        media_b64 = (media_b64 or "").strip()
        filename = (filename or "").strip()
        mime = (mime or "").strip()
        if not text and not media_b64:
            return {"ok": False, "error": "mensaje vacío"}

        kind = "text"
        if media_b64:
            try:
                raw = base64.b64decode(media_b64, validate=False)
            except Exception:
                return {"ok": False, "error": "archivo inválido"}
            if not raw:
                return {"ok": False, "error": "archivo vacío"}
            if len(raw) > MAX_ATTACHMENT_BYTES:
                return {"ok": False, "error": "Máximo 15 MB por archivo"}
            if not mime:
                mime = "application/octet-stream"
            if mime.startswith("image/"):
                kind = "image"
            elif mime.startswith("video/"):
                kind = "video"
            else:
                kind = "file"
            if not filename:
                if kind == "image":
                    filename = "foto.jpg"
                elif kind == "video":
                    filename = "video.mp4"
                else:
                    filename = "archivo.bin"

        target = (to_id or "*").strip() or "*"
        message = LinkMessage.create(
            from_id=from_id,
            from_name=f"{from_name} (móvil)",
            to_id=self.cfg.node_id if target == "*" else target,
            text=text,
            team_id=self.cfg.team_id,
            via="lan",
            kind=kind,
            filename=filename,
            mime=mime,
            media_b64=media_b64,
        )

        route = "host"
        detail = ""
        mobile_ids = {m["node_id"] for m in self.mobile.list_sessions()}
        if target in mobile_ids:
            route = "mobile"
        elif target not in ("*", self.cfg.node_id):
            # Keep media_b64 for LAN transit, then save a local copy.
            result = await self.router.send_message(target, message)
            if result.route == "failed":
                return {
                    "ok": False,
                    "route": "failed",
                    "error": result.detail or "No se pudo enviar",
                    "detail": result.detail,
                }
            route = result.route
            detail = result.detail
            if result.message is not None:
                message = result.message

        self._materialize_media(message)
        self._persist(message)
        await self.mobile.broadcast_message(message)
        # Phone already showed the send — do not ping the desktop again.
        return {
            "ok": True,
            "route": route,
            "detail": detail,
            "message": message.as_dict(),
        }

    async def _send_to_mobile(self, target: str, text: str, file_path: str) -> dict[str, Any]:
        def failed(detail: str) -> dict[str, Any]:
            return {"ok": False, "route": "failed", "detail": detail, "message": None}

        if not self.mobile.can_reach(target):
            return failed("El móvil está desconectado. Vuelve a abrir el chat en el teléfono.")
        try:
            if file_path:
                message = LinkMessage.from_file(
                    Path(file_path),
                    from_id=self.cfg.node_id,
                    from_name=self.cfg.display_name,
                    to_id=target,
                    team_id=self.cfg.team_id,
                    caption=text,
                )
            elif text.strip():
                message = LinkMessage.create(
                    from_id=self.cfg.node_id,
                    from_name=self.cfg.display_name,
                    to_id=target,
                    text=text.strip(),
                    team_id=self.cfg.team_id,
                    via="lan",
                )
            else:
                return failed("mensaje vacío")
        except (OSError, ValueError) as exc:
            return failed(str(exc))
        # Phones download attachments from the saved copy, so it must exist first.
        self._materialize_media(message)
        route = "mobile"
        detail = target
        if not await self.mobile.deliver_to(target, message):
            if not self.mobile.queue_for(target, message):
                return failed("El móvil se desconectó. Vuelve a abrir el chat en el teléfono.")
            route = "pending"
            detail = "El móvil está desconectado: le llegará cuando abra AidyC."
        self._persist(message)
        return {"ok": True, "route": route, "detail": detail, "message": message.as_dict()}

    def _safe_name(self, name: str) -> str:
        cleaned = re.sub(r"[^\w.\-()+ ]+", "_", (name or "archivo").strip()) or "archivo"
        return cleaned[:120]

    def _materialize_media(self, message: LinkMessage) -> None:
        """Decode transit media_b64 into a local file and drop the payload."""
        if not message.media_b64:
            if message.media_path and Path(message.media_path).is_file():
                return
            return
        try:
            raw = base64.b64decode(message.media_b64, validate=False)
        except Exception as exc:
            LOGGER.warning("bad media payload: %s", exc)
            message.media_b64 = ""
            return
        filename = self._safe_name(message.filename or f"{message.msg_id}.bin")
        target = self._media_dir / f"{message.msg_id[:8]}_{filename}"
        try:
            target.write_bytes(raw)
            message.media_path = str(target)
            message.media_b64 = ""
            if not message.kind or message.kind == "text":
                message.kind = "image" if (message.mime or "").startswith("image/") else "file"
        except OSError as exc:
            LOGGER.warning("media save failed: %s", exc)

    def _persist(self, message: LinkMessage) -> None:
        self._materialize_media(message)
        try:
            with self._inbox_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(message.as_dict(), ensure_ascii=False) + "\n")
        except OSError as exc:
            LOGGER.debug("inbox write failed: %s", exc)

    async def start(self) -> None:
        sock = control_socket_path()
        if sock.exists():
            try:
                sock.unlink()
            except OSError:
                pass

        # Bind the UI control socket first so a partial start never leaves
        # LAN ports up without a way for the window to talk to the daemon.
        self._control_server = await asyncio.start_unix_server(
            self._handle_control,
            path=str(sock),
        )
        self._owns_socket = True
        os.chmod(sock, 0o600)
        try:
            (runtime_dir() / "aidylink.pid").write_text(
                f"{os.getpid()}\n", encoding="utf-8"
            )
        except OSError:
            pass

        await self.discovery.start()
        await self.lan.start()
        try:
            # Phones only keep the chat in memory: after a restart they get it from here.
            for item in self._read_inbox(80):
                self.mobile.remember(item)
            await self.mobile.start()
        except OSError as exc:
            LOGGER.warning("mobile gateway no arrancó (%s); el chat de PC sigue OK", exc)

        if self.cloud.enabled:
            try:
                uid = await asyncio.to_thread(self.cloud.refresh_self_id)
                if uid is not None:
                    save_config(self.cfg)
                    self._config_mtime = self._read_config_mtime()
                    LOGGER.info("cloud self user_id=%s", uid)
            except Exception as exc:
                LOGGER.warning("cloud init: %s", exc)
        else:
            LOGGER.info("cloud sin sesión: esperando inicio de sesión en AidyChat")
        # Always run: the loop idles until a login lands in config.json.
        self._cloud_task = asyncio.create_task(
            self.cloud.poll_loop(
                self.cfg.cloud.poll_seconds,
                self._on_cloud_batch,
                before_poll=self._reload_cloud_config,
            ),
            name="aidylink-cloud-poll",
        )
        # Calls ring even with the AidyChat window closed.
        self._call_task = asyncio.create_task(
            self._call_poll_loop(), name="aidylink-call-poll"
        )

        LOGGER.info(
            "AidyLink up as %s (%s) team=%s lan=%s",
            self.cfg.display_name,
            self.cfg.node_id[:8],
            self.cfg.team_id,
            self.discovery.lan_ip,
        )
        notify(
            "AidyLink",
            f"En línea como {self.cfg.display_name}",
            kind="status",
        )

    async def stop(self) -> None:
        call_task = getattr(self, "_call_task", None)
        if call_task is not None:
            call_task.cancel()
            self._call_task = None
        self._stop_call_alert()
        if self._control_server:
            self._control_server.close()
            await self._control_server.wait_closed()
            self._control_server = None
        await self.mobile.stop()
        await self.lan.stop()
        await self.discovery.stop()
        if not getattr(self, "_owns_socket", False):
            return
        self._owns_socket = False
        sock = control_socket_path()
        if sock.exists():
            try:
                sock.unlink()
            except OSError:
                pass
        pid_path = runtime_dir() / "aidylink.pid"
        if pid_path.exists():
            try:
                pid_path.unlink()
            except OSError:
                pass

    async def _handle_control(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=5.0)
            req = json.loads(raw.decode("utf-8")) if raw else {}
            resp = await self._dispatch(req if isinstance(req, dict) else {})
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception as exc:
            try:
                writer.write(
                    (json.dumps({"ok": False, "error": str(exc)}) + "\n").encode("utf-8")
                )
                await writer.drain()
            except Exception:
                pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _dispatch(self, req: dict[str, Any]) -> dict[str, Any]:
        cmd = str(req.get("cmd") or "")
        if cmd == "ping":
            return {"ok": True, "pong": True}
        if cmd == "status":
            mismatches = self.discovery.list_mismatches()
            return {
                "ok": True,
                "node_id": self.cfg.node_id,
                "display_name": self.cfg.display_name,
                "team_id": self.cfg.team_id,
                "group_code": self.pairing.group_code(),
                "lan_ip": self.discovery.lan_ip,
                "cloud_enabled": self.cloud.enabled,
                "peers": len(self.discovery.list_online()),
                "mismatches": len(mismatches),
            }
        if cmd == "rescan":
            try:
                self.discovery._send_beacon()
            except OSError:
                pass
            self.discovery.request_rescan()
            return {"ok": True, "rescanning": True}
        if cmd == "peers":
            peers = [
                {
                    "node_id": p.node_id,
                    "display_name": p.display_name,
                    "host": p.host,
                    "message_port": p.message_port,
                    "aidychat_user_id": p.aidychat_user_id,
                    "kind": "lan",
                }
                for p in self.discovery.list_online()
            ]
            peers.extend(self.mobile.list_sessions())
            mismatches = [
                {
                    "host": h.host,
                    "reason": h.reason,
                    "display_name": h.display_name,
                }
                for h in self.discovery.list_mismatches()
            ]
            return {"ok": True, "peers": peers, "mismatches": mismatches}
        if cmd == "pair_host":
            info = self.pairing.start_host()
            group_code = str(info.get("group_code") or self.pairing.group_code())
            # Prefer durable group code in the QR so Wi‑Fi changes don't break joins.
            urls = self.mobile.pair_urls(group_code)
            info["group_code"] = group_code
            info["mobile_urls"] = urls
            info["mobile_url"] = urls[0] if urls else ""
            info["mobile_port"] = self.mobile.port
            info["lan_ip"] = self.mobile.lan_ip
            return info
        if cmd == "pair_info":
            code = self.pairing.group_code()
            urls = self.mobile.pair_urls(code)
            return {
                "ok": True,
                "group_code": code,
                "display_name": self.cfg.display_name,
                "team_id": self.cfg.team_id,
                "lan_ip": self.mobile.lan_ip,
                "mobile_url": urls[0] if urls else "",
                "mobile_urls": urls,
            }
        if cmd == "pair_stop":
            self.pairing.stop()
            return {"ok": True}
        if cmd == "pair_status":
            status = self.pairing.status()
            code = str(status.get("group_code") or self.pairing.group_code())
            status["group_code"] = code
            urls = self.mobile.pair_urls(code)
            status["mobile_urls"] = urls
            status["mobile_url"] = urls[0] if urls else ""
            status["mobiles"] = len(self.mobile.list_sessions())
            return status
        if cmd == "phones":
            online = {s["node_id"] for s in self.mobile.list_sessions()}
            phones = self.mobile.devices.public_list() if self.mobile.devices else []
            for phone in phones:
                phone["online"] = phone["node_id"] in online
            return {"ok": True, "phones": phones}
        if cmd == "phone_forget":
            ok = self.mobile.forget_device(str(req.get("node_id") or ""))
            return {"ok": ok} if ok else {"ok": False, "error": "Ese teléfono no está emparejado"}
        if cmd == "pair_join":
            pin = str(req.get("pin") or "").strip()
            hosts = [h.host for h in self.discovery.list_mismatches()]
            hosts.extend(p.host for p in self.discovery.list_online())
            hosts.extend(self.discovery._known_hosts.keys())
            result = await self.pairing.join(pin, hosts=hosts)
            return self._apply_pair_result(result)
        if cmd == "pair_ask":
            host = str(req.get("host") or "").strip()
            port = req.get("port")
            result = await self.pairing.ask_host(
                host,
                message_port=int(port) if port else None,
            )
            return self._apply_pair_result(result)
        if cmd == "pair_pending":
            return {"ok": True, "asks": self.pairing.list_pending_asks()}
        if cmd == "pair_decide":
            ask_id = str(req.get("ask_id") or "").strip()
            approve = bool(req.get("approve"))
            return self.pairing.decide_ask(ask_id, approve=approve)
        if cmd == "send":
            target = str(req.get("to") or "")
            text = str(req.get("text") or "")
            host = str(req.get("host") or "").strip()
            port = req.get("port")
            file_path = str(req.get("file") or "").strip()

            # PC → phone. The UI sends the peer's host ("mobile"), which is only a
            # label: phones are reached through the gateway, never as a LAN host.
            if target.startswith("mobile:"):
                return await self._send_to_mobile(target, text, file_path)

            if file_path and host:
                # Prefer explicit LAN host from the UI selection (more reliable).
                message = None
                try:
                    from .messages import LinkMessage as _LM

                    message = _LM.from_file(
                        Path(file_path),
                        from_id=self.cfg.node_id,
                        from_name=self.cfg.display_name,
                        to_id=target or "*",
                        team_id=self.cfg.team_id,
                        caption=text,
                        via="lan",
                    )
                except (OSError, ValueError) as exc:
                    return {"ok": False, "route": "failed", "detail": str(exc), "message": None}
                result = await self.router.send_direct(
                    host=host,
                    port=int(port or self.cfg.message_port),
                    text=text or message.display_text(),
                    to_id=target or "*",
                    message=message,
                )
            elif file_path:
                result = await self.router.send_file(target, Path(file_path), caption=text)
            elif host:
                result = await self.router.send_direct(
                    host=host,
                    port=int(port or self.cfg.message_port),
                    text=text,
                    to_id=target or "*",
                )
            else:
                result = await self.router.send_text(target, text)
            if result.route != "failed" and result.message is not None:
                # Keep a local copy of outgoing attachments for the chat UI.
                if result.message.media_b64 and not result.message.media_path:
                    self._materialize_media(result.message)
                elif result.message.media_path and result.message.media_b64:
                    # Persist without re-encoding the original path payload.
                    result.message.media_b64 = ""
                self._persist(result.message)
                self._schedule_mobile_fanout(result.message)
            return {
                "ok": result.route != "failed",
                "route": result.route,
                "detail": result.detail,
                "message": result.message.as_dict() if result.message else None,
            }
        if cmd == "inbox":
            limit = max(1, min(int(req.get("limit") or 100), 500))
            return {"ok": True, "messages": self._read_inbox(limit)}
        return {"ok": False, "error": f"unknown cmd: {cmd}"}

    def _read_inbox(self, limit: int) -> list[dict[str, Any]]:
        if not self._inbox_path.is_file():
            return []
        try:
            lines = self._inbox_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out: list[dict[str, Any]] = []
        for line in lines[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                out.append(item)
        return out


def _claim_daemon() -> IO[str] | None:
    """Lock held for the daemon's whole life, or None if another one is running.

    A second daemon used to unlink the first one's control socket, fail on the
    busy ports and exit, leaving the window with nobody to talk to.
    """
    lock = (runtime_dir() / "aidylink.lock").open("w", encoding="utf-8")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    try:
        # Daemons from before the lock existed.
        alive = bool(control_request({"cmd": "ping"}, timeout=1.0).get("ok"))
    except (OSError, RuntimeError, ValueError):
        alive = False
    if alive:
        lock.close()
        return None
    return lock


async def run_daemon(cfg: LinkConfig | None = None) -> None:
    config = cfg or load_config()
    if config is None:
        print(
            "Sin configuración. Abre AidyChat o ejecuta: "
            "aidylink init --name NOMBRE --team EQUIPO",
            file=sys.stderr,
        )
        # aidylink.service does not retry on this status: the window starts the
        # service once the computer has a name.
        raise SystemExit(EXIT_NO_CONFIG)
    if not config.team_secret:
        raise SystemExit("Falta team_secret en la configuración")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    lock = _claim_daemon()
    if lock is None:
        LOGGER.info("AidyLink ya está corriendo; este proceso termina")
        return
    daemon = AidylinkDaemon(config)
    try:
        await daemon.start()
    except Exception:
        try:
            await daemon.stop()
        except Exception:
            pass
        raise

    stop_event = asyncio.Event()

    def _stop(*_args: object) -> None:
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _stop)
        except NotImplementedError:
            signal.signal(sig, lambda *_: _stop())

    try:
        await stop_event.wait()
    finally:
        await daemon.stop()


def control_request(payload: dict[str, Any], *, timeout: float = 5.0) -> dict[str, Any]:
    """Sync helper for CLI → daemon over the unix socket."""
    import socket

    path = str(control_socket_path())
    if not Path(path).exists():
        raise RuntimeError("Daemon no está corriendo (no hay socket de control)")
    raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall(raw)
        chunks: list[bytes] = []
        while True:
            piece = sock.recv(4096)
            if not piece:
                break
            chunks.append(piece)
            if b"\n" in piece:
                break
    line = b"".join(chunks).split(b"\n", 1)[0]
    return json.loads(line.decode("utf-8"))
