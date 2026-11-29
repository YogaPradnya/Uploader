from uploader import scanner
from uploader.schemas import BackgroundIn
from uploader.suggest import (
    _extract_json,
    normalize_event_json,
)


def test_normalize_pose_name():
    assert scanner.normalize_pose_name("idle.png") == "idle"
    assert scanner.normalize_pose_name("SMILE-photoroom.png") == "smile"
    assert scanner.normalize_pose_name("sad-xyz.jpg") == "sad"


def test_apply_quick_order_cycle():
    out = scanner.apply_quick_order(5, "PAGI,SIANG")
    assert out == ["PAGI", "SIANG", "PAGI", "SIANG", "PAGI"]
    out2 = scanner.apply_quick_order(3, "ngaco")
    assert out2 == scanner.DEFAULT_TIME_ORDER[:3]


def test_normalize_event_json_ok():
    ev = {f"lv_{i}": [f"aksi {j}" for j in range(5)] for i in range(6)}
    import json
    s = normalize_event_json(json.dumps(ev), "bg1")
    assert '"lv_0"' in s


def test_normalize_event_json_invalid():
    import pytest
    with pytest.raises(ValueError):
        normalize_event_json('{"lv_0": ["a"]}', "bg1")


def test_extract_json_variants():
    assert _extract_json('{"a": 1}') == {"a": 1}
    assert _extract_json('halo ```json\n{"a": 2}\n``` ok') == {"a": 2}
    assert _extract_json('prefix {"a": 3,} suffix') == {"a": 3}


def test_background_event_validation():
    import json
    ev = {f"lv_{i}": [f"e{j}" for j in range(5)] for i in range(6)}
    b = BackgroundIn(file="/tmp/x.jpg", name="Taman", event_json=json.dumps(ev))
    assert "lv_0" in b.event_json


def test_normalize_event_json_fragment_missing_braces():
    # Pola rusak nyata dari LLM: {"lv_0": [...]}, "lv_1": [...], ... (kurung luar hilang)
    import json
    ev = {f"lv_{i}": [f"aksi {i}-{j}" for j in range(5)] for i in range(6)}
    inner = ", ".join(f'"{k}": {json.dumps(v, ensure_ascii=False)}' for k, v in ev.items())
    frag = '{"lv_0": %s}, %s}' % (json.dumps(ev["lv_0"], ensure_ascii=False),
                                  ", ".join(f'"{k}": {json.dumps(v, ensure_ascii=False)}'
                                            for k, v in list(ev.items())[1:]))
    assert inner  # sanity
    s = normalize_event_json(frag, "bg-rusak")
    parsed = json.loads(s)
    assert set(parsed) == {f"lv_{i}" for i in range(6)}
    assert all(len(v) == 5 for v in parsed.values())


def test_normalize_event_json_trailing_text():
    import json
    ev = {f"lv_{i}": [f"e{i}-{j}" for j in range(5)] for i in range(6)}
    s = normalize_event_json(json.dumps(ev) + " semoga membantu!", "bg-ekor")
    assert '"lv_5"' in s


def test_normalize_event_json_still_invalid():
    import pytest
    with pytest.raises(ValueError):
        normalize_event_json("{bukan json sama sekali}", "bg-x")
    with pytest.raises(ValueError):
        normalize_event_json('{"lv_0": ["cuma satu"]}', "bg-pendek")


def test_suggest_retries_single_bad_event(monkeypatch, tmp_path):
    import json
    import uploader.suggest as sg
    monkeypatch.setenv("RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(sg, "call_text_character", lambda *a, **k: {
        "personality": "tenang, serius, disiplin, ramah, berani, setia, sabar, tekun",
        "speaking_style": "Berbicara tenang dan jelas. Kadang singkat saat serius.",
        "world_context": "Dunia akademi sihir yang modern. Nuansa petualangan dan persahabatan.",
    })
    good_ev = {f"lv_{i}": [f"aksi {i}-{j}" for j in range(5)] for i in range(6)}
    bad2 = {"file": "F2", "name": "Ruang Makan", "description": "x" * 30,
            "event_json": "{rusak total"}
    good1 = {"file": "F1", "name": "Ruang Belajar", "description": "y" * 30,
             "event_json": json.dumps(good_ev)}
    good2 = {"file": "F2", "name": "Ruang Makan", "description": "z" * 30,
             "event_json": json.dumps(good_ev)}
    calls = {"n": 0}

    def fake_vision(items, anime="", timeout=180):
        calls["n"] += 1
        if len(items) == 1:
            return [good2]  # retry single-image: hasil bagus
        return [good1, bad2]  # batch: item kedua rusak

    monkeypatch.setattr(sg, "call_vision_backgrounds", fake_vision)
    out = sg.suggest_character("Riselia", "Riselia Ray Crystalia", "Seiken Gakuin",
                               "riselia_folder", "m",
                               [{"file": "F1", "filename": "f1.png", "time_slot": "MALAM"},
                                {"file": "F2", "filename": "f2.png", "time_slot": "SIANG"}])
    assert [b["name"] for b in out["backgrounds"]] == ["Ruang Belajar", "Ruang Makan"]
    assert calls["n"] == 2  # 1 batch + 1 retry single-image


def test_suggest_retry_still_fails_clearly(monkeypatch, tmp_path):
    import pytest
    import uploader.suggest as sg
    monkeypatch.setenv("RUNS_DIR", str(tmp_path))
    monkeypatch.setattr(sg, "call_text_character", lambda *a, **k: {
        "personality": "tenang, serius, disiplin, ramah, berani, setia, sabar, tekun",
        "speaking_style": "Berbicara tenang dan jelas. Kadang singkat saat serius.",
        "world_context": "Dunia akademi sihir yang modern. Nuansa petualangan dan persahabatan.",
    })
    bad = {"file": "F", "name": "Ruang Belajar", "description": "x" * 30,
           "event_json": "{rusak total"}
    monkeypatch.setattr(sg, "call_vision_backgrounds",
                        lambda items, anime="", timeout=180: [bad])
    with pytest.raises(sg.SuggestError) as ei:
        sg.suggest_character("Riselia", "Riselia Ray Crystalia", "Seiken Gakuin",
                             "riselia_folder", "m",
                             [{"file": "F", "filename": "f.png", "time_slot": "MALAM"}])
    assert ei.value.code == "bad_event"
