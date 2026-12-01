"""Etapa 2: baixa o chat do VOD com o TwitchDownloaderCLI e normaliza para (tempo, texto)."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from ..config import Settings
from ..state import JobState
from ..util import read_json, run, which_or_fail, write_json_atomic


def parse_chat(raw: dict) -> list[tuple[float, str]]:
    """Converte o JSON do TwitchDownloader em [(segundos, mensagem)], ordenado por tempo."""
    out: list[tuple[float, str]] = []
    for c in raw.get("comments", []):
        t = c.get("content_offset_seconds")
        msg = c.get("message") or {}
        body = msg.get("body")
        if body is None:
            body = "".join(f.get("text", "") for f in msg.get("fragments") or [])
        if t is None or not body:
            continue
        out.append((float(t), body.strip()))
    out.sort(key=lambda x: x[0])
    return out


def load_messages(job_dir: Path) -> list[tuple[float, str]]:
    p = job_dir / "chat_messages.json"
    if not p.exists():
        return []
    return [(float(t), m) for t, m in read_json(p)["messages"]]


def run_chat(s: Settings, st: JobState, log: logging.Logger) -> dict:
    out = st.job_dir / "chat_messages.json"
    if st.kind != "twitch":
        write_json_atomic(out, {"available": False, "messages": []})
        log.info("chat: fonte local, sem chat")
        return {"messages": 0, "available": False}

    tdl = which_or_fail(s.twitch_downloader)
    raw_path = st.job_dir / "chat_raw.json"
    tmp_dir = st.job_dir / "tdl_tmp"
    tmp_dir.mkdir(exist_ok=True)
    partial = st.job_dir / "chat_raw.partial.json"
    log.info("chat: baixando...")
    run([tdl, "chatdownload", "--id", st.vod_id, "-o", partial, "--compression", "None",
         "--collision", "Overwrite", "--temp-path", tmp_dir, "--banner", "false",
         "--log-level", "Error"], log)
    os.replace(partial, raw_path)
    msgs = parse_chat(read_json(raw_path))
    write_json_atomic(out, {"available": True, "messages": msgs}, indent=None)
    log.info("chat ok: %d mensagens", len(msgs))
    return {"messages": len(msgs), "available": True}
