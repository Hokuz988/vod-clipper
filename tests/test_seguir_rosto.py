"""Câmera virtual (worker/render/camera.py): segue o rosto, cabeça inteira no quadro, zoom que cabe no rosto."""
import re

import numpy as np

from worker.render.camera import (CamParams, H, W, _rdp, base_scale, camera_path, fit_zooms, out_to_raw,
                                  path_expr, smooth_follow)
from worker.render.engine import tracked_face_filter

BOX = [32, 36, 404, 292]  # janela da câmera da live do sonserina (pequena: ~6,6x de ampliação)


def _eval(expr: str, t: float) -> float:
    py = expr.replace("gte(t,", "_gte(t,").replace("lt(t,", "_lt(t,")
    return eval(py, {"t": t, "_gte": lambda a, b: float(a >= b), "_lt": lambda a, b: float(a < b)})


def _track(n=120, fps=12.0, x=None, y=None, w=0.25, h=0.5, nx_off=0.0):
    t = np.arange(n) / fps
    x = np.full(n, 0.47) if x is None else np.asarray(x, float)
    y = np.full(n, 0.55) if y is None else np.asarray(y, float)
    w = np.full(n, w) if np.isscalar(w) else np.asarray(w, float)
    h = np.full(n, h) if np.isscalar(h) else np.asarray(h, float)
    return {"versao": 3, "t": t.tolist(), "x": x.tolist(), "y": y.tolist(), "w": w.tolist(), "h": h.tolist(),
            "ex": x.tolist(), "ey": (y - 0.1).tolist(), "nx": (x + nx_off).tolist(), "box": BOX}


def _windows(track, segs, zooms, p, ramp=0.0):
    """(tau, cx, cy, ww, wh) em px da caixa para cada amostra do caminho."""
    bw, bh = BOX[2], BOX[3]
    s0 = base_scale(bw, bh)
    path = camera_path(track, segs, zooms, p, ramp)
    out = []
    for tau, cx, cy in path["pecas"]:
        for k, tk in enumerate(tau):
            z = 1.0 + sum((s - 1) for a, b, s in zooms if a <= tk <= b - 0.001)
            out.append((tk, cx[k] * bw, cy[k] * bh, W / (s0 * z), H / (s0 * z)))
    return path, out


def test_out_to_raw_pula_os_cortes():
    segs = [(1.0, 2.0), (6.0, 8.0)]
    assert np.allclose(out_to_raw([0.0, 0.5, 1.0, 2.5, 9.0], segs), [1.0, 1.5, 6.0, 7.5, 8.0])


def test_rdp_reduz_pontos_de_reta():
    t = np.linspace(0, 1, 50)
    assert _rdp(t, 2 * t, 0.001) == [0, 49]


def test_zona_morta_ignora_tremida_e_segue_quando_muda():
    v = 0.5 + 0.01 * np.sin(np.arange(60))
    assert np.ptp(smooth_follow(v, 12, 0.035, 0.28)) < 0.01
    v2 = np.concatenate([np.full(30, 0.3), np.full(30, 0.7)])
    assert smooth_follow(v2, 12, 0.035, 0.28)[-1] > 0.6


def test_rosto_inteiro_sempre_no_quadro_mesmo_balancando():
    # ele balança de um lado para o outro (rosto chega a 0,30 e 0,70 da caixa) com punch-ins no meio
    n = 240
    x = 0.5 + 0.2 * np.sin(np.arange(n) / 12 * 1.3)
    tr = _track(n, x=x)
    p = CamParams()
    fz = fit_zooms(tr, [(0.0, 20.0)], [(2.0, 5.0, 1.5), (9.0, 12.0, 1.38)], [1.0, 1.2, 1.38, 1.5], p)
    path, wins = _windows(tr, [(0.0, 20.0)], fz["planos"], p)
    assert path["fora"] == 0.0
    bw = BOX[2]
    for tk, cx, cy, ww, wh in wins:
        fx = np.interp(tk, tr["t"], x) * bw
        half = 0.25 * bw / 2
        assert cx - ww / 2 <= fx - half + 0.5 and fx + half - 0.5 <= cx + ww / 2, (tk, cx, ww, fx)


def test_punchin_nao_passa_do_teto_e_desce_quando_ele_chega_perto():
    # rosto normal = 0,25 da caixa; entre 4 e 6 s ele chega perto (0,34)
    n = 120
    w = np.where((np.arange(n) / 12 >= 4) & (np.arange(n) / 12 < 6), 0.34, 0.25)
    tr = _track(n, w=w)
    p = CamParams(rosto_max_largura=0.80)
    fz = fit_zooms(tr, [(0.0, 10.0)], [(1.0, 3.0, 1.5), (4.0, 6.0, 1.5)], [1.0, 1.5], p)
    win_w0 = W / base_scale(BOX[2], BOX[3])
    assert abs(fz["teto"] - 0.80 * win_w0 / (0.25 * BOX[2])) < 0.01
    by_start = {a: z for a, _, z in fz["planos"]}
    assert by_start[1.0] <= fz["teto"] + 1e-3
    assert by_start[4.0] < by_start[1.0]            # perto da câmera: zoom menor
    assert [a for a, _, _ in fz["punch"]] == [1.0] or by_start[4.0] < by_start[1.0]


