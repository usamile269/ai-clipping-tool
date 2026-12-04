"""Download a source video — free tools only.

Direct file URLs (upload mode: Vercel Blob URLs, or any .mp4/.mov/…
link on a non-media-site host) are downloaded as-is, first thing —
no yt-dlp. Everything else prefers yt-dlp (handles YouTube and
1,000+ sites). YouTube extraction is
tried with a rotation of player clients (android, ios, tv, web_safari,
mweb, android_vr, then a plain default attempt) because datacenter IPs
often get bot-checked on some clients but not others. Every failed
attempt's yt-dlp output tail is printed to the job log so failures are
diagnosable from the CI / Actions log instead of a bare exit code.

Last resort for YouTube URLs only: the free Prexzy APIs
(prexzyapis.com, no key). /download/ytmp4 returns a googlevideo
download_url plus a qualities[] list of video-only streams, and
/download/ytmp3 returns an M4A audio URL; a muxed file is used directly
when available, otherwise a ~360p video-only stream and the M4A audio
are downloaded and muxed with ffmpeg (-c copy). Note: googlevideo URLs
are IP-sensitive, so this route may or may not work from a given host —
the real HTTP result is logged either way. The file downloads themselves
use chunked Range requests with a desktop Chrome User-Agent (see
_http_download): a plain full-file GET of a googlevideo URL gets HTTP
403 from many IPs, while Range chunks return 206.

Falls back to a plain HTTP download for direct media links
(.mp4/.mov/.webm/.mkv).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import urllib.parse
import urllib.request
from urllib.parse import urlparse

log = logging.getLogger("clipforge.download")
DIRECT_EXTS = (".mp4", ".mov", ".webm", ".mkv", ".m4v")
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
# None = a final attempt with no explicit player client.
PLAYER_CLIENTS = ["android", "ios", "tv", "web_safari", "mweb", "android_vr", None]
TAIL_CHARS = 2000

# Optional proxy for YouTube fetches ONLY (yt-dlp invocations and the
# Prexzy API / googlevideo downloads). The GitHub Actions workflow sets
# CLIPFORGE_PROXY (e.g. socks5h://127.0.0.1:40000) when a Cloudflare
# WARP egress is connected, because datacenter IPs are bot-blocked by
# YouTube directly. Direct-file downloads (Vercel Blob / direct media
# URLs) are NEVER routed through it. Empty = today's behavior, exactly.
PROXY = os.environ.get("CLIPFORGE_PROXY", "").strip()
if PROXY:
    log.info("download: using CLIPFORGE_PROXY for YouTube fetches")
    print("[download] using CLIPFORGE_PROXY for YouTube fetches", flush=True)


def _proxy_args() -> list[str]:
    """yt-dlp CLI fragment routing the fetch through PROXY, or []."""
    return ["--proxy", PROXY] if PROXY else []


def _requests_proxies() -> dict | None:
    """requests `proxies=` mapping for PROXY, or None (direct)."""
    return {"http": PROXY, "https": PROXY} if PROXY else None


def _proxied_urlopen(req, timeout: int):
    """urlopen honoring PROXY — urllib fallback path (requests is primary)."""
    if PROXY:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _yt_dlp_cmd() -> list[str] | None:
    if shutil.which("yt-dlp"):
        return ["yt-dlp"]
    try:
        import yt_dlp  # noqa: F401
        return ["python3", "-m", "yt_dlp"]
    except ImportError:
        return None


def _client_args(client: str | None) -> list[str]:
    if not client:
        return []
    return ["--extractor-args", f"youtube:player_client={client}"]


def _tail(text: str | None) -> str:
    return (text or "").strip()[-TAIL_CHARS:]


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _log_failure(what: str, proc: subprocess.CompletedProcess) -> str:
    """Print a failed command's output tail to the log; return the tail."""
    tail = _tail((proc.stderr or "") + "\n" + (proc.stdout or ""))
    log.error("%s failed (exit %s). Output tail:\n%s", what, proc.returncode, tail)
    print(f"[download] {what} failed (exit {proc.returncode}):\n{tail}", flush=True)
    return tail


