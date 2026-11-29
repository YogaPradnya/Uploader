"""Animein Uploader - FastAPI lokal: pilih folder + atur waktu + upload 1 karakter."""
import json
import logging
import os
import re
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

load_dotenv()

from uploader import scanner
from uploader import suggest as suggester
from uploader.automation import run_single_character
from uploader.jobs import JobStore
from uploader.schemas import RunRequest, ScanRequest, SuggestRequest

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
RUNS_DIR = Path(os.getenv("RUNS_DIR", str(BASE_DIR / "runs")))
RUNS_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("animein")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO)

APP_API_KEY = os.getenv("APP_API_KEY", "").strip()
THUMB_MAX_BYTES = int(os.getenv("THUMB_MAX_BYTES", str(20 * 1024 * 1024)))


def _allowed_bases() -> List[Path]:
    """Folder yang boleh diakses via browse/thumb/scan. Default: BASE_DIR + HOME."""
    raw = os.getenv("ALLOWED_ROOTS", "").strip()
    bases: List[Path] = []
    if raw:
        for part in raw.replace(os.pathsep, ",").split(","):
            part = part.strip()
            if part:
                bases.append(Path(part).expanduser())
    else:
        bases = [BASE_DIR, Path.home()]
    resolved: List[Path] = []
    for b in bases:
        try:
            resolved.append(b.expanduser().resolve())
        except Exception:
            resolved.append(b.expanduser())
    return resolved


def _is_within(child: Path, parent: Path) -> bool:
    try:
        return child == parent or child.is_relative_to(parent)
    except AttributeError:
        try:
            child.relative_to(parent)
            return True
        except Exception:
            return False
    except Exception:
        return False


def _resolve_safe(raw: str) -> Path:
    """Resolve path dan pastikan di dalam ALLOWED_ROOTS. Raise 403 bila keluar."""
    p = Path(raw or "").expanduser()
    try:
        resolved = p.resolve()
    except Exception:
        raise HTTPException(400, "Path tidak valid")
    for base in _allowed_bases():
        if _is_within(resolved, base):
            return resolved
    raise HTTPException(403, "Path di luar folder yang diizinkan (ALLOWED_ROOTS)")


def _log_server_error(action: str, e: BaseException):
    try:
        with open(RUNS_DIR / "error.log", "a", encoding="utf-8") as f:
            f.write(f"\n[{datetime.now().isoformat()}] {action}: {e}\n")
            f.write(traceback.format_exc() + "\n")
    except Exception:
        pass
    logger.exception("%s gagal: %s", action, e)


def _public_error(detail: str) -> str:
    # Pesan ke client dibuat generik agar tidak bocor path/internal.
    return detail if len(detail) < 200 else detail[:200]


async def require_key(
    request: Request, x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")
):
    """Auth sederhana untuk /api/*. Nonaktif bila APP_API_KEY kosong (mode dev)."""
    if not APP_API_KEY:
        return
    provided = x_api_key or request.query_params.get("api_key", "")
    if provided != APP_API_KEY:
        raise HTTPException(401, "API key salah / hilang")

app = FastAPI(title="Animein Uploader")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

JOB_STORE = JobStore(RUNS_DIR)
_account_locks: Dict[int, threading.Lock] = {}
_account_locks_guard = threading.Lock()
RUNS_KEEP_DAYS = int(os.getenv("RUNS_KEEP_DAYS", "30") or "30")

# Suggest async jobs (progres generate): id -> {status, done, total, stage, result, error}
_SUGGEST_JOBS: Dict[str, dict] = {}
_SUGGEST_GUARD = threading.Lock()


def _cleanup_old_runs():
    if RUNS_KEEP_DAYS <= 0:
        return
    import time as _t
    cutoff = _t.time() - RUNS_KEEP_DAYS * 86400
    try:
        for child in RUNS_DIR.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                # jangan hapus job yang masih queued/running
                jf = child / "job.json"
                if jf.is_file():
                    import json as _j
                    d = _j.loads(jf.read_text(encoding="utf-8"))
                    if d.get("status") in ("queued", "running"):
                        continue
                if child.stat().st_mtime < cutoff:
                    import shutil
                    shutil.rmtree(child, ignore_errors=True)
                    logger.info("cleanup runs lama: %s", child.name)
            except Exception:
                continue
    except Exception as e:
        _log_server_error("cleanup-runs", e)


