"""Estudo de GIFs/inserts nas refs (2026-11-25).

Divide um vídeo vertical em planos (cortes duros, pop de card, troca de punch-in), mede cada plano e gera folhas
para anotação humana: cada quadro da folha é um plano, com 3 frames (início, meio, fim) e as palavras faladas
perto dele (com o tempo de cada palavra na zona do início do plano, para medir o atraso do insert).

uso: python -I segmentar.py <id> <video> <transcricao.json> <pasta_saida>
grava <pasta_saida>/segmentos/<id>.json e <pasta_saida>/folhas/<id>_p<N>.jpg
"""
import json
import os
import subprocess
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

TW, TH = 144, 256          # miniatura (9:16)
YUNET = r"D:\vod-clipper\tools\modelos\face_detection_yunet_2023mar.onnx"
FONTE = r"D:\vod-clipper-assets\fontes\FiraSans-SemiBold.ttf"


def probe(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,r_frame_rate:format=duration", "-of", "json", video],
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    num, den = d["streams"][0]["r_frame_rate"].split("/")
    return float(d["format"]["duration"]), float(num) / float(den)


def frames(video, fps):
    """Todas as frames em TW x TH (rgb). fps fixo para o tempo ser exato."""
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", video, "-vf", f"fps={fps:.3f},scale={TW}:{TH}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    n = TW * TH * 3
    out = []
    while True:
        b = p.stdout.read(n)
        if len(b) < n:
            break
        out.append(np.frombuffer(b, np.uint8).reshape(TH, TW, 3))
    p.wait()
    return np.stack(out)


def audio_flux(video):
    """Fluxo espectral (10 ms) normalizado pela mediana: pico = transiente (SFX, impacto, som de meme)."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True, check=True)
    x = np.frombuffer(p.stdout, np.int16).astype(np.float32) / 32768
    if len(x) < 2048:
        return np.zeros(1), np.zeros(1)
    hop, win = 160, 512
    nfr = 1 + (len(x) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(nfr)[:, None]
    spec = np.abs(np.fft.rfft(x[idx] * np.hanning(win), axis=1))
    logm = np.log1p(spec * 100)
    flux = np.maximum(0, np.diff(logm, axis=0)).sum(axis=1)
    flux = np.concatenate([[0], flux])
    rms = np.sqrt((x[idx] ** 2).mean(axis=1) + 1e-12)
    return flux / (np.median(flux) + 1e-9), 20 * np.log10(rms + 1e-9)


def cortes(fr, fps):
    """Cortes no estilo ContentDetector (média de |dH|,|dS|,|dV|) com limiar adaptativo; junta cortes < 0,1 s."""
    hsv = np.stack([cv2.cvtColor(f, cv2.COLOR_RGB2HSV) for f in fr]).astype(np.int16)
    d = np.abs(np.diff(hsv, axis=0)).mean(axis=(1, 2, 3))
    d = np.concatenate([[0], d])
    cuts = []
    for i in range(1, len(d)):
        prev = d[max(0, i - 12):i]
        base = np.median(prev) if len(prev) else 0
        if d[i] > 16 and d[i] > 3.0 * base + 4:
            t = i / fps
            if not cuts or t - cuts[-1] >= 0.1:
                cuts.append(t)
    return cuts, d


def palavras(tr):
    w = []
    for s in tr:
        for a, b, txt in s.get("words", []):
            txt = txt.strip()
            if txt:
                w.append((float(a), float(b), txt))
    return w


def main():
    fid, video, trp, out = sys.argv[1:5]
    os.makedirs(os.path.join(out, "segmentos"), exist_ok=True)
    os.makedirs(os.path.join(out, "folhas"), exist_ok=True)
    dur, fps_src = probe(video)
    fps = 30.0
    fr = frames(video, fps)
    n = len(fr)
    dur = n / fps
    cuts, dvals = cortes(fr, fps)
    flux, rmsdb = audio_flux(video)
    words = palavras(json.load(open(trp, encoding="utf-8"))) if trp and os.path.exists(trp) else []

    det = cv2.FaceDetectorYN.create(YUNET, "", (TW * 2, TH * 2), 0.6, 0.3, 50)

    def rosto(img):
        big = cv2.resize(img, (TW * 2, TH * 2))
        _, faces = det.detect(cv2.cvtColor(big, cv2.COLOR_RGB2BGR))
        if faces is None or len(faces) == 0:
            return 0.0, None
        f = max(faces, key=lambda r: r[2] * r[3])
        return float(f[2] / (TW * 2)), float((f[1] + f[3] * 0.4) / (TH * 2))

    bounds = [0.0] + cuts + [dur]
    segs = []
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        ia, ib = int(round(a * fps)), max(int(round(b * fps)) - 1, int(round(a * fps)))
        ib = min(ib, n - 1)
        im = (ia + ib) // 2
        fw, fy = rosto(fr[im])
        gray = cv2.cvtColor(fr[im], cv2.COLOR_RGB2GRAY)
        sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        g = fr[ia:ib + 1].astype(np.int16).mean(axis=3)
        mov = float(np.abs(np.diff(g, axis=0)).mean()) if len(g) > 1 else 0.0
        fa, fb = int(max(0, (a - 0.05) * 100)), int(min(len(flux), (a + 0.2) * 100))
        onset = float(flux[fa:fb].max()) if fb > fa else 0.0
        fala = [w for w in words if w[0] < b and w[1] > a]
        segs.append({"i": i, "ini": round(a, 3), "fim": round(b, 3), "dur": round(b - a, 3),
                     "rosto_w": round(fw, 3), "rosto_y": round(fy, 3) if fy else None,
                     "nitidez": round(sharp, 1), "mov": round(mov, 2), "onset": round(onset, 2),
                     "corte_forca": round(float(dvals[min(ia, n - 1)]), 1),
                     "fala_dentro": " ".join(w[2] for w in fala)})
    json.dump({"id": fid, "video": video, "dur": round(dur, 3), "fps": fps, "segmentos": segs,
               "palavras": [[round(a, 2), round(b, 2), t] for a, b, t in words]},
              open(os.path.join(out, "segmentos", fid + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # ---- folhas: 3 planos por linha, 4 linhas por folha
    try:
        f_h = ImageFont.truetype(FONTE, 17)
        f_t = ImageFont.truetype(FONTE, 14)
    except OSError:
        f_h = f_t = ImageFont.load_default()
    COLS, ROWS, PAD = 3, 4, 10
    tile_w, txt_h = TW * 3 + 6, 92
    tile_h = 24 + TH + txt_h
    per = COLS * ROWS
    for p in range(0, len(segs), per):
        page = Image.new("RGB", (COLS * (tile_w + PAD) + PAD, ROWS * (tile_h + PAD) + PAD + 30), "white")
        dr = ImageDraw.Draw(page)
        dr.text((PAD, 6), f"{fid}  folha {p // per + 1}/{(len(segs) - 1) // per + 1}   (cinza = antes/depois do plano,"
                          f" preto = dentro; [t] = início da palavra)", fill="black", font=f_t)
        for k, s in enumerate(segs[p:p + per]):
            cx = PAD + (k % COLS) * (tile_w + PAD)
            cy = 30 + PAD + (k // COLS) * (tile_h + PAD)
            a, b = s["ini"], s["fim"]
            ia, ib = int(round(a * fps)), min(int(round(b * fps)) - 1, n - 1)
            ib = max(ib, ia)
            q = max(1, min(3, (ib - ia) // 4))
            picks = [min(ia + q, ib), (ia + ib) // 2, max(ib - q, ia)]
            for j, fi in enumerate(picks):
                page.paste(Image.fromarray(fr[min(fi, n - 1)]), (cx + j * (TW + 3), cy + 24))
            hdr = f"#{s['i']:02d}  {a:.2f}-{b:.2f} ({s['dur']:.2f}s)  rosto={s['rosto_w']:.2f}  mov={s['mov']:.1f}  som={s['onset']:.1f}"
            dr.rectangle([cx, cy, cx + tile_w, cy + 22], fill=(235, 225, 255))
            dr.text((cx + 4, cy + 3), hdr, fill="black", font=f_h)
            # palavras: 1,2 s antes até 0,3 s depois
            zona = [w for w in words if w[1] > a - 1.2 and w[0] < b + 0.3]
            x, y = cx + 2, cy + 24 + TH + 3
            for wa, wb, t in zona:
                dentro = wa < b and wb > a
                perto = abs(wa - a) <= 1.0 or (dentro and wa - a <= 0.6)
                tok = (f"[{wa:.2f}]" if perto else "") + t + " "
                cor = (0, 0, 0) if dentro else (150, 150, 150)
                wpx = dr.textlength(tok, font=f_t)
                if x + wpx > cx + tile_w:
                    x, y = cx + 2, y + 17
                    if y > cy + tile_h - 16:
                        break
                dr.text((x, y), tok, fill=cor, font=f_t)
                x += wpx
        page.save(os.path.join(out, "folhas", f"{fid}_p{p // per + 1}.jpg"), quality=88)
    print(fid, "planos", len(segs), "folhas", (len(segs) - 1) // per + 1, flush=True)


if __name__ == "__main__":
    main()
