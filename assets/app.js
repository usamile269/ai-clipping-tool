/* ClipForge frontend — fully working flow, two source modes:
   - Upload (default): the file goes straight from the browser to
     Vercel Blob via /api/blob-upload (client upload), then the blob
     URL is handed to /api/trigger.
   - Link: a video URL is handed to /api/trigger directly.
   Either way the serverless trigger dispatches a free GitHub Actions
   job; the page polls /api/status until the job's GitHub Release
   appears, then renders the real clips. There is NO demo mode: if the
   backend is not configured, the user sees an honest error. */
"use strict";
const $ = (s) => document.querySelector(s);
const state = { style: "bold-pop", mode: "upload", file: null, jobId: null, clipsMade: 0, startedAt: 0 };
const POLL_MS = 10000;
const MAX_POLLS = 450; // ~75 minutes of polling, then we stop with a note
const MAX_UPLOAD_BYTES = 500 * 1024 * 1024; // matches the server-side token cap
const BLOB_CLIENT_ESM = "https://cdn.jsdelivr.net/npm/@vercel/blob@2.9.0/client/+esm";

$("#stylePicker").addEventListener("click", e => {
  const chip = e.target.closest(".style-chip"); if (!chip) return;
  document.querySelectorAll(".style-chip").forEach(c => c.classList.remove("active"));
  chip.classList.add("active"); state.style = chip.dataset.style;
});

/* ---------- source tabs ---------- */
function setMode(mode) {
  state.mode = mode;
  $("#tabUpload").classList.toggle("active", mode === "upload");
  $("#tabLink").classList.toggle("active", mode === "link");
  $("#paneUpload").classList.toggle("hidden", mode !== "upload");
  $("#paneUrl").classList.toggle("hidden", mode !== "link");
}
$("#tabUpload").addEventListener("click", () => setMode("upload"));
$("#tabLink").addEventListener("click", () => setMode("link"));

/* ---------- upload: file picking + drag & drop ---------- */
function fmtBytes(n) {
  return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
}
function setFile(file) {
  const err = $("#formError"); err.classList.add("hidden");
  if (!file) return;
  const okType = (file.type && file.type.startsWith("video/")) ||
    /\.(mp4|mov|webm|mkv|m4v)$/i.test(file.name);
  if (!okType) { showError("That doesn't look like a video file — pick an MP4, MOV, WebM or MKV."); return; }
  if (file.size > MAX_UPLOAD_BYTES) { showError("That file is over the 500 MB upload limit — trim it or use a smaller export."); return; }
  state.file = file;
  $("#dzTitle").textContent = file.name;
  $("#dzSub").textContent = fmtBytes(file.size) + " · ready — hit “Create my clips”";
}
$("#fileInput").addEventListener("change", e => setFile(e.target.files[0]));
const dz = $("#dropzone");
["dragover", "dragenter"].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add("drag"); }));
["dragleave", "drop"].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove("drag"); }));
dz.addEventListener("drop", e => setFile(e.dataTransfer.files && e.dataTransfer.files[0]));

function showUploadProgress(pct, note) {
  $("#uploadProgress").classList.remove("hidden");
  $("#uploadFill").style.width = pct + "%";
  $("#uploadNote").textContent = note || "";
}
function hideUploadProgress() { $("#uploadProgress").classList.add("hidden"); }

async function uploadToBlob(file) {
  const { upload } = await import(BLOB_CLIENT_ESM);
  const safeName = file.name.replace(/[^A-Za-z0-9._-]+/g, "_") || "video.mp4";
  showUploadProgress(0, "Uploading " + file.name + " (" + fmtBytes(file.size) + ")…");
  const blob = await upload("sources/" + Date.now() + "-" + safeName, file, {
    access: "public",
    handleUploadUrl: "/api/blob-upload",
    multipart: true, // parallel part uploads + retries for big files
    contentType: file.type || undefined,
    onUploadProgress: ({ percentage }) => {
      showUploadProgress(percentage, "Uploading " + file.name + " — " + Math.round(percentage) + "%");
    },
  });
  showUploadProgress(100, "Upload complete — starting your clip job…");
  return blob;
}

