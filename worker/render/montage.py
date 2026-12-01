"""Montagem: vários trechos do VOD (lista do Curador + roteiro do Editor) num único vídeo vertical.

Cada trecho vira uma peça (layout, punch-ins, legenda, cards, chat, P&B); as peças são concatenadas e o áudio
final recebe trilha contínua com ducking (abaixa quando há fala) e SFX nos eventos visuais.
"""
from __future__ import annotations

import copy
import json
import logging
import subprocess
from pathlib import Path

from ..config import Settings
from ..stages.lab import parse_ts
from ..stages.transcribe import load_transcript
from ..util import write_json_atomic
from .clip import apply_corrections, clip_words, load_corrections, load_template, plan_clip
from .engine import Word, audio_rms_db, ffprobe_info, fix_loudness, remap, render
from .align import (MIN_COBERTURA, MIN_COBERTURA_LEGENDA, align, caption_words, context_warnings, energy_edges,
                    local_words)
from .contexto import check_contexto, saltos
from .camera import CamParams, fit_zooms
from .facecam import detect_face_center_x, detect_facecam, track_face
from .scene import render_scene


def dedupe_sfx(events: list[dict], catalog_path: Path, window: int = 3) -> int:
    """Regra do cliente: nunca o mesmo SFX em sequência (janela de 3). Troca o repetido por outro da mesma
    emoção do catálogo (até 3 s). Devolve quantas trocas fez."""
    try:
        cat = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    root = catalog_path.parent

    def norm(x) -> str:
        return str(Path(x).resolve()).lower()

    emo = {norm(root / c["arquivo"]): c["emocoes"] for c in cat}
    by_emo: dict[str, list[Path]] = {}
    for c in cat:
        if (c.get("duracao_s") or 9) <= 3.0:
            for e in c["emocoes"]:
                by_emo.setdefault(e, []).append(root / c["arquivo"])
    events.sort(key=lambda e: e["t"])
    swaps = 0
    for i, e in enumerate(events):
        recent = {norm(x["arquivo"]) for x in events[max(0, i - window):i]}
        key = norm(e["arquivo"])
        if key not in recent:
            continue
        for em in emo.get(key, []):
            alt = next((a for a in by_emo.get(em, []) if norm(a) not in recent | {key}), None)
            if alt:
                e["trocado_de"] = Path(e["arquivo"]).name
                e["arquivo"] = alt
                swaps += 1
                break
    return swaps


def clip_zooms(zooms: list[tuple[float, float, float]], busy: list[tuple[float, float]],
               min_len: float = 0.3) -> list[tuple[float, float, float]]:
    """Tira dos punch-ins só a parte que cai sob uma cena, card ou plano aberto (antes o zoom inteiro era descartado
    e o rosto ficava parado: v4 saiu com 0 zooms nas peças com cena)."""
    out = []
    for za, zb, s in zooms:
        pieces = [(za, zb)]
        for a, b in busy:
            nxt = []
            for pa, pb in pieces:
                if b <= pa or a >= pb:
                    nxt.append((pa, pb))
                    continue
                if a - pa >= min_len:
                    nxt.append((pa, a))
                if pb - b >= min_len:
                    nxt.append((b, pb))
            pieces = nxt
        out += [(pa, pb, s) for pa, pb in pieces if pb - pa >= min_len]
    return out


def av_drift_ms(path: Path, ffprobe: str = "ffprobe") -> float:
    """Diferença entre o fim do áudio e o fim do vídeo (ms). > 40 ms = dessincronia (regra do cliente)."""
    cp = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type,start_time,duration",
                         "-of", "json", str(path)], capture_output=True, text=True)
    st = {x["codec_type"]: x for x in json.loads(cp.stdout or "{}").get("streams", [])}
    if "audio" not in st or "video" not in st:
        return 0.0

    def end(x) -> float:
        return float(x.get("start_time", 0) or 0) + float(x.get("duration", 0) or 0)
    return round((end(st["audio"]) - end(st["video"])) * 1000, 1)


def _remap_near(t: float, segs) -> float:
    r = remap(t, segs)
    if r is not None:
        return r
    acc = 0.0
    for a, b in segs:  # caiu num corte de silêncio: vai para o início do próximo trecho mantido
        if t < a:
            return acc
        acc += b - a
    return acc


def _neighbors(segs: list[dict], ini: float, fim: float) -> tuple[float | None, float | None]:
    """Fim da última palavra antes do trecho e início da primeira depois (tempos do VOD)."""
    prev_end, next_start = None, None
    for sg in segs:
        for w in sg.get("words") or []:
            if w[1] <= ini + 0.02:
                prev_end = w[1]
            elif w[0] >= fim - 0.02 and next_start is None:
                next_start = w[0]
    return prev_end, next_start


def _img_size(path: Path, ffprobe: str = "ffprobe") -> tuple[int, int]:
    cp = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                         "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    w, h = cp.stdout.strip().split(",")[:2]
    return int(w), int(h)


