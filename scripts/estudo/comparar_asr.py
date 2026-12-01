"""Compara modelos do faster-whisper num trecho do VOD (mesmos parâmetros do pipeline).

uso: python -I comparar_asr.py <audio.wav> <inicio_s> <fim_s> <saida.json> <modelo> [modelo ...]
Mede tempo, VRAM e grava texto + palavras (com probabilidade) de cada modelo.
"""
import json
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, r"D:\vod-clipper")
from worker.util import setup_cuda_dlls  # noqa: E402

setup_cuda_dlls()
from faster_whisper import WhisperModel  # noqa: E402

wav, a, b, out = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), Path(sys.argv[4])
modelos = sys.argv[5:]
with wave.open(wav, "rb") as w:
    sr = w.getframerate()
    w.setpos(int(a * sr))
    audio = np.frombuffer(w.readframes(int((b - a) * sr)), np.int16).astype(np.float32) / 32768
vocab = Path(r"D:\vod-clipper\templates\vocabulario.txt")
hot = ", ".join(x.strip() for x in vocab.read_text(encoding="utf-8").splitlines()
                if x.strip() and not x.startswith("#")) if vocab.exists() else None
res = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
for m in modelos:
    for compute in ("int8", "int8_float32"):
        try:
            t0 = time.time()
            model = WhisperModel(m, device="cuda", compute_type=compute,
                                 download_root=r"D:\vod-clipper-data\models\whisper")
            t_load = time.time() - t0
            t0 = time.time()
            segs, _ = model.transcribe(audio, language="pt", beam_size=5, word_timestamps=True, vad_filter=True,
                                       vad_parameters={"min_silence_duration_ms": 500},
                                       condition_on_previous_text=False, hotwords=hot)
            segs = list(segs)
            dt = time.time() - t0
            res[m] = {"compute": compute, "carregar_s": round(t_load, 1), "transcrever_s": round(dt, 1),
                      "x_tempo_real": round((b - a) / dt, 2),
                      "segmentos": [{"start": round(s.start + a, 2), "end": round(s.end + a, 2), "text": s.text.strip(),
                                     "words": [[round(x.start + a, 2), round(x.end + a, 2), x.word, round(x.probability, 3)]
                                               for x in (s.words or [])]} for s in segs]}
            print(m, compute, f"{dt:.1f}s", f"{(b - a) / dt:.2f}x", flush=True)
            del model
            break
        except Exception as e:  # noqa: BLE001
            print(m, compute, "falhou:", e, flush=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