_cleanup_old_runs()


def _account_lock(account: int) -> threading.Lock:
    with _account_locks_guard:
        lock = _account_locks.get(account)
        if lock is None:
            lock = threading.Lock()
            _account_locks[account] = lock
        return lock


def _job_payload_dict(character, poses, backgrounds, account, headless,
                      engine, reuse_existing, folder_path="", resume_job_id=""):
    """Payload job yang disimpan ke payload.json — data map lengkap (nama,
    time_slot, description, event_json) agar job gagal bisa diulangi tanpa
    Generate ulang."""
    return {
        "version": 1,
        "account": account,
        "headless": bool(headless),
        "browser": engine or "",
        "reuse_existing": bool(reuse_existing),
        "folder_path": folder_path or "",
        "resume_job_id": resume_job_id or "",
        "character": character,
        "poses": poses,
        "backgrounds": backgrounds,
    }


def _write_job_payload(job, payload: dict):
    try:
        (Path(job.data.get("run_dir") or "") / "payload.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning("gagal tulis payload %s: %s", job.id, e)


def _read_job_payload(job) -> dict:
    p = Path(job.data.get("run_dir") or "") / "payload.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _run_job_worker(
    job_id: str,
    character: dict,
    poses: List[dict],
    backgrounds: List[dict],
    headless: bool,
    acc: Dict[str, str],
    reuse_existing: bool,
    resume_skipped: set,
    engine: str = "",
):
    from uploader.jobs import Job as _Job  # noqa
    job = JOB_STORE.get(job_id)
    if job is None:
        return
    lock = _account_lock(job.data.get("account", 1))
    try:
        job.set(status="running", npc_code=character.get("npc_code", ""))
        job.log(f"Job {job_id} mulai (akun {acc.get('user')})")

        def _on_step(kind: str, idx: int, name: str, state: str):
            job.set_step(kind, idx, name, state)

        def _on_npc(npc_id: str):
            job.set(npc_id=str(npc_id))

        result = run_single_character(
            character=character,
            poses=poses,
            backgrounds=backgrounds,
            run_dir=job.data.get("run_dir", ""),
            headless=headless,
            username=acc.get("user", ""),
            password=acc.get("pass", ""),
            profile_dir=acc.get("profile", ""),
            log=job.log,
            should_cancel=job.is_cancelled,
            on_step=_on_step,
            on_npc_id=_on_npc,
            reuse_existing=reuse_existing,
            resume_skipped=resume_skipped,
            engine=engine,
        )
        if job.is_cancelled():
            job.set(status="cancelled", finished_at=datetime.now().isoformat())
            job.log("Job dibatalkan.")
        else:
            job.set(status="done", finished_at=datetime.now().isoformat())
            job.log(f"SELESAI. run_dir={job.data.get('run_dir')}")
    except Exception as e:
        if job.is_cancelled():
            job.set(status="cancelled", finished_at=datetime.now().isoformat(), error="Dibatalkan user")
            job.log("Job dibatalkan.")
        else:
            _log_server_error(f"job-{job_id}", e)
            msg = str(e)
            if "sudah ada" in msg or "dibatalkan" in msg.lower() or "cancel" in msg.lower():
                job.set(status="failed", finished_at=datetime.now().isoformat(), error=msg)
            else:
                job.set(status="failed", finished_at=datetime.now().isoformat(), error="Gagal upload. Cek runs/error.log")
            job.log(f"[GAGAL] {job.data.get('error') or 'Gagal'}")
    finally:
        try:
            lock.release()
        except Exception:
            pass


def _accounts() -> Dict[int, Dict[str, str]]:
    """Kredensial + profile browser per akun. Akun 2 opsional via .env."""
    return {
        1: {
            "user": os.getenv("ANIMEIN_USER", ""),
            "pass": os.getenv("ANIMEIN_PASS", ""),
            "profile": os.getenv("BROWSER_PROFILE_DIR", "./browser_profile"),
        },
        2: {
            "user": os.getenv("ANIMEIN_USER2", ""),
            "pass": os.getenv("ANIMEIN_PASS2", ""),
            "profile": os.getenv("BROWSER_PROFILE_DIR_2", "./browser_profile_2"),
        },
    }


