"""Câmera virtual sobre a janela da câmera do streamer: decide o zoom de cada plano e onde fica o quadro 9:16.

Pedidos do cliente: "a câmera deve seguir o meu rosto" (2026-11-24) e "melhora o enquadramento da facecam"
(2026-11-25). Problemas do enquadramento anterior (sonserina_do_zero_v2): zona morta medida na caixa inteira
(14 px numa janela visível de ~126 px = o rosto andava 11% do quadro antes da câmera reagir e encostava na borda),
topo da cabeça cortado nos punch-ins (o recorte "descia" para a base da caixa), rosto em até 80% da largura.

Entrada: trajetória do rosto (facecam.track_face, tempos do clipe bruto, frações da caixa), cortes de silêncio
(segs, tempos do bruto) e punch-ins (tempos da timeline final). Regras de composição, em ordem de prioridade:
  1. o rosto inteiro (caixa do YuNet + 'margem') nunca sai do quadro (regra dura);
  2. olhos na altura 'olhos_y' do quadro (REF03 medida: mediana 0,38; REF05: 0,42). A câmera da live costuma ter
     os olhos no meio da janela (0,50): no zoom 1 não há folga para subir o rosto, então todo plano tem um ZOOM
     BASE mínimo que põe os olhos em 'olhos_y_base', sem o rosto passar de 'rosto_base_max_largura';
  3. o topo do cabelo fica no quadro quando dá, deixando os olhos descerem até 'olhos_y_max' no máximo;
  4. espaço para o lado em que ele olha (nariz fora do meio dos olhos = cabeça virada);
  5. punch-in limitado para o rosto ocupar no máximo 'rosto_max_largura' do quadro (REF03: mediana 0,67, p90 0,80);
  6. câmera parada enquanto o rosto anda menos que a zona morta (medida no QUADRO) e deslizando sem atraso
     quando ele se mexe (suavização ida e volta: o vídeo já está gravado).
"""
from __future__ import annotations

from dataclasses import dataclass, fields

import numpy as np

W, H = 1080, 1920
FPS_PATH = 30.0  # amostras por segundo do caminho da câmera (o ffmpeg interpola linear entre os pontos-chave)


@dataclass
class CamParams:
    olhos_y: float = 0.40           # altura dos olhos no quadro (0 = topo)
    olhos_y_max: float = 0.46       # até onde os olhos podem descer para o cabelo caber
    olhos_y_base: float = 0.44      # o zoom base sobe o rosto até os olhos ficarem aqui
    rosto_base_max_largura: float = 0.70  # ... sem o rosto passar desta largura no zoom base
    rosto_max_largura: float = 0.80  # largura máxima da caixa do rosto no quadro (teto do punch-in)
    margem: float = 0.04            # folga mínima do rosto até a borda (fração do quadro)
    cabelo: float = 0.35            # topo do cabelo = topo da caixa do rosto - cabelo x altura do rosto
    olhar_espaco: float = 0.03      # deslocamento máximo para o lado do olhar (fração da largura do quadro)
    zona_morta: float = 0.05        # fração da largura do quadro no zoom 1
    suavizacao_s: float = 0.30      # sigma da gaussiana do caminho

    _KEYS = {"olhos_y": "rosto_olhos_y", "olhos_y_max": "rosto_olhos_y_max", "olhos_y_base": "rosto_olhos_y_base",
             "rosto_base_max_largura": "rosto_base_max_largura",
             "rosto_max_largura": "rosto_max_largura", "margem": "rosto_margem", "cabelo": "rosto_cabelo",
             "olhar_espaco": "rosto_olhar_espaco", "zona_morta": "rosto_zona_morta",
             "suavizacao_s": "rosto_suavizacao_s"}

    @classmethod
    def from_layout(cls, lay: dict) -> "CamParams":
        kw = {f.name: float(lay[cls._KEYS[f.name]]) for f in fields(cls)
              if f.name in cls._KEYS and cls._KEYS[f.name] in lay}
        return cls(**kw)


def base_scale(bw: int, bh: int) -> float:
    """Zoom 1 = a caixa preenche o quadro 9:16 (altura inteira, ou a largura se a caixa for estreita)."""
    return max(H / bh, W / bw)


