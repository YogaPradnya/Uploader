const $ = (id) => document.getElementById(id);
const logBox = $("log");
function log(m){ logBox.textContent += m + "\n"; logBox.scrollTop = logBox.scrollHeight; }

let SCAN = null;
let curBrowse = "";
const DEFAULT_BROWSE = "/home/archara/Downloads/Aset Animein NPC karakter";

function apiKey(){ try{ return localStorage.getItem("au_api_key") || ""; }catch(e){ return ""; } }
function apiHeaders(extra){
  const h = Object.assign({"Content-Type": "application/json"}, extra || {});
  const k = apiKey();
  if(k) h["X-API-Key"] = k;
  return h;
}
function thumbUrl(path, w){
  let u = "/api/thumb?path=" + encodeURIComponent(path);
  if(w) u += "&w=" + encodeURIComponent(w);
  const k = apiKey();
  if(k) u += "&api_key=" + encodeURIComponent(k);
  return u;
}

let TIME_SLOTS = ["PAGI","SIANG","SORE","MALAM"];
let DEFAULT_ORDER = ["MALAM","MALAM","SORE","SIANG","PAGI","SIANG","SORE","PAGI"];
async function loadSlots(){
  try{
    const r = await fetch("/api/time-slots", {headers: apiHeaders()});
    if(r.ok){
      const j = await r.json();
      if(Array.isArray(j.slots) && j.slots.length) TIME_SLOTS = j.slots;
      if(Array.isArray(j.default_order) && j.default_order.length){
        DEFAULT_ORDER = j.default_order;
        const qo = $("quickOrder");
        if(qo && !qo.dataset.touched) qo.value = DEFAULT_ORDER.join(",");
      }
    }
  }catch(e){}
}

function joinPath(a, b){
  if(!a) return b || "";
  if(!b) return a;
  if(a.endsWith("/")) return a + b.replace(/^\/+/, "");
  return a + "/" + b.replace(/^\/+/, "");
}

async function apiBrowse(path){
  const r = await fetch("/api/browse?path=" + encodeURIComponent(path), {headers: apiHeaders()});
  if(!r.ok) throw new Error("browse HTTP " + r.status);
  return r.json();
}

async function refreshBrowse(path){
  const target = (path || "").trim() || curBrowse || $("folder").value.trim() || DEFAULT_BROWSE;
  $("btnBrowse").disabled = true;
  try{
    const d = await apiBrowse(target);
    curBrowse = d.path;
    $("browsePath").value = d.path;
    const sel = $("dirList");
    sel.innerHTML = "";
    (d.dirs || []).forEach(n => {
      const o = document.createElement("option");
      o.value = n; o.textContent = n;
      sel.appendChild(o);
    });
    sel.dataset.parent = d.parent || "";
    if(d.error){
      log("[browse] " + d.error + " (" + target + ")");
      $("scanInfo").textContent = "Browse: " + d.error;
    } else {
      try{ localStorage.setItem("au_last_browse_v2", d.path); }catch(e){}
      if((d.dirs || []).length === 0) $("scanInfo").textContent = "Folder kosong / tidak ada subfolder di " + d.path;
    }
  }catch(e){
    log("[browse GAGAL] " + e);
    $("scanInfo").textContent = "Browse gagal: " + e;
  }finally{
    $("btnBrowse").disabled = false;
  }
}

$("btnBrowse").onclick = () => refreshBrowse($("browsePath").value || $("folder").value || curBrowse || DEFAULT_BROWSE);
$("btnGoDir").onclick = () => {
  const s = $("dirList");
  if(s.value) refreshBrowse(joinPath(curBrowse, s.value));
};
$("dirList").ondblclick = () => {
  const s = $("dirList");
  if(s.value) refreshBrowse(joinPath(curBrowse, s.value));
};
$("btnUp").onclick = () => {
  const p = $("dirList").dataset.parent;
  if(p) refreshBrowse(p);
};
$("btnUse").onclick = () => {
  if(!curBrowse){ alert("Browse dulu"); return; }
  $("folder").value = curBrowse;
  $("btnScan").click(); // langsung scan biar jelas hasilnya
};
$("browsePath").addEventListener("keydown", (e) => { if(e.key === "Enter") refreshBrowse($("browsePath").value); });
$("folder").addEventListener("keydown", (e) => { if(e.key === "Enter") $("btnScan").click(); });

function baseName(p){ try{ return (p||"").split("/").pop() || p || ""; }catch(e){ return p || ""; } }

function renderPoses(poses){
  const pl = $("poseList"); pl.innerHTML = "";  (poses || []).forEach((p,i) => {
    const d = document.createElement("div"); d.className = "thumb";
    const im = document.createElement("img"); im.loading = "lazy"; im.src = thumbUrl(p.file, 800); im.alt = p.filename || "";
    im.style.cursor = "zoom-in"; im.title = "Klik untuk full-res";
    im.onclick = () => window.open(thumbUrl(p.file), "_blank");
    const meta = document.createElement("div"); meta.className = "meta";
    const title = document.createElement("div"); title.textContent = p.filename || ""; title.title = p.file || "";
    const inp = document.createElement("input"); inp.dataset.i = String(i); inp.className = "pose-name"; inp.value = p.name || "";
    meta.appendChild(title); meta.appendChild(inp);
    d.appendChild(im); d.appendChild(meta);
    pl.appendChild(d);
  });
  scheduleDraft();
}