@app.get("/api/accounts", dependencies=[Depends(require_key)])
def api_accounts():
    accs = _accounts()
    return {
        "accounts": [
            {"id": i, "label": a["user"] or f"Akun {i} (belum diisi)",
             "configured": bool(a["user"])}
            for i, a in accs.items()
        ]
    }


def _profile_info(profile_raw: str) -> dict:
    p = Path(profile_raw or "").expanduser()
    if not str(p).startswith("/"):
        p = (BASE_DIR / p).resolve() if not p.is_absolute() else p
    try:
        resolved = p.resolve() if p.exists() else p
    except Exception:
        resolved = p
    exists = resolved.is_dir()
    size_mb = 0.0
    n_files = 0
    has_cookies = False
    locked = False
    if exists:
        try:
            total = 0
            n = 0
            for fp in resolved.rglob("*"):
                try:
                    if fp.is_file():
                        total += fp.stat().st_size
                        n += 1
                except Exception:
                    continue
            size_mb = round(total / 1024 / 1024, 1)
            n_files = n
            has_cookies = (resolved / "cf_cookies.json").is_file()
            for lk in ("SingletonLock", "SingletonSocket", "SingletonCookie",
                       "lock.symlink", "parent.lock", ".parentlock"):
                try:
                    if (resolved / lk).exists():
                        locked = True
                        break
                except Exception:
                    continue
        except Exception:
            pass
    return {"path": str(resolved), "exists": exists, "size_mb": size_mb,
            "files": n_files, "has_cookies": has_cookies, "locked": locked}


@app.get("/api/session/status", dependencies=[Depends(require_key)])
def api_session_status():
    accs = _accounts()
    out = []
    for i, a in accs.items():
        info = _profile_info(a.get("profile", ""))
        lock = _account_locks.get(i)
        busy = bool(lock and lock.locked())
        out.append({"id": i, "label": a["user"] or f"Akun {i} (belum diisi)",
                    "configured": bool(a["user"]), "busy": busy, **info})
    return {"accounts": out}


@app.post("/api/session/{account_id}/clear", dependencies=[Depends(require_key)])
def api_session_clear(account_id: int):
    accs = _accounts()
    acc = accs.get(account_id)
    if not acc:
        raise HTTPException(404, "akun tidak dikenal")
    lock = _account_lock(account_id)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "Akun sedang dipakai upload. Tunggu selesai dulu.")
    try:
        import shutil
        info = _profile_info(acc.get("profile", ""))
        p = Path(info["path"])
        # hapus isi profile, pertahankan foldernya
        if p.is_dir():
            for child in p.iterdir():
                try:
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
                except Exception:
                    continue
        return {"ok": True, "account": account_id, "cleared": info["path"]}
    except Exception as e:
        _log_server_error("session-clear", e)
        raise HTTPException(500, "Gagal hapus sesi")
    finally:
        try:
            lock.release()
        except Exception:
            pass


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/browse", dependencies=[Depends(require_key)])
def api_browse(path: str = Query(default=str(Path.home()))):
    safe = _resolve_safe(path)
    return scanner.list_dirs(str(safe))


@app.post("/api/scan", dependencies=[Depends(require_key)])
def api_scan(req: ScanRequest):
    try:
        safe = _resolve_safe(req.folder_path)
        return scanner.scan_character_folder(str(safe))
    except HTTPException:
        raise
    except Exception as e:
        _log_server_error("scan", e)
        raise HTTPException(400, _public_error(f"Scan gagal: {e}"))


