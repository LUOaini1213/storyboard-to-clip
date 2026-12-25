import json
import threading

import httpx
import pytest


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    from tools.stack import Stack

    with Stack(tmp_path_factory.mktemp("api")) as s:
        yield s.start()


def test_double_click_orders_once(live):
    before = len(live.bill()["submits"])
    pid = live.make_project(draw=False)
    replies = []
    clicks = [threading.Thread(target=lambda: replies.append(live.post(f"/api/projects/{pid}/draw", key="click-0001"))) for _ in range(4)]
    for c in clicks:
        c.start()
    for c in clicks:
        c.join()
    assert len(replies) == 4 and all(r == replies[0] for r in replies)
    assert live.until_state(pid, "done") == "done"
    assert len(live.bill()["submits"]) - before == 4


def test_a_second_order_with_another_key_is_refused(live):
    pid = live.make_project()
    r = live.http.post(f"/api/projects/{pid}/draw", json={}, headers={"Idempotency-Key": "other-key-1"})
    assert r.status_code == 409


def test_spending_needs_a_key(live):
    pid = live.make_project(draw=False)
    assert live.http.post(f"/api/projects/{pid}/draw", json={}).status_code == 400
    assert live.http.post("/api/projects", json={"idea": "a red kite"}).status_code == 400


def test_one_key_cannot_mean_two_things(live):
    live.post("/api/projects", {"idea": "a red kite"}, key="same-key-1")
    r = live.http.post("/api/projects", json={"idea": "a blue kite"}, headers={"Idempotency-Key": "same-key-1"})
    assert r.status_code == 409


def test_answers_are_only_taken_once(live):
    pid = live.make_project(draw=False)
    assert live.http.post(f"/api/projects/{pid}/answers", json={"answers": ["a", "b"]}).status_code == 409


def test_storyboard_can_be_edited_before_drawing(live):
    pid = live.make_project(draw=False)
    shots = [e for e in live.history(pid) if e["type"] == "storyboard"][-1]["shots"]
    shots[2]["prompt"] = "a green kite in a tree"
    assert live.http.put(f"/api/projects/{pid}/storyboard", json={"shots": shots}).status_code == 200
    live.post(f"/api/projects/{pid}/draw")
    live.until_state(pid, "done")
    asked = [json.loads(b["request"])["prompt"] for b in live.bill()["charges"]]
    assert "a green kite in a tree" in asked
    assert live.http.put(f"/api/projects/{pid}/storyboard", json={"shots": shots}).status_code == 409


def test_words_that_are_not_allowed(live):
    for idea in ("a duck in the style of a famous painter", "a robot with a gun"):
        r = live.http.post("/api/projects", json={"idea": idea}, headers={"Idempotency-Key": "words-" + idea[:5]})
        assert r.status_code == 422 and "leave out" in r.json()["detail"]


def test_the_highest_cap(live):
    r = live.http.post("/api/projects", json={"idea": "a red kite", "cap_cents": 100000}, headers={"Idempotency-Key": "cap-key-1"})
    assert r.status_code == 422


def test_events_carry_on_after_a_lost_connection(live):
    pid = live.make_project()
    live.until_state(pid, "done")
    everything = live.history(pid)

    def read(headers, count):
        got = []
        with live.http.stream("GET", f"/api/projects/{pid}/events", headers=headers) as r:
            for line in r.iter_lines():
                if line.startswith("data: "):
                    got.append(json.loads(line[6:]))
                if len(got) == count:
                    return got

    assert read({}, len(everything)) == everything
    middle = everything[10]["seq"]
    assert read({"Last-Event-ID": str(middle)}, len(everything) - 11) == everything[11:]


def test_files_and_unknown_things(live):
    pid = live.make_project()
    live.until_state(pid, "done")
    clip = [e for e in live.history(pid) if e["type"] == "clip"][-1]["file"]
    assert live.http.get(f"/files/{clip}").headers["content-type"] == "video/mp4"
    assert live.http.get("/files/app.db").status_code == 404
    assert live.http.get("/api/projects/nothing/events").status_code == 404


def test_other_host_names_are_refused(live):
    assert live.http.get("/api/health", headers={"Host": "evil.example"}).status_code == 400


def test_money_is_called_simulated(live):
    assert live.http.get("/api/health").json()["money"] == "simulated"
    assert live.bill()["money"] == "simulated"


def test_no_order_while_the_picture_service_is_off(tmp_path):
    from tools.stack import Stack

    with Stack(tmp_path) as s:
        s.start_server()
        r = s.http.post("/api/projects", json={"idea": "a red kite"}, headers={"Idempotency-Key": "no-service"})
        assert r.status_code == 503 and "not running" in r.json()["detail"]
        assert isinstance(s.http, httpx.Client)
