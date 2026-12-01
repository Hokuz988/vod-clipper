"""Alinhamento local (worker/render/align.py) e borda estrita do corte por energia."""
import numpy as np

from worker.render.align import align, tokens
from worker.render.engine import Word, keep_segments_energy


def _w(*items):
    return [Word(a, b, t) for a, b, t in items]


def test_tokens_sem_acento_e_pontuacao():
    assert tokens("Confiável, Lufa-Lufa!") == ["confiavel", "lufa", "lufa"]


def test_sonserina_v2_confiavel_vazado_fica_de_fora():
    # bruto do trecho 8: pré-rolo com o fim da pergunta, a fala, e o "Confiável" da frase seguinte colado
    loc = _w((0.10, 0.30, " amado?"), (0.58, 0.76, " Eu"), (0.76, 0.94, " só"), (0.94, 1.20, " queria"),
             (1.20, 1.40, " ser"), (1.40, 1.80, " amado"), (2.20, 2.70, " Confiável"), (3.10, 3.30, " ou"))
    al = align("Eu só queria ser amado", loc, window=(0.5, 2.95))
    assert (al["i0"], al["i1"]) == (1, 5)
    assert al["cobertura"] == 1.0
    assert al["depois"] == ["Confiável"]
    assert al["antes"] == []                      # "amado?" do pré-rolo está fora da janela


def test_palavra_repetida_no_pre_rolo_nao_puxa_o_inicio():
    # o pré-rolo tem "Eu acho" da frase anterior; a fala começa no segundo "Eu"
    loc = _w((0.0, 0.2, " Eu"), (0.2, 0.4, " acho."), (0.6, 0.8, " Eu"), (0.8, 1.0, " só"), (1.0, 1.3, " queria"),
             (1.3, 1.5, " ser"), (1.5, 1.9, " amado"))
    al = align("Eu só queria ser amado", loc, window=(0.55, 2.0))
    assert al["i0"] == 2 and al["i1"] == 6


def test_fala_resumida_tem_cobertura_baixa():
    loc = _w((0.5, 0.8, " Pô"), (0.8, 1.0, " eu"), (1.0, 1.3, " nem"), (1.3, 1.7, " entendi"))
    al = align("Ele reclama do resultado do teste", loc, window=(0.4, 2.0))
    assert al is None or al["cobertura"] < 0.75


def test_borda_estrita_nao_leva_a_palavra_seguinte():
    hop = 0.05
    t = np.arange(0, 4.0, hop)
    rms = np.full(len(t), -60.0)
    rms[(t >= 0.6) & (t < 1.8)] = -20.0           # a fala
    rms[(t >= 2.0) & (t < 2.6)] = -32.0           # "Confiável" começa 0,2 s depois, mais baixo
    words = _w((0.6, 0.8, " Eu"), (1.4, 1.8, " amado"))
    # último trecho do vídeo: o respiro de 0,6 s do final levava o "Confiável" junto
    solto = keep_segments_energy(words, 4.0, 0.6, rms, hard_end=2.0, nominal=(0.58, 1.82), hold_end=0.6)
    estrito = keep_segments_energy(words, 4.0, 0.6, rms, hard_end=2.0, nominal=(0.58, 1.82), hold_end=0.6,
                                   strict_end=True)
    assert solto[-1][1] > 2.0                     # sem a borda estrita o corte passava por cima
    assert 1.85 < estrito[-1][1] < 2.0            # com ela, termina entre "amado" e "Confiável"


def test_palavra_esticada_esconde_a_proxima_e_a_energia_acha():
    # números reais do bruto do trecho 8 (sonserina v2): Whisper diz "amado..." 1,42-3,06 e "confiável" 3,06;
    # a voz acaba em ~2,0, silêncio até 2,85, "confiável" de verdade 2,90-3,65
    from worker.render.align import energy_edges
    hop = 0.05
    t = np.arange(0, 4.0, hop)
    rms = np.full(len(t), -48.0)
    rms[(t >= 0.65) & (t < 2.0)] = -23.0
    rms[(t >= 2.9) & (t < 3.65)] = -26.0
    loc = _w((0.0, 0.5, " Amado?"), (0.66, 0.78, " Eu"), (0.78, 0.96, " só"), (0.96, 1.14, " queria"),
             (1.14, 1.42, " ser"), (1.42, 3.06, " amado..."), (3.06, 3.68, " confiável!"))
    ws, we, hs, he = energy_edges(loc, 1, 5, rms)
    assert abs(we - 2.0) <= 0.06                 # fim real do "amado"
    assert abs(he - 2.9) <= 0.06                 # o "confiável" escondido vira o limite
    seg = keep_segments_energy(loc[1:6], 4.0, 0.6, rms, hard_end=he, nominal=(ws, we), strict_end=True,
                               hold_end=0.6)
    assert seg[-1][1] < 2.9


