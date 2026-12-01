"""Daemon contra um server real (TestClient) com etapas falsas, sem rede/GPU."""
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from server.config import load_server_settings
from worker import pipeline
from worker.client import ServerClient, ServerUnavailable
from worker.control import CANCEL
from worker.daemon import Daemon
from worker.state import JobState

CT, WT = "c" * 32, "w" * 32


@pytest.fixture
def stack(tmp_path, monkeypatch, settings):
    monkeypatch.setenv("SERVER_DB", str(tmp_path / "s.sqlite"))
    monkeypatch.setenv("CLIENT_TOKEN", CT)
    monkeypatch.setenv("WORKER_TOKEN", WT)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "")
    monkeypatch.setenv("TWITCH_CLIENT_ID", "")
    from server.api import create_app
    app = create_app(load_server_settings(env_file=tmp_path / "x.env"), background=False)
    tc = TestClient(app)
    tc.__enter__()
    client = ServerClient("http://testserver", WT, "pc")
    client.http = tc  # TestClient tem a mesma API de httpx.Client
    client.http.headers["Authorization"] = f"Bearer {WT}"
    d = Daemon(settings, client, poll_s=0)
    yield tc, d, app.app.state.svc, settings
    tc.__exit__(None, None, None)


def fake_stages(settings, calls, judge_needs=False):
    def mk(name):
        def fn(s, st, log):
            calls.append(name)
            if name == "ingest":
                st.meta.update(duration=100, title="Live teste", channel="canal")
            if name == "candidates":
                (st.job_dir / "candidates.json").write_text(json.dumps({"candidates": [{"id": "c01"}]}))
            if name == "judge" and judge_needs and not (st.job_dir / "judgement.json").exists():
                from worker.stages.judge import NeedsJudgement
                raise NeedsJudgement("aguardando")
            if name == "cut":
                out = settings.outputs_dir / st.job_id
                out.mkdir(parents=True, exist_ok=True)
                (out / "metadata.json").write_text(json.dumps({"clips": [{"id": "c01", "title": "t", "score": 9}]}))
            return {}
        return fn
    return {n: mk(n) for n in ("ingest", "chat", "transcribe", "signals", "candidates", "judge", "cut")}


def test_daemon_end_to_end(stack, monkeypatch):
    tc, d, svc, settings = stack
    calls = []
    monkeypatch.setattr(pipeline, "STAGE_FNS", fake_stages(settings, calls))
    svc.submit_vod("https://www.twitch.tv/videos/123456789")
    d.run_forever(once=True)
    j = svc.get_job("twitch-123456789")
    assert j["status"] == "PRONTO" and j["title"] == "Live teste"
    assert svc.list_candidates("twitch-123456789")["candidates"][0]["id"] == "c01"
    assert svc.list_clips("twitch-123456789")[0]["clips"][0]["score"] == 9
    assert any("Clipes prontos" in m for m in svc.notifier.sent)
    assert calls == ["ingest", "chat", "transcribe", "signals", "candidates", "judge", "cut"]


def test_daemon_chat_judgement_roundtrip(stack, monkeypatch):
    tc, d, svc, settings = stack
    calls = []
    monkeypatch.setattr(pipeline, "STAGE_FNS", fake_stages(settings, calls, judge_needs=True))
    svc.submit_vod("223456789")
    d.run_forever(once=True)
    assert svc.get_job("twitch-223456789")["status"] == "AGUARDANDO_JULGAMENTO"
    svc.submit_judgement("twitch-223456789", {"clips": [{"id": "c01", "score": 8, "start": 1, "end": 30,
                                                          "title": "x"}]})
    d.run_forever(once=True)
    assert svc.get_job("twitch-223456789")["status"] == "PRONTO"
    st = JobState.load(settings.jobs_dir / "twitch-223456789")
    assert json.loads((st.job_dir / "judgement.json").read_text())["source"] == "chat"
    assert calls.count("ingest") == 1  # retomou, não refez


def test_daemon_cancel(stack, monkeypatch):
    tc, d, svc, settings = stack
    calls = []
    stages = fake_stages(settings, calls)

    def slow_transcribe(s, st, log):
        svc.cancel_job(st.job_id)   # usuário cancela no meio
        CANCEL.set()                # (o heartbeat faria isso)
        return {}

    stages["transcribe"] = slow_transcribe
    monkeypatch.setattr(pipeline, "STAGE_FNS", stages)
    svc.submit_vod("323456789")
    d.run_forever(once=True)
    assert svc.get_job("twitch-323456789")["status"] == "CANCELADO"
    assert "signals" not in calls


def test_server_down_backoff(settings):
    c = ServerClient("http://127.0.0.1:9", WT, "pc", timeout=0.5)
    with pytest.raises(ServerUnavailable):
        c.claim()
    d = Daemon(settings, c, poll_s=0, max_backoff=0.01)
    waits = []
    def fake_wait(t):
        if t != 30:  # ignora a thread de heartbeat
            waits.append(t)
            if len(waits) >= 3:
                d._stop.set()
        return d._stop.is_set()

    d._stop.wait = fake_wait
    d.run_forever()
    assert waits[:3] == [5.0, 0.01, 0.01]  # backoff com teto


def test_cleanup_old_jobs(settings):
    d = Daemon(settings, ServerClient("http://x", WT), poll_s=0)
    st, _ = JobState.open_or_create(settings.jobs_dir, "423456789")
    st.stages["cut"] = {"status": "done", "finished_at": "2020-01-01T00:00:00+00:00"}
    st.status = "PRONTO"
    st.save()
    (settings.vods_dir / st.job_id).mkdir(parents=True)
    (settings.vods_dir / st.job_id / "analysis.mp4").write_bytes(b"x")
    assert d.cleanup() == [st.job_id]
    assert not (settings.vods_dir / st.job_id).exists()
    assert (st.job_dir / "state.json").exists()  # metadados ficam
