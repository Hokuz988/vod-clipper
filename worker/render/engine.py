"""Motor de render: clipe 16:9 + palavras com tempo + especificação de estilo -> vertical 1080x1920.

A especificação (spec) é um dict derivado do DNA (templates/<nome>.json). Nada de estilo é fixo aqui.
Etapas: remover silêncios -> layout 9:16 -> punch-ins -> overlays (imagens) -> legendas ASS -> áudio
(voz + SFX + música) -> loudnorm -> H.264.
"""
from __future__ import annotations

import json
import logging
import math
import os
import random
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

W, H = 1080, 1920


def _pop_scale(t0: float) -> str:
    """Escala do pop com overshoot (igual à cena ilustrada): 0,55 -> 1,10 em 0,12 s -> 1,0 em 0,20 s."""
    u = f"(t-{t0:.3f})"
    return (f"if(lt({u},0),0.55,if(lt({u},0.12),0.55+0.55*{u}/0.12,"
            f"if(lt({u},0.20),1.10-0.10*({u}-0.12)/0.08,1)))")


@dataclass
class Word:
    start: float
    end: float
    text: str


@dataclass
class Plan:
    """Tudo que o ffmpeg precisa, já na timeline final (após remover silêncios)."""
    segments: list[tuple[float, float]]
    words: list[Word]
    duration: float
    zooms: list[tuple[float, float, float]] = field(default_factory=list)       # (ini, fim, escala)
    overlays: list[dict] = field(default_factory=list)                          # {file, start, end, x, y, w}
    sfx: list[dict] = field(default_factory=list)                               # {file, at, volume}
    music: dict | None = None                                                   # {file, volume, offset}
    highlights: set[int] = field(default_factory=set)                           # índices de palavras
    # --- gráficos do DNA (tempos na timeline final) ---
    wide: list[tuple[float, float]] = field(default_factory=list)       # plano aberto: a live inteira na tela
    cards: list[dict] = field(default_factory=list)     # {start,end,crop:[x,y,w,h] da fonte, w_px, y (0-1)}
    chats: list[dict] = field(default_factory=list)     # {start,end,text}: caixa "CHAT:" digitando
    pb: list[tuple[float, float]] = field(default_factory=list)         # preto e branco (punchline)
    # --- DNA v3 (REF_CLAUDE_TESTE + REF03) ---
    scenes: list[dict] = field(default_factory=list)    # {start,end,file}: cena ilustrada pré-renderizada 1080x1920
    flashes: list[float] = field(default_factory=list)  # flash branco (fade do branco em ~0,3 s)
    rain: list[tuple[float, float]] = field(default_factory=list)       # chuva por cima (pb_chuva)
    quoted: set[int] = field(default_factory=set)       # palavras de fala citada (legenda roxa)
    context_text: str = ""                              # 1 linha de contexto nos 2 primeiros segundos
    fade_out_s: float = 0.0                             # final suave: vídeo e áudio somem
    screens: list[dict] = field(default_factory=list)   # {start,end,crop:[x,y,w,h],cam:[x,y,w,h]|None}: tela ampliada
    face_track: dict | None = None                      # facecam.track_face (tempos do clipe bruto): câmera segue o rosto


# ---------------------------------------------------------------- silêncio --
def audio_rms_db(clip: Path, ffmpeg: str = "ffmpeg", hop: float = 0.05):
    """Volume (dBFS) a cada 'hop' s do áudio do clipe."""
    import numpy as np

    cp = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(clip), "-ac", "1", "-ar", "16000",
                         "-f", "s16le", "-"], capture_output=True, check=True)
    x = np.frombuffer(cp.stdout, np.int16).astype(np.float32) / 32768.0
    n = int(16000 * hop)
    frames = x[: len(x) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-5)


def is_reaction(rms_db, a: float, b: float, voice_db: float, hop: float = 0.05, margin: float = 14.0,
                frac: float = 0.35) -> bool:
    """A pausa tem som alto (risada, grito, reação)? Então não é silêncio."""
    if rms_db is None or b <= a:
        return False
    seg = rms_db[int(a / hop): max(int(a / hop) + 1, int(b / hop))]
    return seg.size > 0 and float((seg > voice_db - margin).mean()) >= frac


def keep_segments(words: list[Word], clip_dur: float, max_gap: float, breath: float,
                  head: float = 0.15, tail: float = 0.35, rms_db=None,
                  hard_start: float | None = None, hard_end: float | None = None,
                  word_tail: float = 0.05) -> list[tuple[float, float]]:
    """Trechos a manter: corta pausas > max_gap entre palavras (deixando 'breath'), mas NUNCA corta pausa
    com som alto (risada/reação, regra do Editor). O fim se estende enquanto houver reação.

    hard_start/hard_end: fim da palavra anterior / início da próxima palavra que NÃO são do trecho.
    A extensão nunca passa deles (senão o trecho leva junto pedaço da frase vizinha = palavra repetida)."""
    import numpy as np

    if not words:
        return [(0.0, clip_dur)]
    limit_end = min(clip_dur, hard_end - 0.04) if hard_end is not None else clip_dur
    voice_db = None
    if rms_db is not None and len(rms_db):
        idx = [int(w.start / 0.05) for w in words if int(w.start / 0.05) < len(rms_db)]
        voice_db = float(np.median(rms_db[idx])) if idx else None
    first = max(0.0, words[0].start - head)
    if hard_start is not None:
        first = max(first, hard_start + 0.03)
    segs: list[list[float]] = [[min(first, words[0].start), words[0].end]]
    for a, b in zip(words, words[1:]):
        gap = b.start - a.end
        if gap > max_gap and not (voice_db is not None and is_reaction(rms_db, a.end, b.start, voice_db)):
            # word_tail: margem depois do fim da palavra (o Whisper marca o fim cedo; regra do cliente 0,10-0,15 s)
            segs[-1][1] = min(b.start, a.end + max(breath / 2, word_tail))
            segs.append([max(segs[-1][1], b.start - breath / 2), b.end])
        else:
            segs[-1][1] = b.end
    end = min(words[-1].end + tail, limit_end)
    if voice_db is not None:  # reação final (risada depois da última palavra) fica, até a próxima fala
        while end < limit_end and is_reaction(rms_db, end, min(limit_end, end + 0.5), voice_db):
            end = min(limit_end, end + 0.5)
    segs[-1][1] = max(min(limit_end, words[-1].end + word_tail), min(limit_end, end))
    if voice_db is not None:
        # o Whisper marca o fim da palavra cedo: estende cada fim enquanto ainda há voz no áudio (até +0,3 s),
        # sem invadir a palavra seguinte. Corrige "tá cortando as falas do nada" (cliente, 2026-11-23).
        starts = [w.start for w in words]
        for s_ in segs:
            nxt = min((x for x in starts if x > s_[1] + 0.01), default=limit_end + 0.04)
            lim = min(limit_end, nxt - 0.03, s_[1] + 0.3)
            i = int(s_[1] / 0.05)
            while s_[1] < lim and i < len(rms_db) and rms_db[i] > voice_db - 14:
                s_[1] = min(lim, s_[1] + 0.05)
                i += 1
        for x, y in zip(segs, segs[1:]):  # se encostou no próximo, funde
            if x[1] >= y[0]:
                y[0] = x[0]
                x[1] = x[0]
    return [(round(a, 3), round(b, 3)) for a, b in segs if b - a > 0.05]