def mix_audio(s: Settings, video: Path, out: Path, total: float, music: dict | None, sfx: list[dict],
              lufs: float) -> None:
    """Trilha contínua com ducking + SFX nos tempos absolutos; vídeo copiado. Depois ajusta o loudness.

    A trilha é CALIBRADA: fica 'abaixo_da_voz_db' (padrão 12, medido nas referências) abaixo da voz.
    Se a própria live já tem música/ruído de fundo nesse nível, a trilha não entra (evita embolar)."""
    import numpy as np

    inputs = ["-i", str(video)]
    fc = ["[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voz][sc]"]
    mix = ["[voz]"]
    n = 1
    if music:
        rms_v = audio_rms_db(video, s.ffmpeg)
        loud = rms_v[rms_v > np.percentile(rms_v, 55)]
        voice_db = float(np.median(loud)) if loud.size else -20.0
        bed_db = float(np.percentile(rms_v, 20))
        target = voice_db - float(music.get("abaixo_da_voz_db", 12))
        if bed_db >= target + 3:  # só pula se o fundo da live já for BEM mais alto que a trilha (antes: -3, pulava demais)
            music["pulada"] = f"a live já tem fundo em {bed_db:.1f} dB (alvo da trilha {target:.1f} dB)"
            music = None
        else:
            for m in music.get("segmentos") or [music]:  # cada trilha calibrada pelo próprio nível
                rms_m = audio_rms_db(Path(m["arquivo"]), s.ffmpeg)
                mus_db = float(np.median(rms_m[rms_m > -60])) if (rms_m > -60).any() else -20.0
                m["volume"] = round(10 ** ((target - mus_db) / 20) * float(m.get("ganho", 1.0)), 3)
                m["calibracao"] = {"voz_db": round(voice_db, 1), "fundo_live_db": round(bed_db, 1),
                                   "musica_original_db": round(mus_db, 1), "alvo_db": round(target, 1)}
    if music and music.get("segmentos"):
        # trilhas em sequência, cada uma no seu bloco, com crossfade de ~0,4 s nas trocas
        labs = []
        segs_m = music["segmentos"]
        for j, m in enumerate(segs_m):
            inputs += ["-stream_loop", "-1", "-i", str(m["arquivo"])]
            dur = float(m["t1"]) - float(m["t0"]) + (0.35 if j < len(segs_m) - 1 else 0.0)
            off = float(m.get("inicio_s", 0))
            ms = max(0, int(float(m["t0"]) * 1000))
            fc.append(f"[{n}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim={off:.2f}:{off + dur:.2f},"
                      f"asetpts=PTS-STARTPTS,volume={float(m['volume']):.3f},afade=t=in:d={0.35 if j else 0.6},"
                      f"afade=t=out:st={max(0.0, dur - 0.45):.2f}:d=0.45,adelay={ms}|{ms}[mseg{j}]")
            labs.append(f"[mseg{j}]")
            n += 1
        fc.append(f"{''.join(labs)}amix=inputs={len(labs)}:duration=longest:normalize=0,apad,"
                  f"atrim=0:{total:.3f},afade=t=out:st={max(0.0, total - 1.2):.2f}:d=1.2[mus0]")
        fc.append(f"[mus0][sc]sidechaincompress=threshold={music.get('duck_limiar', 0.03)}:ratio="
                  f"{music.get('duck_ratio', 8)}:attack=10:release=400:makeup=1[mus]")
        mix.append("[mus]")
    elif music:
        inputs += ["-stream_loop", "-1", "-i", str(music["arquivo"])]
        off = float(music.get("inicio_s", 0))
        fc.append(f"[{n}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim={off:.2f}:{off + total:.2f},"
                  f"asetpts=PTS-STARTPTS,volume={float(music.get('volume', 0.22)):.3f},"
                  f"afade=t=in:d=0.6,afade=t=out:st={max(0.0, total - 1.2):.2f}:d=1.2[mus0]")
        # ducking: a voz comprime a música (sidechain)
        fc.append(f"[mus0][sc]sidechaincompress=threshold={music.get('duck_limiar', 0.03)}:ratio="
                  f"{music.get('duck_ratio', 6)}:attack=15:release=350:makeup=1[mus]")
        mix.append("[mus]")
        n += 1
    else:
        fc.append("[sc]anullsink")
    # SFX pelo nível REAL do arquivo (cliente: "os sons dos efeitos estavam estourados"): cada SFX fica
    # 'sfx_abaixo_da_voz_db' abaixo da voz, medindo o próprio arquivo (p90 dos trechos com som)
    import numpy as np
    rms_v0 = audio_rms_db(video, s.ffmpeg)
    loud0 = rms_v0[rms_v0 > np.percentile(rms_v0, 55)]
    voice0 = float(np.median(loud0)) if loud0.size else -18.0
    lvl_cache: dict[str, float] = {}
    for e in sfx:
        key = str(e["arquivo"])
        if key not in lvl_cache:
            r = audio_rms_db(Path(key), s.ffmpeg)
            r = r[: int(float(e.get("max_s", 1.2)) / 0.05) + 1]
            act = r[r > -60]
            lvl_cache[key] = float(np.percentile(act, 90)) if act.size else -30.0
        target = voice0 - float(e.get("abaixo_db", 10))
        e["volume"] = round(min(2.0, 10 ** ((target - lvl_cache[key]) / 20)) * float(e.get("ganho", 1.0)), 3)
    for k, e in enumerate(sfx):
        inputs += ["-i", str(e["arquivo"])]
        ms = max(0, int(e["t"] * 1000))
        mx = float(e.get("max_s", 1.2))  # cliente: SFX curtos (a risada vazava para a cena seguinte)
        fc.append(f"[{n}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:{mx:.2f},"
                  f"afade=t=out:st={max(0.0, mx - 0.25):.2f}:d=0.25,"
                  f"volume={float(e.get('volume', 0.55)):.3f},adelay={ms}|{ms}[fx{k}]")
        mix.append(f"[fx{k}]")
        n += 1
    fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,alimiter=limit=0.95[aout]")
    graph = out.with_suffix(".mix.txt")
    graph.write_text(";".join(fc), encoding="utf-8")
    tmp = out.with_name(out.stem + ".mix.mp4")
    cp = subprocess.run([s.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *inputs, "-/filter_complex", str(graph),
                         "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                         "-t", f"{total:.3f}", "-movflags", "+faststart", str(tmp)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if cp.returncode != 0:
        raise RuntimeError("mixagem falhou:\n" + "\n".join(cp.stderr.strip().splitlines()[-10:]))
    fix_loudness(tmp, out, lufs, s.ffmpeg)


# Estudo de GIFs (examples\tipos\ESTUDO_GIFS.md, 52 memes e 59 inserts literais de 19 refs do Kasai): o meme entra
# ~0,17 s ANTES do início da palavra (p25 -0,45, p75 0,0) e dura ~1,2 s; o insert literal entra ~0,35 s antes do
# substantivo (no começo da expressão) e dura ~1,6 s.
ANTECIPA = {"meme": 0.15, "literal": 0.3}
DUR_PADRAO = {"meme": 1.2, "literal": 1.6}


def achar_palavra(words, alvo: str, ocorrencia: int = 1) -> tuple[float, float] | None:
    """(início, fim) da expressão `alvo` (1+ palavras) nas palavras do plano (timeline final da peça)."""
    from .align import tokens

    alvo_t = tokens(alvo)
    seq = [(i, tk) for i, w in enumerate(words) for tk in tokens(w.text)]
    hits = []
    for j in range(len(seq) - len(alvo_t) + 1):
        if alvo_t and [tk for _, tk in seq[j:j + len(alvo_t)]] == alvo_t:
            hits.append((seq[j][0], seq[j + len(alvo_t) - 1][0]))
    if len(hits) < max(1, ocorrencia):
        return None
    i0, i1 = hits[max(1, ocorrencia) - 1]
    return words[i0].start, words[i1].end


def check_sfx_fala(sfx_abs: list[dict], words_abs: list[tuple], ffprobe: str = "ffprobe") -> list[str]:
    """SFX que cobre a fala (sonserina refeito v2: "law_and_order_dun_dun" começando no "Sonserina!" do clímax e um
    rufar de tambor de 4 s por cima do "Você pertence a..."; a escuta final não ouviu nenhum dos dois). Regra do
    cliente (2026-11-25): som de meme/impacto entra DEPOIS da palavra da piada, nunca em cima."""
    durs: dict[str, float] = {}

    def dur(p) -> float:
        k = str(p)
        if k not in durs:
            try:
                durs[k] = float(subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
                                                "csv=p=0", k], capture_output=True, text=True).stdout.strip() or 0)
            except (OSError, ValueError):
                durs[k] = 0.0
        return durs[k]

    out = []
    for e in sfx_abs:
        if e.get("transicao"):  # whoosh baixo na troca de trecho: de propósito no rabo da última palavra
            continue
        t = float(e["t"])
        d = min(dur(e["arquivo"]) or 0.5, float(e.get("max_s", 1.2)))
        nome = Path(e["arquivo"]).name
        chave = [w for w in words_abs if w[0] < t + 0.3 and w[1] > t + 0.02
                 and (w[4] or w[2].rstrip().endswith(("!", "?")))]
        if chave:
            w = chave[0]
            out.append(f"SFX {nome} em {t:.2f} s começa em cima de \"{w[2]}\" (trecho {w[3]}, {w[0]:.2f}-{w[1]:.2f} s):"
                       f" mova para depois da palavra (~{w[1] + 0.05:.2f} s)")
            continue
        if d > 1.2:
            fala = sum(max(0.0, min(w[1], t + d) - max(w[0], t)) for w in words_abs)
            if fala > 0.5 * d:
                out.append(f"SFX {nome} ({d:.1f} s) em {t:.2f} s toca por cima de {fala:.1f} s de fala: encurte "
                           f"(max_s), abaixe ou ponha numa pausa")
    return out


