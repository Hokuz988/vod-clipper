#!/usr/bin/env python3
"""Word timings for the assembled cut -> <project>/words.json (model and language from the project's .env, see labenv.py; these drive every caption).

Usage:  PY transcribe_cut.py <project_dir> ["prompt with names: Claude, Claude Code, skill"]
Whisper mishears proper nouns ("Claude" -> "cloud"/"claws", "skill" -> "scale", "design" -> "this line"):
pass them in the prompt and still fix captions by hand from what the speaker actually said.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import labenv  # noqa: E402
import skillenv  # noqa: E402

skillenv.utf8_stdio()
proj = skillenv.path_arg(sys.argv[1])
wav = os.path.join(proj, 'work', 'aroll.wav')
os.makedirs(os.path.join(proj, 'work'), exist_ok=True)
prompt = sys.argv[2] if len(sys.argv) > 2 else None
subprocess.run([skillenv.tool('ffmpeg'), '-loglevel', 'error', '-y', '-i', os.path.join(proj, 'assets', 'aroll.mp4'), '-vn', '-ac', '1',
                '-ar', '16000', wav], check=True)
m, lang = labenv.load_whisper()
s, _ = m.transcribe(wav, language=lang, word_timestamps=True, vad_filter=False, initial_prompt=prompt)
ws = [{'text': w.word.strip(), 'start': round(w.start, 3), 'end': round(w.end, 3)} for x in s for w in x.words]
with open(os.path.join(proj, 'words.json'), 'w', encoding='utf-8') as fh:
    json.dump(ws, fh, indent=1)
print(' '.join(f"{w['text']}@{w['start']:.2f}" for w in ws))