def keep_segments_energy(words: list[Word], clip_dur: float, max_gap: float, rms_db,
                         hard_start: float | None = None, hard_end: float | None = None, hop: float = 0.05,
                         keep_after: float = 0.15, keep_before: float = 0.10, min_silence: float = 0.15,
                         reach: float = 1.0, hold_end: float = 0.0,
                         nominal: tuple[float, float] | None = None,
                         strict_end: bool = False) -> list[tuple[float, float]]:
    """Cortes pela ENERGIA REAL da voz (DNA v3). Cliente, 2026-11-23: "cortes abruptos nas falas", "fim cortado".

    O Whisper erra o tempo das palavras depois de pausas em até ~0,7 s, então ele NÃO decide onde cortar:
    - bordas do trecho: a partir do início/fim nominal (roteiro) procura a pausa real mais próxima (>= min_silence);
      se estiver no meio da fala, estende até essa pausa (até 'reach' s). Se não houver pausa (frase emendada na
      vizinha), corta rente à palavra, sem levar pedaço da fala vizinha;
    - dentro do trecho: só corta silêncios reais > max_gap, deixando keep_after depois e keep_before antes da voz;
    - hold_end: segura o fim (final do vídeo respira);
    - strict_end: 'hard_end' veio do alinhamento local (align.py), então é o início REAL da próxima palavra: o fim
      (com o respiro) nunca passa dele. Sem isso, se a palavra seguinte começasse suave (sem energia exatamente em
      hard_end), o corte passava por cima dela (sonserina v2: "amado... confiável")."""
    import numpy as np

    n = len(rms_db)
    if n == 0 or not words:
        return [(0.0, clip_dur)]

    def fr(x: float) -> int:
        return max(0, min(n - 1, int(x / hop)))

    w0, w1 = words[0].start, words[-1].end
    if nominal:
        w0, w1 = max(w0, nominal[0]), min(w1, nominal[1])
    body = rms_db[fr(w0):fr(w1) + 1]
    voice = float(np.percentile(body, 75)) if len(body) else -20.0
    floor = float(np.percentile(rms_db, 10))
    thr = max(voice - 18.0, floor + 6.0)
    act = np.array(rms_db > thr)
    for i in range(1, n - 1):  # buracos de 1 quadro (consoantes) contam como voz
        if not act[i] and act[i - 1] and act[i + 1]:
            act[i] = True
    k_sil = max(1, int(round(min_silence / hop)))

    def silent_run_at(i: int) -> bool:
        return i + k_sil <= n and not act[i:i + k_sil].any()

    # ---- fim: pausa real depois da última fala
    e = fr(w1)
    end = None
    for i in range(e, min(n, e + int(reach / hop) + 1)):
        if silent_run_at(i):
            end = i * hop + keep_after
            break
    if end is None:  # sem pausa: fala emendada -> rente à palavra
        end = w1 + 0.06
    if hard_end is not None and end > hard_end - 0.04 and (strict_end or act[fr(hard_end - 0.04)]):
        end = max(w1 + 0.04, hard_end - 0.04)
    end = min(clip_dur, end + hold_end)
    if strict_end and hard_end is not None:  # nunca passa do início da próxima palavra
        end = min(end, max(w1 + 0.04, hard_end - 0.04), hard_end - 0.005)
    # ---- início: pausa real antes da primeira fala
    s0 = fr(w0)
    start = None
    for i in range(s0, max(-1, s0 - int(reach / hop) - 1), -1):
        if i - k_sil + 1 >= 0 and not act[i - k_sil + 1:i + 1].any():
            start = (i + 1) * hop - keep_before
            break
    if start is None:
        start = w0 - 0.04
    start = max(0.0, start, (hard_start + 0.03) if hard_start is not None else 0.0)
    # ---- silêncios internos longos
    out: list[tuple[float, float]] = []
    cur = start
    i, last = fr(start), fr(end)
    while i <= last:
        if act[i]:
            i += 1
            continue
        j = i
        while j <= last and not act[j]:
            j += 1
        run_s, run_e = i * hop, j * hop
        if run_e - run_s > max_gap and run_s > cur + 0.1 and run_e < end - 0.1:
            out.append((cur, run_s + keep_after))
            cur = run_e - keep_before
        i = j
    out.append((cur, end))
    return [(round(x, 3), round(y, 3)) for x, y in out if y - x > 0.05]


def zooms_on_cuts(zooms: list[tuple[float, float, float]], cuts: list[float], levels: list[float],
                  duration: float, min_len: float = 0.25) -> list[tuple[float, float, float]]:
    """Troca o enquadramento EXATAMENTE em cada corte de silêncio: o pulo do rosto vira punch-in intencional
    (REF03), em vez de um 'pulo' estranho no mesmo enquadramento."""
    def s_at(t: float) -> float:
        for a, b, s in zooms:
            if a <= t < b:
                return s
        return 1.0

    cuts_r = {round(c, 3) for c in cuts if 0 < c < duration}
    bps = sorted({0.0, round(duration, 3)} | {round(z[0], 3) for z in zooms} | {round(z[1], 3) for z in zooms}
                 | cuts_r)
    iv = [[bps[i], bps[i + 1], s_at((bps[i] + bps[i + 1]) / 2)] for i in range(len(bps) - 1)
          if bps[i + 1] - bps[i] > 1e-6]
    for i in range(1, len(iv)):
        if iv[i][0] in cuts_r and abs(iv[i][2] - iv[i - 1][2]) < 0.03 and iv[i][1] - iv[i][0] >= min_len:
            cand = [lv for lv in levels if abs(lv - iv[i - 1][2]) > 0.05] or levels
            new = cand[i % len(cand)]
            orig, j = iv[i][2], i
            while j < len(iv) and abs(iv[j][2] - orig) < 0.03 and (j == i or iv[j][0] not in cuts_r):
                iv[j][2] = new
                j += 1
    out: list[list[float]] = []
    for a, b, s in iv:
        if out and abs(out[-1][2] - s) < 0.001 and abs(out[-1][1] - a) < 1e-6:
            out[-1][1] = b
        else:
            out.append([a, b, s])
    return [(round(a, 3), round(b, 3), round(s, 2)) for a, b, s in out if s > 1.001]


def remap(t: float, segs: list[tuple[float, float]]) -> float | None:
    acc = 0.0
    for a, b in segs:
        if a <= t <= b:
            return acc + (t - a)
        acc += b - a
    return None


def remap_words(words: list[Word], segs: list[tuple[float, float]]) -> list[Word]:
    out = []
    for w in words:
        s, e = remap(w.start, segs), remap(w.end, segs)
        if s is None:
            continue
        out.append(Word(s, e if e is not None else s + max(0.08, w.end - w.start), w.text))
    return out


# ---------------------------------------------------------------- legendas --
def _ass_color(hex_rgb: str, alpha: int = 0) -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ass_c(hex_rgb: str) -> str:
    """Cor para override inline (\c): &HBBGGRR&"""
    h = hex_rgb.lstrip("#")
    return f"&H{h[4:6]}{h[2:4]}{h[0:2]}&".upper()


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs % 360000 // 6000:02d}:{cs % 6000 // 100:02d}.{cs % 100:02d}"