def get_duration(url: str, timeout: int = 120) -> float | None:
    """Best-effort duration (seconds) via yt-dlp, rotating player clients.

    Returns None if every attempt fails (callers warn and continue).
    Direct file URLs (uploads) skip yt-dlp entirely — the pipeline probes
    the duration from the downloaded file instead, so returning None here
    just means "check later", not an error.
    """
    if _is_direct_file_url(url):
        return None
    cmd = _yt_dlp_cmd()
    if not cmd:
        return None
    for client in PLAYER_CLIENTS:
        label = client or "default"
        try:
            proc = _run(cmd + ["--no-playlist", "--print", "duration"]
                        + _client_args(client) + _proxy_args() + [url],
                        timeout=timeout)
        except Exception as exc:  # timeout etc. — try the next client
            log.warning("duration check via client=%s errored: %s", label, exc)
            continue
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                return float(proc.stdout.strip().splitlines()[-1])
            except ValueError:
                pass
        _log_failure(f"duration check (client={label})", proc)
    return None


def _is_youtube(url: str) -> bool:
    host = urlparse(url).hostname or ""
    host = host.removeprefix("www.").removeprefix("m.").removeprefix("music.")
    return host in YOUTUBE_HOSTS or host.endswith(".youtube.com")


MEDIA_HOSTS = ("vimeo.com", "dailymotion.com", "dai.ly")


