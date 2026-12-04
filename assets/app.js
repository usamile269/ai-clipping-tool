/* ClipForge frontend — fully working flow.
   The form calls /api/trigger (Vercel serverless, which dispatches a free
   GitHub Actions job), then polls /api/status until the job's GitHub
   Release appears, and renders the real clips. There is NO demo mode:
   if the backend is not configured, the user sees an honest error. */
"use strict";
const $ = (s) => document.querySelector(s);
const state = { style: "bold-pop", jobId: null, clipsMade: 0, startedAt: 0 };
const POLL_MS = 10000;
const MAX_POLLS = 450; // ~75 minutes of polling, then we stop with a note

$("#stylePicker").addEventListener("click", e => {
  const chip = e.target.closest(".style-chip"); if (!chip) return;
  document.querySelectorAll(".style-chip").forEach(c => c.classList.remove("active"));
  chip.classList.add("active"); state.style = chip.dataset.style;
});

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

/* ---------- main flow ---------- */
$("#processBtn").onclick = async () => {
  const err = $("#formError"); err.classList.add("hidden");
  const source = $("#urlInput").value.trim();
  if (!/^https?:\/\/.+/i.test(source)) return fail("Paste a valid video link first.");
  const opts = {
    video_url: source,
    clips: +$("#clipCount").value, clip_seconds: +$("#clipLength").value,
    language: $("#language").value, caption_style: state.style,
  };
  const btn = $("#processBtn"); btn.disabled = true; btn.textContent = "Starting job…";
  try {
    const r = await fetch("/api/trigger", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      if (data.error === "backend_not_configured") {
        showProgress("queued", 0, "", "Backend not configured");
        $("#progressNote").textContent = data.message || "Backend not configured — the site owner needs to finish the one-time setup (see README). No clips were made.";
        return fail("Backend not configured — setup is not finished yet. No fake clips here: nothing was processed.");
      }
      return fail(data.message || "Could not start the job. Check the link and try again.");
    }
    state.jobId = data.job_id; state.startedAt = Date.now();
    try { localStorage.setItem("clipforge_job", state.jobId); } catch {}
    $("#progressCard").scrollIntoView({ behavior: "smooth", block: "center" });
    showProgress("queued", 4, "Job " + state.jobId + " queued on GitHub Actions (free runner). This can take several minutes for a long video.");
    await pollJob(state.jobId);
  } catch (e) {
    fail("Network problem starting the job — please try again.");
  } finally {
    btn.disabled = false; btn.innerHTML = "✂&nbsp; Create my clips";
  }
  function fail(msg) { err.textContent = msg; err.classList.remove("hidden"); }
};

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
    card.innerHTML = `
      <div class="clip-media"><video src="${c.download_url}" controls preload="metadata" playsinline></video>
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
