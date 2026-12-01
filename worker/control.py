"""Sinal de cancelamento vindo do server (checado entre etapas e entre blocos da transcrição)."""
from __future__ import annotations

import threading

from .errors import WorkerError

CANCEL = threading.Event()


class JobCancelled(WorkerError):
    pass


def check_cancel() -> None:
    if CANCEL.is_set():
        raise JobCancelled("cancelado pelo usuário")
