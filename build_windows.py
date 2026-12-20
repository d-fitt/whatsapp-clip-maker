"""Build the single-file Windows release in outputs."""

from pathlib import Path

import PyInstaller.__main__
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent


def draw_icon(path):
    image = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 10, 246, 246), radius=59, fill="#176345")
    draw.rounded_rectangle((48, 76, 208, 180), radius=19, outline="#ebfff1", width=12)
    for x in (69, 187):
        for y in (100, 155):
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill="#ebfff1")
    draw.polygon([(112, 103), (112, 153), (155, 128)], fill="#ebfff1")
    image.save(path)


def main():
    build = ROOT / "work" / "native-build"
    build.mkdir(parents=True, exist_ok=True)
    icon = build / "ClipMaker.ico"
    draw_icon(icon)
    PyInstaller.__main__.run([
        "--noconfirm", "--onefile", "--windowed", "--name", "YouTube Clip Maker",
        "--distpath", str(ROOT / "outputs"), "--workpath", str(build),
        "--specpath", str(build), "--icon", str(icon),
        "--add-data", str(icon) + ":.",
        "--collect-all", "yt_dlp_ejs", "--copy-metadata", "yt-dlp-ejs",
        str(ROOT / "windows_app.py"),
    ])


if __name__ == "__main__":
    main()