@app.get("/api/thumb", dependencies=[Depends(require_key)])
def api_thumb(path: str = Query(...), w: int = Query(default=0, ge=0, le=1024)):
    from PIL import Image
    safe = _resolve_safe(path)
    p = safe
    if not p.is_file():
        raise HTTPException(404, "file tidak ada")
    if p.suffix.lower() not in scanner.VALID_EXTS:
        raise HTTPException(400, "bukan gambar")
    try:
        if p.stat().st_size > THUMB_MAX_BYTES:
            raise HTTPException(413, "file terlalu besar")
    except HTTPException:
        raise
    except Exception as e:
        _log_server_error("thumb-stat", e)
        raise HTTPException(400, "Gagal membaca file")
    if not w or w < 32:
        return FileResponse(str(p), headers={"Cache-Control": "private, max-age=3600"})
    # thumbnail cached: runs/.cache/thumbs/<sha1>_<w>.jpg
    try:
        import hashlib
        st = p.stat()
        key = hashlib.sha1(f"{p.resolve()}|{st.st_mtime_ns}|{st.st_size}|{w}".encode()).hexdigest()[:16]
        cache_dir = RUNS_DIR / ".cache" / "thumbs"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached = cache_dir / f"{key}_{w}.jpg"
        if not cached.is_file():
            img = Image.open(p).convert("RGB")
            img.thumbnail((w, w), Image.LANCZOS)
            img.save(cached, format="JPEG", quality=88)
        return FileResponse(str(cached), media_type="image/jpeg",
                            headers={"Cache-Control": "private, max-age=86400"})
    except HTTPException:
        raise
    except Exception as e:
        _log_server_error("thumb-resize", e)
        return FileResponse(str(p), headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/time-slots", dependencies=[Depends(require_key)])
def api_slots():
    return {"slots": scanner.VALID_TIME_SLOTS, "default_order": scanner.DEFAULT_TIME_ORDER}


@app.post("/api/suggest", dependencies=[Depends(require_key)])
def api_suggest(req: SuggestRequest):
    try:
        folder_name = req.folder_name
        group = req.group
        if req.folder_path:
            try:
                safe_fp = _resolve_safe(req.folder_path)
                scanned = scanner.scan_character_folder(str(safe_fp))
                folder_name = folder_name or scanned.get("folder_name", "")
                group = group or scanned.get("group", "")
            except HTTPException:
                raise
            except Exception:
                pass
        if not folder_name and req.folder_path:
            folder_name = Path(req.folder_path).name
        if not folder_name:
            raise HTTPException(400, "folder_name / folder_path wajib diisi")
        bgs = [b.model_dump() for b in req.backgrounds]
        if req.folder_path and not bgs:
            # fallback: ambil daftar background dari hasil scan
            try:
                safe_fp = _resolve_safe(req.folder_path)
                scanned = scanner.scan_character_folder(str(safe_fp))
                bgs = [
                    {"file": x["file"], "filename": x.get("filename", ""),
                     "time_slot": "SIANG"}
                    for x in scanned.get("backgrounds", [])
                ]
            except HTTPException:
                raise
            except Exception:
                pass
        return suggester.suggest_character(
            req.name, req.full_name, req.anime,
            folder_name, group, bgs,
        )
    except HTTPException:
        raise
    except ValueError as e:
        _log_server_error("suggest-validate", e)
        raise HTTPException(400, _public_error(f"Input tidak valid: {e}"))
    except Exception as e:
        _log_server_error("suggest", e)
        raise HTTPException(500, "Gagal generate. Cek runs/error.log")


def _build_suggest_args(req: SuggestRequest):
    """Samakan resolusi folder dengan /api/suggest sync."""
    folder_name = req.folder_name
    group = req.group
    if req.folder_path:
        try:
            safe_fp = _resolve_safe(req.folder_path)
            scanned = scanner.scan_character_folder(str(safe_fp))
            folder_name = folder_name or scanned.get("folder_name", "")
            group = group or scanned.get("group", "")
        except HTTPException:
            raise
        except Exception:
            pass
    if not folder_name and req.folder_path:
        folder_name = Path(req.folder_path).name
    if not folder_name:
        raise HTTPException(400, "folder_name / folder_path wajib diisi")
    bgs = [b.model_dump() for b in req.backgrounds]
    if req.folder_path and not bgs:
        try:
            safe_fp = _resolve_safe(req.folder_path)
            scanned = scanner.scan_character_folder(str(safe_fp))
            bgs = [
                {"file": x["file"], "filename": x.get("filename", ""),
                 "time_slot": "SIANG"}
                for x in scanned.get("backgrounds", [])
            ]
        except HTTPException:
            raise
        except Exception:
            pass
    return req.name, req.full_name, req.anime, folder_name, group, bgs


def _run_suggest_worker(sid: str, name: str, full: str, anime: str,
                        folder_name: str, group: str, bgs: list):
    with _SUGGEST_GUARD:
        job = _SUGGEST_JOBS.get(sid)
    if not job:
        return

    def _cb(done: int, total: int, stage: str):
        with _SUGGEST_GUARD:
            j = _SUGGEST_JOBS.get(sid)
            if j is None:
                return
            j["done"] = done
            j["total"] = total
            j["stage"] = stage

    try:
        with _SUGGEST_GUARD:
            _SUGGEST_JOBS[sid].update(status="running", stage="teks karakter...")
        res = suggester.suggest_character(name, full, anime, folder_name, group, bgs, on_progress=_cb)
        with _SUGGEST_GUARD:
            _SUGGEST_JOBS[sid].update(status="done", result=res, stage="selesai",
                                      done=_SUGGEST_JOBS[sid].get("total", 0))
    except Exception as e:
        _log_server_error(f"suggest-{sid}", e)
        msg = str(e)
        if len(msg) > 300:
            msg = msg[:300]
        with _SUGGEST_GUARD:
            _SUGGEST_JOBS[sid].update(status="failed", error=msg or "Gagal generate")


@app.post("/api/suggest_async", dependencies=[Depends(require_key)])
def api_suggest_async(req: SuggestRequest):
    import uuid as _uuid
    try:
        name, full, anime, folder_name, group, bgs = _build_suggest_args(req)
    except HTTPException:
        raise
    except Exception as e:
        _log_server_error("suggest-validate", e)
        raise HTTPException(400, "Input tidak valid")
    sid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + _uuid.uuid4().hex[:6]
    with _SUGGEST_GUARD:
        _SUGGEST_JOBS[sid] = {"id": sid, "status": "queued", "done": 0, "total": 1,
                              "stage": "antre", "result": None, "error": "",
                              "created_at": datetime.now().isoformat()}
        # batasi memori: simpan 20 terakhir
        while len(_SUGGEST_JOBS) > 20:
            oldest = sorted(_SUGGEST_JOBS.keys())[0]
            _SUGGEST_JOBS.pop(oldest, None)
    t = threading.Thread(target=_run_suggest_worker,
                         args=(sid, name, full, anime, folder_name, group, bgs),
                         daemon=True)
    t.start()
    return {"ok": True, "suggest_id": sid}


@app.get("/api/suggest_status/{sid}", dependencies=[Depends(require_key)])
def api_suggest_status(sid: str):
    with _SUGGEST_GUARD:
        j = _SUGGEST_JOBS.get(sid)
        if j is None:
            raise HTTPException(404, "suggest_id tidak ditemukan")
        return dict(j)


@app.post("/api/run", dependencies=[Depends(require_key)])
def api_run(req: RunRequest):
    account = req.account or 1
    lock = _account_lock(account)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "Masih ada upload berjalan untuk akun ini. Tunggu selesai dulu.")
    try:
        if not req.character.name and not req.character.full_name:
            raise HTTPException(400, "Name / Full Name wajib diisi")
        _ensure_character_name(req.character)
        try:
            avatar_safe = _resolve_safe(req.character.avatar_path or "")
        except HTTPException:
            raise HTTPException(400, "Avatar di luar folder yang diizinkan")
        if not avatar_safe.is_file():
            raise HTTPException(400, "Avatar tidak ditemukan")
        for p in req.poses:
            try:
                _resolve_safe(p.file)
            except HTTPException:
                raise HTTPException(403, "File pose di luar folder yang diizinkan")
        for b in req.backgrounds:
            try:
                _resolve_safe(b.file)
            except HTTPException:
                raise HTTPException(403, "File background di luar folder yang diizinkan")

        bgs = []
        for b in req.backgrounds:
            d = b.model_dump()
            if not d.get("name"):
                d["name"] = Path(d["file"]).stem.replace("_", " ").title()[:60]
            if d.get("time_slot", "").upper() not in scanner.VALID_TIME_SLOTS:
                d["time_slot"] = "SIANG"
            bgs.append(d)
        _check_duplicate_names([p.model_dump() for p in req.poses], bgs)

        acc = _accounts().get(account)
        if not acc or not acc["user"]:
            raise HTTPException(400, "Akun upload belum dikonfigurasi di .env")

        label = (req.character.npc_code or req.character.name or "char").strip().replace(" ", "_") or "char"
        job = JOB_STORE.create(account=account, label=label)
        job.set(npc_code=req.character.npc_code or "", total=len(req.poses) + len(req.backgrounds))

        # Resume: ambil langkah done + npc_id dari job sebelumnya
        resume_skipped: set = set()
        reuse_existing = bool(req.reuse_existing)
        if req.resume_job_id:
            prev = JOB_STORE.get(req.resume_job_id)
            if prev is None:
                raise HTTPException(404, "resume_job_id tidak ditemukan")
            prev_data = prev.snapshot()
            if prev_data.get("npc_id"):
                job.set(npc_id=str(prev_data.get("npc_id")))
                reuse_existing = True
            for s in prev_data.get("steps", []):
                if s.get("state") == "done":
                    try:
                        resume_skipped.add((s.get("kind"), int(s.get("index"))))
                    except Exception:
                        pass
            job.log(f"Resume dari {req.resume_job_id}: {len(resume_skipped)} langkah dilewati")

        character_d = req.character.model_dump()
        poses_d = [p.model_dump() for p in req.poses]
        # Bila resume dan npc_id sudah diketahui, teruskan agar reuse otomatis
        if job.data.get("npc_id") and reuse_existing:
            pass

        _write_job_payload(job, _job_payload_dict(
            character_d, poses_d, bgs, account, req.headless, req.browser or "",
            reuse_existing, req.folder_path, req.resume_job_id))
        t = threading.Thread(
            target=_run_job_worker,
            args=(job.id, character_d, poses_d, bgs, req.headless, dict(acc), reuse_existing, resume_skipped, req.browser or ""),
            daemon=True,
        )
        t.start()
        return {"ok": True, "job_id": job.id, "run_dir": job.data.get("run_dir"), "account": acc["user"], "status": "queued"}
    except HTTPException:
        try:
            lock.release()
        except Exception:
            pass
        raise
    except Exception as e:
        try:
            lock.release()
        except Exception:
            pass
        _log_server_error("run-enqueue", e)
        raise HTTPException(500, "Gagal upload. Cek runs/error.log")


