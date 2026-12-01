"""Julgamento pelo Laboratório de Cortes: [CURADOR] entrega a Lista de Momentos, [GESTOR] revisa.

Fluxo (por VOD), seguindo os modelos em .claude/modelos/:
  1. Curador recebe o contexto geral + o próprio papel + as marcações de pico (candidates) e devolve a
     Lista de Momentos em JSON.
  2. Checagens objetivas (sobreposição, duração, nota >= 7, gancho igual à transcrição) viram tickets.
  3. Gestor revisa (checklist 4.2) e devolve APROVAR / APROVAR_COM_RESSALVA / DEVOLVER + tickets.
  4. Até LAB_MAX_ROUNDS rodadas de correção; depois o Gestor "decide" (aceita com ressalva).
Tudo só texto; as chamadas usam `claude -p --agent <papel>` (assinatura do Claude Code, sem API).
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path
from typing import Callable

from ..config import REPO_ROOT, Settings
from ..util import write_json_atomic
from .candidates import hms, iou, sentences

CallFn = Callable[[str, str], str]  # (agente, prompt) -> texto da resposta


def parse_ts(v) -> float:
    """HH:MM:SS.mmm | MM:SS | segundos -> segundos."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", ".")
    parts = s.split(":")
    if not all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts) or len(parts) > 3:
        raise ValueError(f"timestamp inválido: {v!r}")
    total = 0.0
    for p in parts:
        total = total * 60 + float(p)
    return total


def fmt_ts(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d}.{ms % 1000:03d}"


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", t).split())


def lab_dir(s: Settings) -> Path:
    return s.lab_dir if s.lab_dir.is_absolute() else REPO_ROOT / s.lab_dir


def read_model(s: Settings, name: str) -> str:
    p = lab_dir(s) / name
    return p.read_text(encoding="utf-8") if p.exists() else f"({name} não encontrado)"


def load_dna(s: Settings) -> dict | None:
    d = REPO_ROOT / "templates" / "dna"
    files = sorted(d.glob("dna_v*.json")) if d.exists() else []
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def duration_range(s: Settings, dna: dict | None) -> tuple[float, float]:
    try:
        return float(dna["duracao"]["min_s"]), float(dna["duracao"]["max_s"])
    except (TypeError, KeyError, ValueError):
        return s.clip_min_s, s.clip_max_s


# Tipo do corte (cliente 2026-11-25): "após ser decidido quais clipes são bons, classificar eles por tipo
# (história, gameplay, momento engraçado) e separar o tipo de edição para cada". Perfis em templates/perfis/.
TIPOS = ("historia", "gameplay", "engracado")
_TIPO_SINONIMOS = {"historia": "historia", "storytime": "historia", "narrativa": "historia",
                   "gameplay": "gameplay", "jogo": "gameplay", "game": "gameplay", "quiz": "gameplay",
                   "engracado": "engracado", "momento engracado": "engracado", "momento_engracado": "engracado",
                   "humor": "engracado", "reacao": "engracado", "zoeira": "engracado", "funny": "engracado"}


def normalize_tipo(v) -> str | None:
    """'História', 'momento engraçado', 'Gameplay' -> 'historia' | 'engracado' | 'gameplay'; None se não reconhece."""
    if not v:
        return None
    return _TIPO_SINONIMOS.get(_norm(str(v)).replace(" de ", " "), None)


CONTEXT_BEFORE_S = 120.0  # quanto o Curador enxerga antes de cada janela (regra 4.1: buscar contexto)


def _material(cands: dict, segs: list[dict]) -> str:
    sents = sentences(segs)
    out = []
    for c in cands["candidates"]:
        lo, hi = c["start"] - CONTEXT_BEFORE_S, c["end"] + 30
        out.append(f"### {c['id']}  pico {hms(c['peak'])}  janela {fmt_ts(c['start'])}-{fmt_ts(c['end'])} "
                   f"(sinais {c['score']:.2f} {c['scores']})")
        ctx_marked = False
        for x in sents:
            if x["end"] >= lo and x["start"] <= hi:
                if x["end"] < c["start"] - 30 and not ctx_marked:
                    out.append(f"(antes da janela: material de CONTEXTO, até {CONTEXT_BEFORE_S:.0f} s antes)")
                    ctx_marked = True
                elif ctx_marked and x["end"] >= c["start"] - 30:
                    out.append("(janela)")
                    ctx_marked = False
                out.append(f"[{fmt_ts(x['start'])}-{fmt_ts(x['end'])}] {x['text']}")
        ch = c.get("chat")
        if ch:
            out.append(f"chat: {ch['messages']} msgs ({ch['per_min']}/min); tokens {ch['top_tokens'][:8]}; "
                       f"mensagens: {ch['samples'][:8]}")
        out.append("")
    return "\n".join(out)


