"""Executa as etapas em ordem, pulando as já concluídas (retomada após desligar o PC)."""
from __future__ import annotations

import logging
import traceback
from typing import Callable

from .config import Settings
from .control import JobCancelled, check_cancel
from .errors import DiskFull, ToolMissing, VodUnavailable, WorkerError
from .state import STAGES, JobState
from .stages.candidates import run_candidates
from .stages.chat import run_chat
from .stages.cut import run_cut
from .stages.ingest import run_ingest
from .stages.judge import NeedsJudgement, run_judge
from .stages.signals import run_signals
from .stages.transcribe import run_transcribe

StageFn = Callable[[Settings, JobState, logging.Logger], dict]

STAGE_FNS: dict[str, StageFn] = {
    "ingest": run_ingest,
    "chat": run_chat,
    "transcribe": run_transcribe,
    "signals": run_signals,
    "candidates": run_candidates,
    "judge": run_judge,
    "cut": run_cut,
}


def job_logger(st: JobState) -> logging.Logger:
    log = logging.getLogger(f"job.{st.job_id}")
    if not any(isinstance(h, logging.FileHandler) for h in log.handlers):
        fh = logging.FileHandler(st.job_dir / "worker.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        fh.setLevel(logging.DEBUG)
        log.addHandler(fh)
    log.setLevel(logging.DEBUG)
    return log


OnEvent = Callable[[str, str, dict], None]  # (evento, etapa, info)


def run_job(s: Settings, st: JobState, stages: dict[str, StageFn] | None = None,
            on_event: OnEvent | None = None) -> bool:
    """Retorna True se todas as etapas terminaram."""
    fns = stages or STAGE_FNS
    log = job_logger(st)
    emit = on_event or (lambda *_: None)
    if st.status == "FALHOU":
        log.error("job %s falhou de forma permanente: %s (use --redo para tentar de novo)", st.job_id, st.error)
        return False
    for stage in STAGES:
        if st.is_done(stage):
            continue
        log.info("== etapa %s ==", stage)
        st.mark_running(stage)
        emit("start", stage, {})
        try:
            check_cancel()
            info = fns[stage](s, st, log) or {}
        except JobCancelled as e:
            st.stages.setdefault(stage, {})["status"] = "cancelled"
            st.status, st.error = "CANCELADO", str(e)
            st.save()
            log.warning("job cancelado em '%s'", stage)
            return False
        except NeedsJudgement as e:
            st.mark_waiting(stage, str(e))
            log.warning("%s", e)
            return False
        except VodUnavailable as e:
            st.mark_failed(stage, str(e), permanent=True)
            log.error("[%s] %s", stage, e)
            return False
        except (DiskFull, ToolMissing, WorkerError) as e:
            st.mark_failed(stage, str(e))
            log.error("[%s] %s", stage, e)
            return False
        except KeyboardInterrupt:
            st.status, st.error = "PENDENTE", "interrompido"
            st.save()
            log.warning("interrompido em '%s'; rode 'resume %s' para continuar", stage, st.job_id)
            raise
        except Exception as e:  # noqa: BLE001
            st.mark_failed(stage, f"{type(e).__name__}: {e}")
            log.error("[%s] erro: %s", stage, e)
            log.debug(traceback.format_exc())
            return False
        st.mark_done(stage, **info)
        emit("done", stage, info)
    log.info("job %s pronto: clipes em %s", st.job_id, s.outputs_dir / st.job_id)
    return True
