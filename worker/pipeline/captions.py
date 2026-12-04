"""Generate .ass subtitles (burned in by ffmpeg's libass) from transcript segments.

Styles mirror the frontend picker. 'bold-pop' and 'karaoke' use ASS \\k karaoke
tags when word-level timings exist, giving the animated word-by-word look
without any paid rendering service.
"""
from __future__ import annotations

# name -> (font, size, primary, outline, outline_w, bold)
STYLES = {
    "bold-pop": ("DM Sans", 64, "&H00FFFFFF", "&H00000000", 4, -1),
    "clean": ("Inter", 54, "&H00FFFFFF", "&H64000000", 2, 0),
    "classic": ("DM Sans", 62, "&H0000D7F5", "&H00000000", 4, -1),  # yellow (ASS is BGR)
    "karaoke": ("DM Sans", 62, "&H00FFFFFF", "&H00000000", 4, -1),
}
HIGHLIGHT = "&H0000D7F5"  # yellow in ASS BGR order


def _ts(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600); m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "").replace("}", "").strip()


def _karaoke_text(seg: dict, base: float) -> str:
    """Word-by-word \\k tags relative to the clip start (base offset)."""
    words = seg.get("words") or []
    if not words:
        return _esc(seg["text"])
    parts, cursor = [], seg["start"]
    for w in words:
        gap = max(0.0, w["start"] - cursor)
        if gap > 0.05:
            parts.append(f"{{\\k{int(gap * 100)}}}")
        dur = max(0.05, w["end"] - w["start"])
        parts.append(f"{{\\k{int(dur * 100)}}}{_esc(w['text'])}")
        cursor = w["end"]
    return " ".join(parts) if parts else _esc(seg["text"])


def make_time_map(keep_ranges: list[tuple[float, float]], total: float):
    """Build (map_fn, removed_ranges) for jump-cut re-timing.

    keep_ranges are the (start, end) spans of the ORIGINAL clip timeline
    that survive the silence trim, in order. map_fn converts an original
    clip-relative time to the post-cut timeline: times inside kept spans
    shift by the cumulative removed length; times inside removed spans
    clamp to the cut point. removed_ranges is the complement of
    keep_ranges inside [0, total] — used to drop words that were cut.
    """
    removed: list[tuple[float, float]] = []
    cursor = 0.0
    for s, e in keep_ranges:
        if s > cursor:
            removed.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < total:
        removed.append((cursor, total))

    def map_fn(t: float) -> float:
        acc = 0.0
        for s, e in keep_ranges:
            if t <= s:
                return acc
            if t < e:
                return acc + (t - s)
            acc += e - s
        return acc

    return map_fn, removed


def _in_ranges(t0: float, t1: float, ranges: list[tuple[float, float]]) -> bool:
    """True if [t0, t1] lies fully inside one of the ranges."""
    return any(t0 >= s - 1e-6 and t1 <= e + 1e-6 for s, e in ranges)


def _wrap_hook(title: str, width: int = 15, max_lines: int = 3) -> str:
    """Wrap a hook title into short lines for the big overlay text."""
    words = _esc(title).upper().split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if len(trial) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines - 1:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return "\\N".join(lines[:max_lines])


def write_ass(segments: list[dict], clip_start: float, clip_end: float,
              style: str, out_path: str, hook_title: str | None = None,
              time_map=None, removed_ranges: list | None = None) -> str:
    """Write an .ass file containing only the segments inside [clip_start, clip_end],
    re-timed so t=0 is the clip start.

    hook_title: if given, a big bold Hook-style event shows the clip title
    for the first ~2.5s (viral-style hook overlay).
    time_map / removed_ranges: when jump cuts removed silences from the
    clip, pass make_time_map's outputs so every caption/word timestamp is
    re-mapped onto the shortened timeline (words fully inside a removed
    span are dropped). Without them, timing is the plain clip offset.
    """
    font, size, primary, outline, ow, bold = STYLES.get(style, STYLES["bold-pop"])
    clip_len = clip_end - clip_start
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{size},{primary},{HIGHLIGHT},{outline},&H96000000,{bold},0,0,0,100,100,0,0,1,{ow},1,2,60,60,260,1
Style: Hook,DM Sans,98,&H00FFFFFF,{HIGHLIGHT},&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,5,2,8,40,40,170,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    if hook_title and hook_title.strip():
        out_len = time_map(clip_len) if time_map else clip_len
        hook_end = min(2.5, out_len)
        if hook_end > 0.3:
            hook_text = "{\\fad(120,350)\\fscx94\\fscy94\\t(0,450,\\fscx100\\fscy100)}" \
                        + _wrap_hook(hook_title)
            lines.append(f"Dialogue: 1,0:00:00.00,{_ts(hook_end)},Hook,,0,0,0,,{hook_text}\n")
    for seg in segments:
        if seg["end"] <= clip_start or seg["start"] >= clip_end:
            continue
        start = max(seg["start"], clip_start) - clip_start
        end = min(seg["end"], clip_end) - clip_start
        words = None
        if seg.get("words"):
            words = [{**w, "start": w["start"] - clip_start,
                      "end": w["end"] - clip_start}
                     for w in seg["words"]
                     if w["end"] > clip_start and w["start"] < clip_end]
        if time_map:
            if words is not None and removed_ranges:
                words = [w for w in words
                         if not _in_ranges(w["start"], w["end"], removed_ranges)]
            if words is not None:
                words = [{**w, "start": time_map(w["start"]),
                          "end": time_map(w["end"])} for w in words]
                words = [w for w in words if w["end"] - w["start"] >= 0.02]
            start, end = time_map(start), time_map(end)
            if end - start < 0.04 and not words:
                continue  # segment lived inside a removed silence — it's gone
            if end <= start:
                end = start + 0.04
        if style in ("bold-pop", "karaoke") and words:
            # Word timings are already in (possibly re-mapped) clip space.
            shifted = {**seg, "start": start, "end": end, "words": words}
            text = _karaoke_text(shifted, 0)
            if style == "bold-pop":
                text = text.upper()
        else:
            text = _esc(seg["text"])
            if style == "bold-pop":
                text = text.upper()
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Main,,0,0,0,,{text}\n")
    with open(out_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return out_path
