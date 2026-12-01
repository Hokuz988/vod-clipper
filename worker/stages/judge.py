"""Etapa 6: julgamento dos candidatos (só texto, nunca vídeo).

Modos (JUDGE_MODE no .env):
  headless - o worker chama `claude -p` (CLI da assinatura, sem API) e exige JSON; valida e tenta de novo.
             Se falhar, cai para manual.
  manual   - grava judge_prompt.md no job e espera `judgement.json` (escrito por você/Claude Code); depois `resume`.
  chat     - espera o julgamento via server/MCP (Fase 4+, precisa de URL pública).
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

from ..config import Settings
from ..errors import WorkerError
from ..state import JobState, now_iso
from ..util import read_json, write_json_atomic
from .candidates import hms, sentences
from .transcribe import load_transcript


class NeedsJudgement(WorkerError):
    """O job espera um julgamento externo (status AGUARDANDO_JULGAMENTO)."""


SCHEMA_HINT = """{
  "clips": [
    {
      "id": "c01",
      "score": 8,
      "title": "título curto e chamativo, sem clickbait mentiroso",
      "reason": "por que funciona (gancho, punchline, reação)",
      "start": 1234.5,
      "end": 1278.9,
      "hashtags": ["#twitch", "#..."]
    }
  ]
}"""


def build_prompt(cands: dict, segs: list[dict], s: Settings) -> str:
    sents = sentences(segs)
    lines = [
        "Você é editor de clipes curtos (TikTok/Shorts/Reels) de lives brasileiras da Twitch.",
        f"Live: \"{cands.get('title')}\" do canal {cands.get('channel')}. "
        f"Abaixo estão {len(cands['candidates'])} trechos pré-selecionados por sinais (chat, áudio, cenas).",
        "",
        "Para CADA trecho, avalie com nota de 1 a 10 o potencial de viralizar como clipe isolado:",
        "- precisa de gancho nos primeiros segundos e fazer sentido sem contexto da live;",
        "- valorize humor, reação forte, jogada épica, fala marcante, interação engraçada com o chat;",
        "- penalize conversa morta, contexto demais, leitura de tela, propaganda, música alta (risco de DMCA).",
        f"Escolha start/end (em segundos do VOD) usando os tempos das FRASES listadas, para começar e "
        f"terminar em frases completas. Duração entre {s.clip_min_s:.0f} e {s.clip_max_s:.0f} s. "
        "Pode ajustar a janela dentro da área mostrada.",
        "Título em português, até 70 caracteres. 3 a 6 hashtags.",
        "",
        "Responda SOMENTE com um JSON válido, sem texto antes ou depois, neste formato:",
        SCHEMA_HINT,
        "Inclua TODOS os ids, mesmo os de nota baixa.",
        "",
        "=== TRECHOS ===",
    ]
    for c in cands["candidates"]:
        lo, hi = c["start"] - 15, c["end"] + 15
        lines.append("")
        lines.append(f"## {c['id']}  janela {c['start']:.1f}-{c['end']:.1f}s ({c['start_hms']}-{c['end_hms']}), "
                     f"score sinais {c['score']:.2f} {c['scores']}")
        for x in sents:
            if x["end"] >= lo and x["start"] <= hi:
                mark = "" if c["start"] - 0.5 <= x["start"] <= c["end"] + 0.5 else " (fora da janela)"
                lines.append(f"[{x['start']:.1f}-{x['end']:.1f}] {x['text']}{mark}")
        ch = c.get("chat")
        if ch:
            lines.append(f"chat: {ch['messages']} msgs ({ch['per_min']}/min); tokens {ch['top_tokens'][:8]}; "
                         f"exemplos: {ch['samples'][:6]}")
    return "\n".join(lines)


def extract_json(text: str) -> dict:
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1)
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("resposta sem objeto JSON")
    return json.loads(t[a:b + 1])


def _nearest(value: float, options: list[float], tol: float) -> float:
    best = min(options, key=lambda o: abs(o - value), default=value)
    return best if abs(best - value) <= tol else value


def validate_judgement(doc: dict, cands: dict, segs: list[dict], s: Settings, duration: float) -> list[dict]:
    """Valida e normaliza. Lança ValueError com a lista de problemas (usada no retry do LLM)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("clips"), list):
        raise ValueError('o JSON precisa ter a chave "clips" com uma lista')
    by_id = {c["id"]: c for c in cands["candidates"]}
    sents = sentences(segs)
    starts, ends = [x["start"] for x in sents], [x["end"] for x in sents]
    errors, out, seen = [], [], set()
    for i, j in enumerate(doc["clips"]):
        where = f"clips[{i}]"
        if not isinstance(j, dict):
            errors.append(f"{where}: não é objeto")
            continue
        cid = j.get("id")
        if cid not in by_id:
            errors.append(f"{where}: id desconhecido {cid!r}")
            continue
        if cid in seen:
            errors.append(f"{where}: id repetido {cid}")
            continue
        seen.add(cid)
        try:
            score = int(round(float(j.get("score"))))
            start, end = float(j.get("start")), float(j.get("end"))
        except (TypeError, ValueError):
            errors.append(f"{cid}: score/start/end precisam ser números")
            continue
        if not 1 <= score <= 10:
            errors.append(f"{cid}: score fora de 1-10")
        c = by_id[cid]
        if start < c["start"] - 30 or end > c["end"] + 30:
            errors.append(f"{cid}: start/end muito longe da janela {c['start']}-{c['end']}")
        start = _nearest(start, starts, 3.0)
        end = _nearest(end, ends, 3.0)
        start, end = max(0.0, start), min(duration, end)
        if end - start < s.clip_min_s - 5 or end - start > s.clip_max_s + 5:
            errors.append(f"{cid}: duração {end - start:.1f}s fora de {s.clip_min_s:.0f}-{s.clip_max_s:.0f}s")
        title = str(j.get("title") or "").strip()
        if not title:
            errors.append(f"{cid}: título vazio")
        tags = j.get("hashtags") or []
        if not isinstance(tags, list):
            errors.append(f"{cid}: hashtags precisa ser lista")
            tags = []
        tags = ["#" + str(t).lstrip("#").replace(" ", "") for t in tags if str(t).strip()][:8]
        out.append({"id": cid, "score": score, "title": title[:100], "reason": str(j.get("reason") or "")[:500],
                    "start": round(start, 2), "end": round(end, 2), "duration": round(end - start, 2),
                    "start_hms": hms(start), "hashtags": tags})
    missing = set(by_id) - seen
    if missing and len(missing) > len(by_id) // 2:
        errors.append(f"faltam ids: {sorted(missing)}")
    if errors:
        raise ValueError("; ".join(errors[:20]))
    out.sort(key=lambda x: (-x["score"], x["start"]))
    return out