def group_words(words: list[Word], per_screen: int, max_chars: int = 18) -> list[list[int]]:
    """Agrupa índices de palavras em blocos de até per_screen palavras (quebra em pausa/pontuação)."""
    groups: list[list[int]] = []
    cur: list[int] = []
    for i, w in enumerate(words):
        txt = w.text.strip()
        if cur:
            prev = words[cur[-1]]
            chars = sum(len(words[j].text.strip()) + 1 for j in cur) + len(txt)
            if (len(cur) >= per_screen or chars > max_chars or w.start - prev.end > 0.35
                    or prev.text.strip()[-1:] in ".!?,"):
                groups.append(cur)
                cur = []
        cur.append(i)
    if cur:
        groups.append(cur)
    return groups


def build_ass(words: list[Word], highlights: set[int], cap: dict, duration: float,
              quoted: set[int] | None = None) -> str:
    font = cap.get("fonte", "Arial Black")
    size = int(cap.get("tamanho_px", 92))
    primary = _ass_color(cap.get("cor", "#FFFFFF"))
    outline_c = _ass_color(cap.get("cor_contorno", "#000000"))
    shadow_c = _ass_color(cap.get("cor_sombra", "#000000"), int(cap.get("sombra_alpha", 96)))
    outline = float(cap.get("contorno_px", 7))
    shadow = float(cap.get("sombra_px", 0))
    margin_v = int(H * (1 - float(cap.get("posicao_y", 0.62)))) - size // 2
    bold = -1 if cap.get("negrito", True) else 0
    hl = cap.get("cor_destaque")  # None = palavra de destaque só fica MAIOR (sem cor)
    hl_ass = _ass_c(hl) if hl else ""
    if not hl and not cap.get("destaque_por_escala"):
        highlights = set()
    future = _ass_c(cap.get("cor_futura", "#8A8A8A"))  # karaokê: palavras ainda não ditas
    upper = cap.get("caixa_alta", True)
    anim = cap.get("animacao", "pop")
    per = int(cap.get("palavras_por_tela", 3))
    hl_scale = int(cap.get("escala_destaque", 115))
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Cap,{font},{size},{primary},{primary},{outline_c},{shadow_c},{bold},0,0,0,100,100,"
        f"{cap.get('espacamento', 0)},0,1,{outline},{shadow},2,60,60,{max(0, margin_v)},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    groups = group_words(words, per, int(cap.get("max_caracteres", 18)))
    lead = float(cap.get("antecipar_s", 0.12))  # legenda entra um pouco antes da fala
    anim_ms = int(cap.get("animacao_ms", 80))

    def bstart(k: int) -> float:
        return max(0.0, words[groups[k][0]].start - lead)

    for gi, g in enumerate(groups):
        start = bstart(gi)
        nxt = bstart(gi + 1) if gi + 1 < len(groups) else duration
        end = min(max(words[g[-1]].end, start + 0.3), nxt)
        if anim == "karaoke":
            # bloco inteiro na tela; a palavra já dita fica branca, as próximas em cinza (vídeo de teste)
            for k, idx in enumerate(g):
                ws = start if k == 0 else max(start, words[idx].start - lead)
                we = max(start, words[g[k + 1]].start - lead) if k + 1 < len(g) else end
                if we - ws < 0.02:
                    continue
                parts = []
                for j in g:
                    p = _fmt(words[j].text, upper, j in highlights, hl_ass, hl_scale)
                    parts.append(p if j <= idx else f"{{\\c{future}}}{p}{{\\c&HFFFFFF&}}")
                pop = f"{{\\fscx85\\fscy85\\t(0,{anim_ms},\\fscx100\\fscy100)}}" if k == 0 else ""
                lines.append(f"Dialogue: 0,{_ass_time(ws)},{_ass_time(we)},Cap,,0,0,0,,{pop}{_join(parts)}")
        elif anim == "palavra_por_palavra":
            # cada palavra aparece no seu tempo, as anteriores do bloco ficam
            for k, idx in enumerate(g):
                ws = words[idx].start
                we = words[g[k + 1]].start if k + 1 < len(g) else end
                txt = _join(_fmt(words[j].text, upper, j in highlights, hl_ass, hl_scale) for j in g[:k + 1])
                pop = "{\\fscx85\\fscy85\\t(0,70,\\fscx100\\fscy100)}" if k == 0 else ""
                lines.append(f"Dialogue: 0,{_ass_time(ws)},{_ass_time(max(we, ws + 0.05))},Cap,,0,0,0,,{pop}{txt}")
        else:
            q = _ass_c(cap.get("cor_fala_citada", "#C77DFF"))
            txt = _join((f"{{\\c{q}}}" + _fmt(words[j].text, upper, j in highlights, hl_ass, hl_scale)
                         + "{\\c&HFFFFFF&}") if quoted and j in quoted else
                        _fmt(words[j].text, upper, j in highlights, hl_ass, hl_scale) for j in g)
            fx = f"{{\\fscx80\\fscy80\\t(0,{anim_ms},\\fscx100\\fscy100)}}" if anim == "pop" else ""
            lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Cap,,0,0,0,,{fx}{txt}")
    return head + "\n".join(lines) + "\n"


def chat_events(chats: list[dict], gfx: dict) -> str:
    """Caixa 'CHAT:' (DNA graficos.caixa_chat): caixa cinza-escura semitransparente, rótulo vermelho,
    texto branco em fonte arredondada bold, digitando letra a letra. Estilo + eventos ASS."""
    font = gfx.get("chat_fonte", "Nunito ExtraBold")
    size = int(gfx.get("chat_tamanho_px", 56))
    box = _ass_color(gfx.get("chat_caixa_cor", "#2A2A2A"), int(gfx.get("chat_caixa_alpha", 0x33)))
    red = _ass_c(gfx.get("chat_rotulo_cor", "#E0141E"))
    margin_v = int(H * float(gfx.get("chat_y_topo", 0.28)))
    style = (f"Style: Chat,{font},{size},&H00FFFFFF,&H00FFFFFF,{box},{box},-1,0,0,0,100,100,0,0,3,34,0,8,"
             f"90,90,{margin_v},1\n")
    ev = []
    cps = float(gfx.get("chat_letras_por_s", 32))
    for c in chats:
        msg = re.sub(r"[{}\\]", "", str(c["text"]).strip())
        a, b = float(c["start"]), float(c["end"])
        step = 1.0 / cps
        n = len(msg)
        for k in range(1, n + 1):
            s = a + (k - 1) * step
            if s >= b:
                break
            e = b if k == n else min(b, a + k * step)
            ev.append(f"Dialogue: 5,{_ass_time(s)},{_ass_time(e)},Chat,,0,0,0,,"
                      f"{{\\c{red}}}CHAT:{{\\c&HFFFFFF&}} {msg[:k]}")
    # o estilo precisa vir antes de [Events]: devolvemos um marcador que render() insere
    return "@@STYLE@@" + style + "@@EVENTS@@" + "\n".join(ev) + "\n"


