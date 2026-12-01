"""Regras de negócio do server (usadas pela API REST e pelas tools MCP)."""
from __future__ import annotations

import logging
import queue
import threading
from datetime import timedelta
from typing import Any

import httpx

from .config import ServerSettings
from .db import DB, dumps, iso, now, parse_iso
from .vodid import LOGIN_RE, job_id_for_url

log = logging.getLogger("server")

FINAL = ("PRONTO", "FALHOU", "CANCELADO")
MAX_ATTEMPTS = 6


class NotFound(Exception):
    pass


class Invalid(Exception):
    pass


# ------------------------------------------------------------------ Discord --
class Notifier:
    """Envia avisos ao Discord numa thread, com deduplicação por chave (tabela notifications)."""

    def __init__(self, db: DB, webhook: str):
        self.db, self.webhook = db, webhook
        self.q: queue.Queue = queue.Queue()
        self.sent: list[str] = []  # usado nos testes
        threading.Thread(target=self._loop, daemon=True).start()

    def send(self, key: str | None, content: str) -> bool:
        if key:
            with self.db.tx() as c:
                if c.execute("SELECT 1 FROM notifications WHERE key=?", (key,)).fetchone():
                    return False
                c.execute("INSERT INTO notifications(key, sent_at) VALUES (?,?)", (key, iso()))
        self.sent.append(content)
        if self.webhook:
            self.q.put(content[:1990])
        else:
            log.info("[discord desligado] %s", content.splitlines()[0])
        return True

    def _loop(self) -> None:
        while True:
            content = self.q.get()
            for attempt in range(4):
                try:
                    r = httpx.post(self.webhook, json={"content": content, "allowed_mentions": {"parse": []}},
                                   timeout=15)
                    if r.status_code == 429:
                        import time
                        time.sleep(float(r.json().get("retry_after", 2)))
                        continue
                    r.raise_for_status()
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("discord falhou (%s), tentativa %d", e, attempt + 1)
                    import time
                    time.sleep(2 ** attempt)