function renderAvatar(path){
  $("avatarWrap").innerHTML = "";
  if(path){
    const p = document.createElement("p");
    p.textContent = "Avatar: ";
    const sp = document.createElement("span"); sp.className = "apath"; sp.textContent = path;
    p.appendChild(sp);
    const im = document.createElement("img"); im.src = thumbUrl(path, 800); im.alt = "avatar";
    im.style.cursor = "zoom-in"; im.title = "Klik untuk full-res";
    im.onclick = () => window.open(thumbUrl(path), "_blank");
    $("avatarWrap").appendChild(p); $("avatarWrap").appendChild(im);
  } else {
    const i = document.createElement("i"); i.textContent = "avatar tidak ketemu — upload butuh avatar di root folder";
    $("avatarWrap").appendChild(i);
  }
}

function loadQueueItem(idx){
  const q = getQueue();
  const item = q[idx];
  if(!item){ alert("Item antrean tidak ada"); return; }
  const ch = item.character || {};
  SCAN = {
    folder_path: item.folder_path || "",
    folder_name: baseName(item.folder_path) || ch.npc_code || ch.name || "",
    group: "",
    avatar: ch.avatar_path || "",
    poses: (item.poses || []).map(p => ({file: p.file, filename: baseName(p.file), name: p.name})),
    backgrounds: (item.backgrounds || []).map(b => ({file: b.file, filename: b.filename || baseName(b.file), name: b.name || "", time_slot: b.time_slot || "SIANG", description: b.description || "", event_json: b.event_json || "{}"})),
    suggested: null,
  };
  $("folder").value = SCAN.folder_path;
  $("c_name").value = ch.name || "";
  $("c_full").value = ch.full_name || "";
  if(item.ui_anime !== undefined) $("c_anime").value = item.ui_anime || "";
  $("c_npc").value = ch.npc_code || "";
  if($("c_status")) $("c_status").value = ch.status || "inactive";
  $("c_pers").value = ch.personality || "";
  $("c_speak").value = ch.speaking_style || "";
  $("c_world").value = ch.world_context || "";
  try{ if($("c_account")) $("c_account").value = String(item.account || 1); }catch(e){}
  try{ if($("c_browser")) $("c_browser").value = item.browser || ""; }catch(e){}
  try{ if($("headless")) $("headless").checked = !!item.headless; }catch(e){}
  try{ if($("reuseExisting")) $("reuseExisting").checked = !!item.reuse_existing; }catch(e){}
  try{ if($("resumeJob")) $("resumeJob").value = item.resume_job_id || ""; }catch(e){}
  $("scanInfo").textContent = `${SCAN.folder_name} (dari antrean #${idx+1}) — ${SCAN.poses.length} pose, ${SCAN.backgrounds.length} background`;
  $("suggestInfo").textContent = "dimuat dari antrean — nama Map duplikat otomatis _2 lalu Upload / Proses";
  renderAvatar(SCAN.avatar);
  renderPoses(SCAN.poses);
  renderBGs(SCAN.backgrounds);
  log(`[+] antrean #${idx+1} dimuat: ${ch.npc_code || ch.name} (${SCAN.poses.length}p/${SCAN.backgrounds.length}bg) [Akun ${item.account || 1}]`);
  window.scrollTo({top: 0, behavior: "smooth"});
}

$("btnScan").onclick = async () => {
  const fp = $("folder").value.trim();
  if(!fp){ alert("Isi folder dulu"); return; }
  log("[*] scan " + fp);
  $("btnScan").disabled = true;
  try{
    const r = await fetch("/api/scan", {method:"POST", headers: apiHeaders(), body: JSON.stringify({folder_path: fp})});
    if(!r.ok){ log("[!] " + await r.text()); return; }
    SCAN = await r.json();
    SCAN.suggested = null;
    $("scanInfo").textContent = `${SCAN.folder_name} (group: ${SCAN.group||"-"}) — ${SCAN.poses.length} pose, ${SCAN.backgrounds.length} background`;
    $("suggestInfo").textContent = "";
    renderAvatar(SCAN.avatar);
    // NPC = nama folder terakhir (isi otomatis saat scan, Generate pakai yang sama)
    if(!$("c_npc").value) $("c_npc").value = SCAN.folder_name;
    // Name/Full/Anime adalah input manual (bagian 1) — tidak diisi otomatis

    renderPoses(SCAN.poses);

    renderBGs(SCAN.backgrounds.map(b => ({...b, time_slot:"SIANG", description:"", event_json:"{}"})));
    applyQuickOrder();
  }finally{
    $("btnScan").disabled = false;
  }
};

