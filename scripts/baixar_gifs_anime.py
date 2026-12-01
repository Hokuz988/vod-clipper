"""Baixa GIFs de reação de anime (nekos.best: grátis, sem chave) para a biblioteca de assets.

Uso: python scripts\\baixar_gifs_anime.py [quantidade_por_categoria]
Gera ASSETS_DIR\\gifs\\anime\\<categoria>\\*.gif e catalogo.json (categoria, anime de origem, tamanho).
Aviso: são trechos de anime (direitos dos estúdios); uso curto de reação, como nas edições de referência.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from worker.config import load_settings  # noqa: E402

CATEGORIAS = {
    # categoria nekos.best: emoção (para o Editor escolher pelo sentido)
    "shocked": "choque/surpresa", "facepalm": "vergonha/arrependimento", "cry": "choro/drama",
    "laugh": "risada", "smug": "deboche/convencido", "shrug": "dar de ombros/tanto faz",
    "stare": "encarar/silêncio constrangedor", "confused": "confusão", "angry": "raiva",
    "nope": "recusa/não", "run": "fugir/recuar", "baka": "xingar de bobo", "think": "pensando",
    "happy": "felicidade", "pout": "emburrado", "bored": "tédio", "thumbsup": "aprovação", "dance": "comemoração",
    # 2026-11-23: cliente pediu "ainda mais gifs"
    "blush": "vergonha/corado", "bleh": "língua/deboche", "bonk": "bonk/castigo", "clap": "aplauso",
    "lurk": "espiando/de olho", "nod": "concordar", "salute": "continência/respeito", "shake": "tremer/sacudir",
    "sip": "tomando chá/fofoca", "sleep": "sono", "smile": "sorriso", "tableflip": "raiva extrema/virar a mesa",
    "teehee": "risadinha", "wave": "tchau/oi", "wink": "piscadinha", "yawn": "bocejo/tédio", "yeet": "jogar longe",
    "slap": "tapa", "punch": "soco", "kick": "chute", "highfive": "toca aqui",
}


def main(qtd: int = 6) -> None:
    s = load_settings()
    root = s.assets_dir / "gifs" / "anime"
    root.mkdir(parents=True, exist_ok=True)
    cat_file = root / "catalogo.json"
    catalogo = json.loads(cat_file.read_text(encoding="utf-8")) if cat_file.exists() else []
    known = {c["url"] for c in catalogo}
    with httpx.Client(timeout=30, headers={"User-Agent": "vod-clipper/1.0 (uso pessoal)"}) as http:
        for cat, emocao in CATEGORIAS.items():
            r = http.get(f"https://nekos.best/api/v2/{cat}", params={"amount": min(qtd, 20)})  # máximo da API: 20
            if r.status_code != 200:
                print(f"[pula] {cat}: HTTP {r.status_code}")
                continue
            d = root / cat
            d.mkdir(exist_ok=True)
            novos = 0
            for item in r.json().get("results", []):
                url = item["url"]
                if url in known:
                    continue
                dest = d / url.rsplit("/", 1)[-1]
                g = http.get(url)
                if g.status_code != 200 or len(g.content) > 15 * 1024 * 1024:
                    continue
                dest.write_bytes(g.content)
                dims = item.get("dimensions") or {}
                catalogo.append({"arquivo": str(dest.relative_to(s.assets_dir)).replace("\\", "/"), "categoria": cat,
                                 "emocao": emocao, "anime": item.get("anime_name"), "url": url,
                                 "largura": dims.get("width"), "altura": dims.get("height")})
                known.add(url)
                novos += 1
                time.sleep(0.4)
            print(f"[ok] {cat:10} +{novos}")
            time.sleep(1.0)
    cat_file.write_text(json.dumps(catalogo, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"catálogo: {len(catalogo)} GIFs em {root}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 6)