def _call_claude(prompt: str, s: Settings, cwd: Path, log: logging.Logger, agent: str | None = None) -> str:
    exe = shutil.which(s.claude_cli)
    if not exe:
        raise FileNotFoundError(f"claude CLI não encontrado ({s.claude_cli})")
    cmd = [exe, "-p", "--output-format", "json"]
    if agent:
        # agentes do projeto (.claude/agents) são achados a partir do repo; o material vai no prompt,
        # então nenhuma ferramenta é necessária (só texto)
        cmd += ["--agent", agent, "--tools", ""]
    if s.judge_model:
        cmd += ["--model", s.judge_model]
    log.info("julgamento headless: chamando claude -p (%d caracteres)...", len(prompt))
    cp = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                        cwd=cwd, timeout=s.judge_timeout_s)
    if cp.returncode != 0:
        raise RuntimeError(f"claude -p saiu com {cp.returncode}: {(cp.stderr or cp.stdout)[-500:]}")
    try:
        env = json.loads(cp.stdout)
        if env.get("is_error"):
            raise RuntimeError(f"claude -p retornou erro: {str(env.get('result'))[:300]}")
        return str(env.get("result", ""))
    except json.JSONDecodeError:
        return cp.stdout


def _write_manual_files(st: JobState, prompt: str, mode: str) -> None:
    (st.job_dir / "judge_prompt.md").write_text(prompt, encoding="utf-8")
    (st.job_dir / "COMO_JULGAR.md").write_text(
        "# Julgamento pendente\n\n"
        f"Modo: {mode}. Leia `judge_prompt.md` (ou peça ao Claude Code nesta pasta para ler),\n"
        "grave a resposta JSON em `judgement.json` nesta pasta e rode:\n\n"
        f"    python -m worker resume {st.job_id}\n", encoding="utf-8")


