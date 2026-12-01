"""Etapa 7: corta os clipes aprovados com re-encode nos tempos finais.

Twitch: o ffmpeg lê direto do HLS do VOD em qualidade alta, baixando só os segmentos do trecho.
Local: corta do próprio arquivo.
"""
from __future__ import annotations

import logging
import os
import re
import unicodedata
from pathlib import Path

from ..config import Settings
from ..state import JobState, now_iso
from ..util import ensure_free_space, read_json, run, write_json_atomic
from .candidates import hms as hms_
from .candidates import window_text
from .chat import load_messages
from .transcribe import load_transcript


def slugify(text: str, max_len: int = 50) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-").lower()
    return (t[:max_len].rstrip("-")) or "clipe"


def chat_log(messages: list[tuple[float, str]], start: float, end: float, delay: float,
             limit: int = 150) -> list[dict]:
    """Mensagens do chat durante o clipe (+ atraso de reação), com tempo relativo ao início do clipe.

    Sem nomes de usuário (só o texto), para poder compartilhar/publicar sem expor espectadores.
    """
    out = [{"t": round(t - start, 1), "at": hms_(t), "msg": m[:200]}
           for t, m in messages if start <= t <= end + delay]
    return out[:limit]


def handoff_md(meta: dict) -> str:
    L = [f"# Clipes: {meta.get('title')} ({meta.get('channel')})", "",
         f"VOD: {meta.get('vod_url')} · qualidade {meta.get('source_quality')} · {len(meta['clips'])} clipes", ""]
    for i, c in enumerate(meta["clips"], 1):
        nota = c.get("nota_final", c["score"])
        L += [f"## {i}. {c['title']}  (nota {nota}/10{' · ' + c['gestor'] if c.get('gestor') else ''})",
              f"- Trecho: {c['start_hms']} → {c['end_hms']} ({c['duration']:.0f}s) · {c.get('twitch_link') or ''}",
              f"- Arquivo no PC: {c['file']}",
              f"- Por quê: {c['reason']}"]
        if c.get("frase_gancho"):
            L.append(f"- Gancho: \"{c['frase_gancho']}\"")
        if c.get("notas"):
            L.append("- Notas: " + ", ".join(f"{k} {v}" for k, v in c["notas"].items()))
        if c.get("sugestao_enxugar"):
            L.append(f"- Sugestão de enxugar: {c['sugestao_enxugar']}")
        if c.get("riscos"):
            L.append(f"- ⚠️ Riscos: {c['riscos']}")
        L += [
              f"- Hashtags: {' '.join(c['hashtags'])}",
              f"- Fala: \"{c['transcript'][:600]}\""]
        log_ = c.get("chat_log") or []
        if log_:
            L.append(f"- Chat no momento ({len(log_)} mensagens; tempo a partir do início do clipe):")
            L += [f"  - `+{m['t']:>5.1f}s` {m['msg']}" for m in log_[:60]]
            if len(log_) > 60:
                L.append(f"  - … mais {len(log_) - 60} em metadata.json")
        else:
            L.append("- Chat no momento: (sem mensagens)")
        L.append("")
    return "\n".join(L)


def select_clips(clips: list[dict], min_score: int, max_clips: int) -> list[dict]:
    def nota(c):
        return float(c.get("nota_final", c["score"]))
    good = [c for c in clips if nota(c) >= min_score]
    good.sort(key=lambda c: (-nota(c), c["start"]))
    return good[:max_clips]


def _twitch_stream_url(s: Settings, st: JobState) -> tuple[str, dict]:
    import yt_dlp

    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "format": s.ytdlp_format}) as ydl:
        info = ydl.extract_info(f"https://www.twitch.tv/videos/{st.vod_id}", download=False)
    return info["url"], {"format": info.get("format"), "width": info.get("width"), "height": info.get("height")}


def cut_one(s: Settings, src: str, start: float, end: float, out: Path, log: logging.Logger) -> None:
    tmp = out.with_name(out.stem + ".partial.mp4")
    run([s.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-ss", f"{start:.3f}", "-i", src, "-t", f"{end - start:.3f}",
         "-map", "0:v:0", "-map", "0:a:0",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", str(s.cut_crf), "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", tmp], log)
    os.replace(tmp, out)


def run_cut(s: Settings, st: JobState, log: logging.Logger) -> dict:
    judged = read_json(st.job_dir / "judged.json")["clips"]
    chosen = select_clips(judged, s.judge_min_score, s.clips_max)
    out_dir = s.outputs_dir / st.job_id
    out_dir.mkdir(parents=True, exist_ok=True)
    segs = load_transcript(st.job_dir)
    messages = load_messages(st.job_dir)
    if not chosen:
        log.warning("nenhum trecho com nota >= %d", s.judge_min_score)

    src_info: dict = {}
    src = st.meta.get("vod_path")
    if st.kind == "twitch":
        src, src_info = _twitch_stream_url(s, st)
        log.info("corte: lendo direto da Twitch em %s", src_info.get("format"))
    ensure_free_space(out_dir, len(chosen) * 0.15, s.min_free_gb / 2)

    meta_clips = []
    for n, c in enumerate(chosen, 1):
        name = f"{n:02d}_{slugify(c['title'])}.mp4"
        out = out_dir / name
        if out.exists():
            log.info("corte %d/%d: já existe %s", n, len(chosen), name)
        else:
            for attempt in range(1, 4):
                try:
                    cut_one(s, src, c["start"], c["end"], out, log)
                    break
                except RuntimeError as e:
                    if attempt == 3:
                        raise
                    log.warning("corte %s falhou (tentativa %d), renovando URL: %s", c["id"], attempt,
                                str(e).splitlines()[-1][:200])
                    if st.kind == "twitch":
                        src, src_info = _twitch_stream_url(s, st)
            log.info("corte %d/%d: %s (%.0fs, nota %d)", n, len(chosen), name, c["duration"], c["score"])
        t = int(c["start"])
        link = (f"https://www.twitch.tv/videos/{st.vod_id}?t={t // 3600}h{t % 3600 // 60}m{t % 60}s"
                if st.vod_id else None)
        meta_clips.append({**c, "file": name, "twitch_link": link, "end_hms": hms_(c["end"]),
                           "transcript": window_text(segs, c["start"], c["end"], 3000),
                           "chat_log": chat_log(messages, c["start"], c["end"], s.chat_delay_s)})

    meta = {
        "job_id": st.job_id, "vod_id": st.vod_id, "vod_url": st.meta.get("url"),
        "title": st.meta.get("title"), "channel": st.meta.get("channel"),
        "generated_at": now_iso(), "source_quality": src_info.get("format"),
        "rendered": False,  # Fase 3 (template) ainda não aplicada
        "clips": meta_clips,
    }
    write_json_atomic(out_dir / "metadata.json", meta)
    (out_dir / "HANDOFF.md").write_text(handoff_md(meta), encoding="utf-8")
    log.info("clipes prontos em %s", out_dir)
    return {"clips": len(meta_clips), "output_dir": str(out_dir)}
