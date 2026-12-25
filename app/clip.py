"""Joins four still pictures into one clip with ffmpeg: slow camera moves, cross-fades, captions."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FPS = 25


def camera(move, frames):
    """The ffmpeg zoompan settings for one camera move. t runs from 0 to 1."""
    t = f"(on/{frames - 1})"
    middle = "x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'"
    return {
        "zoom in": f"z='1+0.14*{t}':{middle}",
        "zoom out": f"z='1.14-0.14*{t}':{middle}",
        "pan left": f"z=1.14:x='(iw-iw/zoom)*(1-{t})':y='(ih-ih/zoom)/2'",
        "pan right": f"z=1.14:x='(iw-iw/zoom)*{t}':y='(ih-ih/zoom)/2'",
    }[move]


def caption_picture(text, width, height, note=""):
    """A see-through picture with the caption at the bottom."""
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    size = round(height / 17)
    font, small = ImageFont.load_default(size), ImageFont.load_default(round(size * 0.6))
    lines = textwrap.wrap(text, 44)[:2]
    band = round(size * (1.35 * len(lines) + 0.9))
    pen.rectangle([0, height - band, width, height], fill=(16, 20, 24, 176))
    for i, line in enumerate(lines):
        pen.text((width / 2, height - band + size * (1.1 + 1.35 * i)), line, font=font, fill=(255, 255, 255, 255), anchor="mm")
    if note:
        w = pen.textlength(note, font=small)
        pen.rectangle([0, 0, w + size, size * 1.1], fill=(16, 20, 24, 176))
        pen.text((size / 2, size * 0.55), note, font=small, fill=(255, 255, 255, 255), anchor="lm")
    return image


class ClipMaker:
    def __init__(self, width=960, shot_s=3.2, fade_s=0.4, quality=25):
        self.width, self.shot_s, self.fade_s, self.quality = width, shot_s, fade_s, quality

    def command(self, shots, overlays, out, height):
        frames = round(self.shot_s * FPS)
        inputs, graph = [], []
        for i, shot in enumerate(shots):
            inputs += ["-i", str(shot["path"]), "-i", str(overlays[i])]
            # Enlarging first keeps the slow move from shaking by whole pixels.
            graph.append(f"[{2 * i}:v]scale={self.width * 3}:-2:flags=lanczos,zoompan={camera(shot['move'], frames)}"
                         f":d={frames}:s={self.width}x{height}:fps={FPS}[p{i}];"
                         f"[p{i}][{2 * i + 1}:v]overlay,setsar=1,format=yuv420p[s{i}]")
        last = "s0"
        for i in range(1, len(shots)):
            at = i * (self.shot_s - self.fade_s)
            graph.append(f"[{last}][s{i}]xfade=transition=fade:duration={self.fade_s}:offset={at:.3f}[x{i}]")
            last = f"x{i}"
        return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs, "-filter_complex", ";".join(graph),
                "-map", f"[{last}]", "-c:v", "libx264", "-preset", "medium", "-crf", str(self.quality), "-threads", "2",
                "-map_metadata", "-1", "-movflags", "+faststart", str(out)]

    def seconds(self, count):
        return round(count * self.shot_s - (count - 1) * self.fade_s, 2)

    def make(self, request, folder, name):
        """Write the clip next to the pictures and return its length. Safe to run again after a stop."""
        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg is not installed on this computer")
        shots = [dict(s, path=Path(folder) / s["file"]) for s in request["shots"]]
        with Image.open(shots[0]["path"]) as first:
            height = round(self.width * first.height / first.width / 2) * 2
        with tempfile.TemporaryDirectory() as tmp:
            overlays = []
            for i, shot in enumerate(shots):
                overlays.append(Path(tmp) / f"{i}.png")
                caption_picture(shot["caption"], self.width, height, shot.get("note", "")).save(overlays[-1])
            part = Path(folder) / f"part_{name}"
            low = {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS} if os.name == "nt" else {}
            done = subprocess.run(self.command(shots, overlays, part, height), capture_output=True, text=True, timeout=300, **low)
            if done.returncode:
                raise RuntimeError(f"ffmpeg: {done.stderr.strip()[-160:]}")
            os.replace(part, Path(folder) / name)
        return self.seconds(len(shots))
