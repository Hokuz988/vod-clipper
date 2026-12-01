"""Etapa 5: combina os sinais e gera candidates.json (só texto) com os melhores trechos."""
from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.ndimage import median_filter

from ..config import Settings
from ..state import JobState, now_iso
from ..util import write_json_atomic
from .chat import load_messages
from .signals import LAUGH_RE, PUNCT, load_signals
from .transcribe import load_transcript


# ---------------------------------------------------------------- séries -----
def rolling_mean(x: np.ndarray, w: int) -> np.ndarray:
    if w <= 1 or x.size == 0:
        return x.astype(np.float64)
    return np.convolve(x, np.ones(w) / w, mode="same")


def shift_earlier(x: np.ndarray, d: int) -> np.ndarray:
    """O chat reage d segundos depois: o valor em t passa a vir de t+d."""
    if d <= 0:
        return x
    return np.concatenate([x[d:], np.zeros(min(d, x.size))])


def robust_z(x: np.ndarray, clip: float = 8.0) -> np.ndarray:
    """z-score robusto (mediana/MAD), só a parte positiva (picos)."""
    if x.size == 0:
        return x
    med = np.median(x)
    scale = 1.4826 * np.median(np.abs(x - med))
    if scale < 1e-6:
        scale = float(np.std(x)) or 1.0
    return np.clip((x - med) / scale, 0, clip)


def local_excess(x: np.ndarray, baseline_s: int) -> np.ndarray:
    """Quanto x está acima da mediana local (compensa o chat/volume mudar ao longo da live)."""
    w = min(baseline_s, max(3, x.size)) | 1
    return x - median_filter(x, size=w, mode="nearest")


def feature_series(sig: dict, chat_delay_s: float) -> dict[str, np.ndarray]:
    n = sig["n"]
    d = int(round(chat_delay_s))
    feats: dict[str, np.ndarray] = {}
    if sig.get("has_chat"):
        for key, name in (("chat_msgs", "chat"), ("chat_hype", "hype"), ("chat_clip", "clip")):
            x = rolling_mean(shift_earlier(np.asarray(sig[key], dtype=np.float64), d), 10)
            feats[name] = robust_z(local_excess(x, 601))
    audio = rolling_mean(np.asarray(sig["audio_db"], dtype=np.float64), 3)
    feats["audio"] = robust_z(local_excess(audio, 301))
    cuts = np.zeros(n)
    for t in sig.get("scene_cuts", []):
        if 0 <= int(t) < n:
            cuts[int(t)] += 1
    feats["scene"] = robust_z(rolling_mean(cuts, 10) * 10)
    return feats


def combine(feats: dict[str, np.ndarray], weights: dict[str, float]) -> np.ndarray:
    used = {k: w for k, w in weights.items() if k in feats and w > 0}
    total = sum(used.values()) or 1.0
    n = len(next(iter(feats.values())))
    score = np.zeros(n)
    for k, w in used.items():
        score += feats[k] * (w / total)
    return rolling_mean(score, 5)


def pick_peaks(score: np.ndarray, k: int, min_gap: float, min_score: float = 0.05) -> list[int]:
    sc = score.astype(np.float64).copy()
    peaks: list[int] = []
    g = int(min_gap)
    for _ in range(k):
        if sc.size == 0:
            break
        i = int(np.argmax(sc))
        if sc[i] <= min_score:
            break
        peaks.append(i)
        sc[max(0, i - g): i + g + 1] = -np.inf
    return peaks


# ------------------------------------------------------- janelas/frases -----
SENTENCE_END = (".", "!", "?", "…")


def sentences(segs: list[dict], pause_s: float = 0.7) -> list[dict]:
    """Quebra a transcrição em frases usando as palavras: pontuação final ou pausa longa.

    Os segmentos do Whisper não coincidem com frases; isto dá cortes em frases completas.
    """
    out: list[dict] = []
    cur: list = []

    def flush() -> None:
        if cur:
            out.append({"start": cur[0][0], "end": cur[-1][1], "text": "".join(w[2] for w in cur).strip()})
            cur.clear()

    for sg in segs:
        words = sg.get("words") or []
        if not words:
            flush()
            out.append({"start": sg["start"], "end": sg["end"], "text": sg["text"]})
            continue
        for w in words:
            if cur and w[0] - cur[-1][1] >= pause_s:
                flush()
            cur.append(w)
            if w[2].strip().endswith(SENTENCE_END):
                flush()
    flush()
    return out