@app.get("/api/jobs", dependencies=[Depends(require_key)])
def api_jobs(limit: int = Query(default=20, le=100)):
    jobs = JOB_STORE.list(limit=limit)
    for j in jobs:
        try:
            j["has_payload"] = (Path(j.get("run_dir") or "") / "payload.json").is_file()
        except Exception:
            j["has_payload"] = False
    return {"jobs": jobs}


@app.get("/api/jobs/{job_id}", dependencies=[Depends(require_key)])
def api_job_detail(job_id: str):
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(404, "job tidak ditemukan")
    return job.snapshot()


@app.post("/api/jobs/{job_id}/cancel", dependencies=[Depends(require_key)])
def api_job_cancel(job_id: str):
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(404, "job tidak ditemukan")
    if job.data.get("status") in ("done", "failed", "cancelled"):
        return {"ok": True, "status": job.data.get("status")}
    job.mark_cancel()
    job.log("Permintaan batal diterima...")
    return {"ok": True, "status": "cancelling"}


@app.post("/api/jobs/{job_id}/requeue", dependencies=[Depends(require_key)])
def api_job_requeue(job_id: str):
    """Ulangi job gagal dari payload.json tersimpan (nama map, waktu,
    event JSON ikut) — tanpa Generate ulang. reuse_existing dipaksa True
    agar karakter/pose/map yang sudah masuk dipakai ulang & dilewati."""
    job = JOB_STORE.get(job_id)
    if job is None:
        raise HTTPException(404, "job tidak ditemukan")
    if job.data.get("status") in ("queued", "running"):
        raise HTTPException(409, "Job masih berjalan.")
    try:
        payload = _read_job_payload(job)
    except Exception:
        raise HTTPException(404, "Payload job tidak tersimpan (job lama) — Generate + antre ulang manual.")
    account = int(payload.get("account") or job.data.get("account") or 1)
    lock = _account_lock(account)
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "Masih ada upload berjalan untuk akun ini. Tunggu selesai dulu.")
    try:
        acc = _accounts().get(account)
        if not acc or not acc["user"]:
            raise HTTPException(400, "Akun upload belum dikonfigurasi di .env")
        character = payload.get("character") or {}
        poses = payload.get("poses") or []
        bgs = payload.get("backgrounds") or []
        if not character.get("name") and not character.get("full_name"):
            raise HTTPException(400, "Payload rusak: Name / Full Name kosong")
        label = ((character.get("npc_code") or character.get("name") or "char")
                 .strip().replace(" ", "_") or "char")
        new_job = JOB_STORE.create(account=account, label=label)
        new_job.set(npc_code=character.get("npc_code") or "",
                    total=len(poses) + len(bgs))
        _write_job_payload(new_job, payload)
        t = threading.Thread(
            target=_run_job_worker,
            args=(new_job.id, character, poses, bgs,
                  bool(payload.get("headless")),
                  dict(acc), True, set(), payload.get("browser") or ""),
            daemon=True,
        )
        t.start()
        new_job.log(f"Requeue dari {job_id} (reuse_existing otomatis).")
        return {"ok": True, "job_id": new_job.id, "run_dir": new_job.data.get("run_dir"),
                "account": acc["user"], "status": "queued", "requeued_from": job_id}
    except HTTPException:
        try:
            lock.release()
        except Exception:
            pass
        raise
    except Exception as e:
        try:
            lock.release()
        except Exception:
            pass
        _log_server_error("requeue", e)
        raise HTTPException(500, "Gagal antrekan ulang. Cek runs/error.log")