def test_borda_sem_palavra_escondida_nao_muda_o_limite():
    from worker.render.align import energy_edges
    hop = 0.05
    t = np.arange(0, 3.0, hop)
    rms = np.full(len(t), -50.0)
    rms[(t >= 0.5) & (t < 1.5)] = -22.0
    rms[(t >= 2.0) & (t < 2.5)] = -22.0
    loc = _w((0.5, 1.5, " frase"), (2.0, 2.5, " outra"))
    ws, we, hs, he = energy_edges(loc, 0, 0, rms)
    assert abs(we - 1.5) <= 0.06 and abs(he - 2.0) < 1e-6


def test_palavra_normal_com_pausa_interna_nao_e_cortada():
    # "Inacreditável" de 0,9 s com uma oclusiva de 0,15 s no meio: não é palavra esticada, a borda não muda
    from worker.render.align import energy_edges, stretched
    hop = 0.05
    t = np.arange(0, 3.0, hop)
    rms = np.full(len(t), -50.0)
    rms[(t >= 0.5) & (t < 0.9)] = -22.0
    rms[(t >= 1.05) & (t < 1.4)] = -22.0
    loc = _w((0.5, 1.4, " Inacreditável!"), (2.2, 2.6, " Sonserina"))
    assert not stretched(loc[0])
    ws, we, hs, he = energy_edges(loc, 0, 0, rms)
    assert abs(we - 1.4) < 1e-6 and abs(he - 2.2) < 1e-6


def test_rabo_de_silencio_e_aparado_mesmo_sem_palavra_esticada():
    # Whisper dá "Sonserina" até 1,6 s, mas a voz acaba em 1,2 s e não volta: o fim vira 1,2 (sem silêncio sobrando)
    from worker.render.align import energy_edges, stretched
    hop = 0.05
    t = np.arange(0, 3.0, hop)
    rms = np.full(len(t), -50.0)
    rms[(t >= 0.5) & (t < 1.2)] = -22.0
    rms[(t >= 2.2) & (t < 2.6)] = -22.0
    loc = _w((0.5, 1.6, " Sonserina"), (2.2, 2.6, " Começou"))
    assert not stretched(loc[0])
    ws, we, hs, he = energy_edges(loc, 0, 0, rms)
    assert abs(we - 1.2) <= 0.06 and abs(he - 2.2) < 1e-6


def test_ponta_transcrita_errado_fica_no_corte():
    # bruto do trecho 4 (sonserina v3): o Whisper local ouviu "socialista" no lugar do "Sonserina" final, e o "É,"
    # inicial veio com tempo 0,00 (fora da janela). As duas pontas são da fala e não podem ser cortadas.
    loc = _w((0.00, 0.70, " É,"), (0.76, 1.20, " muito"), (1.24, 1.70, " modinho,"), (1.72, 1.86, " ai"),
             (1.86, 1.98, " eu"), (1.98, 2.10, " sou"), (2.10, 3.00, " socialista,"), (3.10, 3.24, " vai"),
             (3.24, 3.46, " começar"))
    al = align("É, muito modinho, ai eu sou Sonserina...", loc, window=(0.5, 3.3))
    assert (al["i0"], al["i1"]) == (0, 6)
    assert al["antes"] == [] and al["depois"] == ["vai", "começar"]


def test_legenda_usa_o_texto_da_fala_com_o_tempo_do_audio():
    from worker.render.align import caption_words
    loc = _w((0.0, 0.2, " mas"), (0.2, 0.4, " o"), (0.4, 0.6, " site"), (0.6, 0.9, " falou"), (0.9, 1.0, " né,"),
             (1.0, 1.2, " quem"), (1.2, 1.5, " soube"), (1.5, 1.8, " falar"), (1.8, 2.0, " alguma"), (2.0, 2.4, " coisa?"))
    cw = caption_words("mas o site falou né, quem sou eu pra falar alguma coisa?", loc)
    assert [w.text.strip() for w in cw] == "mas o site falou né, quem sou eu pra falar alguma coisa?".split()
    by = {w.text.strip(): w for w in cw}
    assert by["quem"].start == 1.0 and by["falar"].start == 1.5      # casadas: tempo do áudio
    assert 1.2 <= by["sou"].start < by["eu"].start < by["pra"].start < 1.5  # sem par: dividem o buraco
    assert all(a.start <= b.start for a, b in zip(cw, cw[1:]))