def curador_prompt(s: Settings, cands: dict, segs: list[dict], dna: dict | None, tickets: list[dict] | None,
                   previous: list | None) -> str:
    dmin, dmax = duration_range(s, dna)
    dna_part = ({k: dna.get(k) for k in ("duracao", "estrutura", "embalagem")} if dna else
                f"nenhum DNA aprovado: duração {dmin:.0f}-{dmax:.0f}s, gancho livre, título até 60 caracteres")
    parts = [
        "# CONTEXTO GERAL", read_model(s, "CONTEXTO_LABORATORIO_DE_CORTES.md"),
        "# SEU PAPEL", read_model(s, "CONTEXTO_CURADOR.md"),
        "# DNA (apenas duracao, estrutura, embalagem)", json.dumps(dna_part, ensure_ascii=False),
        "# PROJETO",
        f"Live: \"{cands.get('title')}\" ({cands.get('channel')}), {cands.get('duration', 0) / 3600:.1f} h.",
        f"Meta: até {s.clips_max} cortes com nota_final >= {s.judge_min_score}, duração {dmin:.0f}-{dmax:.0f}s, "
        "sem sobreposição.",
        "A live inteira já foi varrida por sinais (chat, áudio, cenas). As MARCAÇÕES DE PICO abaixo são os "
        f"{len(cands['candidates'])} blocos de maior energia, com a transcrição de cada um (frases com tempo) "
        "e o resumo do chat. Faça as 3 passadas sobre esse material. Pode recuar o início até 120 s antes da janela "
        "(para incluir o CONTEXTO, regra 4.1) e estender o fim até 30 s, usando os tempos das frases, e pode juntar "
        "marcações vizinhas da mesma história. Preencha \"contexto\" e, se precisar, \"contexto_tela\" em cada item, e classifique cada um em \"tipo\" (historia | gameplay | engracado) com \"tipo_motivo\" (seção 6.1).",
        "Em cada item inclua \"candidato\": o id da marcação de pico usada (ex.: \"c03\").",
        "Responda SOMENTE com a Lista de Momentos em JSON (um array), sem texto antes ou depois.",
        "# MARCAÇÕES DE PICO", _material(cands, segs),
    ]
    if tickets:
        parts += ["# TICKETS DO GESTOR (corrija e entregue a lista inteira de novo)",
                  json.dumps(tickets, ensure_ascii=False, indent=1),
                  "# SUA ENTREGA ANTERIOR", json.dumps(previous, ensure_ascii=False)]
    return "\n\n".join(parts)


def gestor_prompt(s: Settings, cands: dict, momentos: list[dict], auto_tickets: list[dict], rodada: int,
                  dna: dict | None) -> str:
    dmin, dmax = duration_range(s, dna)
    return "\n\n".join([
        "# CONTEXTO GERAL", read_model(s, "CONTEXTO_LABORATORIO_DE_CORTES.md"),
        "# SEU PAPEL", read_model(s, "CONTEXTO_GESTOR.md"),
        "# TAREFA",
        f"Revise a Lista de Momentos do [CURADOR] (rodada {rodada}) com o checklist 4.2 e a Matriz de Decisão. "
        f"Meta: até {s.clips_max} cortes, nota >= {s.judge_min_score}, duração {dmin:.0f}-{dmax:.0f}s. "
        "As checagens objetivas do sistema já encontraram os problemas listados em CHECAGEM AUTOMÁTICA "
        "(inclua-os como tickets se concordar). Avalie também: autonomia, gancho, riscos, invasão de escopo.",
        "Responda SOMENTE com JSON: {\"decisao\": \"APROVAR\"|\"APROVAR_COM_RESSALVA\"|\"DEVOLVER\", "
        "\"ressalvas\": \"...\", \"tickets\": [{\"item\": \"C01\", \"problema\": \"...\", \"regra_violada\": \"...\", "
        "\"esperado\": \"...\"}], \"reprovados\": [\"ids que devem sair da lista\"]}",
        "# CHECAGEM AUTOMÁTICA", json.dumps(auto_tickets, ensure_ascii=False),
        "# LISTA DE MOMENTOS", json.dumps(momentos, ensure_ascii=False, indent=1),
        "# MARCAÇÕES DE PICO (para conferir o texto)", _material(cands, []),
    ])


