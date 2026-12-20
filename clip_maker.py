"""Media lookup, inspection and export for YouTube Clip Maker."""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


PRESETS = {"standard": 1_600_000, "gameplay": 2_666_667}
WINDOWS_HIDE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ClipError(Exception):
    pass


def youtube_url(raw):
    parts = urlsplit(raw.strip())
    host = parts.hostname
    path = parts.path.strip("/").split("/")
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        raise ClipError("Paste a full YouTube video URL.")
    if host == "youtu.be":
        video_id = path[0]
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"):
        if path == ["watch"]:
            video_id = parse_qs(parts.query).get("v", [""])[0]
        else:
            video_id = path[1] if len(path) == 2 and path[0] in ("shorts", "live", "embed") else ""
    else:
        video_id = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ClipError("Paste a YouTube video URL, such as a watch, Shorts, or youtu.be link.")
    return "https://www.youtube.com/watch?v=" + video_id


def run(args, timeout=None):
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=WINDOWS_HIDE, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise ClipError("The operation timed out. Try again with a shorter clip or check your connection.") from exc
    if result.returncode:
        lines = result.stderr.strip().splitlines()
        detail = lines[-1][:500] if lines else "The media tool returned an error."
        raise ClipError(detail)
    return result.stdout


def probe(path):
    output = run([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "v:0", "-show_entries",
        "format=duration:stream=codec_name,width,height", "-of", "json", str(path),
    ], timeout=30)
    data = json.loads(output)
    if not data.get("streams"):
        raise ClipError("Choose a file that contains video.")
    duration = float(data.get("format", {}).get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ClipError("Could not determine the video duration.")
    return duration


def fetch_youtube(url, destination=None):
    try:
        import yt_dlp
        from yt_dlp.utils import DownloadError
    except ImportError as exc:
        raise ClipError("The YouTube helper is unavailable. You can still use local files and start links.") from exc

    args = [
        "--ignore-config", "--no-plugin-dirs",
        "--no-cache-dir", "--no-playlist", "--socket-timeout", "15", "--retries", "2",
        "--js-runtimes", "node", "--quiet", "--no-warnings",
    ]
    if destination is None:
        args.append("--skip-download")
    else:
        args += [
            "--format", "bv[ext=mp4][vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4][vcodec^=avc1]",
            "--merge-output-format", "mp4", "--output", str(destination),
        ]
    options = yt_dlp.parse_options([*args, "--", url]).ydl_opts
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            return downloader.extract_info(url, download=destination is not None)
    except DownloadError as exc:
        raise ClipError(str(exc).splitlines()[-1][:500]) from exc


def encode(source, destination, start, end, preset, limit, fit):
    duration = end - start
    quality = 480 if fit and limit == 64_000_000 else 720
    audio = 96_000
    budget = PRESETS[preset]
    if fit:
        budget = min(budget, int(limit * .95 * 8 / duration))
    common = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-ss", str(start), "-protocol_whitelist", "file,pipe", "-i", str(source), "-t", str(duration),
        "-map", "0:v:0", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-vf", f"scale=w='min(1280,iw)':h='min({quality},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=30",
        "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
    ]
    with tempfile.TemporaryDirectory(prefix=".clip-", dir=destination.parent) as scratch:
        scratch = Path(scratch)
        output = scratch / "clip.mp4"
        for _ in range(3 if fit else 1):
            if budget <= audio + 40_000:
                raise ClipError("The clip is too long to fit at usable quality. Choose Trim shorter.")
            bitrate = ["-b:v", str(budget - audio)]
            passes = ["-passlogfile", str(scratch / "pass")]
            run([*common, *bitrate, *passes, "-pass", "1", "-an", "-f", "null", os.devnull])
            run([
                *common, *bitrate, *passes, "-pass", "2", "-map", "0:a:0?", "-c:a", "aac",
                "-b:a", str(audio), "-movflags", "+faststart", str(output),
            ])
            size = output.stat().st_size
            if size <= limit:
                # The native save dialog confirms any overwrite. Publish the completed file atomically.
                os.replace(output, destination)
                return {"name": destination.name, "bytes": size}
            budget = int(budget * limit / size * .92)
    raise ClipError("The export exceeded the selected limit. Choose Fit to limit or Trim shorter.")