def _join(parts) -> str:
    """Junta palavras; tokens do Whisper que começam com hífen colam na anterior ('Lufa' '-Lufa' -> 'Lufa-Lufa')."""
    out = ""
    for p in parts:
        out += p if (p.startswith("-") or p.startswith("{") and "}-" in p[:40]) and out else (" " + p if out else p)
    return out


def _fmt(text: str, upper: bool, hl: bool, hl_ass: str, hl_scale: int) -> str:
    t = text.strip()
    t = re.sub(r"[{}\\]", "", t)
    if upper:
        t = t.upper()
    if hl:
        color = f"\\c{hl_ass}" if hl_ass else ""
        reset = "\\c&HFFFFFF&" if hl_ass else ""
        return f"{{{color}\\fscx{hl_scale}\\fscy{hl_scale}}}{t}{{\\fscx100\\fscy100{reset}}}"
    return t


# ------------------------------------------------------------- ênfase ----
EMPHASIS = re.compile(
    r"^(n[ãa]o|nunca|jamais|nossa|caralho|porra|mano|meu deus|kkk+|socorro|mentira|s[ée]rio|demais|"
    r"\d+|r\$|mil|milh[ãa]o|morri|morreu|bigode|feio|lindo|absurdo|inacredit[áa]vel|que isso|para|pera)$", re.I)


def pick_highlights(words: list[Word], every: tuple[int, int], extra: set[str] | None = None) -> set[int]:
    """Destaca palavras de emoção/números/negações; garante ~1 a cada every[0]-every[1] blocos de 3 palavras."""
    out: set[int] = set()
    extra = {e.lower() for e in (extra or set())}
    last = -99
    for i, w in enumerate(words):
        t = re.sub(r"[^\wÀ-ÿ$]", "", w.text.strip().lower())
        if not t:
            continue
        if (EMPHASIS.match(t) or t in extra or w.text.strip().isupper() and len(t) > 2) and i - last >= 3:
            out.add(i)
            last = i
    # preenche lacunas longas com a palavra mais longa do trecho
    gap_words = every[1] * 3
    i = 0
    while i < len(words):
        window = range(i, min(len(words), i + gap_words))
        if not any(j in out for j in window):
            cand = max(window, key=lambda j: len(words[j].text.strip()))
            if len(words[cand].text.strip()) >= 4:
                out.add(cand)
        i += gap_words
    return out


def plan_zooms(words: list[Word], highlights: set[int], mov: dict, duration: float) -> list[tuple[float, float, float]]:
    scale = float(mov.get("zoom_escala", 1.12))
    dur = float(mov.get("zoom_duracao_s", 0.6))
    min_gap = float(mov.get("zoom_intervalo_min_s", 1.0))
    out: list[tuple[float, float, float]] = []
    last_end = -99.0
    for i in sorted(highlights):
        t = words[i].start
        if t - last_end < min_gap:
            continue
        out.append((round(t, 3), round(min(duration, t + dur), 3), scale))
        last_end = t + dur
    return out


# ------------------------------------------------------------ layout ----
def layout_filter(spec: dict, cam: tuple[int, int, int, int] | None, face_x: float | None,
                  src_w: int, src_h: int) -> tuple[str, str]:
    """Filtro que transforma [0:v] (já com silêncio removido em [vcut]) em [lay] 1080x1920. Retorna (filtro, nome)."""
    lay = spec.get("layout", {})
    mode = lay.get("modo", "split_cam_cima")
    bg_blur = lay.get("fundo", "blur")
    if mode == "conteudo_com_cam_flutuante":
        # conteúdo (ex.: painel vertical do quiz) em tela cheia; a câmera entra depois, em janela no canto
        x0, y0, w0, h0 = lay.get("conteudo_crop") or [0, 0, src_w, src_h]
        cw0 = min(w0, int(h0 * W / H)) // 2 * 2
        ch0 = min(h0, int(cw0 * H / W)) // 2 * 2
        xx, yy = x0 + (w0 - cw0) // 2, y0 + (h0 - ch0) // 2
        return f"[vcut]crop={cw0}:{ch0}:{xx}:{yy},scale={W}:{H}:flags=lanczos,setsar=1[lay]", "lay"
    if cam and mode == "cam_ampliada":
        # câmera pequena ampliada no centro, sobre ela mesma borrada (não mostra o conteúdo da live)
        cx, cy, cw, ch = cam
        cy_pos = float(lay.get("cam_ampliada_centro_y", 0.42))
        ar = float(lay.get("cam_ampliada_proporcao", 0.8))      # largura/altura do recorte (4:5 = rosto grande)
        rw = min(cw, int(ch * ar)) // 2 * 2
        rx = cx + (cw - rw) // 2
        nh = min(H, int(W / (rw / ch))) // 2 * 2
        f = (f"[vcut]crop={rw}:{ch - ch % 2}:{rx}:{cy},split=2[ca][cb];"
             f"[ca]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:4,"
             f"eq=brightness=-0.22[cbg];[cb]scale={W}:{nh}:flags=lanczos,unsharp=5:5:0.6[cfg];"
             f"[cbg][cfg]overlay=0:{max(0, int(H * cy_pos - nh / 2))}[lay]")
        return f, "lay"
    if cam and mode == "split_tela_cam":
        # câmera em cima + a TELA (quiz, jogo, site) inteira embaixo, sem cortar as opções (pedido do cliente:
        # "deixa a tela aparecendo com as escolhas"). Sobra preenchida com a própria tela desfocada.
        cx, cy, cw, ch = cam
        cam_h = int(H * float(lay.get("altura_cam", 0.40))) // 2 * 2
        cont_h = H - cam_h
        ar = W / cam_h
        if cw / ch > ar:
            nw, nh = int(ch * ar), ch
        else:
            nw, nh = cw, int(cw / ar)
        ccx, ccy = cx + (cw - nw) // 2, cy + (ch - nh) // 2
        x, y, w, h = lay.get("conteudo_crop") or [0, 0, src_w, src_h]
        f = (f"[vcut]split=2[a][b];"
             f"[a]crop={nw - nw % 2}:{nh - nh % 2}:{ccx}:{ccy},scale={W}:{cam_h}:flags=lanczos,unsharp=5:5:0.5,"
             f"setsar=1[cam];"
             f"[b]crop={w - w % 2}:{h - h % 2}:{x}:{y},split=2[c1][c2];"
             f"[c1]scale={W}:{cont_h}:force_original_aspect_ratio=increase,crop={W}:{cont_h},boxblur=24:2,"
             f"eq=brightness=-0.15[cbg];"
             f"[c2]scale={W}:{cont_h}:force_original_aspect_ratio=decrease:flags=lanczos[cfg];"
             f"[cbg][cfg]overlay=(W-w)/2:(H-h)/2,setsar=1[cont];"
             f"[cam][cont]vstack=inputs=2[lay]")
        return f, "lay"
    if cam and mode.startswith("split"):
        cx, cy, cw, ch = cam
        cam_h = int(H * float(lay.get("altura_cam", 0.40)))
        cont_h = H - cam_h
        # câmera: preenche 1080 x cam_h (crop central na janela da câmera)
        ar = W / cam_h
        if cw / ch > ar:
            nw, nh = int(ch * ar), ch
        else:
            nw, nh = cw, int(cw / ar)
        ccx, ccy = cx + (cw - nw) // 2, cy + (ch - nh) // 2
        # conteúdo: região do jogo SEM a câmera; recorte central com a proporção do espaço restante
        car = W / cont_h
        gh = src_h
        gw = int(gh * car)
        center = float(lay.get("conteudo_centro_x", 0.5)) * src_w
        if cx + cw / 2 < src_w / 2:   # câmera à esquerda -> puxa o recorte para a direita dela
            center = max(center, cx + cw + gw / 2 - gw * 0.15)
        gx = int(min(max(0, center - gw / 2), src_w - gw))
        top, bottom = ("cam", "cont") if mode == "split_cam_cima" else ("cont", "cam")
        f = (f"[vcut]split=2[a][b];"
             f"[a]crop={nw - nw % 2}:{nh - nh % 2}:{ccx}:{ccy},scale={W}:{cam_h},setsar=1[cam];"
             f"[b]crop={gw - gw % 2}:{gh}:{gx}:0,scale={W}:{cont_h},setsar=1[cont];"
             f"[{top}][{bottom}]vstack=inputs=2[lay]")
        return f, "lay"
    # sem câmera detectável (ou layout tela cheia): crop 9:16 centrado no rosto (ou no centro)
    cw = int(src_h * W / H)
    center = (face_x if face_x is not None else float(lay.get("conteudo_centro_x", 0.5))) * src_w
    x = int(min(max(0, center - cw / 2), src_w - cw))
    if bg_blur == "blur" and mode == "conteudo_com_fundo":
        f = (f"[vcut]split=2[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
             f"boxblur=20:2[bg];[b]scale={W}:-2[fg];[bg][fg]overlay=0:(H-h)/2[lay]")
        return f, "lay"
    return f"[vcut]crop={cw - cw % 2}:{src_h}:{x}:0,scale={W}:{H},setsar=1[lay]", "lay"