def extract_json_any(text: str):
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    starts = [i for i in (t.find("["), t.find("{")) if i >= 0]
    if not starts:
        raise ValueError("resposta sem JSON")
    a = min(starts)
    b = max(t.rfind("]"), t.rfind("}"))
    return json.loads(t[a:b + 1])


def check_momentos(momentos, cands: dict, segs: list[dict], s: Settings, dna: dict | None,
                   duration: float) -> tuple[list[dict], list[dict]]:
    """Valida a Lista de Momentos. Retorna (itens normalizados, tickets objetivos)."""
    if isinstance(momentos, dict):
        momentos = momentos.get("momentos") or momentos.get("lista") or momentos.get("clips") or []
    if not isinstance(momentos, list):
        raise ValueError("a Lista de Momentos precisa ser um array JSON")
    dmin, dmax = duration_range(s, dna)
    by_id = {c["id"]: c for c in cands["candidates"]}
    full = _norm(" ".join(x["text"] for x in segs))
    items, tickets = [], []

    def ticket(item, problema, regra, esperado):
        tickets.append({"item": item, "problema": problema, "regra_violada": regra, "esperado": esperado})

    for i, m in enumerate(momentos):
        mid = str(m.get("id") or f"C{i + 1:02d}")
        try:
            ini, fim = parse_ts(m.get("inicio")), parse_ts(m.get("fim"))
        except ValueError as e:
            ticket(mid, str(e), "checklist 4.2 (HH:MM:SS.mmm)", "inicio/fim no formato HH:MM:SS.mmm")
            continue
        if not 0 <= ini < fim <= duration + 1:
            ticket(mid, f"tempos fora da live ({m.get('inicio')}-{m.get('fim')})", "checklist 4.2", "tempos válidos")
            continue
        cand = by_id.get(str(m.get("candidato", "")).lower())
        if cand is None:  # acha a marcação mais próxima
            cand = max(cands["candidates"], key=lambda c: iou((ini, fim), (c["start"], c["end"])), default=None)
        if cand is None or ini < cand["start"] - CONTEXT_BEFORE_S - 5 or fim > cand["end"] + 35:
            ticket(mid, "trecho longe das marcações de pico", "escopo do projeto", "usar uma marcação de pico")
            continue
        try:
            nota = float(m.get("nota_final"))
        except (TypeError, ValueError):
            notas = m.get("notas") or {}
            vals = [float(v) for v in notas.values() if isinstance(v, (int, float))]
            nota = sum(vals) / len(vals) if vals else 0.0
        dur = fim - ini
        if not dmin - 3 <= dur <= dmax + 3:
            ticket(mid, f"duração {dur:.1f}s fora da faixa {dmin:.0f}-{dmax:.0f}s", "DNA.duracao / checklist 4.2",
                   "ajustar início/fim ou indicar sugestao_enxugar")
        gancho = str(m.get("frase_gancho") or "").strip()
        if not gancho:
            ticket(mid, "sem frase_gancho", "checklist 4.2", "texto exato das primeiras palavras")
        elif _norm(gancho)[:60] not in full:
            ticket(mid, f"frase_gancho não aparece na transcrição: {gancho[:80]!r}", "checklist 4.2",
                   "copiar o gancho exatamente da transcrição")
        tipo = normalize_tipo(m.get("tipo"))
        if tipo is None:
            ticket(mid, f"tipo ausente ou inválido: {m.get('tipo')!r}", "CURADOR 6.1 (tipo do corte)",
                   "tipo = historia | gameplay | engracado, com tipo_motivo")
        items.append({**m, "id": mid, "_ini": ini, "_fim": fim, "_nota": round(nota, 2), "_cand": cand["id"],
                      "tipo": tipo})

    items.sort(key=lambda x: -x["_nota"])
    kept: list[dict] = []
    for it in items:
        if any(iou((it["_ini"], it["_fim"]), (k["_ini"], k["_fim"])) > 0 for k in kept):
            ticket(it["id"], "sobrepõe outro corte", "checklist 4.2", "sem sobreposição")
            continue
        kept.append(it)
    return kept, tickets


