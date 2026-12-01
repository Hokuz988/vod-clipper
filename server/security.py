"""Tokens Bearer (cliente x worker), bloqueio por tentativas e limite de tamanho do corpo."""
from __future__ import annotations

import hmac
import threading
import time

from starlette.types import ASGIApp, Receive, Scope, Send


class AuthGuard:
    def __init__(self, client_token: str, worker_token: str, max_failures: int, lockout_s: int):
        self.tokens = {"client": client_token, "worker": worker_token}
        self.max_failures, self.lockout_s = max_failures, lockout_s
        self._fail: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}
        self._lock = threading.Lock()

    def is_locked(self, ip: str) -> bool:
        with self._lock:
            until = self._locked.get(ip, 0)
            if until and until < time.time():
                self._locked.pop(ip, None)
                self._fail.pop(ip, None)
                return False
            return until > 0

    def check(self, header: str | None, role: str, ip: str) -> str:
        """Retorna 'ok' | 'locked' | 'denied'."""
        if self.is_locked(ip):
            return "locked"
        token = (header or "")[7:] if (header or "").lower().startswith("bearer ") else ""
        if token and hmac.compare_digest(token.encode(), self.tokens[role].encode()):
            return "ok"
        with self._lock:
            window = [t for t in self._fail.get(ip, []) if t > time.time() - self.lockout_s] + [time.time()]
            self._fail[ip] = window
            if len(window) >= self.max_failures:
                self._locked[ip] = time.time() + self.lockout_s
                return "locked"
        return "denied"


class BodyLimit:
    """Rejeita corpos maiores que max_bytes (Content-Length ou streaming)."""

    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for k, v in scope.get("headers", []):
            if k == b"content-length" and v.isdigit() and int(v) > self.max_bytes:
                return await _plain(send, 413, b"corpo grande demais")
        seen = 0

        async def limited() -> dict:
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > self.max_bytes:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await _plain(send, 413, b"corpo grande demais")


class _TooLarge(Exception):
    pass


async def _plain(send: Send, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
    await send({"type": "http.response.body", "body": body})


class BearerASGI:
    """Protege um app ASGI montado (o MCP) com o token de cliente."""

    def __init__(self, app: ASGIApp, guard: AuthGuard, role: str = "client"):
        self.app, self.guard, self.role = app, guard, role

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            ip = (scope.get("client") or ("?", 0))[0]
            res = self.guard.check(headers.get("authorization"), self.role, ip)
            if res == "locked":
                return await _plain(send, 429, b"muitas tentativas; tente mais tarde")
            if res != "ok":
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain"), (b"www-authenticate", b"Bearer")]})
                return await send({"type": "http.response.body", "body": b"token invalido"})
        await self.app(scope, receive, send)
