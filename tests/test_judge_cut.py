import json
import logging

import pytest

from worker.stages import judge as J
from worker.stages.cut import select_clips, slugify
from worker.state import JobState

log = logging.getLogger("test")


def _segs():
    # frases de 5 s: [0-4.5] [5-9.5] ...
    return [{"start": float(t), "end": t + 4.5, "text": f"frase {t}.",
             "words": [[float(t), t + 4.5, f" frase{t}.", .9]]} for t in range(0, 600, 5)]


def _cands():
    return {"title": "Live", "channel": "canal", "candidates": [
        {"id": "c01", "start": 100.0, "end": 140.0, "start_hms": "00:01:40", "end_hms": "00:02:20",
         "score": 2.0, "scores": {"audio": 1.0}, "chat": None},
        {"id": "c02", "start": 300.0, "end": 330.0, "start_hms": "00:05:00", "end_hms": "00:05:30",
         "score": 1.0, "scores": {"audio": .5}, "chat": {"messages": 5, "per_min": 10, "top_tokens": [["KEKW", 3]],
                                                       "samples": ["KEKW"]}},
    ]}


def _good():
    return {"clips": [
        {"id": "c01", "score": 8, "title": "Título A", "reason": "r", "start": 101.0, "end": 139.0,
         "hashtags": ["twitch", "#br"]},
        {"id": "c02", "score": 4, "title": "Título B", "reason": "r", "start": 300, "end": 329.5, "hashtags": []},
    ]}


def test_extract_json_variants():
    assert J.extract_json('{"clips": []}') == {"clips": []}
    assert J.extract_json('Claro!\n```json\n{"clips": [1]}\n```\nfim') == {"clips": [1]}
    with pytest.raises(ValueError):
        J.extract_json("sem json aqui")


def test_validate_snaps_to_sentences(settings):
    clips = J.validate_judgement(_good(), _cands(), _segs(), settings, 600)
    a = clips[0]
    assert a["id"] == "c01" and a["start"] == 100.0 and a["end"] == 139.5  # frases completas
    assert a["hashtags"] == ["#twitch", "#br"]
    assert [c["id"] for c in clips] == ["c01", "c02"]  # ordenado por nota


@pytest.mark.parametrize("mutate, msg", [
    (lambda d: d["clips"][0].update(id="c99"), "id desconhecido"),
    (lambda d: d["clips"][0].update(score=15), "score fora"),
    (lambda d: d["clips"][0].update(start=0, end=200), "longe da janela"),
    (lambda d: d["clips"][0].update(end=105), "duração"),
    (lambda d: d["clips"][0].update(title=""), "título vazio"),
    (lambda d: d.pop("clips"), '"clips"'),
])
def test_validate_rejects(settings, mutate, msg):
    d = _good()
    mutate(d)
    with pytest.raises(ValueError, match=msg):
        J.validate_judgement(d, _cands(), _segs(), settings, 600)


def _job(tmp_path, settings):
    st, _ = JobState.open_or_create(settings.jobs_dir, "123456789")
    st.meta["duration"] = 600
    (st.job_dir / "candidates.json").write_text(json.dumps(_cands()), encoding="utf-8")
    (st.job_dir / "transcript.json").write_text(json.dumps({"segments": _segs()}), encoding="utf-8")
    return st


def test_headless_retries_then_succeeds(tmp_path, settings, monkeypatch):
    st = _job(tmp_path, settings)
    answers = iter(["não sei", json.dumps({"clips": [{"id": "c01"}]}), json.dumps(_good())])
    prompts = []
    monkeypatch.setattr(J, "_call_claude", lambda p, s, cwd, lg: (prompts.append(p), next(answers))[1])
    info = J.run_judge(settings, st, log)
    assert info["source"] == "headless" and info["attempts"] == 3
    assert "foi rejeitada" in prompts[1]  # o erro volta no retry
    assert (st.job_dir / "judged.json").exists()


