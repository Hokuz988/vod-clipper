"""Checagens de 2026-11-25: contexto do roteiro, escuta final e SFX em cima da fala (sem rede, sem GPU)."""
from worker.render.contexto import check_contexto, saltos
from worker.render.escuta import comparar
from worker.render.montage import check_sfx_fala


def _seg(t0, text, dt=0.3):
    ws, t = [], t0
    for w in text.split():
        ws.append([round(t, 2), round(t + dt - 0.05, 2), " " + w])
        t += dt
    return {"start": t0, "end": t, "text": text, "words": ws}


def _ts(x):
    return float(x)


# VOD de mentira: a pergunta do trasgo em 100 s, a resposta em 140 s; "sonserina" aparece em vários blocos
SEGS = [_seg(10 + 700 * i, "eu sou da sonserina mano") for i in range(6)] + [
    _seg(100, "você e dois amigos precisam atravessar uma ponte vigiada por um trasgo"),
    _seg(140, "eu deixaria a frisca lutar com o trasgo e ia ser feliz"),
    _seg(200, "isso aqui é muito bom"),
]


def test_referencia_sem_contexto_aponta_a_pergunta():
    rot = {"trechos": [{"ordem": 1, "inicio": 10, "fim": 12, "fala": "eu sou da sonserina mano"},
                       {"ordem": 2, "inicio": 140, "fim": 143.5, "fala": "eu deixaria a frisca lutar com o trasgo e ia ser feliz"}]}
    av = check_contexto(rot, SEGS, _ts)
    ref = [a for a in av if a["aviso"] == "referencia_sem_contexto"]
    assert ref and ref[0]["ordem"] == 2 and "trasgo" in ref[0]["detalhe"] and "ponte vigiada" in ref[0]["detalhe"]


def test_pergunta_incluida_nao_avisa():
    rot = {"trechos": [{"ordem": 1, "inicio": 100, "fim": 104, "fala": "você e dois amigos precisam atravessar uma ponte vigiada por um trasgo"},
                       {"ordem": 2, "inicio": 140, "fim": 143.5, "fala": "eu deixaria a frisca lutar com o trasgo e ia ser feliz"}]}
    assert not [a for a in check_contexto(rot, SEGS, _ts) if a["aviso"] == "referencia_sem_contexto"]


def test_comeca_dependente_e_tela():
    rot = {"trechos": [{"ordem": 1, "inicio": 100, "fim": 104, "fala": "você e dois amigos precisam atravessar"},
                       {"ordem": 2, "inicio": 200, "fim": 201.5, "fala": "isso aqui é muito bom"}]}
    tipos = {a["aviso"] for a in check_contexto(rot, SEGS, _ts) if a["ordem"] == 2}
    assert {"comeca_dependente", "depende_da_tela"} <= tipos
    assert saltos(rot, _ts) == [{"de": 1, "para": 2, "pulou_s": 96.0}]


def test_escuta_acha_palavra_sumida_na_juncao():
    falas = [(1, "você pertence a inacreditável sonserina"), (2, "não mano é lufa lufa")]
    limites = [(1, 0.0, 6.0), (2, 6.0, 9.0)]
    ouvidas = [(3.8, 4.9, "Inacreditável"), (6.2, 6.4, "Não"), (6.5, 6.7, "mano"), (6.8, 6.9, "é"),
               (7.0, 7.4, "Lufa-Lufa")]
    rel = comparar(falas, limites, ouvidas)
    faltou = " ".join(x["palavras"] for x in rel["faltando"])
    assert "voce pertence a" in faltou and "sonserina" in faltou
    assert rel["juncoes"] and rel["juncoes"][0]["de"] == 1
    assert rel["cobertura"] < 0.8


def test_escuta_ignora_troca_de_palavra_do_reconhecimento():
    rel = comparar([(1, "eu não gosto de cobras cara")], [(1, 0.0, 3.0)],
                   [(0.1, 0.2, "eu"), (0.3, 0.4, "não"), (0.5, 0.6, "gosto"), (0.7, 0.8, "de"), (0.9, 1.2, "gobras"),
                    (1.3, 1.5, "cara")])
    assert rel["faltando"] == [] and rel["sobrando"] == [] and rel["cobertura"] == 1.0


def test_sfx_em_cima_da_palavra_chave():
    words = [(46.67, 47.75, "Sonserina!", 10, True), (42.3, 42.6, "Você", 10, False), (42.6, 43.4, "pertence", 10, False)]
    av = check_sfx_fala([{"t": 47.17, "arquivo": "nao_existe_dun_dun.mp3", "max_s": 1.2}], words)
    assert av and "Sonserina!" in av[0]
    # depois da palavra: ok; transição de trecho: ignorada
    assert check_sfx_fala([{"t": 47.80, "arquivo": "x.mp3"}, {"t": 47.2, "arquivo": "w.wav", "transicao": True}],
                          words) == []


def test_alinhamento_tolera_erro_de_reconhecimento():
    """Sonserina refeito v3: o Whisper ouviu 'Inacredição' e 'Serina'; o casamento exato dava 40% e cortava o 'Você'."""
    from worker.render.align import align
    from worker.render.engine import Word
    ws = [Word(0.0, 0.34, " Você"), Word(0.34, 1.2, " pertence"), Word(1.24, 2.1, " a"),
          Word(2.7, 3.9, " Inacredição"), Word(5.06, 6.0, " Serina")]
    al = align("Você pertence a... Inacreditável! Sonserina!", ws, window=(0.0, 6.5))
    assert al["cobertura"] == 1.0 and al["i0"] == 0 and al["i1"] == 4
