import logging
import wave

import numpy as np
import pytest

from worker.stages.transcribe import transcribe_chunks

log = logging.getLogger("test")


def _wav(path, seconds):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(np.zeros(16000 * seconds, dtype=np.int16).tobytes())


def _fake(calls):
    """Uma 'frase' a cada 7s, com tempos absolutos."""
    def fn(audio, offset):
        calls.append(offset)
        dur = len(audio) / 16000
        return [{"start": offset + t, "end": offset + t + 6, "text": f"s{offset + t:.0f}", "words": []}
                for t in np.arange(0, dur - 1, 7.0)]
    return fn


def test_chunks_cover_everything_without_duplicates(tmp_path):
    _wav(tmp_path / "a.wav", 100)
    calls = []
    segs = transcribe_chunks(tmp_path / "a.wav", tmp_path / "parts", 100, 30, _fake(calls), log)
    starts = [s["start"] for s in segs]
    assert starts == sorted(starts) and len(starts) == len(set(starts))
    assert segs[-1]["end"] >= 90
    assert len(calls) >= 4


def test_resume_after_crash(tmp_path):
    _wav(tmp_path / "a.wav", 100)
    calls = []
    fake = _fake(calls)

    def crashing(audio, offset):
        if len(calls) == 2:
            raise KeyboardInterrupt  # "PC desligou"
        return fake(audio, offset)

    with pytest.raises(KeyboardInterrupt):
        transcribe_chunks(tmp_path / "a.wav", tmp_path / "parts", 100, 30, crashing, log)
    done_before = len(list((tmp_path / "parts").glob("*.json")))
    assert done_before == 2
    calls2 = []
    segs = transcribe_chunks(tmp_path / "a.wav", tmp_path / "parts", 100, 30, _fake(calls2), log)
    assert calls2[0] > 0  # não recomeçou do zero
    starts = [s["start"] for s in segs]
    assert len(starts) == len(set(starts)) and segs[-1]["end"] >= 90
