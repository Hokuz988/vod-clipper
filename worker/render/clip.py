"""Renderiza os clipes de um job no template escolhido (vertical 1080x1920), registrando desvios do DNA."""
from __future__ import annotations

import copy
import json
import logging
from pathlib import Path

from ..config import REPO_ROOT, Settings
from ..stages.transcribe import load_transcript
from ..util import read_json, write_json_atomic
from .engine import (Plan, Word, audio_rms_db, ffprobe_info, group_words, keep_segments, keep_segments_energy,
                     pick_highlights, plan_punchins, remap_words, render, zooms_on_cuts)
from .facecam import detect_face_center_x, detect_facecam


def load_template(name: str) -> dict:
    p = REPO_ROOT / "templates" / f"{name}.json"
    if not p.exists():
        raise FileNotFoundError(f"template não encontrado: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def clip_words(segs: list[dict], start: float, end: float) -> list[Word]:
    out = []
    for sg in segs:
        for w in sg.get("words") or []:
            if w[0] >= start - 0.05 and w[1] <= end + 0.3:
                out.append(Word(max(0.0, w[0] - start), w[1] - start, w[2]))
    return out


def load_corrections() -> list[tuple[list[str], list[str]]]:
    p = REPO_ROOT / "templates" / "correcoes.json"
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding="utf-8"))
    pairs = [(k.lower().split(), v.split()) for k, v in d.items() if not k.startswith("_")]
    return sorted(pairs, key=lambda kv: -len(kv[0]))  # frases mais longas primeiro


def _bare(t: str) -> str:
    return t.strip().strip(".,!?;:…\"'").lower()


def apply_corrections(words: list[Word], pairs) -> list[Word]:
    """Troca sequências de palavras erradas pelas certas, mantendo os tempos (e a pontuação final)."""
    if not pairs:
        return words
    out = list(words)
    i = 0
    while i < len(out):
        for wrong, right in pairs:
            n = len(wrong)
            if [_bare(w.text) for w in out[i:i + n]] == wrong:
                tail = out[i + n - 1].text.strip()[len(out[i + n - 1].text.strip().rstrip(".,!?;:…")):]
                new = []
                for k, r in enumerate(right):
                    src = out[i + min(k, n - 1)]
                    txt = (" " + r) + (tail if k == len(right) - 1 else "")
                    new.append(Word(src.start, src.end, txt))
                out[i:i + n] = new
                i += len(right) - 1
                break
        i += 1
    return out


def snap_onsets(words: list[Word], rms_db, hop: float = 0.05, look_back: float = 0.35) -> list[Word]:
    """O Whisper marca o início das palavras um pouco tarde depois de pausas: puxa o início para onde a voz
    realmente começa no áudio (subida de volume), olhando até look_back s para trás."""
    import numpy as np

    if rms_db is None or not len(rms_db) or not words:
        return words
    idx = [int(w.start / hop) for w in words if int(w.start / hop) < len(rms_db)]
    voice = float(np.median(rms_db[idx])) if idx else -20.0
    thr = voice - 12
    out, prev_end = [], -1.0
    for w in words:
        start = w.start
        if w.start - prev_end > 0.08:  # só após pausa (no meio da fala os tempos são contínuos)
            i = int(w.start / hop)
            j = i
            floor = int(max(prev_end + 0.02, w.start - look_back) / hop)
            while j - 1 >= max(0, floor) and j - 1 < len(rms_db) and rms_db[j - 1] > thr:
                j -= 1
            start = min(w.start, j * hop)
        out.append(Word(round(start, 3), w.end, w.text))
        prev_end = w.end
    return out


def snap_to_frames(segs: list[tuple[float, float]], fps: int, clip_dur: float) -> list[tuple[float, float]]:
    """Alinha cada corte à grade de frames do render.

    Sem isso, trim (vídeo) arredonda cada pedaço para frames inteiros e atrim (áudio) não: com 10-20 cortes de
    silêncio por trecho o áudio escorrega dezenas a centenas de ms (dessincronia do v3). O início arredonda para
    baixo e o fim para cima, para nunca comer o começo nem o fim de uma palavra."""
    import math
    out: list[tuple[float, float]] = []
    last = math.floor(clip_dur * fps) / fps
    for a, b in segs:
        a2 = math.floor(a * fps + 1e-6) / fps
        b2 = min(math.ceil(b * fps - 1e-6) / fps, last)
        if out and a2 <= out[-1][1]:      # encostou no anterior: funde
            out[-1] = (out[-1][0], max(out[-1][1], b2))
        elif b2 - a2 >= 1.0 / fps:
            out.append((a2, b2))
    return out


