"""Etapa 4: sinais por segundo (chat, hype/emotes, pedidos de clip, volume do áudio, cortes de cena)."""
from __future__ import annotations

import logging
import math
import re
import wave
from pathlib import Path

import numpy as np

from ..config import Settings
from ..state import JobState
from ..util import read_json, write_json_atomic
from .chat import load_messages
from .ingest import vod_paths

LAUGH_RE = re.compile(r"^(k{3,}|(ha){2,}h?|(he){2,}|(rs){2,}|(ks){2,}|lo+l|lmao+|(ja){2,})$", re.I)
CLIP_RE = re.compile(r"\b(clip|clipa|clipar|clipem|clipou|clipe|clipped|clip it)\b", re.I)
PUNCT = "!?.,:;\"'()[]"


def classify_message(msg: str, hype_tokens: frozenset[str]) -> tuple[bool, bool]:
    """(é hype/risada/emote, é pedido de clip)."""
    is_clip = bool(CLIP_RE.search(msg))
    is_hype = False
    for tok in msg.split():
        t = tok.strip(PUNCT)
        if t and (t.upper() in hype_tokens or LAUGH_RE.match(t)):
            is_hype = True
            break
    return is_hype, is_clip


def chat_series(messages: list[tuple[float, str]], n: int, hype_tokens: frozenset[str]):
    msgs = np.zeros(n, dtype=np.float32)
    hype = np.zeros(n, dtype=np.float32)
    clip = np.zeros(n, dtype=np.float32)
    for t, m in messages:
        i = int(t)
        if 0 <= i < n:
            msgs[i] += 1
            h, c = classify_message(m, hype_tokens)
            hype[i] += h
            clip[i] += c
    return msgs, hype, clip


def audio_loudness_db(path: Path, n: int) -> np.ndarray:
    """RMS em dBFS por segundo (lido em blocos, pouca memória)."""
    out = np.full(n, -90.0, dtype=np.float32)
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        for i in range(n):
            frames = w.readframes(sr)
            if not frames:
                break
            x = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
            out[i] = 20 * math.log10(rms + 1e-5)
    return out


def scene_cuts(proxy: Path, log: logging.Logger) -> list[float]:
    from scenedetect import ContentDetector, detect

    scenes = detect(str(proxy), ContentDetector(threshold=27.0, min_scene_len=10), show_progress=False)
    return [round(start.get_seconds(), 2) for start, _ in scenes[1:]]


def load_signals(job_dir: Path) -> dict:
    return read_json(job_dir / "signals.json")


def run_signals(s: Settings, st: JobState, log: logging.Logger) -> dict:
    paths = vod_paths(s, st)
    duration = float(st.meta["duration"])
    n = int(math.ceil(duration))
    chat_meta = read_json(st.job_dir / "chat_messages.json")
    messages = load_messages(st.job_dir)
    msgs, hype, clip = chat_series(messages, n, s.hype_tokens)
    log.info("sinais: chat (%d msgs, %d hype, %d 'clip')", int(msgs.sum()), int(hype.sum()), int(clip.sum()))
    audio = audio_loudness_db(paths["audio"], n)
    log.info("sinais: áudio ok")
    if s.scenes and st.meta.get("proxy_path") and paths["proxy"].exists():
        cuts = scene_cuts(paths["proxy"], log)
        log.info("sinais: %d cortes de cena", len(cuts))
    else:
        cuts = []
        log.info("sinais: detecção de cena desligada/sem vídeo")
    write_json_atomic(st.job_dir / "signals.json", {
        "n": n,
        "has_chat": bool(chat_meta.get("available")) and len(messages) > 0,
        "chat_msgs": msgs.astype(int).tolist(),
        "chat_hype": hype.astype(int).tolist(),
        "chat_clip": clip.astype(int).tolist(),
        "audio_db": np.round(audio, 1).tolist(),
        "scene_cuts": cuts,
    }, indent=None)
    return {"scene_cuts": len(cuts), "chat_msgs": int(msgs.sum())}
