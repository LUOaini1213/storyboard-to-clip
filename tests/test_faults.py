"""Each fault is made by the running picture service: a real HTTP 429, or real silence."""
import time
from email.utils import formatdate

import pytest
from PIL import Image

from app import projects
from app.engine import Engine
from app.providers.http_service import HttpPictureService
from tests.conftest import Service

LOST_REPLY = {"on": "submit", "kind": "lost_reply", "delay_s": 2}
LOST_REQUEST = {"on": "submit", "kind": "lost_request", "delay_s": 2}
BROKEN_REPLY = {"on": "submit", "kind": "broken_reply"}


def faults(rig):
    return [f["kind"] for f in rig.service.store.faults()]


def test_rate_limit_waits_and_costs_nothing(make_rig):
    rig = make_rig(rules=[{"on": "submit", "kind": "rate_limit", "at": [1, 2, 4], "retry_after_s": 0.4}])
    pid = rig.project()
    start = time.time()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert faults(rig) == ["rate_limit"] * 3
    assert time.time() - start > 1.2, "it did not wait as long as the service asked"
    assert [j["tries"] for j in rig.jobs()] == [0, 0, 0, 0], "a busy service is not a failed try"
    assert len(rig.bill()) == 4
    rig.check_books()


def test_rate_limit_holds_back_the_whole_queue(make_rig):
    rig = make_rig(rules=[{"on": "submit", "kind": "rate_limit", "at": [1], "retry_after_s": 0.5}])
    rig.project()
    start = time.time()
    while time.time() - start < 0.4:
        rig.engine.tick()
    assert rig.service.store.count("submit") == 2, "another picture was sent during the wait"  # this call counts itself


def test_lost_reply_is_sent_again_with_the_same_key(make_rig):
    rig = make_rig(rules=[{**LOST_REPLY, "at": [1, 3]}])
    pid = rig.project()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert faults(rig) == ["lost_reply"] * 2
    submits = rig.submits()
    assert len(submits) == 6 and sum(s["was_new"] for s in submits) == 4
    assert len(rig.bill()) == 4 and rig.money(pid) == (16, 0)
    rig.check_books()


def test_lost_request_is_sent_again(make_rig):
    rig = make_rig(rules=[{**LOST_REQUEST, "at": [2]}])
    pid = rig.project()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert faults(rig) == ["lost_request"]
    assert len(rig.bill()) == 4
    rig.check_books()


@pytest.mark.parametrize("at", [[1], [1, 2]])
def test_a_broken_reply_is_sent_again_with_the_same_key(make_rig, at):
    """Two broken replies fill both places in flight. A second project shows that the queue still moves."""
    rig = make_rig(rules=[{**BROKEN_REPLY, "at": at}])
    pids = [rig.project(cap=16), rig.project(cap=16)]
    rig.run_until(lambda: all(rig.state(p) in ("done", "needs_person") for p in pids))
    assert [rig.state(p) for p in pids] == ["done", "done"] and faults(rig) == ["broken_reply"] * len(at)
    assert len(rig.submits()) == 8 + len(at) and len(rig.bill()) == 8
    rig.check_books()


def test_an_unexpected_error_while_sending_is_taken_for_silence(make_rig):
    rig = make_rig()
    pid, real, keys = rig.project(cap=16), rig.provider.submit, []

    def submit(request, key):
        keys.append(key)
        answer = real(request, key)
        if len(keys) < 3:
            raise RuntimeError("an error that nobody planned for")
        return answer

    rig.provider.submit = submit
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert len(keys) == 6 and len(set(keys)) == 4 and len(rig.bill()) == 4
    rig.check_books()


def test_a_rate_limit_may_name_a_date(make_rig):
    rig = make_rig(rules=[{"on": "submit", "kind": "rate_limit", "at": [1], "retry_after": formatdate(time.time() + 3, usegmt=True)}])
    pid, start = rig.project(), time.time()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert time.time() - start > 1.5 and [j["tries"] for j in rig.jobs()] == [0, 0, 0, 0]
    rig.check_books()


def test_money_stays_on_hold_while_nobody_knows(make_rig):
    rig = make_rig(rules=[{**LOST_REPLY, "at": [1]}], backoff_first_s=5, backoff_most_s=5, seconds=5)
    pid = rig.project(cap=4)
    rig.run_until(lambda: rig.jobs()[0]["tries"] == 1)
    assert rig.money(pid) == (0, 4)


