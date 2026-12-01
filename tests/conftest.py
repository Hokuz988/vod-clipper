import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def _clear_cancel():
    from worker.control import CANCEL
    CANCEL.clear()
    yield
    CANCEL.clear()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Settings isoladas, apontando para uma pasta temporária (não usa o .env real)."""
    for k in list(os.environ):
        if k.startswith(("W_", "CLIP_", "CANDIDATE", "CHAT_", "WHISPER_", "JUDGE_", "LAB_")) or k in ("DATA_DIR", "MODELS_DIR"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CANDIDATES_TOP_N", "5")
    monkeypatch.setenv("MIN_FREE_GB", "0")
    monkeypatch.setenv("JUDGE_ENGINE", "simples")
    monkeypatch.setenv("JUDGE_MIN_SCORE", "6")
    monkeypatch.setenv("CANDIDATE_MIN_GAP_S", "60")
    from worker.config import load_settings

    return load_settings(env_file=tmp_path / "nao-existe.env")
