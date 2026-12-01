"""Gabarito de reconhecimento: palavras que o medium errou nas refs (conferidas na legenda queimada do vídeo).

uso: python -I gabarito_asr.py <saida.json> <modelo> [modelo ...]
"""
import json
import subprocess
import sys
import time
import unicodedata
import re
from pathlib import Path

import numpy as np

sys.path.insert(0, r"D:\vod-clipper")
from worker.util import setup_cuda_dlls  # noqa: E402

setup_cuda_dlls()
from faster_whisper import WhisperModel  # noqa: E402

EX = Path(r"D:\vod-clipper\examples")
# (vídeo, palavras certas na legenda queimada, erro do medium)
GABARITO = {
    "REF01": (["sulista", "frio"], "turista, feio"),
    "REF03": (["dumbo", "sobrancelha", "fato"], "Doom, a soma seria, (fato sumiu)"),
    "REF05": (["au au"], "Auao"),
    "REF09": (["interrogacao"], "ponto de jogação"),
}


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


out = Path(sys.argv[1])
res = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
vocab = Path(r"D:\vod-clipper\templates\vocabulario.txt")
hot = ", ".join(x.strip() for x in vocab.read_text(encoding="utf-8").splitlines()
                if x.strip() and not x.startswith("#")) if vocab.exists() else None
for m in sys.argv[2:]:
    model = WhisperModel(m, device="cuda", compute_type="int8", download_root=r"D:\vod-clipper-data\models\whisper")
    res[m] = {}
    for ref, (alvos, erro) in GABARITO.items():
        cp = subprocess.run(["ffmpeg", "-v", "error", "-i", str(EX / f"{ref}.mp4"), "-ac", "1", "-ar", "16000",
                             "-f", "f32le", "-"], capture_output=True, check=True)
        audio = np.frombuffer(cp.stdout, np.float32).copy()
        t0 = time.time()
        segs, _ = model.transcribe(audio, language="pt", beam_size=5, word_timestamps=True, vad_filter=True,
                                   vad_parameters={"min_silence_duration_ms": 500},
                                   condition_on_previous_text=False, hotwords=hot)
        texto = " ".join(s.text.strip() for s in segs)
        n = norm(texto)
        res[m][ref] = {"acertos": [a for a in alvos if a in n], "faltam": [a for a in alvos if a not in n],
                       "erro_medium": erro, "s": round(time.time() - t0, 1), "texto": texto}
        print(m, ref, "acertou", res[m][ref]["acertos"], "errou", res[m][ref]["faltam"], flush=True)
    del model
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
