from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from server.config import load_server_settings
from server.db import iso, now
from server.twitch import monitor_once

CT = "c" * 32
WT = "w" * 32


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SERVER_DB", str(tmp_path / "t.sqlite"))
    monkeypatch.setenv("CLIENT_TOKEN", CT)
    monkeypatch.setenv("WORKER_TOKEN", WT)
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "")
    monkeypatch.setenv("TWITCH_CLIENT_ID", "")
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "")
    monkeypatch.setenv("AUTH_MAX_FAILURES", "5")
    monkeypatch.setenv("MAX_BODY_BYTES", "20000")
    monkeypatch.setenv("MAX_JOBS_PER_DAY", "2")
    monkeypatch.setenv("MONITOR_BACKFILL_DAYS", "30")
    return load_server_settings(env_file=tmp_path / "x.env")


@pytest.fixture
def app(env):
    from server.api import create_app
    a = create_app(env, background=False)
    with TestClient(a) as c:
        yield c


def C(extra=None):
    return {"Authorization": f"Bearer {CT}", **(extra or {})}


W = {"Authorization": f"Bearer {WT}"}


def svc(app):
    return app.app.app.state.svc  # BodyLimit -> FastAPI


def test_auth_required_and_roles(app):
    assert app.get("/health").status_code == 200
    assert app.get("/api/jobs").status_code == 401
    assert app.get("/api/jobs", headers=W).status_code == 401          # token do worker não serve p/ cliente
    assert app.post("/api/worker/claim", json={}, headers=C()).status_code == 401
    assert app.get("/api/jobs", headers=C()).status_code == 200


def test_lockout_after_failures(app):
    bad = {"Authorization": "Bearer errado"}
    codes = [app.get("/api/jobs", headers=bad).status_code for _ in range(6)]
    assert codes[-1] == 429
    assert app.get("/api/jobs", headers=C()).status_code == 429  # IP bloqueado mesmo com token certo


def test_body_limit(app):
    r = app.post("/api/jobs", content=b"x" * 30000, headers=C({"content-type": "application/json"}))
    assert r.status_code == 413


def test_submit_idempotent_and_invalid(app):
    r1 = app.post("/api/jobs", json={"url": "https://www.twitch.tv/videos/111111111"}, headers=C()).json()
    r2 = app.post("/api/jobs", json={"url": "twitch.tv/videos/111111111?t=5m"}, headers=C()).json()
    assert r1["created"] and not r2["created"] and r1["job"]["job_id"] == r2["job"]["job_id"] == "twitch-111111111"
    assert app.post("/api/jobs", json={"url": "https://youtube.com/x"}, headers=C()).status_code == 422
    assert "worker offline" in r1["job"]["note"]


def test_worker_flow_claim_progress_judgement(app):
    s = svc(app)
    s.submit_vod("222222222", vod_created_at=iso(now() - timedelta(days=1)))
    s.submit_vod("111111111", vod_created_at=iso(now() - timedelta(days=2)))  # mais antigo primeiro
    app.post("/api/worker/heartbeat", json={"worker_id": "pc", "info": {}}, headers=W)
    j = app.post("/api/worker/claim", json={"worker_id": "pc"}, headers=W).json()["job"]
    assert j["job_id"] == "twitch-111111111"
    app.post(f"/api/worker/jobs/{j['job_id']}/candidates", json={"candidates": [{"id": "c01"}]}, headers=W)
    r = app.post(f"/api/worker/jobs/{j['job_id']}/progress",
                 json={"worker_id": "pc", "status": "AGUARDANDO_JULGAMENTO", "stage": "judge",
                       "logs": ["aguardando"], "meta": {"title": "Live X"}}, headers=W)
    assert r.json() == {"cancel": False}
    assert any("Precisa de julgamento" in m for m in s.notifier.sent)
    assert app.get(f"/api/jobs/{j['job_id']}/candidates", headers=C()).json()["candidates"][0]["id"] == "c01"
    bad = app.post(f"/api/jobs/{j['job_id']}/judgement", json={"clips": [{"id": "c01"}]}, headers=C())
    assert bad.status_code == 422
    ok = app.post(f"/api/jobs/{j['job_id']}/judgement",
                  json={"clips": [{"id": "c01", "score": 8, "start": 1, "end": 30, "title": "t"}]}, headers=C())
    assert ok.json()["status"] == "PENDENTE"
    again = app.post("/api/worker/claim", json={"worker_id": "pc"}, headers=W).json()["job"]
    assert again["job_id"] == j["job_id"] and again["judgement"]["clips"][0]["score"] == 8
    app.post(f"/api/worker/jobs/{j['job_id']}/clips",
             json={"clips": [{"id": "c01", "score": 8, "title": "t", "start_hms": "00:00:01"}]}, headers=W)
    app.post(f"/api/worker/jobs/{j['job_id']}/progress", json={"worker_id": "pc", "status": "PRONTO"}, headers=W)
    assert any("Clipes prontos" in m for m in s.notifier.sent)
    assert app.get(f"/api/jobs/{j['job_id']}/clips", headers=C()).json()["clips"][0]["clips"][0]["id"] == "c01"


