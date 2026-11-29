"""Session browser: launch context, Cloudflare handling, cookies, stealth."""
import os
import time
from pathlib import Path

BASE_URL = os.getenv("ANIMEIN_BASE", "https://teman.animein.net")
CHAR_URL = f"{BASE_URL}/ai/karakter"
LOGIN_URL = f"{BASE_URL}/login"


def _shot(page, path: str):
    try:
        page.screenshot(path=path)
    except Exception:
        pass


CF_MARKERS = (
    "just a moment",
    "verifying you are human",
    "performance and security by cloudflare",
    "verifikasi bahwa anda adalah manusia",
    "melakukan verifikasi keamanan",
    "verifikasi keamanan",
    "adalah manusia",
    "bukan bot",
    "bot jahat",
    "performa dan keamanan dari",
)


def _is_cf_challenge(page) -> bool:
    try:
        title = (page.title() or "").lower()
        if "just a moment" in title or "tunggu sebentar" in title:
            return True
    except Exception:
        pass
    try:
        body = page.locator("body").first.inner_text(timeout=3000).lower()
        return any(m in body for m in CF_MARKERS)
    except Exception:
        return False


def _wait_idle(page, timeout: int = 15000):
    for state in ("domcontentloaded", "networkidle"):
        try:
            page.wait_for_load_state(state, timeout=timeout)
            if state == "networkidle":
                return
        except Exception:
            if state == "domcontentloaded":
                return
            continue


def _wait_for_challenge_cleared(page, run_dir: str, emit, timeout_s: int = 300, require_app: bool = True,
                                is_cancelled=None) -> bool:
    _shot(page, os.path.join(run_dir, "00_cloudflare_challenge.png"))
    emit("[!] Challenge Cloudflare terdeteksi (verifikasi manusia otomatis).")
    emit("[!] Jangan tutup halaman — ditunggu ±5 menit, kadang lolos sendiri. "
         "Kalau tetap stuck: (1) install google-chrome asli, atau (2) export cookie "
         "dari browser normal via ekstensi Cookie-Editor → simpan sebagai "
         "<profile>/cf_cookies.json lalu ulangi upload.")
    waited = 0
    step = 2
    while waited < timeout_s:
        try:
            if is_cancelled and is_cancelled():
                emit("[!] Batal diminta saat menunggu verifikasi — berhenti.")
                return False
        except Exception:
            pass
        time.sleep(step)
        waited += step
        try:
            if not _is_cf_challenge(page):
                if not require_app:
                    time.sleep(3)
                    if not _is_cf_challenge(page):
                        emit(f"[+] Verifikasi lolos setelah ±{waited} dtk. Lanjut otomatis...")
                        return True
                else:
                    app_visible = (
                        page.locator("button:has-text('Add Karakter')").count() > 0
                        or page.locator("input[type='password']").count() > 0
                        or page.locator("table tbody tr").count() > 0
                        or "/ai/karakter" in (page.url or "")
                    )
                    if app_visible:
                        emit(f"[+] Verifikasi lolos setelah ±{waited} dtk. Lanjut otomatis...")
                        return True
        except Exception:
            pass
        if waited % 20 == 0:
            emit(f"[...] masih menunggu verifikasi Cloudflare ({waited}/{timeout_s} dtk)...")
    _shot(page, os.path.join(run_dir, "00_cloudflare_timeout.png"))
    return False


STEALTH_JS = r"""
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
if (!window.chrome) {
  Object.defineProperty(window, 'chrome', { value: { runtime: {} }, configurable: true });
}
Object.defineProperty(navigator, 'plugins', {
  get: () => [1, 2, 3, 4, 5].map((_, i) => ({
    name: `Plugin ${i}`, filename: `plugin${i}.so`, description: '', version: '1.0',
  })),
});
Object.defineProperty(navigator, 'languages', { get: () => ['id-ID', 'id', 'en-US', 'en'] });
if (window.Notification && Notification.permission === 'default') {
  try {
    Object.defineProperty(Notification, 'permission', { get: () => 'denied' });
  } catch (e) {}
}
const _qp = window.navigator.permissions && window.navigator.permissions.query;
if (_qp) {
  window.navigator.permissions.query = (p) =>
    p && p.name === 'notifications'
      ? Promise.resolve({ state: Notification.permission })
      : _qp(p);
}
"""

STEALTH_FIREFOX_JS = r"""
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
try {
  Object.defineProperty(navigator, 'languages', { get: () => ['id-ID', 'id', 'en-US', 'en'] });
} catch (e) {}
if (window.Notification && Notification.permission === 'default') {
  try {
    Object.defineProperty(Notification, 'permission', { get: () => 'denied' });
  } catch (e) {}
}
"""


