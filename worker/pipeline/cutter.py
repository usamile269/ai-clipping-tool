"""Cut a moment out of the source and reframe it to 9:16 (1080x1920).

Reframing strategy (free, no ML service needed): centre-weighted crop.
For landscape input we crop a 9:16 window from the horizontal centre —
where speakers sit in most podcasts/streams — then scale. Portrait input
is scaled/padded. Optional .ass captions are burned in the same pass.
"""
from __future__ import annotations

import logging
import os
import subprocess

log = logging.getLogger("clipforge.cutter")


def _escape_ass_path(path: str) -> str:
    return path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def cut_clip(source: str, start: float, duration: float, out_path: str,
             ass_path: str | None = None) -> str:
    # crop: if input is wider than 9:16, crop width to ih*9/16 centred;
    # otherwise keep full width. Then scale to 1080 wide and pad to 1080x1920.
    vf = ("crop='if(gt(iw/ih,9/16),ih*9/16,iw)':'if(gt(iw/ih,9/16),ih,iw*16/9)':"
          "'(iw-ow)/2':'(ih-oh)/2',"
          "scale=1080:1920:force_original_aspect_ratio=decrease,"
          "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black")
    if ass_path and os.path.exists(ass_path):
        vf += f",ass='{_escape_ass_path(os.path.abspath(ass_path))}'"
    cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-i", source,
           "-t", f"{duration:.2f}", "-vf", vf,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out_path]
    log.info("Cutting clip: %s", " ".join(cmd))
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=1800)
    return out_path
