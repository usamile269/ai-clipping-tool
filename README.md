# ClipForge — AI Clipping Tool (MVP)

Turn one long video into viral **9:16 clips**, automatically: the AI transcribes
the video, finds the moments most likely to go viral, cuts and reframes them,
burns in animated-style captions, and writes a title + hashtags for each clip.
Opus Clip-style workflow, built on a **100% free, open-source stack — no paid
APIs, no card, no keys required** (one optional free Groq key sharpens results).

> Standalone project. It is **not** hosted on, and does not touch, the Ahmad MD
> bot or its VPS.

## Architecture

```
 Browser (Vercel, static)                Worker (any free host / local PC)
 ┌────────────────────────┐   HTTP JSON  ┌──────────────────────────────────┐
 │ index.html + assets/   │ ───────────▶ │ FastAPI  worker/app.py           │
 │ - link / file input    │              │   POST /api/upload               │
 │ - options + styles     │              │   POST /api/process              │
 │ - progress + results   │ ◀─────────── │   GET  /api/status/:id           │
 │ - demo mode if worker  │   clips mp4  │   GET  /api/clips/:id            │
 │   is offline           │              │   GET  /api/download/:id/:file   │
 └────────────────────────┘              └──────────────┬───────────────────┘
                                                       ▼
                              pipeline/  download (yt-dlp) → transcribe
                              (faster-whisper local) → score moments
                              (heuristic + optional Groq) → cut + reframe
                              9:16 (FFmpeg) → burn captions (.ass/libass)
```

Design: **Dark Glassmorphism** — dark zinc `#0c0c0d`, frosted-glass cards,
DM Sans / Inter + DM Mono, monochrome with a single accent. Responsive
(mobile + PC), no heavy frameworks, deploys as plain static files.

## Free-stack table

| Job | Tool | Cost |
|---|---|---|
| Frontend hosting | Vercel (static) | Free tier |
| Upload storage | Vercel Blob (temporary source files) | Free tier |
| Source code | GitHub repo `usamile269/ai-clipping-tool` | Free |
| Video download | yt-dlp | Free / open source |
| Transcription | faster-whisper, runs locally (tiny/base model) | Free / open source |
| Transcription fallback | Groq free-tier Whisper API (only if you add a free key) | Free tier |
| Viral-moment scoring | Built-in heuristic (hooks, questions, emotion, energy) | Free, zero keys |
| Scoring upgrade (optional) | Groq free-tier LLM re-ranking (`GROQ_API_KEY`) | Free tier |
| Cutting / reframing / captions | FFmpeg + libass (`.ass` karaoke-style captions) | Free / open source |
| Worker hosting | Local PC, Hugging Face Spaces, Render free, etc. | Free tier |

## Run it locally

**Frontend** — any static server:

```bash
cd ai-clipping-tool
python3 -m http.server 5173        # then open http://localhost:5173
```

**Worker:**

```bash
cd worker
sudo apt install ffmpeg            # needs libass (standard Ubuntu ffmpeg has it)
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --host 0.0.0.0 --port 8000
```

Then in the page, Worker URL = `http://localhost:8000` (the default).
Optional: copy `.env.example` to `.env` and add a free `GROQ_API_KEY`.

**Smoke test** (no network, no keys — generates a 20s test video and renders
a real captioned 9:16 clip):

```bash
cd worker && python3 tests/test_pipeline.py
```

**CLI:**

```bash
cd worker && python -m pipeline.run /path/to/video.mp4 5 45
```

## Live architecture (v0.2) — GitHub Actions is the free worker

```
Browser ─▶ Vercel /api/trigger ─▶ GitHub Actions workflow `clip.yml`
                                        (free on this public repo:
                                         yt-dlp → whisper → score →
                                         FFmpeg 9:16 + captions)
                                              │
Website ◀─ Vercel /api/status ◀── GitHub Release `job-<job_id>`
                                   (clips .mp4 + metadata.json)
```

The PAT is held **server-side only** in Vercel env `GH_PAT`; the browser
never sees it. The local FastAPI worker (`worker/app.py`) remains an
alternative for running the same pipeline on your own machine.

### One-time setup (owner only)

1. **Create a fine-grained GitHub PAT:** GitHub → Settings → Developer
   settings → Personal access tokens → *Fine-grained tokens* → Generate.
   - Resource owner: `usamile269`; Repository access: **Only select
     repositories → `ai-clipping-tool`**.
   - Repository permissions: **Actions: Read and write** and
     **Contents: Read and write** (Contents is needed to publish the
     clips as Releases). Metadata (read) is added automatically.
   - Copy the token once — GitHub won't show it again.
2. **Add it to Vercel:** project `ai-clipping-tool` → Settings →
   Environment Variables → add `GH_PAT` = the token (Production), then
   **redeploy** so the serverless functions pick it up.
3. Done — the site now makes real clips. Without `GH_PAT` the API returns
   a clear `backend_not_configured` error and the page shows it honestly
   (no demo/fake clips).

## Upload mode (v0.3) — the reliable path

YouTube blocks the free Actions runner's IP range ("Sign in to confirm
you're not a bot"), so **link jobs for YouTube videos fail at download**.
Upload mode — the tab the site opens on — works end to end:

