"""Baixa ilustrações da irasutoya (estilo da referência mestre REF_CLAUDE_TESTE) para a biblioteca de assets.

Uso: python scripts\\baixar_irasutoya.py [por_busca]
Gera ASSETS_DIR\\irasutoya\\<categoria>\\*.png e ASSETS_DIR\\catalogo_irasutoya.json.
Fonte: feed público do Blogger da irasutoya (sem chave). Termos de uso da irasutoya: grátis, inclusive comercial,
com limite de 20 ilustrações por obra comercial; não redistribuir as imagens como banco.
Retomável: o que já está no catálogo não é baixado de novo.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from worker.config import load_settings  # noqa: E402

# categoria -> [(busca em japonês, descrição em português para o Diretor de Arte)]
BUSCAS: dict[str, list[tuple[str, str]]] = {
    "fundos": [
        ("教室の背景", "sala de aula"), ("部屋の背景", "quarto ou sala de casa"), ("リビングの背景", "sala de estar"),
        ("公園の背景", "parque"), ("街の背景", "rua da cidade"), ("洗面所の背景", "banheiro ou pia"),
        ("映画館の背景", "cinema"), ("学校の廊下の背景", "corredor da escola"), ("夜の背景", "noite"),
        ("宇宙の背景", "espaço sideral"), ("お城の背景", "castelo"), ("道路の背景", "estrada"),
    ],
    "reacoes": [
        ("驚く男性", "homem surpreso ou chocado"), ("驚く女性", "mulher surpresa"), ("怖がる人", "pessoa com medo"),
        ("震える人", "pessoa tremendo"), ("泣く男性", "homem chorando"), ("泣く女性", "mulher chorando"),
        ("笑う男性", "homem rindo"), ("笑う女性", "mulher rindo"), ("爆笑", "gargalhada"),
        ("怒る男性", "homem bravo"), ("怒る女性", "mulher brava"), ("悩む人", "pessoa pensativa ou em dúvida"),
        ("恥ずかしい", "vergonha, envergonhado"), ("落ち込む", "deprimido, desanimado"), ("喜ぶ", "comemorando, feliz"),
        ("青ざめる", "pálido de susto"), ("焦る", "desesperado, em pânico"), ("ドヤ顔", "convencido, deboche"),
        ("後ろ姿", "pessoa de costas (contraplano)"), ("後悔", "arrependimento"), ("がっかり", "decepção"),
        ("ショックを受ける", "levando um choque emocional"), ("絶望", "desespero total"), ("ひらめく", "ideia, lâmpada"),
    ],
    "pessoas": [
        ("友達", "amigos"), ("輪になる人たち", "roda de pessoas"), ("女子高生", "estudante menina"),
        ("男子高校生", "estudante menino"), ("カップル", "casal"), ("片思い", "paixão não correspondida"),
        ("告白", "declaração de amor"), ("配信者", "streamer"), ("ゲーム実況", "streamer jogando"),
        ("ひげ 男性", "homem de bigode ou barba"), ("ヒーロー", "super-herói"), ("魔法使い", "bruxo ou mago"),
        ("ホームレス", "pessoa pobre"), ("お金持ち", "pessoa rica"), ("視聴者", "público assistindo"),
    ],
    "animais": [
        ("震える犬", "cachorro tremendo de medo"), ("怖がる犬", "cachorro com medo"), ("ネズミ", "rato"),
        ("ヘビ", "cobra"), ("アナグマ", "texugo"), ("猫 驚く", "gato assustado"), ("ライオン", "leão"),
    ],
    "objetos": [
        ("札束", "maço de dinheiro"), ("お金", "dinheiro"), ("投げ銭", "doação, gorjeta"), ("スマートフォン", "celular"),
        ("髭剃り", "barbeador"), ("カミソリ", "lâmina de barbear"), ("口ひげ", "bigode"), ("鏡", "espelho"),
        ("魔法の杖", "varinha mágica"), ("とんがり帽子", "chapéu de bruxo"), ("ドア", "porta"),
        ("バイク", "moto"), ("ショッピングカート", "carrinho de supermercado"), ("フェンス", "cerca"),
        ("空き缶", "latinha"), ("給料", "salário"), ("マント", "capa de herói"), ("ゲームのコントローラー", "controle de videogame"),
        ("パソコン", "computador"), ("トロフィー", "troféu"), ("お墓", "túmulo, luto"),
    ],
    "efeitos": [
        ("はてなマーク", "ponto de interrogação"), ("びっくりマーク", "ponto de exclamação"), ("ハートマーク", "coração"),
        ("吹き出し", "balão de fala"), ("考える吹き出し", "balão de pensamento"), ("汗マーク", "gota de suor"),
        ("怒りマーク", "símbolo de raiva"), ("キラキラ", "brilho"), ("涙", "lágrima"), ("雨", "chuva"),
        ("集中線", "linhas de impacto"), ("炎", "fogo"), ("爆発", "explosão"), ("ガーン", "choque (onomatopeia)"),
        ("虹色の旗", "bandeira arco-íris"), ("看板", "placa"),
    ],
}

FEED = "https://www.irasutoya.com/feeds/posts/summary"
UA = {"User-Agent": "vod-clipper/1.0 (uso pessoal)"}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", s.lower()).strip("_")[:60] or "img"


def main(por_busca: int = 6) -> None:
    s = load_settings()
    root = s.assets_dir / "irasutoya"
    cat_file = s.assets_dir / "catalogo_irasutoya.json"
    catalogo = json.loads(cat_file.read_text(encoding="utf-8")) if cat_file.exists() else []
    known = {c["url"] for c in catalogo}
    novos = 0
    with httpx.Client(timeout=30, headers=UA, follow_redirects=True) as http:
        for cat, buscas in BUSCAS.items():
            (root / cat).mkdir(parents=True, exist_ok=True)
            for termo, desc in buscas:
                try:
                    r = http.get(FEED, params={"q": termo, "alt": "json", "max-results": por_busca * 2})
                    entries = r.json().get("feed", {}).get("entry", []) if r.status_code == 200 else []
                except (httpx.HTTPError, ValueError) as e:
                    print(f"[pula] {termo}: {e}")
                    continue
                pegos = 0
                for e in entries:
                    thumb = e.get("media$thumbnail", {}).get("url", "")
                    if not thumb or not re.search(r"\.png$", thumb, re.I) or "thumbnail_" in thumb:
                        continue  # só PNG (tem transparência); "thumbnail_" é miniatura de coleção
                    url = re.sub(r"/s\d+(-c)?/", "/s800/", thumb)
                    if url in known:
                        pegos += 1
                        continue
                    nome = slug(url.rsplit("/", 1)[-1].rsplit(".", 1)[0])
                    dest = root / cat / f"{nome}.png"
                    try:
                        img = http.get(url)
                    except httpx.HTTPError:
                        continue
                    if img.status_code != 200 or len(img.content) < 2000:
                        continue
                    dest.write_bytes(img.content)
                    catalogo.append({"arquivo": f"irasutoya/{cat}/{dest.name}", "categoria": cat, "descricao": desc,
                                     "busca": termo, "titulo_jp": e.get("title", {}).get("$t", ""), "url": url})
                    known.add(url)
                    novos += 1
                    pegos += 1
                    time.sleep(0.3)
                    if pegos >= por_busca:
                        break
                print(f"{cat:8} {desc:40} {pegos}")
                cat_file.write_text(json.dumps(catalogo, ensure_ascii=False, indent=1), encoding="utf-8")
                time.sleep(0.5)
    print(f"novos: {novos}; total no catálogo: {len(catalogo)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 6)
