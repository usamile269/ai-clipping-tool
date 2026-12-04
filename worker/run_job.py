"""Thin CLI shim for the GitHub Actions worker (and local dry runs).

Wraps pipeline.run.run_pipeline without changing its core logic:
- optionally checks the source duration first and rejects videos
  longer than --max-minutes (default 45),
- copies the finished clips into --output-dir,
- writes --output-dir/metadata.json: {job_id, source_duration, clips:[{
  file, title, score, why, hashtags, start, duration, size}]}.

Usage:
  python run_job.py --url https://youtu.be/… --job-id abc123 \
      --clips 3 --clip-seconds 45 --language auto \
      --caption-style bold-pop --output-dir output
  python run_job.py --file /path/video.mp4 …   (local testing)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

MAX_MINUTES_DEFAULT = 45.0


def url_duration(url: str) -> float | None:
    """Best-effort duration (seconds) via yt-dlp without downloading.

    Delegates to pipeline.download.get_duration, which rotates the same
    YouTube player clients as the download itself and logs yt-dlp's
    output tail on failure. Returns None if every attempt fails
    (caller warns and continues).
    """
    try:
        from pipeline.download import get_duration
        return get_duration(url)
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="ClipForge one-shot job runner")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--url", help="Video URL (YouTube / Vimeo / direct media)")
    src.add_argument("--file", help="Local video file (testing)")
    ap.add_argument("--job-id", required=True)
    ap.add_argument("--clips", type=int, default=3)
    ap.add_argument("--clip-seconds", type=float, default=45)
    ap.add_argument("--language", default="auto")
    ap.add_argument("--caption-style", default="bold-pop")
    ap.add_argument("--fill-mode", default="crop", choices=("crop", "blur"),
                    help="9:16 framing: centre-crop (default) or blurred pad. "
                         "The workflow only passes this once clip.yml declares "
                         "a fill_mode input; the crop default is safe until then.")
    ap.add_argument("--output-dir", default="output")
    ap.add_argument("--max-minutes", type=float, default=MAX_MINUTES_DEFAULT)
    args = ap.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", args.job_id):
        print(f"ERROR: invalid job_id {args.job_id!r}", file=sys.stderr)
        return 2
    max_seconds = args.max_minutes * 60

    # Duration cap — check before doing any heavy work.
    duration = None
    if args.url:
        duration = url_duration(args.url)
    else:
        from pipeline import transcribe
        duration = transcribe.probe_duration(args.file)
    if duration is not None and duration > max_seconds:
        print(f"ERROR: video is {duration / 60:.1f} min long — this free tool "
              f"accepts videos up to {args.max_minutes:.0f} min. "
              "Please use a shorter video.", file=sys.stderr)
        return 3
    if duration is None:
        print("WARNING: could not read duration up-front; the pipeline will "
              "still run, the cap could not be pre-checked.", file=sys.stderr)

    # Keep pipeline job state inside the output area's sibling work dir.
    out_dir = os.path.abspath(args.output_dir)
    os.makedirs(out_dir, exist_ok=True)
    os.environ["CLIPFORGE_JOBS"] = os.path.join(out_dir, "_jobs")

    from pipeline.run import run_pipeline, job_dir
    opts = {"clip_count": max(1, min(args.clips, 10)),
            "clip_length": args.clip_seconds,
            "caption_style": args.caption_style,
            "language": args.language,
            "fill_mode": args.fill_mode}
    kwargs = {"source_url": args.url} if args.url else {"source_file": os.path.abspath(args.file)}
    meta = run_pipeline(args.job_id, opts, **kwargs)

    clips = []
    src_clips_dir = os.path.join(job_dir(args.job_id), "clips")
    for c in meta.get("clips", []):
        src_file = os.path.join(src_clips_dir, c["file"])
        if not os.path.exists(src_file):
            continue
        dest = os.path.join(out_dir, c["file"])
        shutil.copyfile(src_file, dest)
        entry = {"file": c["file"], "title": c.get("title", ""),
                 "score": c.get("score"), "why": c.get("why", ""),
                 "hashtags": c.get("hashtags", ""),
                 "start": c.get("start"), "duration": c.get("duration"),
                 "size": os.path.getsize(dest)}
        # Poster thumbnail (clip-N.jpg) rides along so it can be published
        # as a release asset next to the mp4.
        thumb_name = c.get("thumbnail")
        if thumb_name:
            thumb_src = os.path.join(src_clips_dir, thumb_name)
            if os.path.exists(thumb_src):
                shutil.copyfile(thumb_src, os.path.join(out_dir, thumb_name))
                entry["thumbnail"] = thumb_name
        clips.append(entry)
    if not clips:
        print("ERROR: pipeline finished but produced no clips.", file=sys.stderr)
        return 4

    final = {"job_id": args.job_id,
             "source_duration": meta.get("source_duration"),
             "source_url": args.url, "clips": clips}
    with open(os.path.join(out_dir, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump(final, f, ensure_ascii=False, indent=1)
    shutil.rmtree(os.path.join(out_dir, "_jobs"), ignore_errors=True)
    print(json.dumps(final, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