def _is_direct_file_url(url: str) -> bool:
    """True when `url` is a plain video FILE to download as-is, not a page
    for yt-dlp to extract: any Vercel Blob storage URL (uploaded files —
    the upload-mode source), or a direct-media path (.mp4/.mov/…) on a
    host that is not a known media site (YouTube / Vimeo / Dailymotion).
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("vercel-storage.com"):
        return True
    bare = host.removeprefix("www.").removeprefix("m.")
    if _is_youtube(url) or bare in MEDIA_HOSTS or bare.endswith(".vimeo.com") \
            or bare.endswith(".dailymotion.com"):
        return False
    return parsed.path.lower().endswith(DIRECT_EXTS)


def _http_get_json(url: str, timeout: int = 60):
    """GET JSON via requests if available, else urllib. Returns (status, obj)."""
    try:
        import requests
        resp = requests.get(url, timeout=timeout,
                            headers={"User-Agent": "ClipForge/1.0"},
                            proxies=_requests_proxies())
        log.info("GET %s -> HTTP %s", url.split("?")[0], resp.status_code)
        print(f"[download] GET {url.split('?')[0]} -> HTTP {resp.status_code}",
              flush=True)
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, None
    except ImportError:
        req = urllib.request.Request(url, headers={"User-Agent": "ClipForge/1.0"})
        with _proxied_urlopen(req, timeout) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode("utf-8", "replace"))


CHROME_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
             "AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Safari/537.36")
RANGE_CHUNK = 10 * 1024 * 1024  # 10 MB per Range request
RANGE_403_RETRIES = 3


def _fetch_range(url: str, start: int, end: int, timeout: int):
    """GET one byte range; return (status, headers-lowercased, body bytes).

    Never raises for an HTTP status — the caller decides what to retry.
    """
    headers = {"User-Agent": CHROME_UA, "Range": f"bytes={start}-{end}"}
    try:
        import requests
        resp = requests.get(url, timeout=timeout, headers=headers,
                            proxies=_requests_proxies())
        return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, \
            resp.content
    except ImportError:
        req = urllib.request.Request(url, headers=headers)
        try:
            with _proxied_urlopen(req, timeout) as resp:  # noqa: S310
                return resp.status, \
                    {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, \
                {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read()


def _parse_content_range(value: str | None):
    """'bytes 0-10485759/52428800' -> (start, end, total|None)."""
    if not value:
        return None
    try:
        rng, _, total_s = value.partition("/")
        start_s, _, end_s = rng.replace("bytes", "").strip().partition("-")
        total = None if total_s.strip() in ("*", "") else int(total_s)
        return int(start_s), int(end_s), total
    except ValueError:
        return None


def _http_download(url: str, dest: str, timeout: int = 600) -> int:
    """Download `url` to `dest` in 10 MB Range chunks; return bytes written.

    googlevideo (DASH) URLs reject a plain full-file GET with HTTP 403 from
    many IPs, while chunked Range requests — the way yt-dlp itself fetches
    fragments — are accepted (HTTP 206). A desktop Chrome User-Agent is
    sent on every request. A chunk that returns 403 is retried up to
    RANGE_403_RETRIES times with a short backoff before giving up.
    Raises on HTTP errors.
    """
    import time

    total: int | None = None
    written = 0
    chunks = 0
    last_status: int | None = None
    with open(dest, "wb") as fh:
        while total is None or written < total:
            start = written
            end = start + RANGE_CHUNK - 1
            if total is not None:
                end = min(end, total - 1)
            status, headers, body = None, {}, b""
            for attempt in range(RANGE_403_RETRIES + 1):
                status, headers, body = _fetch_range(url, start, end, timeout)
                last_status = status
                if status != 403 or attempt == RANGE_403_RETRIES:
                    break
                wait = 2 * (attempt + 1)
                log.warning("Range chunk bytes=%d-%d -> HTTP 403 "
                            "(attempt %d/%d); retrying in %ds",
                            start, end, attempt + 1, RANGE_403_RETRIES + 1, wait)
                print(f"[download] range chunk {start}-{end} -> HTTP 403; "
                      f"retry {attempt + 1}/{RANGE_403_RETRIES} in {wait}s",
                      flush=True)
                time.sleep(wait)
            if status == 200:
                # Server ignored the Range header and sent the whole file.
                if start > 0:
                    fh.seek(0)
                    fh.truncate()
                fh.write(body)
                written = len(body)
                total = written
                chunks += 1
                break
            if status != 206:
                raise RuntimeError(
                    f"Range download failed: bytes={start}-{end} -> "
                    f"HTTP {status}")
            parsed = _parse_content_range(headers.get("content-range"))
            if parsed is not None and parsed[2] is not None:
                total = parsed[2]
            if not body:
                raise RuntimeError(
                    f"Range download failed: empty body for "
                    f"bytes={start}-{end} (HTTP 206)")
            fh.write(body)
            written += len(body)
            chunks += 1
            if total is None and len(body) < end - start + 1:
                total = written  # short final chunk and no total was given
    log.info("file download complete: total=%d bytes in %d chunk(s), "
             "final HTTP status=%s (%s)", written, chunks, last_status,
             url[:80])
    print(f"[download] file download complete: {written} bytes, "
          f"{chunks} chunk(s), final status {last_status}", flush=True)
    return written


def _stream_download(url: str, dest: str, timeout: int = 600) -> int:
    """Plain streamed GET to `dest` (no Range) — fallback when the chunked
    Range downloader is rejected by a host. Returns bytes written."""
    req = urllib.request.Request(url, headers={"User-Agent": CHROME_UA})
    written = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, \
            open(dest, "wb") as fh:  # noqa: S310 - scheme validated by caller
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            fh.write(chunk)
            written += len(chunk)
    return written


def _direct_download(url: str, dest_dir: str) -> str:
    """Download a direct file URL (e.g. an uploaded file on Vercel Blob)
    straight to dest_dir/source.<ext> — no yt-dlp involved."""
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext not in DIRECT_EXTS:
        ext = ".mp4"
    dest = os.path.join(dest_dir, "source" + ext)
    log.info("Direct file download: %s", url)
    print(f"[download] direct file download: {url}", flush=True)
    try:
        size = _http_download(url, dest)
    except Exception as exc:
        log.warning("Chunked download failed (%s); retrying as a plain "
                    "streamed download", exc)
        print(f"[download] chunked download failed ({exc}); "
              "falling back to streamed download", flush=True)
        size = _stream_download(url, dest)
    if size < 10_000:
        raise RuntimeError(f"Direct download produced a suspiciously small "
                           f"file ({size} bytes) for {url}")
    log.info("Direct file download complete: %d bytes -> %s", size, dest)
    print(f"[download] direct file download complete: {size} bytes", flush=True)
    return dest


def _has_audio(path: str) -> bool | None:
    """True/False if ffprobe can tell, else None."""
    if not shutil.which("ffprobe"):
        return None
    try:
        proc = _run(["ffprobe", "-v", "quiet", "-select_streams", "a",
                     "-show_entries", "stream=index", "-of", "csv=p=0", path],
                    timeout=60)
        return bool(proc.stdout.strip())
    except Exception:
        return None


def _prexzy_entries(data) -> list[dict]:
    """Normalise the many shapes a Prexzy response can take into dicts."""
    out: list[dict] = []
    if isinstance(data, dict):
        result = data.get("result") if isinstance(data.get("result"), dict) else data
        url = result.get("download_url") or result.get("url") or result.get("link")
        if url:
            out.append({"url": url, "quality": result.get("quality", ""),
                        "top": True})
        for key in ("qualities", "formats", "quality", "downloads"):
            items = result.get(key)
            if isinstance(items, list):
                for it in items:
                    if isinstance(it, dict):
                        u = it.get("download_url") or it.get("url") or it.get("link")
                        if u:
                            out.append({"url": u,
                                        "quality": it.get("quality", "")
                                        or it.get("resolution", "")
                                        or it.get("label", ""),
                                        "height": it.get("height"),
                                        "acodec": it.get("acodec"),
                                        "vcodec": it.get("vcodec")})
            elif isinstance(items, dict):
                for label, u in items.items():
                    if isinstance(u, str) and u.startswith("http"):
                        out.append({"url": u, "quality": label})
    return out


def _entry_height(entry: dict) -> int | None:
    if entry.get("height"):
        try:
            return int(entry["height"])
        except (TypeError, ValueError):
            pass
    q = str(entry.get("quality", ""))
    digits = "".join(ch for ch in q if ch.isdigit())
    # e.g. "360p" / "720" — only trust plausible video heights.
    if digits:
        h = int(digits)
        if 100 <= h <= 4320:
            return h
    return None


def _prexzy_fallback(url: str, dest_dir: str) -> str:
    """Last-resort YouTube download via the free Prexzy APIs (no key)."""
    log.info("Prexzy fallback: trying prexzyapis.com for %s", url)
    print("[download] Prexzy fallback: trying prexzyapis.com", flush=True)
    enc = urllib.parse.quote(url, safe="")
    errors: list[str] = []

    status, data = _http_get_json(f"https://prexzyapis.com/download/ytmp4?url={enc}")
    if status != 200 or not data:
        raise RuntimeError(f"Prexzy ytmp4 returned HTTP {status} / no JSON")
    entries = _prexzy_entries(data)
    if not entries:
        raise RuntimeError(f"Prexzy ytmp4 gave no download entries: "
                           f"{str(data)[:300]}")

    dest = os.path.join(dest_dir, "source.mp4")

    # 1) Prefer a muxed file (top-level download_url, or an entry whose
    #    codecs say it carries audio). Verify with ffprobe when possible.
    muxed_candidates = [e for e in entries if e.get("top")] + \
        [e for e in entries if e.get("acodec") not in (None, "none", "")]
    tried = set()
    for entry in muxed_candidates:
        if entry["url"] in tried:
            continue
        tried.add(entry["url"])
        tmp = os.path.join(dest_dir, "prexzy_muxed.mp4")
        try:
            size = _http_download(entry["url"], tmp)
            log.info("Prexzy fallback: muxed candidate downloaded (%d bytes)", size)
            if size < 10_000:
                errors.append(f"muxed candidate too small ({size} bytes)")
                continue
            if _has_audio(tmp) is False:
                log.info("Prexzy fallback: candidate has no audio stream; "
                         "falling through to video+audio mux")
                break  # it's video-only — go to the split route below
            shutil.move(tmp, dest)
            return dest
        except Exception as exc:
            errors.append(f"muxed download failed: {exc}")
            log.warning("Prexzy fallback: %s", errors[-1])

    # 2) Split route: ~360p video-only stream + M4A audio, mux with ffmpeg.
    video_entries = sorted(entries, key=lambda e: abs((_entry_height(e) or 360) - 360))
    video_path = os.path.join(dest_dir, "prexzy_video.mp4")
    video_ok = False
    for entry in video_entries:
        try:
            size = _http_download(entry["url"], video_path)
            log.info("Prexzy fallback: video stream %s downloaded (%d bytes)",
                     entry.get("quality", "?"), size)
            if size >= 10_000:
                video_ok = True
                break
            errors.append(f"video entry too small ({size} bytes)")
        except Exception as exc:
            errors.append(f"video download failed: {exc}")
            log.warning("Prexzy fallback: %s", errors[-1])
    if not video_ok:
        raise RuntimeError("Prexzy fallback failed — no usable video stream. "
                           + "; ".join(errors[-3:]))

    status, adata = _http_get_json(f"https://prexzyapis.com/download/ytmp3?url={enc}")
    audio_entries = _prexzy_entries(adata) if adata else []
    if status != 200 or not audio_entries:
        raise RuntimeError(f"Prexzy ytmp3 returned HTTP {status} / no audio entry")
    audio_path = os.path.join(dest_dir, "prexzy_audio.m4a")
    size = _http_download(audio_entries[0]["url"], audio_path)
    log.info("Prexzy fallback: audio downloaded (%d bytes)", size)
    if size < 5_000:
        raise RuntimeError(f"Prexzy fallback: audio file too small ({size} bytes)")

    if not shutil.which("ffmpeg"):
        raise RuntimeError("Prexzy fallback: ffmpeg not available to mux "
                           "video+audio")
    proc = _run(["ffmpeg", "-y", "-i", video_path, "-i", audio_path,
                 "-c", "copy", "-shortest", dest], timeout=600)
    if proc.returncode != 0 or not os.path.exists(dest):
        tail = _log_failure("Prexzy ffmpeg mux", proc)
        raise RuntimeError(f"Prexzy fallback: ffmpeg mux failed: {tail[-500:]}")
    log.info("Prexzy fallback: muxed video+audio -> %s", dest)
    print("[download] Prexzy fallback: SUCCESS (muxed video+audio)", flush=True)
    return dest


def _find_source(dest_dir: str) -> str | None:
    for name in sorted(os.listdir(dest_dir)):
        if name.startswith("source.") and not name.endswith((".part", ".ytdl")):
            return os.path.join(dest_dir, name)
    return None


def _clean_partials(dest_dir: str) -> None:
    for name in os.listdir(dest_dir):
        if name.startswith("source."):
            try:
                os.remove(os.path.join(dest_dir, name))
            except OSError:
                pass


def download(url: str, dest_dir: str) -> str:
    """Download `url` into dest_dir and return the local file path."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Only http(s) URLs are supported")
    os.makedirs(dest_dir, exist_ok=True)

    # Upload mode / direct media links: the URL IS the file. Download it
    # directly — yt-dlp extraction on such URLs wastes minutes on player
    # clients and can hard-fail the job for no reason.
    if _is_direct_file_url(url):
        return _direct_download(url, dest_dir)

    out_tpl = os.path.join(dest_dir, "source.%(ext)s")

    cmd = _yt_dlp_cmd()
    last_error = ""
    if cmd:
        for client in PLAYER_CLIENTS:
            label = client or "default"
            log.info("Downloading with yt-dlp (client=%s): %s", label, url)
            print(f"[download] yt-dlp attempt client={label}: {url}", flush=True)
            try:
                proc = _run(cmd + ["-f", "bv*+ba/b", "--merge-output-format", "mp4",
                                   "--no-playlist", "-o", out_tpl]
                            + _client_args(client) + _proxy_args() + [url],
                            timeout=1800)
            except subprocess.TimeoutExpired:
                last_error = f"yt-dlp (client={label}) timed out after 1800s"
                log.error(last_error)
                _clean_partials(dest_dir)
                continue
            if proc.returncode == 0:
                found = _find_source(dest_dir)
                if found:
                    log.info("yt-dlp (client=%s) succeeded: %s", label, found)
                    return found
                last_error = f"yt-dlp (client={label}) exited 0 but produced no file"
                log.error(last_error)
            else:
                last_error = _log_failure(f"yt-dlp download (client={label})", proc)
            _clean_partials(dest_dir)
        log.error("All yt-dlp player-client attempts failed for %s", url)
    elif urlparse(url).path.lower().endswith(DIRECT_EXTS):
        dest = os.path.join(dest_dir, "source" + os.path.splitext(urlparse(url).path)[1])
        log.info("Direct download: %s", url)
        urllib.request.urlretrieve(url, dest)  # noqa: S310 - scheme validated above
        return dest
    else:
        raise RuntimeError("yt-dlp is not installed and the URL is not a direct "
                           "media file. Run: pip install yt-dlp")

    # yt-dlp existed but every client failed.
    if _is_youtube(url):
        try:
            return _prexzy_fallback(url, dest_dir)
        except Exception as exc:
            raise RuntimeError(
                f"All download routes failed for {url}. "
                f"Last yt-dlp error: {last_error[-800:]} | Prexzy fallback: {exc}"
            ) from exc
    if urlparse(url).path.lower().endswith(DIRECT_EXTS):
        dest = os.path.join(dest_dir, "source" + os.path.splitext(urlparse(url).path)[1])
        log.info("Direct download (after yt-dlp failed): %s", url)
        urllib.request.urlretrieve(url, dest)  # noqa: S310 - scheme validated above
        return dest
    raise RuntimeError(f"yt-dlp failed for {url} after all player-client "
                       f"attempts. Last error: {last_error[-800:]}")
