"""Direct POST via curl_cffi + datatable lookup (hindari 403 XHR otomasi)."""
import os
import re
import time

from uploader.session import BASE_URL, CHAR_URL, _shot


def _csrf_field_from_page(page):
    """Ambil (nama_field, hash) CSRF dari halaman app (var csrfName/csrfHash).

    Server (CodeIgniter) menolak semua POST save_* tanpa token ini (403).
    Fallback nama default bila halaman tidak terbaca.
    """
    try:
        html = page.content() if page is not None else ""
    except Exception:
        html = ""
    m = re.search(r'var\s+csrfName\s*=\s*"([^"]+)"', html or "")
    name = m.group(1) if m else "animein_csrf"
    m2 = re.search(r'var\s+csrfHash\s*=\s*"([^"]+)"', html or "")
    return name, (m2.group(1) if m2 else "")


def _ctx_csrf_cookie(ctx):
    """(nama_cookie, nilai) CSRF dari cookie browser. Nilai cookie == token valid."""
    try:
        for c in (ctx.cookies() if ctx is not None else []):
            nm = c.get("name") or ""
            if "csrf" in nm.lower():
                return nm, c.get("value") or ""
    except Exception:
        pass
    return "", ""


def _save_resp_error(resp) -> str:
    """Ambil pesan error dari body respons save (200 + {"error":true}).
    Return "" bila sukses / body bukan JSON error."""
    try:
        body = resp.json()
    except Exception:
        return ""
    if isinstance(body, dict) and body.get("error"):
        msg = body.get("message") or json_body_snippet(body)
        return str(msg)[:200]
    return ""


def json_body_snippet(body: dict) -> str:
    import json as _json
    try:
        return _json.dumps(body, ensure_ascii=False)[:200]
    except Exception:
        return "respons error tanpa pesan"


def _ajax_save(page, form_sel: str, url_part: str, run_dir: str, tag: str, emit, timeout_s: int = 120):
    form = page.locator(form_sel)
    pred = lambda r: url_part in r.url and r.request.method == "POST"
    try:
        with page.expect_response(pred, timeout=timeout_s * 1000) as resp_info:
            form.locator("button[type='submit'], button:has-text('Save')").first.click()
            try:
                popup = page.locator(".swal2-popup").first
                popup.wait_for(state="visible", timeout=12000)
                btn = popup.locator("button").filter(
                    has_text=re.compile(r"SIMPAN", re.I)).first
                if btn.count() == 0:
                    btn = popup.locator("button.swal2-confirm").first
                if btn.count() > 0 and btn.is_visible():
                    emit(f"    konfirmasi {tag}: klik SIMPAN")
                    btn.click()
            except Exception:
                pass
        resp = resp_info.value
    except Exception as e:
        _shot(page, os.path.join(run_dir, f"{tag}_save_timeout.png"))
        emit(f"[!] Save {tag}: tidak ada respons POST ({e}).")
        return "failed", ""
    url = resp.url
    try:
        status = resp.status
    except Exception:
        status = 0
    emit(f"    POST {url_part} -> HTTP {status}")
    if status == 403:
        return "blocked", url
    if status < 200 or status >= 300:
        return "failed", url
    # Server kadang membalas 200 + {"error":true,...} (mis. name sudah dipakai
    # baris terhapus) — itu GAGAL, bukan ok. Tanpa cek ini, flow lanjut dengan
    # ID fiktif lalu pose/map yatim.
    msg = _save_resp_error(resp)
    if msg:
        emit(f"    server menolak simpan {tag}: {msg}")
        return "failed", url
    try:
        ok_popup = page.locator(".swal2-popup").first
        ok_popup.wait_for(state="visible", timeout=30000)
        ob = ok_popup.locator("button").filter(
            has_text=re.compile(r"^\s*(OK|OKE|TUTUP|CLOSE)\s*$", re.I)).first
        if ob.count() == 0:
            ob = ok_popup.locator("button.swal2-confirm").first
        if ob.count() > 0:
            ob.click()
            time.sleep(1)
    except Exception:
        pass
    try:
        page.locator(form_sel).wait_for(state="hidden", timeout=15000)
    except Exception:
        pass
    return "ok", url


