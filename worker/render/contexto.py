"""Checagem de contexto do roteiro: o espectador entende cada trecho com o que JÁ VIU no vídeo?

Cliente, 2026-11-25: "algumas [partes do clipe] estão muito nada a ver, cortando do nada". No sonserina refeito v2,
o trecho 9 ("se tivesse eu a frisca e weiner eu deixaria a frisca lutar com o trasgo") entrava sem a pergunta do
quiz que apresenta os personagens, e o trecho 8 ("um misterioso líquido negro... isso aqui é drogas") sem as opções
na tela. As avisos daqui apontam isso ANTES do render, com o lugar do VOD onde está o contexto que faltou:

- 'referencia_sem_contexto': palavra rara (nome, objeto, termo do jogo) que o trecho usa, que NÃO apareceu em nenhum
  trecho anterior nem no texto de chat/tela/contexto do roteiro, mas que aparece no VOD pouco antes do trecho, ou
  seja, ele está se referindo a algo apresentado num pedaço que ficou de fora;
- 'comeca_dependente': depois de um salto no VOD, o trecho começa com conector ou pronome que depende do que veio
  antes ("e", "mas", "aí", "isso", "ela"...);
- 'depende_da_tela': fala dêitica ("isso aqui", "olha isso", "esse aqui") sem tela/plano aberto/card no trecho.

uso (antes de renderizar): python -m worker.render.contexto <job_id> <roteiro.json>
"""
from __future__ import annotations

import json
import re

from .align import tokens

# palavras comuns que nunca são "referência" (o filtro principal é a frequência no próprio VOD)
COMUNS = set("""
a o as os um uma uns umas de da do das dos em no na nos nas por pra pro pras pros para com sem sob sobre ate até
e ou mas que se como quando onde porque pq porem então entao ai aí la lá aqui ali isso isto aquilo esse essa esses
essas este esta estes estas aquele aquela eu tu ele ela nos nós vos eles elas voce você voces vocês me te lhe nos
meu minha meus minhas teu tua seu sua seus suas nosso nossa dele dela deles delas mim ti si comigo contigo
ser sou é e eh era eram foi fui foram sera será seria sendo sido estar to tô ta tá tava estou estava estão estao
ter tem tenho tinha tive teve terá ir vou vai vamos ia fui indo fazer faz fiz fez feito falar falo falou fala
achar acho achei saber sei sabe soube querer quero queria quis poder posso pode podia dar dou deu dá ver vejo viu
olha olhar ficar fico fica ficou deixar deixa deixo deixaria tipo né ne mano cara porra caralho velho mlk véi vei
gente coisa coisas negocio negócio nada tudo todo toda todos todas muito muita muitos muitas pouco mais menos
bem mal sim nao não nunca sempre ja já ainda agora depois antes hoje ontem amanha amanhã vez vezes outro outra
outros outras mesmo mesma assim tambem também so só tão tao tanto bom boa ruim grande pequeno certo certeza
rapaziada galera chat ai ui oh opa ah eita hein uai pô po pow fala falei dizer disse diz bora vem vai então
""".split())
DEPENDENTES = {"e", "mas", "ai", "entao", "porque", "isso", "ele", "ela", "eles", "elas", "tambem", "dai", "esse",
               "essa", "aquele", "aquela", "la", "ne", "so", "mesmo", "pois", "senao"}
DEITICOS = re.compile(r"\b(isso aqui|esse aqui|essa aqui|olha isso|olha esse|olha essa|ali ó|aqui ó|ó isso|"
                      r"esse daqui|essa daqui|isso daqui|ta vendo|tá vendo)\b")


def _texto_extra(t: dict) -> str:
    """Texto que o espectador LÊ no trecho (chat, contexto, telas, cards com texto): também apresenta coisas."""
    partes = [str(t.get("contexto_tela", ""))]
    for c in t.get("chat", []):
        partes.append(str(c.get("text", "")))
    for key in ("telas", "card", "texto", "cena"):
        for c in t.get(key, []) if isinstance(t.get(key), list) else []:
            if isinstance(c, dict):
                partes += [str(c.get(k, "")) for k in ("texto", "text", "legenda", "titulo")]
    return " ".join(partes)