@app.get("/api/health", dependencies=[Depends(require_key)])
def api_health():
    return {"ok": True, "version": "1.1.0-jobs", "time": datetime.now().isoformat()}


@app.get("/api/runs", dependencies=[Depends(require_key)])
def api_runs(limit: int = Query(default=20, le=100)):
    items = []
    try:
        dirs = sorted([d for d in RUNS_DIR.iterdir() if d.is_dir()], key=lambda d: d.name, reverse=True)
        for d in dirs[:limit]:
            rj = d / "result.json"
            jj = d / "job.json"
            entry = {"dir": d.name}
            if jj.is_file():
                try:
                    entry["job"] = __import__("json").loads(jj.read_text(encoding="utf-8"))
                except Exception:
                    pass
            if rj.is_file():
                entry["has_result"] = True
            items.append(entry)
    except Exception as e:
        _log_server_error("runs-list", e)
        raise HTTPException(500, "Gagal membaca runs")
    return {"runs": items}


def _ensure_character_name(character) -> str:
    """Name kosong + Full Name ada -> turunkan slug dari Full Name (mis.
    'Asuka Nishino' -> 'asuka_nishino'). Mencegah submit modal diblokir
    validasi Name* di sisi server (tidak ada POST sama sekali). Return nama
    final. Karakter yang di-reuse tidak terpengaruh (langkah create dilewati)."""
    name = (character.name or "").strip()
    if name:
        return name
    base = (character.full_name or "").strip() or (character.npc_code or "").strip() or "char"
    slug = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_") or "char"
    character.name = slug
    logger.info("auto-isi Name kosong -> '%s'", slug)
    return slug