def _zoom_expr(zooms: list[tuple[float, float, float]], ramp: float = 0.0) -> str:
    """Fator de escala por frame: 1 fora dos zooms; dentro, salta (ramp=0, corte seco) ou sobe em 'ramp' s."""
    if not zooms:
        return "1"
    if ramp > 0:
        terms = "+".join(f"({s - 1:.3f})*between(t,{a:.3f},{b:.3f})*min(1,(t-{a:.3f})/{ramp:.3f})" for a, b, s in zooms)
    else:
        terms = "+".join(f"({s - 1:.3f})*between(t,{a:.3f},{b - 0.001:.3f})" for a, b, s in zooms)
    return f"(1+{terms})"


def zoom_filter(zooms: list[tuple[float, float, float]], src: str, out: str, ramp: float = 0.0,
                center_y: float = 0.5) -> str:
    if not zooms:
        return f"[{src}]null[{out}]"
    z = _zoom_expr(zooms, ramp)
    return (f"[{src}]scale=w='trunc({W}*{z}/2)*2':h='trunc({H}*{z}/2)*2':eval=frame:flags=bicubic,"
            f"crop={W}:{H}:'(iw-{W})/2':'(ih-{H})*{center_y:.2f}'[{out}]")


def tracked_face_filter(track: dict, segs: list[tuple[float, float]], zooms: list[tuple[float, float, float]],
                        ramp: float, params=None, out: str = "zoomed") -> str:
    """Rosto em tela cheia com a câmera virtual (worker.render.camera): segue o rosto, deixa a cabeça inteira no
    quadro e põe os olhos na altura das refs. Recorta a caixa da câmera, tira o ruído do vídeo da live antes de
    ampliar (a janela tem ~400x300 px e vira 1080x1920), amplia com lanczos e devolve um pouco de nitidez."""
    from .camera import CamParams, base_scale, camera_path, path_expr
    p = params or CamParams()
    bx, by, bw, bh = (int(v) for v in track["box"])
    bw, bh = bw - bw % 2, bh - bh % 2
    s0 = base_scale(bw, bh)
    if track.get("planos"):  # camera.fit_zooms: zoom base + punch-ins cobrindo a timeline (sempre corte seco)
        zooms, ramp = [tuple(z) for z in track["planos"]], 0.0
    path = camera_path(track, segs, zooms, p, ramp)
    track["enquadramento_fora"] = path["fora"]
    z = _zoom_expr(zooms, ramp)
    fx, fy = path_expr(path["pecas"], 1), path_expr(path["pecas"], 2)
    return (f"[vcut]crop={bw}:{bh}:{bx}:{by},hqdn3d=2:1.5:4:3,"
            f"scale=w='trunc({bw * s0:.2f}*{z}/2)*2':h='trunc({bh * s0:.2f}*{z}/2)*2':eval=frame:flags=lanczos,"
            f"crop={W}:{H}:x='clip({fx}*iw-{W // 2},0,iw-{W})':y='clip({fy}*ih-{H // 2},0,ih-{H})',"
            f"unsharp=5:5:0.45:5:5:0,setsar=1[{out}]")


def plan_punchins(groups: list[list[int]], words: list[Word], mov: dict, duration: float,
                  seed: int = 0) -> list[tuple[float, float, float]]:
    """Punch-in em corte seco: a cada 'trocar_a_cada_s' (no início de um bloco de legenda) troca o
    enquadramento para um nível diferente do atual ('niveis', ex. 1.0/1.15/1.3/1.4)."""
    rng = random.Random(seed)
    lo, hi = (float(x) for x in mov.get("trocar_a_cada_s", [1.8, 3.0]))
    smin, smax = float(mov.get("escala_min", 1.22)), float(mov.get("escala_max", 1.38))
    levels = [float(x) for x in mov.get("niveis", [1.0, round((smin + smax) / 2, 2)])]
    starts = [words[g[0]].start for g in groups] + [duration]
    out: list[tuple[float, float, float]] = []
    cur = levels[0]
    seg_start, t_last = 0.0, 0.0
    target = rng.uniform(lo, hi)
    for t in starts:
        if t - t_last >= target or t >= duration:
            if cur > 1.001 and t - seg_start > 0.2:
                out.append((round(seg_start, 3), round(t, 3), round(cur, 2)))
            cur = rng.choice([lv for lv in levels if abs(lv - cur) > 0.05] or levels)
            seg_start, t_last, target = t, t, rng.uniform(lo, hi)
    return out


# -------------------------------------------------------------- render ----
def ffprobe_info(path: Path, ffprobe: str = "ffprobe") -> dict:
    cp = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                        capture_output=True, text=True, check=True)
    info = json.loads(cp.stdout)
    v = next(x for x in info["streams"] if x["codec_type"] == "video")
    return {"w": int(v["width"]), "h": int(v["height"]), "dur": float(info["format"]["duration"])}


