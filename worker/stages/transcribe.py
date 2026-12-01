"""Etapa 3: transcrição com faster-whisper (timestamps por palavra), salva em blocos para retomar."""
from __future__ import annotations

import logging
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from ..config import Settings
from ..state import JobState
from ..util import read_json, setup_cuda_dlls, write_json_atomic
from .ingest import vod_paths

SR = 16000
# transcribe_fn(audio_float32, offset_s) -> list[segment dict] com tempos ABSOLUTOS
TranscribeFn = Callable[[np.ndarray, float], list[dict]]


def read_wav_range(path: Path, start_s: float, end_s: float) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2
        a = int(start_s * SR)
        b = min(int(end_s * SR), w.getnframes())
        w.setpos(a)
        data = w.readframes(max(0, b - a))
    return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def transcribe_chunks(
    audio_path: Path, parts_dir: Path, duration: float, chunk_s: float,
    fn: TranscribeFn, log: logging.Logger,
) -> list[dict]:
    """Transcreve em blocos. Cada bloco vira parts/NNNN.json; ao retomar, pula os prontos.

    O último segmento de cada bloco (que pode ter sido cortado no meio) é descartado
    e o próximo bloco começa no início dele, para não partir frases.
    """
    parts_dir.mkdir(parents=True, exist_ok=True)
    start, idx = 0.0, 0
    # retoma dos blocos já salvos
    while (p := parts_dir / f"{idx:04d}.json").exists():
        start = float(read_json(p)["next"])
        idx += 1
    if idx:
        log.info("transcrição: retomando do bloco %d (%.0f min)", idx, start / 60)

    t0, resumed_at = time.time(), start
    from ..control import check_cancel

    while start < duration - 0.5:
        check_cancel()
        end = min(start + chunk_s, duration)
        audio = read_wav_range(audio_path, start, end)
        segs = fn(audio, start)
        nxt = end
        if end < duration and len(segs) > 1:
            last = segs.pop()
            nxt = last["start"]
        if nxt <= start + 1.0:  # garante progresso
            nxt = end
        write_json_atomic(parts_dir / f"{idx:04d}.json", {"start": start, "next": nxt, "segments": segs}, indent=None)
        speed = (nxt - resumed_at) / max(time.time() - t0, 1e-6)
        log.info("transcrição: %.0f%% (%.0f/%.0f min, %.1fx tempo real)",
                 nxt / duration * 100, nxt / 60, duration / 60, speed)
        start, idx = nxt, idx + 1

    segments: list[dict] = []
    i = 0
    while (p := parts_dir / f"{i:04d}.json").exists():
        segments.extend(read_json(p)["segments"])
        i += 1
    return segments


def _load_model(s: Settings, log: logging.Logger):
    setup_cuda_dlls()
    from faster_whisper import WhisperModel

    tries = []
    if s.whisper_device in ("auto", "cuda"):
        tries.append(("cuda", s.whisper_compute))
    if s.whisper_device in ("auto", "cpu"):
        tries.append(("cpu", "int8"))
    last: Exception | None = None
    for device, compute in tries:
        try:
            log.info("carregando Whisper %s em %s/%s (1ª vez baixa o modelo)...", s.whisper_model, device, compute)
            return WhisperModel(s.whisper_model, device=device, compute_type=compute,
                                download_root=str(s.models_dir / "whisper")), device
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("Whisper em %s falhou: %s", device, e)
    raise RuntimeError(f"Não consegui carregar o Whisper: {last}")


_ALUCINACOES = ("amara.org", "legendas pela comunidade", "obrigado por assistir", "inscreva-se no canal",
                "legenda adriana", "transcrição e legendas")


def _alucinacao(sg) -> bool:
    """Frase inventada pelo Whisper sem VAD (silêncio/música vira 'Legendas pela comunidade Amara.org')."""
    t = sg.text.lower()
    return (any(x in t for x in _ALUCINACOES) or getattr(sg, "no_speech_prob", 0) > 0.6
            or getattr(sg, "avg_logprob", 0) < -1.0 or getattr(sg, "compression_ratio", 0) > 2.4)


