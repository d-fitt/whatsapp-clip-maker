# YouTube Clip Maker

A native Windows app for sharing YouTube start links and saving excerpts as MP4. Paste a link or open a local recording, play the video in the app, and set the start and end with the timeline, chapters, or time fields.

## Run on Windows

Double-click **YouTube Clip Maker.exe**. The executable includes Python and the YouTube helper. It uses the Microsoft Edge WebView2 Runtime for YouTube’s official player, an installed copy of 64-bit VLC 3 for local playback, and FFmpeg and FFprobe on PATH for export. Node.js or Deno supports YouTube chapter lookup and source downloads.

The window opens before media inspection begins. Local videos play from disk, and YouTube loads its official player in the desktop preview. Hover over that player for YouTube’s controls. When YouTube blocks embedding for a video, **Open on YouTube** opens the original. Select a row in **Chapters** to jump to that section and fill in the clip range.

**Dark mode** and **Light mode** change the desktop interface. The app remembers the choice. Window layout and text scale to the display’s DPI.

## Share and export

- **Copy share text** copies the YouTube title when available, a link that starts at the selected time, and the original URL for the full video. The timed link keeps playing past the clip's end.
- **Export MP4** saves just the selected range. Use **Open video file** for media you own, including Windows Snipping Tool recordings. **Download source for export** is available for videos you own or have permission to download and use.
- **Standard** targets about 6 MB per 30 seconds. **Gameplay** targets about 8–12 MB. Both use H.264 video at up to 720p and 30 fps, plus AAC audio when present.
- Choose the WhatsApp attachment limit before exporting. **Fit to limit** reduces the bitrate and verifies the finished size. For the 64 MB video limit it also uses up to 480p. **Trim shorter** takes you to the End field. The app shows the actual file size after saving.

You attach and send the finished file in WhatsApp. The app saves clips on your PC.

## Source and build

To run from source on Windows, use Python 3.10 or newer with Tk and double-click **Start Clip Maker.cmd**. To build the executable, install `requirements-build.txt` and run `python build_windows.py`. The executable appears in `outputs`.

[WhatsApp attachment limits](https://faq.whatsapp.com/453914586839706/?cms_platform=windows-desktop) · [YouTube Studio downloads](https://support.google.com/youtube/answer/56100)
