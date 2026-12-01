"""API REST (FastAPI) + MCP em /mcp + tarefas de fundo (monitor de canais, avisos de expiração)."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import ServerSettings
from .db import DB
from .mcp_tools import build_mcp, mcp_asgi
from .security import AuthGuard, BearerASGI, BodyLimit
from .service import Invalid, NotFound, Notifier, Service
from .twitch import TwitchClient, monitor_once

log = logging.getLogger("server")


class SubmitIn(BaseModel):
    url: str = Field(max_length=500)


class ChannelIn(BaseModel):
    login: str = Field(max_length=40)
    template: str | None = Field(default=None, max_length=60)
    top_n: int = 10
    authorized_note: str | None = Field(default=None, max_length=300)


class PauseIn(BaseModel):
    paused: bool = True


class ResumeIn(BaseModel):
    redo: str | None = Field(default=None, max_length=30)


class RenderIn(BaseModel):
    clip_id: str = Field(max_length=20)
    template: str | None = Field(default=None, max_length=60)


def create_app(s: ServerSettings, notifier: Notifier | None = None, twitch: TwitchClient | None = None,
               background: bool = True) -> FastAPI:
    db = DB(s.db_path)
    svc = Service(db, s, notifier)
    guard = AuthGuard(s.client_token, s.worker_token, s.auth_max_failures, s.auth_lockout_s)
    if twitch is None and s.twitch_client_id and s.twitch_client_secret:
        twitch = TwitchClient(db, s.twitch_client_id, s.twitch_client_secret)
    resolver = twitch.user if twitch else None
    mcp = build_mcp(svc, resolver)
    mcp_app = mcp_asgi(mcp, s.allowed_hosts)

    async def loop() -> None:
        last_poll = 0.0
        while True:
            try:
                await asyncio.to_thread(svc.check_expiring)
                t = asyncio.get_running_loop().time()
                if twitch and t - last_poll >= s.poll_interval_min * 60:
                    last_poll = t
                    new = await asyncio.to_thread(monitor_once, svc, twitch)
                    if new:
                        log.info("monitor: %d job(s) novo(s): %s", len(new), new)
            except Exception as e:  # noqa: BLE001
                log.warning("tarefa de fundo falhou: %s", e)
            await asyncio.sleep(60)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp_app.router.lifespan_context(mcp_app):
            task = asyncio.create_task(loop()) if background else None
            yield
            if task:
                task.cancel()
        db.close()

    app = FastAPI(title="vod-clipper", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.svc, app.state.db, app.state.guard = svc, db, guard

    def _auth(role: str):
        def dep(request: Request) -> None:
            ip = request.client.host if request.client else "?"
            res = guard.check(request.headers.get("authorization"), role, ip)
            if res == "locked":
                raise HTTPException(429, "muitas tentativas; tente mais tarde")
            if res != "ok":
                raise HTTPException(401, "token inválido", headers={"WWW-Authenticate": "Bearer"})
        return dep

    client = Depends(_auth("client"))
    worker = Depends(_auth("worker"))

    @app.exception_handler(NotFound)
    async def _nf(_, e: NotFound):
        return JSONResponse({"detail": str(e)}, status_code=404)

    @app.exception_handler(Invalid)
    async def _inv(_, e: Invalid):
        return JSONResponse({"detail": str(e)}, status_code=422)

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    # ------------------------------------------------------------ cliente --
    @app.get("/api/info", dependencies=[client])
    def info() -> dict:
        return svc.info()

    @app.post("/api/jobs", dependencies=[client])
    def submit(body: SubmitIn) -> dict:
        job, created = svc.submit_vod(body.url)
        return {"created": created, "job": job}

    @app.get("/api/jobs", dependencies=[client])
    def jobs(status: str | None = None, limit: int = 50) -> dict:
        return {"jobs": svc.list_jobs(status, limit)}

    @app.get("/api/jobs/{job_id}", dependencies=[client])
    def job(job_id: str) -> dict:
        return svc.public_job(svc.get_job(job_id))

    @app.get("/api/jobs/{job_id}/candidates", dependencies=[client])
    def candidates(job_id: str) -> dict:
        return svc.list_candidates(job_id)

    @app.post("/api/jobs/{job_id}/judgement", dependencies=[client])
    def judgement(job_id: str, doc: dict[str, Any] = Body(...)) -> dict:
        return svc.submit_judgement(job_id, doc, source="chat")

    @app.get("/api/jobs/{job_id}/clips", dependencies=[client])
    def clips(job_id: str) -> dict:
        return {"clips": svc.list_clips(job_id)}

    @app.get("/api/clips", dependencies=[client])
    def all_clips() -> dict:
        return {"clips": svc.list_clips()}

    @app.post("/api/jobs/{job_id}/render", dependencies=[client])
    def render(job_id: str, body: RenderIn) -> dict:
        return svc.render_clip(job_id, body.clip_id, body.template)

    @app.post("/api/jobs/{job_id}/resume", dependencies=[client])
    def resume(job_id: str, body: ResumeIn | None = None) -> dict:
        return svc.resume_job(job_id, body.redo if body else None)

    @app.post("/api/jobs/{job_id}/cancel", dependencies=[client])
    def cancel(job_id: str) -> dict:
        return svc.cancel_job(job_id)

    @app.get("/api/channels", dependencies=[client])
    def channels() -> dict:
        return {"channels": svc.list_channels()}

    @app.post("/api/channels", dependencies=[client])
    def add_channel(body: ChannelIn) -> dict:
        return svc.add_channel(body.login, body.template, body.top_n, body.authorized_note, resolver)

    @app.delete("/api/channels/{login}", dependencies=[client])
    def remove_channel(login: str) -> dict:
        return {"removed": svc.remove_channel(login)}

    @app.post("/api/channels/{login}/pause", dependencies=[client])
    def pause_channel(login: str, body: PauseIn) -> dict:
        return svc.pause_channel(login, body.paused)

    @app.post("/api/channels/poll", dependencies=[client])
    def poll_now() -> dict:
        if not twitch:
            raise HTTPException(400, "TWITCH_CLIENT_ID/SECRET não configurados no .env")
        return {"created": monitor_once(svc, twitch)}

    @app.get("/api/worker/status", dependencies=[client])
    def worker_status() -> dict:
        return {"workers": svc.worker_status()}

    # ------------------------------------------------------------- worker --
    @app.post("/api/worker/heartbeat", dependencies=[worker])
    def heartbeat(body: dict[str, Any] = Body(...)) -> dict:
        return svc.heartbeat(str(body.get("worker_id", "worker"))[:60], body.get("info") or {})

    @app.post("/api/worker/claim", dependencies=[worker])
    def claim(body: dict[str, Any] = Body(...)) -> dict:
        return {"job": svc.claim_job(str(body.get("worker_id", "worker"))[:60])}

    @app.post("/api/worker/jobs/{job_id}/progress", dependencies=[worker])
    def progress(job_id: str, body: dict[str, Any] = Body(...)) -> dict:
        return svc.report_progress(job_id, str(body.get("worker_id", "worker"))[:60], body)

    @app.post("/api/worker/jobs/{job_id}/candidates", dependencies=[worker])
    def put_candidates(job_id: str, doc: dict[str, Any] = Body(...)) -> dict:
        svc.put_candidates(job_id, doc)
        return {"ok": True}

    @app.post("/api/worker/jobs/{job_id}/clips", dependencies=[worker])
    def put_clips(job_id: str, doc: dict[str, Any] = Body(...)) -> dict:
        svc.put_clips(job_id, doc)
        return {"ok": True}

    @app.get("/api/worker/jobs/{job_id}/judgement", dependencies=[worker])
    def get_judgement(job_id: str) -> dict:
        row = db.one("SELECT doc, source FROM judgements WHERE job_id=?", (job_id,))
        return {"judgement": row["doc"] if row else None, "source": row["source"] if row else None}

    # ---------------------------------------------------------------- MCP --
    app.mount("/mcp", BearerASGI(mcp_app, guard, "client"))
    return BodyLimit(app, s.max_body_bytes)  # type: ignore[return-value]
