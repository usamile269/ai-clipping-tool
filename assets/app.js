/* ClipForge frontend — talks to the free Python worker when it is online,
   and falls back to a clearly-labelled demo mode when it is not. */
"use strict";
const $ = (s) => document.querySelector(s);
const state = { mode: "url", file: null, fileUrl: null, style: "bold-pop", jobId: null, demo: false, clipsMade: 0 };

/* ---------- tabs / inputs ---------- */
$("#tabUrl").onclick = () => setMode("url");
$("#tabFile").onclick = () => setMode("file");
function setMode(m) {
  state.mode = m;
  $("#tabUrl").classList.toggle("active", m === "url");
  $("#tabFile").classList.toggle("active", m === "file");
  $("#paneUrl").classList.toggle("hidden", m !== "url");
  $("#paneFile").classList.toggle("hidden", m !== "file");
}
const dz = $("#dropzone"), fileInput = $("#fileInput");
fileInput.addEventListener("change", () => setFile(fileInput.files[0]));
["dragover", "dragenter"].forEach(e => dz.addEventListener(e, ev => { ev.preventDefault(); dz.classList.add("drag"); }));
["dragleave", "drop"].forEach(e => dz.addEventListener(e, ev => { ev.preventDefault(); dz.classList.remove("drag"); }));
dz.addEventListener("drop", ev => setFile(ev.dataTransfer.files[0]));
function setFile(f) {
  if (!f) return;
  state.file = f; state.fileUrl = URL.createObjectURL(f);
  $("#dzTitle").textContent = f.name;
  $("#dzSub").textContent = (f.size / 1048576).toFixed(1) + " MB — ready";
}
$("#stylePicker").addEventListener("click", e => {
  const chip = e.target.closest(".style-chip"); if (!chip) return;
  document.querySelectorAll(".style-chip").forEach(c => c.classList.remove("active"));
  chip.classList.add("active"); state.style = chip.dataset.style;
});

/* ---------- worker health ---------- */
const backendUrl = () => $("#backendUrl").value.replace(/\/$/, "");
async function checkWorker() {
  const pill = $("#backendPill");
  try {
    const r = await fetch(backendUrl() + "/health", { signal: AbortSignal.timeout(2500) });
    if (!r.ok) throw 0;
    pill.textContent = "● worker online"; pill.className = "pill mono ok"; return true;
  } catch { pill.textContent = "● demo mode (worker offline)"; pill.className = "pill mono demo"; return false; }
}
checkWorker(); setInterval(checkWorker, 30000);

/* ---------- progress UI ---------- */
const STAGES = ["download", "transcribe", "score", "cut", "captions", "done"];
function showProgress(stage, pct, note) {
  $("#progressCard").classList.remove("hidden");
  $("#progressCard").scrollIntoView({ behavior: "smooth", block: "center" });
  const idx = STAGES.indexOf(stage);
  document.querySelectorAll("#stageList li").forEach(li => {
    const i = STAGES.indexOf(li.dataset.stage);
    li.className = i < idx ? "done" : i === idx ? "active" : "";
  });
  $("#progressFill").style.width = pct + "%";
  $("#progressPct").textContent = Math.round(pct) + "%";
  if (note) $("#progressNote").textContent = note;
}
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

/* ---------- main flow ---------- */
$("#processBtn").onclick = async () => {
  const err = $("#formError"); err.classList.add("hidden");
  let source = null;
  if (state.mode === "url") {
    source = $("#urlInput").value.trim();
    if (!/^https?:\/\/.+/i.test(source)) return fail("Paste a valid video link first.");
  } else {
    if (!state.file) return fail("Choose or drop a video file first.");
    source = state.file;
  }
  const opts = {
    clip_count: +$("#clipCount").value, clip_length: +$("#clipLength").value,
    language: $("#language").value, caption_style: state.style,
  };
  const btn = $("#processBtn"); btn.disabled = true; btn.textContent = "Working…";
  try {
    const online = await checkWorker();
    if (online) await runWithWorker(source, opts); else await runDemo(source, opts);
  } catch (e) { console.warn("Worker run failed, using demo:", e); await runDemo(source, opts); }
  btn.disabled = false; btn.innerHTML = "✂&nbsp; Create my clips";
  function fail(msg) { err.textContent = msg; err.classList.remove("hidden"); }
};

