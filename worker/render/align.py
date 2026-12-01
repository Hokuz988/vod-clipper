"""Alinhamento local: re-transcreve o bruto de cada trecho para saber ONDE cada palavra realmente está.

Por quê (cliente, 2026-11-25, sobre o sonserina v2: "tem um corte 'qual você se vê' 'eu só queria ser amado'
'confiança', não tem sentido nenhum esse confiança"): o Whisper do VOD estica palavras por cima de pausas e de
outras palavras ("amado" 35,40 -> 36,84 escondia o "Confiável" da frase seguinte em ~36,2). O trecho terminava em
36,95 e o vídeo saiu com "Eu só queria ser amado... confiável". Com as palavras do próprio bruto, o trecho começa na
primeira e termina na última palavra da 'fala' do roteiro; o que sobra nas bordas é cortado e vai para o relatório.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import subprocess
import unicodedata
from pathlib import Path

import numpy as np

from .engine import Word

_STATE: dict = {}
MIN_COBERTURA = 0.6  # abaixo disso a 'fala' do roteiro não é a transcrição do trecho (resumo, "...") -> não corta


def tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", t).split()


def aproximar(alvo: list[str], ouvidos: list[str], min_ratio: float = 0.6) -> list[str]:
    """Troca cada token ouvido que não existe no alvo pelo token do alvo mais parecido (erro de reconhecimento).
    Sonserina refeito v3: o Whisper ouviu "Inacredição" e "Serina" no "Inacreditável! Sonserina!"; com casamento
    exato a cobertura caiu para 40%, o render voltou às bordas do VOD e cortou o "Você" do "Você pertence a"."""
    vocab = set(alvo)
    out = []
    for tk in ouvidos:
        if tk in vocab or len(tk) < 4:
            out.append(tk)
            continue
        best, r = tk, 0.0
        for a in vocab:
            if len(a) >= 4:
                q = difflib.SequenceMatcher(None, tk, a).ratio()
                if q > r:
                    best, r = a, q
        out.append(best if r >= min_ratio else tk)
    return out


def local_words(raw: Path, settings, log: logging.Logger, ffmpeg: str = "ffmpeg") -> list[Word]:
    """Palavras do bruto com tempo (s, relativo ao bruto). Cache ao lado do bruto (.palavras.json).
    Sem initial_prompt: com a fala como contexto o Whisper alucinou (sonserina refeito: "Sabe qual é o meu nome",
    "Que que é" repetido) e perdeu peças inteiras. O texto certo da legenda vem de caption_words()."""
    # cache por modelo: trocar o Whisper (medium -> large-v3-turbo, 2026-11-25) não reaproveita palavras do antigo
    cache = raw.with_suffix(f".palavras.{str(getattr(settings, 'whisper_model', 'x')).replace('/', '_')}.json")
    if cache.exists():
        return [Word(*w) for w in json.loads(cache.read_text(encoding="utf-8"))]
    if "fn" not in _STATE:
        from ..stages.transcribe import make_whisper_fn
        _STATE["fn"] = make_whisper_fn(settings, log)
    cp = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(raw), "-ac", "1", "-ar", "16000",
                         "-f", "f32le", "-"], capture_output=True, check=True)
    audio = np.frombuffer(cp.stdout, np.float32).copy()
    segs = _STATE["fn"](audio, 0.0)
    words = [Word(float(w[0]), float(w[1]), str(w[2])) for sg in segs for w in sg.get("words") or []]
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps([[w.start, w.end, w.text] for w in words], ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache)
    return words


MIN_COBERTURA_LEGENDA = 0.6  # a partir daqui a legenda usa o texto da fala do roteiro (igual ao alinhamento)


def caption_words(fala: str, local: list[Word]) -> list[Word]:
    """Legenda com o TEXTO da fala do roteiro e o TEMPO das palavras do bruto.

    A transcrição local erra palavras (sonserina refeito v1: "quem soube falar" no lugar de "quem sou eu pra
    falar"); a fala do roteiro é o texto revisado. Cada palavra da fala pega o tempo da(s) palavra(s) do bruto
    casada(s) com ela; as que não casam dividem o intervalo entre as vizinhas casadas."""
    fw = fala.split()
    if not fw or not local:
        return local
    f_tok, f_own, l_tok, l_own = [], [], [], []
    for i, w in enumerate(fw):
        for tk in tokens(w):
            f_tok.append(tk)
            f_own.append(i)
    for j, w in enumerate(local):
        for tk in tokens(w.text):
            l_tok.append(tk)
            l_own.append(j)
    hit: dict[int, list[int]] = {}
    for a, b, size in difflib.SequenceMatcher(None, f_tok, aproximar(f_tok, l_tok), autojunk=False).get_matching_blocks():
        for k in range(size):
            hit.setdefault(f_own[a + k], []).append(l_own[b + k])
    t0, t1 = local[0].start, local[-1].end
    times: list[tuple[float, float] | None] = []
    for i in range(len(fw)):
        js = hit.get(i)
        times.append((min(local[j].start for j in js), max(local[j].end for j in js)) if js else None)
    i = 0
    while i < len(fw):  # palavras sem par: dividem o buraco entre a casada anterior e a próxima
        if times[i] is not None:
            i += 1
            continue
        k = i
        while k < len(fw) and times[k] is None:
            k += 1
        lo = times[i - 1][1] if i > 0 else t0
        hi = times[k][0] if k < len(fw) else t1
        hi = max(hi, lo + 0.08 * (k - i))
        step = (hi - lo) / (k - i)
        for m in range(i, k):
            times[m] = (lo + step * (m - i), lo + step * (m - i + 1))
        i = k
    out, last = [], t0
    for w, (a, b) in zip(fw, times):
        a = max(a, last)
        out.append(Word(round(a, 3), round(max(b, a + 0.04), 3), " " + w))
        last = a
    return out


def align(fala: str, words: list[Word], window: tuple[float, float] | None = None, slack: float = 0.4) -> dict | None:
    """Acha a 'fala' do roteiro nas palavras do bruto.

    'window' = (início, fim) nominais do trecho no bruto: casamentos fora dele (+- slack) são ignorados (um "eu"
    solto da frase anterior, no pré-rolo, não pode puxar o começo). Devolve {"i0", "i1", "cobertura",
    "antes": [palavras do bruto antes de i0 dentro da janela], "depois": [idem depois de i1]} ou None."""
    ft = tokens(fala)
    lt, owner = [], []
    for i, w in enumerate(words):
        for tk in tokens(w.text):
            lt.append(tk)
            owner.append(i)
    if not ft or not lt:
        return None
    lo, hi = (window[0] - slack, window[1] + slack) if window else (-1e9, 1e9)
    sm = difflib.SequenceMatcher(None, ft, aproximar(ft, lt), autojunk=False)
    matched_f, matched_w, f_idx = 0, [], []
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            wi = owner[b + k]
            if lo <= words[wi].start <= hi:
                matched_f += 1
                matched_w.append(wi)
                f_idx.append(a + k)
    if not matched_w:
        return None
    i0, i1 = min(matched_w), max(matched_w)
    # palavras da fala sem par nas pontas = as palavras vizinhas do bruto, transcritas diferente (sonserina v3: o
    # Whisper local ouviu "socialista" no lugar do "Sonserina" final, e o "É," inicial veio com tempo 0,00). Elas
    # ficam no corte: uma palavra do bruto por token que falta, só dentro da janela (+ folga).
    tail_missing, head_missing = len(ft) - 1 - max(f_idx), min(f_idx)
    while tail_missing > 0 and i1 + 1 < len(words) and words[i1 + 1].start <= hi:
        i1 += 1
        tail_missing -= max(1, len(tokens(words[i1].text)))
    while head_missing > 0 and i0 > 0 and words[i0 - 1].end >= lo - slack:
        i0 -= 1
        head_missing -= max(1, len(tokens(words[i0].text)))
    inside = (lambda w: w.end > window[0] - 0.05 and w.start < window[1] + 0.05) if window else (lambda w: True)
    return {"i0": i0, "i1": i1, "cobertura": round(matched_f / len(ft), 3),
            "antes": [w.text.strip() for w in words[:i0] if inside(w)],
            "depois": [w.text.strip() for w in words[i1 + 1:] if inside(w)]}


_FIM_FRASE = (".", "?", "!")


def context_warnings(trechos: list[dict], segs: list[dict], parse_ts) -> list[dict]:
    """Avisos de contexto do roteiro, pela transcrição do VOD (antes do render). A borda é a última/primeira
    palavra DA FALA (alinhada), não a da janela, que pode ter pedaço da frase vizinha:
    - 'termina_no_meio': a fala não fecha a frase e ela continua logo depois no VOD (sonserina v2, trecho 7:
      "O que você prefere ser: amado..." cortava a lista de opções e a resposta seguinte ficava sem sentido);
    - 'comeca_no_meio': a palavra anterior no VOD não fecha frase e está colada no início da fala;
    - 'fala_reticencias': a 'fala' do roteiro termina em "..." (sinal de corte no meio);
    - 'janela_com_palavra_vizinha': a janela inicio/fim pega palavra que não é da fala (o alinhamento local corta,
      mas o roteiro deve ser corrigido: foi assim que o "Confiável" vazou)."""
    vod = [(Word(float(w[0]), float(w[1]), str(w[2]).strip()), si) for si, sg in enumerate(segs)
           for w in sg.get("words") or []]
    out = []
    for t in trechos:
        ini, fim = parse_ts(t["inicio"]), parse_ts(t["fim"])
        k = t.get("ordem")
        fala = str(t.get("fala", ""))
        if fala.rstrip().endswith(("...", "…")):
            out.append({"ordem": k, "aviso": "fala_reticencias", "detalhe": fala[-40:]})
        idx = [i for i, (w, _) in enumerate(vod) if ini - 3.0 <= w.start < fim + 3.0]
        if not idx:
            continue
        local = [vod[i][0] for i in idx]
        al = align(fala, local, window=(ini, fim), slack=0.6) if fala else None
        if al and al["cobertura"] >= MIN_COBERTURA:
            first, last = idx[al["i0"]], idx[al["i1"]]
            if al["antes"] or al["depois"]:
                out.append({"ordem": k, "aviso": "janela_com_palavra_vizinha",
                            "detalhe": f"antes: {al['antes']} depois: {al['depois']}"})
        else:
            inside = [i for i in idx if ini - 0.05 <= vod[i][0].start < fim - 0.02]
            if not inside:
                continue
            first, last = inside[0], inside[-1]
        lw, lseg = vod[last]
        if last + 1 < len(vod) and not lw.text.endswith(_FIM_FRASE):
            nw, nseg = vod[last + 1]
            # só a PAUSA real decide (2026-11-25): o large-v3-turbo faz segmentos de 30+ s, então "mesmo segmento"
            # deixou de querer dizer "a frase continua"
            if nw.start - lw.end < 0.45:
                cont = " ".join(w.text for w, sg in vod[last + 1:last + 8] if sg == lseg) or nw.text
                out.append({"ordem": k, "aviso": "termina_no_meio", "detalhe": f"...{lw.text} | continua: {cont}"})
        if first > 0:
            pw, _ = vod[first - 1]
            if not pw.text.endswith(_FIM_FRASE) and vod[first][0].start - pw.end < 0.35:
                out.append({"ordem": k, "aviso": "comeca_no_meio",
                            "detalhe": f"antes: ...{pw.text} | {vod[first][0].text}"})
    return out


def stretched(w: Word) -> bool:
    """Palavra com duração anormal para o tamanho (o Whisper a esticou por cima de pausa ou de outra palavra).
    Só essas passam pela correção por energia: numa palavra normal, uma pausa interna (oclusiva, hífen) faria a
    correção comer o fim dela. Ex.: "amado..." com 1,64 s (limite 0,77 s); "Inacreditável" normal ~0,9 s (limite 1,47 s)."""
    letters = sum(ch.isalnum() for ch in w.text)
    return (w.end - w.start) > max(0.6, 0.09 * letters + 0.3)


def energy_edges(loc: list[Word], i0: int, i1: int, rms_db, hop: float = 0.05, min_sil: float = 0.12,
                 clip_dur: float | None = None) -> tuple[float, float, float | None, float | None]:
    """Bordas da fala pela ENERGIA, corrigindo palavra esticada pelo Whisper.

    O Whisper (do VOD e o local) estica a palavra da borda por cima do silêncio e da palavra seguinte: no
    sonserina v2, "amado..." ia de 1,42 a 3,06 s, mas a voz acaba em ~1,97, há silêncio até 2,85 e o "confiável"
    vem de 2,90 a 3,65. Aqui:
    - fim real da última palavra = primeiro silêncio (>= min_sil) depois do início dela;
    - se há voz depois desse silêncio e antes da próxima palavra do Whisper, é uma palavra escondida: o limite
      estrito (hard_end) vira o começo dessa voz;
    - o mesmo, espelhado, para o começo da primeira palavra.
    Devolve (início_fala, fim_fala, hard_start, hard_end) em s do bruto."""
    n = len(rms_db)
    first, last = loc[i0], loc[i1]
    if n == 0:
        return first.start, last.end, (loc[i0 - 1].end if i0 > 0 else None), \
            (loc[i1 + 1].start if i1 + 1 < len(loc) else None)

    def fr(x: float) -> int:
        return max(0, min(n - 1, int(round(x / hop))))

    body = rms_db[fr(first.start):fr(last.end) + 1]
    voice = float(np.percentile(body, 75)) if len(body) else -20.0
    thr = max(voice - 18.0, float(np.percentile(rms_db, 10)) + 6.0)
    act = np.asarray(rms_db) > thr
    k = max(2, int(round(min_sil / hop)))
    dur = clip_dur if clip_dur is not None else n * hop

    # ---- fim: o primeiro silêncio depois do início da última palavra. Se a voz não volta até o fim que o Whisper
    # deu (ou até a próxima palavra), o resto é silêncio e aparar é seguro. Se volta: numa palavra esticada é uma
    # palavra escondida (vira hard_end); numa palavra normal é pausa interna (oclusiva) e a busca continua depois.
    end = last.end
    nxt = loc[i1 + 1].start if i1 + 1 < len(loc) else dur
    hard_end = loc[i1 + 1].start if i1 + 1 < len(loc) else None
    lim = min(last.end, nxt)
    j = fr(last.start + 0.15)
    while j * hop < lim and j + k <= n:
        if act[j:j + k].any():
            j += 1
            continue
        on = j + k
        while on < n and not act[on]:
            on += 1
        if on >= n or on * hop >= lim - 0.03:
            end = j * hop
            break
        if stretched(last):
            end, hard_end = j * hop, on * hop
            break
        j = on
    # ---- início (espelhado)
    start = first.start
    prv = loc[i0 - 1].end if i0 > 0 else 0.0
    hard_start = loc[i0 - 1].end if i0 > 0 else None
    lim0 = max(first.start, prv)
    j = fr(first.end - 0.15)
    while j * hop > lim0 and j - k + 1 >= 0:
        if act[j - k + 1:j + 1].any():
            j -= 1
            continue
        off = j - k
        while off >= 0 and not act[off]:
            off -= 1
        if off < 0 or (off + 1) * hop <= lim0 + 0.03:
            start = (j + 1) * hop
            break
        if stretched(first):
            start, hard_start = (j + 1) * hop, (off + 1) * hop
            break
        j = off
    return start, max(end, start + 0.05), hard_start, hard_end
