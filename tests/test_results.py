"""The published numbers, the recorded runs and the pass marks must agree with each other."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from app import ledger
from tools import figures

ROOT = Path(__file__).resolve().parents[1]
REPLAY = ROOT / "site" / "replay"


def test_readme_numbers_come_from_the_results():
    assert (ROOT / "README.md").read_text(encoding="utf8") == figures.render(), "run: python tools/figures.py"


def test_the_recorded_page_shows_the_same_numbers():
    assert json.loads((REPLAY / "index.json").read_text(encoding="utf8"))["about"] == figures.about_lines(), "run: python tools/build_site.py"


def test_pass_marks():
    run, kill, trial, breaks = (figures.read(n) for n in ("ideas_run", "kill_trial", "fault_trial", "mutation_check"))
    assert run["most_charges_for_one_picture"] == 1 and run["projects_above_cap"] == 0 and run["ledger_equals_bill"] and run["under_3_hours"]
    assert kill["kills"] >= 20 and kill["paid_more_than_once"] == kill["missing"] == kill["projects_above_cap"] == 0 and kill["ledger_equals_bill"]
    queue = [r for r in trial["rows"] if r["caller"] == "This queue"]
    assert len(queue) == 2 and all(r["paid_more_than_once"] == r["missing"] == r["projects_above_cap"] == 0 for r in queue)
    fixed = [r for r in trial["rows"] if r["caller"] == "Loop with a fixed key"]
    as_good = all(r["paid_more_than_once"] == r["missing"] == r["projects_above_cap"] == 0 for r in fixed)
    assert len(fixed) == 2 and as_good == ("did as well as the queue" in (ROOT / "README.md").read_text(encoding="utf8")), "a simple loop that does as well must be named"
    assert breaks["breaks"] >= 10 and breaks["caught"] == breaks["breaks"]


def runs():
    index = json.loads((REPLAY / "index.json").read_text(encoding="utf8"))
    return [(r, json.loads((REPLAY / r["events"]).read_text(encoding="utf8"))) for r in index["runs"]]


def test_recorded_runs_are_complete():
    review = json.loads((ROOT / "data" / "picture_review.json").read_text(encoding="utf8"))["pictures"]
    assert len(runs()) == 10
    for run, events in runs():
        done = {e["shot"]: e["file"] for e in events if e["type"] == "job" and e["kind"] == "picture" and e["state"] == "done"}
        for shot, file in done.items():
            assert bool(file) == review[f"{run['id']}/{shot}"]["publish"]
            if file:
                assert Image.open(REPLAY / file).size == (640, 384)
        assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)
        money = [e for e in events if e["type"] == "money"]
        assert all(e["spent"] + e["held"] <= e["cap"] for e in money)
        assert money[-1]["held"] == 0


def test_the_audit_adds_up_by_itself():
    rows = [{"kind": k, "send_key": s, "cents": 4} for k, s in (("hold", "a"), ("hold", "b"), ("charge", "a"), ("release", "b"), ("hold", "c"))]
    assert ledger.highest_commitment(rows) == 8


def tracked_text():
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, encoding="utf8").stdout.split("\n")
    for name in names:
        path = ROOT / name
        if name and path.is_file() and path.suffix not in (".jpg", ".png", ".mp4") and name != "web/package-lock.json":
            yield name, path.read_text(encoding="utf8", errors="replace")


def test_no_private_paths_or_addresses():
    if not (ROOT / ".git").exists():
        pytest.skip("not a git folder")
    private = re.compile(r"[A-Z]:[/\\]+Users[/\\]+\w|/home/\w+/|[\w.]+@(gmail|outlook|qq|163|u\.nus)\.\w+", re.I)
    assert not [(n, m.group(0)) for n, t in tracked_text() if (m := private.search(t))]


def test_the_built_page_comes_from_this_source():
    web = ROOT / "web"
    names = sorted(["index.html", "package-lock.json", *[f"src/{f.name}" for f in (web / "src").iterdir() if ".test." not in f.name]])
    digest = hashlib.sha256("".join(n + "\n" + (web / n).read_text(encoding="utf8") for n in names).encode()).hexdigest()
    assert (ROOT / "site" / "assets" / "source.txt").read_text().strip() == digest, "run: npm run build in web/"


def test_the_page_carries_the_licence_texts():
    packages = json.loads((ROOT / "web" / "package-lock.json").read_text(encoding="utf8"))["packages"]
    shipped = {n.removeprefix("node_modules/"): p["version"] for n, p in packages.items() if n and not p.get("dev")}
    texts = (ROOT / "site" / "assets" / "THIRD_PARTY_LICENSES.txt").read_text(encoding="utf8")
    assert shipped and all(f"{name} {version}\n\nMIT License" in texts for name, version in shipped.items()), "run: npm run build in web/"


def test_the_page_is_small():
    assert sum(f.stat().st_size for f in (ROOT / "site").rglob("*") if f.is_file()) < 25e6
