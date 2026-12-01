"""Etapa 1: valida o VOD e baixa só o necessário para ANALISAR.

Twitch: baixa uma versão leve (padrão 160p, ~1 GB para 9 h, já com o áudio completo). Ela serve
para a transcrição, os sinais de áudio e a detecção de cenas. O vídeo em qualidade alta NÃO é baixado:
a etapa de corte busca direto da Twitch só os trechos escolhidos.

Arquivo local: gera proxy 480p/10fps e áudio 16 kHz a partir do próprio arquivo.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from ..config import Settings
from ..errors import VodUnavailable
from ..state import JobState
from ..util import ensure_free_space, run, run_ffmpeg_progress, which_or_fail

UNAVAILABLE_HINTS = (
    "subscriber", "inscrit", "does not exist", "not exist", "404", "private", "deleted",
    "removed", "unavailable", "restricted",
)
MEDIA_EXT = (".mp4", ".mkv", ".ts", ".webm", ".m4a")


def vod_paths(s: Settings, st: JobState) -> dict[str, Path]:
    d = s.vods_dir / st.job_id
    proxy = st.meta.get("proxy_path")
    return {"dir": d, "proxy": Path(proxy) if proxy else d / "proxy.mp4", "audio": d / "audio.wav"}


def probe(s: Settings, path: Path, log: logging.Logger, need_video: bool = True) -> dict:
    cp = run([s.ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], log)
    info = json.loads(cp.stdout)
    v = next((x for x in info.get("streams", []) if x.get("codec_type") == "video"), None)
    a = next((x for x in info.get("streams", []) if x.get("codec_type") == "audio"), None)
    if a is None:
        raise VodUnavailable(f"Arquivo sem faixa de áudio: {path}")
    if v is None and need_video:
        raise VodUnavailable(f"Arquivo sem faixa de vídeo: {path}")
    out = {"duration": float(info["format"]["duration"]), "has_video": v is not None}
    if v is not None:
        num, _, den = (v.get("avg_frame_rate") or "0/1").partition("/")
        out.update(width=int(v["width"]), height=int(v["height"]),
                   fps=round(float(num) / float(den), 3) if float(den or 0) else 0.0)
    return out


def _is_unavailable(msg: str) -> bool:
    return any(h in msg.lower() for h in UNAVAILABLE_HINTS)


def ytdlp_info(url: str) -> dict:
    import yt_dlp

    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
            return ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as e:
        if _is_unavailable(str(e)):
            raise VodUnavailable(f"VOD indisponível (expirado, privado ou só para inscritos): {e}") from e
        raise


def _download(fmt: str, url: str, out_dir: Path, name: str, log: logging.Logger) -> Path:
    import yt_dlp

    last = {"pct": -10}

    def hook(d: dict) -> None:
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                pct = int(d.get("downloaded_bytes", 0) / total * 100)
                if pct >= last["pct"] + 10:
                    last["pct"] = pct
                    log.info("download: %d%% (%.2f GB)", pct, d.get("downloaded_bytes", 0) / 1024**3)

    opts = {
        "format": fmt,
        "outtmpl": str(out_dir / f"{name}.%(ext)s"),
        "continuedl": True,  # retoma download interrompido
        "retries": 10,
        "fragment_retries": 20,
        "concurrent_fragment_downloads": 4,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [hook],
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        if _is_unavailable(str(e)):
            raise VodUnavailable(f"VOD ficou indisponível durante o download: {e}") from e
        raise
    reqs = info.get("requested_downloads") or []
    path = Path(reqs[0]["filepath"]) if reqs and reqs[0].get("filepath") else None
    if not path or not path.exists():
        found = [p for p in out_dir.glob(f"{name}.*") if p.suffix in MEDIA_EXT]
        if not found:
            raise RuntimeError("Download terminou mas o arquivo não foi encontrado.")
        path = found[0]
    return path


def _extract_audio(s: Settings, src: Path, audio: Path, duration: float, log: logging.Logger) -> None:
    tmp = audio.with_name("audio.partial.wav")
    run_ffmpeg_progress([s.ffmpeg, "-y", "-i", src, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                         "-c:a", "pcm_s16le", tmp], duration, log, "áudio 16 kHz")
    os.replace(tmp, audio)


def _make_proxy_and_audio(s: Settings, src: Path, paths: dict, duration: float, log: logging.Logger) -> None:
    proxy_tmp = paths["dir"] / "proxy.partial.mp4"
    audio_tmp = paths["dir"] / "audio.partial.wav"
    last_err: Exception | None = None
    for enc in (["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "32"],          # GPU NVIDIA
                ["-c:v", "libx264", "-preset", "veryfast", "-crf", "30"]):     # CPU
        cmd = [s.ffmpeg, "-y", "-i", src,
               "-map", "0:v:0", "-vf", "scale=-2:480,fps=10", *enc, "-an", proxy_tmp,
               "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", audio_tmp]
        try:
            run_ffmpeg_progress(cmd, duration, log, f"proxy+áudio ({enc[1]})")
            os.replace(proxy_tmp, paths["proxy"])
            os.replace(audio_tmp, paths["audio"])
            return
        except RuntimeError as e:
            last_err = e
            log.info("encoder %s indisponível, usando o próximo", enc[1])
            log.debug("detalhe: %s", e)
    raise RuntimeError(f"Não consegui gerar proxy/áudio: {last_err}")


def _ingest_twitch(s: Settings, st: JobState, paths: dict, log: logging.Logger) -> dict:
    url = f"https://www.twitch.tv/videos/{st.vod_id}"
    info = ytdlp_info(url)
    if info.get("is_live"):
        raise VodUnavailable("Esta live ainda está no ar; espere ela virar VOD.")
    duration = float(info.get("duration") or 0)
    meta = {
        "title": info.get("title"), "channel": info.get("uploader") or info.get("uploader_id"),
        "url": url, "upload_ts": info.get("timestamp"),
        "source_width": info.get("width"), "source_height": info.get("height"), "source_fps": info.get("fps"),
    }
    st.meta.update(meta)
    st.save()

    fmt = "Audio_Only/bestaudio" if s.analysis_format == "audio" else f"{s.analysis_format}/worst[vcodec!=none]"
    existing = [p for p in paths["dir"].glob("analysis.*") if p.suffix in MEDIA_EXT]
    if existing and not any(paths["dir"].glob("analysis.*.part")):
        src = existing[0]
        log.info("versão de análise já baixada: %s", src.name)
    else:
        est_bytes = next((f.get("filesize_approx") for f in info.get("formats", [])
                          if f.get("format_id") in (s.analysis_format, "Audio_Only") and f.get("filesize_approx")),
                         None) or duration * 40_000
        log.info("VOD: %s - %s (%.0f min). Baixando só a versão de análise '%s' (~%.1f GB)",
                 meta["channel"], meta["title"], duration / 60, s.analysis_format, est_bytes / 1024**3)
        ensure_free_space(paths["dir"], est_bytes * 1.2 / 1024**3 + duration * 32_000 / 1024**3, s.min_free_gb)
        src = _download(fmt, url, paths["dir"], "analysis", log)

    p = probe(s, src, log, need_video=False)
    meta.update(duration=p["duration"], analysis_path=str(src), vod_path=None,
                proxy_path=str(src) if p["has_video"] and s.scenes else None)
    st.meta.update(meta)
    st.save()
    _extract_audio(s, src, paths["audio"], p["duration"], log)
    return meta


def _ingest_local(s: Settings, st: JobState, paths: dict, log: logging.Logger) -> dict:
    src = Path(st.source)
    meta = {"title": src.stem, "channel": None, "url": None}
    p = probe(s, src, log)
    meta.update(duration=p["duration"], vod_path=str(src), proxy_path=str(paths["proxy"]),
                source_width=p["width"], source_height=p["height"], source_fps=p["fps"])
    st.meta.update(meta)
    st.save()
    ensure_free_space(paths["dir"], p["duration"] * 0.25 / 1024, s.min_free_gb / 2)
    _make_proxy_and_audio(s, src, paths, p["duration"], log)
    return meta


def run_ingest(s: Settings, st: JobState, log: logging.Logger) -> dict:
    which_or_fail(s.ffmpeg)
    which_or_fail(s.ffprobe)
    paths = vod_paths(s, st)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    meta = _ingest_twitch(s, st, paths, log) if st.kind == "twitch" else _ingest_local(s, st, paths, log)
    log.info("ingest ok: %.0f min, fonte %sx%s@%s", meta["duration"] / 60,
             meta.get("source_width"), meta.get("source_height"), meta.get("source_fps"))
    return {"duration": meta["duration"]}
