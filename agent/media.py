"""Kontrola videa a výroba obálky."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess


def probe(path: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate",
         "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    j = json.loads(out)
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), None)
    num, den = v["r_frame_rate"].split("/")
    return {
        "duration": float(j["format"]["duration"]),
        "size": int(j["format"]["size"]),
        "width": v["width"], "height": v["height"],
        "vcodec": v["codec_name"], "fps": round(int(num) / int(den), 2),
        "acodec": a["codec_name"] if a else None,
        "sample_rate": int(a["sample_rate"]) if a else None,
    }


def validate(info: dict) -> list[str]:
    """Spoločné minimum pre FB Reels (3–90 s), IG Reels, YT Shorts (≤3 min) a TikTok."""
    problems = []
    if not 3 <= info["duration"] <= 90:
        problems.append(f"dĺžka {info['duration']:.1f} s mimo 3–90 s (limit Facebook Reels)")
    if abs(info["width"] / info["height"] - 9 / 16) > 0.02:
        problems.append(f"pomer strán {info['width']}×{info['height']} nie je 9:16")
    if info["height"] < 960:
        problems.append("rozlíšenie nižšie ako 540×960")
    if info["vcodec"] not in ("h264", "hevc"):
        problems.append(f"kodek {info['vcodec']} – použi H.264")
    if not info["acodec"]:
        problems.append("video nemá zvukovú stopu")
    if info["fps"] > 60:
        problems.append(f"{info['fps']} fps > 60")
    return problems


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_cover(path: str, second: float, out: str) -> str:
    """Obálka 1080×1920 JPEG (< 2 MB – limit YouTube) zo zvolenej sekundy."""
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    for q in (2, 4, 6, 9):
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", str(second), "-i", path, "-frames:v", "1",
             "-vf", "scale=1080:1920", "-q:v", str(q), out],
            check=True,
        )
        if os.path.getsize(out) < 2_000_000:
            return out
    return out