def test_cancel_and_temp_error_backoff(app):
    s = svc(app)
    s.submit_vod("333333333")
    j = s.claim_job("pc")
    assert app.post(f"/api/jobs/{j['job_id']}/cancel", headers=C()).json()["status"] == "EXECUTANDO"
    assert s.heartbeat("pc", {"job_id": j["job_id"]}) == {"cancel": True}
    s.report_progress(j["job_id"], "pc", {"status": "CANCELADO"})
    assert s.claim_job("pc") is None
    s.submit_vod("444444444")
    j = s.claim_job("pc")
    s.report_progress(j["job_id"], "pc", {"status": "ERRO_TEMPORARIO", "error": "server caiu"})
    assert s.claim_job("pc") is None  # espera o retry_after


def test_expired_lease_is_reclaimed(app):
    s = svc(app)
    s.submit_vod("555555555")
    j = s.claim_job("pc")
    s.db.execute("UPDATE jobs SET lease_until=? WHERE job_id=?", (iso(now() - timedelta(seconds=5)), j["job_id"]))
    assert s.claim_job("pc")["job_id"] == j["job_id"]  # PC desligou no meio: o job volta


def test_channels_api(app):
    r = app.post("/api/channels", json={"login": "Sr_Kasai", "top_n": 99}, headers=C()).json()
    assert r["login"] == "sr_kasai" and r["top_n"] == 40
    assert app.post("/api/channels", json={"login": "x!"}, headers=C()).status_code == 422
    assert app.post("/api/channels/sr_kasai/pause", json={"paused": True}, headers=C()).json()["active"] == 0
    assert app.delete("/api/channels/sr_kasai", headers=C()).json() == {"removed": True}


class FakeTwitch:
    def __init__(self, videos, live=()):
        self.videos, self.live = videos, set(live)

    def user(self, login):
        return {"id": "99", "display_name": login, "broadcaster_type": "affiliate"}

    def archives(self, uid, first=10):
        return self.videos

    def live_stream_ids(self, ids):
        return self.live


def _v(vid, days_ago, dur="2h0m0s", stream="s" + "0", typ="archive"):
    return {"id": vid, "url": f"https://www.twitch.tv/videos/{vid}", "title": f"v{vid}", "type": typ,
            "duration": dur, "stream_id": stream + vid, "created_at": iso(now() - timedelta(days=days_ago))}


def test_monitor_filters_and_dedup(app):
    s = svc(app)
    s.add_channel("sr_kasai")
    vids = [_v("900000001", 1), _v("900000002", 2), _v("900000003", 0.1, dur="5m0s"),
            _v("900000004", 10), _v("900000005", 0.5, typ="highlight"), _v("900000006", 0.01)]
    tw = FakeTwitch(vids, live={"s0900000006"})
    created = monitor_once(s, tw)
    # curto, expirado (>7d), highlight e live ainda no ar são ignorados; mais antigo primeiro
    assert created == ["twitch-900000002", "twitch-900000001"]
    assert monitor_once(s, tw) == []  # dedup por ID
    j = s.get_job("twitch-900000001")
    assert j["origin"] == "monitor" and j["channel_login"] == "sr_kasai" and j["expires_at"]


def test_monitor_daily_limit(app):
    s = svc(app)
    s.add_channel("sr_kasai")
    tw = FakeTwitch([_v(f"80000000{i}", 1 + i * 0.1) for i in range(4)])
    assert len(monitor_once(s, tw)) == 2  # MAX_JOBS_PER_DAY=2


def test_expiring_warning_once(app):
    s = svc(app)
    s.submit_vod("666666666", expires_at=iso(now() + timedelta(days=1)))
    assert s.check_expiring() == 1
    assert s.check_expiring() == 0


def test_mcp_requires_token_and_lists_tools(app):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    hdr = {"accept": "application/json, text/event-stream", "content-type": "application/json",
           "mcp-protocol-version": "2025-06-18", "host": "localhost:8000"}
    assert app.post("/mcp/", json=body, headers=hdr).status_code == 401
    r = app.post("/mcp/", json=body, headers={**hdr, **C()})
    assert r.status_code == 200, r.text
    evil = app.post("/mcp/", json=body, headers={**hdr, **C(), "host": "evil.example"})
    assert evil.status_code == 421  # proteção contra DNS rebinding
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert {"submit_vod", "get_job_status", "list_candidates", "submit_judgement", "list_clips", "render_clip",
            "resume_job", "cancel_job", "add_channel", "remove_channel", "list_channels", "pause_channel"} <= names


def test_monitor_backfill_limit(app):
    s = svc(app)
    s.s = s.s.__class__(**{**s.s.__dict__, "backfill_days": 2})
    s.add_channel("sr_kasai")
    tw = FakeTwitch([_v("700000001", 1), _v("700000002", 5)])
    assert monitor_once(s, tw) == ["twitch-700000001"]  # o de 5 dias atrás fica de fora