def render(clip: Path, plan: Plan, spec: dict, cam, face_x, out: Path, work: Path, log: logging.Logger,
           ffmpeg: str = "ffmpeg", fonts_dir: Path | None = None) -> None:
    info = ffprobe_info(clip)
    work.mkdir(parents=True, exist_ok=True)
    ass = work / "legenda.ass"
    ass.write_text(build_ass(plan.words, plan.highlights, spec.get("legendas", {}), plan.duration, plan.quoted),
                   encoding="utf-8")

    inputs = ["-i", str(clip)]
    n_in = 1
    # 1) cortes de silêncio (trim + concat de vídeo e áudio)
    parts, va = [], []
    nseg = len(plan.segments)
    xf = float(spec.get("ritmo", {}).get("crossfade_s", 0.0)) if nseg > 1 else 0.0
    if xf > 0:  # crossfade nas emendas sem perder sincronia: cada pedaço leva xf a mais de áudio,
        xf = min(xf, min(b - a for a, b in plan.segments) / 2.5)  # que o acrossfade devolve (soma exata)
    fps_r = spec.get("render", {}).get("fps", 30)
    for k, (a, b) in enumerate(plan.segments):
        parts.append(f"[0:v]trim={a:.3f}:{b:.3f},setpts=PTS-STARTPTS,fps={fps_r}[v{k}]")
        if xf > 0:
            bb = min(b + (xf if k < nseg - 1 else 0.0), info["dur"] - 0.001)
            fx = ",afade=t=in:d=0.03" if k == 0 else ""
            if k == nseg - 1:
                fx += f",afade=t=out:st={max(0.0, b - a - 0.03):.3f}:d=0.03"
            parts.append(f"[0:a]atrim={a:.3f}:{bb:.3f},asetpts=PTS-STARTPTS{fx}[a{k}]")
        else:
            fd = min(0.02, (b - a) / 4)  # fade curto em cada emenda: sem 'clique' no corte
            parts.append(f"[0:a]atrim={a:.3f}:{b:.3f},asetpts=PTS-STARTPTS,afade=t=in:d={fd:.3f},"
                         f"afade=t=out:st={max(0.0, b - a - fd):.3f}:d={fd:.3f}[a{k}]")
        va.append(f"[v{k}][a{k}]")
    lay_spec = spec.get("layout", {})
    float_cam = bool(cam) and lay_spec.get("modo") == "conteudo_com_cam_flutuante"
    n_src = (1 if plan.wide else 0) + sum(1 for c in plan.cards if not c.get("file")) + (1 if float_cam else 0)
    if xf > 0:
        chain, prev = [], "a0"
        for k in range(1, nseg):
            chain.append(f"[{prev}][a{k}]acrossfade=d={xf:.3f}:c1=tri:c2=tri[ax{k}]")
            prev = f"ax{k}"
        fc = [";".join(parts), "".join(f"[v{k}]" for k in range(nseg)) + f"concat=n={nseg}:v=1:a=0[vraw]",
              ";".join(chain), f"[{prev}]anull[voz]"]
    else:
        fc = [";".join(parts), f"{''.join(va)}concat=n={len(plan.segments)}:v=1:a=1[vraw][voz]"]
    srcs = [f"src{k}" for k in range(n_src)] + [f"scr{k}" for k in range(len(plan.screens))]
    fc.append(f"[vraw]split={len(srcs) + 1}[vcut]{''.join(f'[{x}]' for x in srcs)}" if srcs else "[vraw]null[vcut]")
    mov = spec.get("movimento", {})
    if plan.face_track and lay_spec.get("modo") in ("cam_ampliada", "tela_cheia_rosto"):
        from .camera import CamParams
        fc.append(tracked_face_filter(plan.face_track, plan.segments, plan.zooms, float(mov.get("zoom_rampa_s", 0)),
                                      CamParams.from_layout(lay_spec)))
    else:
        lay, lay_name = layout_filter(spec, cam, face_x, info["w"], info["h"])
        fc.append(lay)
        fc.append(zoom_filter(plan.zooms, lay_name, "zoomed", float(mov.get("zoom_rampa_s", 0)),
                              float(lay_spec.get("zoom_centro_y", 0.5))))
    last = "zoomed"
    gfx = spec.get("graficos", {})
    if float_cam:  # câmera em janela no canto, por cima do conteúdo (fora do zoom, para não ser cortada)
        cx, cy, cw, ch = cam
        pad = int(lay_spec.get("cam_flutuante_moldura_px", 4))   # mantém a moldura roxa da live
        fw = int(W * float(lay_spec.get("cam_flutuante_largura", 0.46))) // 2 * 2
        fx, fy = int(lay_spec.get("cam_flutuante_x", 36)), int(H * float(lay_spec.get("cam_flutuante_y", 0.06)))
        fc.append(f"[{srcs[-1]}]crop={cw + 2 * pad}:{ch + 2 * pad}:{max(0, cx - pad)}:{max(0, cy - pad)},"
                  f"scale={fw}:-2:flags=lanczos,unsharp=5:5:0.5[fcam];[{last}][fcam]overlay={fx}:{fy}[floated]")
        last = "floated"

    def win(ws) -> str:
        return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in ws) or "0"

    # 1b) fundo borrado e escurecido enquanto há card ou caixa de chat (DNA figurinha_card / caixa_chat)
    blur_ws = [(c["start"], c["end"]) for c in plan.cards] + [(c["start"], c["end"]) for c in plan.chats]
    if blur_ws:
        fc.append(f"[{last}]boxblur=22:2:enable='{win(blur_ws)}',"
                  f"eq=brightness=-0.18:enable='{win(blur_ws)}'[blurred]")
        last = "blurred"
    si = 0
    # 1c) plano aberto: a live inteira (16:9) no meio, sobre ela mesma borrada
    if plan.wide:
        s0 = srcs[si]
        si += 1
        fc.append(f"[{s0}]split=2[w1][w2];[w1]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                  f"boxblur=25:3,eq=brightness=-0.25[wbg];[w2]scale={W}:-2[wfg];[wbg][wfg]overlay=0:(H-h)/2[wide]")
        fc.append(f"[{last}][wide]overlay=0:0:enable='{win(plan.wide)}'[wided]")
        last = "wided"
    # 1d) cards (DNA figurinha_card_sombra_roxa): meme/GIF/recorte da live com sombra roxa sólida deslocada.
    #     Entra com POP (0,55 -> 1,10 -> 1,0 em 0,2 s), como nas refs (REF05 @1.5, REF09 @19.5); nunca aparece "seco".
    #     modo "tela_cheia": o meme cobre o quadro 9:16 com push-in lento (REF06 @13.5, REF08 @18, REF09 @55.5).
    shadow = gfx.get("card_sombra_cor", "#6A1BE0").lstrip("#")
    off = int(gfx.get("card_sombra_px", 14))
    for k, c in enumerate(plan.cards):
        a, b = c["start"], c["end"]
        full = c.get("modo") == "tela_cheia"
        cw = W if full else int(c.get("w_px", 900)) // 2 * 2
        if c.get("file"):  # meme/emoji (imagem) ou GIF animado (reação)
            iw, ih = c.get("size") or (1000, 1200)
            ch = int(round(cw * ih / iw)) // 2 * 2
            if str(c["file"]).lower().endswith(".gif"):
                # GIF em loop, começando a tocar quando o card aparece
                inputs += ["-ignore_loop", "0", "-t", f"{max(0.5, b - a + 0.2):.3f}", "-i", str(c["file"])]
                src = f"[{n_in}:v]fps=30,setpts=PTS-STARTPTS+{a:.3f}/TB,"
            else:
                inputs += ["-loop", "1", "-framerate", "30", "-t", f"{plan.duration:.3f}", "-i", str(c["file"])]
                src = f"[{n_in}:v]"
            n_in += 1
        else:              # recorte da própria live (ex.: alerta de doação)
            x, y, w, h = c["crop"]
            ch = int(round(cw * h / w)) // 2 * 2
            src = f"[{srcs[si]}]crop={w}:{h}:{x}:{y},"
            si += 1
        if full:
            push = float(c.get("push_in", 0.08))
            zoom = (f"scale=w='trunc({W}*(1+{push:.3f}*max(0,t-{a:.3f})/{max(b - a, 0.1):.3f})/2)*2':h=-2:"
                    f"eval=frame,crop={W}:{H},setsar=1,"
                    + (f"format=yuva420p,fade=t=in:st={a:.3f}:d=0.15:alpha=1[card{k}]"  # entrada em fade (refs: 30%)
                       if "fade" in str(c.get("anim", "")) else f"format=yuv420p[card{k}]"))
            if c.get("ajuste") == "conter":
                # meme com texto embutido (ex.: Félix "MISERICÓRDIA"): o recorte 9:16 cortava o texto ("ERICÓ").
                # GIF inteiro na largura do quadro + ele mesmo desfocado e escurecido preenchendo o resto.
                fc.append(src + f"split=2[fa{k}][fb{k}];[fa{k}]scale={W}:{H}:force_original_aspect_ratio=increase,"
                          f"crop={W}:{H},boxblur=25:3,eq=brightness=-0.3[fbg{k}];[fb{k}]scale={W}:-2[ffg{k}];"
                          f"[fbg{k}][ffg{k}]overlay=0:(H-h)/2," + zoom)
            else:
                fc.append(src + f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}," + zoom)
            fc.append(f"[{last}][card{k}]overlay=0:0:eof_action=pass:enable='between(t,{a:.3f},{b:.3f})'[cd{k}]")
            last = f"cd{k}"
            continue
        # fundo branco (PNG transparente vira figurinha) + sombra roxa no mesmo fluxo do card (mesmos tempos)
        fc.append(src + f"scale={cw}:{ch},format=rgba,split=3[ci{k}][cwb{k}][csh{k}]")
        fc.append(f"[cwb{k}]drawbox=x=0:y=0:w=iw:h=ih:color=white@1:t=fill:replace=1[cwf{k}]")
        fc.append(f"[cwf{k}][ci{k}]overlay=0:0[cfl{k}]")
        fc.append(f"[csh{k}]drawbox=x=0:y=0:w=iw:h=ih:color=0x{shadow}@1:t=fill:replace=1,"
                  f"pad={cw + off}:{ch + off}:{off}:{off}:color=0x00000000[csp{k}]")
        fc.append(f"[csp{k}][cfl{k}]overlay=0:0[cc{k}]")
        anim = str(c.get("anim", "pop")).split("+")
        if "pop" in anim:
            fc.append(f"[cc{k}]scale=w='trunc({cw + off}*{_pop_scale(a)}/2)*2':h=-2:eval=frame[cp{k}]")
        else:
            fc.append(f"[cc{k}]null[cp{k}]")
        if "fade" in anim:  # entrada em fade (estudo de GIFs: 30% dos inserts do Kasai; pop só em 17%)
            fc.append(f"[cp{k}]fade=t=in:st={a:.3f}:d=0.15:alpha=1[cpf{k}]")
            fc.append(f"[cpf{k}]null[cp{k}b]")
        else:
            fc.append(f"[cp{k}]null[cp{k}b]")
        u = f"(t-{a:.3f})"
        xe, ye = "(W-w)/2", f"{H * float(c.get('y', 0.33)):.1f}-h/2"
        if "tremida" in anim:
            xe += f"+9*sin({u}*73)"
            ye += f"+4*sin({u}*59)"
        if "sobe" in anim:
            ye += f"+700*max(0,1-{u}/0.22)"
        fc.append(f"[{last}][cp{k}b]overlay=x='{xe}':y='{ye}':eof_action=pass:"
                  f"enable='between(t,{a:.3f},{b:.3f})'[cd{k}]")
        last = f"cd{k}"
    # 1e) preto e branco pontual (DNA efeito_cor_punchline)
    if plan.pb:
        fc.append(f"[{last}]hue=s=0:enable='{win(plan.pb)}'[pbd]")
        last = "pbd"
    # 1e2) TELA ampliada (pedido do cliente: seguir a pergunta na tela enquanto ele lê). Fundo = a própria tela
    #      desfocada; no centro, o recorte (pergunta/opções) ampliado; câmera pequena no topo com moldura roxa.
    for k, sc in enumerate(plan.screens):
        x, y, w, h = (int(v) for v in sc["crop"])
        a, b = sc["start"], sc["end"]
        has_cam = bool(sc.get("cam"))
        fc.append(f"[scr{k}]split={3 if has_cam else 2}[sb{k}][sf{k}]{f'[sc{k}]' if has_cam else ''}")
        fc.append(f"[sb{k}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:3,"
                  f"eq=brightness=-0.28[sbg{k}]")
        fc.append(f"[sf{k}]crop={w - w % 2}:{h - h % 2}:{x}:{y},scale=1020:1000:force_original_aspect_ratio=decrease:"
                  f"flags=lanczos,unsharp=5:5:0.6[sfg{k}]")
        fy = float(sc.get("y", 0.52))
        fc.append(f"[sbg{k}][sfg{k}]overlay=(W-w)/2:{H * fy:.0f}-h/2[sv{k}]")
        last_s = f"sv{k}"
        if has_cam:
            cx, cy, cw, ch = (int(v) for v in sc["cam"])
            fc.append(f"[sc{k}]crop={cw - cw % 2}:{ch - ch % 2}:{cx}:{cy},scale=470:-2:flags=lanczos,"
                      f"pad=iw+10:ih+10:5:5:color=0x8A2BE2[scm{k}]")
            fc.append(f"[sv{k}][scm{k}]overlay=(W-w)/2:70[svc{k}]")
            last_s = f"svc{k}"
        fc.append(f"[{last}][{last_s}]overlay=0:0:enable='between(t,{a:.3f},{b:.3f})'[scrd{k}]")
        last = f"scrd{k}"
    # 1f) chuva por cima do P&B (plano pb_chuva)
    rain_png = Path(__file__).with_name("chuva.png")
    if plan.rain and rain_png.exists():
        inputs += ["-loop", "1", "-framerate", "30", "-t", f"{plan.duration:.3f}", "-i", str(rain_png)]
        fc.append(f"[{n_in}:v]format=rgba[rain]")
        fc.append(f"[{last}][rain]overlay=x=0:y='mod(t*2600,{H})-{H}':enable='{win(plan.rain)}'[rained]")
        last = "rained"
        n_in += 1
    # 1g) cenas ilustradas (tela cheia, por cima do rosto; a legenda vem depois, por cima de tudo)
    for k, sc in enumerate(plan.scenes):
        inputs += ["-i", str(sc["file"])]
        fc.append(f"[{n_in}:v]setpts=PTS-STARTPTS+{sc['start']:.3f}/TB,format=yuv420p[scn{k}]")
        fc.append(f"[{last}][scn{k}]overlay=0:0:eof_action=pass:"
                  f"enable='between(t,{sc['start']:.3f},{sc['end']:.3f})'[scd{k}]")
        last = f"scd{k}"
        n_in += 1
    # 1h) flash branco (REF03 @0/@20/@34/@42; REF_CLAUDE @0): branco que some em 0,3 s
    for k, ft in enumerate(plan.flashes):
        fc.append(f"color=c=white:s={W}x{H}:r=30:d=0.35,format=rgba,fade=t=out:st=0:d=0.35:alpha=1,"
                  f"setpts=PTS-STARTPTS+{max(0.0, ft):.3f}/TB[fl{k}]")
        fc.append(f"[{last}][fl{k}]overlay=0:0:eof_action=pass[fld{k}]")
        last = f"fld{k}"
    if plan.context_text:
        ctx = re.sub(r"[{}\\]", "", plan.context_text)
        style = (f"Style: Ctx,{gfx.get('chat_fonte', 'Nunito ExtraBold')},62,&H00FFFFFF,&H00FFFFFF,"
                 f"&H33141414,&H33141414,-1,0,0,0,100,100,0,0,3,26,0,8,80,80,{int(H * 0.12)},1\n")
        txt = ass.read_text(encoding="utf-8").replace("\n\n[Events]", "\n" + style + "\n[Events]", 1)
        txt += (f"Dialogue: 6,{_ass_time(0)},{_ass_time(min(plan.duration, 2.6))},Ctx,,0,0,0,,"
                f"{{\\fad(120,250)}}{ctx}\n")
        ass.write_text(txt, encoding="utf-8")
    if plan.chats:
        blob = chat_events(plan.chats, gfx)
        style, events = blob.split("@@EVENTS@@")
        style = style.replace("@@STYLE@@", "")
        txt = ass.read_text(encoding="utf-8").replace("\n\n[Events]", "\n" + style + "\n[Events]", 1)
        ass.write_text(txt + events, encoding="utf-8")
    # 2) overlays de imagem (chibis etc.)
    for k, ov in enumerate(plan.overlays):
        inputs += ["-loop", "1", "-t", f"{plan.duration:.3f}", "-i", str(ov["file"])]
        wpx = int(ov.get("w", 360))
        fx = ""
        if ov.get("pop", True):
            fx = (f",scale=w='trunc({wpx}*min(1,0.6+(t-{ov['start']:.3f})*4)/2)*2':h=-2:eval=frame")
        fc.append(f"[{n_in}:v]format=rgba,scale={wpx}:-2{fx}[ov{k}]")
        fc.append(f"[{last}][ov{k}]overlay=x='{ov.get('x', '(W-w)/2')}':y='{ov.get('y', 'H*0.30')}':"
                  f"enable='between(t,{ov['start']:.3f},{ov['end']:.3f})'[o{k}]")
        last = f"o{k}"
        n_in += 1
    # 3) legendas
    ass_path = str(ass).replace("\\", "/").replace(":", "\\:")
    fd = f":fontsdir='{str(fonts_dir).replace(chr(92), '/').replace(':', chr(92) + ':')}'" if fonts_dir else ""
    fo = (f",fade=t=out:st={max(0.0, plan.duration - plan.fade_out_s):.3f}:d={plan.fade_out_s:.3f}"
          if plan.fade_out_s > 0 else "")
    fc.append(f"[{last}]subtitles='{ass_path}'{fd},format=yuv420p{fo}[vout]")
    # 4) áudio: voz + sfx + música
    mix = ["[voz]"]
    for k, sx in enumerate(plan.sfx):
        inputs += ["-i", str(sx["file"])]
        ms = int(sx["at"] * 1000)
        fc.append(f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume={sx.get('volume', 0.5)},"
                  f"adelay={ms}|{ms}[s{k}]")
        mix.append(f"[s{k}]")
        n_in += 1
    if plan.music:
        inputs += ["-stream_loop", "-1", "-i", str(plan.music["file"])]
        fc.append(f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                  f"atrim={plan.music.get('offset', 0):.2f}:{plan.music.get('offset', 0) + plan.duration:.2f},"
                  f"asetpts=PTS-STARTPTS,volume={plan.music.get('volume', 0.12)},"
                  f"afade=t=out:st={max(0, plan.duration - 1.0):.2f}:d=1[mus]")
        mix.append("[mus]")
        n_in += 1
    fc.append(f"[voz]aformat=sample_rates=48000:channel_layouts=stereo[vz]")
    mix[0] = "[vz]"
    a_lufs = spec.get("render", {}).get("lufs", -14)
    fc.append(f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0,"
              f"loudnorm=I={a_lufs}:TP=-1:LRA=11,aresample=48000"
              + (f",afade=t=out:st={max(0.0, plan.duration - plan.fade_out_s):.3f}:d={plan.fade_out_s:.3f}"
                 if plan.fade_out_s > 0 else "") + "[aout]")
    graph = ";".join(x for x in fc if x)
    (work / "filtro.txt").write_text(graph, encoding="utf-8")
    r = spec.get("render", {})
    tmp = out.with_name(out.stem + ".partial.mp4")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *inputs, "-/filter_complex", str(work / "filtro.txt"),
           "-map", "[vout]", "-map", "[aout]", "-t", f"{plan.duration:.3f}",
           "-c:v", "libx264", "-preset", r.get("preset", "medium"), "-crf", str(r.get("crf", 18)),
           "-r", str(r.get("fps", 30)), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(tmp)]
    log.debug("render: %s", " ".join(cmd))
    cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if cp.returncode != 0:
        raise RuntimeError("render falhou:\n" + "\n".join(cp.stderr.strip().splitlines()[-12:]))
    fix_loudness(tmp, out, float(a_lufs), ffmpeg)


