/* ClipForge — POST /api/trigger
   Starts a real clip job: dispatches the GitHub Actions workflow `clip.yml`
   in the ClipForge repo. Accepts either {video_url} (link mode) or
   {source_type:"upload", blob_url, filename} (upload mode — the file
   already sits in Vercel Blob; its URL is passed to the workflow as the
   video_url input and the pipeline downloads it directly).
   The fine-grained PAT lives ONLY in the Vercel server-side env var
   GH_PAT — it is never sent to the browser.
   Optional env overrides: GH_OWNER, GH_REPO, GH_WORKFLOW, GH_REF. */
"use strict";

const OWNER = process.env.GH_OWNER || "usamile269";
const REPO = process.env.GH_REPO || "ai-clipping-tool";
const WORKFLOW = process.env.GH_WORKFLOW || "clip.yml";
const REF = process.env.GH_REF || "main";

function send(res, code, obj) {
  res.statusCode = code;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(obj));
}

function validVideoUrl(raw) {
  let u;
  try { u = new URL(raw); } catch { return false; }
  if (!/^https?:$/.test(u.protocol)) return false;
  const host = u.hostname.replace(/^www\.|^m\./, "");
  if (["youtube.com", "youtu.be", "vimeo.com", "player.vimeo.com"].includes(host)) return true;
  return /\.(mp4|mov|webm|mkv|m4v)(\?|#|$)/i.test(u.pathname + u.search);
}

/* Upload mode: the file was uploaded by the browser straight to Vercel
   Blob (see api/blob-upload.js). Only accept genuine Blob public URLs —
   https on a *.vercel-storage.com / *.blob.vercel-storage.com host —
   so this endpoint can't be used to make the runner fetch arbitrary
   internal/arbitrary URLs under the "upload" label. */
function validBlobUrl(raw) {
  let u;
  try { u = new URL(raw); } catch { return false; }
  if (u.protocol !== "https:") return false;
  const host = u.hostname.toLowerCase();
  return host.endsWith(".vercel-storage.com") || host.endsWith(".blob.vercel-storage.com");
}

function clampInt(v, lo, hi, dflt) {
  const n = parseInt(v, 10);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
}

/* clip.yml is managed separately and may not declare a `fill_mode`
   input yet — and GitHub REJECTS a workflow_dispatch that carries an
   undeclared input (422, whole job fails). So only include optional
   inputs the workflow file actually declares. Checked once per cold
   start against the repo contents; any failure → omit (the worker
   defaults safely to crop). */
let workflowTextPromise = null;
async function workflowDeclares(token, inputName) {
  if (!workflowTextPromise) {
    workflowTextPromise = (async () => {
      try {
        const r = await fetch(
          `https://api.github.com/repos/${OWNER}/${REPO}/contents/.github/workflows/${WORKFLOW}?ref=${REF}`,
          { headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "ClipForge" } }
        );
        if (!r.ok) return "";
        const data = await r.json();
        return Buffer.from(data.content || "", "base64").toString("utf8");
      } catch { return ""; }
    })();
  }
  const text = await workflowTextPromise;
  return text.includes(inputName + ":");
}

export default async function handler(req, res) {
  if (req.method !== "POST") return send(res, 405, { error: "method_not_allowed" });
  const token = process.env.GH_PAT;
  if (!token) {
    return send(res, 500, {
      error: "backend_not_configured",
      message: "Backend not configured: the site owner needs to set the GH_PAT environment variable in Vercel (see README setup).",
    });
  }
  let body = req.body;
  if (typeof body === "string") { try { body = JSON.parse(body); } catch { body = {}; } }
  body = body || {};
  const opts = body.options || body;
  /* Two source kinds, one workflow: the Actions job always receives the
     source as its `video_url` input — for uploads that is the Blob URL
     (a plain https file URL the pipeline downloads directly). */
  const sourceType = String(body.source_type || opts.source_type || "").trim().toLowerCase();
  let videoUrl;
  if (sourceType === "upload" || body.blob_url || opts.blob_url) {
    const blobUrl = String(body.blob_url || opts.blob_url || "").trim();
    if (!validBlobUrl(blobUrl)) {
      return send(res, 400, { error: "invalid_blob_url", message: "Upload is missing or its link is not a Vercel Blob URL." });
    }
    videoUrl = blobUrl;
    const filename = String(body.filename || opts.filename || "").trim();
    if (filename) console.log("upload job source:", filename, "→", blobUrl);
  } else {
    videoUrl = String(body.video_url || opts.video_url || body.url || "").trim();
    if (!validVideoUrl(videoUrl)) {
      return send(res, 400, { error: "invalid_url", message: "Paste a valid YouTube, Vimeo or direct video link." });
    }
  }
  const clips = clampInt(opts.clips ?? opts.clip_count, 1, 10, 3);
  const allowedSecs = [30, 45, 60, 90];
  const secsRaw = parseInt(opts.clip_seconds ?? opts.clip_length, 10);
  const clipSeconds = allowedSecs.includes(secsRaw) ? secsRaw : 45;
  const language = ["auto", "en", "ur", "hi"].includes(opts.language) ? opts.language : "auto";
  const style = ["bold-pop", "clean", "classic", "karaoke"].includes(opts.caption_style) ? opts.caption_style : "bold-pop";
  const fillMode = ["crop", "blur"].includes(opts.fill_mode) ? opts.fill_mode : "crop";

  const jobId = Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  try {
    const r = await fetch(
      `https://api.github.com/repos/${OWNER}/${REPO}/actions/workflows/${WORKFLOW}/dispatches`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "ClipForge",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ref: REF,
          inputs: {
            video_url: videoUrl,
            clips: String(clips),
            clip_seconds: String(clipSeconds),
            language,
            caption_style: style,
            job_id: jobId,
            // Only sent once clip.yml declares the input (see above);
            // until then the worker's crop default applies.
            ...((await workflowDeclares(token, "fill_mode")) ? { fill_mode: fillMode } : {}),
          },
        }),
      }
    );
    if (r.status !== 204) {
      const detail = (await r.text()).slice(0, 300);
      console.error("workflow dispatch failed", r.status, detail);
      return send(res, 502, { error: "dispatch_failed", message: "Could not start the clip job on GitHub. Please try again in a minute." });
    }
  } catch (e) {
    console.error("dispatch error", e);
    return send(res, 502, { error: "dispatch_failed", message: "Could not reach GitHub. Please try again." });
  }
  return send(res, 202, {
    job_id: jobId, status: "queued",
    source_type: sourceType === "upload" || body.blob_url || opts.blob_url ? "upload" : "link",
  });
}
