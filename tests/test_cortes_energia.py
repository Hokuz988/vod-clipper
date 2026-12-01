"""Cortes pela energia real da voz e punch-in no corte (DNA v3)."""
import numpy as np

from worker.render.engine import Word, keep_segments_energy, zooms_on_cuts


def _rms(spans, total=10.0, hop=0.05):
    r = np.full(int(total / hop), -55.0)
    for a, b in spans:
        r[int(a / hop):int(b / hop)] = -18.0
    return r


def test_whisper_late_after_pause_does_not_eat_speech():
    # voz real: 1.0-2.0 e 5.0-6.0; o Whisper marca a 2a fala 0,7 s atrasada (5.7-6.4)
    rms = _rms([(1.0, 2.0), (5.0, 6.0)])
    words = [Word(1.0, 2.0, "primeira"), Word(5.7, 6.4, "segunda")]
    segs = keep_segments_energy(words, 10.0, 0.45, rms)
    assert len(segs) == 2
    assert segs[1][0] <= 5.0          # começa antes da voz real, não no tempo atrasado do Whisper
    assert segs[1][1] >= 6.0          # termina depois do fim real da voz
    assert segs[0][1] >= 2.0 and segs[0][1] < 2.3


def test_short_pause_is_kept_and_laugh_after_last_word_stays():
    rms = _rms([(1.0, 2.0), (2.3, 3.0), (3.0, 3.8)])   # 0,3 s de pausa + risada até 3.8
    words = [Word(1.0, 1.9, "a"), Word(2.3, 3.0, "b")]
    segs = keep_segments_energy(words, 10.0, 0.45, rms)
    assert len(segs) == 1                       # pausa de 0,3 s não é cortada
    assert segs[0][1] >= 3.8                    # a risada depois da última palavra fica


def test_hold_end_extends_the_end():
    rms = _rms([(1.0, 2.0)])
    words = [Word(1.0, 2.0, "fim")]
    a = keep_segments_energy(words, 10.0, 0.45, rms)
    b = keep_segments_energy(words, 10.0, 0.45, rms, hold_end=0.6)
    assert abs((b[-1][1] - a[-1][1]) - 0.6) < 0.06


def test_zoom_changes_exactly_at_each_cut():
    z = zooms_on_cuts([], [2.0, 4.0], [1.0, 1.2, 1.4], 6.0)

    def s_at(t):
        return next((s for a, b, s in z if a <= t < b), 1.0)
    assert s_at(1.9) != s_at(2.1)
    assert s_at(3.9) != s_at(4.1)
