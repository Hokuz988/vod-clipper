"""Perfis de edição por tipo de corte (templates/perfis/*.json, cliente 2026-11-25)."""
from worker.render.clip import load_template
from worker.render.montage import _merge, check_perfil, load_perfil
from worker.stages.lab import TIPOS


def test_todo_tipo_tem_perfil_com_template_diretor_e_checagens():
    for tipo in TIPOS:
        p = load_perfil(tipo)
        assert p and p["tipo"] == tipo
        assert {"template", "diretor", "checagens", "refs"} <= set(p)


def test_perfil_sobrescreve_so_o_que_define():
    spec = load_template("kasai_v3")
    base_fonte = spec["legendas"]["fonte"]
    _merge(spec, load_perfil("gameplay")["template"])
    assert spec["layout"]["modo"] == "split_tela_cam" and spec["ritmo"]["pausa_max_s"] == 2.5
    assert spec["legendas"]["fonte"] == base_fonte and spec["layout"]["seguir_rosto"] is True


def test_historia_sem_cena_e_engracado_com_cena_demais_geram_aviso():
    hist, eng = load_perfil("historia"), load_perfil("engracado")
    rep_sem_cena = [{"cena_s": 0.0, "memes": 1}]
    assert any("cena ilustrada" in a for a in check_perfil(hist, rep_sem_cena, [(3.0, 5.0), (7.0, 9.0), (12.0, 14.0)], 15.0))
    rep_muita_cena = [{"cena_s": 10.0, "memes": 2}]
    assert any("cena ilustrada" in a for a in check_perfil(eng, rep_muita_cena, [(2.0, 4.0), (6.0, 8.0), (10.0, 12.0)], 15.0))


def test_buraco_so_de_rosto_e_memes_demais():
    eng = load_perfil("engracado")
    avisos = check_perfil(eng, [{"cena_s": 0.0, "memes": 8, "tela_cheia": 1}], [(2.0, 3.0)], 20.0)
    assert any("memes" in a for a in avisos) and any("só de rosto" in a for a in avisos)
    # tela cobrindo 5-14 s: o buraco real só de rosto é curto, sem aviso
    ok = check_perfil(eng, [{"cena_s": 0.0, "memes": 2, "tela_cheia": 2, "literais": 1, "abre_com": "flash"}],
                      [(1.0, 2.0), (5.0, 14.0), (16.0, 17.0)], 20.0)
    assert ok == []


def test_imagem_estatica_e_tela_cheia_geram_aviso():
    eng = load_perfil("engracado")
    rep = [{"cena_s": 0.0, "memes": 4, "tela_cheia": 0, "estaticas": ["cobra.png"]}]
    avisos = check_perfil(eng, rep, [(0.0, 40.0)], 40.0)
    assert any("imagem estática" in a and "cobra.png" in a for a in avisos)
    assert any("tela cheia" in a for a in avisos)
    ok = check_perfil(eng, [{"cena_s": 0.0, "memes": 4, "tela_cheia": 2, "estaticas": [], "literais": 2,
                             "abre_com": "flash", "memes_dur": [1.1, 1.3]}], [(0.0, 40.0)], 40.0)
    assert ok == []


def test_estudo_gifs_meme_longo_sem_literal_e_sem_flash():
    """Estudo de 2026-11-25 (ESTUDO_GIFS.md): meme é pontuação (~1,2 s), ~3 literais/min, abre com flash."""
    eng = load_perfil("engracado")
    rep = [{"cena_s": 0.0, "memes": 2, "memes_dur": [1.1, 2.9], "literais": 0, "abre_com": None, "tela_cheia": 2}]
    avisos = check_perfil(eng, rep, [(0.0, 60.0)], 60.0)
    assert any("mais de 2.2 s" in a for a in avisos)
    assert any("literal" in a for a in avisos)
    assert any("flash" in a for a in avisos)