def run_judge(s: Settings, st: JobState, log: logging.Logger) -> dict:
    cands = read_json(st.job_dir / "candidates.json")
    segs = load_transcript(st.job_dir)
    duration = float(st.meta["duration"])
    jpath = st.job_dir / "judgement.json"

    if not cands["candidates"]:
        write_json_atomic(jpath, {"clips": [], "source": "vazio", "judged_at": now_iso()})
        return {"clips": 0, "source": "vazio"}

    if jpath.exists():  # julgamento externo (manual/chat) ou do laboratório já entregue
        doc = read_json(jpath)
        if doc.get("source") == "lab":
            write_json_atomic(st.job_dir / "judged.json", {"clips": doc["clips"], "source": "lab",
                                                           "judged_at": now_iso()})
            return {"clips": len(doc["clips"]), "source": "lab"}
        try:
            clips = validate_judgement(doc, cands, segs, s, duration)
        except (ValueError, json.JSONDecodeError) as e:
            raise WorkerError(f"judgement.json inválido: {e}") from e
        write_json_atomic(st.job_dir / "judged.json", {"clips": clips, "source": doc.get("source", "externo"),
                                                       "judged_at": now_iso()})
        log.info("julgamento ok (%s): %d trechos avaliados", doc.get("source", "externo"), len(clips))
        return {"clips": len(clips), "source": doc.get("source", "externo")}

    prompt = build_prompt(cands, segs, s)
    if s.judge_mode == "headless" and s.judge_engine == "lab":
        from ..config import REPO_ROOT
        from .lab import run_lab

        try:
            clips, report = run_lab(s, cands, segs, duration, st.job_dir,
                                    lambda agent, p: _call_claude(p, s, REPO_ROOT, log, agent=agent), log)
            write_json_atomic(jpath, {"clips": clips, "source": "lab", "gestor": report})
            write_json_atomic(st.job_dir / "judged.json", {"clips": clips, "source": "lab", "judged_at": now_iso()})
            log.info("laboratório ok: %d cortes aprovados (decisão do Gestor: %s)", len(clips),
                     report.get("decisao_final"))
            return {"clips": len(clips), "source": "lab", "rodadas": len(report["rodadas"])}
        except (FileNotFoundError, RuntimeError, subprocess.TimeoutExpired) as e:
            log.warning("laboratório falhou (%s); usando o julgamento simples", str(e)[:200])
    if s.judge_mode == "headless":
        attempt_prompt, last_err = prompt, ""
        for attempt in range(1, s.judge_retries + 1):
            try:
                raw = _call_claude(attempt_prompt, s, st.job_dir, log)
                (st.job_dir / f"judge_raw_{attempt}.txt").write_text(raw, encoding="utf-8")
                doc = extract_json(raw)
                clips = validate_judgement(doc, cands, segs, s, duration)
                doc["source"] = "headless"
                write_json_atomic(jpath, doc)
                write_json_atomic(st.job_dir / "judged.json",
                                  {"clips": clips, "source": "headless", "judged_at": now_iso()})
                log.info("julgamento headless ok: %d trechos avaliados", len(clips))
                return {"clips": len(clips), "source": "headless", "attempts": attempt}
            except (ValueError, json.JSONDecodeError) as e:
                last_err = str(e)
                log.warning("tentativa %d: resposta inválida: %s", attempt, last_err[:300])
                attempt_prompt = (prompt + "\n\n=== ATENÇÃO ===\nSua resposta anterior foi rejeitada: "
                                  f"{last_err}\nResponda de novo SOMENTE com o JSON válido.")
            except (FileNotFoundError, RuntimeError, subprocess.TimeoutExpired) as e:
                last_err = str(e)
                log.warning("tentativa %d: falha ao chamar claude: %s", attempt, last_err[:300])
        log.warning("headless falhou (%s); caindo para o modo manual", last_err[:200])
        _write_manual_files(st, prompt, "manual (queda do headless)")
    else:
        _write_manual_files(st, prompt, s.judge_mode)
    raise NeedsJudgement(f"aguardando julgamento: grave {jpath} e rode 'resume {st.job_id}'")


def clear_auto_judgement(job_dir: Path) -> bool:
    """Ao refazer o julgamento, descarta o automático (headless/lab); mantém manual/chat."""
    jpath = job_dir / "judgement.json"
    removed = False
    if jpath.exists():
        try:
            src = read_json(jpath).get("source")
        except (ValueError, OSError):
            src = None
        if src in ("headless", "lab", None):
            jpath.unlink()
            removed = True
    (job_dir / "judged.json").unlink(missing_ok=True)
    return removed
