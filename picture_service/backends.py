"""Two ways to draw a picture: the local image model, and a stand-in that draws a plain card.

The stand-in takes a fraction of a second. Tests and the fault trials use it, because they check
the job engine and not the pictures. Its output says STAND-IN across the picture, so that it can
never be taken for the model's work.
"""
from __future__ import annotations

import colorsys
import hashlib
import textwrap
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "lcm-dreamshaper-v7-int8-ov"


class StandInBackend:
    name = "stand-in"

    def __init__(self, seconds: float = 0.15):
        self.seconds = seconds

    def load(self):
        pass

    def unload(self):
        pass

    def draw(self, prompt, width, height, steps, seed, progress):
        for i in range(steps):
            time.sleep(self.seconds / steps)
            progress((i + 1) / steps)
        hue = int(hashlib.sha256(f"{prompt}|{seed}".encode()).hexdigest()[:4], 16) / 65535
        top, low = (tuple(int(255 * c) for c in colorsys.hsv_to_rgb(hue, 0.35, v)) for v in (0.95, 0.6))
        image = Image.linear_gradient("L").resize((width, height))
        image = Image.composite(Image.new("RGB", image.size, low), Image.new("RGB", image.size, top), image)
        pen = ImageDraw.Draw(image)
        pen.text((16, 14), "STAND-IN", font=ImageFont.load_default(max(14, width // 16)), fill="black")
        body = "\n".join(textwrap.wrap(prompt, 38)[:7])
        pen.text((16, height // 3), body, font=ImageFont.load_default(max(11, width // 32)), fill="black")
        return image


def pick_device(wanted: str) -> str:
    """Turn "built-in-graphics" into the right OpenVINO name.

    A computer with two graphics chips lists both as GPU.0 and GPU.1, so the plain name "GPU"
    is not enough to stay off the second one.
    """
    if wanted != "built-in-graphics":
        return wanted
    import openvino

    core = openvino.Core()
    for name in core.available_devices:
        if name.startswith("GPU") and "INTEGRATED" in str(core.get_property(name, "DEVICE_TYPE")).upper():
            return name
    return "CPU"


class OpenVINOBackend:
    """LCM Dreamshaper v7 with 8-bit weights, run by OpenVINO on the processor or built-in graphics.

    The model is fixed to one picture size before it is compiled. That takes less memory and time
    than a model that accepts any size. A new size means a new compile.
    """

    name = "local-image-model"
    guidance = 8.0

    def __init__(self, device: str = "built-in-graphics", model_dir: Path = MODEL_DIR):
        self.device = pick_device(device)
        self.model_dir = Path(model_dir)
        self._pipe = self._size = None

    def load(self, width=512, height=512):
        if self._pipe is not None and self._size == (width, height):
            return
        if not (self.model_dir / "unet" / "openvino_model.bin").exists():
            raise RuntimeError("the picture model is not on this computer: run tools/fetch_model.py")
        import openvino_genai

        self.unload()
        pipe = openvino_genai.Text2ImagePipeline(str(self.model_dir))
        pipe.reshape(1, height, width, self.guidance)
        cache = {"CACHE_DIR": str(self.model_dir.parent / "cache")} if self.device.startswith("GPU") else {}
        pipe.compile("CPU", self.device, self.device, **cache)  # text encoder, drawing, final picture
        self._pipe, self._size = pipe, (width, height)

    def unload(self):
        import gc

        self._pipe = self._size = None
        gc.collect()

    def draw(self, prompt, width, height, steps, seed, progress):
        self.load(width, height)

        def on_step(step, total, latent):
            progress((step + 1) / max(total, 1))
            return False

        result = self._pipe.generate(prompt, width=width, height=height, num_inference_steps=steps,
                                     guidance_scale=self.guidance, rng_seed=seed, callback=on_step)
        return Image.fromarray(result.data[0])


def make(name: str, device: str = "built-in-graphics", stand_in_seconds: float = 0.15):
    if name == "stand-in":
        return StandInBackend(stand_in_seconds)
    if name == "local-image-model":
        return OpenVINOBackend(device)
    raise ValueError(f"unknown backend {name!r}")
