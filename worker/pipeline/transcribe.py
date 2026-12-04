"""Transcription — 100% free paths, in priority order:

1. faster-whisper running locally (pip install faster-whisper; model is a
   one-time free download from Hugging Face, cached afterwards).
2. Groq free-tier Whisper API — only if GROQ_API_KEY is set AND the
   `requests` package is available.
3. A sidecar .srt next to the source video (user-supplied captions).
4. Stub: evenly-spaced placeholder segments so the rest of the pipeline
   (scoring windows, cutting, caption burn-in) still runs end-to-end.
   This is logged loudly — it is a fallback, not a silent fake.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess

log = logging.getLogger("clipforge.transcribe")


def probe_duration(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def _from_faster_whisper(path: str, language: str | None) -> list[dict] | None:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        log.info("faster-whisper not installed — trying next transcription path")
        return None
    model_name = os.getenv("WHISPER_MODEL", "tiny")
    log.info("Transcribing with faster-whisper model=%s (local, free)", model_name)
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _info = model.transcribe(
        path, language=language, word_timestamps=True, vad_filter=True)
    result = []
    for seg in segments:
        words = [{"start": w.start, "end": w.end, "text": w.word}
                 for w in (seg.words or [])]
        result.append({"start": seg.start, "end": seg.end,
                       "text": seg.text.strip(), "words": words})
    return result


def _from_groq(path: str) -> list[dict] | None:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    try:
        import requests
    except ImportError:
        return None
    log.info("Transcribing via Groq free-tier Whisper API")
    with open(path, "rb") as fh:
        r = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": fh},
            data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json"},
            timeout=600)
    r.raise_for_status()
    return [{"start": s["start"], "end": s["end"], "text": s["text"].strip(), "words": []}
            for s in r.json().get("segments", [])]


_SRT_TS = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)")


def _srt_seconds(ts: str) -> float:
    h, m, s, ms = _SRT_TS.match(ts).groups()
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def _from_sidecar_srt(video_path: str) -> list[dict] | None:
    srt = os.path.splitext(video_path)[0] + ".srt"
    if not os.path.exists(srt):
        return None
    log.info("Using sidecar captions: %s", srt)
    text = open(srt, encoding="utf-8", errors="ignore").read()
    segments = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in block.strip().splitlines() if ln.strip()]
        timing = next((ln for ln in lines if "-->" in ln), None)
        if not timing:
            continue
        a, b = timing.split("-->")
        body = " ".join(ln for ln in lines if "-->" not in ln and not ln.isdigit())
        segments.append({"start": _srt_seconds(a.strip()), "end": _srt_seconds(b.strip()),
                         "text": body, "words": []})
    return segments or None


def _stub(path: str) -> list[dict]:
    log.warning("NO transcription engine available — using STUB segments. "
                "Install faster-whisper or set GROQ_API_KEY for real captions.")
    duration = probe_duration(path)
    step, segments, t = 5.0, [], 0.0
    while t < duration:
        segments.append({"start": t, "end": min(t + step, duration),
                         "text": "Transcription unavailable — install faster-whisper",
                         "words": []})
        t += step
    return segments


def transcribe(path: str, language: str = "auto") -> list[dict]:
    lang = None if language in ("auto", "", None) else language
    for fn in (lambda: _from_faster_whisper(path, lang),
               lambda: _from_groq(path),
               lambda: _from_sidecar_srt(path)):
        try:
            result = fn()
            if result:
                return result
        except Exception as exc:  # one bad path must not kill the job
            log.warning("Transcription path failed (%s) — trying next", exc)
    return _stub(path)
