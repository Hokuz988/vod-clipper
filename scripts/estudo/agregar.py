"""Junta as anotações de inserts (anotacoes/*.json) e mede a gramática dos GIFs/memes por grupo.

uso: python -I agregar.py <pasta estudo_gifs>   -> imprime tabelas e grava agregado.json
"""
import json
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

E = Path(sys.argv[1])
corpus = {}
for ln in (E / "corpus.tsv").read_text(encoding="utf-8").splitlines()[1:]:
    i, v, g, t, c = ln.split("\t")
    corpus[i] = {"grupo": g, "tipo": t, "canal": c}

MEME = {"meme_reacao", "meme_texto", "gif_anime"}
LITERAL = {"gif_literal", "foto_literal", "broll_video", "figurinha"}
FAMILIA = {**{c: "meme" for c in MEME}, **{c: "literal" for c in LITERAL},
           "cena_ilustrada": "cena", "chat": "chat", "texto_cinetico": "texto", "tela_jogo_ou_site": "tela",
           "video_assunto": "video_assunto", "rosto_convidado": "convidado",
           "efeito_pb": "efeito", "efeito_flash": "efeito", "efeito_outro": "efeito", "outro": "outro"}


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    return round(xs[f] + (xs[min(f + 1, len(xs) - 1)] - xs[f]) * (k - f), 2)


def dist(xs):
    return {"n": len(xs), "p10": q(xs, .1), "p25": q(xs, .25), "mediana": q(xs, .5), "p75": q(xs, .75), "p90": q(xs, .9)}


eventos = []
por_video = {}
for f in sorted((E / "anotacoes").glob("*.json")):
    a = json.loads(f.read_text(encoding="utf-8"))
    vid = a["id"]
    seg = json.loads((E / "segmentos" / f"{vid}.json").read_text(encoding="utf-8"))
    words = seg["palavras"]
    dur = seg["dur"]
    meta = corpus.get(vid, {"grupo": "?", "tipo": "?"})
    por_video[vid] = {"dur": dur, **meta, "resumo": a.get("resumo", ""), "eventos": len(a["eventos"])}
    segs_by_i = {s["i"]: s for s in seg["segmentos"]}
    for ev in a["eventos"]:
        g = ev.get("gatilho") or {}
        tg = g.get("t")
        wend = None
        if isinstance(tg, (int, float)):
            near = min(words, key=lambda w: abs(w[0] - tg)) if words else None
            if near and abs(near[0] - tg) < 0.15:
                wend = near[1]
        s0 = segs_by_i.get((ev.get("segs") or [None])[0], {})
        e = {"video": vid, **meta, "dur_video": dur, **{k: ev.get(k) for k in (
            "categoria", "modo", "animado", "fundo", "moldura", "entrada", "relacao", "momento", "fala_por_cima",
            "legenda_por_cima", "descricao", "texto_no_insert")},
            "familia": FAMILIA.get(ev.get("categoria"), "outro"),
            "ini": float(ev["ini"]), "fim": float(ev["fim"]), "dur": round(float(ev["fim"]) - float(ev["ini"]), 2),
            "gatilho": g.get("palavra"), "frase": g.get("frase"),
            "atraso_inicio_palavra": round(float(ev["ini"]) - tg, 2) if isinstance(tg, (int, float)) else None,
            "atraso_fim_palavra": round(float(ev["ini"]) - wend, 2) if wend else None,
            "som_entrada": s0.get("onset")}
        eventos.append(e)


def grupo_de(e):
    if e["grupo"] == "nosso":
        return "NOSSO"
    if e["grupo"] in ("kasai", "cliente"):
        return f"kasai:{e['tipo']}"
    return "externo"


G = defaultdict(list)
for e in eventos:
    G[grupo_de(e)].append(e)
    if e["grupo"] in ("kasai", "cliente"):
        G["kasai:TODOS"].append(e)

