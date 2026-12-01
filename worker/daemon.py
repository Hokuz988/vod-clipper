"""Modo serviço: pergunta ao server se há job, executa e reporta. Retoma sozinho após o PC desligar."""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .client import ServerClient, ServerUnavailable
from .config import Settings, load_settings
from .control import CANCEL
from .state import STAGES, JobState
from .util import free_gb, read_json, write_json_atomic

log = logging.getLogger("job.daemon")  # prefixo job. => aparece no console

STATUS_MAP = {"PRONTO": "PRONTO", "AGUARDANDO_JULGAMENTO": "AGUARDANDO_JULGAMENTO", "FALHOU": "FALHOU",
              "ERRO_TEMPORARIO": "ERRO_TEMPORARIO", "CANCELADO": "CANCELADO", "PENDENTE": "ERRO_TEMPORARIO"}


class LogBuffer(logging.Handler):
    """Junta as mensagens INFO+ do job para mandar resumidas ao server."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []
        self._buf_lock = threading.Lock()  # não usar 'lock': é do logging.Handler

    def emit(self, record: logging.LogRecord) -> None:
        with self._buf_lock:
            self.lines.append(f"{time.strftime('%H:%M:%S')} {record.getMessage()}"[:300])
            self.lines = self.lines[-40:]

    def drain(self) -> list[str]:
        with self._buf_lock:
            out, self.lines = self.lines, []
            return out


class Daemon:
    def __init__(self, s: Settings, client: ServerClient, poll_s: float = 20, max_backoff: float = 300):
        self.s, self.c = s, client
        self.poll_s, self.max_backoff = poll_s, max_backoff
        self.current: str | None = None
        self.stage: str | None = None
        self.buf = LogBuffer()
        self._stop = threading.Event()
        self._last_cleanup = 0.0

    # ------------------------------------------------------------ helpers --
    def info(self) -> dict:
        free = free_gb(self.s.data_dir)
        return {"job_id": self.current, "stage": self.stage, "free_gb": round(free, 1),
                "disk_paused": free < self.s.min_free_gb, "pid": os.getpid()}

    def _safe(self, fn, *a, retries: int = 3):
        for i in range(retries):
            try:
                return fn(*a)
            except ServerUnavailable as e:
                log.warning("server indisponível (%s); tentando de novo", e)
                time.sleep(min(5 * 2 ** i, 60))
        return None

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(30):
            try:
                r = self.c.heartbeat(self.info())
                if self.current:
                    lines = self.buf.drain()
                    if lines:
                        r = self.c.progress(self.current, {"status": "EXECUTANDO", "stage": self.stage, "logs": lines})
                if r and r.get("cancel"):
                    if not CANCEL.is_set():
                        log.warning("cancelamento pedido pelo server")
                    CANCEL.set()
            except Exception as e:  # noqa: BLE001
                log.debug("heartbeat falhou: %s", e)

    # ------------------------------------------------------------ limpeza --
    def cleanup(self) -> list[str]:
        """Apaga a versão de análise (pesada) de jobs PRONTOS há mais de CLEANUP_DAYS dias."""
        removed = []
        limit = datetime.now(timezone.utc) - timedelta(days=self.s.cleanup_days)
        if not self.s.jobs_dir.exists():
            return removed
        for d in self.s.jobs_dir.iterdir():
            try:
                st = JobState.load(d)
            except Exception:  # noqa: BLE001
                continue
            fin = st.stages.get("cut", {}).get("finished_at")
            vod_dir = self.s.vods_dir / st.job_id
            if st.status == "PRONTO" and fin and datetime.fromisoformat(fin) < limit and vod_dir.exists():
                shutil.rmtree(vod_dir, ignore_errors=True)
                removed.append(st.job_id)
                log.info("limpeza: apaguei os arquivos de análise de %s", st.job_id)
        return removed

    # --------------------------------------------------------- execução --
    def process(self, job: dict) -> str:
        from .pipeline import run_job

        st, _ = JobState.open_or_create(self.s.jobs_dir, job["url"])
        self.current, self.stage = st.job_id, st.current_stage
        CANCEL.clear()
        opts = job.get("options") or {}
        if opts.get("redo") in STAGES:
            st.reset_from(opts["redo"])
            if STAGES.index(opts["redo"]) <= STAGES.index("judge"):
                from .stages.judge import clear_auto_judgement
                clear_auto_judgement(st.job_dir)
        elif st.status in ("FALHOU", "CANCELADO", "PRONTO"):
            # o server pediu de novo: reabre a etapa que parou (ou nada, se já estava pronto)
            nxt = st.next_stage()
            if nxt:
                st.reset_from(nxt)
        jd = job.get("judgement")
        jpath = st.job_dir / "judgement.json"
        if jd:
            new = {**jd, "source": job.get("judgement_source") or "chat"}
            old = read_json(jpath) if jpath.exists() else None
            if old is None or old.get("clips") != new.get("clips"):
                write_json_atomic(jpath, new)
                if st.is_done("judge"):
                    st.reset_from("judge")
        s = self.s
        if opts.get("top_n"):
            s = dataclasses.replace(s, clips_max=int(opts["top_n"]))

        jlog = logging.getLogger(f"job.{st.job_id}")
        jlog.addHandler(self.buf)

        def on_event(event: str, stage: str, info: dict) -> None:
            self.stage = stage
            body = {"status": "EXECUTANDO", "stage": stage, "logs": self.buf.drain(), "stages": st.stages,
                    "meta": {"title": st.meta.get("title"), "channel": st.meta.get("channel"),
                             "duration": st.meta.get("duration")}}
            r = self._safe(self.c.progress, st.job_id, body)
            if r and r.get("cancel"):
                CANCEL.set()
            if event == "done" and stage == "candidates":
                self._safe(self.c.put_candidates, st.job_id, read_json(st.job_dir / "candidates.json"))
            if event == "done" and stage == "cut":
                self._safe(self.c.put_clips, st.job_id, read_json(s.outputs_dir / st.job_id / "metadata.json"))

        try:
            run_job(s, st, on_event=on_event)
        finally:
            jlog.removeHandler(self.buf)
        final = STATUS_MAP.get(st.status, "ERRO_TEMPORARIO")
        if final == "AGUARDANDO_JULGAMENTO" and (st.job_dir / "candidates.json").exists():
            self._safe(self.c.put_candidates, st.job_id, read_json(st.job_dir / "candidates.json"))
        self._safe(self.c.progress, st.job_id, {
            "status": final, "stage": st.current_stage, "error": st.error, "stages": st.stages,
            "logs": self.buf.drain(), "meta": {"title": st.meta.get("title"), "channel": st.meta.get("channel"),
                                               "duration": st.meta.get("duration")}}, retries=10)
        log.info("job %s terminou com status %s", st.job_id, final)
        self.current = self.stage = None
        CANCEL.clear()
        return final

    def run_forever(self, once: bool = False) -> None:
        log.info("worker '%s' conectando em %s", self.c.worker_id, self.c.base)
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()
        backoff = 5.0
        online = None
        while not self._stop.is_set():
            try:
                info = self.info()
                self.c.heartbeat(info)
                if online is not True:
                    log.info("server online")
                online, backoff = True, 5.0
                if time.time() - self._last_cleanup > 3600:
                    self._last_cleanup = time.time()
                    self.cleanup()
                if info["disk_paused"]:
                    log.warning("disco quase cheio (%.1f GB livres); pausado", info["free_gb"])
                    self._stop.wait(300)
                    continue
                job = self.c.claim()
                if job:
                    log.info("job recebido: %s", job["job_id"])
                    self.process(job)
                    if once:
                        return
                    continue
                if once:
                    return
                self._stop.wait(self.poll_s)
            except ServerUnavailable as e:
                if online is not False:
                    log.warning("%s; tentando de novo com backoff", e)
                online = False
                self._stop.wait(backoff)
                backoff = min(backoff * 2, self.max_backoff)
            except PermissionError as e:
                log.error("%s", e)
                self._stop.wait(300)

    def stop(self) -> None:
        self._stop.set()


def make_daemon(env_file: Path | None = None) -> Daemon:
    s = load_settings(env_file)
    token = os.environ.get("WORKER_TOKEN", "")
    if not token:
        raise SystemExit("WORKER_TOKEN não configurado no .env")
    return Daemon(s, ServerClient(s.server_url, token, os.environ.get("WORKER_ID", "worker")))


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
