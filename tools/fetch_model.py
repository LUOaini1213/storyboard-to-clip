"""Download the picture model (about 1.0 GB) into models/, with a check of every large file.

    python tools/fetch_model.py

A stopped download carries on from where it was. The 1.2 GB safety checker that comes with
the model is left out: the runtime used here does not load it (see docs/design.md, "Safety").
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

REPO = "OpenVINO/LCM_Dreamshaper_v7-int8-ov"
REVISION = "340a03e5488f36f7f222e6efa29819850ad7e4be"  # licence on the model card: MIT, read 2026-12-25
TARGET = Path(__file__).resolve().parents[1] / "models" / "lcm-dreamshaper-v7-int8-ov"
SKIP = ("safety_checker/", "feature_extractor/", ".gitattributes", "README.md")
AGENT = {"User-Agent": "storyboard-to-clip-model-fetch"}


def listing():
    url = f"https://huggingface.co/api/models/{REPO}/revision/{REVISION}?blobs=true"
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=30) as r:
        return json.load(r)["siblings"]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(name, size):
    out = TARGET / name
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_size == size:
        return out
    part = out.with_name(out.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = dict(AGENT, Range=f"bytes={have}-") if have else AGENT
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        mode = "ab" if have and r.status == 206 else "wb"
        with open(part, mode) as f:
            for block in iter(lambda: r.read(1 << 20), b""):
                f.write(block)
    if part.stat().st_size != size:
        raise SystemExit(f"{name}: download stopped early. Run the command again to carry on.")
    part.replace(out)
    return out


def main():
    for item in listing():
        name = item["rfilename"]
        if name.startswith(SKIP):
            continue
        path = fetch(name, item["size"])
        want = (item.get("lfs") or {}).get("sha256")
        if want and sha256(path) != want:
            path.unlink()
            raise SystemExit(f"{name}: the checksum is wrong. The file was removed; run again.")
        print(f"ok {name} ({item['size'] / 1e6:.1f} MB)", flush=True)
    print(f"model ready in {TARGET.name}")


if __name__ == "__main__":
    sys.exit(main())
