"""Build the single-file Windows release in outputs."""

import argparse
import os
import shutil
import subprocess
from pathlib import Path

import PyInstaller.__main__
import webview
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent


def draw_icon(path):
    image = Image.new("RGBA", (512, 512))
    draw = ImageDraw.Draw(image)
    mask = Image.new("L", image.size)
    ImageDraw.Draw(mask).rounded_rectangle((14, 14, 498, 498), radius=118, fill=255)
    for y in range(512):
        factor = y / 511
        color = tuple(round(a + (b - a) * factor) for a, b in zip((35, 162, 114), (14, 77, 61)))
        draw.line((0, y, 511, y), fill=color)
    image.putalpha(mask)
    color = "#d8fff0"
    for x, y, dx, dy in [(122, 136, 1, 1), (390, 136, -1, 1), (122, 376, 1, -1), (390, 376, -1, -1)]:
        draw.line([(x, y + 64 * dy), (x, y), (x + 64 * dx, y)], fill=color, width=22, joint="curve")
    draw.polygon([(218, 188), (218, 324), (333, 256)], fill="#ffffff")
    image.resize((256, 256), Image.Resampling.LANCZOS).save(
        path, sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (96, 96), (128, 128), (256, 256)],
    )


def prepare_player(build):
    runtime = build / "player_runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    lib = Path(webview.__file__).parent / "lib"
    core = runtime / "Microsoft.Web.WebView2.Core.dll"
    forms = runtime / "Microsoft.Web.WebView2.WinForms.dll"
    for dll in (core, forms):
        shutil.copy2(lib / dll.name, dll)
    loader = lib / "runtimes" / "win-x64" / "native" / "WebView2Loader.dll"
    shutil.copy2(loader, runtime / loader.name)
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    subprocess.run([
        str(csc), "/nologo", "/target:library", "/platform:x64",
        "/out:" + str(runtime / "EmbeddedPlayer.dll"),
        "/reference:" + str(core), "/reference:" + str(forms),
        str(ROOT / "EmbeddedPlayer.cs"),
    ], check=True)
    return runtime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-player", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs")
    options = parser.parse_args()
    build = ROOT / "work" / "native-build"
    build.mkdir(parents=True, exist_ok=True)
    icon = build / "ClipMaker.ico"
    draw_icon(icon)
    runtime = prepare_player(build)
    if options.prepare_player:
        return
    PyInstaller.__main__.run([
        "--noconfirm", "--onefile", "--windowed", "--name", "YouTube Clip Maker",
        "--distpath", str(options.output_dir.resolve()), "--workpath", str(build),
        "--specpath", str(build), "--icon", str(icon),
        "--manifest", str(ROOT / "clip-maker.manifest"),
        "--add-data", str(icon) + ":.",
        "--add-data", str(ROOT / "youtube-player") + ":youtube-player",
        "--add-data", str(runtime) + ":player_runtime",
        "--collect-all", "yt_dlp_ejs", "--copy-metadata", "yt-dlp-ejs",
        str(ROOT / "windows_app.py"),
    ])


if __name__ == "__main__":
    main()
