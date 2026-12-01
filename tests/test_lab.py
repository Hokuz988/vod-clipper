import dataclasses
import json
import logging

from worker.stages import lab as L

log = logging.getLogger("test")


def _segs():
    return [{"start": float(t), "end": t + 4.5, "text": f"frase numero {t} aqui.",
             "words": [[float(t), t + 4.5, f" frase numero {t} aqui.", .9]]} for t in range(0, 600, 5)]


def _cands():
    return {"title": "Live", "channel": "canal", "duration": 600, "candidates": [
        {"id": "c01", "peak": 120, "start": 100.0, "end": 140.0, "score": 2.0, "scores": {}, "chat": None},
        {"id": "c02", "peak": 320, "start": 300.0, "end": 330.0, "score": 1.0, "scores": {}, "chat": None},
    ]}


def _m(mid, ini, fim, nota, gancho, cand, tipo="engracado"):
    return {"id": mid, "inicio": ini, "fim": fim, "frase_gancho": gancho, "titulo_sugerido": f"T {mid}",
            "por_que_funciona": "p", "notas": {"gancho": nota}, "nota_final": nota, "riscos": [], "candidato": cand,
            "tipo": tipo, "tipo_motivo": "m"}


def test_parse_and_format_ts():
    assert L.parse_ts("01:12:43.200") == 4363.2
    assert L.parse_ts("02:05") == 125 and L.parse_ts(7.5) == 7.5
    assert L.fmt_ts(4363.2) == "01:12:43.200"


def test_check_momentos_objective_tickets(settings):
    lista = [
        _m("C01", "00:01:40.000", "00:02:19.500", 8.6, "frase numero 100 aqui", "c01"),
        _m("C02", "00:01:50.000", "00:02:20.000", 7.5, "frase numero 110 aqui", "c01"),   # sobrepõe C01
        _m("C03", "00:05:00.000", "00:05:05.000", 9.0, "frase numero 300 aqui", "c02"),   # curto demais
        _m("C04", "00:05:00.000", "00:05:29.500", 7.2, "eu inventei isso", "c02"),        # gancho falso
    ]
    items, tickets = L.check_momentos(lista, _cands(), _segs(), settings, None, 600)
    probs = " | ".join(f"{t['item']}:{t['problema']}" for t in tickets)
    assert "C02:sobrepõe" in probs and "C03:duração" in probs and "C04:frase_gancho" in probs
    assert [i["id"] for i in items][0] == "C03"  # ordenado por nota


def test_run_lab_ticket_round_then_approve(settings, tmp_path):
    s = dataclasses.replace(settings, judge_min_score=7, clips_max=5)
    ruim = [_m("C01", "00:01:40.000", "00:02:19.500", 8.0, "gancho inventado", "c01")]
    bom = [_m("C01", "00:01:40.000", "00:02:19.500", 8.0, "frase numero 100 aqui", "c01"),
           _m("C02", "00:05:00.000", "00:05:29.500", 6.0, "frase numero 300 aqui", "c02")]  # nota < 7 sai
    calls = []

    def fake(agent, prompt):
        calls.append((agent, prompt))
        if agent == "curador":
            return json.dumps(ruim if len([c for c in calls if c[0] == "curador"]) == 1 else bom)
        if "gancho inventado" in prompt:
            return json.dumps({"decisao": "DEVOLVER", "tickets": [{"item": "C01", "problema": "gancho",
                                                                    "regra_violada": "4.2", "esperado": "exato"}]})
        return '```json\n{"decisao": "APROVAR", "tickets": []}\n```'

    clips, report = L.run_lab(s, _cands(), _segs(), 600, tmp_path, fake, log)
    assert [c[0] for c in calls] == ["curador", "gestor", "curador", "gestor"]
    assert "TICKETS DO GESTOR" in calls[2][1] and "CONTEXTO GERAL" in calls[0][1]
    assert report["decisao_final"] == "APROVAR" and len(report["rodadas"]) == 2
    assert [c["corte_id"] for c in clips] == ["C01"] and clips[0]["gestor"] == "APROVADO"
    assert clips[0]["start"] == 100.0 and clips[0]["inicio"] == "00:01:40.000"
    assert (tmp_path / "lab" / "momentos_aprovados.json").exists()


def test_run_lab_escalates_after_max_rounds(settings, tmp_path):
    s = dataclasses.replace(settings, judge_min_score=7, lab_max_rounds=2)
    lista = [_m("C01", "00:01:40.000", "00:02:19.500", 8.0, "frase numero 100 aqui", "c01")]

    def fake(agent, prompt):
        if agent == "curador":
            return json.dumps(lista)
        return json.dumps({"decisao": "DEVOLVER", "tickets": [{"item": "C01", "problema": "x"}]})

    clips, report = L.run_lab(s, _cands(), _segs(), 600, tmp_path, fake, log)
    assert len(report["rodadas"]) == 3 and "escalado" in report  # 2 correções + decisão
    assert clips and clips[0]["gestor"] == "APROVADO_COM_RESSALVA"


def test_run_lab_invalid_json_gets_ticket(settings, tmp_path):
    s = dataclasses.replace(settings, judge_min_score=7, lab_max_rounds=1)
    answers = iter(["não sei fazer isso",
                    json.dumps([_m("C01", "00:01:40.000", "00:02:19.500", 9, "frase numero 100 aqui", "c01")]),
                    json.dumps({"decisao": "APROVAR"})])
    clips, report = L.run_lab(s, _cands(), _segs(), 600, tmp_path, lambda a, p: next(answers), log)
    assert report["rodadas"][0]["decisao"] == "DEVOLVER" and len(clips) == 1


def test_ressalva_with_tickets_triggers_correction_round(settings, tmp_path):
    s = dataclasses.replace(settings, judge_min_score=7)
    lista = [_m("C01", "00:01:40.000", "00:02:19.500", 8.0, "frase numero 100 aqui", "c01")]
    gestor = iter([{"decisao": "APROVAR_COM_RESSALVA", "tickets": [{"item": "C01", "problema": "risco"}]},
                   {"decisao": "APROVAR_COM_RESSALVA", "tickets": []}])
    calls = []

    def fake(agent, prompt):
        calls.append(agent)
        return json.dumps(lista) if agent == "curador" else json.dumps(next(gestor))

    clips, report = L.run_lab(s, _cands(), _segs(), 600, tmp_path, fake, log)
    assert calls == ["curador", "gestor", "curador", "gestor"]
    assert clips[0]["gestor"] == "APROVADO_COM_RESSALVA"


def test_normalize_tipo_aceita_sinonimos():
    assert L.normalize_tipo("História") == "historia"
    assert L.normalize_tipo("Momento engraçado") == "engracado"
    assert L.normalize_tipo("GAMEPLAY") == "gameplay"
    assert L.normalize_tipo("podcast") is None and L.normalize_tipo(None) is None


def test_tipo_ausente_vira_ticket_e_tipo_vai_para_o_clip(settings):
    lista = [_m("C01", "00:01:40.000", "00:02:19.500", 8.6, "frase numero 100 aqui", "c01", tipo="História"),
             _m("C02", "00:05:00.000", "00:05:29.500", 7.5, "frase numero 300 aqui", "c02", tipo=None)]
    items, tickets = L.check_momentos(lista, _cands(), _segs(), settings, None, 600)
    assert [t["item"] for t in tickets if "tipo" in t["problema"]] == ["C02"]
    clips = L.to_clips(items, settings)
    assert {c["corte_id"]: c["tipo"] for c in clips} == {"C01": "historia", "C02": None}