def out_to_raw(tau, segs: list[tuple[float, float]]) -> np.ndarray:
    """Tempo da timeline final (depois dos cortes de silêncio) -> tempo do clipe bruto."""
    tau = np.atleast_1d(np.asarray(tau, float))
    lens = np.array([b - a for a, b in segs])
    starts = np.concatenate([[0.0], np.cumsum(lens)[:-1]])
    i = np.clip(np.searchsorted(starts, tau, side="right") - 1, 0, len(segs) - 1)
    a = np.array([s[0] for s in segs])
    return a[i] + np.minimum(tau - starts[i], lens[i])


def smooth_follow(v: np.ndarray, fps: float, dead: float, sigma_s: float) -> np.ndarray:
    """Fica parada enquanto o alvo anda dentro da zona morta ('dead', mesma unidade de v); quando sai, vai atrás.
    Depois suaviza sem atraso (gaussiana ida e volta)."""
    c = np.empty_like(v, dtype=float)
    cur = float(v[0])
    for i, x in enumerate(v):
        d = x - cur
        if abs(d) > dead:
            cur += d - np.sign(d) * dead
        c[i] = cur
    return gauss(c, fps, sigma_s)


def gauss(v: np.ndarray, fps: float, sigma_s: float) -> np.ndarray:
    if sigma_s <= 0 or len(v) < 3:
        return np.asarray(v, float)
    r = max(1, int(round(sigma_s * fps * 3)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / (sigma_s * fps)) ** 2)
    k /= k.sum()
    return np.convolve(np.pad(np.asarray(v, float), r, mode="edge"), k, mode="valid")


def _signals(track: dict) -> dict:
    """Sinais do rosto em px da caixa. Trajetórias antigas (sem altura/olhos/nariz) ganham estimativas."""
    bw, bh = track["box"][2], track["box"][3]
    x = np.asarray(track["x"], float) * bw
    y = np.asarray(track["y"], float) * bh
    w = np.asarray(track["w"], float) * bw
    h = np.asarray(track["h"], float) * bh if "h" in track else w * 1.35
    ex = np.asarray(track["ex"], float) * bw if "ex" in track else x
    ey = np.asarray(track["ey"], float) * bh if "ey" in track else y - 0.12 * h
    nx = np.asarray(track["nx"], float) * bw if "nx" in track else ex
    return {"t": np.asarray(track["t"], float), "x": x, "y": y, "w": w, "h": h, "ex": ex, "ey": ey, "nx": nx}


def fit_zooms(track: dict, segs: list[tuple[float, float]], zooms: list[tuple[float, float, float]],
              levels: list[float], p: CamParams, duration: float | None = None) -> dict:
    """Zoom de cada plano, cobrindo a timeline inteira.

    - zoom base (fora dos punch-ins): o menor que põe os olhos em 'olhos_y_base', limitado por
      'rosto_base_max_largura'; calculado por plano (se ele chega perto da câmera, o base daquele plano desce);
    - punch-ins: os níveis do template são comprimidos para [base, teto] (a diferença entre eles continua
      visível) e cada um desce mais se, naquele plano, o rosto passaria de 'rosto_max_largura'.
    Devolve {"punch": [(a, b, z)] (só os punch-ins, para SFX e relatório), "planos": [(a, b, z)] (cobertura
    completa, base + punch-ins, para o filtro), "base": z base típico, "teto": teto típico}."""
    bw, bh = track["box"][2], track["box"][3]
    s0 = base_scale(bw, bh)
    win_w0, win_h0 = W / s0, H / s0
    sg = _signals(track)
    total = duration if duration is not None else sum(b - a for a, b in segs)

    def shot_stats(a: float, b: float) -> tuple[float, float]:
        tau = np.linspace(a, b, max(2, int((b - a) * 12) + 1))
        r = out_to_raw(tau, segs)
        return (float(np.percentile(np.interp(r, sg["t"], sg["w"]), 90)),
                float(np.percentile(np.interp(r, sg["t"], sg["ey"]), 75)))

    def base_for(w_face: float, ey: float) -> float:
        # olhos em olhos_y_base sem o quadro passar da base da caixa: ey + (1 - oy) * wh <= bh
        z_eyes = win_h0 * (1 - p.olhos_y_base) / max(bh - ey, 1.0)
        z_cap = p.rosto_base_max_largura * win_w0 / max(w_face, 1.0)
        return max(1.0, min(z_eyes, z_cap))

    w_med, ey_med = float(np.median(sg["w"])), float(np.median(sg["ey"]))
    base = base_for(w_med, ey_med)
    cap = max(base, p.rosto_max_largura * win_w0 / max(w_med, 1.0))
    zmax = max([float(x) for x in levels] + [z for *_, z in zooms] + [1.0])
    span = (cap - base) / (zmax - 1) if zmax > 1 else 0.0
    punch, planos, t0 = [], [], 0.0
    for a, b, z in sorted(zooms):
        if a > t0 + 1e-3:
            planos.append((t0, a, None))
        planos.append((a, b, base + (z - 1) * span))
        t0 = b
    if total > t0 + 1e-3:
        planos.append((t0, total, None))
    out = []
    for a, b, z in planos:
        w90, ey75 = shot_stats(a, b)
        zb = base_for(w90, ey75)
        if z is None:  # plano base
            out.append((round(a, 3), round(b, 3), round(zb, 3)))
            continue
        z2 = round(min(z, max(zb, p.rosto_max_largura * win_w0 / max(w90, 1.0))), 3)
        if z2 > zb + 0.03:
            punch.append((round(a, 3), round(b, 3), z2))
            out.append(punch[-1])
        else:  # o punch-in não caberia: vira plano base
            out.append((round(a, 3), round(b, 3), round(zb, 3)))
    return {"punch": punch, "planos": [x for x in out if x[1] - x[0] > 1e-3], "base": round(base, 3),
            "teto": round(cap, 3)}


