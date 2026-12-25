import pytest

from app import ledger, projects
from app.providers.base import PictureRequest


def test_four_pictures_four_charges(make_rig):
    rig = make_rig()
    pid = rig.project()
    assert rig.run_to(pid, "done", "needs_person") == "done"
    assert rig.money(pid) == (16, 0)
    assert len(rig.bill()) == 4
    rig.check_books()


def test_money_is_on_hold_before_the_request_leaves(make_rig):
    rig = make_rig()
    pid = rig.project()
    seen, real = [], rig.provider.submit

    def submit(request: PictureRequest, key):
        row = rig.db.one("SELECT * FROM ledger WHERE send_key=? AND kind='hold'", key)
        job = rig.db.one("SELECT state FROM jobs WHERE id=?", key.split("-")[0])
        seen.append((row is not None, job["state"]))
        return real(request, key)

    rig.provider.submit = submit
    rig.run_to(pid, "done")
    assert seen == [(True, "sending")] * 4


def test_the_cap_stops_and_asks(make_rig):
    rig = make_rig()
    pid = rig.project(cap=10)
    assert rig.run_to(pid, "needs_budget", "done") == "needs_budget"
    rig.run_until(lambda: rig.money(pid) == (8, 0))
    for _ in range(30):
        rig.engine.tick()
    assert len(rig.submits()) == 2
    assert [j["state"] for j in rig.jobs()].count("needs_budget") == 2
    assert rig.db.one("SELECT note FROM projects WHERE id=?", pid)["note"] == "16"  # what the whole clip needs

    rig.do(projects.set_cap, pid, 16)
    assert rig.run_to(pid, "done", "needs_budget") == "done"
    assert rig.money(pid) == (16, 0)


def test_the_cap_may_be_reached_exactly(make_rig):
    rig = make_rig()
    pid = rig.project(cap=16)
    assert rig.run_to(pid, "done", "needs_budget") == "done"


def test_holds_count_against_the_cap(make_rig):
    """Four free places in flight, money for two. Counting only charges would let four go."""
    rig = make_rig(max_in_flight=4, seconds=0.4)
    pid = rig.project(cap=11)
    rig.run_until(lambda: rig.state(pid) == "needs_budget")
    assert len(rig.submits()) == 2
    rows = rig.db.all("SELECT * FROM ledger ORDER BY seq")
    assert ledger.highest_commitment(rows) == 8


def test_a_small_raise_asks_again(make_rig):
    rig = make_rig()
    pid = rig.project(cap=4)
    rig.run_to(pid, "needs_budget")
    rig.do(projects.set_cap, pid, 9)
    rig.run_until(lambda: rig.state(pid) == "needs_budget" and rig.money(pid) == (8, 0))
    assert len(rig.bill()) == 2


def test_the_cap_cannot_go_below_what_is_used(make_rig):
    rig = make_rig()
    pid = rig.project()
    rig.run_to(pid, "done")
    with pytest.raises(projects.NotNow):
        rig.do(projects.set_cap, pid, 15)


def test_ledger_rules(make_rig):
    rig = make_rig()
    pid = rig.project(cap=8, draw=False)
    with rig.db.tx() as c:
        assert ledger.hold(c, pid, "j", "k1", 4, 1) and not ledger.hold(c, pid, "j", "k1", 4, 2)
        assert ledger.totals(c, pid) == (0, 4)
        assert ledger.charge(c, pid, "j", "k1", 4, 3) and not ledger.charge(c, pid, "j", "k1", 4, 4)
        assert not ledger.release(c, pid, "j", "k1", 5)
        assert ledger.totals(c, pid) == (4, 0)
        ledger.hold(c, pid, "j", "k2", 4, 6)
        with pytest.raises(ledger.OverCap):
            ledger.hold(c, pid, "j", "k3", 1, 7)
        assert ledger.release(c, pid, "j", "k2", 8)
        assert ledger.totals(c, pid) == (4, 0)
        with pytest.raises(ValueError):
            ledger.hold(c, pid, "j", "k2", 4, 9)


def test_the_real_cost_is_written_down_if_it_differs(make_rig):
    rig = make_rig()
    rig.service.store.price_cents = 5  # the service raised its price after the order
    pid = rig.project(cap=40)
    rig.run_to(pid, "done")
    assert rig.money(pid) == (20, 0)
    rig.check_books()


def test_drawing_again_is_a_new_purchase(make_rig):
    rig = make_rig()
    pid = rig.project(cap=20)
    rig.run_to(pid, "done")
    rig.do(projects.redo, pid, 2, "a red kite, seen from below", 4, rig.settings)
    assert rig.run_to(pid, "done", "needs_budget") == "done"
    assert rig.money(pid) == (20, 0)
    assert [j["revision"] for j in rig.jobs() if j["shot"] == 2] == [1, 2]
    assert len(rig.jobs("clip")) == 2, "a new picture needs a new clip"
    rig.do(projects.redo, pid, 2, None, 4, rig.settings)
    assert rig.run_to(pid, "done", "needs_budget") == "needs_budget"


def test_a_step_that_fails_saves_nothing(make_rig):
    rig = make_rig()
    pid = rig.project(cap=8, draw=False)
    with pytest.raises(RuntimeError):
        with rig.db.tx() as c:
            ledger.hold(c, pid, "j", "k1", 4, 1)
            raise RuntimeError("the power went out")
    assert rig.money(pid) == (0, 0)
