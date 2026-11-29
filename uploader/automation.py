"""Otomasi upload 1 karakter ke teman.animein.net pakai Playwright persistent context."""
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

# Dipisah Fase 2: session (browser/CF) + direct (POST langsung).
# Re-export agar import lama `from uploader.automation import X` tetap jalan.
from uploader.direct import _ajax_save, _datatable_find, _direct_post
from uploader.session import (
    BASE_URL,
    CHAR_URL,
    LOGIN_URL,
    STEALTH_JS,
    STEALTH_FIREFOX_JS,
    _browser_engine,
    _free_profile_lock,
    _import_cf_cookies,
    _is_cf_challenge,
    _launch_context,
    _shot,
    _wait_for_challenge_cleared,
    _wait_idle,
)


def run_single_character(
    character: dict,
    poses: List[dict],
    backgrounds: List[dict],
    run_dir: str,
    headless: bool = False,
    log: Optional[Callable[[str], None]] = None,
    username: str = "",
    password: str = "",
    profile_dir: str = "",
    should_cancel: Optional[Callable[[], bool]] = None,
    on_step: Optional[Callable[[str, int, str, str], None]] = None,
    on_npc_id: Optional[Callable[[str], None]] = None,
    reuse_existing: bool = False,
    resume_skipped: Optional[set] = None,
    engine: str = "",
) -> dict:
    from playwright.sync_api import sync_playwright

    user = username or os.getenv("ANIMEIN_USER", "")
    pwd = password or os.getenv("ANIMEIN_PASS", "")
    profile_dir = profile_dir or os.getenv("BROWSER_PROFILE_DIR", "./browser_profile")
    engine = _browser_engine(engine)
    Path(run_dir).mkdir(parents=True, exist_ok=True)
    Path(profile_dir).mkdir(parents=True, exist_ok=True)

    logs: List[str] = []

    def emit(msg: str):
        logs.append(msg)
        if log:
            try:
                log(msg)
            except Exception:
                pass
        print(msg, flush=True)

    def cancelled() -> bool:
        try:
            return bool(should_cancel and should_cancel())
        except Exception:
            return False

    def mark(kind: str, idx: int, name: str, state: str):
        if on_step:
            try:
                on_step(kind, idx, name, state)
            except Exception:
                pass

    resume_skipped = resume_skipped or set()

    with sync_playwright() as pw:
        _free_profile_lock(profile_dir, emit)
        ctx = _launch_context(pw, profile_dir, headless, engine)
        emit(f"[*] Browser engine: {engine}")
        try:
            ctx.add_init_script(STEALTH_FIREFOX_JS if engine == "firefox" else STEALTH_JS)
        except Exception:
            pass
        _import_cf_cookies(ctx, profile_dir, emit)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            # --- 1. Login / pastikan session ---
            # NOTE: pakai domcontentloaded + timeout 60 dtk. networkidle TIDAK
            # cocok di sini karena halaman challenge Cloudflare melakukan
            # polling terus-menerus sehingga network tidak pernah idle.
            emit(f"[*] Buka {CHAR_URL}")
            page.goto(CHAR_URL, wait_until="domcontentloaded", timeout=60000)
            _wait_idle(page)
            time.sleep(1)

            if _is_cf_challenge(page):
                ok = _wait_for_challenge_cleared(page, run_dir, emit, is_cancelled=cancelled)
                if not ok:
                    raise RuntimeError(
                        "Cloudflare 'Verifying you are human' tidak selesai dalam 5 menit. "
                        "Selesaikan verifikasi manual di jendela browser lalu ulangi upload "
                        "(clearance tersimpan di profile browser, percobaan berikutnya biasanya lolos)."
                    )
                _wait_idle(page)

            need_login = page.locator("input[type='password']").count() > 0
            if need_login:
                if not user or not pwd:
                    raise RuntimeError("Belum login dan ANIMEIN_USER/ANIMEIN_PASS kosong di .env")
                emit("[*] Isi kredensial login...")
                page.locator("input[type='text'], input[name='username'], input[name='email']").first.fill(user)
                page.locator("input[type='password'], input[name='password']").first.fill(pwd)
                page.locator("button[type='submit'], button:has-text('Login')").first.click()
                _wait_idle(page, timeout=30000)
                time.sleep(2)
                if _is_cf_challenge(page):
                    ok = _wait_for_challenge_cleared(page, run_dir, emit, is_cancelled=cancelled)
                    if not ok:
                        raise RuntimeError("Challenge Cloudflare muncul lagi setelah login dan tidak selesai dalam 5 menit.")
                if "/ai/karakter" not in page.url:
                    page.goto(CHAR_URL, wait_until="domcontentloaded", timeout=60000)
                    _wait_idle(page)
            # Verifikasi ganda: challenge hilang DAN elemen app terlihat.
            # Mencegah kasus "Session OK" palsu saat masih di halaman challenge.
            if _is_cf_challenge(page):
                ok = _wait_for_challenge_cleared(page, run_dir, emit, is_cancelled=cancelled)
                if not ok:
                    raise RuntimeError("Masih di halaman verifikasi Cloudflare setelah 5 menit. Selesaikan manual lalu ulangi.")
            # Gagal login terdeteksi eksplisit: masih di /login + ada kolom password
            # (sebelumnya lolos sebagai "Session OK" palsu via `or need_login`).
            if ("/login" in (page.url or "")
                    and page.locator("input[type='password']").count() > 0):
                _shot(page, os.path.join(run_dir, "00_login_gagal.png"))
                raise RuntimeError(
                    "Login gagal — masih di halaman login setelah isi kredensial. "
                    "Cek ANIMEIN_USER/ANIMEIN_PASS di .env, lalu ulangi.")
            has_app = (
                page.locator("button:has-text('Add Karakter')").count() > 0
                or page.locator("table").count() > 0
            )
            if not has_app:
                # Halaman app (tabel via AJAX) bisa butuh beberapa detik untuk
                # render setelah challenge lolos — beri masa tenggang, sambil
                # tetap mengawasi kalau challenge muncul lagi.
                for _ in range(7):
                    time.sleep(2)
                    if _is_cf_challenge(page):
                        ok = _wait_for_challenge_cleared(page, run_dir, emit, is_cancelled=cancelled)
                        if not ok:
                            raise RuntimeError("Masih di halaman verifikasi Cloudflare setelah 5 menit. Selesaikan manual lalu ulangi.")
                        _wait_idle(page)
                    has_app = (
                        page.locator("button:has-text('Add Karakter')").count() > 0
                        or page.locator("table").count() > 0
                        or page.locator("input[type='password']").count() > 0
                    )
                    if has_app:
                        break
            if not has_app:
                _shot(page, os.path.join(run_dir, "00_unexpected_page.png"))
                raise RuntimeError(
                    f"Halaman app tidak terdeteksi (URL: {page.url}). "
                    "Kemungkinan masih challenge/belum login. Lihat screenshot 00_unexpected_page.png."
                )
            emit(f"[+] Session OK. URL: {page.url}")
            _shot(page, os.path.join(run_dir, "01_karakter_page.png"))

            npc_code = (character.get("npc_code", "") or "").strip()
            npc_id = None
            # Pre-check duplikat via datatable langsung (tanpa andalkan tabel UI).
            if npc_code:
                try:
                    existing = _datatable_find(ctx, npc_code)
                except Exception:
                    existing = None
                if existing and existing.get("id"):
                    if reuse_existing:
                        npc_id = str(existing.get("id"))
                        emit(f"[+] npc_code sudah ada, pakai ulang id={npc_id} (reuse_existing).")
                        if on_npc_id:
                            try:
                                on_npc_id(str(npc_id))
                            except Exception:
                                pass
                    else:
                        raise RuntimeError(
                            f"npc_code '{npc_code}' sudah ada (id={existing.get('id')}). "
                            "Aktifkan reuse_existing untuk pakai karakter existing, atau ganti NPC Code."
                        )

            # --- 2. Add Karakter (modal #modal-npc / form #formNpc) ---
            if npc_id is None:
                emit(f"[*] Tambah karakter: {character.get('full_name')}")
                page.locator("button:has-text('Add Karakter')").first.click()
                page.locator("#modal-npc").wait_for(state="visible", timeout=15000)
                time.sleep(0.5)
                _shot(page, os.path.join(run_dir, "02_modal_add_karakter.png"))
                modal = page.locator("#modal-npc")

                modal.locator("input[name='name']").first.fill(character.get("name", ""))
                modal.locator("input[name='name_full']").first.fill(character.get("full_name", ""))
                try:
                    modal.locator("input[name='npc_code']").first.fill(character.get("npc_code", ""))
                except Exception:
                    pass
                try:
                    modal.locator("select[name='key_status']").first.select_option(character.get("status", "inactive") or "inactive")
                except Exception:
                    pass
                avatar = character.get("avatar_path", "")
                if avatar and os.path.exists(avatar):
                    modal.locator("input[name='npc_image'], input[type='file']").first.set_input_files(avatar)
                    emit(f"    avatar: {os.path.basename(avatar)}")
                modal.locator("textarea[name='personality']").first.fill(character.get("personality", ""))
                modal.locator("textarea[name='speaking_style']").first.fill(character.get("speaking_style", ""))
                modal.locator("textarea[name='world_context']").first.fill(character.get("world_context", ""))
                _shot(page, os.path.join(run_dir, "03_modal_filled.png"))
                res, post_url = _ajax_save(page, "#modal-npc", "save_npc", run_dir, "karakter", emit)
                npc_id = None
                if res == "blocked":
                    emit("[!] POST AJAX ditolak 403 — coba simpan langsung (koneksi terpisah)...")
                    ok, msg, data = _direct_post(page, ctx, "#modal-npc", post_url, "npc_image", avatar, emit)
                    if not ok:
                        raise RuntimeError(f"Simpan karakter gagal: {msg}")
                    emit(f"[+] Simpan langsung sukses ({msg}).")
                    npc_id = data.get("id")
                elif res != "ok":
                    raise RuntimeError(f"Simpan karakter gagal ({res}). Cek screenshot 04_after_char_saved.")
                _wait_idle(page)
                _shot(page, os.path.join(run_dir, "04_after_char_saved.png"))
                # ID karakter: dari respons save, atau cari via datatable langsung
                # (tabel UI tidak bisa diandalkan — AJAX-nya diblok di browser otomasi).
                if not npc_id:
                    row = _datatable_find(ctx, character.get("npc_code", ""))
                    npc_id = (row or {}).get("id")
                if not npc_id:
                    raise RuntimeError(
                        "Karakter tersimpan tapi ID-nya tidak ditemukan di tabel. "
                        "JANGAN ulangi (risiko duplikat) — cek tabel manual dulu.")
                emit(f"[+] Karakter tersimpan (id={npc_id}).")
                if on_npc_id:
                    try:
                        on_npc_id(str(npc_id))
                    except Exception:
                        pass
                try:
                    page.locator("#modal-npc").locator("button:has-text('Close')").first.click()
                    time.sleep(1)
                except Exception:
                    pass

            # --- 3. Pose: kirim langsung, tanpa modal browser ---
            # (Modal list + AJAX tabel diblok di browser otomasi; ID karakter
            # sudah didapat dari respons save / datatable.)
            if poses:
                emit(f"[*] Upload {len(poses)} pose...")
                for i, p in enumerate(poses, 1):
                    if cancelled():
                        raise RuntimeError("Job dibatalkan user.")
                    pname = p.get("name", f"pose-{i}")
                    if ("pose", i) in resume_skipped:
                        emit(f"    [=] pose {i}/{len(poses)}: {pname} — sudah done, dilewati (resume).")
                        mark("pose", i, pname, "done")
                        continue
                    fp = p.get("file", p.get("image_path", ""))
                    if not fp or not os.path.exists(fp):
                        emit(f"    [!] skip pose {pname}: file hilang")
                        mark("pose", i, pname, "skipped")
                        continue
                    emit(f"    pose {i}/{len(poses)}: {pname}")
                    mark("pose", i, pname, "running")
                    fields = {"id": "", "id_manra_npc": str(npc_id),
                              "name": pname, "key_status": "active"}
                    ok, msg, _ = _direct_post(
                        page, ctx, None, BASE_URL + "/ai/karakter/save_pose",
                        "pose_image", fp, emit, fields_override=fields)
                    if not ok:
                        if "sudah ada" in msg.lower():
                            emit(f"    [=] pose {pname} sudah ada di server — dilewati, lanjut.")
                            mark("pose", i, pname, "done")
                            time.sleep(1)
                            continue
                        mark("pose", i, pname, "failed")
                        raise RuntimeError(f"Simpan pose {pname} gagal: {msg}")
                    emit(f"    [+] pose tersimpan.")
                    mark("pose", i, pname, "done")
                    time.sleep(1)
                emit("[+] Pose selesai.")

            # --- 4. Background/Map: kirim langsung, tanpa modal browser ---
            if backgrounds:
                emit(f"[*] Upload {len(backgrounds)} background...")
                for i, bg in enumerate(backgrounds, 1):
                    if cancelled():
                        raise RuntimeError("Job dibatalkan user.")
                    bname = bg.get("name", f"bg-{i}")
                    if ("bg", i) in resume_skipped:
                        emit(f"    [=] bg {i}/{len(backgrounds)}: {bname} — sudah done, dilewati (resume).")
                        mark("bg", i, bname, "done")
                        continue
                    fp = bg.get("file", bg.get("image_path", ""))
                    if not fp or not os.path.exists(fp):
                        emit(f"    [!] skip bg {bname}: file hilang")
                        mark("bg", i, bname, "skipped")
                        continue
                    emit(f"    bg {i}/{len(backgrounds)}: {bname} ({bg.get('time_slot')})")
                    mark("bg", i, bname, "running")
                    ev = bg.get("event_json", "{}")
                    if isinstance(ev, (dict, list)):
                        ev = json.dumps(ev, ensure_ascii=False, indent=2)
                    fields = {"id": "", "id_manra_npc": str(npc_id), "sequence": str(i),
                              "name": bg.get("name", f"bg-{i}"),
                              "time_slot": bg.get("time_slot", "SIANG"),
                              "key_status": "active",
                              "description": bg.get("description", ""),
                              "event_json": ev}
                    ok, msg, _ = _direct_post(
                        page, ctx, None, BASE_URL + "/ai/karakter/save_map",
                        "map_image", fp, emit, fields_override=fields)
                    if not ok:
                        if "sudah ada" in msg.lower():
                            emit(f"    [=] map {bname} sudah ada di server — dilewati, lanjut.")
                            mark("bg", i, bname, "done")
                            time.sleep(1)
                            continue
                        mark("bg", i, bname, "failed")
                        raise RuntimeError(f"Simpan map {bname} gagal: {msg}")
                    emit(f"    [+] map tersimpan.")
                    mark("bg", i, bname, "done")
                    time.sleep(1)
                emit("[+] Background selesai.")

            _shot(page, os.path.join(run_dir, "09_final.png"))
            # simpan ringkasan
            summary = {
                "character": character,
                "poses": poses,
                "backgrounds": backgrounds,
                "finished_at": datetime.now().isoformat(),
                "url": page.url,
            }
            with open(os.path.join(run_dir, "result.json"), "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2, ensure_ascii=False)
            emit("[+] SELESAI 1 karakter.")
            return {"ok": True, "logs": logs}
        finally:
            ctx.close()
