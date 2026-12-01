"""Escuta final: transcreve o vídeo PRONTO e compara com a 'fala' de cada trecho do roteiro.

Regra do histórico (2026-11-25): "sempre ouvir o vídeo final (transcrever a saída) antes de entregar". O VOD chegou a
pular uma frase inteira e o "Confiável" vazou de outra frase; o cliente reclamou de partes "cortando do nada".
Aqui isso vira relatório automático do render:
- 'faltando': palavras da fala que não aparecem no áudio final (corte comeu palavra, peça perdida);
- 'sobrando': palavras ouvidas que não estão em fala nenhuma (palavra vizinha vazou, som de meme com voz);
- 'juncoes': problemas a até 0,8 s de uma troca de trecho (o "corte do nada" típico);
- 'cobertura': fração das palavras do roteiro que foram ouvidas.
Erros do próprio reconhecimento ("Inacredição" no lugar de "Inacreditável") aparecem como troca de 1 palavra por 1 e
não contam como problema.

uso: python -m worker.render.escuta <saida.mp4> <roteiro.json>   (lê <saida>.roteiro.json para as durações)
"""
from __future__ import annotations

import difflib
import json
import logging
import subprocess
from pathlib import Path

import numpy as np

from .align import tokens


def _ouvir(video: Path, settings, log: logging.Logger, ffmpeg: str = "ffmpeg") -> list[tuple[float, float, str]]:
    from . import align
    if "fn" not in align._STATE:
        from ..stages.transcribe import make_whisper_fn
        align._STATE["fn"] = make_whisper_fn(settings, log)
    cp = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video), "-ac", "1", "-ar", "16000",
                         "-f", "f32le", "-"], capture_output=True, check=True)
    audio = np.frombuffer(cp.stdout, np.float32).copy()
    segs = align._STATE["fn"](audio, 0.0)
    return [(float(w[0]), float(w[1]), str(w[2])) for sg in segs for w in sg.get("words") or []]


def comparar(falas: list[tuple[int, str]], limites: list[tuple[int, float, float]],
             ouvidas: list[tuple[float, float, str]]) -> dict:
    """falas = [(ordem, fala)]; limites = [(ordem, t0, t1)] no vídeo final; ouvidas = palavras do áudio final."""
    e_tok, e_own = [], []
    for k, fala in falas:
        for tk in tokens(fala):
            e_tok.append(tk)
            e_own.append(k)
    h_tok, h_t = [], []
    for a, _b, txt in ouvidas:
        for tk in tokens(txt):
            h_tok.append(tk)
            h_t.append(a)

    def peca_em(t: float) -> int | None:
        for k, t0, t1 in limites:
            if t0 - 0.05 <= t < t1 + 0.05:
                return k
        return None

    faltando, sobrando = [], []
    sm = difflib.SequenceMatcher(None, e_tok, h_tok, autojunk=False)
    casadas = 0
    ultimo_t = 0.0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            casadas += i2 - i1
            ultimo_t = h_t[j2 - 1]
            continue
        n_e, n_h = i2 - i1, j2 - j1
        if op == "replace" and abs(n_e - n_h) <= 1 and max(n_e, n_h) <= 3:
            casadas += min(n_e, n_h)  # erro de reconhecimento (troca de palavra), não de corte
            ultimo_t = h_t[j2 - 1]
            continue
        if n_e:
            t = h_t[j1] if j1 < len(h_t) else ultimo_t
            faltando.append({"peca": e_own[i1], "t": round(t, 2), "palavras": " ".join(e_tok[i1:i2])})
        if n_h:
            sobrando.append({"peca": peca_em(h_t[j1]), "t": round(h_t[j1], 2), "palavras": " ".join(h_tok[j1:j2])})
        if j2 > j1:
            ultimo_t = h_t[j2 - 1]
    trocas = [(limites[i][0], limites[i + 1][0], limites[i][2]) for i in range(len(limites) - 1)]
    juncoes = []
    for k0, k1, t in trocas:
        perto = [f"faltou \"{x['palavras']}\"" for x in faltando if abs(x["t"] - t) <= 0.8] + \
                [f"sobrou \"{x['palavras']}\"" for x in sobrando if abs(x["t"] - t) <= 0.8]
        if perto:
            juncoes.append({"de": k0, "para": k1, "t": round(t, 2), "problema": "; ".join(perto)})
    return {"cobertura": round(casadas / max(1, len(e_tok)), 3), "faltando": faltando, "sobrando": sobrando,
            "juncoes": juncoes}


def escuta_final(video: Path, trechos: list[dict], duracoes: list[float], settings, log: logging.Logger,
                 ffmpeg: str = "ffmpeg") -> dict:
    falas = [(t["ordem"], str(t.get("fala", ""))) for t in trechos]
    limites, acc = [], 0.0
    for t, d in zip(trechos, duracoes):
        limites.append((t["ordem"], acc, acc + d))
        acc += d
    ouvidas = _ouvir(video, settings, log, ffmpeg)
    rel = comparar(falas, limites, ouvidas)
    rel["texto_ouvido"] = " ".join(w[2].strip() for w in ouvidas)
    return rel


def resumo(rel: dict) -> list[str]:
    out = [f"escuta final: {rel['cobertura'] * 100:.0f}% das palavras do roteiro ouvidas"]
    for j in rel["juncoes"]:
        out.append(f"junção {j['de']}->{j['para']} ({j['t']:.1f} s): {j['problema']}")
    for x in rel["faltando"]:
        out.append(f"faltou (peça {x['peca']}, ~{x['t']:.1f} s): \"{x['palavras']}\"")
    for x in rel["sobrando"]:
        out.append(f"sobrou (peça {x['peca']}, {x['t']:.1f} s): \"{x['palavras']}\"")
    return out


if __name__ == "__main__":
    import sys

    from ..config import load_settings

    if len(sys.argv) != 3:
        sys.exit("uso: python -m worker.render.escuta <saida.mp4> <roteiro.json>")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    saida, roteiro = Path(sys.argv[1]), Path(sys.argv[2])
    rot = json.loads(roteiro.read_text(encoding="utf-8"))
    relp = saida.with_name(saida.stem + ".roteiro.json")
    rr = json.loads(relp.read_text(encoding="utf-8"))
    durs = [p["duracao_s"] for p in rr["pecas"]]
    s = load_settings()
    rel = escuta_final(saida, rot["trechos"], durs, s, logging.getLogger("escuta"), s.ffmpeg)
    for linha in resumo(rel):
        print(linha)
