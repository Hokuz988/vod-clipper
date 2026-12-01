"""Configuração do server (.env). Pensado para rodar igual no PC e na VPS."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent


def _get(name: str, default: str = "") -> str:
    v = os.environ.get(name, "").strip()
    return v if v else default


@dataclass(frozen=True)
class ServerSettings:
    db_path: Path
    host: str
    port: int
    client_token: str
    worker_token: str
    discord_webhook: str
    twitch_client_id: str
    twitch_client_secret: str
    poll_interval_min: float
    min_vod_minutes: float
    max_jobs_per_day: int
    vod_retention_days: int
    backfill_days: float
    expiry_warn_days: float
    worker_offline_s: int
    job_lease_s: int
    max_body_bytes: int
    auth_max_failures: int
    auth_lockout_s: int
    allowed_hosts: tuple[str, ...]


def load_server_settings(env_file: Path | None = None) -> ServerSettings:
    load_dotenv(env_file or REPO_ROOT / ".env", override=False)
    db = Path(_get("SERVER_DB", str(REPO_ROOT / "server" / "data" / "clipper.sqlite")))
    if not db.is_absolute():
        db = REPO_ROOT / db
    s = ServerSettings(
        db_path=db,
        host=_get("SERVER_HOST", "127.0.0.1"),
        port=int(_get("SERVER_PORT", "8000")),
        client_token=_get("CLIENT_TOKEN"),
        worker_token=_get("WORKER_TOKEN"),
        discord_webhook=_get("DISCORD_WEBHOOK_URL"),
        twitch_client_id=_get("TWITCH_CLIENT_ID"),
        twitch_client_secret=_get("TWITCH_CLIENT_SECRET"),
        poll_interval_min=float(_get("CHANNEL_POLL_MIN", "7")),
        min_vod_minutes=float(_get("MIN_VOD_MINUTES", "20")),
        max_jobs_per_day=int(_get("MAX_JOBS_PER_DAY", "3")),
        vod_retention_days=int(_get("VOD_RETENTION_DAYS", "7")),
        backfill_days=float(_get("MONITOR_BACKFILL_DAYS", "2")),
        expiry_warn_days=float(_get("EXPIRY_WARN_DAYS", "3")),
        worker_offline_s=int(_get("WORKER_OFFLINE_S", "120")),
        job_lease_s=int(_get("JOB_LEASE_S", "900")),
        max_body_bytes=int(_get("MAX_BODY_BYTES", str(4 * 1024 * 1024))),
        auth_max_failures=int(_get("AUTH_MAX_FAILURES", "10")),
        auth_lockout_s=int(_get("AUTH_LOCKOUT_S", "900")),
        allowed_hosts=tuple(h.strip() for h in _get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()),
    )
    if len(s.client_token) < 24 or len(s.worker_token) < 24:
        raise SystemExit("CLIENT_TOKEN e WORKER_TOKEN precisam existir no .env (>= 24 caracteres). "
                         "Gere com: python -m server gen-tokens")
    if s.client_token == s.worker_token:
        raise SystemExit("CLIENT_TOKEN e WORKER_TOKEN precisam ser diferentes.")
    s.db_path.parent.mkdir(parents=True, exist_ok=True)
    return s
