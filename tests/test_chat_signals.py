from worker.stages.chat import parse_chat
from worker.stages.signals import chat_series, classify_message

HYPE = frozenset({"KEKW", "LUL", "POG", "W"})


def test_parse_chat_body_and_fragments():
    raw = {"comments": [
        {"content_offset_seconds": 5.5, "message": {"body": "KEKW"}},
        {"content_offset_seconds": 1.0, "message": {"fragments": [{"text": "oi "}, {"text": "chat"}]}},
        {"content_offset_seconds": None, "message": {"body": "ignorada"}},
        {"content_offset_seconds": 3.0, "message": {"body": ""}},
    ]}
    assert parse_chat(raw) == [(1.0, "oi chat"), (5.5, "KEKW")]


def test_classify_message():
    assert classify_message("KEKW KEKW", HYPE) == (True, False)
    assert classify_message("kkkkkkk", HYPE) == (True, False)
    assert classify_message("kekw!", HYPE) == (True, False)
    assert classify_message("CLIPA ISSO", HYPE) == (False, True)
    assert classify_message("alguém clip it", HYPE) == (False, True)
    assert classify_message("bom dia", HYPE) == (False, False)
    assert classify_message("eclipse", HYPE) == (False, False)


def test_chat_series():
    msgs = [(0.2, "oi"), (0.9, "KEKW"), (2.0, "clip"), (99.0, "fora")]
    m, h, c = chat_series(msgs, 3, HYPE)
    assert m.tolist() == [2, 0, 1] and h.tolist() == [1, 0, 0] and c.tolist() == [0, 0, 1]
