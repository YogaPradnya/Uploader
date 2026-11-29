"""Auto-generate data karakter + background — FULL 9Router, tanpa offline.

Alur manual-dulu: name / full_name / anime diisi user di UI dan TIDAK PERNAH
dioverwrite. LLM hanya membuatkan: npc_code, personality, speaking_style,
world_context, dan per background: nama lokasi, deskripsi, event_json.

9Router wajib aktif (NINEROUTER_BASE_URL + NINEROUTER_API_KEY di .env).
Gagal di bagian mana pun -> error eksplisit, TIDAK ada fallback template.

Format event_json: {"lv_0": [...], ..., "lv_5": [...]},
tiap level TEPAT 5 event (total 30).
"""
import base64
import io
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from uploader.scanner import dedupe_bg_names

TIME_ID = {"PAGI": "pagi", "SIANG": "siang", "SORE": "sore", "MALAM": "malam"}
VALID_SLOTS = ("PAGI", "SIANG", "SORE", "MALAM")

TIME_WORDS = re.compile(r"\b(pagi|siang|sore|malam)\b", re.I)
BG_BATCH = 4
MAX_SIDE = 768
MAX_IMG_BYTES = 5 * 1024 * 1024


def _clean_token(folder_name: str) -> str:
    name = (folder_name or "karakter").strip().replace("_", " ").replace("-", " ")
    name = re.sub(r"\s+", " ", name).strip()
    return name or "Karakter"


def _npc_code(title: str) -> str:
    code = re.sub(r"[^A-Z0-9]", "", (title or "").upper())[:12]
    return code or "NPC"


# ---------- validasi ketat (gagal = raise, tanpa fallback) ----------