def to_clips(items: list[dict], s: Settings) -> list[dict]:
    """Converte a Lista de Momentos aprovada no formato que o corte usa."""
    out = []
    for it in items:
        ini, fim = it["_ini"], it["_fim"]
        out.append({
            "id": it["_cand"], "corte_id": it["id"], "score": max(1, min(10, int(it["_nota"]))),
            "nota_final": it["_nota"], "title": str(it.get("titulo_sugerido") or it.get("resumo") or "corte")[:100],
            "reason": str(it.get("por_que_funciona") or "")[:600], "start": round(ini, 3), "end": round(fim, 3),
            "duration": round(fim - ini, 2), "start_hms": hms(ini), "hashtags": it.get("hashtags") or [],
            "inicio": fmt_ts(ini), "fim": fmt_ts(fim), "frase_gancho": it.get("frase_gancho"),
            "resumo": it.get("resumo"), "notas": it.get("notas"), "sugestao_enxugar": it.get("sugestao_enxugar"),
            "riscos": it.get("riscos") or [], "gestor": it.get("_gestor"),
            "contexto": it.get("contexto") or "", "contexto_tela": it.get("contexto_tela") or "",
            "tipo": it.get("tipo"), "tipo_motivo": it.get("tipo_motivo") or "",
        })
    return out


def run_lab(s: Settings, cands: dict, segs: list[dict], duration: float, job_dir: Path, call: CallFn,
            log: logging.Logger) -> tuple[list[dict], dict]:
    """Executa Curador -> Gestor (com tickets) e devolve (clips, relatório)."""
    dna = load_dna(s)
    out_dir = job_dir / "lab"
    out_dir.mkdir(exist_ok=True)
    tickets: list[dict] | None = None
    previous = None
    report: dict = {"rodadas": []}
    final_items: list[dict] = []
    for rodada in range(1, s.lab_max_rounds + 2):
        log.info("laboratório: [CURADOR] rodada %d...", rodada)
        raw = call("curador", curador_prompt(s, cands, segs, dna, tickets, previous))
        (out_dir / f"curador_r{rodada}.txt").write_text(raw, encoding="utf-8")
        try:
            momentos = extract_json_any(raw)
            items, auto = check_momentos(momentos, cands, segs, s, dna, duration)
        except (ValueError, json.JSONDecodeError) as e:
            momentos, items, auto = None, [], [{"item": "*", "problema": f"entrega inválida: {e}",
                                                 "regra_violada": "formato da Lista de Momentos",
                                                 "esperado": "array JSON no formato 4.3"}]
        log.info("laboratório: [GESTOR] revisando rodada %d (%d itens, %d problemas objetivos)...",
                 rodada, len(items), len(auto))
        if momentos is None:
            review = {"decisao": "DEVOLVER", "tickets": auto, "reprovados": []}
        else:
            raw_g = call("gestor", gestor_prompt(s, cands, momentos, auto, rodada, dna))
            (out_dir / f"gestor_r{rodada}.txt").write_text(raw_g, encoding="utf-8")
            try:
                review = extract_json_any(raw_g)
                if not isinstance(review, dict):
                    raise ValueError("revisão não é objeto")
            except (ValueError, json.JSONDecodeError):
                review = {"decisao": "DEVOLVER" if auto else "APROVAR", "tickets": auto, "reprovados": [],
                          "ressalvas": "revisão do Gestor ilegível; valeram as checagens automáticas"}
        decisao = str(review.get("decisao", "")).upper()
        g_tickets = review.get("tickets") or []
        report["rodadas"].append({"rodada": rodada, "itens": len(items), "auto_tickets": auto,
                                  "decisao": decisao, "tickets": g_tickets, "ressalvas": review.get("ressalvas")})
        reprov = {str(x) for x in review.get("reprovados") or []}
        # itens com problema objetivo grave (sobreposição/duração/ forma) saem da lista final
        bad = {t["item"] for t in auto if "sobrepõe" in t["problema"] or "duração" in t["problema"]}
        aprovados = [it for it in items if it["id"] not in reprov and it["id"] not in bad
                     and it["_nota"] >= s.judge_min_score]
        for it in aprovados:
            it["_gestor"] = "APROVADO" if decisao == "APROVAR" else "APROVADO_COM_RESSALVA"
        final_items = aprovados
        last_round = rodada > s.lab_max_rounds
        # APROVAR_COM_RESSALVA com tickets = matriz do Gestor: os itens dos tickets voltam ao Curador
        if decisao == "APROVAR" or (decisao.startswith("APROVAR") and not g_tickets) or last_round:
            if last_round and not decisao.startswith("APROVAR"):
                report["escalado"] = "limite de rodadas: Gestor aceitou os itens válidos com ressalva"
            break
        tickets, previous = (g_tickets or auto), momentos
    report["decisao_final"] = report["rodadas"][-1]["decisao"]
    clips = to_clips(final_items[: s.clips_max], s)
    write_json_atomic(out_dir / "momentos_aprovados.json",
                      [{k: v for k, v in it.items() if not k.startswith("_")} for it in final_items[: s.clips_max]])
    write_json_atomic(out_dir / "relatorio_gestor.json", report)
    return clips, report
