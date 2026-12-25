"""Put the recorded runs, the pictures and the film into site/replay/ for the static page.

    python tools/build_site.py         after tools/run_ideas.py report and a look at every picture
    python tools/build_site.py --text  only writes the measured numbers again, no pictures and no film

data/picture_review.json holds the result of that look. A picture marked "publish": false is left out,
and so is every clip that would show it.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.clip import ClipMaker  # noqa: E402
from tools.figures import about_lines  # noqa: E402

WORK, OUT = ROOT / "work" / "ideas", ROOT / "site" / "replay"
IDEAS = json.loads((ROOT / "data" / "ideas.json").read_text(encoding="utf8"))["ideas"]


def events_of(db, pid):
    rows = db.execute("SELECT seq, at, type, data FROM events WHERE project_id=? ORDER BY seq", (pid,)).fetchall()
    return [{"seq": seq, "at": round(at, 2), "type": kind, **json.loads(data)} for seq, at, kind, data in rows]


def happened(events):
    """One line about the faults that this run really met."""
    jobs = [e for e in events if e["type"] == "job" and e["kind"] == "picture" and e["state"] == "queued" and e["reason"]]
    found = [(sum("busy" in e["reason"] for e in jobs), "rate limit"), (sum("no answer" in e["reason"] for e in jobs), "silent reply"),
             (sum("drawing failed" in e["reason"] for e in jobs), "failed drawing"),
             (sum(e["type"] == "restart" for e in events), "server stop")]
    words = [f"{n} {name}{'' if n == 1 else 's' if not name.endswith('y') else ''}".replace("silent reply", "silent replies" if n > 1 else "silent reply")
             for n, name in found if n]
    return ("Met on the way: " + ", ".join(words) + ".") if words else "No fault struck this one."


def main():
    import sqlite3

    if "--text" in sys.argv:
        index = json.loads((OUT / "index.json").read_text(encoding="utf8"))
        (OUT / "index.json").write_text(json.dumps({**index, "about": about_lines()}, ensure_ascii=False, indent=1), encoding="utf8", newline="\n")
        return
    db = sqlite3.connect(WORK / "app" / "app.db")
    log = json.loads((WORK / "run_log.json").read_text())
    review = json.loads((ROOT / "data" / "picture_review.json").read_text(encoding="utf8"))["pictures"]
    files = WORK / "app" / "files"
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    runs, film_parts = [], []
    for idea in IDEAS:
        name, events = idea["id"], events_of(db, log["projects"][idea["id"]])
        names, published = {"": ""}, True
        for e in events:
            if e["type"] == "job" and e["kind"] == "picture" and e["file"] and e["file"] not in names:
                if review[f"{name}/{e['shot']}"]["publish"]:
                    names[e["file"]] = f"{name}_{e['shot']}.jpg"
                    Image.open(files / e["file"]).convert("RGB").save(OUT / names[e["file"]], quality=82, optimize=True, progressive=True)
                else:
                    names[e["file"]], published = "", False
        clip_events = [e for e in events if e["type"] == "clip"]
        for e in events:
            e.pop("at_iso", None)
            if e["type"] == "job":
                e["file"] = names.get(e["file"], "") if e["kind"] == "picture" else ""
        if clip_events and published:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(files / clip_events[-1]["file"]), "-vf", "scale=720:-2", "-crf", "29", "-preset", "slow",
                            "-threads", "2", "-map_metadata", "-1", "-movflags", "+faststart", str(OUT / f"{name}.mp4")], check=True)
            for e in clip_events:
                e["file"] = f"{name}.mp4"
            board = [e for e in events if e["type"] == "storyboard"][-1]
            last = {e["shot"]: e["file"] for e in events if e["type"] == "job" and e["kind"] == "picture" and e["state"] == "done"}
            film_parts.append([{"file": last[s["n"]], "caption": s["caption"], "move": s["move"], "note": board["title"]} for s in board["shots"]])
        else:
            events = [e for e in events if e["type"] != "clip"]
        (OUT / f"{name}.events.json").write_text(json.dumps(events, ensure_ascii=False, separators=(",", ":")), encoding="utf8", newline="\n")
        state = [e for e in events if e["type"] == "project"][-1]["state"]
        runs.append({"id": name, "idea": idea["idea"], "state": state, "events": f"{name}.events.json", "happened": happened(events)})
    seconds = make_film(film_parts)
    index = {"film": {"file": "film.mp4", "poster": "film.jpg", "seconds": seconds,
                      "text": f"{seconds} seconds, no sound. {len(film_parts)} ideas, 6 seconds each. Pictures by a local image model, joined with ffmpeg."},
             "about": about_lines(), "runs": runs}
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf8", newline="\n")
    print(len(runs), "runs,", seconds, "s film,", round(sum(f.stat().st_size for f in OUT.iterdir()) / 1e6, 1), "MB")


def make_film(parts):
    """The finished ideas one after another: six seconds each, about a minute in all."""
    maker = ClipMaker(width=720, shot_s=1.7, fade_s=0.25, quality=29)
    with tempfile.TemporaryDirectory() as tmp:
        lines = []
        for i, shots in enumerate(parts):
            for s in shots:
                shutil.copy(OUT / s["file"], Path(tmp) / s["file"])
            maker.make({"shots": shots}, tmp, f"part{i}.mp4")
            lines.append(f"file 'part{i}.mp4'")
        (Path(tmp) / "list.txt").write_text("\n".join(lines))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-i", "list.txt", "-c", "copy", "-map_metadata", "-1", "-movflags", "+faststart",
                        str(OUT / "film.mp4")], cwd=tmp, check=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.6", "-i", str(OUT / "film.mp4"), "-frames:v", "1", "-q:v", "4", str(OUT / "film.jpg")], check=True)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(OUT / "film.mp4")], capture_output=True, text=True)
    return round(float(out.stdout))


if __name__ == "__main__":
    main()