async function runWithWorker(source, opts) {
  state.demo = false;
  let jobId;
  if (source instanceof File) {
    const fd = new FormData(); fd.append("file", source);
    const up = await fetch(backendUrl() + "/api/upload", { method: "POST", body: fd });
    if (!up.ok) throw new Error("upload failed");
    jobId = (await up.json()).job_id;
    const p = await fetch(backendUrl() + "/api/process", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ job_id: jobId, ...opts }),
    });
    if (!p.ok) throw new Error("process failed");
  } else {
    const p = await fetch(backendUrl() + "/api/process", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: source, ...opts }),
    });
    if (!p.ok) throw new Error("process failed");
    jobId = (await p.json()).job_id;
  }
  state.jobId = jobId;
  for (;;) { // poll status
    const s = await (await fetch(`${backendUrl()}/api/status/${jobId}`)).json();
    showProgress(s.stage || "download", s.progress || 5, s.message || "");
    if (s.status === "done") break;
    if (s.status === "error") throw new Error(s.message || "worker error");
    await sleep(2000);
  }
  const data = await (await fetch(`${backendUrl()}/api/clips/${jobId}`)).json();
  renderClips(data.clips.map(c => ({ ...c, src: backendUrl() + c.download_url })), false);
}

/* Demo mode: simulated stages + plausible sample results.
   With an uploaded file, previews really play that file at each clip's time window. */
async function runDemo(source, opts) {
  state.demo = true;
  const plan = [["download", 12], ["transcribe", 34], ["score", 55], ["cut", 76], ["captions", 92], ["done", 100]];
  for (const [stage, pct] of plan) {
    showProgress(stage, pct, "Demo mode — start the worker in /worker to process real videos.");
    await sleep(750);
  }
  const hooks = [
    ["Nobody tells you this part…", "Opens with a curiosity hook — strongest pattern in the first 3 seconds."],
    ["Wait for what happens next", "Build-up + payoff structure, high rewatch potential."],
    ["This changed everything", "Strong claim with an emotional turn right after."],
    ["The mistake everyone makes", "Mistake framing — viewers tag friends on this format."],
    ["Stop doing this immediately", "Direct call-out, high comment energy."],
  ];
  const tags = ["#shorts", "#viral", "#fyp", "#reels", "#clip"];
  const clips = Array.from({ length: opts.clip_count }, (_, i) => {
    const start = i * (opts.clip_length + 17);
    return {
      title: hooks[i % hooks.length][0], why: hooks[i % hooks.length][1],
      score: Math.max(61, 97 - i * 6 - Math.floor(Math.random() * 4)),
      start, duration: opts.clip_length, hashtags: tags.slice(0, 3 + (i % 3)).join(" "),
      src: state.fileUrl ? `${state.fileUrl}#t=${start},${start + opts.clip_length}` : null,
      download_url: state.fileUrl || "#",
    };
  });
  renderClips(clips, true);
}

/* ---------- results ---------- */
function fmtTime(s) { return Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0"); }
function renderClips(clips, demo) {
  const grid = $("#clipsGrid"); grid.innerHTML = "";
  $("#clips").classList.remove("hidden");
  $("#navResults").classList.remove("hidden");
  $("#resultsMeta").textContent = demo ? "demo results — worker offline" : clips.length + " clips ready";
  $("#progressTitle").textContent = "Done — your clips are ready";
  clips.forEach((c, i) => {
    const card = document.createElement("article");
    card.className = "card clip-card";
    const media = c.src && !demo || c.src
      ? `<video src="${c.src}" controls preload="metadata" playsinline></video>`
      : `<div class="clip-thumb"><svg width="44" height="44" viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z" fill="currentColor"/></svg></div>`;
    card.innerHTML = `
      <div class="clip-media">${media}
        <span class="score-badge mono">★ ${c.score}/100 viral</span>
        <span class="dur-badge mono">${fmtTime(c.start || 0)} · ${c.duration}s</span>
      </div>
      <div class="clip-body">
        <p class="clip-title">${escapeHtml(c.title || "Clip " + (i + 1))}</p>
        <p class="clip-why">${escapeHtml(c.why || "")}</p>
        <p class="clip-tags mono">${escapeHtml(c.hashtags || "")}</p>
        <div class="clip-actions">
          <a class="btn-dl" href="${c.download_url || c.src || "#"}" download="clip-${i + 1}.mp4">Download</a>
          <button class="btn-copy">Copy caption</button>
        </div>
      </div>`;
    card.querySelector(".btn-copy").onclick = (e) => {
      navigator.clipboard?.writeText(`${c.title}\n${c.hashtags || ""}`);
      e.target.textContent = "Copied ✓"; setTimeout(() => e.target.textContent = "Copy caption", 1400);
    };
    grid.appendChild(card);
  });
  state.clipsMade += clips.length;
  $("#statClips").textContent = state.clipsMade;
  $("#clips").scrollIntoView({ behavior: "smooth" });
}
function escapeHtml(s) { const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML; }
