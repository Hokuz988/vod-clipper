"""CLI do worker.

  python -m worker run <url-do-vod | arquivo.mp4> [--redo ETAPA]
  python -m worker resume <job_id>
  python -m worker status [job_id]
  python -m worker doctor
"""
from __future__ import annotations

import argparse
import logging
import sys

from .config import load_settings
from .state import STAGES, JobState


def _console_logging() -> None:
    # console do Windows é cp1252: emojis em títulos/chat quebrariam o print
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    h.setLevel(logging.INFO)
    # no console só as mensagens do pipeline; o resto (httpx, HF...) vai só para o worker.log
    h.addFilter(lambda r: r.name.startswith("job.") or r.levelno >= logging.ERROR)
    root = logging.getLogger()
    root.addHandler(h)
    root.setLevel(logging.INFO)
    for noisy in ("faster_whisper", "httpx", "huggingface_hub", "pyscenedetect"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def cmd_run(args) -> int:
    from .pipeline import run_job

    s = load_settings()
    st, created = JobState.open_or_create(s.jobs_dir, args.source)
    print(f"job {st.job_id} ({'novo' if created else 'existente, retomando'})")
    if args.redo:
        st.reset_from(args.redo)
        if STAGES.index(args.redo) <= STAGES.index("judge"):
            from .stages.judge import clear_auto_judgement
            clear_auto_judgement(st.job_dir)
    return 0 if run_job(s, st) else 1


def cmd_resume(args) -> int:
    from .pipeline import run_job

    s = load_settings()
    job_dir = s.jobs_dir / args.job_id
    if not (job_dir / "state.json").exists():
        print(f"job não encontrado: {args.job_id}")
        return 2
    st = JobState.load(job_dir)
    if args.redo:
        st.reset_from(args.redo)
        if STAGES.index(args.redo) <= STAGES.index("judge"):
            from .stages.judge import clear_auto_judgement
            clear_auto_judgement(st.job_dir)
    return 0 if run_job(s, st) else 1


def cmd_status(args) -> int:
    s = load_settings()
    dirs = [s.jobs_dir / args.job_id] if args.job_id else sorted(p for p in s.jobs_dir.iterdir() if p.is_dir())
    for d in dirs:
        if not (d / "state.json").exists():
            continue
        st = JobState.load(d)
        marks = " ".join(f"{x}:{st.stages.get(x, {}).get('status', '-')}" for x in STAGES)
        print(f"{st.job_id:24} {st.status:18} {st.meta.get('title') or ''}")
        print(f"   {marks}")
        if st.error:
            print(f"   erro: {st.error.splitlines()[0][:200]}")
    return 0


def cmd_doctor(args) -> int:
    import shutil

    from .util import free_gb, setup_cuda_dlls

    s = load_settings()
    ok = True
    for name, tool in (("ffmpeg", s.ffmpeg), ("ffprobe", s.ffprobe), ("TwitchDownloaderCLI", str(s.twitch_downloader))):
        p = shutil.which(tool) or (tool if s.twitch_downloader.exists() and tool == str(s.twitch_downloader) else None)
        print(f"[{'ok' if p else 'FALTA'}] {name}: {p or tool}")
        ok &= bool(p)
    setup_cuda_dlls()
    try:
        import ctranslate2
        n = ctranslate2.get_cuda_device_count()
        print(f"[{'ok' if n else 'cpu'}] GPU CUDA: {n} dispositivo(s) {sorted(ctranslate2.get_supported_compute_types('cuda')) if n else ''}")
    except Exception as e:  # noqa: BLE001
        print(f"[cpu] GPU CUDA indisponível: {e}")
    print(f"[ok] DATA_DIR: {s.data_dir} ({free_gb(s.data_dir):.0f} GB livres, mínimo {s.min_free_gb:.0f})")
    print(f"[ok] Whisper: {s.whisper_model} {s.whisper_device}/{s.whisper_compute} idioma={s.whisper_language}")
    return 0 if ok else 1


def _client(role: str = "client"):
    import os

    from .client import ServerClient

    s = load_settings()
    token = os.environ.get("CLIENT_TOKEN" if role == "client" else "WORKER_TOKEN", "")
    if not token:
        raise SystemExit("CLIENT_TOKEN não configurado no .env")
    return ServerClient(s.server_url, token)


def cmd_daemon(args) -> int:
    from .daemon import make_daemon

    make_daemon().run_forever(once=args.once)
    return 0


def cmd_submit(args) -> int:
    r = _client().post("/api/jobs", {"url": args.url})
    j = r["job"]
    print(f"{'novo' if r['created'] else 'já existia'}: {j['job_id']} {j['status']} {j.get('note') or ''}")
    return 0


def cmd_jobs(args) -> int:
    c = _client()
    for w in c.get("/api/worker/status")["workers"]:
        print(f"worker {w['worker_id']}: {'ONLINE' if w['online'] else 'offline'} (há {w['seconds_ago']}s)")
    for j in c.get("/api/jobs")["jobs"]:
        print(f"{j['job_id']:24} {j['status']:22} {(j.get('current_stage') or ''):11} {j.get('title') or ''}")
        if j.get("error"):
            print(f"   erro: {str(j['error']).splitlines()[0][:150]}")
    return 0


def cmd_job_action(args) -> int:
    c = _client()
    path = f"/api/jobs/{args.job_id}/{args.cmd}"
    j = c.post(path, {"redo": args.redo} if getattr(args, "redo", None) else {})
    print(f"{j['job_id']}: {j['status']}")
    return 0


def cmd_canal(args) -> int:
    c = _client()
    if args.acao == "add":
        if not args.autorizado:
            print("Só monitore canais seus ou com autorização do streamer. Repita com --autorizado \"nota\".")
            return 2
        r = c.post("/api/channels", {"login": args.login, "template": args.template, "top_n": args.top,
                                     "authorized_note": args.autorizado})
        print(f"canal {r['login']} ativo (top {r['top_n']}, id {r.get('user_id') or '?'})")
    elif args.acao == "remove":
        print(c.delete(f"/api/channels/{args.login}"))
    elif args.acao in ("pause", "resume"):
        r = c.post(f"/api/channels/{args.login}/pause", {"paused": args.acao == "pause"})
        print(f"{r['login']}: {'ativo' if r['active'] else 'pausado'}")
    elif args.acao == "poll":
        print("jobs criados:", c.post("/api/channels/poll")["created"])
    else:
        for ch in c.get("/api/channels")["channels"]:
            print(f"{ch['login']:20} {'ativo' if ch['active'] else 'pausado':8} top={ch['top_n']} "
                  f"último check={ch.get('last_checked') or '-'} {ch.get('last_error') or ''}")
    return 0


def cmd_render(args) -> int:
    from .render.clip import render_job

    s = load_settings()
    log = logging.getLogger(f"job.{args.job_id}")
    only = [int(x) for x in args.clips.split(",")] if args.clips else None
    res = render_job(s, args.job_id, args.template, only, log)
    for r in res:
        print(f"{r['arquivo']}: {r['duracao_original_s']}s -> {r['duracao_final_s']}s | {r['enquadramento']['layout']} | "
              f"{len(r['zooms'])} punch-ins | {len(r['desvios'])} desvios")
    return 0


def cmd_retranscrever(args) -> int:
    import json as _json

    from .stages.lab import parse_ts
    from .stages.transcribe import retranscribe_range

    s = load_settings()
    rel = retranscribe_range(s, args.job_id, parse_ts(args.inicio), parse_ts(args.fim),
                             logging.getLogger(f"job.{args.job_id}"))
    print(_json.dumps(rel, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="worker", description="vod-clipper worker")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="cria (ou retoma) o job de um VOD")
    r.add_argument("source")
    r.add_argument("--redo", choices=STAGES, help="refaz a partir desta etapa")
    rs = sub.add_parser("resume", help="retoma um job pela id")
    rs.add_argument("job_id")
    rs.add_argument("--redo", choices=STAGES)
    stt = sub.add_parser("status", help="mostra o estado dos jobs")
    stt.add_argument("job_id", nargs="?")
    sub.add_parser("doctor", help="verifica ferramentas, GPU e disco")
    rd = sub.add_parser("render", help="edita os clipes de um job no template (vertical 9:16)")
    rd.add_argument("job_id")
    rd.add_argument("--template", default="kasai_v1")
    rd.add_argument("--clips", help="números dos clipes, ex.: 1,3")
    rt = sub.add_parser("retranscrever", help="refaz a transcrição de um intervalo do VOD (modelo atual + repescagem)")
    rt.add_argument("job_id")
    rt.add_argument("inicio", help="HH:MM:SS(.mmm)")
    rt.add_argument("fim", help="HH:MM:SS(.mmm)")
    d = sub.add_parser("daemon", help="modo serviço: pega jobs do server (SERVER_URL)")
    d.add_argument("--once", action="store_true", help="processa no máximo um job e sai")
    sb = sub.add_parser("submit", help="envia um VOD para a fila do server")
    sb.add_argument("url")
    sub.add_parser("jobs", help="lista jobs e o status do worker no server")
    for name in ("cancel",):
        x = sub.add_parser(name, help="cancela um job no server")
        x.add_argument("job_id")
    rq = sub.add_parser("requeue", help="retoma um job no server (opcional --redo ETAPA)")
    rq.add_argument("job_id")
    rq.add_argument("--redo", choices=STAGES)
    ca = sub.add_parser("canal", help="canais monitorados")
    ca.add_argument("acao", choices=["add", "list", "remove", "pause", "resume", "poll"])
    ca.add_argument("login", nargs="?")
    ca.add_argument("--top", type=int, default=10, help="máximo de clipes por VOD")
    ca.add_argument("--template")
    ca.add_argument("--autorizado", help="nota confirmando que o canal é seu/autorizado")
    _console_logging()  # antes do parse, para o --help sair em UTF-8
    args = p.parse_args(argv)
    try:
        if args.cmd == "requeue":
            args.cmd = "resume"
            return cmd_job_action(args)
        return {"run": cmd_run, "resume": cmd_resume, "status": cmd_status, "doctor": cmd_doctor,
                "daemon": cmd_daemon, "submit": cmd_submit, "jobs": cmd_jobs, "cancel": cmd_job_action,
                "canal": cmd_canal, "render": cmd_render, "retranscrever": cmd_retranscrever}[args.cmd](args)
    except KeyboardInterrupt:
        return 130
    except ValueError as e:
        print(f"erro: {e}")
        return 2
    except Exception as e:  # noqa: BLE001
        from .client import ServerUnavailable

        if isinstance(e, (ServerUnavailable, PermissionError, RuntimeError)):
            print(f"erro: {e}")
            return 3
        raise


if __name__ == "__main__":
    sys.exit(main())
