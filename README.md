# Animein Uploader (baru)

UI lokal FastAPI + HTML polos untuk upload **1 karakter 1x jalan** ke `https://teman.animein.net/ai/karakter`.
Browser persistent — login cukup sekali.

## Struktur folder karakter yang didukung
```
nama_karakter/
  avatar.png|jpg      <- gambar di root = avatar
  p/                  <- pose (idle.png, smile.png, ...)
  b/                  <- background (bg1.jpg, ...)
```

## Jalan
```bash
cd /home/archara/Documents/kodingan/Gabut/animein-uploader
cp .env.example .env   # isi ANIMEIN_USER / ANIMEIN_PASS
pip install -r requirements.txt
playwright install chromium
python -m uvicorn app:app --host 127.0.0.1 --port 8000
# buka http://127.0.0.1:8000
```

## Alur pakai
1. Isi folder karakter (atau Browse → Masuk → dobel-klik folder → Pakai folder ini, otomatis scan).
2. **Isi manual dulu di bagian 1: Name, Full Name, Anime/Sumber** — ketiganya tidak akan diubah Generate.
3. Cek pose (rename bila perlu).
4. Atur waktu background: isi `Urutan cepat` misal `PAGI,SIANG,SORE,MALAM` → Terapkan → ubah manual via dropdown bila perlu.
5. Klik **✨ Generate** — NPC Code = nama folder karakter terakhir apa adanya (mis. `chtholly_sukasuka_shuumatsu_nani`; Scan juga otomatis mengisinya); profil karakter mengikuti template: Personality 8–12 sifat dipisah koma, Speaking Style 2–4 kalimat, World Context 2–3 kalimat (full Indonesia, sesuai anime yang diinput); tiap gambar background di-scan via vision (nama lokasi tanpa kata waktu, deskripsi 2–4 kalimat, event JSON `lv_0`–`lv_5` × tepat 5 event = 30 per background). Butuh ±1–2 menit untuk 8 background. Klik ringkasan **event JSON** di tiap kartu untuk melihat/mengedit (divalidasi ketat 6 level × 5 saat Upload; invalid → upload DIBATALKAN dengan pesan jelas, tanpa data generik). **Salin prompt** bila ingin generate manual.
6. Pilih **akun upload** (Akun 1/2) → Upload 1 Karakter.
7. Lihat log + screenshot di `runs/`.

## Multi-akun
Tambahkan di `.env`:
```
ANIMEIN_USER2=akun_kedua
ANIMEIN_PASS2=...
```
Tiap akun memakai profile browser terpisah (`browser_profile/` dan `browser_profile_2/`), jadi login cukup sekali per akun.

## Auto-generate via 9Router (WAJIB)
Generate 100% memakai 9Router — pastikan `9router` jalan (endpoint `http://localhost:20128/v1`), lalu isi di `.env`:
```
NINEROUTER_BASE_URL=http://localhost:20128/v1
NINEROUTER_API_KEY=<key dari dashboard 9Router>
NINEROUTER_MODEL=google/gemini-2.5-flash
```
9Router mati / key salah → Generate gagal dengan pesan error eksplisit (tidak ada fallback).

Satu request run = satu karakter. Upload jalan sebagai async job (202 + poll `/api/jobs/{id}`), bisa Batal dan Resume. Lock per-akun (Akun 1 dan 2 bisa jalan bareng).

## Job async, resume, antrian
```
POST /api/run   -> {job_id} (202-ish, langsung kembali)
GET  /api/jobs/{id}        (poll tiap 1.5 dtk: status/logs/steps)
POST /api/jobs/{id}/cancel
POST /api/queue  body: [RunRequest, ...] -> {job_ids} (batch berurutan per-akun)
GET  /api/runs / GET /api/health
```
- Pre-check duplikat `npc_code` via datatable sebelum save. Bila sudah ada: 409/gagal jelas, atau centang `reuse bila npc_code ada` untuk pakai karakter existing.
- `sequence` background kini 1..N (bukan 0 semua).
- Resume: isi `resume job_id` lalu Upload — langkah `done` dilewati.
- UI: progress `done/total`, Batal, `+ Antrian` / `Proses Antrian` (tersimpan di localStorage).
- Tiap job menyimpan `payload.json` (karakter + pose + data map: nama, waktu, event JSON) di foldernya. Job gagal bisa diulangi tanpa Generate via `POST /api/jobs/{id}/requeue` atau tombol **Ulangi** di panel Riwayat (reuse otomatis).
## Keamanan (Fase 0)
- `ALLOWED_ROOTS` (koma-dipisah, default BASE_DIR + HOME). `browse/thumb/scan/run` di luar itu → 403.
- `APP_API_KEY`: bila diisi, `/api/*` wajib `X-API-Key` atau `?api_key=` (input di header UI).
- `THUMB_MAX_BYTES` (default 20MB), thumb `?w=` resize + cache.
- Error server detail masuk `runs/error.log`, client dapat pesan generik.
- Jangan commit `.env` / `browser_profile*/` / `runs/` (sudah di `.gitignore`). Putar kredensial bila pernah terekspos.

## Env baru
```
APP_API_KEY=
ALLOWED_ROOTS=
THUMB_MAX_BYTES=20971520
RUNS_KEEP_DAYS=30
```
