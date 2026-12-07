"""Assemble the BlurX demo video from the frames captured by capture_media.py.

    .venv/bin/python scripts/capture_media.py     # capture frames + photos
    .venv/bin/python scripts/build_media.py        # build mp4 + gif

Outputs (committed to the repository):
    docs/media/blurx-demo.mp4   – full walkthrough (web UI + CLI)
    docs/media/blurx-demo.gif   – lightweight inline preview for the README
    docs/media/blurx-demo-poster.png – poster frame
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "docs" / "media"
FRAMES = Path(os.environ.get("BLURX_FRAMES", "/tmp/opencode/frames"))
WORK = Path("/tmp/opencode/media-build")

SANS = "/usr/share/fonts/TTF/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"
MONO = "/usr/share/fonts/TTF/DejaVuSansMono.ttf"

FPS = 10
WIDTH, HEIGHT = 1280, 800
TERMINAL_HOLD = 4.0


def run(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr[-2000:], file=sys.stderr)
        raise SystemExit(f"ffmpeg failed: {' '.join(command[:3])}")


def title_card(path: Path) -> None:
    """Render the closing card."""
    image = Image.new("RGB", (WIDTH, HEIGHT), (7, 11, 16))
    draw = ImageDraw.Draw(image)
    title = ImageFont.truetype(SANS_BOLD, 54)
    sub = ImageFont.truetype(SANS, 26)
    small = ImageFont.truetype(MONO, 20)
    draw.text((90, 250), "BlurX", font=title, fill=(94, 234, 212))
    draw.text(
        (90, 330),
        "Recover what the pixels actually contain.",
        font=sub,
        fill=(232, 238, 245),
    )
    draw.text(
        (90, 400),
        "OCR  ·  layout geometry  ·  AI guesses kept separate",
        font=small,
        fill=(147, 163, 181),
    )
    draw.text(
        (90, 470),
        "github.com/Venu-exe/blurx",
        font=small,
        fill=(94, 234, 212),
    )
    image.save(path)


def main() -> int:
    if shutil.which("ffmpeg") is None:
        print("ffmpeg is required", file=sys.stderr)
        return 2
    if not FRAMES.is_dir():
        print(f"No frames found in {FRAMES}. Run scripts/capture_media.py first.", file=sys.stderr)
        return 2

    MEDIA.mkdir(parents=True, exist_ok=True)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True, exist_ok=True)

    ui_frames = sorted(FRAMES.glob("ui_*.png"))
    term_frames = sorted(FRAMES.glob("term_*.png"))
    if not ui_frames:
        print("No UI frames were captured.", file=sys.stderr)
        return 2

    # 1. UI segment
    ui_video = WORK / "ui.mp4"
    run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-framerate", str(FPS),
            "-i", str(FRAMES / "ui_%04d.png"),
            "-vf", f"scale={WIDTH}:{HEIGHT}:flags=lanczos,format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", "23",
            str(ui_video),
        ]
    )

    # 2. Terminal segment (each captured screen is held for a few seconds)
    concat_file = WORK / "terminal.txt"
    lines: list[str] = []
    for frame in term_frames:
        lines.append(f"file '{frame}'")
        lines.append(f"duration {TERMINAL_HOLD}")
    if term_frames:
        lines.append(f"file '{term_frames[-1]}'")
    concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    term_video = WORK / "term.mp4"
    if term_frames:
        run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(concat_file),
                "-vf", f"scale={WIDTH}:{HEIGHT}:flags=lanczos,format=yuv420p",
                "-c:v", "libx264", "-preset", "medium", "-crf", "23",
                str(term_video),
            ]
        )

    # 3. Closing card
    card = WORK / "card.png"
    title_card(card)
    card_video = WORK / "card.mp4"
    run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-loop", "1", "-t", "4", "-i", str(card),
            "-vf", f"scale={WIDTH}:{HEIGHT}:flags=lanczos,format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", "23",
            str(card_video),
        ]
    )

    # 4. Concatenate everything
    parts = [ui_video]
    if term_frames:
        parts.append(term_video)
    parts.append(card_video)
    parts_file = WORK / "parts.txt"
    parts_file.write_text(
        "\n".join(f"file '{part}'" for part in parts) + "\n", encoding="utf-8"
    )
    mp4 = MEDIA / "blurx-demo.mp4"
    run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(parts_file),
            "-c", "copy", "-movflags", "+faststart",
            str(mp4),
        ]
    )

    # 5. Poster frame
    poster = MEDIA / "blurx-demo-poster.png"
    Image.open(ui_frames[0]).convert("RGB").save(poster)

    # 6. Inline GIF preview (small enough for the README)
    gif = MEDIA / "blurx-demo.gif"
    run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", str(mp4),
            "-vf",
            "fps=8,scale=900:-1:flags=lanczos,split[a][b];"
            "[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4",
            "-loop", "0",
            str(gif),
        ]
    )

    for path in (mp4, gif, poster):
        print(f"{path.relative_to(ROOT)}  {path.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
