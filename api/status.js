/* ClipForge — GET /api/status?job=<job_id>
   Real job state, two sources (token stays server-side in GH_PAT):
   1. If a GitHub Release tagged `job-<job_id>` exists → done, with the
      release assets (public download URLs) + parsed metadata.json.
   2. Otherwise the workflow run whose display title contains the job_id
      (the workflow's run-name includes it) → queued / running / error. */
"use strict";

const OWNER = process.env.GH_OWNER || "usamile269";
const REPO = process.env.GH_REPO || "ai-clipping-tool";
const WORKFLOW = process.env.GH_WORKFLOW || "clip.yml";

function send(res, code, obj) {
  res.statusCode = code;
  res.setHeader("Content-Type", "application/json");
  res.end(JSON.stringify(obj));
}

export default async function handler(req, res) {
  if (req.method !== "GET") return send(res, 405, { error: "method_not_allowed" });
  const token = process.env.GH_PAT;
  if (!token) {
    return send(res, 500, {
      error: "backend_not_configured",
      message: "Backend not configured: the site owner needs to set the GH_PAT environment variable in Vercel (see README setup).",
    });
  }
  const job = String((req.query && req.query.job) || new URL(req.url, "http://x").searchParams.get("job") || "").trim();
  if (!/^[A-Za-z0-9_-]{4,64}$/.test(job)) {
    return send(res, 400, { error: "invalid_job", message: "Missing or invalid job id." });
  }
  const gh = (path) => fetch(`https://api.github.com/repos/${OWNER}/${REPO}${path}`, {
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "ClipForge",
    },
  });

  try {
    // 1) Finished? A release with this job's tag is the source of truth.
    const rel = await gh(`/releases/tags/job-${encodeURIComponent(job)}`);
    if (rel.ok) {
      const release = await rel.json();
      const assets = (release.assets || []).map((a) => ({
        name: a.name, size: a.size, download_url: a.browser_download_url,
      }));
      let metadata = null;
      const metaAsset = assets.find((a) => a.name === "metadata.json");
      if (metaAsset) {
        try {
          const m = await fetch(metaAsset.download_url);
          if (m.ok) metadata = await m.json();
        } catch { /* metadata is a bonus; assets alone still complete the job */ }
      }
      const metaByFile = {};
      (metadata && metadata.clips || []).forEach((c) => { metaByFile[c.file] = c; });
      const clips = assets
        .filter((a) => /\.mp4$/i.test(a.name))
        .map((a) => {
          const m = metaByFile[a.name] || {};
          const thumbAsset = m.thumbnail
            ? assets.find((x) => x.name === m.thumbnail) : null;
          return {
            file: a.name, title: m.title || a.name.replace(/\.mp4$/i, ""),
            score: m.score ?? null, why: m.why || "", hashtags: m.hashtags || "",
            start: m.start ?? 0, duration: m.duration ?? null,
            size: a.size, download_url: a.download_url,
            thumbnail: m.thumbnail || null,
            thumbnail_url: thumbAsset ? thumbAsset.download_url : null,
          };
        });
      return send(res, 200, {
        job_id: job, status: "done", stage: "done", progress: 100,
        release_url: release.html_url, assets, metadata, clips,
      });
    }

    // 2) Still working? Find the workflow run for this job.
    const runsRes = await gh(`/actions/workflows/${WORKFLOW}/runs?event=workflow_dispatch&per_page=30`);
    if (runsRes.ok) {
      const data = await runsRes.json();
      const run = (data.workflow_runs || []).find(
        (r) => (r.display_title || r.name || "").includes(job)
      );
      if (run) {
        if (run.status === "queued" || run.status === "waiting" || run.status === "pending") {
          return send(res, 200, { job_id: job, status: "queued", stage: "download", progress: 5, run_url: run.html_url });
        }
        if (run.status === "in_progress") {
          return send(res, 200, { job_id: job, status: "running", stage: "cut", progress: 55, run_url: run.html_url });
        }
        if (run.status === "completed") {
          if (run.conclusion === "success") {
            // Workflow finished; the release is being published / just landed.
            return send(res, 200, { job_id: job, status: "running", stage: "captions", progress: 92, run_url: run.html_url });
          }
          return send(res, 200, {
            job_id: job, status: "error", stage: "done", progress: 100, run_url: run.html_url,
            message: `The clip job ${run.conclusion || "ended"} on GitHub — common causes: video longer than 45 min, an unsupported link, or the runner hit a limit. Try a shorter video.`,
          });
        }
      }
    }
    // No run visible yet — dispatches take a few seconds to appear.
    return send(res, 200, { job_id: job, status: "queued", stage: "download", progress: 3 });
  } catch (e) {
    console.error("status error", e);
    return send(res, 502, { error: "status_failed", message: "Could not check job status. Retrying…" });
  }
}
