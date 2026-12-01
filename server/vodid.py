"""Identificação de VODs (cópia mínima do worker para o server ser implantável sozinho)."""
from __future__ import annotations

import re

TWITCH_VOD_RE = re.compile(r"twitch\.tv/(?:[\w-]+/)?videos?/(\d+)", re.I)
LOGIN_RE = re.compile(r"^[a-zA-Z0-9_]{3,25}$")


def job_id_for_url(url: str) -> tuple[str, str]:
    """Retorna (job_id, vod_id). Mesmo link => mesmo job (idempotência)."""
    s = url.strip()
    m = TWITCH_VOD_RE.search(s)
    if m:
        return f"twitch-{m.group(1)}", m.group(1)
    if re.fullmatch(r"\d{6,}", s):
        return f"twitch-{s}", s
    raise ValueError("Link inválido: esperado https://www.twitch.tv/videos/<id>")


def parse_twitch_duration(d: str) -> int:
    """'3h2m1s' -> segundos."""
    total = 0
    for num, unit in re.findall(r"(\d+)([hms])", d or ""):
        total += int(num) * {"h": 3600, "m": 60, "s": 1}[unit]
    return total
