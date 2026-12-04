"""Download a source video — free tools only.

Prefers yt-dlp (handles YouTube and 1,000+ sites). Falls back to a plain
HTTP download for direct media links (.mp4/.mov/.webm/.mkv).
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import urllib.request
from urllib.parse import urlparse

log = logging.getLogger("clipforge.download")
DIRECT_EXTS = (".mp4", ".mov", ".webm", ".mkv", ".m4v")


def download(url: str, dest_dir: str) -> str:
    """Download `url` into dest_dir and return the local file path."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Only http(s) URLs are supported")
    os.makedirs(dest_dir, exist_ok=True)
    out_tpl = os.path.join(dest_dir, "source.%(ext)s")

    cmd = None
    if shutil.which("yt-dlp"):
        cmd = ["yt-dlp"]
    else:
        try:
            import yt_dlp  # noqa: F401
            cmd = ["python3", "-m", "yt_dlp"]
        except ImportError:
            cmd = None
    if cmd:
        log.info("Downloading with yt-dlp: %s", url)
        subprocess.run(cmd + ["-f", "bv*+ba/b", "--merge-output-format", "mp4",
                              "--no-playlist", "-o", out_tpl, url],
                       check=True, capture_output=True, text=True, timeout=1800)
    elif urlparse(url).path.lower().endswith(DIRECT_EXTS):
        dest = os.path.join(dest_dir, "source" + os.path.splitext(urlparse(url).path)[1])
        log.info("Direct download: %s", url)
        urllib.request.urlretrieve(url, dest)  # noqa: S310 - scheme validated above
        return dest
    else:
        raise RuntimeError("yt-dlp is not installed and the URL is not a direct "
                           "media file. Run: pip install yt-dlp")
    for name in os.listdir(dest_dir):
        if name.startswith("source."):
            return os.path.join(dest_dir, name)
    raise RuntimeError("Download finished but no file was produced")
