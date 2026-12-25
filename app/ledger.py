"""The simulated money. No real payment exists anywhere in this project.

Money moves in two steps. A *hold* is written before a picture is asked for, and it counts
against the spending cap from that moment. When the picture service says the picture is finished,
the hold becomes a *charge*. When we know for certain that nothing was bought, it is *released*.

So at any moment, including straight after a crash:  real cost <= charges + holds <= cap.
"""
from __future__ import annotations


class OverCap(Exception):
    def __init__(self, spent, held, cap, wanted):
        super().__init__(f"{wanted} more would pass the cap of {cap}")
        self.spent, self.held, self.cap, self.wanted = spent, held, cap, wanted


def totals(conn, project_id):
    """(charged, on hold) in simulated cents."""
    spent = conn.execute("SELECT COALESCE(SUM(cents),0) FROM ledger WHERE project_id=? AND kind='charge'",
                         (project_id,)).fetchone()[0]
    held = conn.execute(
        """SELECT COALESCE(SUM(h.cents),0) FROM ledger h WHERE h.project_id=? AND h.kind='hold'
           AND NOT EXISTS(SELECT 1 FROM ledger d WHERE d.send_key=h.send_key AND d.kind IN ('charge','release'))""",
        (project_id,)).fetchone()[0]
    return spent, held


def _has(conn, key, *kinds):
    marks = ",".join("?" * len(kinds))
    return conn.execute(f"SELECT 1 FROM ledger WHERE send_key=? AND kind IN ({marks})", (key, *kinds)).fetchone()


def has_hold(conn, key):
    return bool(_has(conn, key, "hold") and not _has(conn, key, "charge", "release"))


def hold(conn, project_id, job_id, key, cents, now):
    """Set money aside for one send key, or raise OverCap. Asking twice for one key holds once."""
    if _has(conn, key, "charge", "release"):
        raise ValueError(f"send key {key} is already settled")
    if _has(conn, key, "hold"):
        return False
    cap = conn.execute("SELECT cap_cents FROM projects WHERE id=?", (project_id,)).fetchone()[0]
    spent, held = totals(conn, project_id)
    if spent + held + cents > cap:
        raise OverCap(spent, held, cap, cents)
    conn.execute("INSERT INTO ledger(project_id, job_id, send_key, kind, cents, at) VALUES(?,?,?,'hold',?,?)",
                 (project_id, job_id, key, cents, now))
    return True


def charge(conn, project_id, job_id, key, cents, now, note=None):
    """Turn a hold into a charge. A second call for the same key changes nothing."""
    if _has(conn, key, "charge"):
        return False
    conn.execute("INSERT INTO ledger(project_id, job_id, send_key, kind, cents, at, note) VALUES(?,?,?,'charge',?,?,?)",
                 (project_id, job_id, key, cents, now, note))
    return True


def release(conn, project_id, job_id, key, now, note=None):
    """Give a hold back. Only for a send that is known to have cost nothing."""
    if not has_hold(conn, key):
        return False
    conn.execute("INSERT INTO ledger(project_id, job_id, send_key, kind, cents, at, note) VALUES(?,?,?,'release',0,?,?)",
                 (project_id, job_id, key, now, note))
    return True


def highest_commitment(rows, cap_changes=()):
    """Replay ledger rows in order and return the highest charges + holds ever reached.

    Used by the audit, which must not trust the same query as the check above.
    """
    open_holds, spent, top = {}, 0, 0
    for r in rows:
        if r["kind"] == "hold":
            open_holds[r["send_key"]] = r["cents"]
        else:
            open_holds.pop(r["send_key"], None)
            if r["kind"] == "charge":
                spent += r["cents"]
        top = max(top, spent + sum(open_holds.values()))
    return top
