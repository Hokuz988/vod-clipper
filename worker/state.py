"""Estado do job em disco: uma marca por etapa concluída, para retomar após desligar o PC."""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .util import read_json, write_json_atomic

STAGES = ["ingest", "chat", "transcribe", "signals", "candidates", "judge", "cut"]

TWITCH_VOD_RE = re.compile(r"twitch\.tv/(?:[\w-]+/)?videos?/(\d+)", re.I)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_source(source: str) -> tuple[str, str, str | None]:
    """Retorna (job_id, kind, vod_id). O mesmo envio gera o mesmo job_id (idempotência)."""
    s = source.strip()
    m = TWITCH_VOD_RE.search(s)
    if m:
        return f"twitch-{m.group(1)}", "twitch", m.group(1)
    if re.fullmatch(r"\d{6,}", s):
        return f"twitch-{s}", "twitch", s
    p = Path(s)
    if p.is_file():
        h = hashlib.sha1(str(p.resolve()).lower().encode()).hexdigest()[:12]
        return f"local-{h}", "local", None
    raise ValueError(f"Fonte não reconhecida (esperado link de VOD da Twitch ou arquivo local): {source}")


@dataclass
class JobState:
    job_id: str
    source: str
    kind: str
    vod_id: str | None
    created_at: str = field(default_factory=now_iso)
    status: str = "PENDENTE"
    current_stage: str | None = None
    error: str | None = None
    stages: dict[str, dict[str, Any]] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    _job_dir: Path | None = field(default=None, repr=False, compare=False)

    @property
    def job_dir(self) -> Path:
        assert self._job_dir is not None
        return self._job_dir

    # --- persistência -------------------------------------------------------
    def save(self) -> None:
        d = asdict(self)
        d.pop("_job_dir", None)
        write_json_atomic(self.job_dir / "state.json", d)

    @classmethod
    def load(cls, job_dir: Path) -> "JobState":
        d = read_json(job_dir / "state.json")
        st = cls(**d)
        st._job_dir = job_dir
        return st

    @classmethod
    def open_or_create(cls, jobs_dir: Path, source: str) -> tuple["JobState", bool]:
        job_id, kind, vod_id = parse_source(source)
        job_dir = jobs_dir / job_id
        if (job_dir / "state.json").exists():
            return cls.load(job_dir), False
        job_dir.mkdir(parents=True, exist_ok=True)
        st = cls(job_id=job_id, source=source.strip(), kind=kind, vod_id=vod_id)
        st._job_dir = job_dir
        st.save()
        return st, True

    # --- etapas -------------------------------------------------------------
    def is_done(self, stage: str) -> bool:
        return self.stages.get(stage, {}).get("status") == "done"

    def next_stage(self) -> str | None:
        return next((s for s in STAGES if not self.is_done(s)), None)

    def mark_running(self, stage: str) -> None:
        self.status, self.current_stage, self.error = "EXECUTANDO", stage, None
        self.stages.setdefault(stage, {}).update(status="running", started_at=now_iso())
        self.save()

    def mark_done(self, stage: str, **info: Any) -> None:
        entry = self.stages.setdefault(stage, {})
        entry.pop("error", None)
        entry.update(status="done", finished_at=now_iso(), **info)
        self.current_stage = None
        self.status = "PRONTO" if self.next_stage() is None else "PENDENTE"
        self.save()

    def mark_failed(self, stage: str, error: str, permanent: bool = False) -> None:
        self.stages.setdefault(stage, {}).update(status="failed", failed_at=now_iso(), error=error)
        self.status = "FALHOU" if permanent else "ERRO_TEMPORARIO"
        self.error = error
        self.save()

    def mark_waiting(self, stage: str, message: str) -> None:
        self.stages.setdefault(stage, {}).update(status="waiting", waiting_since=now_iso())
        self.status, self.current_stage, self.error = "AGUARDANDO_JULGAMENTO", stage, message
        self.save()

    def reset_from(self, stage: str) -> None:
        """Refaz a partir de uma etapa (ela e as seguintes)."""
        for s in STAGES[STAGES.index(stage):]:
            self.stages.pop(s, None)
        self.status = "PENDENTE"
        self.save()