# ------------------------------------------------------------------ serviço --
class Service:
    def __init__(self, db: DB, s: ServerSettings, notifier: Notifier | None = None):
        self.db, self.s = db, s
        self.notifier = notifier or Notifier(db, s.discord_webhook)

    # ---------------------------------------------------------------- jobs --
    def public_job(self, j: dict) -> dict:
        out = {k: j.get(k) for k in ("job_id", "vod_id", "url", "channel_login", "title", "origin", "status",
                                      "current_stage", "error", "attempts", "duration_s", "vod_created_at",
                                      "expires_at", "created_at", "updated_at", "stages")}
        out["logs"] = (j.get("logs") or [])[-15:]
        if j["status"] in ("PENDENTE", "ERRO_TEMPORARIO") and not self.worker_online():
            out["note"] = "worker offline: o job roda quando o PC ligar"
        return out

    def get_job(self, job_id: str) -> dict:
        j = self.db.one("SELECT * FROM jobs WHERE job_id=?", (job_id,))
        if not j:
            raise NotFound(f"job não encontrado: {job_id}")
        return j

    def list_jobs(self, status: str | None = None, limit: int = 50) -> list[dict]:
        limit = max(1, min(limit, 200))
        if status:
            rows = self.db.query("SELECT * FROM jobs WHERE status=? ORDER BY created_at DESC LIMIT ?", (status, limit))
        else:
            rows = self.db.query("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
        return [self.public_job(r) for r in rows]

    def submit_vod(self, url: str, origin: str = "manual", channel_login: str | None = None,
                   title: str | None = None, duration_s: float | None = None, vod_created_at: str | None = None,
                   expires_at: str | None = None, options: dict | None = None) -> tuple[dict, bool]:
        try:
            job_id, vod_id = job_id_for_url(url)
        except ValueError as e:
            raise Invalid(str(e)) from e
        with self.db.tx() as c:
            if c.execute("SELECT 1 FROM jobs WHERE job_id=?", (job_id,)).fetchone():
                created = False
            else:
                t = iso()
                if not expires_at and vod_created_at:
                    exp = parse_iso(vod_created_at) + timedelta(days=self.s.vod_retention_days)
                    expires_at = iso(exp)
                c.execute(
                    "INSERT INTO jobs(job_id, vod_id, url, channel_login, title, origin, duration_s, vod_created_at,"
                    " expires_at, options, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (job_id, vod_id, f"https://www.twitch.tv/videos/{vod_id}", channel_login, title, origin,
                     duration_s, vod_created_at, expires_at, dumps(options or {}), t, t))
                created = True
        return self.public_job(self.get_job(job_id)), created

    def resume_job(self, job_id: str, redo: str | None = None) -> dict:
        j = self.get_job(job_id)
        if j["status"] == "EXECUTANDO":
            return self.public_job(j)
        opts = j.get("options") or {}
        if redo:
            opts["redo"] = redo
        self.db.execute("UPDATE jobs SET status='PENDENTE', attempts=0, retry_after=NULL, cancel_requested=0,"
                        " error=NULL, options=?, updated_at=? WHERE job_id=?", (dumps(opts), iso(), job_id))
        return self.public_job(self.get_job(job_id))

    def cancel_job(self, job_id: str) -> dict:
        j = self.get_job(job_id)
        if j["status"] in FINAL:
            return self.public_job(j)
        if j["status"] == "EXECUTANDO":
            self.db.execute("UPDATE jobs SET cancel_requested=1, updated_at=? WHERE job_id=?", (iso(), job_id))
        else:
            self.db.execute("UPDATE jobs SET status='CANCELADO', cancel_requested=1, updated_at=? WHERE job_id=?",
                            (iso(), job_id))
        return self.public_job(self.get_job(job_id))

    # -------------------------------------------------------- worker side --
    def heartbeat(self, worker_id: str, info: dict) -> dict:
        self.db.execute("INSERT INTO workers(worker_id, last_seen, info) VALUES (?,?,?) "
                        "ON CONFLICT(worker_id) DO UPDATE SET last_seen=excluded.last_seen, info=excluded.info",
                        (worker_id, iso(), dumps(info)))
        if info.get("disk_paused"):
            self.notifier.send(f"disk-{now().date()}",
                               f"⚠️ vod-clipper pausado: disco quase cheio ({info.get('free_gb', '?')} GB livres).")
        job = info.get("job_id")
        if job:
            self.db.execute("UPDATE jobs SET lease_until=? WHERE job_id=? AND claimed_by=?",
                            (iso(now() + timedelta(seconds=self.s.job_lease_s)), job, worker_id))
            row = self.db.one("SELECT cancel_requested FROM jobs WHERE job_id=?", (job,))
            return {"cancel": bool(row and row["cancel_requested"])}
        return {"cancel": False}

    def worker_status(self) -> list[dict]:
        out = []
        for w in self.db.query("SELECT * FROM workers ORDER BY last_seen DESC"):
            age = (now() - parse_iso(w["last_seen"])).total_seconds()
            out.append({"worker_id": w["worker_id"], "online": age <= self.s.worker_offline_s,
                        "last_seen": w["last_seen"], "seconds_ago": int(age), "info": w["info"]})
        return out

    def worker_online(self) -> bool:
        return any(w["online"] for w in self.worker_status())

    def claim_job(self, worker_id: str) -> dict | None:
        t = iso()
        with self.db.tx() as c:
            row = c.execute(
                "SELECT job_id FROM jobs WHERE cancel_requested=0 AND ("
                " status='PENDENTE'"
                " OR (status='ERRO_TEMPORARIO' AND attempts < ? AND (retry_after IS NULL OR retry_after <= ?))"
                " OR (status='EXECUTANDO' AND lease_until < ?))"
                " ORDER BY COALESCE(vod_created_at, created_at) ASC LIMIT 1", (MAX_ATTEMPTS, t, t)).fetchone()
            if not row:
                return None
            c.execute("UPDATE jobs SET status='EXECUTANDO', claimed_by=?, lease_until=?, attempts=attempts+1,"
                      " updated_at=? WHERE job_id=?",
                      (worker_id, iso(now() + timedelta(seconds=self.s.job_lease_s)), t, row["job_id"]))
        j = self.get_job(row["job_id"])
        jd = self.db.one("SELECT doc, source FROM judgements WHERE job_id=?", (j["job_id"],))
        opts = dict(j.get("options") or {})
        redo = opts.pop("redo", None)
        if redo is not None:  # entregue uma vez só
            self.db.execute("UPDATE jobs SET options=? WHERE job_id=?", (dumps(opts), j["job_id"]))
        return {"job_id": j["job_id"], "url": j["url"], "vod_id": j["vod_id"],
                "options": {**opts, "redo": redo},
                "judgement": jd["doc"] if jd else None, "judgement_source": jd["source"] if jd else None}

    def report_progress(self, job_id: str, worker_id: str, body: dict) -> dict:
        j = self.get_job(job_id)
        status = body.get("status") or j["status"]
        allowed = {"EXECUTANDO", "PENDENTE", "ERRO_TEMPORARIO", "FALHOU", "AGUARDANDO_JULGAMENTO", "PRONTO",
                   "CANCELADO"}
        if status not in allowed:
            raise Invalid(f"status inválido: {status}")
        logs = (j.get("logs") or []) + [str(x)[:300] for x in (body.get("logs") or [])][:50]
        meta = body.get("meta") or {}
        retry_after = None
        if status == "ERRO_TEMPORARIO":
            retry_after = iso(now() + timedelta(seconds=min(3600, 60 * 2 ** j["attempts"])))
        self.db.execute(
            "UPDATE jobs SET status=?, current_stage=?, error=?, stages=?, logs=?, retry_after=?,"
            " title=COALESCE(?, title), channel_login=COALESCE(?, channel_login), duration_s=COALESCE(?, duration_s),"
            " lease_until=?, claimed_by=?, updated_at=? WHERE job_id=?",
            (status, body.get("stage"), body.get("error"), dumps(body.get("stages") or j.get("stages") or {}),
             dumps(logs[-100:]), retry_after, meta.get("title"), (meta.get("channel") or "").lower() or None,
             meta.get("duration"), iso(now() + timedelta(seconds=self.s.job_lease_s)), worker_id, iso(), job_id))
        if status != j["status"]:
            self._on_transition(self.get_job(job_id), status)
        row = self.db.one("SELECT cancel_requested FROM jobs WHERE job_id=?", (job_id,))
        return {"cancel": bool(row and row["cancel_requested"])}

    def _on_transition(self, j: dict, status: str) -> None:
        name = j.get("title") or j["job_id"]
        if status == "PRONTO":
            clips = self.db.one("SELECT doc FROM clips WHERE job_id=?", (j["job_id"],))
            lines = [f"✅ **Clipes prontos**: {name} ({j['job_id']})"]
            for c in ((clips or {}).get("doc") or {}).get("clips", [])[:10]:
                lines.append(f"• [{c.get('score')}] {c.get('title')} — {c.get('start_hms')} {c.get('twitch_link') or ''}")
            self.notifier.send(f"done-{j['job_id']}", "\n".join(lines))
        elif status == "AGUARDANDO_JULGAMENTO":
            self.notifier.send(f"judge-{j['job_id']}-{j['attempts']}",
                               f"🧑‍⚖️ **Precisa de julgamento**: {name} ({j['job_id']}). "
                               "Use `list_candidates`/`submit_judgement` ou o modo manual no PC.")
        elif status == "FALHOU":
            self.notifier.send(f"fail-{j['job_id']}", f"❌ **Job falhou**: {name} ({j['job_id']}): {j.get('error')}")

    def put_candidates(self, job_id: str, doc: dict) -> None:
        self.get_job(job_id)
        if not isinstance(doc.get("candidates"), list):
            raise Invalid("doc precisa de 'candidates'")
        self.db.execute("INSERT INTO candidates(job_id, doc, updated_at) VALUES (?,?,?) ON CONFLICT(job_id) "
                        "DO UPDATE SET doc=excluded.doc, updated_at=excluded.updated_at", (job_id, dumps(doc), iso()))

    def put_clips(self, job_id: str, doc: dict) -> None:
        self.get_job(job_id)
        if not isinstance(doc.get("clips"), list):
            raise Invalid("doc precisa de 'clips'")
        self.db.execute("INSERT INTO clips(job_id, doc, updated_at) VALUES (?,?,?) ON CONFLICT(job_id) "
                        "DO UPDATE SET doc=excluded.doc, updated_at=excluded.updated_at", (job_id, dumps(doc), iso()))

    def mark_judgement_delivered(self, job_id: str) -> None:
        self.db.execute("UPDATE judgements SET delivered=1 WHERE job_id=?", (job_id,))

    # ------------------------------------------------------- client side --
    def list_candidates(self, job_id: str) -> dict:
        self.get_job(job_id)
        row = self.db.one("SELECT doc FROM candidates WHERE job_id=?", (job_id,))
        if not row:
            raise NotFound("candidatos ainda não gerados para este job")
        return row["doc"]

    def submit_judgement(self, job_id: str, doc: dict, source: str = "chat") -> dict:
        j = self.get_job(job_id)
        clips = doc.get("clips")
        if not isinstance(clips, list) or not clips:
            raise Invalid('o julgamento precisa de "clips": [ {id, score, title, reason, start, end, hashtags} ]')
        for i, c in enumerate(clips):
            if not isinstance(c, dict) or not {"id", "score", "start", "end", "title"} <= c.keys():
                raise Invalid(f"clips[{i}] precisa de id, score, start, end, title")
        self.db.execute("INSERT INTO judgements(job_id, doc, source, created_at) VALUES (?,?,?,?) "
                        "ON CONFLICT(job_id) DO UPDATE SET doc=excluded.doc, source=excluded.source, "
                        "created_at=excluded.created_at, delivered=0", (job_id, dumps(doc), source, iso()))
        if j["status"] in ("AGUARDANDO_JULGAMENTO", "ERRO_TEMPORARIO", "FALHOU"):
            self.resume_job(job_id)
        return self.public_job(self.get_job(job_id))

    def list_clips(self, job_id: str | None = None) -> list[dict]:
        if job_id:
            self.get_job(job_id)
            rows = self.db.query("SELECT job_id, doc FROM clips WHERE job_id=?", (job_id,))
        else:
            rows = self.db.query("SELECT job_id, doc FROM clips ORDER BY updated_at DESC LIMIT 20")
        return [{"job_id": r["job_id"], **r["doc"]} for r in rows]

    def render_clip(self, job_id: str, clip_id: str, template: str | None = None) -> dict:
        clips = self.list_clips(job_id)
        if not clips or not any(c.get("id") == clip_id for c in clips[0].get("clips", [])):
            raise NotFound(f"clipe {clip_id} não encontrado no job {job_id}")
        self.db.execute("INSERT INTO render_requests(job_id, clip_id, template, created_at) VALUES (?,?,?,?)",
                        (job_id, clip_id, template, iso()))
        return {"queued": True, "job_id": job_id, "clip_id": clip_id, "template": template,
                "note": "o render por template chega na Fase 3"}

    # ----------------------------------------------------------- canais --
    def add_channel(self, login: str, template: str | None = None, top_n: int = 10,
                    authorized_note: str | None = None, resolver=None) -> dict:
        login = login.strip().lower().lstrip("@")
        if not LOGIN_RE.match(login):
            raise Invalid("login da Twitch inválido")
        top_n = max(1, min(int(top_n), 40))
        user = resolver(login) if resolver else None
        if resolver and not user:
            raise NotFound(f"canal '{login}' não existe na Twitch")
        self.db.execute(
            "INSERT INTO channels(login, user_id, display_name, broadcaster_type, template, top_n, active,"
            " authorized_note, added_at) VALUES (?,?,?,?,?,?,1,?,?) ON CONFLICT(login) DO UPDATE SET"
            " template=COALESCE(excluded.template, channels.template), top_n=excluded.top_n, active=1,"
            " user_id=COALESCE(excluded.user_id, channels.user_id),"
            " display_name=COALESCE(excluded.display_name, channels.display_name),"
            " broadcaster_type=COALESCE(excluded.broadcaster_type, channels.broadcaster_type),"
            " authorized_note=COALESCE(excluded.authorized_note, channels.authorized_note)",
            (login, (user or {}).get("id"), (user or {}).get("display_name"), (user or {}).get("broadcaster_type"),
             template, top_n, authorized_note, iso()))
        return self.db.one("SELECT * FROM channels WHERE login=?", (login,))

    def remove_channel(self, login: str) -> bool:
        return self.db.execute("DELETE FROM channels WHERE login=?", (login.strip().lower(),)) > 0

    def pause_channel(self, login: str, paused: bool = True) -> dict:
        n = self.db.execute("UPDATE channels SET active=? WHERE login=?", (0 if paused else 1, login.strip().lower()))
        if not n:
            raise NotFound(f"canal não cadastrado: {login}")
        return self.db.one("SELECT * FROM channels WHERE login=?", (login.strip().lower(),))

    def list_channels(self) -> list[dict]:
        return self.db.query("SELECT * FROM channels ORDER BY login")

    # ------------------------------------------------------- expiração --
    def check_expiring(self) -> int:
        limit = iso(now() + timedelta(days=self.s.expiry_warn_days))
        rows = self.db.query("SELECT * FROM jobs WHERE expires_at IS NOT NULL AND expires_at <= ? AND status IN "
                             "('PENDENTE','ERRO_TEMPORARIO','AGUARDANDO_JULGAMENTO')", (limit,))
        n = 0
        for j in rows:
            if self.notifier.send(f"expiring-{j['job_id']}",
                                  f"⏳ **VOD perto de expirar** ({j['expires_at'][:10]}): {j.get('title') or j['url']} "
                                  f"— status {j['status']}. Ligue o PC para processar."):
                n += 1
        return n

    def jobs_created_today(self, channel_login: str) -> int:
        day = iso(now().replace(hour=0, minute=0, second=0, microsecond=0))
        r = self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE origin='monitor' AND channel_login=? AND created_at>=?",
                        (channel_login, day))
        return int(r["n"]) if r else 0

    def info(self) -> dict[str, Any]:
        counts = {r["status"]: r["n"] for r in self.db.query("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")}
        return {"jobs": counts, "workers": self.worker_status(), "channels": len(self.list_channels()),
                "twitch_monitor": bool(self.s.twitch_client_id and self.s.twitch_client_secret),
                "discord": bool(self.s.discord_webhook)}
