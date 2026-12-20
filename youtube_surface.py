"""Host the official YouTube player in a child WebView2 window."""

import ctypes
import json
import os
from pathlib import Path

from clip_maker import ClipError


ROOT = Path(__file__).resolve().parent


class YouTubeSurface:
    def __init__(self, video, scratch):
        runtime = ROOT / "player_runtime"
        if not runtime.is_dir():
            runtime = ROOT / "work" / "native-build" / "player_runtime"
        if not runtime.is_dir():
            raise ClipError("The embedded player is unavailable. Run the player build step or open YouTube.")
        try:
            import clr

            ctypes.WinDLL(str(runtime / "WebView2Loader.dll"))
            for assembly in ("Microsoft.Web.WebView2.Core", "Microsoft.Web.WebView2.WinForms", "EmbeddedPlayer"):
                clr.AddReference(str(runtime / (assembly + ".dll")))
            from ClipMaker import EmbeddedPlayer
        except Exception as exc:
            raise ClipError("The embedded player could not start. Check the Microsoft Edge WebView2 Runtime.") from exc

        profile = Path(os.environ.get("LOCALAPPDATA", scratch)) / "YouTube Clip Maker" / "PlayerProfile"
        self.host = EmbeddedPlayer(
            video.winfo_id(), max(1, video.winfo_width()), max(1, video.winfo_height()),
            str(ROOT / "youtube-player"), str(profile),
        )
        self.ready = False
        self.pending_seek = None

    def load(self, video_id):
        self.ready = False
        self.pending_seek = None
        self.host.Load(video_id)

    def resize(self, width, height):
        self.host.Resize(width, height)

    def hide(self):
        self.ready = False
        self.host.Hide()

    def poll(self):
        while message := self.host.Poll():
            data = json.loads(message)
            if data.get("ready") and not self.ready:
                self.ready = True
                if self.pending_seek is not None:
                    self.host.Send("seek", self.pending_seek)
                    self.pending_seek = None
            yield data

    def send(self, action, seconds=0):
        if not self.ready and action == "seek":
            self.pending_seek = seconds
        else:
            self.host.Send(action, seconds)

    def close(self):
        self.host.Close()
