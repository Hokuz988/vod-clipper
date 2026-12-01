"""Acha a janela da câmera do streamer pela moldura colorida (padrão: roxa) em frames do clipe."""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np


def frames_at(video: Path, times: list[float], ffmpeg: str = "ffmpeg") -> list[np.ndarray]:
    out = []
    for t in times:
        cp = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video),
                             "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        if cp.returncode == 0 and cp.stdout:
            img = cv2.imdecode(np.frombuffer(cp.stdout, np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                out.append(img)
    return out


def find_frame_box(img: np.ndarray, hue_range=(125, 160), min_sat=90, min_val=90) -> tuple[int, int, int, int] | None:
    """Maior retângulo ~4:3/16:9 formado por pixels da cor da moldura. Retorna (x, y, w, h) da área interna."""
    h, w = img.shape[:2]
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (hue_range[0], min_sat, min_val), (hue_range[1], 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        if bw < w * 0.12 or bh < h * 0.12 or bw > w * 0.6 or bh > h * 0.75:
            continue
        ar = bw / bh
        if not 1.1 <= ar <= 1.9:
            continue
        # a moldura é um contorno "oco": pouca cor no miolo
        inner = mask[y + bh // 6: y + bh * 5 // 6, x + bw // 6: x + bw * 5 // 6]
        if inner.size and inner.mean() > 60:
            continue
        # bordas: as 4 laterais precisam ter bastante cor
        border = [mask[y:y + 6, x:x + bw].mean(), mask[y + bh - 6:y + bh, x:x + bw].mean(),
                  mask[y:y + bh, x:x + 6].mean(), mask[y:y + bh, x + bw - 6:x + bw].mean()]
        if min(border) < 80:
            continue
        area = bw * bh
        if best is None or area > best[2] * best[3]:
            best = (x, y, bw, bh)
    if best is None:
        return None
    x, y, bw, bh = best
    pad = max(3, int(min(bw, bh) * 0.02))  # tira a moldura
    return x + pad, y + pad, bw - 2 * pad, bh - 2 * pad


def detect_facecam(video: Path, duration: float, ffmpeg: str = "ffmpeg") -> tuple[int, int, int, int] | None:
    """Mediana das caixas encontradas em 5 frames; None se não houver câmera (ou se ela se mover)."""
    times = [duration * k / 6 for k in range(1, 6)]
    boxes = [b for b in (find_frame_box(f) for f in frames_at(video, times, ffmpeg)) if b]
    if len(boxes) < 3:
        return None
    arr = np.array(boxes)
    med = np.median(arr, axis=0).astype(int)
    if (np.abs(arr - med).max(axis=1) > 40).sum() > len(boxes) // 2:
        return None  # câmera muda de lugar no meio do clipe
    x, y, w, h = (int(v) for v in med)
    return x, y, w - w % 2, h - h % 2


YUNET = Path(__file__).resolve().parents[2] / "tools" / "modelos" / "face_detection_yunet_2023mar.onnx"


def track_face(video: Path, box: tuple[int, int, int, int], ffmpeg: str = "ffmpeg", fps: float = 12.0) -> dict | None:
    """Trajetória do rosto dentro de 'box' (janela da câmera ou o quadro inteiro), para a câmera virtual
    (worker.render.camera) decidir zoom e enquadramento.

    Devolve {"versao": 3, "t": [s], "x", "y", "w", "h": caixa do rosto (centro e tamanho), "ex", "ey": meio dos
    olhos, "nx": ponta do nariz; tudo em fração da caixa, com buracos interpolados e picos isolados removidos
    (a suavização é da câmera, que sabe o tamanho do quadro). None se o rosto aparece em menos de 40% dos quadros."""
    if not YUNET.exists():
        return None
    bx, by, bw, bh = box
    cp = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video), "-vf",
                         f"fps={fps},crop={bw}:{bh}:{bx}:{by}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                        capture_output=True)
    if cp.returncode != 0 or not cp.stdout:
        return None
    frames = np.frombuffer(cp.stdout, np.uint8).reshape(-1, bh, bw, 3)
    det = cv2.FaceDetectorYN.create(str(YUNET), "", (bw, bh), 0.6, 0.3, 50)
    dets = []
    for f in frames:
        _, faces = det.detect(f)
        # linha do YuNet: x, y, w, h, olho dir (x, y), olho esq (x, y), nariz (x, y), boca dir, boca esq, score
        dets.append([] if faces is None else
                    [(x + w / 2, y + h / 2, w, h, (rx + lx) / 2, (ry + ly) / 2, nx, sc)
                     for x, y, w, h, rx, ry, lx, ly, nx, _ny, *_, sc in faces])
    # quem é o streamer: o tamanho típico do MAIOR rosto do trecho. Rostos bem menores (pôster/boneco na parede)
    # nunca entram, nem quando ele está virado e só o pôster é detectado (v1 do sonserina seguiu o pôster no 13).
    biggest = [max(c[2] for c in d) for d in dets if d]
    if not biggest:
        return None
    subject = float(np.percentile(biggest, 75))
    raw: list[tuple | None] = []
    prev = None
    for d in dets:
        cands = [c for c in d if c[2] >= 0.6 * subject]
        if not cands:
            raw.append(None)
            continue
        if prev is None:
            best = max(cands, key=lambda c: c[2] * c[7])
        else:  # mais de um rosto grande: o mais perto do anterior
            best = min(cands, key=lambda c: np.hypot(c[0] - prev[0], c[1] - prev[1]) / bw - 0.5 * c[7])
        prev = best
        raw.append((best[0] / bw, best[1] / bh, best[2] / bw, best[3] / bh, best[4] / bw, best[5] / bh,
                    best[6] / bw))
    ok = [i for i, r in enumerate(raw) if r]
    if len(ok) < max(3, 0.4 * len(raw)):
        return None
    t = np.arange(len(raw)) / fps
    out = {"versao": 3, "t": t.round(3).tolist()}
    for j, key in enumerate(("x", "y", "w", "h", "ex", "ey", "nx")):
        v = np.interp(t, t[ok], [raw[i][j] for i in ok])  # buracos (mão na frente, virou de lado); pontas seguram
        v = np.array([np.median(v[max(0, i - 2):i + 3]) for i in range(len(v))])  # tira picos isolados
        out[key] = v.round(4).tolist()
    out.update(box=[bx, by, bw, bh], detectado=round(len(ok) / len(raw), 3))
    return out


def detect_face_center_x(video: Path, duration: float, ffmpeg: str = "ffmpeg") -> float | None:
    """Centro horizontal (0-1) do rosto principal, para o crop 9:16 em clipes 'só câmera'."""
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    xs = []
    for img in frames_at(video, [duration * k / 8 for k in range(1, 8)], ffmpeg):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        faces = cascade.detectMultiScale(gray, 1.1, 6, minSize=(w // 12, w // 12))
        if len(faces):
            x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
            xs.append((x + fw / 2) / w)
    return float(np.median(xs)) if xs else None