def _check_duplicate_names(poses_d: List[dict], bgs: List[dict]):
    """Pose duplikat per karakter tetap ditolak; nama background/Map duplikat
    di-auto-rename (`_2`, `_3`, ... case-insensitive) agar upload tetap jalan."""
    def _dups(names: List[str]) -> List[str]:
        seen: Dict[str, str] = {}
        dups: List[str] = []
        for n in names:
            k = (n or "").strip().lower()
            if not k:
                continue
            if k in seen:
                if seen[k] not in dups:
                    dups.append(seen[k])
            else:
                seen[k] = n
        return dups
    dup_poses = _dups([str(p.get("name", "")) for p in poses_d])
    if dup_poses:
        raise HTTPException(400, f"Nama pose duplikat: {', '.join(dup_poses)}. Ganti salah satunya (mis. smile_2) agar server tidak menolak.")
    # Nama Map tidak boleh sama per karakter -> rename otomatis, bukan error.
    new_names = scanner.dedupe_bg_names([str(b.get("name", "")) for b in bgs])
    renamed = []
    for b, nm in zip(bgs, new_names):
        old = (b.get("name") or "").strip()
        if old != nm:
            renamed.append(f"'{old}' -> '{nm}'")
            b["name"] = nm
    if renamed:
        logger.info("auto-rename background duplikat: %s", "; ".join(renamed))


