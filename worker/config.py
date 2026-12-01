"""Configuração vinda do .env. Nada de caminhos/tokens fixos no código."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent


def _get(name: str, default: str) -> str:
    v = os.environ.get(name, "").strip()
    return v if v else default


def _path(name: str, default: str) -> Path:
    p = Path(_get(name, default))
    return p if p.is_absolute() else (REPO_ROOT / p)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    models_dir: Path
    ffmpeg: str
    ffprobe: str
    twitch_downloader: Path
    ytdlp_format: str
    analysis_format: str
    scenes: bool
    whisper_model: str
    whisper_device: str
    whisper_compute: str
    whisper_language: str | None
    whisper_beam_size: int
    whisper_chunk_s: int
    min_free_gb: float
    top_n: int
    min_gap_s: float
    clip_min_s: float
    clip_max_s: float
    pre_roll_s: float
    post_roll_s: float
    chat_delay_s: float
    hype_tokens: frozenset[str]
    weights: dict[str, float]
    judge_mode: str
    judge_engine: str
    lab_dir: Path
    lab_max_rounds: int
    claude_cli: str
    judge_model: str | None
    judge_timeout_s: int
    judge_retries: int
    judge_min_score: int
    clips_max: int
    cut_crf: int
    cleanup_days: float
    assets_dir: Path
    server_url: str

    @property
    def vods_dir(self) -> Path:
        return self.data_dir / "vods"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def outputs_dir(self) -> Path:
        return self.data_dir / "outputs"


def load_settings(env_file: Path | None = None, create_dirs: bool = True) -> Settings:
    load_dotenv(env_file or REPO_ROOT / ".env", override=False)
    data_dir = _path("DATA_DIR", str(REPO_ROOT / "data"))
    models_dir = _path("MODELS_DIR", str(data_dir / "models"))
    # Cache do HuggingFace fora do C:
    os.environ.setdefault("HF_HOME", str(models_dir))
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    lang = _get("WHISPER_LANGUAGE", "pt")
    s = Settings(
        data_dir=data_dir,
        models_dir=models_dir,
        ffmpeg=_get("FFMPEG", "ffmpeg"),
        ffprobe=_get("FFPROBE", "ffprobe"),
        twitch_downloader=_path("TWITCH_DOWNLOADER_CLI", "tools/TwitchDownloaderCLI/TwitchDownloaderCLI.exe"),
        ytdlp_format=_get("YTDLP_FORMAT", "best[height<=1080]/best"),
        analysis_format=_get("ANALYSIS_FORMAT", "160p"),
        scenes=_get("SCENE_DETECTION", "on").lower() in ("on", "1", "true", "sim"),
        whisper_model=_get("WHISPER_MODEL", "large-v3-turbo"),
        whisper_device=_get("WHISPER_DEVICE", "auto"),
        whisper_compute=_get("WHISPER_COMPUTE", "int8"),
        whisper_language=None if lang.lower() in ("auto", "none") else lang,
        whisper_beam_size=int(_get("WHISPER_BEAM_SIZE", "5")),
        whisper_chunk_s=int(_get("WHISPER_CHUNK_S", "600")),
        min_free_gb=float(_get("MIN_FREE_GB", "15")),
        top_n=int(_get("CANDIDATES_TOP_N", "30")),
        min_gap_s=float(_get("CANDIDATE_MIN_GAP_S", "90")),
        clip_min_s=float(_get("CLIP_MIN_S", "20")),
        clip_max_s=float(_get("CLIP_MAX_S", "75")),
        pre_roll_s=float(_get("CLIP_PRE_ROLL_S", "20")),
        post_roll_s=float(_get("CLIP_POST_ROLL_S", "15")),
        chat_delay_s=float(_get("CHAT_DELAY_S", "8")),
        hype_tokens=frozenset(
            t.strip().upper() for t in _get("CHAT_HYPE_TOKENS", "KEKW,LUL,POG").split(",") if t.strip()
        ),
        weights={
            "chat": float(_get("W_CHAT", "0.35")),
            "hype": float(_get("W_HYPE", "0.25")),
            "clip": float(_get("W_CLIP", "0.15")),
            "audio": float(_get("W_AUDIO", "0.20")),
            "scene": float(_get("W_SCENE", "0.05")),
        },
        judge_mode=_get("JUDGE_MODE", "headless").lower(),
        judge_engine=_get("JUDGE_ENGINE", "lab").lower(),
        lab_dir=_path("LAB_DIR", ".claude/modelos"),
        lab_max_rounds=int(_get("LAB_MAX_ROUNDS", "2")),
        claude_cli=_get("CLAUDE_CLI", "claude"),
        judge_model=_get("JUDGE_MODEL", "") or None,
        judge_timeout_s=int(_get("JUDGE_TIMEOUT_S", "900")),
        judge_retries=int(_get("JUDGE_RETRIES", "3")),
        judge_min_score=int(_get("JUDGE_MIN_SCORE", "6")),
        clips_max=int(_get("CLIPS_MAX", "10")),
        cut_crf=int(_get("CUT_CRF", "20")),
        cleanup_days=float(_get("CLEANUP_DAYS", "3")),
        assets_dir=_path("ASSETS_DIR", "D:/vod-clipper-assets"),
        server_url=_get("SERVER_URL", "http://localhost:8000"),
    )
    if create_dirs:
        for d in (s.vods_dir, s.jobs_dir, s.outputs_dir, s.models_dir):
            d.mkdir(parents=True, exist_ok=True)
    return s