def load_perfil(tipo: str | None) -> dict | None:
    """Perfil de edição do tipo do corte (templates/perfis/<tipo>.json; cliente 2026-11-25)."""
    from ..config import REPO_ROOT
    if not tipo:
        return None
    p = REPO_ROOT / "templates" / "perfis" / f"{tipo}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _merge(dst: dict, src: dict) -> dict:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


ANIMADOS = {".gif", ".webp", ".mp4", ".webm", ".mov"}


def check_perfil(perfil: dict, report: list[dict], inserts: list[tuple[float, float]], total: float) -> list[str]:
    """Confere a edição montada contra as 'checagens' do perfil do tipo (avisos para o Gestor, não bloqueia).
    'inserts' = intervalos (início, fim) na timeline final com algo fora do rosto (card, cena, tela, chat, P&B...)."""
    c = perfil.get("checagens", {})
    out = []
    cena = sum(r.get("cena_s", 0.0) for r in report) / max(total, 1e-6)
    memes = sum(r.get("memes", 0) for r in report)
    if "cena_share_min" in c and cena < c["cena_share_min"]:
        out.append(f"cena ilustrada em {cena:.0%} do tempo; o tipo {perfil['tipo']} pede no mínimo "
                   f"{c['cena_share_min']:.0%} (refs: 30-60%)")
    if "cena_share_max" in c and cena > c["cena_share_max"] + 1e-6:
        out.append(f"cena ilustrada em {cena:.0%} do tempo; o tipo {perfil['tipo']} aceita no máximo "
                   f"{c['cena_share_max']:.0%}")
    if "memes_min" in c and memes < c["memes_min"]:
        out.append(f"{memes} meme(s); o tipo {perfil['tipo']} pede pelo menos {c['memes_min']}")
    if "memes_max" in c and memes > c["memes_max"]:
        out.append(f"{memes} memes; o tipo {perfil['tipo']} aceita no máximo {c['memes_max']} (só nos picos)")
    if "meme_intervalo_medio_min_s" in c and memes and total / memes < c["meme_intervalo_medio_min_s"]:
        out.append(f"{memes} memes em {total:.0f} s (1 a cada {total / memes:.1f} s); o tipo {perfil['tipo']} pede "
                   f"no máximo 1 a cada {c['meme_intervalo_medio_min_s']} s em média")
    estaticas = [f for r in report for f in r.get("estaticas", [])]
    if "estatica_max" in c and len(estaticas) > c["estatica_max"]:  # cliente 2026-11-25: "no lugar da imagem coloca um gif"
        out.append(f"imagem estática em card ({', '.join(estaticas)}): troque por GIF animado que diga o mesmo que a fala")
    cheia = sum(r.get("tela_cheia", 0) for r in report)
    if "tela_cheia_min" in c and cheia < c["tela_cheia_min"]:
        out.append(f"{cheia} insert(s) em tela cheia; o tipo {perfil['tipo']} pede {c['tela_cheia_min']}-"
                   f"{c.get('tela_cheia_max', c['tela_cheia_min'])}")
    if "tela_cheia_max" in c and cheia > c["tela_cheia_max"]:
        out.append(f"{cheia} inserts em tela cheia; o tipo {perfil['tipo']} aceita no máximo {c['tela_cheia_max']}")
    # estudo de GIFs 2026-11-25 (examples	ipos\ESTUDO_GIFS.md)
    longos = [d for r in report for d in r.get("memes_dur", []) if d > c.get("meme_dur_max_s", 99)]
    if longos:
        out.append(f"{len(longos)} meme(s) com mais de {c['meme_dur_max_s']} s ({longos}); nas refs o meme dura ~1,2 s "
                   f"(p90 2,1 s): é pontuação, não cena")
    literais = sum(r.get("literais", 0) for r in report)
    if "literais_min_por_min" in c and literais / max(total / 60, 1e-6) < c["literais_min_por_min"]:
        out.append(f"{literais} insert(s) literal(is) em {total:.0f} s; as refs do tipo {perfil['tipo']} mostram "
                   f"~{c['literais_min_por_min']}+/min (foto, b-roll, GIF do que ele cita, 'funcao': 'literal')")
    if c.get("abre_com_flash") and report and not report[0].get("abre_com"):
        out.append("o vídeo não abre com flash branco nem caixa CHAT no quadro 0 (17 de 19 refs do Kasai abrem com flash)")
    if "insert_gap_max_s" in c:  # maior trecho só de rosto (sem nenhum insert cobrindo)
        cur, gap, at = 0.0, 0.0, 0.0
        for a, b in sorted(inserts) + [(total, total)]:
            if a - cur > gap:
                gap, at = a - cur, cur
            cur = max(cur, b)
        if gap > c["insert_gap_max_s"]:
            out.append(f"{gap:.1f} s só de rosto a partir de {at:.1f} s (máximo do tipo: {c['insert_gap_max_s']} s)")
    return out


