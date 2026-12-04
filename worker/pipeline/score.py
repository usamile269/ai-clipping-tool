"""Viral-moment scoring.

Two layers, both free:
- Heuristic (always available): windows of transcript are scored on hooks,
  questions, strong claims, numbers, emotion words, laughter and punctuation
  energy. This is the zero-key fallback and it is genuinely useful.
- Groq free tier (optional): if GROQ_API_KEY is set, an LLM re-ranks the top
  heuristic windows. Any failure falls back to the heuristic order.
"""
from __future__ import annotations

import json
import logging
import os
import re

log = logging.getLogger("clipforge.score")

HOOK_WORDS = {
    "never", "nobody", "secret", "mistake", "stop", "truth", "always", "wrong",
    "free", "money", "rich", "fail", "win", "biggest", "first", "last",
    "listen", "watch", "wait", "imagine", "remember", "believe", "crazy",
    "insane", "shocking", "amazing", "huge", "problem", "reason", "because",
    # Roman Urdu / Hindi hooks commonly heard in the user's content
    "kabhi", "galti", "sach", "raaz", "dekho", "suno", "ruko", "matlab",
    "kyun", "kaise", "paisa", "maza", "khatam", "bhool",
}
EMOTION_WORDS = {"love", "hate", "angry", "happy", "sad", "scared", "wow",
                 "omg", "laugh", "funny", "haha", "mohabbat", "nafrat", "khushi"}
HASHTAG_POOL = ["#shorts", "#viral", "#fyp", "#reels", "#trending", "#clip", "#mustwatch"]


def _window_score(text: str) -> tuple[float, list[str]]:
    low = " " + text.lower() + " "
    score, reasons = 10.0, []
    if "?" in text:
        score += 18; reasons.append("Asks a question — viewers stay for the answer")
    if "!" in text:
        score += 8; reasons.append("High-energy delivery")
    hits = [w for w in HOOK_WORDS if f" {w}" in low or f"{w} " in low]
    if hits:
        score += min(26, 7 * len(hits)); reasons.append("Hook words: " + ", ".join(hits[:3]))
    emo = [w for w in EMOTION_WORDS if w in low]
    if emo:
        score += min(14, 6 * len(emo)); reasons.append("Emotional / funny beat")
    if re.search(r"\d", text):
        score += 8; reasons.append("Specific number or fact — feels credible")
    if len(text.split()) >= 6 and text.strip()[0].isupper():
        score += 4
    if not reasons:
        reasons.append("Clean, self-contained segment")
    return min(score, 98.0), reasons


def build_windows(segments: list[dict], target_len: float) -> list[dict]:
    """Greedily group consecutive segments into ~target_len windows."""
    windows, cur = [], []
    for seg in segments:
        cur.append(seg)
        span = cur[-1]["end"] - cur[0]["start"]
        if span >= target_len:
            windows.append(cur); cur = []
    if cur and (not windows or cur[-1]["end"] - cur[0]["start"] > target_len * 0.4):
        windows.append(cur)
    out = []
    for w in windows:
        text = " ".join(s["text"] for s in w)
        score, reasons = _window_score(text)
        out.append({"start": w[0]["start"], "end": w[-1]["end"], "text": text,
                    "score": round(score), "why": reasons[0], "segments": w})
    return out


def _groq_rerank(windows: list[dict]) -> list[dict] | None:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return None
    try:
        import requests
        listing = "\n".join(f"{i}. [{w['start']:.0f}s] {w['text'][:220]}"
                            for i, w in enumerate(windows))
        prompt = ("You pick clips for YouTube Shorts. Rank these transcript windows "
                  "by viral potential. Reply ONLY with a JSON array of indices, "
                  f"best first.\n\n{listing}")
        r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile"),
                                "messages": [{"role": "user", "content": prompt}],
                                "temperature": 0.3}, timeout=60)
        r.raise_for_status()
        order = json.loads(r.json()["choices"][0]["message"]["content"].strip()
                           .removeprefix("```json").removeprefix("```").removesuffix("```"))
        ranked = [windows[i] for i in order if isinstance(i, int) and 0 <= i < len(windows)]
        # Small score boost in rank order so the UI score stays meaningful.
        for rank, w in enumerate(ranked):
            w["score"] = min(99, w["score"] + max(0, 10 - rank))
            w["why"] = "AI pick (Groq) — " + w["why"]
        return ranked or None
    except Exception as exc:
        log.warning("Groq re-rank failed (%s) — keeping heuristic order", exc)
        return None


def _title_for(window: dict) -> str:
    text = re.sub(r"\s+", " ", window["text"]).strip(" .!?")
    words = text.split()
    title = " ".join(words[:9])
    return (title[:1].upper() + title[1:]) if title else "Viral moment"


def select_moments(segments: list[dict], clip_count: int, clip_length: float,
                   duration: float) -> list[dict]:
    """Return up to clip_count non-overlapping moments, best first."""
    windows = build_windows(segments, clip_length)
    if not windows:  # no usable transcript — fall back to even slices of the video
        step = duration / max(clip_count, 1)
        windows = [{"start": i * step, "end": min((i + 1) * step, duration),
                    "text": "", "score": 60, "why": "Even slice (no transcript)",
                    "segments": []} for i in range(clip_count)]
    windows.sort(key=lambda w: -w["score"])
    reranked = _groq_rerank(windows[: max(clip_count * 3, 10)])
    if reranked:
        windows = reranked + [w for w in windows if w not in reranked]
    chosen: list[dict] = []
    for w in windows:
        if any(not (w["end"] <= c["start"] or w["start"] >= c["end"]) for c in chosen):
            continue  # overlaps an already-chosen, better moment
        start = max(0.0, w["start"])
        end = min(duration, max(w["end"], start + min(clip_length, duration)))
        chosen.append({**w, "start": round(start, 2), "end": round(end, 2),
                       "duration": round(end - start, 2),
                       "title": _title_for(w),
                       "hashtags": " ".join(HASHTAG_POOL[: 3 + (len(chosen) % 3)])})
        if len(chosen) >= clip_count:
            break
    return chosen
