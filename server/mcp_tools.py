"""Servidor MCP remoto (HTTP) fino por cima do Service. Só texto."""
from __future__ import annotations

from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .service import Invalid, NotFound, Service


def _safe(fn: Callable[..., Any]) -> Any:
    try:
        return fn()
    except (NotFound, Invalid) as e:
        return {"error": str(e)}


def build_mcp(svc: Service, resolver: Callable[[str], dict | None] | None) -> MCPServer:
    mcp = MCPServer(
        name="clipper",
        instructions=(
            "vod-clipper: transforma VODs da Twitch em clipes. Fluxo: submit_vod(url) -> get_job_status -> "
            "quando status=AGUARDANDO_JULGAMENTO, list_candidates e submit_judgement -> list_clips. "
            "Nunca há vídeo aqui, só texto e metadados. Monitore apenas canais próprios ou autorizados."),
    )

    @mcp.tool(description="Envia um VOD da Twitch para processar (idempotente: o mesmo link não duplica).")
    def submit_vod(url: str) -> dict:
        def go():
            job, created = svc.submit_vod(url)
            return {"created": created, "job": job}
        return _safe(go)

    @mcp.tool(description="Status de um job (etapas, erros, logs resumidos). Sem job_id lista os recentes.")
    def get_job_status(job_id: str | None = None) -> dict:
        if not job_id:
            return {"jobs": svc.list_jobs(limit=20), "workers": svc.worker_status()}
        return _safe(lambda: {"job": svc.public_job(svc.get_job(job_id)), "workers": svc.worker_status()})

    @mcp.tool(description="Lista os candidatos (texto: janela, transcrição, resumo do chat, scores) de um job.")
    def list_candidates(job_id: str) -> dict:
        return _safe(lambda: svc.list_candidates(job_id))

    @mcp.tool(description=(
        "Envia o julgamento: {clips:[{id, score 1-10, title, reason, start, end (segundos, frases completas), "
        "hashtags:[...]}]}. O worker valida e corta."))
    def submit_judgement(job_id: str, clips: list[dict]) -> dict:
        return _safe(lambda: svc.submit_judgement(job_id, {"clips": clips}, source="chat"))

    @mcp.tool(description="Lista clipes prontos (metadados, minutos e links). Sem job_id: os mais recentes.")
    def list_clips(job_id: str | None = None) -> dict:
        return _safe(lambda: {"clips": svc.list_clips(job_id)})

    @mcp.tool(description="Pede para renderizar um clipe com um template (executado pelo worker no PC).")
    def render_clip(job_id: str, clip_id: str, template: str | None = None) -> dict:
        return _safe(lambda: svc.render_clip(job_id, clip_id, template))

    @mcp.tool(description="Retoma um job parado/falho (opcional: redo = etapa para refazer).")
    def resume_job(job_id: str, redo: str | None = None) -> dict:
        return _safe(lambda: svc.resume_job(job_id, redo))

    @mcp.tool(description="Cancela um job.")
    def cancel_job(job_id: str) -> dict:
        return _safe(lambda: svc.cancel_job(job_id))

    @mcp.tool(description="Cadastra canal para monitorar (só canais seus ou com autorização do streamer).")
    def add_channel(login: str, template: str | None = None, top_n: int = 10, authorized_note: str | None = None) -> dict:
        return _safe(lambda: svc.add_channel(login, template, top_n, authorized_note, resolver))

    @mcp.tool(description="Remove um canal monitorado.")
    def remove_channel(login: str) -> dict:
        return {"removed": svc.remove_channel(login)}

    @mcp.tool(description="Lista os canais monitorados.")
    def list_channels() -> dict:
        return {"channels": svc.list_channels()}

    @mcp.tool(description="Pausa (paused=true) ou reativa (paused=false) o monitoramento de um canal.")
    def pause_channel(login: str, paused: bool = True) -> dict:
        return _safe(lambda: svc.pause_channel(login, paused))

    return mcp


def mcp_asgi(mcp: MCPServer, allowed_hosts: tuple[str, ...]):
    hosts = list(allowed_hosts) + [f"{h}:*" for h in allowed_hosts]
    return mcp.streamable_http_app(
        streamable_http_path="/", stateless_http=True, json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                                     allowed_origins=["https://claude.ai", "https://*.claude.ai"]),
    )