def measure_lufs(path: Path, ffmpeg: str = "ffmpeg", with_peak: bool = False):
    err = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128=peak=true",
                          "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
    vals = [ln.split()[1] for ln in err.splitlines() if ln.strip().startswith("I:")]
    peaks = [ln.split()[1] for ln in err.splitlines() if ln.strip().startswith("Peak:")]
    i = float(vals[-1]) if vals else float("nan")
    if with_peak:
        try:
            return i, float(peaks[-1])
        except (IndexError, ValueError):
            return i, 0.0
    return i


def fix_loudness(tmp: Path, out: Path, target: float, ffmpeg: str = "ffmpeg") -> None:
    """2ª passada: mede o integrado e aplica o ganho que falta (limitador em ~-1 dBTP), copiando o vídeo."""
    cur, peak = measure_lufs(tmp, ffmpeg, with_peak=True)
    if math.isnan(cur) or (abs(cur - target) <= 0.5 and peak <= -1.0):
        os.replace(tmp, out)
        return
    fixed = out.with_name(out.stem + ".loud.mp4")
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(tmp), "-c:v", "copy",
                    "-af", f"volume={target - cur:.2f}dB,alimiter=limit=0.89:level=false",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(fixed)], check=True)
    os.replace(fixed, out)
    tmp.unlink(missing_ok=True)
