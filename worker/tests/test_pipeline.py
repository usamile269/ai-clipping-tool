"""End-to-end smoke test for the free pipeline (no network, no API keys).

Generates a 20s 1280x720 test video with ffmpeg lavfi, feeds it fake
word-timed transcript segments, then checks that scoring picks a moment and
the cutter produces a real 1080x1920 captioned mp4.

Run:  python3 tests/test_pipeline.py
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pipeline import captions, cutter, score  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "testsrc.mp4")
OUT = os.path.join(HERE, "clip-1.mp4")
ASS = os.path.join(HERE, "clip-1.ass")


def make_source():
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
         "-t", "20", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", SRC],
        check=True, capture_output=True)


def fake_segments():
    lines = [
        "Welcome back to the show everyone",
        "Nobody tells you this secret about money",
        "Wait, why does everyone make this mistake?",
        "This is the biggest reason people fail!",
    ]
    segs = []
    for i, text in enumerate(lines):
        start = i * 5.0
        words = [{"start": start + j * 0.4, "end": start + j * 0.4 + 0.35, "text": w}
                 for j, w in enumerate(text.split())]
        segs.append({"start": start, "end": start + 4.6, "text": text, "words": words})
    return segs


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "json", path],
        capture_output=True, text=True, check=True)
    s = json.loads(out.stdout)["streams"][0]
    return s["width"], s["height"]


def main():
    make_source()
    segs = fake_segments()
    moments = score.select_moments(segs, clip_count=1, clip_length=10, duration=20)
    assert moments, "scoring returned no moments"
    m = moments[0]
    print(f"Picked moment: {m['start']}s-{m['end']}s score={m['score']} title={m['title']!r}")
    captions.write_ass(segs, m["start"], m["end"], "bold-pop", ASS)
    assert os.path.getsize(ASS) > 200, "ASS file looks empty"
    cutter.cut_clip(SRC, m["start"], min(m["duration"], 10), OUT, ASS)
    w, h = probe(OUT)
    print(f"Output clip: {w}x{h}, {os.path.getsize(OUT)} bytes")
    assert (w, h) == (1080, 1920), f"expected 1080x1920, got {w}x{h}"
    print("PASS — 9:16 captioned clip produced")


if __name__ == "__main__":
    main()