def _valid_bg_name(name: Any, fname: str) -> str:
    """Nama lokasi wajib ada & tanpa kata waktu. Gagal -> raise."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"nama background kosong ({fname})")
    cleaned = re.sub(r"\s+", " ", TIME_WORDS.sub("", name.strip()).strip(" -"))
    if not cleaned:
        raise ValueError(f"nama background invalid ({fname}): {name!r}")
    if TIME_WORDS.search(cleaned):
        raise ValueError(f"nama background mengandung kata waktu ({fname}): {name!r}")
    return cleaned[:60]


def _valid_event_json(ev: Any, fname: str) -> str:
    """Wajib: dict lv_0..lv_5, tiap level tepat 5 string non-kosong. Gagal -> raise."""
    return normalize_event_json(ev, fname)


def _parse_event_string(s: str, tag: str = "") -> Dict[str, Any]:
    """Parse string event_json secara toleran (perbaikan WADAH JSON saja).

    Menangani pola rusak keluaran LLM seperti:
    - `{"lv_0": [...]}, "lv_1": [...], ...` (kurung kurawal luar hilang),
    - fence markdown / teks ekstra di luar JSON,
    - double-encoded JSON.
    Urutan percobaan: JSON langsung -> unwrap double-encode -> span {...}
    terbesar -> gabung fragmen -> bungkus {...}. Gagal semua -> ValueError.
    Validasi ISI (6 level x tepat 5 event) tetap ketat di normalize_event_json.
    """
    t = (s or "").strip()
    if not t:
        raise ValueError(f"event_json kosong{tag}")
    # 1) langsung
    try:
        v = json.loads(t)
    except Exception:
        v = None
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip().startswith("{"):
        t = v.strip()  # double-encoded: lanjutkan dengan isi dalamnya
    # 2) span {...} terbesar + perbaiki trailing comma (ala _extract_json)
    try:
        v = _extract_json(t)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    # 3) fragmen {"lv_0": [...]}, "lv_1": [...], ... : decode objek pertama,
    #    sisa yang diawali koma + "lv_N" dibungkus jadi objek lalu digabung.
    try:
        first, idx = json.JSONDecoder().raw_decode(t)
        rest = t[idx:].strip()
        if isinstance(first, dict) and rest.startswith(","):
            tail = rest[1:].strip()
            for cand in ("{" + tail, "{" + tail + "}"):
                try:
                    second = json.loads(cand)
                except Exception:
                    continue
                if isinstance(second, dict):
                    merged = dict(first)
                    merged.update(second)
                    return merged
    except Exception:
        pass
    # 4) pasangan kunci tanpa kurung: "lv_0": [...], ... -> bungkus {...}
    try:
        v = json.loads("{" + t.strip().strip(",") + "}")
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    raise ValueError(f"event_json bukan JSON valid{tag}: {t[:120]!r}...")


def normalize_event_json(ev: Any, label: str = "") -> str:
    """Normalisasi event_json ke bentuk kanonis {lv_0..lv_5: [5 string]}.

    Menerima dict / list / string JSON. Gagal -> ValueError yang menyebut
    label (nama file / nama background) agar mudah dilacak.
    """
    tag = f" ({label})" if label else ""
    if isinstance(ev, str):
        ev = _parse_event_string(ev, tag)
    if not isinstance(ev, dict):
        raise ValueError(f"event_json bukan object{tag}")
    cleaned: Dict[str, List[str]] = {}
    for li in range(6):
        key = f"lv_{li}"
        lv = ev.get(key)
        if not isinstance(lv, list):
            raise ValueError(f"event_json {key} bukan list{tag}")
        items = [str(x).strip() for x in lv if str(x).strip()]
        if len(items) != 5:
            raise ValueError(
                f"event_json {key} berisi {len(items)} event, wajib tepat 5{tag}"
            )
        cleaned[key] = items
    return json.dumps(cleaned, ensure_ascii=False, indent=2)


def _valid_desc(desc: Any, fname: str) -> str:
    if isinstance(desc, str) and len(desc.strip()) >= 20:
        return desc.strip()
    raise ValueError(f"deskripsi background terlalu pendek/kosong ({fname})")


# ---------- HTTP 9Router ----------

class SuggestError(ValueError):
    """Error terstruktur agar UI bisa menandai kartu spesifik."""
    def __init__(self, code: str, file: str, detail: str):
        super().__init__(f"[{code}] {file}: {detail}")
        self.code = code
        self.file = file
        self.detail = detail


def _post_chat(base: str, key: str, payload: Dict[str, Any], timeout: int, retries: int = 3) -> Dict[str, Any]:
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                base + "/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {key}",
                    "HTTP-Referer": "http://127.0.0.1:8000",
                    "X-Title": "Animein Uploader",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200) or 200
                raw = resp.read().decode("utf-8")
                if status == 429 or 500 <= status <= 599:
                    raise RuntimeError(f"9Router HTTP {status}: {raw[:200]}")
                return json.loads(raw)
        except Exception as e:
            last = e
            # 429/5xx/URLError -> retry dengan backoff; 4xx lain langsung raise
            msg = str(e)
            retryable = ("429" in msg or "500" in msg or "502" in msg or "503" in msg
                         or "504" in msg or "URLError" in type(e).__name__
                         or "timed out" in msg.lower() or "Temporary failure" in msg)
            if not retryable or attempt == retries:
                break
            import time as _t
            _t.sleep(min(2 ** attempt, 8))
    raise RuntimeError(f"9Router gagal setelah {retries}x: {last}")


def _extract_json(text: str) -> Dict[str, Any]:
    t = (text or "").strip()
    # 1) langsung JSON murni
    try:
        parsed = json.loads(t)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    # 2) fence ```json ... ```
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", t, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    # 3) substring { ... } terbesar
    i, j = t.find("{"), t.rfind("}")
    if i != -1 and j != -1 and j > i:
        cand = t[i : j + 1]
        # 4) perbaiki trailing comma umum: ,} /,]
        cand_fixed = re.sub(r",\s*([}\]])", r"\1", cand)
        for c in (cand, cand_fixed):
            try:
                parsed = json.loads(c)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                continue
    raise ValueError(f"Respons LLM bukan JSON valid: {(text or '')[:200]}")


def _ninerouter_cfg() -> tuple:
    base = os.getenv("NINEROUTER_BASE_URL", "http://localhost:20128/v1").rstrip("/")
    key = os.getenv("NINEROUTER_API_KEY", "")
    if not key:
        raise RuntimeError("NINEROUTER_API_KEY kosong di .env (perlu 9Router aktif)")
    model = os.getenv("NINEROUTER_MODEL", "google/gemini-2.5-flash")
    vision = os.getenv("NINEROUTER_VISION_MODEL", "") or model
    return base, key, model, vision


def call_text_character(
    name: str, full_name: str, anime: str, timeout: int = 90
) -> Dict[str, str]:
    """LLM teks: hanya npc/personality/speaking/world. Nama & anime TIDAK diubah.

    Mengikuti template prompt user: Personality = 8-12 sifat dipisah koma,
    Speaking Style = 2-4 kalimat, World Context = 2-3 kalimat, full Indonesia,
    tanpa teks pembuka/penutup (JSON murni agar bisa diparsing).
    """
    base, key, model, _ = _ninerouter_cfg()
    title = full_name or name
    ctx = (
        f"'{title}' dari anime '{anime.strip()}'"
        if anime.strip()
        else f"'{title}' (asal anime tidak diketahui, buat karakter original yang konsisten)"
    )
    prompt = (
        "Kamu adalah seorang ahli dalam analisis karakter fiksi Jepang "
        "(anime, manga, novel, game). "
        f"Buatkan profil karakter untuk {ctx} dalam bahasa Indonesia. "
        f"PAKAI nama dan anime tersebut apa adanya, JANGAN mengubah/membuat nama lain. "
        "Kembalikan HANYA JSON valid tanpa markdown dan tanpa teks pembuka/penutup: "
        '{"personality": "...", '
        '"speaking_style": "...", "world_context": "..."}. '
        "Isi dengan aturan:\n"
        "- personality: 8-12 sifat atau karakter utama, dipisah koma "
        "(seperti: tenang, serius, disiplin, dewasa untuk usianya, bertanggung jawab, dst), "
        "sesuai kepribadian asli karakter dari sumber materialnya.\n"
        "- speaking_style: 2-4 kalimat yang mendeskripsikan cara karakter berbicara, "
        "pola kalimat, nada suara, dan perubahan gaya bicara saat emosi tertentu.\n"
        "- world_context: 2-3 kalimat yang menggambarkan latar dunia karakter "
        "(setting, tema besar, nuansa, dan elemen khas dunianya)."
    )
    data = _post_chat(
        base,
        key,
        {
            "model": model,
            "messages": [
                {"role": "system", "content": "Kembalikan hanya JSON valid, tanpa penjelasan."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
            "stream": False,
        },
        timeout,
    )
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"Respons 9Router tidak dikenal: {str(data)[:300]}") from e
    parsed = _extract_json(content)
    if not isinstance(parsed, dict):
        raise RuntimeError("Respons 9Router bukan JSON object")
    return parsed


def _compress_image(path: str) -> Optional[str]:
    """Kompres gambar jadi data URL JPEG. None bila gagal (mis. file hilang)."""
    from PIL import Image

    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size > MAX_IMG_BYTES:
            return None
        img = Image.open(p).convert("RGB")
        img.thumbnail((MAX_SIDE, MAX_SIDE))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=78)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _compress_many(files: List[str]) -> Dict[str, Optional[str]]:
    """Kompres paralel agar 8 gambar tidak antre satu-per-satu."""
    from concurrent.futures import ThreadPoolExecutor
    out: Dict[str, Optional[str]] = {}
    with ThreadPoolExecutor(max_workers=min(4, max(1, len(files)))) as ex:
        for f, durl in zip(files, ex.map(_compress_image, files)):
            out[f] = durl
    return out


def _vision_cache_path() -> Path:
    try:
        base = Path(os.getenv("RUNS_DIR", "runs"))
    except Exception:
        base = Path("runs")
    p = base / ".cache" / "vision.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return p


def _vision_key(file: str, slot: str, anime: str) -> str:
    import hashlib
    try:
        st = Path(file).stat()
        sig = f"{file}|{st.st_mtime_ns}|{st.st_size}|{slot}|{anime.strip().lower()}"
    except Exception:
        sig = f"{file}||0|{slot}|{anime.strip().lower()}"
    return hashlib.sha1(sig.encode("utf-8")).hexdigest()[:16]


def _vision_cache_load() -> Dict[str, Any]:
    try:
        p = _vision_cache_path()
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _vision_cache_save(data: Dict[str, Any]):
    try:
        _vision_cache_path().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


MAP_RULES = (
    "Untuk SETIAP gambar, buatkan dalam Bahasa Indonesia: "
    "(1) name = nama lokasi/tempat SAJA, tanpa kata waktu (dilarang: pagi, siang, sore, malam). "
    "Contoh: Jalan Desa, Halaman Rumah, Perpustakaan, Atap Gedung Sekolah. "
    "(2) description = 2-4 kalimat sesuai ISI GAMBAR: elemen visual utama, suasana, "
    "memakai waktu yang ditentukan. "
    "(3) event_json = STRING berisi JSON {\"lv_0\": [...], ..., \"lv_5\": [...]} "
    "dengan SETIAP level TEPAT 5 event (total 30). Event = aktivitas sederhana sesuai lokasi "
    "dan visual (berjalan, mengamati, beristirahat, berbincang, mencari jalan, "
    "menikmati pemandangan, membaca buku, melihat bangunan), TANPA nama karakter, "
    "TANPA dialog, TANPA narasi panjang. Level makin tinggi = interaksi makin akrab "
    "(lv_0 baru bertemu ... lv_5 hubungan sangat dekat). "
    "Kembalikan HANYA JSON valid tanpa markdown: "
    '{"backgrounds": [{"file": "... (sama persis)", "name": "...", '
    '"time_slot": "... (sama seperti daftar)", "description": "...", '
    '"event_json": "{\\"lv_0\\": [...5...], ..., \\"lv_5\\": [...5...]}"}]}'
    " PENTING: event_json harus SATU string JSON utuh (diawali { diakhiri }), "
    "jangan memenggal kurung kurawal luar dan jangan menambah teks di dalam string."
)


def call_vision_backgrounds(
    items: List[Dict[str, Any]],
    anime: str = "",
    timeout: int = 180,
) -> List[Dict[str, Any]]:
    """Vision per batch (maks 4 gambar). Return list dict per background."""
    base, key, _, vision = _ninerouter_cfg()
    files = [str(it.get("file", "")) for it in items]
    compressed = _compress_many(files)
    usable = []
    for it in items:
        durl = compressed.get(str(it.get("file", "")))
        if durl is None:
            continue
        usable.append((it, durl))
    if not usable:
        raise RuntimeError("Tidak ada gambar background yang bisa dibaca")
    lines = []
    content: List[Dict[str, Any]] = []
    for n, (it, durl) in enumerate(usable, 1):
        fn = it.get("filename") or Path(str(it.get("file", ""))).name
        slot = str(it.get("time_slot", "SIANG")).upper()
        lines.append(
            f"Gambar {n}: file='{it.get('file', '')}' | slot={slot}. "
            f"Waktu gambar ini: {TIME_ID.get(slot, 'siang')}."
        )
        content.append({"type": "text", "text": f"Gambar {n} (slot {slot}):"})
        content.append({"type": "image_url", "image_url": {"url": durl}})
    ctx = f" Latar cerita: anime '{anime.strip()}." if anime.strip() else ""
    intro = (
        f"Saya mengirimkan {len(usable)} gambar background (sudah sesuai urutan waktu)."
        + ctx
        + " "
        + MAP_RULES
        + "\nDaftar gambar:\n"
        + "\n".join(lines)
    )
    content.insert(0, {"type": "text", "text": intro})
    data = _post_chat(
        base, key, {"model": vision, "messages": [{"role": "user", "content": content}],
                    "temperature": 0.6, "stream": False},
        timeout,
    )
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"Respons vision tidak dikenal: {str(data)[:300]}") from e
    parsed = _extract_json(text)
    lbgs = parsed.get("backgrounds") if isinstance(parsed, dict) else None
    if not isinstance(lbgs, list):
        raise RuntimeError("Respons vision tidak berisi daftar backgrounds")
    return lbgs


# ---------- orkestrasi (FULL 9Router, gagal = raise) ----------

def _validate_bg_item(x: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, str]:
    """Validasi ketat 1 background hasil vision. Gagal -> SuggestError."""
    try:
        nm = _valid_bg_name(x.get("name"), b["file"])
    except ValueError as e:
        raise SuggestError("bad_name", b["file"], str(e))
    try:
        desc = _valid_desc(x.get("description"), b["file"])
    except ValueError as e:
        raise SuggestError("bad_desc", b["file"], str(e))
    try:
        evj = _valid_event_json(x.get("event_json"), b["file"])
    except ValueError as e:
        raise SuggestError("bad_event", b["file"], str(e))
    return {
        "file": b["file"],
        "name": nm,
        "time_slot": b["time_slot"],
        "description": desc,
        "event_json": evj,
    }


def _retry_single_vision(b: Dict[str, Any], anime: str, timeout: int = 180) -> Dict[str, Any]:
    """Minta ulang vision untuk 1 gambar saja (prompt lebih kecil, lebih andal).

    Dipakai bila item gagal validasi / hilang dari respons batch, agar 1 item
    rusak tidak menggugurkan seluruh karakter. Hasil tetap dari LLM (bukan
    data generik) dan ikut divalidasi ketat oleh pemanggil.
    """
    try:
        got = call_vision_backgrounds(
            [{"file": b["file"], "filename": b["filename"], "time_slot": b["time_slot"]}],
            anime,
            timeout,
        )
    except Exception as e:
        raise SuggestError("retry_failed", b["file"], f"retry vision gagal: {e}")
    for g in got:
        if isinstance(g, dict) and str(g.get("file")) == b["file"]:
            try:
                cache = _vision_cache_load()
                cache[_vision_key(b["file"], b["time_slot"], anime)] = g
                _vision_cache_save(cache)
            except Exception:
                pass
            return g
    raise SuggestError("missing", b["file"], "background tidak ada di respons retry vision")

def suggest_character(
    name: str,
    full_name: str,
    anime: str,
    folder_name: str,
    group: str,
    backgrounds: List[Dict[str, Any]],
    on_progress: Any = None,
) -> Dict[str, Any]:
    """Hasil: {provider_used: '9router', character, backgrounds}.
    Name/full/anime otoritatif dari user. Error 9Router/validasi -> raise."""
    def _prog(done: int, total: int, stage: str):
        try:
            if callable(on_progress):
                on_progress(done, total, stage)
        except Exception:
            pass
    norm = [
        {
            "file": str(b.get("file", "")),
            "filename": str(b.get("filename") or Path(str(b.get("file", ""))).name),
            "time_slot": str(b.get("time_slot", "SIANG")).upper(),
        }
        for b in (backgrounds or [])
    ]
    for b in norm:
        if b["time_slot"] not in VALID_SLOTS:
            b["time_slot"] = "SIANG"
    title = (full_name or name or _clean_token(folder_name)).strip()
    slug = (name or re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "char")
    if not name.strip() or not full_name.strip():
        raise ValueError("Name dan Full Name wajib diisi manual dulu")

    # 1) field karakter via LLM teks: personality/speaking/world saja.
    # npc_code = basename folder terakhir, BUKAN dari LLM.
    n_batches = max(1, (len([b for b in norm]) + BG_BATCH - 1) // BG_BATCH) if norm else 1
    total_steps = 1 + n_batches
    _prog(0, total_steps, "mulai")
    try:
        t = call_text_character(slug, title, anime)
    except Exception as e:
        raise RuntimeError(f"9Router teks gagal: {e}")
    _prog(1, total_steps, "teks karakter selesai")
    ch = {
        "name": slug,
        "full_name": title,
        "npc_code": folder_name.strip() or _npc_code(title),
        "personality": "",
        "speaking_style": "",
        "world_context": "",
    }
    for k in ("personality", "speaking_style", "world_context"):
        if not (isinstance(t.get(k), str) and len(t[k].strip()) >= 10):
            raise ValueError(f"field karakter '{k}' dari LLM kosong/terlalu pendek")
        ch[k] = t[k].strip()
    if "," not in ch["personality"]:
        raise ValueError("personality dari LLM bukan daftar sifat dipisah koma")

    # 2) background via vision, batch 4+4 (validasi ketat per item)
    # Cache per-file agar file yang tidak berubah tidak dibayar ulang.
    cache = _vision_cache_load()
    cache_hit: Dict[str, Dict[str, Any]] = {}
    todo: List[Dict[str, Any]] = []
    keys: Dict[str, str] = {}
    for b in norm:
        k = _vision_key(b["file"], b["time_slot"], anime)
        keys[b["file"]] = k
        hit = cache.get(k)
        if isinstance(hit, dict) and hit.get("file") == b["file"]:
            cache_hit[b["file"]] = hit
        else:
            todo.append(b)
    lbgs: List[Dict[str, Any]] = list(cache_hit.values())
    if todo:
        _prog(1, total_steps, f"vision: 0/{len(todo)} bg (cache hit {len(cache_hit)})")
    else:
        _prog(1, total_steps, f"vision: cache hit semua ({len(cache_hit)})")
    try:
        for i in range(0, len(todo), BG_BATCH):
            batch = todo[i : i + BG_BATCH]
            batch_no = i // BG_BATCH + 1
            # retry per-batch 2x agar 1 batch gagal tidak menggugurkan semua
            last_e: Exception | None = None
            for attempt in range(2):
                try:
                    got = call_vision_backgrounds(batch, anime)
                    lbgs.extend(got)
                    # simpan ke cache
                    for g in got:
                        if isinstance(g, dict) and g.get("file") in keys:
                            try:
                                cache[keys[str(g["file"])]] = g
                            except Exception:
                                pass
                    last_e = None
                    _prog(1 + batch_no, total_steps, f"vision batch {batch_no}/{n_batches} selesai")
                    break
                except Exception as e:
                    last_e = e
                    _prog(1 + batch_no - 1, total_steps, f"vision batch {batch_no} retry")
            if last_e is not None:
                raise last_e
    except Exception as e:
        raise RuntimeError(f"9Router vision gagal: {e}")
    finally:
        try:
            _vision_cache_save(cache)
        except Exception:
            pass
    by_file = {str(x["file"]): x for x in lbgs if isinstance(x, dict) and x.get("file")}
    merged: List[Dict[str, str]] = []
    for b in norm:
        x = by_file.get(b["file"])
        if x is None:
            # file hilang dari respons batch -> 1x retry single-image
            _prog(1, total_steps, f"retry 1 gambar: {b['filename']} (missing)")
            x = _retry_single_vision(b, anime)
        try:
            merged.append(_validate_bg_item(x, b))
        except SuggestError as se:
            if se.code not in ("bad_name", "bad_desc", "bad_event"):
                raise
            # 1 item rusak (mis. event_json malformed) -> 1x retry single-image.
            # Gagal lagi -> raise jelas, tanpa data generik.
            _prog(1, total_steps, f"retry 1 gambar: {b['filename']} ({se.code})")
            merged.append(_validate_bg_item(_retry_single_vision(b, anime), b))

    # Nama Map wajib unik per karakter: LLM bisa mengembalikan nama sama
    # untuk gambar yang mirip -> auto-rename _2, _3 (bukan error).
    for m, nm in zip(merged, dedupe_bg_names([m["name"] for m in merged])):
        m["name"] = nm

    _prog(total_steps, total_steps, "selesai")
    return {"provider_used": "9router", "character": ch, "backgrounds": merged}
