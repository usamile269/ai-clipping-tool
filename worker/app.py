"""ClipForge worker — FastAPI app (100% free stack).

Run:  uvicorn app:app --host 0.0.0.0 --port 8000
Endpoints:
  GET  /health
  POST /api/upload            (multipart file)        -> {job_id}
  POST /api/process           {url} or {job_id} + opts -> {job_id}
  GET  /api/status/{job_id}                           -> {status, stage, progress, message}
  GET  /api/clips/{job_id}                            -> {job_id, clips: [...]}
  GET  /api/download/{job_id}/{file}                  -> mp4 file
Jobs run on a background thread; state lives on disk under ./jobs so a
restart does not lose finished clips.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

from pipeline.run import JOBS_ROOT, job_dir, run_pipeline

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
app = FastAPI(title="ClipForge Worker", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])

_jobs: dict[str, dict] = {}


class ProcessRequest(BaseModel):
    url: str | None = None
    job_id: str | None = None
    clip_count: int = 5
    clip_length: int = 45
    caption_style: str = "bold-pop"
    language: str = "auto"


@app.get("/health")
def health():
    return {"ok": True, "service": "clipforge-worker", "version": "0.1.0"}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    job_id = uuid.uuid4().hex[:12]
    dest = os.path.join(job_dir(job_id), "upload" + os.path.splitext(file.filename or ".mp4")[1])
    with open(dest, "wb") as fh:
        while chunk := await file.read(1 << 20):
            fh.write(chunk)
    _jobs[job_id] = {"status": "uploaded", "stage": "download", "progress": 4,
                     "message": "File received", "upload_path": dest}
    return {"job_id": job_id}


def _run(job_id: str, req: ProcessRequest):
    def on_stage(stage, pct, msg):
        _jobs[job_id].update(stage=stage, progress=pct, message=msg)
    try:
        _jobs[job_id].update(status="processing")
        upload_path = _jobs.get(job_id, {}).get("upload_path")
        run_pipeline(job_id, req.model_dump(), source_url=req.url,
                     source_file=upload_path if not req.url else None,
                     on_stage=on_stage)
        _jobs[job_id].update(status="done", stage="done", progress=100)
    except Exception as exc:  # surface the real error to the UI
        logging.exception("Job %s failed", job_id)
        _jobs[job_id].update(status="error", message=str(exc)[:400])


@app.post("/api/process")
def process(req: ProcessRequest, background: BackgroundTasks):
    if not req.url and not req.job_id:
        raise HTTPException(400, "Provide a url or a job_id from /api/upload")
    job_id = req.job_id or uuid.uuid4().hex[:12]
    _jobs.setdefault(job_id, {})
    _jobs[job_id].update(status="processing", stage="download", progress=2, message="Queued")
    background.add_task(_run, job_id, req)
    return {"job_id": job_id}


@app.get("/api/status/{job_id}")
def status(job_id: str):
    job = _jobs.get(job_id)
    if job is None:  # worker restarted — infer from disk
        if os.path.exists(os.path.join(JOBS_ROOT, job_id, "clips.json")):
            return {"status": "done", "stage": "done", "progress": 100, "message": ""}
        raise HTTPException(404, "Unknown job")
    return {"status": job.get("status", "processing"), "stage": job.get("stage", "download"),
            "progress": job.get("progress", 0), "message": job.get("message", "")}


@app.get("/api/clips/{job_id}")
def clips(job_id: str):
    path = os.path.join(JOBS_ROOT, job_id, "clips.json")
    if not os.path.exists(path):
        raise HTTPException(404, "Clips not ready yet")
    import json
    with open(path, encoding="utf-8") as f:
        return json.load(f)


@app.get("/api/download/{job_id}/{filename}")
def download(job_id: str, filename: str):
    if "/" in filename or ".." in filename:
        raise HTTPException(400, "Bad filename")
    path = os.path.join(JOBS_ROOT, job_id, "clips", filename)
    if not os.path.exists(path):
        raise HTTPException(404, "Clip not found")
    return FileResponse(path, media_type="video/mp4", filename=filename)