def _import_cf_cookies(ctx, profile_dir: str, emit):
    import json as _json
    candidates = [
        os.path.join(profile_dir, "cf_cookies.json"),
        os.getenv("CF_COOKIES_FILE", ""),
    ]
    for path in candidates:
        if not path or not os.path.exists(path):
            continue
        try:
            data = _json.loads(Path(path).read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else data.get("cookies", [])
            norm = []
            for c in items:
                if not isinstance(c, dict) or not c.get("name"):
                    continue
                entry = {"name": c["name"], "value": str(c.get("value", "")),
                         "path": c.get("path") or "/"}
                if c.get("domain"):
                    entry["domain"] = str(c["domain"]).lstrip(".")
                else:
                    entry["url"] = "https://teman.animein.net"
                if c.get("expirationDate"):
                    try:
                        entry["expires"] = int(float(c["expirationDate"]))
                    except Exception:
                        pass
                if isinstance(c.get("httpOnly"), bool):
                    entry["httpOnly"] = c["httpOnly"]
                if isinstance(c.get("secure"), bool):
                    entry["secure"] = c["secure"]
                ss = (c.get("sameSite") or "").lower()
                entry["sameSite"] = {
                    "no_restriction": "None", "none": "None",
                    "lax": "Lax", "strict": "Strict",
                }.get(ss, "Lax")
                norm.append(entry)
            if not norm:
                emit(f"[!] Tidak ada cookie valid di {path}")
                return
            try:
                ctx.clear_cookies()
            except Exception:
                pass
            ok, fail = 0, 0
            for entry in norm:
                try:
                    ctx.add_cookies([entry])
                    ok += 1
                except Exception:
                    fail += 1
            if ok:
                emit(f"[+] {ok} cookie diimpor dari {path}" + (f" ({fail} gagal)" if fail else ""))
            else:
                emit(f"[!] {fail} cookie di {path} tidak valid, dilewati")
            return
        except Exception as e:
            emit(f"[!] Gagal impor cookie {path}: {e}")


REAL_CHROME = os.path.expanduser(os.getenv(
    "CHROME_EXECUTABLE", "~/.cache/chrome-for-testing/chrome-linux64/chrome"))


def _browser_engine(explicit: str = "") -> str:
    eng = (explicit or os.getenv("BROWSER_ENGINE", "chromium")).strip().lower()
    return "firefox" if eng.startswith("fire") else "chromium"


def _launch_context(pw, profile_dir: str, headless: bool, engine: str = ""):
    if _browser_engine(engine) == "firefox":
        return _launch_firefox_context(pw, profile_dir, headless)
def _launch_chromium_context(pw, profile_dir: str, headless: bool):
    base = dict(
        user_data_dir=profile_dir,
        headless=headless,
        viewport={"width": 1366, "height": 850},
        slow_mo=250,
        locale="id-ID",
        timezone_id="Asia/Jakarta",
        ignore_default_args=["--enable-automation"],
    )
    ua_chromium = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    attempts = []
    if os.path.exists(REAL_CHROME):
        attempts.append(dict(base, executable_path=REAL_CHROME, chromium_sandbox=True))
        attempts.append(dict(base, executable_path=REAL_CHROME))
    attempts += [
        dict(base, channel="chrome", chromium_sandbox=True, user_agent=ua_chromium),
        dict(base, chromium_sandbox=True, user_agent=ua_chromium),
        dict(base, channel="chrome", user_agent=ua_chromium),
        dict(base, user_agent=ua_chromium),
    ]
    last = None
    for kw in attempts:
        try:
            return pw.chromium.launch_persistent_context(**kw)
        except Exception as e:
            last = e
    raise RuntimeError(f"Browser gagal diluncurkan: {last}")


def _launch_firefox_context(pw, profile_dir: str, headless: bool):
    """Firefox persistent context (Playwright). Tanpa sandbox/chrome-args,
    tanpa user-agent palsu — biarkan UA Firefox asli agar tidak dicurigai."""
    base = dict(
        user_data_dir=profile_dir,
        headless=headless,
        viewport={"width": 1366, "height": 850},
        slow_mo=250,
        locale="id-ID",
        timezone_id="Asia/Jakarta",
    )
    try:
        return pw.firefox.launch_persistent_context(**base)
    except TypeError:
        # Playwright lama: timezone_id mungkin tidak didukung Firefox
        base.pop("timezone_id", None)
        return pw.firefox.launch_persistent_context(**base)


def _free_profile_lock(profile_dir: str, emit):
    import subprocess
    try:
        out = subprocess.run(["ps", "-eo", "args"], capture_output=True,
                             text=True, timeout=10).stdout
        lines = out.splitlines()
        chrome_in_use = any(("user-data-dir=" + profile_dir in line or profile_dir in line)
                            and "chrome" in line.lower() for line in lines)
        ff_in_use = any(profile_dir in line and "firefox" in line.lower() for line in lines)
        if chrome_in_use or ff_in_use:
            emit("[!] Profile sedang dipakai jendela browser lain — tutup dulu jendela itu lalu ulangi.")
            return
        for name in ("SingletonSocket", "SingletonLock", "SingletonCookie",
                     "lock.symlink", "parent.lock", ".parentlock"):
            try:
                os.unlink(os.path.join(profile_dir, name))
            except OSError:
                pass
    except Exception:
        pass
