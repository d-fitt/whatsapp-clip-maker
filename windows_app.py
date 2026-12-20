"""Native Windows entry point for YouTube Clip Maker."""

import ctypes
import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk
import webbrowser
import winreg

from clip_maker import ClipError, PRESETS, encode, fetch_youtube, probe, youtube_url
from youtube_surface import YouTubeSurface


NAME = "YouTube Clip Maker"
LIMITS = {
    "Video · 64 MB (slower connection)": 64_000_000,
    "Video · 100 MB (faster connection)": 100_000_000,
    "Document · 2 GB": 2_000_000_000,
}
VIDEO_FILES = [("Video files", "*.mp4 *.mov *.mkv *.webm *.avi *.m4v"), ("All files", "*.*")]
PALETTES = {
    "light": dict(background="#edf3ef", panel="#ffffff", field="#f7faf8", text="#162a21", muted="#52675b",
                  border="#d0dfd6", accent="#14644a", on_accent="#ffffff", hover="#deeee5", selected="#d3eddf",
                  stage="#112e26", stage_text="#e2faee", disabled="#81918a"),
    "dark": dict(background="#111b19", panel="#1a2925", field="#15221f", text="#edf7f1", muted="#b1c5bb",
                 border="#40554c", accent="#89e3b9", on_accent="#112b21", hover="#2b443a", selected="#285441",
                 stage="#0d1815", stage_text="#cef4df", disabled="#81998e"),
}


def preferred_theme():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def set_dpi_awareness():
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        ctypes.windll.user32.SetProcessDPIAware()


class VLCPlayer:
    def __init__(self, handle):
        roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "VideoLAN" / "VLC"]
        if os.environ.get("VLC_HOME"):
            roots.insert(0, Path(os.environ["VLC_HOME"]))
        folder = next((root for root in roots if (root / "libvlc.dll").is_file()), None)
        if folder is None:
            raise ClipError("Install 64-bit VLC to play video in Clip Maker.")
        self.dll_directory = os.add_dll_directory(str(folder))
        self.dll = ctypes.CDLL(str(folder / "libvlc.dll"))
        pointer, integer, millis = ctypes.c_void_p, ctypes.c_int, ctypes.c_int64
        self.bind("new", pointer, integer, ctypes.POINTER(ctypes.c_char_p))
        self.bind("release", None, pointer)
        self.bind("media_new_path", pointer, pointer, ctypes.c_char_p)
        self.bind("media_new_location", pointer, pointer, ctypes.c_char_p)
        self.bind("media_release", None, pointer)
        self.bind("media_player_new", pointer, pointer)
        self.bind("media_player_release", None, pointer)
        self.bind("media_player_set_hwnd", None, pointer, pointer)
        self.bind("media_player_set_media", None, pointer, pointer)
        self.bind("media_player_play", integer, pointer)
        self.bind("media_player_stop", None, pointer)
        self.bind("media_player_get_state", integer, pointer)
        self.bind("media_player_get_time", millis, pointer)
        self.bind("media_player_set_time", None, pointer, millis)
        self.bind("media_player_is_seekable", integer, pointer)
        self.bind("media_player_set_pause", None, pointer, integer)
        self.bind("video_set_mouse_input", None, pointer, integer)
        self.bind("video_set_key_input", None, pointer, integer)
        self.instance = self.new(0, None)
        if not self.instance:
            raise ClipError("VLC could not start its playback engine.")
        self.player = self.media_player_new(self.instance)
        if not self.player:
            self.release(self.instance)
            raise ClipError("VLC could not create a video player.")
        win = ctypes.windll.user32
        win.SetWindowLongW(ctypes.c_void_p(handle), -16, win.GetWindowLongW(ctypes.c_void_p(handle), -16) | 0x02000000)
        self.media_player_set_hwnd(self.player, handle)
        self.video_set_mouse_input(self.player, 0)
        self.video_set_key_input(self.player, 0)

    def bind(self, name, result, *args):
        function = getattr(self.dll, "libvlc_" + name)
        function.argtypes = args
        function.restype = result
        setattr(self, name, function)

    def open(self, location, stream):
        self.stop()
        create = self.media_new_location if stream else self.media_new_path
        media = create(self.instance, str(location).encode("utf-8"))
        if not media:
            raise ClipError("The preview source could not be opened.")
        self.media_player_set_media(self.player, media)
        self.media_release(media)
        self.play()

    def play(self):
        if self.media_player_play(self.player) == -1:
            raise ClipError("The video preview could not start.")

    def stop(self):
        self.media_player_stop(self.player)

    def pause(self):
        self.media_player_set_pause(self.player, 1)

    @property
    def state(self):
        return self.media_player_get_state(self.player)

    @property
    def time(self):
        return max(0, self.media_player_get_time(self.player)) / 1000

    def seek(self, seconds):
        if not self.media_player_is_seekable(self.player):
            return False
        self.media_player_set_time(self.player, round(seconds * 1000))
        return True

    def close(self):
        self.stop()
        self.media_player_release(self.player)
        self.release(self.instance)
        self.dll_directory.close()


