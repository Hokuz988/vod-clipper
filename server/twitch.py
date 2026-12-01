"""Monitor de canais via API Helix (polling). Token de app renovado sozinho; credenciais só no .env."""
from __future__ import annotations

import logging
import time
from datetime import timedelta

import httpx

from .db import DB, dumps, iso, now, parse_iso
from .service import Service
from .vodid import parse_twitch_duration

log = logging.getLogger("server.twitch")
HELIX = "https://api.twitch.tv/helix"
TOKEN_URL = "https://id.twitch.tv/oauth2/token"


class TwitchClient:
    def __init__(self, db: DB, client_id: str, client_secret: str, http: httpx.Client | None = None):
        self.db, self.client_id, self.client_secret = db, client_id, client_secret
        self.http = http or httpx.Client(timeout=20)

    # --- token de app (client credentials), guardado no SQLite -------------
    def _token(self, force: bool = False) -> str:
        row = self.db.one("SELECT value FROM kv WHERE key='twitch_app_token'")
        if row and not force:
            import json
            tok = json.loads(row["value"])
            if parse_iso(tok["expires_at"]) > now() + timedelta(minutes=10):
                return tok["access_token"]
        r = self.http.post(TOKEN_URL, data={"client_id": self.client_id, "client_secret": self.client_secret,
                                            "grant_type": "client_credentials"})
        r.raise_for_status()
        d = r.json()
        tok = {"access_token": d["access_token"], "expires_at": iso(now() + timedelta(seconds=int(d["expires_in"])))}
        self.db.execute("INSERT INTO kv(key, value) VALUES ('twitch_app_token', ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps(tok),))
        log.info("token de app da Twitch renovado")
        return tok["access_token"]

    def get(self, path: str, params: dict | list) -> list[dict]:
        for attempt in range(3):
            r = self.http.get(f"{HELIX}{path}", params=params,
                              headers={"Client-Id": self.client_id, "Authorization": f"Bearer {self._token(attempt > 0)}"})
            if r.status_code == 401:
                continue  # token revogado/expirado: renova e tenta de novo
            if r.status_code == 429:
                reset = float(r.headers.get("Ratelimit-Reset", time.time() + 5))
                time.sleep(max(1.0, min(30.0, reset - time.time())))
                continue
            r.raise_for_status()
            return r.json().get("data", [])
        raise RuntimeError(f"Helix {path}: falhou após renovar token")

    def user(self, login: str) -> dict | None:
        data = self.get("/users", {"login": login})
        return data[0] if data else None

    def archives(self, user_id: str, first: int = 10) -> list[dict]:
        return self.get("/videos", {"user_id": user_id, "type": "archive", "first": first})

    def live_stream_ids(self, user_ids: list[str]) -> set[str]:
        if not user_ids:
            return set()
        return {s["id"] for s in self.get("/streams", [("user_id", u) for u in user_ids[:100]])}


def monitor_once(svc: Service, tw: TwitchClient) -> list[str]:
    """Uma rodada: cria jobs para VODs novos dos canais ativos. Retorna os job_ids criados."""
    s = svc.s
    created: list[str] = []
    channels = [c for c in svc.list_channels() if c["active"]]
    for ch in channels:
        if not ch.get("user_id"):
            u = tw.user(ch["login"])
            if not u:
                svc.db.execute("UPDATE channels SET last_error=?, last_checked=? WHERE login=?",
                               ("canal não encontrado", iso(), ch["login"]))
                continue
            svc.db.execute("UPDATE channels SET user_id=?, display_name=?, broadcaster_type=? WHERE login=?",
                           (u["id"], u["display_name"], u.get("broadcaster_type"), ch["login"]))
            ch.update(user_id=u["id"], broadcaster_type=u.get("broadcaster_type"))
    live = tw.live_stream_ids([c["user_id"] for c in channels if c.get("user_id")])

    for ch in channels:
        if not ch.get("user_id"):
            continue
        try:
            videos = tw.archives(ch["user_id"])
        except Exception as e:  # noqa: BLE001
            svc.db.execute("UPDATE channels SET last_error=?, last_checked=? WHERE login=?",
                           (str(e)[:300], iso(), ch["login"]))
            continue
        retention = 60 if ch.get("broadcaster_type") == "partner" else s.vod_retention_days
        # do mais antigo ao mais novo
        for v in sorted(videos, key=lambda v: v["created_at"]):
            if v.get("type") != "archive":
                continue
            if v.get("stream_id") and v["stream_id"] in live:
                continue  # live ainda no ar: espera virar VOD completo
            if svc.db.one("SELECT 1 FROM jobs WHERE vod_id=?", (v["id"],)):
                continue
            created_at = parse_iso(v["created_at"])
            if created_at < parse_iso(ch["added_at"]) - timedelta(days=s.backfill_days):
                continue  # anterior ao cadastro do canal (não puxa o histórico inteiro)
            expires = created_at + timedelta(days=retention)
            if expires <= now():
                continue
            dur = parse_twitch_duration(v.get("duration", ""))
            if dur < s.min_vod_minutes * 60:
                continue
            if svc.jobs_created_today(ch["login"]) >= s.max_jobs_per_day:
                log.info("limite diário atingido para %s", ch["login"])
                break
            job, new = svc.submit_vod(v["url"], origin="monitor", channel_login=ch["login"], title=v.get("title"),
                                      duration_s=dur, vod_created_at=v["created_at"], expires_at=iso(expires),
                                      options={"template": ch.get("template"), "top_n": ch.get("top_n")})
            if new:
                created.append(job["job_id"])
                log.info("VOD novo detectado: %s %s", ch["login"], v["id"])
        svc.db.execute("UPDATE channels SET last_error=NULL, last_checked=? WHERE login=?", (iso(), ch["login"]))
    return created