def test_failed_drawing_gets_a_new_key_and_no_charge(make_rig):
    rig = make_rig(rules=[{"on": "draw", "kind": "draw_fails", "at": [2, 3]}])
    pid = rig.project(cap=16)
    assert rig.run_to(pid, "done", "needs_person", "needs_budget") == "done"
    assert len(rig.submits()) == 6 and len({s["key"] for s in rig.submits()}) == 6
    assert len(rig.bill()) == 4 and rig.money(pid) == (16, 0)
    rig.check_books()


def test_silence_on_a_question_never_orders_again(make_rig):
    rig = make_rig(rules=[{"on": "status", "kind": "no_answer", "at": [1, 2, 5], "delay_s": 2}])
    pid = rig.project()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert faults(rig) == ["no_answer"] * 3
    assert len(rig.submits()) == 4


def test_the_same_request_twice_on_the_wire(make_rig):
    rig = make_rig(twice_at=[1, 2, 3])
    pid = rig.project()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert len(rig.submits()) == 7 and len(rig.bill()) == 4
    rig.check_books()


def test_all_faults_at_once(make_rig):
    # Many tries: this test asks what happens to the money, not when the queue gives up.
    rig = make_rig(max_tries=20, twice_at=[2, 6], rules=[
        {"on": "submit", "kind": "rate_limit", "rate": 0.25, "seed": 5, "retry_after_s": 0.05}, {**LOST_REPLY, "rate": 0.2, "seed": 6},
        {**BROKEN_REPLY, "rate": 0.15, "seed": 8},
        {"on": "draw", "kind": "draw_fails", "rate": 0.2, "seed": 7}])
    pids = [rig.project(cap=16) for _ in range(4)]
    rig.run_until(lambda: all(rig.state(p) == "done" for p in pids), 60)
    assert len(rig.bill()) == 16 and set(faults(rig)) == {"rate_limit", "lost_reply", "broken_reply", "draw_fails"}
    rig.check_books()


def test_gives_up_and_asks_when_it_cannot_know(make_rig):
    rig = make_rig(rules=[{**LOST_REQUEST, "at": list(range(1, 50))}], max_tries=3)
    pid = rig.project(cap=4)
    rig.run_until(lambda: rig.jobs()[0]["state"] == "needs_person")
    assert rig.jobs()[0]["tries"] == 3
    assert rig.money(pid) == (0, 4), "the money must stay on hold: nobody knows if it was accepted"


def test_gives_up_and_frees_the_money_when_nothing_was_sent(make_rig):
    rig = make_rig(max_tries=3)
    rig.service.stop()
    rig.engine.about = {"price_cents": 4}
    pid = rig.project(cap=16)
    rig.engine._read_about = lambda: {"price_cents": 4}
    assert rig.run_to(pid, "needs_person", "done", seconds=60) == "needs_person"
    assert {j["state"] for j in rig.jobs()} == {"failed"}
    assert rig.money(pid) == (0, 0)


def test_carries_on_when_the_service_comes_back(make_rig, tmp_path):
    rig = make_rig()
    rig.service.stop()
    pid = rig.project()
    for _ in range(3):
        rig.engine.tick()
    assert rig.state(pid) == "drawing"
    rig.service = Service(rig.folder, port=rig.service.port)
    assert rig.run_to(pid, "done", "needs_person", seconds=30) == "done"
    rig.check_books()


def test_refused_text_costs_nothing(make_rig):
    rig = make_rig()
    pid = rig.project(draw=False)
    rig.settings.steps = 99  # the service refuses this
    rig.do(projects.start_drawing, pid, 4, rig.settings)
    assert rig.run_to(pid, "needs_person", "done") == "needs_person"
    assert rig.money(pid) == (0, 0) and len(rig.submits()) == 0
    assert all("refused" in j["reason"] for j in rig.jobs())


def test_blank_picture_is_not_passed_off_as_good(make_rig):
    class Blank:
        name = "blank"
        load = unload = lambda self: None

        def draw(self, prompt, width, height, *a):
            return Image.new("RGB", (width, height), "black" if "scene 2" in prompt else "white") if "scene 2" in prompt \
                else Image.radial_gradient("L").resize((width, height))

    rig = make_rig(backend=Blank())
    pid = rig.project()
    assert rig.run_to(pid, "needs_person", "done") == "needs_person"
    assert [j["state"] for j in rig.jobs()] == ["done", "failed", "done", "done"]
    assert "blank" in rig.jobs()[1]["reason"] and rig.money(pid) == (16, 0), "the service did charge for it"


def test_service_forgot_the_picture(make_rig):
    rig = make_rig(seconds=0.5)
    pid = rig.project()
    rig.run_until(lambda: rig.jobs()[0]["state"] == "drawing")
    rig.service.store.conn.execute("DELETE FROM pictures")
    assert rig.run_to(pid, "done", "needs_person", seconds=20) == "done"
    rig.check_books()