/* ---------- backend configuration check ---------- */
async function checkBackend() {
  const pill = $("#backendPill");
  try {
    const r = await fetch("/api/status?job=configcheck1", { signal: AbortSignal.timeout(6000) });
    const data = await r.json().catch(() => ({}));
    if (data.error === "backend_not_configured") {
      pill.textContent = "● backend not configured"; pill.className = "pill mono demo"; return false;
    }
    pill.textContent = "● backend ready (GitHub Actions)"; pill.className = "pill mono ok"; return true;
  } catch {
    pill.textContent = "● backend unreachable"; pill.className = "pill mono demo"; return false;
  }
}
checkBackend();

/* ---------- progress UI ---------- */
/* Real runner stages are not reported step-by-step, so while a job runs we
   advance an honest estimate based on elapsed time and say so in the note. */
const STAGES = ["queued", "download", "transcribe", "score", "cut", "captions", "done"];
function showProgress(stage, pct, note, title) {
  $("#progressCard").classList.remove("hidden");
  const idx = STAGES.indexOf(stage);
  document.querySelectorAll("#stageList li").forEach(li => {
    const i = STAGES.indexOf(li.dataset.stage);
    li.className = i < idx ? "done" : i === idx ? "active" : "";
  });
  $("#progressFill").style.width = pct + "%";
  $("#progressPct").textContent = Math.round(pct) + "%";
  if (note) $("#progressNote").textContent = note;
  if (title) $("#progressTitle").textContent = title;
}
function estimateStage() {
  const el = (Date.now() - state.startedAt) / 1000;
  if (el < 30) return ["download", 12];
  if (el < 240) return ["transcribe", 34];
  if (el < 300) return ["score", 52];
  if (el < 600) return ["cut", 74];
  return ["captions", 90];
}
const sleep = (ms) => new Promise(r => setTimeout(r, ms));

function showError(msg) {
  const err = $("#formError");
  err.textContent = msg; err.classList.remove("hidden");
}

/* ---------- main flow ---------- */
$("#processBtn").onclick = async () => {
  const err = $("#formError"); err.classList.add("hidden");
  const opts = {
    clips: +$("#clipCount").value, clip_seconds: +$("#clipLength").value,
    language: $("#language").value, caption_style: state.style,
    fill_mode: $("#fillMode").value,
  };
  const btn = $("#processBtn"); btn.disabled = true;
  try {
    let payload;
    if (state.mode === "upload") {
      if (!state.file) return showError("Choose a video file first — drop one in the box above.");
      btn.textContent = "Uploading…";
      let blob;
      try {
        blob = await uploadToBlob(state.file);
      } catch (e) {
        hideUploadProgress();
        const msg = (e && e.message) || "upload failed";
        return showError("Upload failed: " + msg +
          " — if this keeps happening, the site owner may not have finished the one-time Blob setup yet (see README).");
      }
      payload = { source_type: "upload", blob_url: blob.url, filename: state.file.name, ...opts };
    } else {
      const source = $("#urlInput").value.trim();
      if (!/^https?:\/\/.+/i.test(source)) return showError("Paste a valid video link first.");
      payload = { video_url: source, ...opts };
    }
    btn.textContent = "Starting job…";
    await startJob(payload);
  } finally {
    btn.disabled = false; btn.innerHTML = "✂&nbsp; Create my clips";
  }
};

async function startJob(payload) {
  try {
    const r = await fetch("/api/trigger", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      if (data.error === "backend_not_configured") {
        showProgress("queued", 0, "", "Backend not configured");
        $("#progressNote").textContent = data.message || "Backend not configured — the site owner needs to finish the one-time setup (see README). No clips were made.";
        return showError("Backend not configured — setup is not finished yet. No fake clips here: nothing was processed.");
      }
      return showError(data.message || "Could not start the job. Check the link and try again.");
    }
    state.jobId = data.job_id; state.startedAt = Date.now();
    try { localStorage.setItem("clipforge_job", state.jobId); } catch {}
    $("#progressCard").scrollIntoView({ behavior: "smooth", block: "center" });
    showProgress("queued", 4, "Job " + state.jobId + " queued on GitHub Actions (free runner). This can take several minutes for a long video.");
    await pollJob(state.jobId);
  } catch (e) {
    showError("Network problem starting the job — please try again.");
  }
}