def stamp(seconds):
    milliseconds = round(seconds * 1000)
    minutes, remainder = divmod(milliseconds, 60_000)
    whole, fraction = divmod(remainder, 1000)
    text = f"{minutes}:{whole:02d}"
    return text + (f".{fraction:03d}".rstrip("0") if fraction else "")


def parse_time(text):
    parts = text.strip().split(":")
    if not 1 <= len(parts) <= 3 or not re.fullmatch(r"\d+(?:\.\d{1,3})?", parts[-1]):
        raise ValueError
    if not all(re.fullmatch(r"\d+", part) for part in parts[:-1]):
        raise ValueError
    return sum(float(part) * 60 ** index for index, part in enumerate(reversed(parts)))


def size_label(size):
    if size < 100_000:
        return f"{math.ceil(size / 1000)} KB"
    return f"{size / 1_000_000:.1f} MB"


class ClipMaker:
    def __init__(self, root, scratch):
        self.root = root
        self.scratch = Path(scratch)
        self.player = None
        self.embedded = None
        self.showing_youtube = False
        self.youtube_running = False
        self.youtube_error = None
        self.position = 0
        self.pending_seek = None
        self.preview_location = None
        self.range_playing = False
        self.dragging = False
        self.last_player_state = None
        self.source = None
        self.youtube = None
        self.youtube_title = None
        self.length = self.start = self.end = 0
        self.chapter_ranges = []
        self.valid_range = False
        self.fit = self.over_limit = False
        self.destination = None
        self.busy = False
        self.completed = queue.Queue()
        self.dpi = 96
        self.settings = Path(os.environ.get("LOCALAPPDATA", scratch)) / "YouTube Clip Maker" / "settings.json"
        self.theme = preferred_theme()
        try:
            saved_theme = json.loads(self.settings.read_text(encoding="utf-8")).get("theme")
            if saved_theme in PALETTES:
                self.theme = saved_theme
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        self.status = tk.StringVar(value="Paste a YouTube link or open a local recording.")
        self.export_status = tk.StringVar()
        self.url = tk.StringVar()
        self.start_text = tk.StringVar(value="0:00")
        self.end_text = tk.StringVar(value="0:00")
        self.preset = tk.StringVar(value="Standard")
        self.limit = tk.StringVar(value=next(iter(LIMITS)))
        self.setting_range = False
        self.render_window()
        self.root.after(90, self.tick)

    def render_window(self):
        root = self.root
        root.title(NAME)
        root.protocol("WM_DELETE_WINDOW", self.close)
        icon = Path(__file__).with_name("ClipMaker.ico")
        if not icon.exists():
            icon = Path(__file__).parent / "work" / "native-build" / "ClipMaker.ico"
        if icon.exists():
            root.iconbitmap(icon)

        self.style = ttk.Style(root)
        self.style.theme_use("clam")
        self.fonts = {
            "body": font.Font(root, family="Segoe UI"),
            "title": font.Font(root, family="Segoe UI Semibold"),
            "heading": font.Font(root, family="Segoe UI Semibold"),
            "size": font.Font(root, family="Segoe UI Semibold"),
        }
        self.main = main = ttk.Frame(root, padding=16)
        main.pack(fill="both", expand=True)
        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 11))
        ttk.Label(header, text=NAME, style="Title.TLabel").pack(side="left")
        self.theme_button = ttk.Button(header, command=self.toggle_theme, style="Secondary.TButton")
        self.theme_button.pack(side="right")
        source = ttk.Frame(main)
        source.pack(fill="x")
        self.url_entry = ttk.Entry(source, textvariable=self.url)
        self.url_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.url_entry.bind("<Return>", lambda _event: self.load_youtube())
        self.load_button = ttk.Button(source, text="Load YouTube", command=self.load_youtube)
        self.load_button.pack(side="left", padx=(8, 0))
        self.open_button = ttk.Button(source, text="Open video file", command=self.open_file)
        self.open_button.pack(side="left", padx=(8, 0))
        self.watch_button = ttk.Button(source, text="Open on YouTube", command=self.watch_source)
        self.watch_button.pack(side="left", padx=(8, 0))
        self.source_status = ttk.Label(main, textvariable=self.status, style="Muted.TLabel")
        self.source_status.pack(anchor="w", fill="x", pady=(6, 12))

        self.body = body = ttk.Frame(main)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, minsize=295)
        body.rowconfigure(0, weight=1)
        self.editor = editor = ttk.Frame(body, padding=12, style="Panel.TFrame")
        editor.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        editor.columnconfigure(0, weight=1)
        editor.rowconfigure(0, weight=1, minsize=170)
        self.video = tk.Frame(editor, background="#132c25", highlightthickness=0)
        self.video.grid(row=0, column=0, sticky="nsew")
        self.video.bind("<Configure>", self.resize_player)
        self.placeholder = tk.Label(
            self.video, text="Choose a video to start", background="#132c25",
            foreground="#e6f7ec", font=self.fonts["size"]
        )
        self.placeholder.place(relx=.5, rely=.5, anchor="center")

        transport = ttk.Frame(editor, style="Panel.TFrame")
        transport.grid(row=1, column=0, sticky="ew", pady=(8, 5))
        self.play_button = ttk.Button(transport, text="Play", command=self.toggle_play)
        self.play_button.pack(side="left")
        self.preview_button = ttk.Button(transport, text="Play selection", command=self.play_selection)
        self.preview_button.pack(side="left", padx=(6, 0))
        self.clock = ttk.Label(transport, text="0:00 / 0:00", style="Panel.TLabel")
        self.clock.pack(side="right")

        self.seek = ttk.Scale(editor, from_=0, to=30, orient="horizontal")
        self.seek.grid(row=2, column=0, sticky="ew")
        self.seek.bind("<ButtonPress-1>", self.seek_press)
        self.seek.bind("<ButtonRelease-1>", self.seek_release)
        self.seek.bind("<KeyRelease>", self.seek_release)
        self.track = tk.Canvas(editor, height=11, background="#e4ede7", highlightthickness=0)
        self.track.grid(row=3, column=0, sticky="ew", pady=(4, 12))
        self.track.bind("<Configure>", lambda _event: self.paint_track())
        clip = ttk.Frame(editor, style="Panel.TFrame")
        clip.grid(row=4, column=0, sticky="ew")
        ttk.Label(clip, text="Start", style="Panel.TLabel").pack(side="left")
        self.start_entry = ttk.Entry(clip, textvariable=self.start_text, width=11)
        self.start_entry.pack(side="left", padx=(6, 6))
        self.mark_start = ttk.Button(clip, text="Set start", command=lambda: self.mark("start"))
        self.mark_start.pack(side="left", padx=(0, 10))
        ttk.Label(clip, text="End", style="Panel.TLabel").pack(side="left")
        self.end_entry = ttk.Entry(clip, textvariable=self.end_text, width=11)
        self.end_entry.pack(side="left", padx=(6, 6))
        self.mark_end = ttk.Button(clip, text="Set end", command=lambda: self.mark("end"))
        self.mark_end.pack(side="left")
        self.start_text.trace_add("write", self.range_changed)
        self.end_text.trace_add("write", self.range_changed)
        self.duration_label = ttk.Label(editor, style="Panel.TLabel")
        self.duration_label.grid(row=5, column=0, sticky="w", pady=(5, 8))
        chapters = ttk.Frame(editor, style="Panel.TFrame")
        chapters.grid(row=6, column=0, sticky="ew", pady=(5, 0))
        chapters.columnconfigure(0, weight=1)
        chapter_header = ttk.Frame(chapters, style="Panel.TFrame")
        chapter_header.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        ttk.Label(chapter_header, text="Chapters", style="Heading.TLabel").pack(side="left")
        self.chapter_note = ttk.Label(chapter_header, style="PanelMuted.TLabel")
        self.chapter_note.pack(side="left", padx=(9, 0))
        self.chapter_list = ttk.Treeview(
            chapters, columns=("start", "title", "length"), displaycolumns=("start", "title", "length"),
            height=3, selectmode="browse", show="headings", style="Chapters.Treeview",
        )
        self.chapter_list.heading("start", text="Starts")
        self.chapter_list.heading("title", text="Chapter")
        self.chapter_list.heading("length", text="Length", anchor="e")
        self.chapter_list.column("start", stretch=False, anchor="w")
        self.chapter_list.column("title", stretch=True, anchor="w")
        self.chapter_list.column("length", stretch=False, anchor="e")
        self.chapter_list.grid(row=1, column=0, sticky="ew")
        self.chapter_list.bind("<<TreeviewSelect>>", self.select_chapter)
        self.chapter_scroll = ttk.Scrollbar(chapters, orient="vertical", command=self.chapter_list.yview)
        self.chapter_scroll.grid(row=1, column=1, sticky="ns")
        self.chapter_list.configure(yscrollcommand=self.chapter_scroll.set)

        self.share = share = ttk.Frame(body, padding=14, style="Panel.TFrame")
        share.grid(row=0, column=1, sticky="nsew")
        ttk.Label(share, text="Share", style="Heading.TLabel").pack(anchor="w")
        self.copy_button = ttk.Button(share, text="Copy share text", command=self.copy_link)
        self.copy_button.pack(fill="x", pady=(8, 0))
        self.link_note = ttk.Label(share, style="PanelMuted.TLabel")
        self.link_note.pack(anchor="w", pady=(3, 9))
        self.download_button = ttk.Button(share, text="Download source for export", command=self.download)
        self.download_button.pack(fill="x")
        self.permission_note = ttk.Label(share, text="Use media you own or have permission to use.", style="PanelMuted.TLabel")
        self.permission_note.pack(anchor="w", pady=(3, 0))
        ttk.Separator(share).pack(fill="x", pady=12)
        ttk.Label(share, text="Export MP4", style="Heading.TLabel").pack(anchor="w")
        self.preset_picker = ttk.Combobox(share, textvariable=self.preset, values=("Standard", "Gameplay"), state="readonly")
        self.preset_picker.pack(fill="x", pady=(6, 6))
        self.preset_picker.bind("<<ComboboxSelected>>", self.reset_fit)
        self.limit_picker = ttk.Combobox(share, textvariable=self.limit, values=tuple(LIMITS), state="readonly")
        self.limit_picker.pack(fill="x", pady=(0, 5))
        self.limit_picker.bind("<<ComboboxSelected>>", self.reset_fit)
        ttk.Button(
            share, text="WhatsApp limits",
            command=lambda: webbrowser.open("https://faq.whatsapp.com/453914586839706/?cms_platform=windows-desktop"),
        ).pack(anchor="w")
        self.estimate_label = ttk.Label(share, style="Size.TLabel")
        self.estimate_label.pack(anchor="w", pady=(8, 0))
        self.quality = ttk.Label(share, style="Panel.TLabel")
        self.quality.pack(anchor="w")
        fit_row = ttk.Frame(share, style="Panel.TFrame")
        fit_row.pack(fill="x", pady=(7, 7))
        self.fit_button = ttk.Button(fit_row, text="Fit to limit", command=self.fit_clip)
        self.fit_button.pack(side="left")
        self.trim_button = ttk.Button(fit_row, text="Trim shorter", command=self.trim)
        self.trim_button.pack(side="left", padx=(6, 0))
        self.export_button = ttk.Button(share, text="Export MP4", style="Action.TButton", command=self.export)
        self.export_button.pack(fill="x")
        self.export_feedback = ttk.Label(share, textvariable=self.export_status, style="Panel.TLabel")
        self.export_feedback.pack(anchor="w", pady=(7, 0))
        self.reveal_button = ttk.Button(share, text="Show in folder", command=self.reveal)
        self.reveal_button.pack(anchor="w", pady=(3, 0))
        self.set_chapters([])
        self.apply_theme()
        root.update_idletasks()
        self.apply_dpi(self.window_dpi(), initial=True)
        self.update_controls()
        self.url_entry.focus_set()

    def top_hwnd(self):
        user = ctypes.windll.user32
        user.GetAncestor.restype = ctypes.c_void_p
        return user.GetAncestor(ctypes.c_void_p(self.root.winfo_id()), 2)

    def window_dpi(self):
        try:
            return ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(self.top_hwnd())) or 96
        except AttributeError:
            return 96

    def pixels(self, value):
        return round(value * self.dpi / 96)

    def apply_dpi(self, dpi, initial=False):
        self.dpi = dpi
        self.root.tk.call("tk", "scaling", dpi / 72)
        px = self.pixels
        for name, size in (("body", 14), ("title", 26), ("heading", 16), ("size", 22)):
            self.fonts[name].configure(size=-px(size))
        self.style.configure("TButton", padding=(px(10), px(6)))
        self.style.configure("TCombobox", padding=(px(5), px(4)))
        self.style.configure("Chapters.Treeview", rowheight=px(28))
        self.style.configure("Chapters.Treeview.Heading", padding=(px(5), px(4)))
        self.main.configure(padding=px(16))
        self.editor.configure(padding=px(12))
        self.share.configure(padding=px(14))
        self.body.columnconfigure(1, minsize=px(310))
        self.editor.rowconfigure(0, minsize=px(205))
        self.editor.grid_configure(padx=(0, px(12)))
        self.chapter_list.column("start", width=px(64), minwidth=px(55))
        self.chapter_list.column("title", width=px(170), minwidth=px(115))
        self.chapter_list.column("length", width=px(66), minwidth=px(55))
        self.track.configure(height=px(12))
        for label in (self.link_note, self.permission_note, self.export_feedback):
            label.configure(wraplength=px(270))
        self.source_status.configure(wraplength=px(870))
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.root.minsize(min(px(870), int(screen_width * .94)), min(px(650), int(screen_height * .9)))
        if initial:
            width = min(px(1140), int(screen_width * .94))
            height = min(px(820), int(screen_height * .92))
            self.root.geometry(f"{width}x{height}")

    def apply_theme(self):
        self.palette = p = PALETTES[self.theme]
        style = self.style
        self.root.configure(background=p["background"])
        style.configure(".", font=self.fonts["body"], foreground=p["text"], background=p["background"],
                        bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"],
                        troughcolor=p["field"], selectbackground=p["selected"], selectforeground=p["text"])
        style.configure("Panel.TFrame", background=p["panel"])
        style.configure("Panel.TLabel", background=p["panel"])
        style.configure("Muted.TLabel", foreground=p["muted"])
        style.configure("PanelMuted.TLabel", background=p["panel"], foreground=p["muted"])
        style.configure("Heading.TLabel", background=p["panel"], font=self.fonts["heading"])
        style.configure("Title.TLabel", font=self.fonts["title"])
        style.configure("Size.TLabel", background=p["panel"], font=self.fonts["size"])
        style.configure("TButton", background=p["field"], foreground=p["text"], focuscolor=p["accent"])
        style.map("TButton", background=[("active", p["hover"])], foreground=[("disabled", p["disabled"])])
        style.configure("Action.TButton", background=p["accent"], foreground=p["on_accent"], bordercolor=p["accent"])
        style.map("Action.TButton", background=[("disabled", p["field"]), ("active", p["selected"])],
                  foreground=[("disabled", p["disabled"]), ("active", p["text"])])
        style.configure("TEntry", fieldbackground=p["field"], foreground=p["text"], insertcolor=p["text"])
        style.map("TEntry", fieldbackground=[("disabled", p["field"])], foreground=[("disabled", p["disabled"])])
        style.configure("TCombobox", fieldbackground=p["field"], foreground=p["text"], arrowcolor=p["text"])
        style.map("TCombobox", fieldbackground=[("readonly", p["field"])], selectforeground=[("readonly", p["text"])],
                  selectbackground=[("readonly", p["field"])], foreground=[("disabled", p["disabled"])])
        style.configure("Chapters.Treeview", background=p["field"], fieldbackground=p["field"], foreground=p["text"])
        style.configure("Chapters.Treeview.Heading", background=p["panel"], foreground=p["muted"], font=self.fonts["heading"])
        style.map("Chapters.Treeview", background=[("selected", p["selected"])], foreground=[("selected", p["text"])])
        for combobox in (self.preset_picker, self.limit_picker):
            popdown = self.root.tk.call("ttk::combobox::PopdownWindow", str(combobox))
            self.root.tk.call(str(popdown) + ".f.l", "configure", "-background", p["field"], "-foreground", p["text"],
                              "-selectbackground", p["selected"], "-selectforeground", p["text"])
        self.video.configure(background=p["stage"])
        self.placeholder.configure(background=p["stage"], foreground=p["stage_text"])
        self.track.configure(background=p["field"])
        self.theme_button.configure(text="Light mode" if self.theme == "dark" else "Dark mode")
        try:
            enabled = ctypes.c_int(self.theme == "dark")
            ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(self.top_hwnd()), 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
        except OSError:
            pass
        self.paint_track()

    def toggle_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.apply_theme()
        try:
            self.settings.parent.mkdir(parents=True, exist_ok=True)
            self.settings.write_text(json.dumps({"theme": self.theme}), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def enable(widget, enabled):
        widget.state(["!disabled" if enabled else "disabled"])

    def update_controls(self):
        ready = bool(self.source or self.youtube)
        media = bool(self.preview_location and self.player or self.showing_youtube and self.embedded and self.embedded.ready)
        estimate = (self.end - self.start) * PRESETS[self.preset.get().lower()] / 8 if self.valid_range else 0
        limit = LIMITS[self.limit.get()]
        oversized = estimate > limit or self.over_limit
        if self.fit:
            estimate = min(estimate, limit * .95)
        for widget in (self.load_button, self.open_button, self.url_entry, self.preset_picker, self.limit_picker):
            self.enable(widget, not self.busy)
        for widget in (self.start_entry, self.end_entry):
            self.enable(widget, ready and not self.busy)
        self.enable(self.watch_button, bool(self.youtube))
        for widget in (self.play_button, self.seek):
            self.enable(widget, media)
        for widget in (self.mark_start, self.mark_end):
            self.enable(widget, media and not self.busy)
        self.enable(self.preview_button, media and self.valid_range and self.end > self.start)
        self.enable(self.copy_button, bool(self.youtube and self.valid_range))
        self.enable(self.download_button, bool(self.youtube and not self.busy and not self.source))
        self.enable(self.fit_button, bool(self.source and oversized and not self.fit and not self.busy))
        self.enable(self.trim_button, bool(oversized and not self.busy))
        self.enable(self.export_button, bool(self.source and self.valid_range and self.end - self.start >= .034 and not self.busy and (not oversized or self.fit)))
        self.enable(self.reveal_button, bool(self.destination))
        self.estimate_label.configure(text=f"~{size_label(estimate)} estimated" if estimate else "—")
        quality = 480 if self.fit and limit == 64_000_000 else 720
        self.quality.configure(text=f"Up to {quality}p · 30 fps")
        self.link_note.configure(text=f"Includes a link from {stamp(int(self.start))} and a link to the full video." if self.youtube else "Load a YouTube URL to copy links to the clip start and full video.")
        self.duration_label.configure(text=f"{stamp(self.end - self.start)} selected" if self.valid_range else ("Check the start and end times." if ready else ""))
        self.paint_track()

    def paint_track(self):
        self.track.delete("all")
        if not self.length:
            return
        width = self.track.winfo_width()
        height = self.track.winfo_height()
        if self.valid_range:
            self.track.create_rectangle(width * self.start / self.length, 0, width * self.end / self.length,
                                        height, fill=self.palette["selected"], outline="")
        for start, _ in self.chapter_ranges:
            if 0 < start < self.length:
                x = width * start / self.length
                self.track.create_line(x, 0, x, height, fill=self.palette["muted"], width=self.pixels(1))
        position = min(width - 1, width * self.position / self.length)
        self.track.create_line(position, 0, position, height, fill=self.palette["accent"], width=self.pixels(2))

    def tick(self):
        dpi = self.window_dpi()
        if dpi != self.dpi:
            self.apply_dpi(dpi)
        while not self.completed.empty():
            callback, result, error = self.completed.get_nowait()
            self.busy = False
            if error:
                self.status.set(str(error))
                self.export_status.set("")
                if "exceeded the selected limit" in str(error):
                    self.over_limit = True
                    self.fit = False
            else:
                callback(result)
            self.update_controls()
        if self.showing_youtube and self.embedded:
            was_ready = self.embedded.ready
            for item in self.embedded.poll():
                self.youtube_event(item)
            if was_ready != self.embedded.ready:
                self.update_controls()
        elif self.player and self.preview_location:
            state = self.player.state
            if self.pending_seek is not None and self.player.seek(self.pending_seek):
                self.pending_seek = None
            self.position = self.player.time
            if self.range_playing and self.pending_seek is None and self.position >= self.end:
                self.player.pause()
                self.range_playing = False
            if state == 7 and self.last_player_state != 7:
                self.status.set("The video could not play. Try opening a local copy.")
            self.last_player_state = state
            self.update_position(state in (1, 2, 3))
        self.root.after(90, self.tick)

    def update_position(self, playing):
        if not self.dragging:
            self.seek.set(self.position)
        self.clock.configure(text=f"{stamp(self.position)} / {stamp(self.length)}")
        self.play_button.configure(text="Pause" if playing else "Play")
        self.paint_track()

    def youtube_event(self, item):
        if "error" in item:
            self.youtube_error = item["error"]
            self.status.set(item["error"])
            return
        if not item.get("ready"):
            return
        duration = item.get("duration")
        if not self.length and isinstance(duration, (int, float)) and duration > 0:
            self.length = duration
            self.seek.configure(to=duration)
            if self.end > duration:
                self.set_range(0, min(30, duration))
        self.position = item.get("time") or 0
        self.youtube_running = item.get("state") in (1, 3)
        if self.range_playing and self.position >= self.end:
            self.embedded.send("pause")
            self.range_playing = False
        self.update_position(self.youtube_running)

    def resize_player(self, event):
        if self.embedded:
            self.embedded.resize(event.width, event.height)

    def task(self, message, work, callback):
        if self.busy:
            return
        self.busy = True
        self.status.set(message)
        self.update_controls()

        def execute():
            try:
                self.completed.put((callback, work(), None))
            except Exception as exc:
                self.completed.put((callback, None, exc))

        threading.Thread(target=execute, daemon=True).start()

    def set_range(self, start, end):
        self.setting_range = True
        self.start_text.set(stamp(start))
        self.end_text.set(stamp(end))
        self.setting_range = False
        self.range_changed()

    def range_changed(self, *_args):
        if self.setting_range:
            return
        try:
            start, end = parse_time(self.start_text.get()), parse_time(self.end_text.get())
            self.valid_range = math.isfinite(start) and math.isfinite(end) and 0 <= start <= end
            self.valid_range &= not self.length or end <= self.length + .001
            if self.valid_range:
                self.start, self.end = start, end
        except (ValueError, OverflowError):
            self.valid_range = False
        selected = self.chapter_list.selection()
        if selected:
            start, end = self.chapter_ranges[int(selected[0])]
            if not self.valid_range or abs(start - self.start) >= .001 or abs(end - self.end) >= .001:
                self.chapter_list.selection_remove(*selected)
        self.reset_fit()

    def reset_fit(self, _event=None):
        self.fit = self.over_limit = False
        self.destination = None
        self.export_status.set("")
        self.update_controls()

    def set_chapters(self, chapters):
        self.chapter_list.delete(*self.chapter_list.get_children())
        self.chapter_ranges = []
        for chapter in chapters:
            start = chapter.get("start_time")
            end = chapter.get("end_time")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or not 0 <= start < end:
                continue
            index = len(self.chapter_ranges)
            self.chapter_ranges.append((start, end))
            title = " ".join((chapter.get("title") or "Chapter").split())
            self.chapter_list.insert("", "end", iid=str(index), values=(stamp(start), title, stamp(end - start)))
        if self.chapter_ranges:
            self.chapter_note.configure(text="Select a chapter to jump there and set the clip range.")
            self.chapter_list.grid()
            self.chapter_scroll.grid()
        else:
            self.chapter_note.configure(text="No chapters available.")
            self.chapter_list.grid_remove()
            self.chapter_scroll.grid_remove()

    def select_chapter(self, _event):
        selected = self.chapter_list.selection()
        if not selected or self.busy:
            return
        start, end = self.chapter_ranges[int(selected[0])]
        if self.length and end > self.length + .001:
            self.chapter_list.selection_remove(*selected)
            self.status.set("That chapter is outside the attached source.")
            return
        self.range_playing = False
        self.set_range(start, end)
        self.goto(start)

    def reset_source(self):
        if self.embedded:
            self.embedded.hide()
        if self.player:
            self.player.stop()
        self.showing_youtube = self.youtube_running = False
        self.youtube_error = None
        self.placeholder.place(relx=.5, rely=.5, anchor="center")
        self.source = self.youtube = self.preview_location = None
        self.youtube_title = None
        self.last_player_state = self.pending_seek = None
        self.length = self.position = 0
        self.range_playing = False
        self.set_chapters([])
        self.set_range(0, 0)
        self.seek.set(0)
        self.clock.configure(text="0:00 / 0:00")

    def load_youtube(self):
        if self.busy:
            return
        try:
            url = youtube_url(self.url.get())
        except (ClipError, ValueError) as exc:
            self.status.set(str(exc))
            return
        self.reset_source()
        self.youtube = url
        self.set_range(0, 30)
        try:
            self.root.update_idletasks()
            if not self.embedded:
                self.embedded = YouTubeSurface(self.video, self.scratch)
            self.showing_youtube = True
            self.placeholder.place_forget()
            self.embedded.load(url.rsplit("=", 1)[-1])
        except ClipError as exc:
            self.youtube_error = str(exc)
        self.task("Loading YouTube chapters…", lambda: fetch_youtube(url), self.youtube_ready)

    def youtube_ready(self, info):
        self.youtube_title = " ".join((info.get("title") or "").split())
        self.length = info.get("duration") or self.length
        self.seek.configure(to=self.length or 30)
        self.set_range(0, min(self.length or 30, 30))
        self.set_chapters(info.get("chapters") or [])
        self.status.set(self.youtube_error or self.youtube_title or "YouTube video")

    def open_file(self):
        path = filedialog.askopenfilename(title="Open source video", filetypes=VIDEO_FILES, parent=self.root)
        if not path:
            return
        # Retain the selected YouTube chapter when opening the matching original.
        attached = bool(self.youtube)
        if not attached:
            self.reset_source()
        source = Path(path)
        self.task("Opening " + source.name + "…", lambda: (source, probe(source)), self.local_ready)

    def local_ready(self, result):
        source, duration = result
        self.source, self.length = source, duration
        self.seek.configure(to=duration)
        if not (self.youtube and 0 <= self.start < self.end <= duration + .001):
            self.set_range(0, min(duration, 30))
        self.status.set(source.name if source.parent == self.scratch else f"{source.name} · {size_label(source.stat().st_size)}")
        self.open_preview(source, False)
        if self.start > 0:
            self.goto(self.start)

    def open_preview(self, location, stream):
        if self.embedded:
            self.embedded.hide()
        self.showing_youtube = False
        try:
            if not self.player:
                self.root.update_idletasks()
                self.player = VLCPlayer(self.video.winfo_id())
            self.player.open(location, stream)
        except (ClipError, OSError, AttributeError) as exc:
            self.status.set(str(exc))
            return
        self.preview_location = location
        self.range_playing = False
        self.last_player_state = None
        self.placeholder.place_forget()
        self.update_controls()

    def goto(self, seconds):
        if self.showing_youtube and self.embedded:
            self.embedded.send("seek", seconds)
        elif self.player and self.preview_location:
            self.pending_seek = None if self.player.seek(seconds) else seconds

    def toggle_play(self):
        if self.showing_youtube and self.embedded:
            self.range_playing = False
            self.embedded.send("pause" if self.youtube_running else "play")
            return
        if not self.player:
            return
        self.range_playing = False
        try:
            if self.player.state in (1, 2, 3):
                self.player.pause()
            else:
                self.player.play()
        except ClipError as exc:
            self.status.set(str(exc))

    def play_selection(self):
        if self.showing_youtube and self.embedded and self.valid_range:
            self.embedded.send("selection", self.start)
            self.range_playing = True
        elif self.player and self.valid_range:
            try:
                self.player.play()
                self.goto(self.start)
                self.range_playing = True
            except ClipError as exc:
                self.status.set(str(exc))

    def seek_press(self, _event):
        self.dragging = True

    def seek_release(self, _event):
        self.dragging = self.range_playing = False
        self.goto(self.seek.get())

    def mark(self, which):
        (self.start_text if which == "start" else self.end_text).set(stamp(self.position))

    def copy_link(self):
        if self.youtube and self.valid_range:
            seconds = int(self.start)
            lines = [self.youtube_title, f"Watch from {stamp(seconds)}: {self.youtube}&t={seconds}s", f"Full video: {self.youtube}"]
            text = "\n".join(line for line in lines if line)
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status.set("Share text copied with the full video link.")

    def watch_source(self):
        if self.youtube:
            webbrowser.open(self.youtube)

    def download(self):
        url = self.youtube
        destination = self.scratch / "YouTube source.mp4"

        def get_source():
            fetch_youtube(url, destination)
            return destination, probe(destination)

        self.task("Downloading the YouTube source for export…", get_source, self.local_ready)

    def fit_clip(self):
        self.fit = True
        self.update_controls()

    def trim(self):
        self.end_entry.focus_set()
        self.end_entry.selection_range(0, "end")

    def export(self):
        filename = filedialog.asksaveasfilename(
            title="Save clip", initialfile=self.source.stem + "-clip.mp4", defaultextension=".mp4",
            filetypes=[("MP4 video", "*.mp4")], parent=self.root,
        )
        if not filename:
            return
        destination = Path(filename)
        if destination.suffix.lower() != ".mp4" or destination.resolve() == self.source.resolve():
            self.status.set("Choose a different filename ending in .mp4.")
            return
        self.destination = None
        self.export_status.set("Encoding clip…")
        args = self.source, destination, self.start, self.end, self.preset.get().lower(), LIMITS[self.limit.get()], self.fit
        self.task("Exporting locally…", lambda: encode(*args), lambda result: self.exported(destination, result))

    def exported(self, destination, result):
        self.destination = destination
        self.export_status.set(f"{result['name']} · Actual size {size_label(result['bytes'])}")
        self.status.set("Clip saved.")

    def reveal(self):
        if self.destination:
            subprocess.Popen(["explorer.exe", "/select," + str(self.destination)])

    def close(self):
        if self.busy:
            self.status.set("Wait for the current operation to finish before closing.")
            return
        if self.player:
            self.player.close()
        if self.embedded:
            self.embedded.close()
        self.root.destroy()


def main():
    set_dpi_awareness()
    root = tk.Tk()
    with tempfile.TemporaryDirectory(prefix="youtube-clip-maker-") as scratch:
        app = ClipMaker(root, scratch)
        if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
            app.status.set("Install FFmpeg and FFprobe on PATH to open and export local video.")
        root.mainloop()


if __name__ == "__main__":
    # Windowed Python builds may not have console streams for the YouTube helper.
    with open(os.devnull, "w", encoding="utf-8") as sink:
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink
        try:
            main()
        except Exception as exc:
            messagebox.showerror(NAME, str(exc))
