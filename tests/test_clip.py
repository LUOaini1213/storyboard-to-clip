import json
import shutil
import subprocess

import pytest
from PIL import Image, ImageChops, ImageStat

from app.clip import ClipMaker, camera, caption_picture
from app.projects import MOVES

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def shots(folder):
    out = []
    for i, colour in enumerate(["red", "green", "blue", "orange"]):
        image = Image.radial_gradient("L").resize((320, 192)).convert("RGB")
        ImageChops.multiply(image, Image.new("RGB", image.size, colour)).save(folder / f"{i}.png")
        out.append({"file": f"{i}.png", "caption": f"Part {i + 1}", "move": MOVES[i]})
    return out


def frame(path, second, folder):
    out = folder / f"frame{second}.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(second), "-i", str(path), "-frames:v", "1", str(out)], check=True)
    return Image.open(out).convert("RGB")


@needs_ffmpeg
def test_the_clip_has_four_moving_pictures(tmp_path):
    maker = ClipMaker(width=160)
    seconds = maker.make({"title": "t", "shots": shots(tmp_path)}, tmp_path, "c.mp4")
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                                       str(tmp_path / "c.mp4")], capture_output=True, text=True, check=True).stdout)
    assert abs(float(probe["format"]["duration"]) - seconds) < 0.1 and seconds == 11.6
    assert (probe["streams"][0]["width"], probe["streams"][0]["height"]) == (160, 96)
    middles = [frame(tmp_path / "c.mp4", 1.2 + 2.8 * i, tmp_path) for i in range(4)]
    strongest = [max(range(3), key=lambda band: ImageStat.Stat(m).mean[band]) for m in middles]
    assert strongest == [0, 1, 2, 0], "the pictures are in the wrong order"
    early, late = frame(tmp_path / "c.mp4", 0.2, tmp_path), frame(tmp_path / "c.mp4", 2.6, tmp_path)
    assert ImageStat.Stat(ImageChops.difference(early, late)).mean[0] > 0.5, "the camera does not move"
    assert not list(tmp_path.glob("part_*"))


@needs_ffmpeg
def test_a_broken_picture_leaves_no_clip(tmp_path):
    items = shots(tmp_path)
    (tmp_path / "2.png").write_bytes(b"not a picture")
    with pytest.raises(RuntimeError, match="ffmpeg"):
        ClipMaker(width=160).make({"title": "t", "shots": items}, tmp_path, "c.mp4")
    assert not (tmp_path / "c.mp4").exists()


def test_captions_and_moves():
    image = caption_picture("A long caption that needs more than one line to be read on a phone", 960, 576, "simulated")
    assert image.getpixel((480, 10))[3] == 0 and image.getpixel((5, 570))[3] > 0 and image.getpixel((5, 5))[3] > 0
    assert len({camera(m, 80) for m in MOVES}) == 4
