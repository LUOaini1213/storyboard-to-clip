"""The server process is really killed here, at a chosen point, and then started again.

The picture service keeps running in its own process, as a cloud service would.
"""
import subprocess
import sys
import time

import pytest

from app import ledger
from tools.stack import ROOT


def audit(s, pid, pictures=4):
    """One charge per picture on the service's bill, and our ledger says the same."""
    bill = s.bill()["charges"]
    ours = {r["send_key"]: r["cents"] for r in s.rows("SELECT * FROM ledger WHERE kind='charge'")}
    assert ours == {b["key"]: b["cents"] for b in bill}
    assert len(bill) == pictures
    rows = s.rows("SELECT * FROM ledger WHERE project_id=? ORDER BY seq", pid)
    assert ledger.highest_commitment(rows) <= s.rows("SELECT cap_cents FROM projects WHERE id=?", pid)[0]["cap_cents"]


@pytest.mark.parametrize("point, state, on_bill", [
    ("before_send", "sending", 0),
    ("after_send", "sending", 1),
    ("provider_finished", "drawing", 1),
    ("file_written", "saving", 1),
])
def test_kill_the_server_at(stack, point, state, on_bill):
    s = stack()
    s.start(PAUSE_AT=point, MAX_IN_FLIGHT=1)
    pid = s.make_project(cap=16)
    s.until((s.folder / "app" / f"paused_at_{point}").exists, what=point)
    s.until(lambda: len(s.bill()["charges"]) == on_bill, what="the service to finish the picture")
    old_process = s.server.pid
    s.kill_server()

    # What the dead server left behind: the money is on hold or charged, never forgotten.
    assert s.rows("SELECT state FROM jobs WHERE kind='picture' AND shot=1")[0]["state"] == state
    kinds = [r["kind"] for r in s.rows("SELECT kind FROM ledger ORDER BY seq")]
    assert kinds == (["hold", "charge"] if point == "file_written" else ["hold"])

    s.start_server()
    assert s.http.get("/api/health").json()["server_pid"] != old_process
    assert s.until_state(pid, "done", "needs_person", "needs_budget", seconds=40) == "done"
    assert any(e["type"] == "restart" for e in s.history(pid))
    audit(s, pid)


def test_queued_pictures_and_the_storyboard_survive(stack):
    s = stack(stand_in_s=0.5)
    s.start(MAX_IN_FLIGHT=1)
    first, second = s.make_project(), s.make_project("a paper boat on a stream", draw=False)
    s.kill_server()
    assert {r["state"] for r in s.rows("SELECT state FROM jobs WHERE project_id=? AND kind='picture'", first)} & {"queued"}
    time.sleep(1.2)
    s.start_server()
    assert s.state(second) == "storyboard"
    s.post(f"/api/projects/{second}/draw")
    for pid in (first, second):
        assert s.until_state(pid, "done", "needs_person", seconds=40) == "done"
    audit(s, first, 8)


def test_kill_again_and_again(stack):
    s = stack(stand_in_s=0.15, plan={"rules": [{"on": "submit", "kind": "lost_reply", "at": [2, 5], "delay_s": 0.9}]})
    s.start()
    pid = s.make_project(cap=16)
    for wait in (0.05, 0.3, 0.15):
        time.sleep(wait)
        s.kill_server()
        s.start_server()
    assert s.until_state(pid, "done", "needs_person", "needs_budget", seconds=40) == "done"
    audit(s, pid)


def test_the_picture_service_is_killed_too(stack):
    s = stack(stand_in_s=0.5)
    s.start()
    pid = s.make_project(cap=16)
    s.until(lambda: any(r["state"] == "drawing" for r in s.rows("SELECT state FROM jobs WHERE kind='picture'")))
    s.service.kill()
    s.service.wait(10)
    time.sleep(0.3)
    s.start_service()
    assert s.until_state(pid, "done", "needs_person", "needs_budget", seconds=40) == "done"
    audit(s, pid)


def test_two_servers_cannot_share_one_folder(stack):
    s = stack()
    s.start()
    second = s._run("app.main", "--port", "1")
    assert second.wait(30) != 0
    assert "already using" in (s.folder / "app.log").read_text(encoding="utf8")


def test_without_keys_a_kill_in_the_middle_asks_a_person(stack):
    s = stack(keys=False)
    s.start(PAUSE_AT="after_send", MAX_IN_FLIGHT=1)
    pid = s.make_project(cap=20)
    s.until((s.folder / "app" / "paused_at_after_send").exists)
    s.kill_server()
    s.start_server()
    assert s.until_state(pid, "needs_person", "done", seconds=40) == "needs_person"
    submits = s.bill()["submits"]
    assert len(submits) == 4, "the unknown picture must not be ordered a second time"