def test_headless_falls_back_to_manual(tmp_path, settings, monkeypatch):
    st = _job(tmp_path, settings)

    def boom(*a):
        raise FileNotFoundError("claude CLI não encontrado")

    monkeypatch.setattr(J, "_call_claude", boom)
    with pytest.raises(J.NeedsJudgement):
        J.run_judge(settings, st, log)
    assert (st.job_dir / "judge_prompt.md").exists()
    # usuário/Claude Code entrega o julgamento manual e retoma
    (st.job_dir / "judgement.json").write_text(json.dumps({**_good(), "source": "manual"}), encoding="utf-8")
    assert J.run_judge(settings, st, log)["source"] == "manual"


def test_prompt_contains_sentences_and_schema(settings):
    p = J.build_prompt(_cands(), _segs(), settings)
    assert "## c01" in p and "[100.0-104.5] frase100." in p and '"clips"' in p


def test_select_and_slug():
    clips = [{"score": 9, "start": 50}, {"score": 5, "start": 1}, {"score": 9, "start": 10}, {"score": 7, "start": 0}]
    sel = select_clips(clips, min_score=6, max_clips=2)
    assert [(c["score"], c["start"]) for c in sel] == [(9, 10), (9, 50)]
    assert slugify("Não acredito, ERREI o pulo!! ☕") == "nao-acredito-errei-o-pulo"
    assert slugify("☕☕") == "clipe"


def test_chat_log_and_handoff():
    from worker.stages.cut import chat_log, handoff_md

    msgs = [(99.0, "antes"), (100.5, "KEKW"), (120.0, "clipa"), (128.0, "atrasada"), (140.0, "depois")]
    log_ = chat_log(msgs, 100.0, 120.0, delay=8)
    assert [m["msg"] for m in log_] == ["KEKW", "clipa", "atrasada"]
    assert log_[0]["t"] == 0.5 and log_[0]["at"] == "00:01:40"
    md = handoff_md({"title": "L", "channel": "c", "vod_url": "u", "source_quality": "q", "clips": [
        {"title": "T", "score": 8, "start_hms": "a", "end_hms": "b", "duration": 20, "twitch_link": "x",
         "file": "f.mp4", "reason": "r", "hashtags": ["#a"], "transcript": "fala", "chat_log": log_}]})
    assert "+  0.5s` KEKW" in md and "Chat no momento (3 mensagens" in md


def test_clear_auto_judgement_keeps_manual(tmp_path):
    (tmp_path / "judgement.json").write_text(json.dumps({"clips": [], "source": "headless"}))
    (tmp_path / "judged.json").write_text("{}")
    assert J.clear_auto_judgement(tmp_path) and not (tmp_path / "judgement.json").exists()
    (tmp_path / "judgement.json").write_text(json.dumps({"clips": [], "source": "manual"}))
    assert not J.clear_auto_judgement(tmp_path) and (tmp_path / "judgement.json").exists()


def test_keep_segments_keeps_laughter_and_cuts_silence():
    import numpy as np
    from worker.render.engine import Word, keep_segments, remap

    words = [Word(0.0, 0.5, "a"), Word(0.6, 1.0, "b"), Word(3.0, 3.4, "c"), Word(6.0, 6.4, "d")]
    rms = np.full(160, -60.0)          # 8 s, 50 ms por amostra
    rms[0:20] = -15                    # fala
    rms[60:68] = -15
    rms[120:128] = -15
    rms[70:118] = -18                  # 3.5-5.9 s: risada alta entre "c" e "d" (não é silêncio)
    segs = keep_segments(words, 8.0, 0.4, 0.1, rms_db=rms)
    assert any(a <= 4.5 <= b for a, b in segs)          # risada mantida
    assert not any(a <= 2.0 <= b for a, b in segs)      # silêncio de 1-3 s cortado
    assert remap(3.0, segs) is not None


def test_apply_corrections_phrase_and_punctuation():
    from worker.render.clip import apply_corrections
    from worker.render.engine import Word

    ws = [Word(0, 0.3, " O"), Word(0.3, 0.6, " Chapéu"), Word(0.6, 1.0, " Sredo,"), Word(1.0, 1.3, " mano")]
    out = apply_corrections(ws, [(["chapéu", "sredo"], ["Chapéu", "Seletor"])])
    assert "".join(w.text for w in out) == " O Chapéu Seletor, mano"
    assert out[2].start == 0.6
