#!/usr/bin/env python3
"""Adaptacao do vod-clipper (nao existe no repo original): modelo, idioma e pasta do Whisper vem do .env do projeto.

Le SOMENTE as chaves de KEYS; o resto do .env (tokens, webhook) nunca e carregado. Mesmas regras do worker/config.py:
variavel de ambiente ganha do .env, caminho relativo conta a partir da raiz do projeto, e o modelo fica em
<MODELS_DIR>/whisper (o mesmo cache do worker, entao nada e baixado de novo). So biblioteca padrao.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skillenv  # noqa: E402

KEYS = ('DATA_DIR', 'MODELS_DIR', 'WHISPER_MODEL', 'WHISPER_LANGUAGE')
# <projeto>/.claude/skills/video-edit -> <projeto>
PROJECT = os.path.dirname(os.path.dirname(os.path.dirname(skillenv.SKILL_DIR)))


def parse(text):
    """-> {chave: valor} so com as chaves de KEYS."""
    out = {}
    for line in text.splitlines():
        m = re.match(r'\s*(?:export\s+)?([A-Z_]+)\s*=\s*(.*)$', line)
        if not m or m.group(1) not in KEYS:
            continue
        v = m.group(2).strip()
        if v[:1] in ('"', "'"):
            v = v[1:].split(v[0], 1)[0]
        else:
            v = re.split(r'\s+#', v)[0].strip()
        out[m.group(1)] = v
    return out


def settings(project=PROJECT, environ=None):
    environ = os.environ if environ is None else environ
    try:
        with open(os.path.join(project, '.env'), encoding='utf-8') as fh:
            vals = parse(fh.read().lstrip('﻿'))   # o Bloco de Notas pode gravar BOM
    except OSError:
        vals = {}
    vals.update({k: environ[k] for k in KEYS if environ.get(k)})

    def path(v):
        return os.path.normpath(v if os.path.isabs(v) else os.path.join(project, v))

    data = path(vals.get('DATA_DIR') or 'data')
    models = path(vals.get('MODELS_DIR') or os.path.join(data, 'models'))
    lang = vals.get('WHISPER_LANGUAGE') or 'pt'
    return {'data_dir': data, 'whisper_root': os.path.join(models, 'whisper'),
            'model': vals.get('WHISPER_MODEL') or 'large-v3-turbo',
            'language': None if lang.lower() in ('auto', 'none') else lang}


def load_whisper():
    """-> (modelo, idioma). CPU de proposito: este venv nao tem as DLLs CUDA, e a GPU fica livre pro worker e pro jogo."""
    from faster_whisper import WhisperModel
    s = settings()
    print(f"whisper {s['model']} / {s['language'] or 'auto'} / {s['whisper_root']}", flush=True)
    return WhisperModel(s['model'], device='cpu', compute_type='int8', download_root=s['whisper_root']), s['language']


if __name__ == '__main__':
    for k, v in settings().items():
        print(f'{k}={v}')
