"""Cut a moment out of the source and render a finished 9:16 clip.

Render chain (single FFmpeg pass, all free):
  [optional jump-cut trim/concat] → reframe (crop or blur-pad) →
  fps 30 → [optional punch-in zoom] → EQ polish → burn .ass captions
  (incl. the hook-title event) → accent progress bar at the bottom.
Audio chain: [same trims] → loudnorm → 48 kHz AAC.

Reframing (no ML service needed):
- "crop" (default): centre-weighted 9:16 crop, scale, pad.
- "blur": whole frame scaled to fit, over a blurred blown-up copy of
  itself (classic blurred-background pad).

Jump cuts: detect_silences() + build_keep_ranges() find long silences;
run.py only enables them when word-level caption timestamps exist, and
re-times the captions through captions.make_time_map, so captions stay
in sync on the shortened timeline.
"""
from __future__ import annotations

import array
import logging
import math
import os
import re
import subprocess

log = logging.getLogger("clipforge.cutter")

OUT_W, OUT_H, OUT_FPS = 1080, 1920, 30
ACCENT = "0xF5C518"  # frontend accent; the progress bar uses its YCbCr form


def _escape_ass_path(path: str) -> str:
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _run(cmd: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    log.info("ffmpeg: %s", " ".join(cmd))
    return subprocess.run(cmd, check=True, capture_output=True, text=True,
                          timeout=timeout)


# ---------------------------------------------------------------------------
# Analysis helpers
# ---------------------------------------------------------------------------

def detect_silences(source: str, start: float, duration: float,
                    noise: str = "-38dB", min_silence: float = 0.7) -> list[tuple[float, float]]:
    """Return [(start, end), …] silences inside the segment, clip-relative,
    via ffmpeg silencedetect. Empty list on any failure."""
    cmd = ["ffmpeg", "-ss", f"{start:.2f}", "-i", source, "-t", f"{duration:.2f}",
           "-vn", "-af", f"silencedetect=noise={noise}:d={min_silence}",
           "-f", "null", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:
        log.warning("silencedetect failed: %s", exc)
        return []
    silences: list[tuple[float, float]] = []
    open_start: float | None = None
    for line in proc.stderr.splitlines():
        m = re.search(r"silence_start:\s*([\d.]+)", line)
        if m:
            open_start = float(m.group(1))
            continue
        m = re.search(r"silence_end:\s*([\d.]+)", line)
        if m and open_start is not None:
            silences.append((open_start, float(m.group(1))))
            open_start = None
    if open_start is not None:  # silence runs to the end of the segment
        silences.append((open_start, duration))
    return silences


def build_keep_ranges(silences: list[tuple[float, float]], duration: float,
                      pad: float = 0.06, min_total_frac: float = 0.45,
                      ) -> list[tuple[float, float]] | None:
    """Turn silences into the keep-ranges for jump cuts, or None when jump
    cuts would be unsafe/negligible (too little kept, too little removed,
    or a pathological number of cuts)."""
    removed: list[tuple[float, float]] = []
    for s, e in silences:
        s2, e2 = s + pad, e - pad  # keep a breath at each edge of the cut
        if e2 - s2 >= 0.4:
            removed.append((s2, e2))
    if not removed:
        return None
    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for s, e in removed:
        if s > cursor:
            keep.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < duration:
        keep.append((cursor, duration))
    keep = [(s, e) for s, e in keep if e - s >= 0.3]
    kept_total = sum(e - s for s, e in keep)
    if not keep or len(keep) > 40:
        return None
    if kept_total < max(3.0, min_total_frac * duration):
        return None  # would gut the clip — don't jump-cut
    if duration - kept_total < 0.5:
        return None  # removes almost nothing — not worth the risk
    return keep


def loudest_window(source: str, start: float, duration: float,
                   window: float = 1.5) -> tuple[float, float]:
    """(t0, t1) of the loudest `window`-second span inside the segment,
    clip-relative. Decodes the segment audio to 8 kHz mono PCM and slides
    an RMS window over it in pure Python. Falls back to the segment
    midpoint on any failure or for very short segments."""
    mid = (max(0.0, duration / 2 - window / 2), min(duration, duration / 2 + window / 2))
    if duration <= window + 0.5:
        return mid
    cmd = ["ffmpeg", "-ss", f"{start:.2f}", "-i", source, "-t", f"{duration:.2f}",
           "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=600)
        if proc.returncode != 0 or len(proc.stdout) < 16000:
            return mid
    except Exception as exc:
        log.warning("loudness analysis failed: %s", exc)
        return mid
    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    rate = 8000
    hop = rate // 4                    # 0.25 s steps
    win = int(window * rate)
    # Prefix sums of squares for O(1) window energy.
    prefix = [0.0]
    acc = 0.0
    for v in samples:
        acc += float(v) * float(v)
        prefix.append(acc)
    best_t, best_e = duration / 2 - window / 2, -1.0
    i = 0
    while i + win <= len(samples):
        e = prefix[i + win] - prefix[i]
        if e > best_e:
            best_e, best_t = e, i / rate
        i += hop
    if best_e <= 0:  # digital silence
        return mid
    return (round(best_t, 2), round(min(duration, best_t + window), 2))


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _zoompan(punch: tuple[float, float]) -> str:
    """Smooth punch-in 1.0 → 1.15 → 1.0 across the punch window, driven by
    output frame number (fps is forced to 30 before this filter)."""
    t0, t1 = punch
    ramp = 0.4
    z0, z3 = t0 * OUT_FPS, t1 * OUT_FPS
    z1 = min(z0 + ramp * OUT_FPS, (z0 + z3) / 2)
    z2 = max(z3 - ramp * OUT_FPS, (z0 + z3) / 2)
    rin = max(z1 - z0, 1.0)
    rout = max(z3 - z2, 1.0)
    z = (f"if(lt(on,{z0:.1f}),1,"
         f"if(lt(on,{z1:.1f}),1+0.15*(on-{z0:.1f})/{rin:.1f},"
         f"if(lt(on,{z2:.1f}),1.15,"
         f"if(lt(on,{z3:.1f}),1.15-0.15*(on-{z2:.1f})/{rout:.1f},1))))")
    return (f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d=1:s={OUT_W}x{OUT_H}:fps={OUT_FPS}")


def _framing(fill_mode: str) -> list[str]:
    """Filter steps turning [vbase] into a framed 1080x1920 [fr]."""
    if fill_mode == "blur":
        return [
            "[vbase]split=2[vbg][vfg]",
            f"[vbg]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=increase,"
            f"crop={OUT_W}:{OUT_H},gblur=sigma=42[vbgv]",
            f"[vfg]scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease[vfgv]",
            "[vbgv][vfgv]overlay=(W-w)/2:(H-h)/2[fr]",
        ]
    # crop (default): centre-weighted 9:16 crop, scale, pad.
    return [
        "[vbase]crop='if(gt(iw/ih,9/16),ih*9/16,iw)':'if(gt(iw/ih,9/16),ih,iw*16/9)'"
        ":'(iw-ow)/2':'(ih-oh)/2',"
        f"scale={OUT_W}:{OUT_H}:force_original_aspect_ratio=decrease,"
        f"pad={OUT_W}:{OUT_H}:(ow-iw)/2:(oh-ih)/2:black[fr]",
    ]


def cut_clip(source: str, start: float, duration: float, out_path: str,
             ass_path: str | None = None, fill_mode: str = "crop",
             keep_ranges: list[tuple[float, float]] | None = None,
             punch: tuple[float, float] | None = None) -> str:
    """Render one finished clip. keep_ranges/punch times are clip-relative;
    punch is expressed on the OUTPUT timeline (after jump cuts)."""
    out_duration = (sum(e - s for s, e in keep_ranges)
                    if keep_ranges else duration)
    g: list[str] = []

    # --- base: optional jump-cut trim/concat, else the raw segment -------
    if keep_ranges and len(keep_ranges) == 1:
        s, e = keep_ranges[0]
        g.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[vbase]")
        g.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[abase]")
    elif keep_ranges:
        n = len(keep_ranges)
        g.append(f"[0:v]split={n}" + "".join(f"[vs{i}]" for i in range(n)))
        g.append(f"[0:a]asplit={n}" + "".join(f"[as{i}]" for i in range(n)))
        for i, (s, e) in enumerate(keep_ranges):
            g.append(f"[vs{i}]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[vt{i}]")
            g.append(f"[as{i}]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[at{i}]")
        joined = "".join(f"[vt{i}][at{i}]" for i in range(n))
        g.append(f"{joined}concat=n={n}:v=1:a=1[vbase][abase]")
    else:
        g.append("[0:v]null[vbase]")
        g.append("[0:a]anull[abase]")

    # --- video polish chain ---------------------------------------------
    g += _framing(fill_mode)
    chain = f"[fr]fps={OUT_FPS}"
    if punch:
        chain += "," + _zoompan(punch)
    chain += ",eq=contrast=1.05:saturation=1.15:brightness=0.02"
    if ass_path and os.path.exists(ass_path):
        chain += f",ass='{_escape_ass_path(os.path.abspath(ass_path))}'"
    g.append(chain + "[vpre]")

    # Accent progress bar along the very bottom, width follows play time.
    # NOTE: drawbox's time expressions proved unreliable (evaluated with a
    # NaN timestamp in current FFmpeg builds → bar stuck full-width), so
    # the bar is painted by geq on a thin bottom strip only — geq's T is
    # the real per-frame timestamp, and the strip keeps the cost trivial.
    # Accent #F5C518 in YCbCr ≈ (192, 34, 166).
    dur = max(out_duration, 0.1)
    g.append("[vpre]format=yuv420p,split=2[vmain][vsin]")
    g.append(
        f"[vsin]crop={OUT_W}:16:0:{OUT_H - 16},"
        f"geq=lum='if(gte(Y,8)*lt(X,{OUT_W}*T/{dur:.3f}),192,lum(X,Y))'"
        f":cb='if(gte(Y,4)*lt(X,{OUT_W // 2}*T/{dur:.3f}),34,cb(X,Y))'"
        f":cr='if(gte(Y,4)*lt(X,{OUT_W // 2}*T/{dur:.3f}),166,cr(X,Y))'[vbar]")
    g.append(f"[vmain][vbar]overlay=0:{OUT_H - 16}[vout]")

    # --- audio polish -----------------------------------------------------
    g.append("[abase]loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[aout]")

    cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", source,
           "-filter_complex", ";".join(g),
           "-map", "[vout]", "-map", "[aout]",
           "-t", f"{out_duration:.2f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out_path]
    _run(cmd)
    return out_path


def make_thumbnail(clip_path: str, out_path: str, at: float = 1.0) -> str | None:
    """Poster JPG from ~1s into the finished clip (falls back to 0.3s)."""
    for ts in (at, 0.3):
        try:
            _run(["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", clip_path,
                  "-frames:v", "1", "-q:v", "3", out_path], timeout=120)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 2000:
                return out_path
        except Exception as exc:
            log.warning("thumbnail at %.1fs failed: %s", ts, exc)
    return None
