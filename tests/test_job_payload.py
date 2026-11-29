import pytest
from fastapi import HTTPException

from app import _job_payload_dict, api_job_requeue


def test_job_payload_dict_keeps_map_data():
    p = _job_payload_dict(
        {"name": "n", "npc_code": "npc"},
        [{"file": "/a.png", "name": "idle"}],
        [{"file": "/b.png", "name": "Ruang Belajar", "time_slot": "MALAM",
          "description": "d" * 30, "event_json": '{"lv_0": []}'}],
        2, False, "firefox", True)
    assert p["version"] == 1
    assert p["account"] == 2
    bg = p["backgrounds"][0]
    assert (bg["name"], bg["time_slot"]) == ("Ruang Belajar", "MALAM")
    assert "lv_0" in bg["event_json"]


def test_requeue_missing_job():
    with pytest.raises(HTTPException) as ei:
        api_job_requeue("tidak-ada-123")
    assert ei.value.status_code == 404


def test_requeue_no_payload(monkeypatch):
    import app as appmod

    class _J:
        data = {"status": "failed", "account": 1, "run_dir": "/tmp/pasti-tidak-ada-xyz"}

    monkeypatch.setattr(appmod.JOB_STORE, "get", lambda jid: _J())
    with pytest.raises(HTTPException) as ei:
        api_job_requeue("x")
    assert ei.value.status_code == 404
    assert "Payload" in ei.value.detail


def test_ensure_character_name():
    from app import _ensure_character_name
    from uploader.schemas import CharacterIn
    c = CharacterIn(full_name="Asuka Nishino", npc_code="x")
    assert _ensure_character_name(c) == "asuka_nishino"
    assert c.name == "asuka_nishino"
    c2 = CharacterIn(name="sudah_ada", full_name="X Y")
    assert _ensure_character_name(c2) == "sudah_ada"