def speech_holes(audio: np.ndarray, segs: list[dict], offset: float,
                 min_hole: float = 1.5) -> list[tuple[float, float]]:
    """Intervalos (s, relativos ao áudio) em que o VAD ouve voz mas a transcrição não tem palavra nenhuma."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
    except ImportError:  # pragma: no cover
        return []
    import bisect

    spans = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300, speech_pad_ms=100))
    words = sorted((float(w[0]) - offset, float(w[1]) - offset) for sg in segs for w in sg.get("words") or [])
    starts = [w[0] for w in words]
    holes: list[tuple[float, float]] = []
    for sp in spans:
        a, b = sp["start"] / SR, sp["end"] / SR
        cur = a
        i = max(0, bisect.bisect_left(starts, a - 5.0))
        while i < len(words) and words[i][0] <= b:
            ws, we = words[i]
            if we >= a:
                if ws - cur >= min_hole:
                    holes.append((cur, ws))
                cur = max(cur, we)
            i += 1
        if b - cur >= min_hole:
            holes.append((cur, b))
    return holes


def make_whisper_fn(s: Settings, log: logging.Logger) -> TranscribeFn:
    model, device = _load_model(s, log)
    state = {"model": model, "device": device}
    from ..config import REPO_ROOT

    vocab_file = REPO_ROOT / "templates" / "vocabulario.txt"
    hotwords = None
    if vocab_file.exists():
        terms = [ln.strip() for ln in vocab_file.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.startswith("#")]
        hotwords = ", ".join(terms) or None

    def run(x: np.ndarray, off: float, vad: bool) -> list[dict]:
        segs, _ = state["model"].transcribe(
            x, language=s.whisper_language, beam_size=s.whisper_beam_size,
            word_timestamps=True, vad_filter=vad,
            vad_parameters={"min_silence_duration_ms": 500} if vad else None,
            condition_on_previous_text=False,  # evita loops de alucinação em lives longas
            hotwords=hotwords,                  # vocabulário do canal (templates/vocabulario.txt)
        )
        out = []
        for sg in segs:
            if not vad and _alucinacao(sg):
                continue
            words = [[round(w.start + off, 2), round(w.end + off, 2), w.word, round(w.probability, 3)]
                     for w in (sg.words or [])]
            out.append({"start": round(sg.start + off, 2), "end": round(sg.end + off, 2),
                        "text": sg.text.strip(), "words": words})
        return out

    def fn(audio: np.ndarray, offset: float) -> list[dict]:
        def go() -> list[dict]:
            out = run(audio, offset, vad=True)
            # repescagem: voz (VAD) sem nenhuma palavra transcrita. O medium perdeu 42 s de 140 s de fala no quiz do
            # sonserina (06:24-06:27, inclusive a pergunta do trasgo) e o roteiro saiu sem contexto.
            holes = speech_holes(audio, out, offset)
            extra = []
            existentes = [(w[0], w[1]) for sg in out for w in sg["words"]]

            def ja_tem(w) -> bool:  # palavra repescada que cai em cima de uma já transcrita (duplicava "eu eu sou sou")
                return any(min(w[1], b2) - max(w[0], a2) > 0.5 * max(w[1] - w[0], 0.05) for a2, b2 in existentes)

            for a, b in holes:
                x0 = max(0.0, a - 0.5)
                for sg in run(audio[int(x0 * SR):int((b + 0.5) * SR)], offset + x0, vad=False):
                    ws = [w for w in sg["words"] if a - 0.3 <= w[0] - offset <= b + 0.3 and not ja_tem(w)]
                    if ws:
                        extra.append({**sg, "start": ws[0][0], "end": ws[-1][1], "words": ws,
                                      "text": "".join(w[2] for w in ws).strip(), "repescado": True})
            if holes:
                log.info("transcrição: %d buraco(s) de fala sem palavra (%.0f s); repescadas %d frase(s)",
                         len(holes), sum(b - a for a, b in holes), len(extra))
            return sorted(out + extra, key=lambda sg: sg["start"])

        try:
            return go()
        except RuntimeError as e:
            if state["device"] == "cuda" and ("CUDA" in str(e) or "out of memory" in str(e).lower()):
                log.warning("erro na GPU (%s); continuando na CPU", e)
                from faster_whisper import WhisperModel
                state["model"] = WhisperModel(s.whisper_model, device="cpu", compute_type="int8",
                                              download_root=str(s.models_dir / "whisper"))
                state["device"] = "cpu"
                return go()
            raise

    return fn


def retranscribe_range(s: Settings, job_id: str, ini: float, fim: float, log: logging.Logger) -> dict:
    """Refaz a transcrição de [ini, fim] do VOD com o modelo atual (+ repescagem) e troca esse pedaço no
    transcript.json do job. Backup em transcript.<data>.bak.json. Uso no lab: antes de montar o roteiro de um
    momento, retranscrever a região (com ~3 min de folga antes, para o contexto)."""
    import shutil
    from datetime import datetime

    st = JobState.load(s.jobs_dir / job_id)
    path = st.job_dir / "transcript.json"
    data = read_json(path)
    bak = st.job_dir / f"transcript.{datetime.now():%Y%m%d_%H%M%S}.bak.json"
    shutil.copy2(path, bak)
    fn = make_whisper_fn(s, log)
    novos: list[dict] = []
    a = ini
    while a < fim - 0.5:  # blocos de até 5 min, como o pipeline
        b = min(fim, a + 300.0)
        novos += fn(read_wav_range(vod_paths(s, st)["audio"], a, b), a)
        a = b
    antigos = data["segments"]
    fora = [sg for sg in antigos if sg["end"] <= ini or sg["start"] >= fim]
    sai = len(antigos) - len(fora)
    data["segments"] = sorted(fora + novos, key=lambda sg: sg["start"])
    data.setdefault("retranscrito", []).append({"de": ini, "ate": fim, "modelo": s.whisper_model,
                                                "em": datetime.now().isoformat(timespec="seconds")})
    write_json_atomic(path, data, indent=None)
    palavras = lambda segs: sum(len(x.get("words") or []) for x in segs)  # noqa: E731
    rel = {"backup": str(bak), "segmentos_antes": sai, "segmentos_depois": len(novos),
           "palavras_antes": palavras([sg for sg in antigos if not (sg["end"] <= ini or sg["start"] >= fim)]),
           "palavras_depois": palavras(novos)}
    log.info("retranscrição %.0f-%.0f s: %s", ini, fim, rel)
    return rel


def load_transcript(job_dir: Path) -> list[dict]:
    p = job_dir / "transcript.json"
    return read_json(p)["segments"] if p.exists() else []


def run_transcribe(s: Settings, st: JobState, log: logging.Logger, fn: TranscribeFn | None = None) -> dict:
    audio = vod_paths(s, st)["audio"]
    duration = wav_duration(audio)
    fn = fn or make_whisper_fn(s, log)
    segments = transcribe_chunks(audio, st.job_dir / "transcript_parts", duration, s.whisper_chunk_s, fn, log)
    write_json_atomic(st.job_dir / "transcript.json",
                      {"model": s.whisper_model, "language": s.whisper_language, "segments": segments}, indent=None)
    words = sum(len(x["words"]) for x in segments)
    log.info("transcrição ok: %d segmentos, %d palavras", len(segments), words)
    return {"segments": len(segments), "words": words}
