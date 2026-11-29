import json

from uploader import scanner


def test_list_dirs_missing(tmp_path=None):
    # path tidak ada -> error field, bukan exception
    d = scanner.list_dirs("/definitely/not/exist/xyz123")
    assert d["error"]


def test_scan_character_folder(tmp_path):
    avatar = tmp_path / "ava.png"
    avatar.write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "idle.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "bg1.jpg").write_bytes(b"fake")
    out = scanner.scan_character_folder(str(tmp_path))
    assert out["avatar"] == str(avatar)
    assert len(out["poses"]) == 1
    assert out["poses"][0]["name"] == "idle"
    assert len(out["backgrounds"]) == 1


def test_dedupe_bg_names():
    from uploader.scanner import dedupe_bg_names
    assert dedupe_bg_names(["Kelas", "kelas", "Kelas"]) == ["Kelas", "kelas_2", "Kelas_3"]
    # bentrok dengan nama yang memang sudah bersuffix
    assert dedupe_bg_names(["Kelas", "Kelas_2", "kelas"]) == ["Kelas", "Kelas_2", "kelas_3"]
    assert dedupe_bg_names(["", "  "]) == ["Lokasi", "Lokasi_2"]
    assert dedupe_bg_names([]) == []


def test_scan_background_names_unique(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "kelas_pagi.jpg").write_bytes(b"a")
    (tmp_path / "b" / "kelas-pagi.png").write_bytes(b"b")
    out = scanner.scan_character_folder(str(tmp_path))
    names = [b["name"] for b in out["backgrounds"]]
    assert len(names) == 2
    assert len({n.lower() for n in names}) == 2
