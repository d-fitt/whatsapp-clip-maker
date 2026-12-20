# WhatsApp Clip Maker

A local Windows clip editor that opens in your browser. Paste a YouTube link for chapters and a start link, or open a video file to preview and export an exact time range. Windows Snipping Tool MP4 recordings open directly from disk.

## Run on Windows

1. Extract the ZIP or clone the repository.
2. Make sure Python 3.10 or newer with Tk, FFmpeg and FFprobe are on PATH. Install Node.js 20 or newer or Deno for YouTube lookups.
3. Double-click **Start Clip Maker.cmd**. On first launch it installs the YouTube helper in a virtual environment inside the app folder.
4. Click **Exit** in Clip Maker when finished.

## Share a link or file

- **YouTube**. Paste a link and load the video. Pick a chapter or enter times such as `1:10` and `1:40.250`. **Copy start link** opens the original video at the start time and playback continues. If YouTube metadata is unavailable, enter the start time manually.
- **MP4**. Open a local recording or attach the matching source to a loaded YouTube video. Use locally downloaded originals or the built-in YouTube source action only for media you have permission to download and use. If an extractor fails, the original file is the fallback. Preview the range, choose a preset and save. The preview uses the browser's installed media decoders.
- **Size**. Standard targets about 6 MB per 30 seconds and Gameplay targets about 8–12 MB. Exports use H.264/AAC MP4 where audio is present, up to 720p at 30 fps. **Fit to limit** lowers the bitrate and verifies the finished file. The slower-connection fit uses up to 480p. **Trim shorter** returns focus to End. The actual file size appears after export.

The app serves the UI and selected media only on your PC. YouTube lookup and source downloads contact YouTube. Files are saved locally for you to attach in WhatsApp.

[WhatsApp attachment limits](https://faq.whatsapp.com/453914586839706/?cms_platform=windows-desktop) · [YouTube Studio downloads](https://support.google.com/youtube/answer/56100)