```
Browser ── direct client upload ──▶ Vercel Blob (free tier, temporary)
   │                                     │ plain https file URL
   └─▶ /api/trigger {source_type:"upload", blob_url} ─▶ same clip.yml job
```

- `/api/blob-upload` issues short-lived client-upload tokens via
  `@vercel/blob` (`handleUpload`): **video files only, max 500 MB**,
  token payload carries nothing sensitive.
- `/api/trigger` only accepts blob URLs on `*.vercel-storage.com` /
  `*.blob.vercel-storage.com` hosts, then passes the URL to the
  workflow as its `video_url` input; the pipeline downloads it directly
  (no yt-dlp extraction for direct file URLs).
- **One-time setup:** in the Vercel project open **Storage → Create →
  Blob**, connect the store to the project (this auto-sets
  `BLOB_READ_WRITE_TOKEN`), then redeploy. Until then, uploads return
  an honest `blob_not_configured` error; link mode is unaffected.
- The uploaded file is **temporary** working storage — delete blobs you
  no longer need; the finished clips live in the GitHub Release as
  usual (and are public, like link-mode clips).

## Editing features (every clip, both modes)

All free, all FFmpeg, in one render pass (`worker/pipeline/`):

- **Hook title** — the clip's generated title as big bold text over the
  first ~2.5 s, with a fade + subtle scale-in (an ASS `Hook` event).
- **Punch-in zoom** — a smooth 1.0→1.15→1.0 zoompan on the loudest
  ~1.5 s of the segment (pure-Python RMS audio analysis; midpoint
  fallback when analysis is unavailable).
- **Jump cuts** — silences ≥ ~0.7 s are removed (silencedetect +
  trim/concat) and captions are re-timed through the exact same
  keep-ranges, so sync is preserved. Applied **only** when word-level
  timestamps exist — otherwise the clip renders uncut rather than risk
  caption drift.
- **Progress bar** — a thin accent-yellow bar along the bottom edge
  that fills with playback (geq painted on the bottom strip; drawbox's
  time expressions proved unreliable in current FFmpeg builds).
- **Polish** — `eq=contrast=1.05:saturation=1.15:brightness=0.02`,
  `loudnorm=I=-16:TP=-1.5:LRA=11`, output stays 1080×1920 @ 30 fps.
- **Fill mode** — *Crop* (centre-crop fills the frame) or *Blur pad*
  (whole video fits over a blurred copy of itself); one select on the
  site serves both tabs.
- **Thumbnail** — a poster JPG (~1 s frame) per clip, named in
  `metadata.json` (`thumbnail`) and shown in the results grid.

### Workflow wiring still needed in `clip.yml` (managed separately)

The code is ready; two small workflow additions light everything up:

- a `fill_mode` input (default `"crop"`) forwarded to the worker as
  `--fill-mode "${{ inputs.fill_mode }}"`. Until it exists,
  `/api/trigger` deliberately does **not** send the input (GitHub
  rejects dispatches carrying undeclared inputs) and clips use crop.
- add `output/*.jpg` to both `gh release` commands in the publish step
  so poster thumbnails ship as release assets (the site falls back to
  the video element until they are published).

### Limits & privacy (read this)

- **Videos up to 45 minutes** — longer videos are rejected by the runner.
- **Free = slow:** CPU transcription + rendering on a shared runner takes
  minutes. GitHub Actions minutes are free for public repos.
- **⚠️ Privacy: this is a public repo, so every clip published as a
  Release is PUBLIC** — anyone with the link can download it. Never run
  private/personal videos through the live site.
- Reframing is centre-crop (no face-tracking yet); no auto-posting yet —
  clips download ready to post.

## Free-tier limitations (honest list)

- **Slow:** CPU transcription + rendering takes minutes, not seconds, on free
  hardware. The `tiny` Whisper model is fastest; `base`/`small` are better
  but slower (set `WHISPER_MODEL`).
- **Free hosts sleep / cap usage:** Render free sleeps when idle; HF Spaces
  free CPU is shared. Expect queues, not instant results, at scale.
- **Heuristic ≠ Opus's trained model:** without a Groq key, moment picking is
  keyword/energy based. Good for podcasts/talking videos, weaker for
  gameplay or music.
- **Reframing is centre-crop:** no face-tracking yet — speakers far off-centre
  can be cropped out. Face-aware crop is the top v2 item.
- **No auto-posting yet:** clips download ready to post; direct
  Shorts/TikTok/Reels posting is a v2 feature.
- If no transcription engine is available the worker still completes the job
  with clearly-labelled placeholder captions (install `faster-whisper` for
  real ones) — check the worker log.

## Repo layout

```
index.html · assets/        Frontend (Vercel static, Upload + Link tabs)
package.json                Pins @vercel/blob for the serverless functions
api/trigger.js              Starts a job (link URL or validated Blob URL)
api/status.js               Job status + clips from the GitHub Release
api/blob-upload.js          Vercel Blob client-upload token endpoint
vercel.json                 Vercel config
worker/app.py               FastAPI endpoints + job state (local alternative)
worker/run_job.py           Actions entry point (URL → clips + metadata.json)
worker/pipeline/            download · transcribe · score · captions · cutter · run
worker/tests/               End-to-end smoke test
worker/requirements.txt · .env.example
```