function escapeHtml(s){
  return (s || "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

function eventSummary(evText){
  try{
    const o = JSON.parse(evText || "{}");
    const keys = Object.keys(o).filter(k => /^lv_[0-5]$/.test(k));
    if(keys.length === 0) return "event JSON: kosong";
    let total = 0, ok = keys.length === 6;
    keys.forEach(k => {
      if(!Array.isArray(o[k])){ ok = false; return; }
      total += o[k].length;
      if(o[k].length !== 5) ok = false;
    });
    return `event JSON: lv_0–lv_${keys.length-1} (${total} aksi)` + (ok ? "" : " — TIDAK VALID (harus 6 level × 5)");
  }catch(e){ return "event JSON: TIDAK VALID"; }
}

function isValidEvent(evText){
  try{
    const o = JSON.parse(evText || "");
    if(!o || typeof o !== "object" || Array.isArray(o)) return false;
    for(let li = 0; li <= 5; li++){
      const lv = o["lv_" + li];
      if(!Array.isArray(lv) || lv.length !== 5) return false;
      if(!lv.every(x => String(x).trim())) return false;
    }
    return true;
  }catch(e){ return false; }
}

function renderBGs(bgs){
  SCAN.backgrounds = bgs;
  const gl = $("bgList"); gl.innerHTML = "";
  if(!bgs.length){
    gl.innerHTML = '<i style="font-size:12px;color:#bbb">Tidak ada background di folder b/ — upload jalan tanpa background.</i>';
    return;
  }
  bgs.forEach((b,i) => {
    const d = document.createElement("div"); d.className = "thumb";
    const im = document.createElement("img");
    im.loading = "lazy"; im.src = thumbUrl(b.file, 800); im.title = (b.file || "") + " — klik untuk full-res";
    im.style.cursor = "zoom-in";
    im.onclick = () => window.open(thumbUrl(b.file), "_blank");
    const meta = document.createElement("div"); meta.className = "meta";
    const fname = document.createElement("div"); fname.className = "fname";
    fname.textContent = b.filename || ""; fname.title = b.file || "";
    const nameInp = document.createElement("input"); nameInp.dataset.i = String(i);
    nameInp.className = "bg-name"; nameInp.placeholder = "nama Map… (unik per karakter)";
    nameInp.value = b.name || ""; nameInp.title = "Nama Map — wajib unik per karakter (duplikat otomatis jadi _2, _3 saat upload)";
    const pillWrap = document.createElement("div");
    const pill = document.createElement("span"); pill.className = "pill slot-" + b.time_slot; pill.textContent = b.time_slot;
    pillWrap.appendChild(pill);
    const sel = document.createElement("select"); sel.dataset.i = String(i); sel.className = "bg-slot";
    TIME_SLOTS.forEach(s => {
      const o = document.createElement("option"); o.value = s; o.textContent = s;
      if(s === b.time_slot) o.selected = true;
      sel.appendChild(o);
    });
    const desc = document.createElement("textarea"); desc.dataset.i = String(i);
    desc.className = "bg-desc"; desc.rows = 2; desc.placeholder = "deskripsi bg… (2-3 kalimat)";
    desc.value = b.description || "";
    const det = document.createElement("details");
    const sum = document.createElement("summary"); sum.dataset.i = String(i);
    sum.className = "bg-ev-sum"; sum.textContent = eventSummary(b.event_json);
    const ev = document.createElement("textarea"); ev.dataset.i = String(i);
    ev.className = "bg-event"; ev.rows = 5; ev.spellcheck = false;
    ev.placeholder = '{"lv_0": ["aksi 1", ...]}'; ev.value = b.event_json || "{}";
    det.appendChild(sum); det.appendChild(ev);
    meta.appendChild(fname); meta.appendChild(nameInp); meta.appendChild(pillWrap); meta.appendChild(sel);
    meta.appendChild(desc); meta.appendChild(det);
    d.appendChild(im); d.appendChild(meta);
    gl.appendChild(d);
  });
  gl.querySelectorAll(".bg-slot").forEach(s => {
    s.onchange = (e) => {
      SCAN.backgrounds[+e.target.dataset.i].time_slot = e.target.value;
      const pill = e.target.closest(".meta").querySelector(".pill");
      pill.className = "pill slot-" + e.target.value; pill.textContent = e.target.value;
    };
  });
  gl.querySelectorAll(".bg-name").forEach(inp => {
    inp.oninput = (e) => {
      delete e.target.dataset.renamed;
      SCAN.backgrounds[+e.target.dataset.i].name = e.target.value;
      markDuplicateBgNames();
    };
  });
  gl.querySelectorAll(".bg-desc").forEach(inp => {
    inp.oninput = (e) => { SCAN.backgrounds[+e.target.dataset.i].description = e.target.value; };
  });
  gl.querySelectorAll(".bg-event").forEach(inp => {
    inp.oninput = (e) => {
      const i = +e.target.dataset.i;
      SCAN.backgrounds[i].event_json = e.target.value;
      const sum = gl.querySelector(`.bg-ev-sum[data-i="${i}"]`);
      sum.textContent = eventSummary(e.target.value);
      sum.className = "bg-ev-sum " + (sum.textContent.includes("TIDAK VALID") ? "bad" : "ok");
    };
  });
  markDuplicateBgNames();
  scheduleDraft();
}

function applyQuickOrder(){
  if(!SCAN) return;
  const parts = $("quickOrder").value.split(/[,;\s]+/).map(s=>s.trim().toUpperCase()).filter(s=>TIME_SLOTS.includes(s));
  const order = parts.length ? parts : DEFAULT_ORDER;
  SCAN.backgrounds = SCAN.backgrounds.map((b,i)=>({...b, time_slot: order[i % order.length]}));
  renderBGs(SCAN.backgrounds);
}
$("btnApplyOrder").onclick = applyQuickOrder;
$("quickOrder").addEventListener("input", (e) => { e.target.dataset.touched = "1"; });

function currentSlots(){
  const sels = document.querySelectorAll(".bg-slot");
  return SCAN.backgrounds.map((b,i)=>((sels[i]||{}).value || b.time_slot));
}

function readBgForm(){
  const slots = currentSlots();
  const names = [...document.querySelectorAll(".bg-name")];
  const descs = [...document.querySelectorAll(".bg-desc")];
  const evs = [...document.querySelectorAll(".bg-event")];
  return SCAN.backgrounds.map((b,i)=>({
    ...b,
    name: (((names[i]||{}).value || "").trim() || (b.name || "")),
    time_slot: slots[i] || b.time_slot,
    description: ((descs[i]||{}).value !== undefined ? descs[i].value : (b.description || "")),
    event_json: ((evs[i]||{}).value !== undefined ? evs[i].value : (b.event_json || "{}")),
  }));
}

function buildSuggestPayload(){
  const slots = currentSlots();
  return {
    folder_path: SCAN.folder_path,
    folder_name: SCAN.folder_name,
    group: SCAN.group || "",
    name: $("c_name").value.trim(),
    full_name: $("c_full").value.trim(),
    anime: $("c_anime").value.trim(),
    backgrounds: SCAN.backgrounds.map((b,i)=>({file: b.file, filename: b.filename, time_slot: slots[i]})),
  };
}

async function loadAccounts(){
  try{
    const r = await fetch("/api/accounts", {headers: apiHeaders()});
    const j = await r.json();
    const sel = $("c_account");
    sel.innerHTML = "";
    (j.accounts || [{id:1, label:"Akun 1"}]).forEach(a => {
      const o = document.createElement("option");
      o.value = a.id; o.textContent = a.label + (a.configured === false ? "" : "");
      sel.appendChild(o);
    });
  }catch(e){ /* tetap Akun 1 default */ }
}

async function refreshSession(){
  const el = $("sessionList");
  if(!el) return;
  el.textContent = "Cek sesi…";
  try{
    const r = await fetch("/api/session/status", {headers: apiHeaders()});
    const j = await r.json();
    if(!r.ok){ el.textContent = "Gagal cek sesi: " + (j.detail || r.status); return; }
    el.innerHTML = "";
    (j.accounts || []).forEach(a => {
      const row = document.createElement("div");
      row.style.cssText = "display:flex;gap:8px;align-items:center;margin-top:4px;flex-wrap:wrap";
      const dot = a.exists ? "🟢" : "⚪";
      const info = document.createElement("span");
      info.style.flex = "1";
      info.textContent = `${dot} Akun ${a.id} (${a.label}): ${a.exists ? a.size_mb + "MB, " + a.files + " file" : "belum ada profile"}${a.has_cookies ? ", cookies OK" : ""}${a.locked ? " — TERKUNCI" : ""}${a.busy ? " — SIBUK upload" : ""}`;
      info.title = a.path;
      const btn = document.createElement("button");
      btn.className = "secondary"; btn.textContent = "Hapus sesi";
      btn.onclick = async () => {
        if(!confirm(`Hapus sesi akun ${a.id}? Perlu login ulang 1x setelah ini.`)) return;
        try{
          const rr = await fetch(`/api/session/${a.id}/clear`, {method:"POST", headers: apiHeaders()});
          const jj = await rr.json();
          if(!rr.ok){ alert("Gagal: " + (jj.detail || rr.status)); return; }
          log(`[+] sesi akun ${a.id} dihapus`);
          refreshSession();
        }catch(e){ alert("Gagal: " + e); }
      };
      row.appendChild(info); row.appendChild(btn);
      el.appendChild(row);
    });
  }catch(e){ el.textContent = "Gagal cek sesi: " + e; }
}

if($("btnSession")) $("btnSession").onclick = refreshSession;

function applySuggestResult(j){
  const ch = j.character || {};
  // Name/Full/Anime = input manual, TIDAK PERNAH dioverwrite.
  // Generate hanya mengisi: npc, personality, speaking, world + backgrounds.
  if(ch.npc_code !== undefined) $("c_npc").value = ch.npc_code || "";
  if(ch.personality) $("c_pers").value = ch.personality;
  if(ch.speaking_style) $("c_speak").value = ch.speaking_style;
  if(ch.world_context) $("c_world").value = ch.world_context;
  const form = readBgForm();
  const byFile = {};
  (j.backgrounds || []).forEach(b => { if(b.file) byFile[b.file] = b; });
  SCAN.backgrounds = form.map((b,i) => {
    const s = byFile[b.file] || {};
    return {...b, name: s.name || b.name || "", description: s.description || b.description || "", event_json: s.event_json || b.event_json || "{}"};
  });
  SCAN.suggested = j;
  renderBGs(SCAN.backgrounds);
}

let suggestTimer = null;

$("btnSuggest").onclick = async () => {
  if(!SCAN){ alert("Scan dulu"); return; }
  if(!$("c_name").value.trim() || !$("c_full").value.trim()){
    alert("Isi Name + Full Name dulu di bagian 1 (input manual).");
    return;
  }
  $("btnSuggest").disabled = true;
  if(suggestTimer){ clearInterval(suggestTimer); suggestTimer = null; }
  const setSug = (pct, txt) => {
    if($("suggestBar")) $("suggestBar").style.width = pct + "%";
    $("suggestInfo").textContent = txt;
  };
  setSug(2, "Generate antre…");
  log("[*] generate via 9Router (async, ada progres) …");
  try{
    const r = await fetch("/api/suggest_async", {method:"POST", headers: apiHeaders(), body: JSON.stringify(buildSuggestPayload())});
    const q = await r.json();
    if(!r.ok){ log("[GAGAL suggest] " + (typeof q.detail === "string" ? q.detail : JSON.stringify(q.detail || q))); setSug(0, "Gagal"); $("btnSuggest").disabled = false; return; }
    const sid = q.suggest_id;
    log("[+] suggest job: " + sid);
    suggestTimer = setInterval(async () => {
      try{
        const rs = await fetch("/api/suggest_status/" + encodeURIComponent(sid), {headers: apiHeaders()});
        const j = await rs.json();
        if(!rs.ok){ log("[GAGAL suggest] " + (j.detail || rs.status)); clearInterval(suggestTimer); suggestTimer = null; setSug(0, "Gagal"); $("btnSuggest").disabled = false; return; }
        const done = j.done || 0, total = j.total || 1;
        const pct = Math.min(99, Math.round(done/total*100));
        if(j.status === "running" || j.status === "queued"){
          setSug(j.status === "queued" ? 2 : Math.max(pct, 5), `${j.stage || j.status} — ${done}/${total} (${j.status === "queued" ? 0 : pct}%)`);
        } else if(j.status === "done"){
          clearInterval(suggestTimer); suggestTimer = null;
          setSug(100, "selesai via 9Router");
          applySuggestResult(j.result || {});
          log("[+] suggest selesai via 9Router");
          $("btnSuggest").disabled = false;
        } else {
          clearInterval(suggestTimer); suggestTimer = null;
          setSug(0, "Gagal");
          log("[GAGAL suggest] " + (j.error || "unknown"));
          $("btnSuggest").disabled = false;
        }
      }catch(e){ /* tunggu tick berikutnya */ }
    }, 1200);
  }catch(e){
    log("[GAGAL suggest] " + e);
    $("suggestInfo").textContent = "Gagal";
    $("btnSuggest").disabled = false;
  }
};

function buildManualPrompt(){
  if(!SCAN) return "";
  const slots = currentSlots();
  const name = $("c_name").value.trim(), full = $("c_full").value.trim();
  const anime = $("c_anime").value.trim();
  const lines = SCAN.backgrounds.map((b,i)=>`- ${b.filename} (slot ${slots[i]})`).join("\n");
  return `Kamu adalah seorang ahli dalam analisis karakter fiksi Jepang (anime, manga, novel, game). ` +
    `Buatkan profil karakter untuk '${full || name}'${anime ? ` dari anime "${anime}"` : ""} dalam bahasa Indonesia dengan format berikut:\n\n` +
    `Personality: [8-12 sifat utama, dipisah koma]\n\n` +
    `Speaking Style: [2-4 kalimat: cara bicara, pola kalimat, nada suara, perubahan saat emosi tertentu]\n\n` +
    `Word Context: [2-3 kalimat latar dunia: setting, tema besar, nuansa, elemen khas]\n\n` +
    `ATURAN: bahasa Indonesia sepenuhnya, sesuai sumber material asli, tanpa teks pembuka/penutup. NPC code = nama folder karakter apa adanya: '${SCAN.folder_name}'.\n\n` +
    `Lalu untuk tiap background: nama lokasi TANPA kata waktu (pagi/siang/sore/malam), deskripsi 2-4 kalimat sesuai gambar + slot, dan event_json STRING {"lv_0":[...],...,"lv_5":[...]} tiap level TEPAT 5 event (total 30), tanpa nama karakter/dialog:\n${lines}`;
}

$("btnCopyPrompt").onclick = async () => {
  if(!SCAN){ alert("Scan dulu"); return; }
  try{
    await navigator.clipboard.writeText(buildManualPrompt());
    log("[+] prompt disalin — paste ke Gemini/Antigravity lalu paste hasilnya ke form");
  }catch(e){ log("[!] gagal salin: " + e); }
};

let currentJob = null;
let pollTimer = null;
let queueJobs = [];
let queueIdx = 0;

function pollNextQueued(){
  if(queueIdx < queueJobs.length){
    currentJob = queueJobs[queueIdx];
    pollJob._shown = 0;
    if(pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(() => pollJob(currentJob), 1500);
    pollJob(currentJob);
    return true;
  }
  queueJobs = []; queueIdx = 0;
  return false;
}

async function pollJob(jobId){
  try{
    const r = await fetch("/api/jobs/" + encodeURIComponent(jobId), {headers: apiHeaders()});
    const j = await r.json();
    if(!r.ok){ log("[job] " + (j.detail || r.status)); return null; }
    const logs = j.logs || [];
    // tampilkan hanya log baru
    pollJob._shown = pollJob._shown || 0;
    logs.slice(pollJob._shown).forEach(log);
    pollJob._shown = logs.length;
    const done = (j.steps||[]).filter(s=>s.state==="done").length;
    const total = j.total || (j.steps||[]).length;
    const pct = total ? Math.round(done/total*100) : 0;
    const prog = total ? ` — ${done}/${total} (${pct}%)` : "";
    $("jobInfo").textContent = `job ${j.id}: ${j.status}${prog}${j.npc_id ? " npc="+j.npc_id : ""}`;
    if($("bar")) $("bar").style.width = pct + "%";
    $("progress").textContent = (j.steps||[]).map(s=>`${s.kind}#${s.index}:${s.state}`).join(" | ");
    if(["done","failed","cancelled"].includes(j.status)){
      if(pollTimer){ clearInterval(pollTimer); pollTimer = null; }
      $("btnRun").disabled = false;
      $("btnCancel").disabled = true;
      if(j.status === "done") log("[+] job selesai: " + (j.run_dir||""));
      else log("[!] job " + j.status + ": " + (j.error||""));
      // lanjut ke job antrean berikutnya bila ada
      if(queueJobs.length && queueJobs.includes(j.id)){
        queueIdx++;
        if(queueIdx < queueJobs.length){
          log(`[+] lanjut antrean ${queueIdx+1}/${queueJobs.length}: ${queueJobs[queueIdx]}`);
          pollNextQueued();
          return j;
        }
        queueJobs = []; queueIdx = 0;
        log("[+] semua antrean selesai dipantau");
      }
      currentJob = null;
    }
    return j;
  }catch(e){ log("[job poll] " + e); return null; }
}

$("btnCancel").onclick = async () => {
  if(!currentJob) return;
  try{
    await fetch("/api/jobs/" + encodeURIComponent(currentJob) + "/cancel", {method:"POST", headers: apiHeaders()});
    log("[*] permintaan batal dikirim...");
  }catch(e){ log("[GAGAL cancel] " + e); }
};

function dedupeBgNames(bgs){
  // Nama Map wajib unik per karakter (case-insensitive) -> auto-rename _2, _3,
  // sama seperti server. Return daftar {index, from, to} yang di-rename.
  const used = new Set();
  const renamed = [];
  bgs.forEach((b, idx) => {
    const base = (b.name || "").trim() || "Lokasi";
    const key = base.toLowerCase();
    if(!used.has(key)){ used.add(key); b.name = base; return; }
    let i = 2, cand = base;
    for(;;){
      const sfx = "_" + i;
      cand = base.slice(0, Math.max(1, 60 - sfx.length)) + sfx;
      if(!used.has(cand.toLowerCase())) break;
      i++;
    }
    used.add(cand.toLowerCase());
    renamed.push({index: idx, from: base, to: cand});
    b.name = cand;
  });
  return renamed;
}

function markDuplicateBgNames(){
  // Tandai merah input nama Map yang sama (live, sebelum upload me-rename otomatis).
  const inps = [...document.querySelectorAll(".bg-name")];
  const count = {};
  inps.forEach(inp => {
    const k = (inp.value || "").trim().toLowerCase();
    if(k) count[k] = (count[k] || 0) + 1;
  });
  inps.forEach(inp => {
    if(inp.dataset.renamed === "1") return; // biarkan highlight oranye hasil auto-rename
    const k = (inp.value || "").trim().toLowerCase();
    inp.style.borderColor = (k && count[k] > 1) ? "#e83c3c" : "";
  });
}

function buildCurrentPayload(){
  if(!SCAN) return null;
  const poses = [...document.querySelectorAll(".pose-name")].map((inp,i)=>({file: SCAN.poses[i].file, name: inp.value.trim()||SCAN.poses[i].name}));
  const form = readBgForm();
  const bad = [];
  form.forEach((b,i)=>{ if(!isValidEvent(b.event_json)) bad.push(`${i+1}. ${b.name||b.filename}`); });
  if(bad.length) return {error: bad};
  // cegah gagal tengah jalan seperti server: "Pose dengan name tersebut sudah ada"
  const dup = (arr) => {
    const seen = {}, out = [];
    arr.forEach(n => {
      const k = (n||"").trim().toLowerCase();
      if(!k) return;
      if(seen[k]){ if(!out.includes(seen[k])) out.push(seen[k]); }
      else seen[k] = n;
    });
    return out;
  };
  const dupPoses = dup(poses.map(p=>p.name));
  if(dupPoses.length) return {error: [], dupPose: dupPoses};
  const bgs = form.map((b,i)=>({
      file: b.file,
      name: (b.name || (b.filename || "").replace(/\.[^.]+$/,"").replace(/_/g," ")).slice(0,60),
      time_slot: b.time_slot,
      description: (b.description || `${b.filename} — ${b.time_slot}`),
      event_json: b.event_json,
    }));
  // Nama Map tidak boleh sama per karakter -> auto-rename _2, _3 (bukan error),
  // lalu tampilkan nama final di input agar user melihatnya.
  const renamedBg = dedupeBgNames(bgs);
  if(renamedBg.length){
    renamedBg.forEach(r => {
      if(SCAN.backgrounds && SCAN.backgrounds[r.index]) SCAN.backgrounds[r.index].name = r.to;
      const inp = document.querySelector(`.bg-name[data-i="${r.index}"]`);
      if(inp){ inp.value = r.to; inp.dataset.renamed = "1"; inp.style.borderColor = "#e8a11b"; inp.title = `Auto-rename dari '${r.from}' agar unik per karakter`; }
    });
  }
  window._lastBgRenamed = renamedBg;
  return {
    folder_path: SCAN.folder_path,
    account: parseInt(($("c_account")||{}).value || "1", 10),
    browser: ($("c_browser")||{}).value || "",
    reuse_existing: $("reuseExisting") ? $("reuseExisting").checked : false,
    resume_job_id: ($("resumeJob")||{}).value ? $("resumeJob").value.trim() : "",
    character: {
      name: $("c_name").value.trim(), full_name: $("c_full").value.trim(),
      npc_code: $("c_npc").value.trim(), status: $("c_status").value,
      avatar_path: SCAN.avatar || "",
      personality: $("c_pers").value, speaking_style: $("c_speak").value, world_context: $("c_world").value,
    },
    poses, backgrounds: bgs, headless: $("headless").checked,
  };
}

function getQueue(){
  try{ return JSON.parse(localStorage.getItem("au_queue_v1") || "[]"); }catch(e){ return []; }
}

const DRAFT_KEY = "au_draft_v1";
let _draftT = null;
function saveDraft(){
  if(!SCAN) return;
  try{
    const data = {
      scan: SCAN,
      folder: ($("folder")||{}).value || "",
      c_name: ($("c_name")||{}).value || "", c_full: ($("c_full")||{}).value || "",
      c_anime: ($("c_anime")||{}).value || "", c_npc: ($("c_npc")||{}).value || "",
      c_status: ($("c_status")||{}).value || "inactive",
      c_pers: ($("c_pers")||{}).value || "", c_speak: ($("c_speak")||{}).value || "",
      c_world: ($("c_world")||{}).value || "",
      account: ($("c_account")||{}).value || "1", browser: ($("c_browser")||{}).value || "",
      headless: !!($("headless")||{}).checked, reuse: !!($("reuseExisting")||{}).checked,
      resume: ($("resumeJob")||{}).value || "",
      quickOrder: ($("quickOrder")||{}).value || "",
      poseNames: [...document.querySelectorAll(".pose-name")].map(el => el.value),
    };
    localStorage.setItem(DRAFT_KEY, JSON.stringify(data));
  }catch(e){}
}
function scheduleDraft(){ try{ clearTimeout(_draftT); }catch(e){} _draftT = setTimeout(saveDraft, 800); }
function restoreDraft(){
  let d = null;
  try{ d = JSON.parse(localStorage.getItem(DRAFT_KEY) || "null"); }catch(e){ return false; }
  if(!d || !d.scan) return false;
  SCAN = d.scan;
  try{
    $("folder").value = d.folder || "";
    $("c_name").value = d.c_name || ""; $("c_full").value = d.c_full || "";
    $("c_anime").value = d.c_anime || ""; $("c_npc").value = d.c_npc || "";
    if($("c_status")) $("c_status").value = d.c_status || "inactive";
    $("c_pers").value = d.c_pers || ""; $("c_speak").value = d.c_speak || "";
    $("c_world").value = d.c_world || "";
    try{ $("c_account").value = d.account || "1"; }catch(e){}
    try{ $("c_browser").value = d.browser || ""; }catch(e){}
    try{ $("headless").checked = !!d.headless; }catch(e){}
    try{ $("reuseExisting").checked = !!d.reuse; }catch(e){}
    try{ $("resumeJob").value = d.resume || ""; }catch(e){}
    try{ if(d.quickOrder) $("quickOrder").value = d.quickOrder; }catch(e){}
    $("scanInfo").textContent = `${SCAN.folder_name || ""} (draft dipulihkan) — ${(SCAN.poses||[]).length} pose, ${(SCAN.backgrounds||[]).length} background`;
    renderAvatar(SCAN.avatar);
    renderPoses(SCAN.poses || []);
    // kembalikan editan nama pose bila ada
    try{
      const pn = document.querySelectorAll(".pose-name");
      (d.poseNames || []).forEach((v,i)=>{ if(pn[i]) pn[i].value = v; });
    }catch(e){}
    renderBGs(SCAN.backgrounds || []);
    log("[+] draft dipulihkan dari sebelum refresh");
    return true;
  }catch(e){ return false; }
}
document.addEventListener("input", (e) => {
  if(e.target && (e.target.closest && (e.target.closest("#bgList") || e.target.closest("#poseList") || e.target.closest(".card")))) scheduleDraft();
});
window.addEventListener("beforeunload", saveDraft);
function setQueue(q){
  try{ localStorage.setItem("au_queue_v1", JSON.stringify(q)); }catch(e){}
  renderQueue();
}
function renderQueue(){
  const el = $("queueList");
  if(!el) return;
  const q = getQueue();
  el.innerHTML = "";
  if(!q.length){ el.textContent = "Antrian kosong."; return; }
  q.forEach((item, idx) => {
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:6px;align-items:center;font-size:12px;margin-top:4px";
    const label = document.createElement("span");
    label.textContent = `${idx+1}. ${item.character.npc_code || item.character.name} (${(item.poses||[]).length}p/${(item.backgrounds||[]).length}bg) [Akun ${item.account || 1}]`;
    label.style.flex = "1";
    label.style.cursor = "pointer";
    label.title = "Klik untuk memuat kembali ke form (pose/bg/generate)";
    label.onclick = () => loadQueueItem(idx);
    const load = document.createElement("button"); load.className = "secondary"; load.textContent = "Muat";
    load.onclick = () => loadQueueItem(idx);
    const del = document.createElement("button"); del.className = "secondary"; del.textContent = "Hapus";
    del.onclick = () => { const qq = getQueue(); qq.splice(idx,1); setQueue(qq); };
    row.appendChild(label); row.appendChild(load); row.appendChild(del);
    el.appendChild(row);
  });
}

$("btnRun").onclick = async () => {
  if(!SCAN){ alert("Scan dulu"); return; }
  const body = buildCurrentPayload();  if(!body){ alert("Scan dulu"); return; }
  if(body.dupPose){
    const msg = `Nama pose duplikat: ${body.dupPose.join(", ")}. Ganti salah satunya (mis. smile_2) — server menolak nama sama, job akan gagal sebelum background.`;
    log("[GAGAL] " + msg);
    alert(msg);
    return;
  }
  if((window._lastBgRenamed || []).length){
    log("[*] nama Map duplikat di-auto-rename: " + window._lastBgRenamed.map(r=>`'${r.from}' -> '${r.to}'`).join("; "));
  }
  if(body.error){
    const msg = `Event JSON TIDAK VALID pada ${body.error.length} background (wajib 6 level lv_0-lv_5 x tepat 5 aksi):\n- ` + body.error.join("\n- ") + `\n\nPerbaiki: klik Generate ulang, atau edit manual textarea event JSON di kartu (badge merah "TIDAK VALID" menandainya). Upload dibatalkan — tidak ada data generik yang disisipkan.`;
    log("[GAGAL] " + msg.replace(/\n/g, " | "));
    alert(msg);
    return;
  }
  $("btnRun").disabled = true;
  $("btnCancel").disabled = false;
  pollJob._shown = 0;
  queueJobs = []; queueIdx = 0;
  log("[*] upload mulai (async job)... jangan tutup halaman");
  try{
    const r = await fetch("/api/run", {method:"POST", headers: apiHeaders(), body: JSON.stringify(body)});
    const j = await r.json();
    if(!r.ok){ log("[GAGAL] " + (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail || j))); $("btnRun").disabled = false; $("btnCancel").disabled = true; return; }
    currentJob = j.job_id;
    log("[+] job dibuat: " + j.job_id + " run_dir: " + j.run_dir);
    $("jobInfo").textContent = "job " + j.job_id + ": queued";
    if($("resumeJob")) $("resumeJob").value = j.job_id; // mudah untuk resume bila gagal
    if(pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(() => pollJob(currentJob), 1500);
    pollJob(currentJob);
  }catch(e){ log("[GAGAL] " + e); $("btnRun").disabled = false; $("btnCancel").disabled = true; }
};

if($("btnQueueAdd")){
  $("btnQueueAdd").onclick = () => {
    const body = buildCurrentPayload();
    if(!body){ alert("Scan dulu"); return; }
    if(body.error && body.error.length){
      const msg = `Event JSON TIDAK VALID pada ${body.error.length} background:\n- ` + body.error.join("\n- ") + `\n\nLihat kartu berbadge merah "TIDAK VALID", klik untuk edit event JSON (wajib 6 level lv_0-lv_5 x tepat 5 aksi).`;
      log("[GAGAL antre] " + msg.replace(/\n/g, " | "));
      alert(msg);
      return;
    }
    if(body.dupPose){ alert(`Nama pose duplikat: ${body.dupPose.join(", ")}. Ganti salah satunya dulu.`); return; }
    if((window._lastBgRenamed || []).length){
      log("[*] nama Map duplikat di-auto-rename: " + window._lastBgRenamed.map(r=>`'${r.from}' -> '${r.to}'`).join("; "));
    }
    body.ui_anime = ($("c_anime")||{}).value ? $("c_anime").value.trim() : "";
    const accLabel = (($("c_account")||{}).selectedOptions && $("c_account").selectedOptions[0]) ? $("c_account").selectedOptions[0].textContent : ("Akun " + (body.account || 1));
    const q = getQueue(); q.push(body); setQueue(q);
    log(`[+] ditambah ke antrian (${q.length}) [${accLabel}] — klik Muat/label untuk melihat lagi`);
  };
}
if($("btnQueueRun")){
  $("btnQueueRun").onclick = async () => {
    const q = getQueue();
    if(!q.length){ alert("Antrian kosong"); return; }
    log("[*] kirim " + q.length + " antrian ke /api/queue …");
    try{
      const r = await fetch("/api/queue", {method:"POST", headers: apiHeaders(), body: JSON.stringify(q)});
      const j = await r.json();
      if(!r.ok){ log("[GAGAL queue] " + (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail || j))); return; }
      log("[+] queue dibuat: " + (j.job_ids||[]).join(", "));
      setQueue([]);
      queueJobs = (j.job_ids||[]).slice(); queueIdx = 0;
      if(queueJobs.length){
        log(`[*] pantau antrean 1/${queueJobs.length}`);
        pollNextQueued();
      }
    }catch(e){ log("[GAGAL queue] " + e); }
  };
}
if($("btnQueueClear")){
  $("btnQueueClear").onclick = () => setQueue([]);
}

async function refreshHistory(){
  const el = $("historyList");
  if(!el) return;
  el.textContent = "Memuat…";
  try{
    const r = await fetch("/api/jobs?limit=20", {headers: apiHeaders()});
    const j = await r.json();
    if(!r.ok){ el.textContent = "Gagal memuat riwayat."; return; }
    el.innerHTML = "";
    (j.jobs || []).forEach(job => {
      const row = document.createElement("div");
      row.style.cssText = "display:flex;gap:6px;align-items:center;font-size:12px;margin-top:4px";
      const done = (job.steps || []).filter(s => s.state === "done").length;
      const total = job.total || (job.steps || []).length;
      const lab = document.createElement("span");
      lab.style.flex = "1";
      lab.textContent = `${job.id} · ${job.npc_code || "-"} · akun ${job.account || "?"} · ${job.status} ${done}/${total}`;
      row.appendChild(lab);
      if(job.status === "failed" && job.has_payload){
        const b = document.createElement("button");
        b.className = "secondary"; b.textContent = "Ulangi";
        b.title = "Antrekan ulang dari payload tersimpan (tanpa Generate ulang)";
        b.onclick = () => requeueJob(job.id, b);
        row.appendChild(b);
      }
      el.appendChild(row);
    });
    if(!(j.jobs || []).length) el.textContent = "Belum ada job.";
  }catch(e){ el.textContent = "Gagal memuat riwayat: " + e; }
}

async function requeueJob(jobId, btn){
  try{
    if(btn) btn.disabled = true;
    log("[*] antrekan ulang " + jobId + " …");
    const r = await fetch("/api/jobs/" + encodeURIComponent(jobId) + "/requeue", {method:"POST", headers: apiHeaders()});
    const j = await r.json();
    if(!r.ok){ log("[GAGAL requeue] " + (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail || j))); return; }
    log("[+] job baru: " + j.job_id + " (reuse otomatis)");
    currentJob = j.job_id; pollJob._shown = 0; queueJobs = []; queueIdx = 0;
    if($("resumeJob")) $("resumeJob").value = j.job_id;
    if(pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(() => pollJob(currentJob), 1500);
    pollJob(currentJob);
    refreshHistory();
  }catch(e){ log("[GAGAL requeue] " + e); }
  finally{ if(btn) btn.disabled = false; }
}
if($("btnHistory")){
  $("btnHistory").onclick = refreshHistory;
}

(function init(){
  try{
    const k = localStorage.getItem("au_api_key") || "";
    if($("apiKey")) {
      $("apiKey").value = k;
      $("apiKey").addEventListener("change", (e) => {
        try{ localStorage.setItem("au_api_key", e.target.value.trim()); }catch(_){}
        loadAccounts();
      });
    }
  }catch(e){}
  loadSlots();
  loadAccounts();
  if($("quickOrder") && !$("quickOrder").value) $("quickOrder").value = DEFAULT_ORDER.join(",");
  renderQueue();
  try{ if(!SCAN) restoreDraft(); }catch(e){}
  // default: folder Aset; lokasi terakhir (key v2) menang bila ada;
  // nilai "/home" lama diabaikan agar migrasi ke default baru
  let start = DEFAULT_BROWSE;
  try{
    const saved = localStorage.getItem("au_last_browse_v2") || localStorage.getItem("au_last_browse");
    if(saved && saved !== "/home") start = saved;
  }catch(e){}
  refreshBrowse(start).then(() => {
    if(!$("dirList").options.length && start !== DEFAULT_BROWSE) refreshBrowse(DEFAULT_BROWSE);
  }).then(() => {
    if(!$("dirList").options.length && start !== "/home") refreshBrowse("/home");
  });
})();