def zoom_at(tau: np.ndarray, zooms: list[tuple[float, float, float]], ramp: float = 0.0) -> np.ndarray:
    """O mesmo fator de engine._zoom_expr, em numpy."""
    z = np.ones_like(tau, dtype=float)
    for a, b, s in zooms:
        inside = (tau >= a) & (tau <= (b if ramp > 0 else b - 0.001))
        f = np.minimum(1.0, (tau - a) / ramp) if ramp > 0 else 1.0
        z += np.where(inside, (s - 1) * f, 0.0)
    return z


def camera_path(track: dict, segs: list[tuple[float, float]], zooms: list[tuple[float, float, float]],
                p: CamParams, ramp: float = 0.0) -> dict:
    """Centro do quadro (frações da caixa) na timeline final, em pedaços contínuos separados nos cortes e nas
    trocas de zoom. Devolve {"pecas": [(t[], x[], y[])], "fora": fração do tempo em que o rosto não cabe}."""
    bw, bh = track["box"][2], track["box"][3]
    s0 = base_scale(bw, bh)
    sg = _signals(track)
    t = sg["t"]
    fps = 1.0 / float(np.median(np.diff(t))) if len(t) > 1 else 12.0
    dead = p.zona_morta * W / s0
    sx = smooth_follow(sg["x"], fps, dead, p.suavizacao_s)           # horizontal: centro do rosto
    sy = smooth_follow(sg["ey"], fps, dead, p.suavizacao_s)           # vertical: altura dos olhos
    gaze = gauss(np.clip((sg["nx"] - sg["ex"]) / np.maximum(sg["w"], 1.0) / 0.15, -1, 1), fps, 0.5)
    # caixa do rosto para as regras duras: suavizada de leve, sem zona morta (não pode ficar para trás)
    L, R = gauss(sg["x"] - sg["w"] / 2, fps, 0.12), gauss(sg["x"] + sg["w"] / 2, fps, 0.12)
    T, B = gauss(sg["y"] - sg["h"] / 2, fps, 0.12), gauss(sg["y"] + sg["h"] / 2, fps, 0.12)

    total = sum(b - a for a, b in segs)
    cuts = np.cumsum([b - a for a, b in segs])[:-1].tolist()
    marks = sorted({0.0, total, *cuts, *[v for a, b, _ in zooms for v in (a, b)]})
    marks = [m for m in marks if 0.0 <= m <= total]
    pecas, bad, n = [], 0, 0
    for A, Bm in zip(marks, marks[1:]):
        if Bm - A < 1e-3:
            continue
        tau = np.append(np.arange(A, Bm, 1.0 / FPS_PATH), Bm - 1e-3)
        r = out_to_raw(tau, segs)
        f = {k: np.interp(r, t, v) for k, v in (("sx", sx), ("sy", sy), ("g", gaze), ("ey", sg["ey"]),
                                                 ("L", L), ("R", R), ("T", T), ("B", B))}
        z = zoom_at(tau, zooms, ramp)
        ww, wh = W / (s0 * z), H / (s0 * z)
        m, mv = p.margem * ww, p.margem * wh
        # horizontal: rosto no meio + um pouco de espaço para onde ele olha; rosto inteiro dentro
        cx = f["sx"] + p.olhar_espaco * f["g"] * ww
        lo, hi = f["R"] + m - ww / 2, f["L"] - m + ww / 2
        cx = np.where(lo <= hi, np.clip(cx, lo, hi), (f["L"] + f["R"]) / 2)
        # vertical: olhos em olhos_y; sobe o quadro para o cabelo caber (até olhos_y_max); rosto inteiro dentro
        cy = f["sy"] + (0.5 - p.olhos_y) * wh
        hair = f["T"] - p.cabelo * (f["B"] - f["T"])
        cy = np.minimum(cy, np.maximum(hair + wh / 2, f["sy"] + (0.5 - p.olhos_y_max) * wh))
        lo, hi = f["B"] + mv - wh / 2, f["T"] - mv + wh / 2
        cy = np.where(lo <= hi, np.clip(cy, lo, hi), (f["T"] + f["B"]) / 2)
        # o quadro não pode sair da caixa (mostraria preto): aqui o rosto pode encostar se ele sair da câmera
        cx = np.clip(cx, ww / 2, bw - ww / 2)
        cy = np.clip(cy, wh / 2, bh - wh / 2)
        out = ((f["L"] < cx - ww / 2 - 1) | (f["R"] > cx + ww / 2 + 1)
               | (f["T"] < cy - wh / 2 - 1) | (f["B"] > cy + wh / 2 + 1))
        bad += int(out.sum())
        n += len(tau)
        pecas.append((tau, cx / bw, cy / bh))
    return {"pecas": pecas, "fora": round(bad / max(n, 1), 4)}