def build_montage(s: Settings, job_id: str, roteiro_path: Path, out: Path, log: logging.Logger) -> dict:
    from ..stages.cut import _twitch_stream_url
    from ..state import JobState

    rot = json.loads(roteiro_path.read_text(encoding="utf-8"))
    spec0 = load_template(rot.get("template", "kasai_v1"))
    from ..stages.lab import normalize_tipo
    tipo = normalize_tipo(rot.get("tipo"))
    perfil = load_perfil(tipo)
    if rot.get("tipo") and perfil is None:
        log.warning("tipo %r sem perfil em templates/perfis/; edição pelo template puro", rot.get("tipo"))
    if perfil:  # o roteiro ainda pode sobrescrever (movimento, layout do trecho...)
        _merge(spec0, perfil.get("template", {}))
        log.info("perfil de edição: %s", tipo)
    if rot.get("movimento"):
        spec0["movimento"].update({k: v for k, v in rot["movimento"].items() if k != "regra_dna"})
    sfx_map = {**spec0.get("audio", {}).get("sfx_eventos", {}), **rot.get("sfx_eventos", {})}
    assets = s.assets_dir

    def asset(rel: str | None) -> Path | None:
        if not rel:
            return None
        p = Path(rel)
        return p if p.is_absolute() else assets / p

    st = JobState.load(s.jobs_dir / job_id)
    segs = load_transcript(s.jobs_dir / job_id)
    avisos = context_warnings(rot["trechos"], segs, parse_ts)  # frase cortada no meio etc. (Gestor confere)
    # referência a algo que ficou fora do vídeo / trecho que começa dependente depois de um salto (contexto.py)
    avisos += check_contexto(rot, segs, parse_ts)
    for a in avisos:
        log.warning("contexto: trecho %s %s: %s", a["ordem"], a["aviso"], a["detalhe"])
    corrections = load_corrections()
    work = out.parent / f"_work_{out.stem}"
    (work / "brutos").mkdir(parents=True, exist_ok=True)
    url = None
    pieces, report, sfx_abs, inserts_abs, words_abs = [], [], [], [], []
    t_acc = 0.0
    for t in rot["trechos"]:
        k = t["ordem"]
        ini, fim = parse_ts(t["inicio"]), parse_ts(t["fim"])
        offset = max(0.0, ini - 0.5)
        # cache pelo INTERVALO (não pela ordem): renumerar trechos reaproveitava o vídeo de outro momento
        raw = work / "brutos" / f"{k:02d}_{int(round(offset * 1000))}_{int(round(fim * 1000))}.mp4"
        if not raw.exists():
            if url is None:
                url, _ = _twitch_stream_url(s, st)
            subprocess.run([s.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{offset:.3f}", "-i", url,
                            "-t", f"{fim - offset + 1.0:.3f}", "-map", "0:v:0", "-map", "0:a:0", "-c:v", "libx264",
                            "-preset", "veryfast", "-crf", "16", "-c:a", "aac", "-b:a", "192k", str(raw)], check=True)
        info = ffprobe_info(raw)
        words = [w for w in clip_words(segs, offset, fim + 0.3)
                 if ini - offset - 0.05 <= w.start < fim - offset - 0.02]  # a palavra pertence a quem ela COMEÇA
        prev_end, next_start = _neighbors(segs, ini, fim)
        nominal = (ini - offset, fim - offset)
        hard_start = (prev_end - offset) if prev_end is not None else None
        hard_end = (next_start - offset) if next_start is not None else None
        rms = audio_rms_db(raw, s.ffmpeg)
        # alinhamento local (align.py): as bordas saem das palavras do PRÓPRIO bruto e da energia, não do VOD
        strict, cortadas, alinh = False, [], None
        if t.get("fala") and rot.get("alinhamento_local", True):
            loc = local_words(raw, s, log, s.ffmpeg)
            alinh = align(t["fala"], loc, window=nominal)
            if alinh and alinh["cobertura"] >= MIN_COBERTURA:
                i0, i1 = alinh["i0"], alinh["i1"]
                ws, we, hard_start, hard_end = energy_edges(loc, i0, i1, rms, clip_dur=info["dur"])
                # o roteiro pode travar a borda quando a fala é emendada e o Whisper marca a palavra vizinha
                # atrasada (sonserina refeito v2: "ai ai, mano | amor" sem pausa): 'fim_rigido'/'inicio_rigido'
                if t.get("fim_rigido"):
                    lim = fim - offset
                    we, hard_end = min(we, lim), min(hard_end if hard_end is not None else lim + 0.02, lim + 0.02)
                if t.get("inicio_rigido"):
                    lim = ini - offset
                    ws, hard_start = max(ws, lim), max(hard_start if hard_start is not None else lim - 0.02, lim - 0.02)
                words = loc[i0:i1 + 1]
                if alinh["cobertura"] >= MIN_COBERTURA_LEGENDA:  # texto da legenda = fala revisada do roteiro
                    words = caption_words(t["fala"], words)
                words[0] = Word(ws, max(words[0].end, ws + 0.05), words[0].text)
                words[-1] = Word(min(words[-1].start, we - 0.05), we, words[-1].text)
                nominal = (max(0.0, ws - 0.02), we + 0.02)
                strict, cortadas = True, alinh["antes"] + alinh["depois"]
                if hard_end is not None and (i1 + 1 >= len(loc) or hard_end < loc[i1 + 1].start - 0.03):
                    cortadas.append("(fala escondida na palavra esticada)")
                if cortadas:
                    log.warning("peça %d: palavras fora da fala cortadas: %s", k, cortadas)
            else:
                log.warning("peça %d: fala do roteiro não bate com o áudio (cobertura %s); bordas pelo VOD", k,
                            alinh["cobertura"] if alinh else 0)
        words = apply_corrections(words, corrections)
        spec = copy.deepcopy(spec0)
        if t.get("legenda_y"):  # ex.: layout com a tela embaixo -> legenda na divisa, sem cobrir as opções
            spec["legendas"]["posicao_y"] = float(t["legenda_y"])
        is_last = t is rot["trechos"][-1]
        plan = plan_clip(spec, words, info["dur"], seed=k, rms_db=rms,
                         hold_end=float(rot.get("fim_segura_s", 0.6)) if is_last else float(t.get("segura_fim_s", 0.0)),
                         nominal=nominal, hard_start=hard_start, hard_end=hard_end, strict_edges=strict)

        if is_last:  # final suave: a reação respira e o vídeo some (cliente: "sem um fim sendo cortado")
            plan.fade_out_s = float(rot.get("fim_fade_s", 0.45))

        def tl(ts: str) -> float:
            return _remap_near(parse_ts(ts) - offset, plan.segments)

        events: list[tuple[float, str]] = []
        for c in t.get("chat", []):
            a = tl(c["at"])
            plan.chats.append({"start": a, "end": min(plan.duration, a + float(c["dur"])), "text": c["text"]})
            events.append((a, c.get("sfx", "chat")))
        for w in t.get("wide", []):
            plan.wide.append((tl(w["de"]), tl(w["ate"])))
            events.append((plan.wide[-1][0], w.get("sfx", "plano_aberto")))
        for c in t.get("card", []):
            funcao = c.get("funcao") or ("meme" if "gifs" in str(c.get("imagem", "")).replace("\\", "/").split("/")
                                         else "literal")
            sfx_at = None
            hit = achar_palavra(plan.words, c["na_palavra"], int(c.get("ocorrencia", 1))) \
                if c.get("na_palavra") else None
            if hit:  # âncora na palavra REAL do vídeo final (estudo de GIFs 2026-11-25, ESTUDO_GIFS.md)
                ws, we = hit
                ant = float(c.get("antecipa_s", ANTECIPA[funcao]))
                start = max(0.0, ws - ant)
                end = start + float(c["dur_s"]) if c.get("dur_s") else (
                    tl(c["ate"]) if c.get("ate") else start + DUR_PADRAO[funcao])
                sfx_at = we + 0.05  # som de meme/impacto DEPOIS da palavra, nunca em cima (cliente 2026-11-25)
            else:
                if c.get("na_palavra"):
                    log.warning("peça %d: card %s: palavra %r não achada na fala; usando de/ate", k,
                                Path(str(c.get("imagem", "live"))).name, c["na_palavra"])
                start, end = tl(c["de"]), tl(c["ate"])
            card = {"start": start, "end": min(plan.duration, end), "w_px": c.get("w_px", 900),
                    "y": c.get("y", 0.33), "modo": c.get("modo", "card"), "anim": c.get("anim", "pop"),
                    "push_in": c.get("push_in", 0.08), "ajuste": c.get("ajuste"), "funcao": funcao}
            if c.get("imagem"):
                img = asset(c["imagem"])
                card.update(file=img, size=_img_size(img, s.ffprobe))
                quando = card["start"] if sfx_at is None or c.get("sfx_na_entrada") else max(card["start"], sfx_at)
                events.append((quando, c.get("sfx", "card_imagem"), c.get("sfx_max_s"), c.get("sfx_ganho")))
            else:
                card["crop"] = c["crop"]
                events.append((card["start"], c.get("sfx", "card_live")))
            plan.cards.append(card)
        for p in t.get("pb", []):
            plan.pb.append((tl(p["de"]), min(plan.duration, tl(p["ate"]))))
            events.append((plan.pb[-1][0], p.get("sfx", "pb")))
        for e in t.get("sfx", []):  # SFX avulsos (ex.: impacto na revelação, música-meme curta com max_s próprio)
            # 'apos_palavra': toca 0,05 s depois do FIM da palavra real (som de impacto nunca em cima da fala);
            # 'na_palavra': no início dela. Sem achar a palavra, usa 'at' (tempo do VOD).
            alvo = e.get("apos_palavra") or e.get("na_palavra")
            hit = achar_palavra(plan.words, alvo, int(e.get("ocorrencia", 1))) if alvo else None
            if alvo and not hit:
                log.warning("peça %d: SFX %s: palavra %r não achada; usando 'at'", k, Path(e["arquivo"]).name, alvo)
            at = (hit[1] + 0.05 if e.get("apos_palavra") else hit[0]) if hit else tl(e["at"])
            events.append((at, e["arquivo"], e.get("max_s"), e.get("ganho")))
        # --- DNA v3: cenas ilustradas, flashes, chuva, falas citadas, contexto ---
        for ci, c in enumerate(t.get("cenas", [])):
            a, b = tl(c["de"]), min(plan.duration, tl(c["ate"]))
            if b - a < 0.2:
                continue
            spec_c = copy.deepcopy(c)
            for el in spec_c.get("elementos", []):
                if el.get("na"):                       # tempo do VOD -> relativo à cena
                    el["t"] = max(0.0, tl(el["na"]) - a)
                if el.get("ate_na"):
                    el["ate"] = max(0.0, tl(el["ate_na"]) - a)
                if el.get("sfx"):
                    events.append((a + float(el.get("t", 0)), el["sfx"]))
            if c.get("sfx"):
                events.append((a, c["sfx"]))
            sc_file = work / f"cena_{k:02d}_{ci:02d}.mp4"
            render_scene(spec_c, b - a, sc_file, assets, s.ffmpeg)
            plan.scenes.append({"start": a, "end": b, "file": sc_file})
        for f in t.get("flash", []):
            hit = achar_palavra(plan.words, f["na_palavra"]) if isinstance(f, dict) and f.get("na_palavra") else None
            plan.flashes.append(hit[0] if hit else tl(f["at"] if isinstance(f, dict) else f))
            if isinstance(f, dict) and f.get("sfx"):
                events.append((plan.flashes[-1], f["sfx"]))
        for r in t.get("chuva", []):
            plan.rain.append((tl(r["de"]), min(plan.duration, tl(r["ate"]))))
            plan.pb.append(plan.rain[-1])
            if r.get("sfx"):
                events.append((plan.rain[-1][0], r["sfx"]))
        for sc in t.get("telas", []):  # tela ampliada (pergunta/opções) enquanto ele lê
            plan.screens.append({"start": tl(sc["de"]), "end": min(plan.duration, tl(sc["ate"])), "crop": sc["crop"],
                                 "y": sc.get("y", 0.52), "cam": sc.get("cam", True)})
            if sc.get("sfx"):
                events.append((plan.screens[-1]["start"], sc["sfx"]))
        for q in t.get("aspas", []):
            qa, qb = tl(q["de"]), tl(q["ate"])
            plan.quoted |= {i for i, w in enumerate(plan.words) if qa - 0.05 <= w.start < qb}
        if k == rot["trechos"][0]["ordem"] and rot.get("contexto_tela"):
            plan.context_text = rot["contexto_tela"]
        # sem zoom enquanto há card/plano aberto (eles já são a mudança de plano)
        busy = (plan.wide + [(c["start"], c["end"]) for c in plan.cards] + [(c["start"], c["end"]) for c in plan.scenes]
                + [(c["start"], c["end"]) for c in plan.screens])
        plan.zooms = clip_zooms(plan.zooms, busy)
        words_abs += [(t_acc + w.start, t_acc + w.end, w.text.strip(), k, i == len(plan.words) - 1)
                      for i, w in enumerate(plan.words)]
        for ev in events:  # (t, chave|arquivo[, max_s próprio, ganho próprio])
            at, key = ev[0], ev[1]
            if not key:  # "sfx": null no roteiro = insert mudo (estudo: só ~1 em 4 inserts das refs tem som)
                continue
            mx = ev[2] if len(ev) > 2 and ev[2] else float(spec0.get("audio", {}).get("sfx_max_s", 1.2))
            f = asset(sfx_map.get(key, key if "." in key else None))
            if f and f.exists():
                sfx_abs.append({"t": t_acc + at, "arquivo": f, "volume": float(sfx_map.get(f"{key}_volume", 0.55)),
                                "max_s": float(mx), "ganho_evento": float(ev[3]) if len(ev) > 3 and ev[3] else 1.0})

        cam = tuple(t["cam"]) if t.get("cam") else detect_facecam(raw, info["dur"], s.ffmpeg)  # roteiro pode fixar a caixa
        for sc in plan.screens:  # a câmera pequena da tela ampliada vem da janela detectada
            sc["cam"] = list(cam) if (sc.get("cam") is True and cam) else (sc["cam"] if isinstance(sc.get("cam"), list) else None)
        face_x = None
        lay = spec["layout"]
        if t.get("layout"):  # o Editor pode fixar o layout do trecho (ex.: conteúdo + cam flutuante)
            lay.update({k2: v for k2, v in t["layout"].items() if k2 != "regra_dna"})
        elif (cam is not None and lay.get("modo") == "tela_cheia_rosto"
              and cam[3] / info["h"] < float(lay.get("cam_min_altura_para_tela_cheia", 0.45))):
            lay["modo"] = rot.get("layout_cam_pequena", "cam_ampliada")
        elif cam is None:
            face_x = detect_face_center_x(raw, info["dur"], s.ffmpeg)
        if lay.get("modo") == "split_tela_cam":
            plan.zooms = []  # o zoom cortaria as opções da tela
        # câmera que segue o rosto (cliente 2026-11-24): a cabeça não sai do quadro quando ele se mexe
        if rot.get("seguir_rosto", lay.get("seguir_rosto", False)) and lay["modo"] in ("cam_ampliada",
                                                                                        "tela_cheia_rosto"):
            if cam:  # sem o fio da moldura roxa da live na borda
                ins = max(4, int(0.015 * min(cam[2], cam[3])))
                box = (cam[0] + ins, cam[1] + ins, cam[2] - 2 * ins, cam[3] - 2 * ins)
            else:
                box = (0, 0, info["w"], info["h"])
            box = (box[0], box[1], box[2] - box[2] % 2, box[3] - box[3] % 2)
            tr_file = raw.with_suffix(f".rosto3_{'_'.join(str(v) for v in box)}.json")  # rosto3: olhos e nariz
            if tr_file.exists():
                plan.face_track = json.loads(tr_file.read_text(encoding="utf-8"))
            else:
                plan.face_track = track_face(raw, box, s.ffmpeg)
                if plan.face_track:
                    write_json_atomic(tr_file, plan.face_track)
            if plan.face_track is None:
                log.warning("peça %d: rosto não encontrado; enquadramento fixo", k)
            else:
                # câmera pequena = rosto já grande no zoom 1: o punch-in para quando o rosto ocupa
                # 'rosto_max_largura' do quadro, e desce mais no plano em que ele chega perto da câmera
                fz = fit_zooms(plan.face_track, plan.segments, plan.zooms,
                               [float(x) for x in spec.get("movimento", {}).get("niveis", [])],
                               CamParams.from_layout(lay), plan.duration)
                plan.zooms = fz["punch"]
                plan.face_track.update(planos=fz["planos"], zoom_base=fz["base"], zoom_max=fz["teto"])
        # SFX de UI/game nos punch-ins (análise de áudio das refs, 2026-11-24: REF03, só rosto, tem um som a cada
        # ~4 s nos cortes de zoom; kit do editor = pasta sfx/geral). Baixinho, alternando, longe de outros SFX.
        zl = [asset(x) for x in sfx_map.get("zoom_lista", [])]
        zl = [x for x in zl if x and x.exists()]
        if zl:
            gap = float(sfx_map.get("zoom_intervalo_min_s", 2.5))
            taken = [e["t"] for e in sfx_abs]
            last = -99.0
            for zi, (za, _zb, zs) in enumerate(plan.zooms):
                tz = t_acc + za
                if zs > 1.04 and tz - last >= gap and all(abs(tz - x) > 0.7 for x in taken):
                    sfx_abs.append({"t": tz, "arquivo": zl[(k + zi) % len(zl)],
                                    "volume": float(sfx_map.get("zoom_volume", 0.35)), "max_s": 0.6, "ganho_evento":
                                    float(sfx_map.get("zoom_ganho", 0.7))})
                    last = tz
        piece = work / f"peca_{k:02d}.mp4"
        log.info("montagem %d/%d: %s-%s %s (%.1fs, %d zooms, chat %d, cards %d, plano aberto %d, P&B %d)",
                 k, len(rot["trechos"]), t["inicio"], t["fim"], lay["modo"], plan.duration, len(plan.zooms),
                 len(plan.chats), len(plan.cards), len(plan.wide), len(plan.pb))
        render(raw, plan, spec, cam if lay["modo"] != "tela_cheia_rosto" else None, face_x, piece,
               work / f"w{k:02d}", log, s.ffmpeg, s.assets_dir / "fontes")
        real = ffprobe_info(piece)["dur"]
        drift = av_drift_ms(piece, s.ffprobe)
        if abs(drift) > 40:
            log.warning("peça %d: áudio e vídeo diferem %.0f ms", k, drift)
        pieces.append(piece)
        report.append({"ordem": k, "inicio": t["inicio"], "fim": t["fim"], "layout": lay["modo"],
                       "duracao_s": round(real, 2), "zooms": len(plan.zooms),
                       "chat": [c["text"] for c in plan.chats], "cards": len(plan.cards),
                       "plano_aberto": len(plan.wide), "pb": len(plan.pb), "cenas": len(plan.scenes),
                       "flashes": len(plan.flashes), "segmentos": len(plan.segments), "sincronia_ms": drift,
                       "rosto_seguido": plan.face_track.get("detectado") if plan.face_track else None,
                       "rosto_fora_do_quadro": plan.face_track.get("enquadramento_fora") if plan.face_track else None,
                       "zoom_base": plan.face_track.get("zoom_base") if plan.face_track else None,
                       "alinhamento": alinh["cobertura"] if alinh else None, "palavras_cortadas": cortadas,
                       "sfx": [e[1] for e in events],
                       "cena_s": round(sum(c["end"] - c["start"] for c in plan.scenes), 2),
                       "memes": sum(1 for c in plan.cards if c.get("file") and c.get("funcao", "meme") == "meme"
                                    and "gifs" in Path(c["file"]).parts),
                       "memes_dur": [round(c["end"] - c["start"], 2) for c in plan.cards
                                     if c.get("file") and c.get("funcao", "meme") == "meme"],
                       "literais": sum(1 for c in plan.cards if c.get("funcao") == "literal"),
                       "abre_com": ("flash" if any(f <= 0.3 for f in plan.flashes) else
                                    "chat" if any(c["start"] <= 0.3 for c in plan.chats) else None),
                       "tela_cheia": sum(1 for c in plan.cards if c.get("file") and c.get("modo") == "tela_cheia"),
                       "estaticas": [Path(c["file"]).name for c in plan.cards
                                     if c.get("file") and Path(c["file"]).suffix.lower() not in ANIMADOS]})
        inserts_abs += [(t_acc + a, t_acc + b) for a, b in
                        ([(c["start"], c["end"]) for c in plan.cards + plan.scenes + plan.screens + plan.chats]
                         + list(plan.wide) + list(plan.pb))]
        t_acc += real
    # junta re-codificando (concat filter): o concat -c copy acumulava a sobra do AAC de cada peça (dessincronia)
    merged = work / "junto.mp4"
    ins = [x for p in pieces for x in ("-i", str(p))]
    norm = ";".join(f"[{i}:v]setsar=1,fps=30,format=yuv420p[nv{i}];"
                    f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[na{i}]" for i in range(len(pieces)))
    cf = norm + ";" + "".join(f"[nv{i}][na{i}]" for i in range(len(pieces))) + f"concat=n={len(pieces)}:v=1:a=1[v][a]"
    subprocess.run([s.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *ins, "-filter_complex", cf,
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-r", "30",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(merged)], check=True)
    t_acc = ffprobe_info(merged)["dur"]
    # trocas de trecho contadas pelas durações reais das peças
    report_durs = [ffprobe_info(p)["dur"] for p in pieces]
    for r, d in zip(report, report_durs):
        r["duracao_s"] = round(d, 3)
    # whoosh nas trocas de trecho (refs: 14-27% dos cortes têm SFX), alternando sons, sem colar em outro SFX
    trans = [asset(x) for x in sfx_map.get("transicao_lista", [])] or [asset(sfx_map.get("plano_aberto"))]
    trans = [x for x in trans if x and x.exists()]
    acc, tvol = 0.0, float(sfx_map.get("transicao_volume", 0.35))
    for i, r in enumerate(report[:-1]):
        acc += r["duracao_s"]
        if trans and not any(abs(e["t"] - acc) < 0.35 for e in sfx_abs):
            sfx_abs.append({"t": max(0.0, acc - 0.12), "arquivo": trans[i % len(trans)], "volume": tvol,
                            "transicao": True})
    swaps = dedupe_sfx(sfx_abs, s.assets_dir / "catalogo_sfx.json")
    gain = float(rot.get("sfx_ganho", spec0.get("audio", {}).get("sfx_ganho", 1.0)))  # ajuste geral do cliente
    for e in sfx_abs:
        e["ganho"] = gain * float(e.get("ganho_evento", 1.0))
        e["abaixo_db"] = float(spec0.get("audio", {}).get("sfx_abaixo_da_voz_db", 10))
    music = rot.get("musica")
    if isinstance(music, list):  # trilhas por bloco de trechos (refs trocam a trilha quando muda o clima)
        starts, acc2 = {}, 0.0
        for r, d in zip(report, report_durs):
            starts[r["ordem"]] = (acc2, acc2 + d)
            acc2 += d
        segs_m = []
        for m in music:
            a_ = starts[m["de_ordem"]][0]
            b_ = starts[m.get("ate_ordem", m["de_ordem"])][1]
            segs_m.append({**m, "arquivo": asset(m["arquivo"]), "t0": round(a_, 3), "t1": round(b_, 3)})
        music = {"segmentos": segs_m, "abaixo_da_voz_db": float(rot.get("musica_abaixo_da_voz_db", spec0.get("audio", {}).get("musica_abaixo_da_voz_db", 16)))}
    elif music:
        music = {**music, "arquivo": asset(music["arquivo"])}
    mix_audio(s, merged, out, t_acc, music, sfx_abs, float(spec0.get("render", {}).get("lufs", -14)))
    avisos_sfx = check_sfx_fala(sfx_abs, words_abs, s.ffprobe)
    escuta = None
    if rot.get("escuta_final", True):  # transcreve o vídeo pronto e compara com as falas (escuta.py)
        try:
            from .escuta import escuta_final
            escuta = escuta_final(out, rot["trechos"], report_durs, s, log, s.ffmpeg)
            for x in escuta["faltando"]:  # palavra sumida perto de SFX = provável SFX em cima da fala
                perto = [Path(e["arquivo"]).name for e in sfx_abs if -0.8 <= x["t"] - e["t"] <= 0.8]
                if perto:
                    x["sfx_perto"] = perto
        except Exception as e:  # noqa: BLE001 - a escuta é conferência, não pode derrubar o render
            log.warning("escuta final falhou: %s", e)
    rel = {"titulo": rot.get("titulo"), "arquivo": out.name, "duracao_s": round(t_acc, 2),
           "avisos_sfx": avisos_sfx, "escuta_final": escuta, "saltos": saltos(rot, parse_ts),
           "musica": json.loads(json.dumps(music, default=str)) if music else None,
           "sfx": len(sfx_abs), "sfx_trocados_por_repeticao": swaps, "avisos_contexto": avisos,
           "tipo": tipo, "avisos_perfil": check_perfil(perfil, report, inserts_abs, t_acc) if perfil else [],
           "sincronia_final_ms": av_drift_ms(out, s.ffprobe),
           "sfx_lista": [{"t": round(e["t"], 2), "arquivo": Path(e["arquivo"]).name} for e in sfx_abs],
           "pecas": report}
    write_json_atomic(out.with_name(out.stem + ".roteiro.json"), rel)
    return rel


if __name__ == "__main__":  # python -m worker.render.montage <job_id> <roteiro.json> <saida.mp4>
    import sys

    from ..config import load_settings

    if len(sys.argv) != 4:
        sys.exit("uso: python -m worker.render.montage <job_id> <roteiro.json> <saida.mp4>")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    rel = build_montage(load_settings(), sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]),
                        logging.getLogger("montagem"))
    print(json.dumps({k: rel[k] for k in ("arquivo", "duracao_s", "sincronia_final_ms")}, ensure_ascii=False))
    for pc in rel["pecas"]:
        print(f"  peça {pc['ordem']:>2}: {pc['duracao_s']:>5.2f}s zooms={pc['zooms']} "
              f"rosto_fora={pc.get('rosto_fora_do_quadro')} sincronia={pc['sincronia_ms']}ms"
              + (f" cortadas={pc['palavras_cortadas']}" if pc.get("palavras_cortadas") else ""))
    for a in rel.get("avisos_perfil", []):
        print(f"  AVISO perfil ({rel.get('tipo')}): {a}")
    for a in rel.get("avisos_contexto", []):
        print(f"  AVISO trecho {a['ordem']}: {a['aviso']}: {a['detalhe']}")
    for a in rel.get("avisos_sfx", []):
        print(f"  AVISO som: {a}")
    if rel.get("escuta_final"):
        from .escuta import resumo
        for linha in resumo(rel["escuta_final"]):
            print(f"  ESCUTA {linha}")