def test_waits_grow_and_have_a_limit(make_rig):
    rig = make_rig(backoff_first_s=2, backoff_most_s=60)
    waits = [[rig.engine._wait_s(n) for _ in range(200)] for n in range(1, 9)]
    for n, w in enumerate(waits):
        top = min(60, 2 * 2**n)
        assert top / 2 <= min(w) and max(w) <= top and max(w) - min(w) > top / 4


# -- a service that ignores request keys ---------------------------------------------------------


@pytest.fixture
def unsure(make_rig):
    rig = make_rig(keys=False, rules=[{**LOST_REPLY, "at": [1]}])
    pid = rig.project(cap=20)
    rig.run_to(pid, "needs_person")
    rig.run_until(lambda: len(rig.bill()) == 4)
    return rig, pid


def test_without_keys_it_asks_and_does_not_send_again(unsure):
    rig, pid = unsure
    assert len(rig.submits()) == 4
    assert rig.jobs()[0]["state"] == "needs_person"
    assert rig.money(pid) == (12, 4)


def test_without_keys_sending_again_counts_the_unknown_one_as_bought(unsure):
    rig, pid = unsure
    rig.do(projects.decide, rig.jobs()[0]["id"], "send_again")
    assert rig.run_to(pid, "done", "needs_budget") == "done"
    assert rig.money(pid) == (20, 0)
    assert sum(b["cents"] for b in rig.bill()) == 20, "the first one was really drawn and charged"


def test_without_keys_giving_up_counts_it_as_bought(unsure):
    rig, pid = unsure
    rig.do(projects.decide, rig.jobs()[0]["id"], "give_up")
    assert rig.state(pid) == "needs_person" and rig.money(pid) == (16, 0)


def test_without_keys_a_restart_does_not_guess(make_rig):
    """The server comes back while the picture service is off, so it cannot ask what the service can do."""
    rig = make_rig(keys=False, seconds=0.5, max_in_flight=1)
    pid = rig.project()
    rig.provider.submit = lambda request, key: (_ for _ in ()).throw(KeyboardInterrupt)  # the server dies while sending
    with pytest.raises(KeyboardInterrupt):
        rig.engine.tick()
    rig.service.stop()
    fresh = HttpPictureService(rig.settings.picture_url, 0.3)
    engine = Engine(rig.db, fresh, rig.settings, rig.writer, None)
    engine.recover()
    assert rig.jobs()[0]["state"] == "needs_person" and rig.money(pid) == (0, 4)


# -- stop -------------------------------------------------------------------------------------------


def test_stop_follows_what_was_sent_and_drops_the_rest(make_rig):
    rig = make_rig(seconds=0.4)
    pid = rig.project()
    rig.run_until(lambda: [j["state"] for j in rig.jobs()].count("drawing") == 2)
    rig.do(projects.stop, pid)
    assert rig.state(pid) == "stopping"
    assert rig.run_to(pid, "stopped") == "stopped"
    assert sorted(j["state"] for j in rig.jobs()) == ["done", "done", "stopped", "stopped"]
    assert rig.money(pid) == (8, 0)
    rig.check_books()


@pytest.mark.parametrize("fault, charged", [(LOST_REPLY, 4), (LOST_REQUEST, 0)])
def test_stop_finds_out_about_a_request_without_an_answer(make_rig, fault, charged):
    rig = make_rig(rules=[{**fault, "at": [1]}], backoff_first_s=5, backoff_most_s=5, max_in_flight=1)
    pid = rig.project()
    rig.run_until(lambda: rig.jobs()[0]["tries"] == 1)
    rig.engine.no_sends_before = float("inf")
    rig.do(projects.stop, pid)
    assert rig.jobs()[0]["state"] == "checking"
    assert rig.run_to(pid, "stopped") == "stopped"
    assert rig.money(pid) == (charged, 0)
    rig.check_books()


def test_stop_while_a_request_is_on_its_way(make_rig):
    rig = make_rig(rules=[{"on": "submit", "kind": "rate_limit", "at": [1], "retry_after_s": 0.01}])
    pid = rig.project()
    real = rig.provider.submit

    def submit(request, key):
        rig.do(projects.stop, pid)
        return real(request, key)

    rig.provider.submit = submit
    rig.engine.tick()
    assert rig.run_to(pid, "stopped", seconds=3) == "stopped"
    assert rig.money(pid) == (0, 0) and rig.bill() == []