def _rdp(t, v, tol: float) -> list[int]:
    """Ramer-Douglas-Peucker: poucos pontos-chave que reproduzem a curva com erro <= tol."""
    keep = [0, len(t) - 1]
    stack = [(0, len(t) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        seg = v[i] + (v[j] - v[i]) * (t[i + 1:j] - t[i]) / max(t[j] - t[i], 1e-9)
        err = np.abs(v[i + 1:j] - seg)
        k = int(np.argmax(err))
        if err[k] > tol:
            m = i + 1 + k
            keep.append(m)
            stack += [(i, m), (m, j)]
    return sorted(set(keep))


def path_expr(pecas: list[tuple[np.ndarray, np.ndarray, np.ndarray]], which: int, tol: float = 0.002) -> str:
    """Pedaços contínuos -> expressão do ffmpeg em 't', linear por partes; salta nos limites dos pedaços."""
    terms, last, end = [], 0.5, 0.0
    for pc in pecas:
        tt, vv = np.asarray(pc[0], float), np.asarray(pc[which], float)
        if len(tt) < 2:
            continue
        idx = _rdp(tt, vv, tol)
        a0 = float(tt[0])
        for k, (i0, i1) in enumerate(zip(idx, idx[1:])):
            A = a0 if k == 0 else float(tt[i0])
            Bt = float(tt[i1]) if i1 < len(tt) - 1 else float(tt[-1]) + 1e-3  # o último ponto fecha o pedaço
            if Bt - A < 1e-4:
                continue
            slope = (vv[i1] - vv[i0]) / max(float(tt[i1] - tt[i0]), 1e-6)
            terms.append(f"gte(t,{A:.3f})*lt(t,{Bt:.3f})*({vv[i0]:.4f}+(t-{A:.3f})*{slope:.5f})")
        last, end = float(vv[-1]), max(end, float(tt[-1]) + 1e-3)
    terms.append(f"gte(t,{end:.3f})*{last:.4f}")
    return "(" + "+".join(terms) + ")"
