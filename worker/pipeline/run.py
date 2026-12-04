"""Pipeline orchestrator — used by the FastAPI app and as a CLI.

CLI:  python -m pipeline.run <video-file-or-url> [clip_count] [clip_length]
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import uuid
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline import captions, cutter, download, score, transcribe  # noqa: E402

log = logging.getLogger("clipforge.run")
JOBS_ROOT = os.getenv("CLIPFORGE_JOBS", os.path.join(os.path.dirname(__file__), "..", "jobs"))


def job_dir(job_id: str) -> str:
    path = os.path.abspath(os.path.join(JOBS_ROOT, job_id))
    os.makedirs(os.path.join(path, "clips"), exist_ok=True)
    return path


def run_pipeline(job_id: str, opts: dict, source_url: str | None = None,
                 source_file: str | None = None,
                 on_stage: Callable[[str, int, str], None] | None = None) -> dict:
    """Run the full pipeline for a job. Returns the clips metadata dict."""
    def stage(name, pct, msg=""):
        log.info("[%s] %s %s", job_id, name, msg)
        if on_stage:
            on_stage(name, pct, msg)

    base = job_dir(job_id)
    clip_count = int(opts.get("clip_count", 5))
    clip_length = float(opts.get("clip_length", 45))
    style = opts.get("caption_style", "bold-pop")
    language = opts.get("language", "auto")

    if source_url:
        stage("download", 8, "Downloading video")
        source = download.download(source_url, base)
    elif source_file:
        stage("download", 8, "Using uploaded file")
        dest = os.path.join(base, "source" + os.path.splitext(source_file)[1])
        if os.path.abspath(source_file) != os.path.abspath(dest):
            shutil.copyfile(source_file, dest)
        source = dest
    else:
        raise ValueError("Provide either source_url or source_file")

    duration = transcribe.probe_duration(source)
    stage("transcribe", 30, "Transcribing speech")
    segments = transcribe.transcribe(source, language)
    with open(os.path.join(base, "transcript.json"), "w", encoding="utf-8") as f:
        json.dump(segments, f, ensure_ascii=False, indent=1)

    stage("score", 52, "Scoring viral moments")
    moments = score.select_moments(segments, clip_count, clip_length, duration)

    clips = []
    for i, m in enumerate(moments):
        pct = 58 + int(38 * (i + 1) / max(len(moments), 1))
        stage("cut" if i == 0 else "captions", pct, f"Rendering clip {i + 1}/{len(moments)}")
        ass = captions.write_ass(segments, m["start"], m["end"], style,
                                 os.path.join(base, "clips", f"clip-{i + 1}.ass"))
        out = os.path.join(base, "clips", f"clip-{i + 1}.mp4")
        cutter.cut_clip(source, m["start"], m["duration"], out, ass)
        clips.append({
            "index": i + 1, "file": f"clip-{i + 1}.mp4",
            "title": m["title"], "score": m["score"], "why": m["why"],
            "hashtags": m["hashtags"], "start": m["start"], "duration": m["duration"],
            "download_url": f"/api/download/{job_id}/clip-{i + 1}.mp4",
        })
    stage("done", 100, "All clips ready")
    meta = {"job_id": job_id, "source_duration": round(duration, 1), "clips": clips}
    with open(os.path.join(base, "clips.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return meta


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    src = sys.argv[1]
    opts = {"clip_count": int(sys.argv[2]) if len(sys.argv) > 2 else 3,
            "clip_length": float(sys.argv[3]) if len(sys.argv) > 3 else 30,
            "caption_style": "bold-pop", "language": "auto"}
    jid = uuid.uuid4().hex[:12]
    kwargs = {"source_url": src} if src.startswith("http") else {"source_file": src}
    print(json.dumps(run_pipeline(jid, opts, **kwargs), indent=1))
