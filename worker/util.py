from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .errors import DiskFull, ToolMissing


def write_json_atomic(path: Path, obj: Any, indent: int | None = 1) -> None:
    """Grava JSON sem deixar arquivo pela metade se o PC desligar."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def free_gb(path: Path) -> float:
    path.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(path).free / 1024**3


def ensure_free_space(path: Path, need_gb: float, min_free_gb: float) -> None:
    free = free_gb(path)
    if free - need_gb < min_free_gb:
        raise DiskFull(
            f"Disco quase cheio em {path.anchor}: {free:.1f} GB livres, preciso de ~{need_gb:.1f} GB "
            f"e manter {min_free_gb:.0f} GB livres (MIN_FREE_GB)."
        )


def which_or_fail(tool: str | Path) -> str:
    tool = str(tool)
    p = shutil.which(tool) or (tool if Path(tool).exists() else None)
    if not p:
        raise ToolMissing(f"Ferramenta não encontrada: {tool}")
    return p


def run(cmd: list, log: logging.Logger, cwd: Path | None = None) -> subprocess.CompletedProcess:
    log.debug("exec: %s", " ".join(map(str, cmd)))
    cp = subprocess.run(
        [str(c) for c in cmd], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if cp.returncode != 0:
        tail = "\n".join((cp.stderr or cp.stdout or "").strip().splitlines()[-15:])
        raise RuntimeError(f"Comando falhou ({cp.returncode}): {Path(str(cmd[0])).name}\n{tail}")
    return cp


def run_ffmpeg_progress(cmd: list, duration: float, log: logging.Logger, label: str) -> None:
    """Roda ffmpeg com -progress e loga a porcentagem a cada ~10%."""
    full = [cmd[0], "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", *cmd[1:]]
    log.debug("exec: %s", " ".join(map(str, full)))
    proc = subprocess.Popen(
        [str(c) for c in full], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace",
    )
    last = -10
    assert proc.stdout is not None
    for line in proc.stdout:
        if line.startswith("out_time_us=") and duration > 0:
            try:
                pct = int(int(line.split("=")[1]) / 1e6 / duration * 100)
            except ValueError:
                continue
            if pct >= last + 10:
                last = pct
                log.info("%s: %d%%", label, min(pct, 100))
    err = proc.stderr.read() if proc.stderr else ""
    if proc.wait() != 0:
        tail = "\n".join(err.strip().splitlines()[-15:])
        raise RuntimeError(f"ffmpeg falhou em '{label}':\n{tail}")


def setup_cuda_dlls() -> None:
    """No Windows, expõe as DLLs CUDA dos pacotes pip nvidia-* para o ctranslate2."""
    if os.name != "nt":
        return
    try:
        import nvidia  # type: ignore
    except ImportError:
        return
    for base in nvidia.__path__:
        for bin_dir in Path(base).glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