def snap_window(ws: float, we: float, segs: list[dict], cmin: float, cmax: float, duration: float,
                max_shift: float = 12.0) -> tuple[float, float]:
    """Ajusta a janela para começar/terminar em fronteiras de frase do Whisper."""
    start, end = max(0.0, ws), min(duration, we)
    for sg in segs:
        if sg["start"] <= ws < sg["end"]:
            if ws - sg["start"] <= max_shift:
                start = sg["start"]
            break
        if ws <= sg["start"] <= ws + 5:
            start = sg["start"]
            break
    for sg in segs:
        if sg["start"] < we <= sg["end"]:
            if sg["end"] - we <= max_shift:
                end = sg["end"]
            break
    ends = [sg["end"] for sg in segs]
    length = end - start
    if length > cmax:
        ok = [e for e in ends if start + cmin <= e <= start + cmax]
        end = max(ok) if ok else start + cmax
    elif length < cmin:
        ok = [e for e in ends if start + cmin <= e <= start + cmax]
        end = min(ok) if ok else start + cmin
    end = min(end, duration)
    if end - start < cmin:  # perto do fim do VOD
        start = max(0.0, end - cmin)
    return round(start, 2), round(end, 2)


def window_text(segs: list[dict], start: float, end: float, limit: int = 1500) -> str:
    words: list[str] = []
    for sg in segs:
        if sg["end"] < start or sg["start"] > end:
            continue
        if sg.get("words"):
            words.extend(w[2] for w in sg["words"] if w[0] >= start - 0.3 and w[1] <= end + 0.3)
        else:
            words.append(" " + sg["text"])
    text = "".join(words).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def chat_summary(messages: list[tuple[float, str]], start: float, end: float, delay: float,
                 hype_tokens: frozenset[str]) -> dict:
    a, b = start, end + delay
    win = [m for t, m in messages if a <= t <= b]
    toks: Counter = Counter()
    for m in win:
        for tok in set(m.split()):
            t = tok.strip(PUNCT)
            if len(t) < 2:
                continue
            if t.upper() in hype_tokens or LAUGH_RE.match(t):
                toks[t.upper() if not LAUGH_RE.match(t) else "KKKK/risada"] += 1
            else:
                toks[t] += 1
    common = [[t, c] for t, c in toks.most_common(25) if c >= 2][:10]
    samples = [m[:80] for m, _ in Counter(m.strip() for m in win).most_common(8)]
    minutes = max((b - a) / 60, 1e-6)
    return {"messages": len(win), "per_min": round(len(win) / minutes, 1), "top_tokens": common,
            "samples": samples}


def iou(a: tuple[float, float], b: tuple[float, float]) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


def hms(t: float) -> str:
    t = int(t)
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def build_candidates(sig: dict, segs: list[dict], messages: list[tuple[float, str]], s: Settings,
                     duration: float) -> list[dict]:
    feats = feature_series(sig, s.chat_delay_s)
    score = combine(feats, s.weights)
    peaks = pick_peaks(score, int(s.top_n * 1.6) + 5, s.min_gap_s)
    sents = sentences(segs)
    out: list[dict] = []
    seen_text: set[str] = set()
    for p in peaks:
        st, en = snap_window(p - s.pre_roll_s, p + s.post_roll_s, sents, s.clip_min_s, s.clip_max_s, duration)
        if any(iou((st, en), (c["start"], c["end"])) > 0.3 for c in out):
            continue
        text = window_text(segs, st, en)
        key = " ".join(text.lower().split())[:200]
        if key and key in seen_text:
            continue
        seen_text.add(key)
        lo, hi = max(0, p - 5), p + 6
        out.append({
            "start": st, "end": en, "duration": round(en - st, 2), "peak": float(p),
            "start_hms": hms(st), "end_hms": hms(en),
            "score": round(float(score[p]), 3),
            "scores": {k: round(float(v[lo:hi].mean()), 2) for k, v in feats.items()},
            "transcript": text,
            "chat": chat_summary(messages, st, en, s.chat_delay_s, s.hype_tokens) if sig.get("has_chat") else None,
        })
        if len(out) >= s.top_n:
            break
    out.sort(key=lambda c: -c["score"])
    for i, c in enumerate(out, 1):
        c["id"], c["rank"] = f"c{i:02d}", i
    return [{"id": c.pop("id"), "rank": c.pop("rank"), **c} for c in out]


def run_candidates(s: Settings, st: JobState, log: logging.Logger) -> dict:
    sig = load_signals(st.job_dir)
    segs = load_transcript(st.job_dir)
    messages = load_messages(st.job_dir)
    duration = float(st.meta["duration"])
    cands = build_candidates(sig, segs, messages, s, duration)
    doc = {
        "job_id": st.job_id, "vod_id": st.vod_id, "title": st.meta.get("title"),
        "channel": st.meta.get("channel"), "url": st.meta.get("url"), "duration": duration,
        "generated_at": now_iso(), "has_chat": sig.get("has_chat", False),
        "params": {"top_n": s.top_n, "min_gap_s": s.min_gap_s, "clip_min_s": s.clip_min_s,
                   "clip_max_s": s.clip_max_s, "weights": s.weights, "chat_delay_s": s.chat_delay_s},
        "candidates": cands,
    }
    write_json_atomic(st.job_dir / "candidates.json", doc)
    if len(cands) < min(20, s.top_n):
        log.warning("só %d candidatos (VOD curto ou poucos picos)", len(cands))
    log.info("candidatos ok: %d trechos -> %s", len(cands), st.job_dir / "candidates.json")
    return {"count": len(cands)}