async function pollJob(jobId) {
  for (let n = 0; n < MAX_POLLS; n++) {
    await sleep(n === 0 ? 4000 : POLL_MS);
    let s;
    try {
      const r = await fetch("/api/status?job=" + encodeURIComponent(jobId));
      s = await r.json();
      if (s.error === "backend_not_configured") {
        showProgress("queued", 0, s.message, "Backend not configured");
        return;
      }
      if (!r.ok) continue; // transient — keep polling
    } catch { continue; }
    if (s.status === "done") {
      showProgress("done", 100, "Clips published — download links are live below.", "Done — your clips are ready");
      try { localStorage.removeItem("clipforge_job"); } catch {}
      renderClips(s.clips || [], s.release_url);
      return;
    }
    if (s.status === "error") {
      showProgress("done", 100, s.message || "The job failed on the runner.", "Job failed");
      try { localStorage.removeItem("clipforge_job"); } catch {}
      return;
    }
    if (s.status === "queued") {
      showProgress("queued", 5, "Waiting for a free GitHub Actions runner… job " + jobId);
    } else {
      const [stage, pct] = estimateStage();
      showProgress(stage, Math.max(pct, s.progress || 0),
        "Processing on GitHub Actions — the runner does not report live stages, so progress is an estimate. Job " + jobId);
    }
  }
  showProgress("captions", 92, "Still processing after ~75 minutes, so auto-refresh stopped. Your job " + jobId + " may still finish — reload this page later and the result will be picked up from the saved job id.");
  try { localStorage.setItem("clipforge_job", jobId); } catch {}
}

/* Resume a job that was still running when the page was closed/reloaded. */
(async () => {
  let saved = null;
  try { saved = localStorage.getItem("clipforge_job"); } catch {}
  if (!saved) return;
  state.jobId = saved; state.startedAt = Date.now() - 60000;
  showProgress("queued", 5, "Resumed tracking of job " + saved + "…");
  $("#progressCard").classList.remove("hidden");
  pollJob(saved);
})();

/* ---------- results ---------- */
function fmtTime(s) { s = +s || 0; return Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0"); }
function tagText(tags) { return Array.isArray(tags) ? tags.join(" ") : (tags || ""); }
function renderClips(clips, releaseUrl) {
  const grid = $("#clipsGrid"); grid.innerHTML = "";
  $("#clips").classList.remove("hidden");
  $("#navResults").classList.remove("hidden");
  $("#resultsMeta").textContent = clips.length + " clips ready" + (releaseUrl ? " · GitHub Release" : "");
  clips.forEach((c, i) => {
    const card = document.createElement("article");
    card.className = "card clip-card";
    const tags = tagText(c.hashtags);
    const media = c.thumbnail_url
      ? `<a href="${c.download_url}" target="_blank" rel="noopener" title="Open the clip">
           <img src="${c.thumbnail_url}" alt="Clip poster frame" loading="lazy"></a>`
      : `<video src="${c.download_url}" controls preload="metadata" playsinline></video>`;
    card.innerHTML = `
      <div class="clip-media">${media}
        <span class="score-badge mono">${c.score != null ? "★ " + c.score + "/100 viral" : "Clip " + (i + 1)}</span>
        <span class="dur-badge mono">${fmtTime(c.start)}${c.duration ? " · " + Math.round(c.duration) + "s" : ""}</span>
      </div>
      <div class="clip-body">
        <p class="clip-title">${escapeHtml(c.title || "Clip " + (i + 1))}</p>
        <p class="clip-why">${escapeHtml(c.why || "")}</p>
        <p class="clip-tags mono">${escapeHtml(tags)}</p>
        <div class="clip-actions">
          <a class="btn-dl" href="${c.download_url}" download="${escapeHtml(c.file || "clip-" + (i + 1) + ".mp4")}">Download</a>
          <button class="btn-copy">Copy caption</button>
        </div>
      </div>`;
    card.querySelector(".btn-copy").onclick = (e) => {
      navigator.clipboard?.writeText(`${c.title || ""}\n${tags}`);
      e.target.textContent = "Copied ✓"; setTimeout(() => e.target.textContent = "Copy caption", 1400);
    };
    grid.appendChild(card);
  });
  state.clipsMade += clips.length;
  $("#statClips").textContent = state.clipsMade;
  $("#clips").scrollIntoView({ behavior: "smooth" });
}
function escapeHtml(s) { const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML; }
