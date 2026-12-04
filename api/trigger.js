/* ClipForge — POST /api/trigger
   Starts a real clip job: dispatches the GitHub Actions workflow `clip.yml`
   in the ClipForge repo. The fine-grained PAT lives ONLY in the Vercel
   server-side env var GH_PAT — it is never sent to the browser.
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

function clampInt(v, lo, hi, dflt) {
  const n = parseInt(v, 10);
  return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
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
  const videoUrl = String(body.video_url || opts.video_url || body.url || "").trim();
  if (!validVideoUrl(videoUrl)) {
    return send(res, 400, { error: "invalid_url", message: "Paste a valid YouTube, Vimeo or direct video link." });
  }
  const clips = clampInt(opts.clips ?? opts.clip_count, 1, 10, 3);
  const allowedSecs = [30, 45, 60, 90];
  const secsRaw = parseInt(opts.clip_seconds ?? opts.clip_length, 10);
  const clipSeconds = allowedSecs.includes(secsRaw) ? secsRaw : 45;
  const language = ["auto", "en", "ur", "hi"].includes(opts.language) ? opts.language : "auto";
  const style = ["bold-pop", "clean", "classic", "karaoke"].includes(opts.caption_style) ? opts.caption_style : "bold-pop";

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
  return send(res, 202, { job_id: jobId, status: "queued" });
}