def _direct_post(page, ctx, form_sel, action_url, file_field, file_path, emit,
                 fields_override=None, timeout_s=90):
    import mimetypes
    from curl_cffi import CurlMime
    from curl_cffi import requests as _rq
    if not action_url:
        return False, "URL save tidak diketahui", {}
    if fields_override is not None:
        fields = dict(fields_override)
    else:
        try:
            fields = page.evaluate("""sel => {
              const src = document.querySelector(sel);
              if (!src) return null;
              const out = {};
              src.querySelectorAll('input, textarea, select').forEach(el => {
                if (!el.name || el.type === 'file' || el.disabled) return;
                if (el.type === 'checkbox' || el.type === 'radio') { if (el.checked) out[el.name] = el.value; }
                else out[el.name] = el.value;
              });
              return out;
            }""", form_sel)
        except Exception as e:
            return False, f"gagal membaca field form: {e}", {}
        if not fields:
            return False, "form tidak ditemukan di halaman", {}
    try:
        sess = _rq.Session(impersonate="chrome131", timeout=timeout_s)
        sess.headers.update({
            "Referer": CHAR_URL,
            "Origin": BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
        })
        for c in ctx.cookies():
            dom = (c.get("domain") or "").lstrip(".")
            if dom and "animein.net" in dom:
                sess.cookies.set(c["name"], c["value"], domain=dom)
        # CSRF wajib: server menolak POST save_* tanpa token (403). Nilai valid
        # == cookie csrf saat ini; selalu timpa agar tidak memakai token basi
        # dari form (server bisa merotasi tiap sukses POST).
        csrf_name, page_hash = _csrf_field_from_page(page)
        _, csrf_tok = _ctx_csrf_cookie(ctx)
        if csrf_name:
            fields[csrf_name] = csrf_tok or page_hash
        mp = CurlMime()
        if file_field and file_path and os.path.exists(file_path):
            mime, _ = mimetypes.guess_type(file_path)
            mp.addpart(file_field, filename=os.path.basename(file_path),
                       local_path=file_path,
                       content_type=mime or "application/octet-stream")
        try:
            r = sess.post(action_url, multipart=mp, data=fields, timeout=timeout_s)
            if r.status_code >= 500:
                emit(f"[!] Server HTTP {r.status_code}, retry sekali lagi...")
                time.sleep(3)
                r = sess.post(action_url, multipart=mp, data=fields, timeout=timeout_s)
        finally:
            mp.close()
        # Sinkronkan cookie baru (terutama csrf yang dirotasi server tiap sukses
        # POST) kembali ke browser ctx agar request berikutnya memakai token fresh.
        try:
            if ctx is not None:
                cname, _ = _ctx_csrf_cookie(ctx)
                if cname:
                    try:
                        new_val = sess.cookies.get(cname)
                    except Exception:
                        new_val = ""
                    if new_val:
                        ctx.add_cookies([{"name": cname, "value": new_val, "url": BASE_URL}])
        except Exception:
            pass
    except Exception as e:
        return False, f"koneksi langsung gagal: {e}", {}
    if r.status_code == 403:
        return False, "server menolak (403) — kemungkinan sesi/token CSRF bermasalah, coba export ulang cf_cookies.json", {}
    if r.status_code >= 500:
        finfo = "tanpa file"
        try:
            if file_field and file_path and os.path.exists(file_path):
                finfo = f"{file_field}={os.path.getsize(file_path)}b"
        except Exception:
            pass
        fkeys = {k: (len(v) if isinstance(v, str) else v) for k, v in fields.items()}
        emit(f"[!] DEBUG save gagal: fields={fkeys} file={finfo} "
             f"resp={r.status_code} len={len(r.text)}")
    try:
        data = r.json()
    except Exception:
        hint = ""
        if r.status_code == 500 and form_sel and "modal-npc" in form_sel:
            hint = (" Kemungkinan NPC Code ini pernah dipakai lalu dihapus "
                    "(server 500 tanpa pesan). Ganti NPC Code di form "
                    "(mis. 'natsukawa_aika'), lalu ulangi.")
        return False, f"respons tak dikenal (HTTP {r.status_code}): {r.text[:120]}.{hint}", {}
    if isinstance(data, dict) and not data.get("error"):
        return True, data.get("message") or "ok", data
    msg = data.get("message", r.text[:200]) if isinstance(data, dict) else r.text[:200]
    return False, f"server: {msg}", {}


def _datatable_find(ctx, npc_code):
    from curl_cffi import requests as _rq
    try:
        sess = _rq.Session(impersonate="chrome131", timeout=30)
        sess.headers.update({"Referer": CHAR_URL,
                             "X-Requested-With": "XMLHttpRequest"})
        for c in ctx.cookies():
            dom = (c.get("domain") or "").lstrip(".")
            if dom and "animein.net" in dom:
                sess.cookies.set(c["name"], c["value"], domain=dom)
        d = sess.get(BASE_URL + "/ai/karakter/datatable",
                     params={"draw": 1, "start": 0, "length": 1000},
                     timeout=30).json()
        for row in d.get("data", []):
            if (row.get("npc_code") or "") == npc_code:
                return row
    except Exception:
        pass
    return None
