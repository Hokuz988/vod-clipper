import pytest

from worker.state import STAGES, JobState, parse_source


def test_parse_twitch_urls_same_job():
    a = parse_source("https://www.twitch.tv/videos/2345678901")
    b = parse_source("twitch.tv/videos/2345678901?t=1h2m")
    c = parse_source("https://www.twitch.tv/canal/video/2345678901")
    d = parse_source("2345678901")
    assert a == b == c == d == ("twitch-2345678901", "twitch", "2345678901")


def test_parse_local_and_invalid(tmp_path):
    f = tmp_path / "x.mp4"
    f.write_bytes(b"0")
    job_id, kind, vod = parse_source(str(f))
    assert job_id.startswith("local-") and kind == "local" and vod is None
    with pytest.raises(ValueError):
        parse_source("https://example.com/nada")


def test_idempotent_and_resume(tmp_path):
    jobs = tmp_path / "jobs"
    st, created = JobState.open_or_create(jobs, "https://www.twitch.tv/videos/111111111")
    assert created
    st.mark_running("ingest")
    st.mark_done("ingest", duration=10)
    st2, created2 = JobState.open_or_create(jobs, "twitch.tv/videos/111111111")
    assert not created2
    assert st2.is_done("ingest") and st2.next_stage() == "chat"
    st2.reset_from("ingest")
    assert JobState.load(st2.job_dir).next_stage() == "ingest"


def test_all_done_status(tmp_path):
    st, _ = JobState.open_or_create(tmp_path, "222222222")
    for s in STAGES:
        st.mark_done(s)
    assert st.status == "PRONTO"
