"""LAN TCP JSON-lines transport for signed chat envelopes + presence hello."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable

from . import PROTOCOL
from .config import LinkConfig
from .crypto import sign_payload, verify_payload
from .messages import MAX_ATTACHMENT_BYTES, LinkMessage

LOGGER = logging.getLogger(__name__)

# One envelope is one JSON line with the attachment in base64. asyncio's default
# line limit is 64 KiB, which dropped every bigger file.
MAX_LINE_BYTES = MAX_ATTACHMENT_BYTES * 4 // 3 + 256 * 1024

PairAskHandler = Callable[[dict[str, Any], str], Awaitable[dict[str, Any]]]


def _check_ack(ack: bytes) -> None:
    """Raise unless the peer accepted the message."""
    if not ack:
        raise RuntimeError("el otro equipo cerró la conexión sin recibir el mensaje")
    try:
        reply = json.loads(ack.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        reply = None
    if not isinstance(reply, dict) or not reply.get("ok"):
        reason = reply.get("error") if isinstance(reply, dict) else ""
        raise RuntimeError(f"el otro equipo rechazó el mensaje: {reason or 'respuesta inválida'}")


class LanTransport:
    def __init__(
        self,
        cfg: LinkConfig,
        *,
        on_message: Callable[[LinkMessage], None] | None = None,
        on_presence: Callable[[dict[str, Any], str], None] | None = None,
        presence_body: Callable[[], dict[str, Any]] | None = None,
        on_pair_request: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
        on_pair_ask: PairAskHandler | None = None,
    ) -> None:
        self.cfg = cfg
        self.on_message = on_message
        self.on_presence = on_presence
        self.presence_body = presence_body
        self.on_pair_request = on_pair_request
        self.on_pair_ask = on_pair_ask
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle_client,
            host="0.0.0.0",
            port=self.cfg.message_port,
            limit=MAX_LINE_BYTES,
        )
        LOGGER.info("lan messages listening on tcp/%s", self.cfg.message_port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def send(self, host: str, port: int, message: LinkMessage) -> None:
        body = message.to_body()
        body["protocol"] = PROTOCOL
        envelope = {"body": body, "sig": sign_payload(self.cfg.team_secret, body)}
        line = (json.dumps(envelope, ensure_ascii=False) + "\n").encode("utf-8")
        # Attachments can be multi‑MB; give the peer time to accept.
        connect_timeout = 30.0 if message.media_b64 else 4.0
        ack_timeout = 60.0 if message.media_b64 else 2.0
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=connect_timeout,
        )
        try:
            writer.write(line)
            await writer.drain()
            try:
                ack = await asyncio.wait_for(reader.readline(), timeout=ack_timeout)
            except asyncio.TimeoutError:
                if message.media_b64:
                    raise RuntimeError("el otro equipo no confirmó el archivo") from None
                return
            _check_ack(ack)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    def _reply_presence(self) -> dict[str, Any]:
        if self.presence_body is not None:
            body = dict(self.presence_body())
        else:
            body = {
                "protocol": PROTOCOL,
                "type": "presence",
                "node_id": self.cfg.node_id,
                "display_name": self.cfg.display_name,
                "team_id": self.cfg.team_id,
                "message_port": self.cfg.message_port,
                "host": "0.0.0.0",
                "ts": 0,
            }
        body["type"] = "presence"
        body["protocol"] = PROTOCOL
        return {
            "ok": True,
            "body": body,
            "sig": sign_payload(self.cfg.team_secret, body),
        }

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        peername = ""
        try:
            addr = writer.get_extra_info("peername")
            if isinstance(addr, tuple) and addr:
                peername = str(addr[0])
            # Chat attachments may be large single-line JSON payloads.
            raw = await asyncio.wait_for(reader.readline(), timeout=120.0)
            if not raw:
                return
            try:
                envelope = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                writer.write(b'{"ok":false,"error":"bad json"}\n')
                await writer.drain()
                return
            body = envelope.get("body") if isinstance(envelope, dict) else None
            sig = envelope.get("sig") if isinstance(envelope, dict) else None
            if not isinstance(body, dict) or body.get("protocol") != PROTOCOL:
                writer.write(b'{"ok":false,"error":"bad protocol"}\n')
                await writer.drain()
                return

            msg_type = str(body.get("type") or "")
            # Pairing happens before team/HMAC checks: the whole point is that
            # the two PCs do not share a secret yet.
            if msg_type == "pair_request":
                reply = None
                if self.on_pair_request is not None:
                    reply = self.on_pair_request(body)
                if not reply:
                    writer.write(b'{"ok":false,"error":"pairing"}\n')
                else:
                    writer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
                await writer.drain()
                return

            if msg_type == "pair_ask":
                if self.on_pair_ask is None:
                    writer.write(b'{"ok":false,"error":"pairing"}\n')
                else:
                    reply = await self.on_pair_ask(body, peername)
                    writer.write(
                        (json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8")
                    )
                await writer.drain()
                return

            if body.get("team_id") != self.cfg.team_id:
                writer.write(b'{"ok":false,"error":"team"}\n')
                await writer.drain()
                return
            if not verify_payload(self.cfg.team_secret, body, str(sig or "")):
                writer.write(b'{"ok":false,"error":"sig"}\n')
                await writer.drain()
                return

            if msg_type == "presence_hello":
                if self.on_presence:
                    self.on_presence(body, peername or str(body.get("host") or ""))
                reply = self._reply_presence()
                writer.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
                await writer.drain()
                return

            if msg_type != "chat":
                writer.write(b'{"ok":false,"error":"type"}\n')
                await writer.drain()
                return
            # Accept if addressed to us or broadcast team ("*")
            to_id = str(body.get("to_id") or "")
            if to_id not in (self.cfg.node_id, "*", ""):
                writer.write(b'{"ok":false,"error":"not for me"}\n')
                await writer.drain()
                return
            message = LinkMessage.from_body(body, via="lan")
            writer.write(b'{"ok":true}\n')
            await writer.drain()
            if self.on_message:
                self.on_message(message)
        except Exception as exc:
            LOGGER.debug("lan client error: %s", exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
