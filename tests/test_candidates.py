import numpy as np

from worker.stages.candidates import build_candidates, iou, pick_peaks, robust_z, snap_window


def test_robust_z_flat_and_peak():
    assert robust_z(np.zeros(100)).max() == 0
    x = np.ones(100)
    x[50] = 50
    z = robust_z(x)
    assert z.argmax() == 50 and z.min() == 0


def test_pick_peaks_min_gap():
    sc = np.zeros(1000)
    sc[100], sc[120], sc[500], sc[900] = 5, 4, 3, 2
    assert pick_peaks(sc, 10, min_gap=60) == [100, 500, 900]


def test_snap_window_to_sentences():
    segs = [{"start": s, "end": s + 9.5, "text": f"f{s}", "words": []} for s in range(0, 300, 10)]
    st, en = snap_window(103, 138, segs, cmin=20, cmax=75, duration=300)
    assert st == 100 and en == 139.5  # começa e termina em frases inteiras
    st, en = snap_window(100, 300, segs, cmin=20, cmax=60, duration=300)
    assert en - st <= 60


def test_sentences_from_words():
    from worker.stages.candidates import sentences

    # Whisper juntou duas frases num segmento e partiu uma frase entre segmentos
    segs = [
        {"start": 0, "end": 4, "text": "", "words": [[0, 1, " Olha", .9], [1, 2, " isso.", .9], [2, 3, " Eu", .9],
                                                     [3, 4, " morri", .9]]},
        {"start": 4, "end": 6, "text": "", "words": [[4, 5, " de", .9], [5, 6, " novo!", .9]]},
        {"start": 9, "end": 10, "text": "", "words": [[9, 10, " Ok", .9]]},
    ]
    out = sentences(segs)
    assert [x["text"] for x in out] == ["Olha isso.", "Eu morri de novo!", "Ok"]
    assert (out[1]["start"], out[1]["end"]) == (2, 6)


def test_iou():
    assert iou((0, 10), (0, 10)) == 1
    assert iou((0, 10), (20, 30)) == 0


def _synthetic(n=1800, events=(300, 900, 1500)):
    rng = np.random.default_rng(0)
    msgs = rng.poisson(1.0, n)
    hype = np.zeros(n, int)
    clip = np.zeros(n, int)
    audio = -30 + rng.normal(0, 1, n)
    for e in events:
        audio[e:e + 6] = -8
        msgs[e + 8:e + 20] += 15
        hype[e + 8:e + 20] += 10
        clip[e + 12] = 3
    sig = {"n": n, "has_chat": True, "chat_msgs": msgs.tolist(), "chat_hype": hype.tolist(),
           "chat_clip": clip.tolist(), "audio_db": audio.tolist(), "scene_cuts": []}
    segs = [{"start": float(s), "end": s + 7.5, "text": f"frase {s}",
             "words": [[float(s), s + 7.5, f" frase{s}", 0.9]]} for s in range(0, n, 8)]
    messages = [(float(e + 10), "KEKW") for e in events for _ in range(5)]
    return sig, segs, messages


def test_build_candidates_finds_events(settings):
    sig, segs, messages = _synthetic()
    cands = build_candidates(sig, segs, messages, settings, duration=1800)
    peaks = [c["peak"] for c in cands[:3]]
    for e in (300, 900, 1500):
        assert any(abs(p - e) < 25 for p in peaks), (e, peaks)
    for c in cands:
        assert settings.clip_min_s <= c["duration"] <= settings.clip_max_s
        assert c["transcript"]
    for i, a in enumerate(cands):  # sem sobreposição relevante
        for b in cands[i + 1:]:
            assert iou((a["start"], a["end"]), (b["start"], b["end"])) <= 0.3
    assert [c["id"] for c in cands] == [f"c{i:02d}" for i in range(1, len(cands) + 1)]
    assert cands[0]["chat"]["messages"] > 0


def test_build_candidates_without_chat(settings):
    sig, segs, _ = _synthetic()
    sig["has_chat"] = False
    cands = build_candidates(sig, segs, [], settings, duration=1800)
    assert cands and cands[0]["chat"] is None
