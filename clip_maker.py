"""Local Windows UI and media service for WhatsApp Clip Maker."""

import ctypes
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parent
HTML = ROOT / "clip-maker.html"
PRESETS = {"standard": 1_600_000, "gameplay": 2_666_667}
LIMITS = {64_000_000, 100_000_000, 2_000_000_000}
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
    args = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs",
        "--no-cache-dir", "--no-playlist", "--socket-timeout", "15", "--retries", "2",
        "--js-runtimes", "node",
    ]
    if destination is None:
        return json.loads(run([*args, "--skip-download", "--dump-single-json", "--", url], timeout=75))
    run([
        *args, "--format", "bv[ext=mp4][vcodec^=avc1][height<=1080]+ba[ext=m4a]/b[ext=mp4][vcodec^=avc1]",
        "--merge-output-format", "mp4", "--output", str(destination), "--", url,
    ], timeout=900)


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


def show_picker(kind, suggestion="clip.mp4"):
    return run([sys.executable, str(Path(__file__).resolve()), "--picker", kind, suggestion]).strip("\r\n")


def picker_main(kind, suggestion):
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if kind == "save":
            selected = filedialog.asksaveasfilename(
                parent=root, title="Save WhatsApp clip", initialfile=suggestion,
                defaultextension=".mp4", filetypes=[("MP4 video", "*.mp4")],
            )
        else:
            selected = filedialog.askopenfilename(
                parent=root, title="Open source video",
                filetypes=[("Video files", "*.mp4 *.mov *.mkv *.webm *.avi *.m4v"), ("All files", "*.*")],
            )
        sys.stdout.buffer.write(selected.encode("utf-8"))
    finally:
        root.destroy()


class ClipServer(ThreadingHTTPServer):
    def __init__(self, scratch):
        super().__init__(("127.0.0.1", 0), ClipHandler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.prefix = "/" + secrets.token_urlsafe(24)
        self.scratch = Path(scratch)
        self.media = {}
        self.exports = {}

    def add_media(self, path):
        key = secrets.token_urlsafe(12)
        duration = probe(path)
        self.media[key] = (path, duration)
        return {
            "id": key, "name": path.name, "duration": duration,
            "bytes": path.stat().st_size, "url": self.prefix + "/media/" + key,
        }


class ClipHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def authorized_path(self):
        if self.headers.get("Host") != self.server.origin.removeprefix("http://"):
            return None
        return self.path.removeprefix(self.server.prefix) if self.path.startswith(self.server.prefix + "/") else None

    def reply(self, content, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        path = self.authorized_path()
        try:
            if path == "/":
                self.reply(HTML.read_bytes(), "text/html; charset=utf-8")
            elif path and path.startswith("/media/") and path[7:] in self.server.media:
                self.stream(self.server.media[path[7:]][0])
            else:
                self.send_error(404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except FileNotFoundError:
            self.send_error(404)

    def stream(self, path):
        with path.open("rb") as media:
            size = os.fstat(media.fileno()).st_size
            first, last = 0, size - 1
            header = self.headers.get("Range")
            if header:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
                if not match or not any(match.groups()):
                    self.send_error(416)
                    return
                start, end = match.groups()
                if start:
                    first = int(start)
                    last = min(last, int(end)) if end else last
                else:
                    first = max(0, size - int(end))
                if first > last:
                    self.send_error(416)
                    return
            remaining = last - first + 1
            self.send_response(206 if header else 200)
            mime = mimetypes.guess_type(path.name)[0] or ""
            self.send_header("Content-Type", mime if mime.startswith("video/") else "application/octet-stream")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(remaining))
            if header:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            media.seek(first)
            while remaining:
                block = media.read(min(remaining, 256 * 1024))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def do_POST(self):
        path = self.authorized_path()
        if not path or self.headers.get("Origin") != self.server.origin or self.headers.get_content_type() != "application/json":
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ClipError("Invalid request size.")
            data = json.loads(self.rfile.read(length))
            result = self.action(path, data)
            status = 200
        except (ClipError, OSError, ValueError, KeyError, TypeError) as exc:
            result, status = {"error": str(exc)}, 400
        try:
            self.reply(json.dumps(result).encode(), "application/json", status)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def action(self, action, data):
        if not isinstance(data, dict):
            raise ClipError("Expected an object.")
        if action == "/pick":
            selected = show_picker("open")
            return self.server.add_media(Path(selected)) if selected else None
        if action == "/youtube":
            url = youtube_url(data["url"])
            info = fetch_youtube(url)
            return {
                "url": url, "title": info.get("title") or "YouTube video",
                "duration": info.get("duration"), "chapters": info.get("chapters") or [],
            }
        if action == "/youtube-source":
            if data.get("authorized") is not True:
                raise ClipError("Confirm you have permission to download and use the source.")
            url = youtube_url(data["url"])
            destination = self.server.scratch / (secrets.token_hex(12) + ".mp4")
            fetch_youtube(url, destination)
            return self.server.add_media(destination)
        if action == "/export":
            source, duration = self.server.media[data["id"]]
            start, end = float(data["start"]), float(data["end"])
            preset, limit = data["preset"], int(data["limit"])
            if not (0 <= start < end <= duration + .001 and end - start >= .034):
                raise ClipError("Choose a range at least one frame long within the source.")
            if preset not in PRESETS or limit not in LIMITS:
                raise ClipError("Choose a valid preset and attachment limit.")
            picked = show_picker("save", source.stem + "-clip.mp4" if source.parent != self.server.scratch else "youtube-clip.mp4")
            if not picked:
                return None
            destination = Path(picked)
            if destination.suffix.lower() != ".mp4" or destination.resolve() == source.resolve():
                raise ClipError("Save to a different file with an .mp4 extension.")
            result = encode(source, destination, start, end, preset, limit, data.get("fit") is True)
            key = secrets.token_urlsafe(12)
            self.server.exports[key] = destination
            return {"id": key, **result}
        if action == "/reveal":
            destination = self.server.exports[data["id"]]
            subprocess.Popen(["explorer.exe", "/select," + str(destination)])
            return None
        if action == "/quit":
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return None
        raise ClipError("Unknown action.")


def main():
    missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing:
        message = "Install FFmpeg and make ffmpeg.exe and ffprobe.exe available on PATH."
        ctypes.windll.user32.MessageBoxW(None, message, "WhatsApp Clip Maker", 0x10)
        return 1
    with tempfile.TemporaryDirectory(prefix="whatsapp-clip-maker-") as scratch:
        with ClipServer(scratch) as server:
            address = server.origin + server.prefix + "/"
            print("WhatsApp Clip Maker is running locally. Click Exit in the app when finished.")
            if not webbrowser.open(address):
                print(address)
            server.serve_forever()
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--picker"]:
        picker_main(*sys.argv[2:])
    else:
        raise SystemExit(main())
