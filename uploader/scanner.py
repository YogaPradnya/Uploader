import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

VALID_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VALID_TIME_SLOTS = ["PAGI", "SIANG", "SORE", "MALAM"]
DEFAULT_TIME_ORDER = ["MALAM", "MALAM", "SORE", "SIANG", "PAGI", "SIANG", "SORE", "PAGI"]


def normalize_pose_name(filename: str) -> str:
    stem = os.path.splitext(filename)[0].lower()
    stem = stem.replace("-photoroom", "").replace("_photoroom", "").strip()
    stem = stem.replace("-removebg-preview", "").strip()
    if "idle" in stem:
        return "idle"
    if "sad" in stem or stem == "aad":
        return "sad"
    if "shy" in stem or "sht" in stem:
        return "shy"
    if "smiel" in stem or "smile" in stem or "smipe" in stem:
        return "smile"
    if "surprise" in stem or "suprise" in stem:
        return "surprised"
    return stem or "pose"


def dedupe_bg_names(names: List[str]) -> List[str]:
    """Buat nama background/Map unik per karakter (case-insensitive).

    Kemunculan pertama dipertahankan apa adanya, berikutnya dapat suffix
    `_2`, `_3`, ... (mirip auto-rename pose saat scan). Dipakai di scan,
    generate (suggest), dan validasi upload agar nama Map tidak boleh sama.
    """
    used: set = set()
    out: List[str] = []
    for raw in names:
        base = (raw or "").strip() or "Lokasi"
        key = base.lower()
        if key not in used:
            used.add(key)
            out.append(base)
            continue
        i = 2
        while True:
            sfx = f"_{i}"
            cand = base[: max(1, 60 - len(sfx))] + sfx
            if cand.lower() not in used:
                break
            i += 1
        used.add(cand.lower())
        out.append(cand)
    return out


def list_dirs(path: str) -> Dict[str, Any]:
    """List sub-direktori untuk folder picker. Return parent + entries."""
    raw = (path or "").strip() or str(Path.home())
    # normalisasi double-slash, trailing slash, dan ~
    raw = re.sub(r"/{2,}", "/", raw)
    p = Path(raw).expanduser()
    if not p.is_absolute():
        # izinkan relative terhadap home
        p = Path.home() / p
    if p.is_file():
        # kalau user mengetik path file, tampilkan parent-nya
        p = p.parent
    if not p.exists():
        return {"path": raw, "parent": None, "dirs": [], "error": "Path tidak ada"}
    if not p.is_dir():
        return {"path": raw, "parent": str(p.parent), "dirs": [], "error": "Bukan folder"}
    try:
        resolved = p.resolve()
        dirs = sorted([d.name for d in resolved.iterdir() if d.is_dir() and not d.name.startswith(".")])
    except PermissionError:
        return {"path": str(p), "parent": str(p.parent), "dirs": [], "error": "Tidak ada izin baca"}
    return {"path": str(resolved), "parent": str(resolved.parent), "dirs": dirs, "error": None}


def scan_character_folder(folder_path: str) -> Dict[str, Any]:
    """Scan 1 folder karakter: avatar di root, pose di p/, background di b/."""
    p = Path(folder_path).expanduser()
    if not p.is_dir():
        raise ValueError(f"Folder tidak ditemukan: {folder_path}")

    files = [f for f in p.iterdir() if f.is_file()]
    avatar: Optional[str] = None
    for f in sorted(files, key=lambda x: x.name):
        if f.suffix.lower() in VALID_EXTS:
            avatar = str(f)
            break

    poses: List[Dict[str, str]] = []
    p_dir = p / "p"
    if p_dir.is_dir():
        seen: Dict[str, int] = {}
        for pf in sorted(p_dir.iterdir(), key=lambda x: x.name):
            if pf.is_file() and pf.suffix.lower() in VALID_EXTS:
                base = normalize_pose_name(pf.name)
                key = base.lower()
                # samakan dengan validasi server: nama pose harus unik per karakter.
                # file berbeda bisa ternormalisasi sama (mis. smile.png + smile-photoremove.png).
                if key in seen:
                    seen[key] += 1
                    base = f"{base}_{seen[key]}"
                else:
                    seen[key] = 1
                poses.append({
                    "file": str(pf),
                    "filename": pf.name,
                    "name": base,
                })

    backgrounds: List[Dict[str, str]] = []
    b_dir = p / "b"
    if b_dir.is_dir():
        found = [
            bf for bf in sorted(b_dir.iterdir(), key=lambda x: x.name)
            if bf.is_file() and bf.suffix.lower() in VALID_EXTS
        ]
        # Nama default dari stem file + auto-rename _2 bila sama (per karakter).
        names = dedupe_bg_names([
            bf.stem.replace("_", " ").replace("-", " ").strip().title()[:60] or "Lokasi"
            for bf in found
        ])
        for bf, nm in zip(found, names):
            backgrounds.append({"file": str(bf), "filename": bf.name, "name": nm})

    # tebak group dari parent (m/y) kalau ada
    group = ""
    try:
        group = p.parent.name if p.parent.name in ("m", "y") else ""
    except Exception:
        pass

    return {
        "folder_path": str(p),
        "folder_name": p.name,
        "group": group,
        "avatar": avatar,
        "poses": poses,
        "backgrounds": backgrounds,
    }


def apply_quick_order(count: int, order_text: str) -> List[str]:
    """Parse 'MALAM,SORE,SIANG' -> list sepanjang count (diulang / dipotong)."""
    parts = [t.strip().upper() for t in re.split(r"[,;\s]+", order_text or "") if t.strip()]
    parts = [t for t in parts if t in VALID_TIME_SLOTS]
    if not parts:
        parts = DEFAULT_TIME_ORDER
    out = []
    for i in range(count):
        out.append(parts[i % len(parts)])
    return out