def _validate_run_payload(req: RunRequest):
    """Validasi path + normalisasi bg. Return (character_d, poses_d, bgs, acc). Raise HTTPException."""
    from uploader.schemas import RunRequest as _RR  # noqa
    if not req.character.name and not req.character.full_name:
        raise HTTPException(400, "Name / Full Name wajib diisi")
    _ensure_character_name(req.character)
    try:
        avatar_safe = _resolve_safe(req.character.avatar_path or "")
    except HTTPException:
        raise HTTPException(400, "Avatar di luar folder yang diizinkan")
    if not avatar_safe.is_file():
        raise HTTPException(400, "Avatar tidak ditemukan")
    for p in req.poses:
        try:
            _resolve_safe(p.file)
        except HTTPException:
            raise HTTPException(403, "File pose di luar folder yang diizinkan")
    for b in req.backgrounds:
        try:
            _resolve_safe(b.file)
        except HTTPException:
            raise HTTPException(403, "File background di luar folder yang diizinkan")
    bgs = []
    for b in req.backgrounds:
        d = b.model_dump()
        if not d.get("name"):
            d["name"] = Path(d["file"]).stem.replace("_", " ").title()[:60]
        if d.get("time_slot", "").upper() not in scanner.VALID_TIME_SLOTS:
            d["time_slot"] = "SIANG"
        bgs.append(d)
    _check_duplicate_names([p.model_dump() for p in req.poses], bgs)
    acc = _accounts().get(req.account or 1)
    if not acc or not acc["user"]:
        raise HTTPException(400, "Akun upload belum dikonfigurasi di .env")
    return req.character.model_dump(), [p.model_dump() for p in req.poses], bgs, acc


def _run_job_worker_blocking(
    job_id: str,
    character: dict,
    poses: List[dict],
    backgrounds: List[dict],
    headless: bool,
    acc: Dict[str, str],
    reuse_existing: bool,
    resume_skipped: set,
    engine: str = "",
):
    """Varian antrian: tunggu lock per-akun (blocking) agar batch jalan berurutan."""
    job = JOB_STORE.get(job_id)
    if job is None:
        return
    lock = _account_lock(job.data.get("account", 1))
    job.log(f"Job {job_id} antre (menunggu akun {job.data.get('account')})...")
    lock.acquire()
    # _run_job_worker me-release lock di finally-nya sendiri.
    _run_job_worker(job_id, character, poses, backgrounds, headless, acc, reuse_existing, resume_skipped, engine)


@app.post("/api/queue", dependencies=[Depends(require_key)])
def api_queue(items: List[RunRequest]):
    """Batch: enqueue N karakter sekaligus. Tiap job menunggu lock akunnya (berurutan)."""
    if not items:
        raise HTTPException(400, "items kosong")
    if len(items) > 20:
        raise HTTPException(400, "maks 20 item per antrian")
    job_ids: List[str] = []
    for req in items:
        try:
            character_d, poses_d, bgs, acc = _validate_run_payload(req)
        except HTTPException as e:
            raise HTTPException(400, f"Item {len(job_ids)+1} invalid: {e.detail}")
        label = (req.character.npc_code or req.character.name or "char").strip().replace(" ", "_") or "char"
        job = JOB_STORE.create(account=req.account or 1, label=label)
        job.set(npc_code=req.character.npc_code or "", status="queued", total=len(req.poses) + len(req.backgrounds))
        resume_skipped: set = set()
        if req.resume_job_id:
            prev = JOB_STORE.get(req.resume_job_id)
            if prev:
                for s in prev.snapshot().get("steps", []):
                    if s.get("state") == "done":
                        try:
                            resume_skipped.add((s.get("kind"), int(s.get("index"))))
                        except Exception:
                            pass
        _write_job_payload(job, _job_payload_dict(
            character_d, poses_d, bgs, req.account or 1, req.headless,
            req.browser or "", bool(req.reuse_existing), req.folder_path, ""))
        t = threading.Thread(
            target=_run_job_worker_blocking,
            args=(job.id, character_d, poses_d, bgs, req.headless, dict(acc), bool(req.reuse_existing), resume_skipped, req.browser or ""),
            daemon=True,
        )
        t.start()
        job_ids.append(job.id)
    return {"ok": True, "job_ids": job_ids, "count": len(job_ids)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=True,
    )
