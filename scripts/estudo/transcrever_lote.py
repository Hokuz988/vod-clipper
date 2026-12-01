"""Transcreve varios videos (Whisper medium, CUDA) com tempo por palavra.
uso: python -I transcrever_lote.py <pasta_saida> <video1> [video2 ...]
Grava <pasta_saida>/<nome>.json  = [{"start","end","text","words":[[s,e,w],...]}]
"""
import sys, os, json, subprocess, tempfile
sys.path.insert(0, r"D:\vod-clipper")
from worker.stages.transcribe import setup_cuda_dlls
setup_cuda_dlls()
from faster_whisper import WhisperModel

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
m = WhisperModel("medium", device="cuda", compute_type="int8")
for v in sys.argv[2:]:
    nome = os.path.splitext(os.path.basename(v))[0]
    dst = os.path.join(out, nome + ".json")
    if os.path.exists(dst):
        continue
    wav = os.path.join(tempfile.gettempdir(), "lote_tmp.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", v, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
    segs, info = m.transcribe(wav, language="pt", word_timestamps=True, beam_size=5, vad_filter=False)
    res = []
    for s in segs:
        res.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip(),
                    "words": [[round(w.start, 2), round(w.end, 2), w.word] for w in (s.words or [])]})
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=0)
    print("ok", nome, len(res), flush=True)