def plan_clip(spec: dict, words: list[Word], clip_dur: float, seed: int, rms_db=None,
              hard_start: float | None = None, hard_end: float | None = None, hold_end: float = 0.0,
              nominal: tuple[float, float] | None = None, strict_edges: bool = False) -> Plan:
    rit = spec.get("ritmo", {})
    words = snap_onsets(words, rms_db, look_back=float(rit.get("onset_olhar_para_tras_s", 0.35)))
    if rit.get("corte_por_energia") and rms_db is not None and len(rms_db) and words:
        segs = keep_segments_energy(words, clip_dur, float(rit.get("pausa_max_s", 0.45)), rms_db,
                                    hard_start=hard_start, hard_end=hard_end, hold_end=hold_end,
                                    nominal=nominal, strict_end=strict_edges)
    else:
        segs = keep_segments(words, clip_dur, float(rit.get("pausa_max_s", 0.4)), float(rit.get("respiro_s", 0.1)),
                             rms_db=rms_db, hard_start=hard_start, hard_end=hard_end,
                             word_tail=float(rit.get("margem_fim_palavra_s", 0.05)))
    segs = snap_to_frames(segs, int(spec.get("render", {}).get("fps", 30)), clip_dur)
    rw = remap_words(words, segs)
    duration = round(sum(b - a for a, b in segs), 3)
    cap = spec.get("legendas", {})
    groups = group_words(rw, int(cap.get("palavras_por_tela", 3)), int(cap.get("max_caracteres", 20)))
    mov = spec.get("movimento", {})
    zooms = plan_punchins(groups, rw, mov, duration, seed)
    if mov.get("trocar_no_corte"):
        cuts, acc = [], 0.0
        for a, b in segs[:-1]:
            acc += b - a
            cuts.append(acc)
        zooms = zooms_on_cuts(zooms, cuts, [float(x) for x in mov.get("niveis", [1.0, 1.3])], duration)
    hls = pick_highlights(rw, (1, 3)) if cap.get("destaque_por_escala") or cap.get("cor_destaque") else set()
    return Plan(segments=segs, words=rw, duration=duration, zooms=zooms, highlights=hls)


def render_job(s: Settings, job_id: str, template: str, only: list[int] | None, log: logging.Logger) -> list[dict]:
    spec0 = load_template(template)
    out_dir = s.outputs_dir / job_id
    meta = read_json(out_dir / "metadata.json")
    segs = load_transcript(s.jobs_dir / job_id)
    vdir = out_dir / f"vertical_{template}"
    vdir.mkdir(exist_ok=True)
    fonts = s.assets_dir / "fontes"
    results = []
    corrections = load_corrections()
    for n, c in enumerate(meta["clips"], 1):
        if only and n not in only:
            continue
        src = out_dir / c["file"]
        info = ffprobe_info(src)
        spec = copy.deepcopy(spec0)
        desvios = []
        cam = detect_facecam(src, info["dur"], s.ffmpeg)
        face_x = None
        lay = spec["layout"]
        if cam is not None:
            if cam[3] / info["h"] < float(lay.get("cam_min_altura_para_tela_cheia", 0.45)):
                lay["modo"] = lay.get("fallback_cam_pequena", "split_cam_cima")
                desvios.append({"regra_dna": "formato.layout", "esperado": "tela_cheia_rosto",
                                "aplicado": lay["modo"],
                                "motivo": f"câmera ocupa só {cam[3] / info['h']:.0%} da altura da live (janela "
                                          f"{cam[2]}x{cam[3]}); ampliar para tela cheia ficaria borrado"})
        else:
            face_x = detect_face_center_x(src, info["dur"], s.ffmpeg)
            if face_x is None:
                desvios.append({"regra_dna": "formato.layout", "esperado": "rosto centralizado",
                                "aplicado": "crop central", "motivo": "rosto não detectado"})
        words = apply_corrections(clip_words(segs, c["start"], c["end"]), corrections)
        plan = plan_clip(spec, words, info["dur"], seed=n, rms_db=audio_rms_db(src, s.ffmpeg))
        if spec.get("planos_v3"):  # DNA v3: flash branco na abertura (REF03/REF_CLAUDE @0) + contexto do Curador
            plan.flashes.append(0.0)
            plan.context_text = str(c.get("contexto_tela") or "")
        for k in spec.get("nao_aplicado_v1", []):
            desvios.append({"regra_dna": k.split(" ")[0], "aplicado": "não aplicado na v1", "motivo": k})
        out = vdir / c["file"]
        log.info("render %d/%d: %s (%.1fs -> %.1fs, layout %s, %d punch-ins)", n, len(meta["clips"]), c["file"],
                 info["dur"], plan.duration, lay["modo"], len(plan.zooms))
        render(src, plan, spec, cam if lay["modo"] != "tela_cheia_rosto" else None, face_x, out,
               vdir / "_work" / Path(c["file"]).stem, log, s.ffmpeg, fonts)
        roteiro = {"corte_id": c.get("corte_id", c["id"]), "template": template, "arquivo": out.name,
                   "duracao_original_s": round(info["dur"], 2), "duracao_final_s": plan.duration,
                   "segmentos": [{"in": a, "out": b} for a, b in plan.segments],
                   "enquadramento": {"layout": lay["modo"], "camera": cam, "rosto_x": face_x, "regra_dna": "formato"},
                   "zooms": [{"in": a, "out": b, "escala": z, "regra_dna": "movimento"} for a, b, z in plan.zooms],
                   "desvios": desvios}
        write_json_atomic(vdir / f"{Path(c['file']).stem}.roteiro.json", roteiro)
        results.append(roteiro)
    return results