def check_contexto(rot: dict, segs: list[dict], parse_ts, janela_s: float = 240.0,
                   max_blocos: int = 3, bloco_s: float = 600.0) -> list[dict]:
    """'Termo local' = aparece em no máximo `max_blocos` blocos de 10 min do VOD (nome, objeto, termo do jogo).
    Palavra comum aparece espalhada pela live inteira. (Contar só a frequência falhava: com a transcrição melhor,
    "trasgo" aparece 9 vezes no mesmo minuto e passava por palavra comum.)"""
    vod = [(float(w[0]), str(w[2]).strip()) for sg in segs for w in sg.get("words") or []]
    vtok = sorted(((t, tk) for t, txt in vod for tk in tokens(txt)), key=lambda x: x[0])
    blocos: dict[str, set[int]] = {}
    for t, tk in vtok:
        blocos.setdefault(tk, set()).add(int(t // bloco_s))
    times = [t for t, _ in vtok]
    import bisect

    def primeira_mencao(tk: str, antes_de: float, depois_de: float) -> float | None:
        """Primeira menção dentro da janela (onde o assunto foi apresentado)."""
        i0 = bisect.bisect_left(times, depois_de)
        i1 = bisect.bisect_left(times, antes_de)
        for i in range(i0, i1):
            if vtok[i][1] == tk:
                return times[i]
        return None

    def frase_em(t0: float) -> str:
        for sg in segs:
            if sg["start"] - 0.05 <= t0 <= sg["end"] + 0.05:
                return str(sg.get("text", "")).strip()[:120]
        return ""

    out: list[dict] = []
    visto: set[str] = set(tokens(str(rot.get("contexto_tela", "")) + " " + str(rot.get("titulo", ""))))
    prev_fim = None
    for t in rot["trechos"]:
        k = t.get("ordem")
        ini, fim = parse_ts(t["inicio"]), parse_ts(t["fim"])
        fala = str(t.get("fala", ""))
        ft = tokens(fala)
        visto |= set(tokens(_texto_extra(t)))
        # falso positivo justificado no roteiro, ex.: "amado" respondendo ao "Amor" lido no mesmo trecho
        visto |= set(tokens(" ".join(t.get("contexto_ok", []))))
        faltam: dict[str, float] = {}
        vistos_aqui: set[str] = set()
        for tk in ft:
            if (tk not in visto and tk not in vistos_aqui and tk not in COMUNS and len(tk) >= 4
                    and not tk.isdigit() and len(blocos.get(tk, ())) <= max_blocos):
                antes = primeira_mencao(tk, ini - 0.3, ini - janela_s)
                if antes is not None:  # mencionado antes no VOD, num pedaço que ficou fora do vídeo
                    faltam[tk] = antes
            vistos_aqui.add(tk)
        if faltam:
            t0 = min(faltam.values())
            out.append({"ordem": k, "aviso": "referencia_sem_contexto",
                        "detalhe": f"{sorted(faltam)} aparecem antes no VOD e não no vídeo; primeira menção "
                                   f"{_ts(t0)}: \"{frase_em(t0)}\" ({ini - t0:.0f} s antes do trecho). Inclua esse "
                                   f"pedaço, mostre a pergunta/tela em 'telas' ou explique em 'contexto_tela'."})
        salto = prev_fim is None or ini - prev_fim > 3.0
        if salto and prev_fim is not None and ft and ft[0] in DEPENDENTES:
            out.append({"ordem": k, "aviso": "comeca_dependente",
                        "detalhe": f"começa com \"{fala.split()[0]}\" depois de um salto de {ini - prev_fim:.0f} s no VOD"})
        norm = " ".join(ft)
        if DEITICOS.search(norm) and not (t.get("telas") or t.get("wide") or t.get("card")):
            out.append({"ordem": k, "aviso": "depende_da_tela",
                        "detalhe": f"\"{DEITICOS.search(norm).group(0)}\" sem tela/plano aberto/card no trecho"})
        visto |= set(ft)
        prev_fim = fim
    return out


def saltos(rot: dict, parse_ts) -> list[dict]:
    """Saltos no VOD entre trechos seguidos (para o Gestor ver quanto da história ficou de fora)."""
    out, prev = [], None
    for t in rot["trechos"]:
        ini, fim = parse_ts(t["inicio"]), parse_ts(t["fim"])
        if prev is not None and ini - prev[1] > 3.0:
            out.append({"de": prev[0], "para": t.get("ordem"), "pulou_s": round(ini - prev[1], 1)})
        prev = (t.get("ordem"), fim)
    return out


def _ts(x: float) -> str:
    h, r = divmod(x, 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:05.2f}"


if __name__ == "__main__":
    import sys
    from pathlib import Path

    from ..config import load_settings
    from ..stages.transcribe import load_transcript
    from ..stages.lab import parse_ts

    if len(sys.argv) != 3:
        sys.exit("uso: python -m worker.render.contexto <job_id> <roteiro.json>")
    s = load_settings()
    segs = load_transcript(s.jobs_dir / sys.argv[1])
    rot = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    from .align import context_warnings

    for a in context_warnings(rot["trechos"], segs, parse_ts) + check_contexto(rot, segs, parse_ts):
        print(f"trecho {a['ordem']}: {a['aviso']}: {a['detalhe']}")
    for j in saltos(rot, parse_ts):
        print(f"salto {j['de']} -> {j['para']}: {j['pulou_s']} s do VOD fora do vídeo")