res = {}
for gname in sorted(G):
    evs = G[gname]
    vids = {e["video"] for e in evs} | {v for v, m in por_video.items() if grupo_de({**m, "video": v}) == gname}
    minutos = sum(por_video[v]["dur"] for v in vids) / 60
    r = {"videos": sorted(vids), "minutos": round(minutos, 2)}
    for fam in ("meme", "literal", "cena", "efeito", "chat", "tela", "texto"):
        xs = [e for e in evs if e["familia"] == fam]
        if not xs:
            continue
        d = {"total": len(xs), "por_min": round(len(xs) / max(minutos, 1e-9), 2),
             "duracao": dist([e["dur"] for e in xs]),
             "atraso_vs_inicio_palavra": dist([e["atraso_inicio_palavra"] for e in xs if e["atraso_inicio_palavra"] is not None]),
             "atraso_vs_fim_palavra": dist([e["atraso_fim_palavra"] for e in xs if e["atraso_fim_palavra"] is not None]),
             "modo": Counter(e["modo"] for e in xs).most_common(),
             "animado": Counter(e["animado"] for e in xs).most_common(),
             "entrada": Counter(e["entrada"] for e in xs).most_common(),
             "fundo": Counter(e["fundo"] for e in xs).most_common(),
             "moldura": Counter(e["moldura"] for e in xs).most_common(),
             "relacao": Counter(e["relacao"] for e in xs).most_common(),
             "momento": Counter(e["momento"] for e in xs).most_common(),
             "fala_por_cima": Counter(e["fala_por_cima"] for e in xs).most_common(),
             "legenda_por_cima": Counter(e["legenda_por_cima"] for e in xs).most_common(),
             "categoria": Counter(e["categoria"] for e in xs).most_common(),
             "com_som_na_entrada(onset>6)": sum(1 for e in xs if (e["som_entrada"] or 0) > 6)}
        if fam == "meme":
            per_vid = defaultdict(list)
            for e in xs:
                per_vid[e["video"]].append(e["ini"])
            gaps = [b - a for v in per_vid.values() for a, b in zip(sorted(v), sorted(v)[1:])]
            d["intervalo_entre_memes"] = dist(gaps)
            d["memes_por_video"] = {v: len(per_vid.get(v, [])) for v in sorted(vids)}
            d["primeiro_meme_frac_video"] = dist([min(v) / por_video[k]["dur"] for k, v in per_vid.items()])
            d["exemplos"] = [f"{e['video']} {e['ini']:.1f}s [{e['modo']}] {e['descricao'][:70]} <- \"{e['gatilho']}\" "
                             f"(atraso {e['atraso_inicio_palavra']})" for e in xs]
        r[fam] = d
    # tudo que sai do plano-base
    fora = [e for e in evs if e["familia"] != "efeito"]
    r["inserts_por_min"] = round(len(fora) / max(minutos, 1e-9), 2)
    ts = defaultdict(list)
    for e in fora:
        ts[e["video"]].append((e["ini"], e["fim"]))
    gaps = []
    for v, iv in ts.items():
        iv.sort()
        cur = 0.0
        for a, b in iv:
            gaps.append(a - cur)
            cur = max(cur, b)
        gaps.append(por_video[v]["dur"] - cur)
    r["rosto_sozinho_max_s"] = dist([g for g in gaps if g > 0])
    res[gname] = r

(E / "agregado.json").write_text(json.dumps({"grupos": res, "videos": por_video, "eventos": eventos},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
for gname, r in res.items():
    print(f"\n######## {gname}  ({len(r['videos'])} vídeos, {r['minutos']} min)  inserts/min={r['inserts_por_min']}  "
          f"maior trecho só de rosto: {r['rosto_sozinho_max_s']}")
    for fam in ("meme", "literal", "cena", "efeito", "chat", "tela", "texto"):
        if fam not in r:
            continue
        d = r[fam]
        print(f"  [{fam}] total={d['total']} /min={d['por_min']} dur={d['duracao']}")
        print(f"     atraso x início da palavra: {d['atraso_vs_inicio_palavra']}")
        print(f"     atraso x fim da palavra:    {d['atraso_vs_fim_palavra']}")
        for k in ("modo", "animado", "entrada", "fundo", "relacao", "momento", "fala_por_cima", "legenda_por_cima",
                  "categoria"):
            print(f"     {k}: {d[k]}")
        print(f"     som na entrada: {d['com_som_na_entrada(onset>6)']}/{d['total']}")
        if fam == "meme":
            print(f"     intervalo entre memes: {d['intervalo_entre_memes']}")
            print(f"     memes por vídeo: {d['memes_por_video']}")
            print(f"     1º meme (fração do vídeo): {d['primeiro_meme_frac_video']}")
