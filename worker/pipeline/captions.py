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


def write_ass(segments: list[dict], clip_start: float, clip_end: float,
              style: str, out_path: str) -> str:
    """Write an .ass file containing only the segments inside [clip_start, clip_end],
    re-timed so t=0 is the clip start."""
    font, size, primary, outline, ow, bold = STYLES.get(style, STYLES["bold-pop"])
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,{font},{size},{primary},{HIGHLIGHT},{outline},&H96000000,{bold},0,0,0,100,100,0,0,1,{ow},1,2,60,60,260,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for seg in segments:
        if seg["end"] <= clip_start or seg["start"] >= clip_end:
            continue
        start = max(seg["start"], clip_start) - clip_start
        end = min(seg["end"], clip_end) - clip_start
        if style in ("bold-pop", "karaoke") and seg.get("words"):
            # Re-time word timings into clip space for the karaoke sweep.
            shifted = {**seg, "words": [
                {**w, "start": w["start"] - clip_start, "end": w["end"] - clip_start}
                for w in seg["words"]]}
            text = _karaoke_text(shifted, clip_start)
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