def test_planos_cobrem_a_timeline_e_zoom_base_sobe_os_olhos():
    # olhos no meio da caixa (0,50): no zoom 1 ficariam a 50% do quadro; o base sobe para ~0,44
    tr = _track(120, y=np.full(120, 0.60), h=0.4, w=0.22)
    p = CamParams()
    fz = fit_zooms(tr, [(0.0, 10.0)], [(3.0, 5.0, 1.38)], [1.0, 1.2, 1.38, 1.5], p)
    planos = fz["planos"]
    assert planos[0][0] == 0.0 and planos[-1][1] == 10.0
    assert all(abs(x[1] - y[0]) < 1e-6 for x, y in zip(planos, planos[1:]))
    assert fz["base"] > 1.05
    _, wins = _windows(tr, [(0.0, 10.0)], planos, p)
    bh = BOX[3]
    tk, cx, cy, ww, wh = wins[10]                     # 0,33 s: plano base
    assert abs((0.5 * bh - (cy - wh / 2)) / wh - 0.44) < 0.02


def test_olhos_na_altura_pedida_quando_ha_espaco():
    tr = _track(60, y=np.full(60, 0.5), h=0.4)  # olhos em 0,4 da caixa
    p = CamParams(olhos_y=0.40, cabelo=0.0)
    _, wins = _windows(tr, [(0.0, 5.0)], [(0.0, 5.0, 1.3)], p)
    bh = BOX[3]
    tk, cx, cy, ww, wh = wins[20]
    assert abs((0.4 * bh - (cy - wh / 2)) / wh - 0.40) < 0.02


def test_cabelo_entra_no_quadro_quando_cabe():
    # olhos a 0,40 do quadro cortariam o cabelo; o quadro sobe (os olhos descem até olhos_y_max) para ele caber
    tr = _track(60, y=np.full(60, 0.55), h=0.5)
    p = CamParams(olhos_y=0.40, olhos_y_max=0.48, cabelo=0.35)
    _, wins = _windows(tr, [(0.0, 5.0)], [(0.0, 5.0, 1.15)], p)
    bh = BOX[3]
    tk, cx, cy, ww, wh = wins[20]
    eyes = 0.45 * bh
    hair_top = (0.55 - 0.25) * bh - 0.35 * 0.5 * bh
    top = cy - wh / 2
    assert top <= hair_top + 1.0 or abs((eyes - top) / wh - 0.48) < 0.01


def test_espaco_para_onde_ele_olha():
    # cabeça virada para a direita da imagem (nariz à direita do meio dos olhos): o quadro vai para a direita
    _, a = _windows(_track(60), [(0.0, 5.0)], [(0.0, 5.0, 1.2)], CamParams())
    _, b = _windows(_track(60, nx_off=0.05), [(0.0, 5.0)], [(0.0, 5.0, 1.2)], CamParams())
    assert b[30][1] > a[30][1] + 1.0


def test_trajetoria_antiga_sem_olhos_ainda_funciona():
    tr = _track(30)
    for k in ("h", "ex", "ey", "nx", "versao"):
        tr.pop(k)
    path = camera_path(tr, [(0.0, 2.5)], [], CamParams())
    assert path["pecas"] and path["fora"] == 0.0


def test_expressao_reproduz_o_caminho_e_salta_nos_cortes():
    n = 240
    tr = _track(n, x=0.4 + 0.2 * (np.arange(n) / n))
    path = camera_path(tr, [(1.0, 4.0), (10.0, 14.0)], [(1.0, 2.0, 1.2)], CamParams())
    e = path_expr(path["pecas"], 1)
    for tau, cx, _ in path["pecas"]:
        for k in range(0, len(tau), 7):
            assert abs(_eval(e, float(tau[k])) - cx[k]) < 0.004


def test_filtro_tem_denoise_lanczos_e_crop_com_trajetoria():
    tr = _track(36)
    f = tracked_face_filter(tr, [(0.0, 3.0)], [(0.5, 1.0, 1.2)], 0.0)
    assert f.startswith(f"[vcut]crop={BOX[2]}:{BOX[3]}:{BOX[0]}:{BOX[1]},hqdn3d=")
    assert "flags=lanczos" in f and "eval=frame" in f and "between(t,0.500" in f
    assert re.search(r"crop=1080:1920:x='clip\(", f) and "unsharp" in f and f.endswith("[zoomed]")
    assert tr["enquadramento_fora"] == 0.0


def test_parametros_vem_do_layout():
    p = CamParams.from_layout({"rosto_olhos_y": 0.38, "rosto_max_largura": 0.7, "modo": "x"})
    assert p.olhos_y == 0.38 and p.rosto_max_largura == 0.7 and p.margem == CamParams().margem
