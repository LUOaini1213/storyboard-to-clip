"""Break the code on purpose, one place at a time, and check that a test turns red each time.

    python tools/mutation_check.py            carries on where it stopped (about eight minutes)
    python tools/mutation_check.py --fresh    start again

Every break is made in a temporary copy. The working files are never touched.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEEP = ROOT / "work" / "mutation_check.json"
M, F, R = "tests/test_money.py::", "tests/test_faults.py::", "tests/test_restart.py::"

BREAKS = [  # what is broken, file, old text, new text, the tests that must notice
    ("the cap ignores money on hold", "app/ledger.py", "if spent + held + cents > cap:", "if spent + cents > cap:", M + "test_holds_count_against_the_cap"),
    ("the cap may be passed by one picture", "app/ledger.py", "if spent + held + cents > cap:", "if spent + held > cap:", M + "test_the_cap_stops_and_asks"),
    ("the cap stops one step too early", "app/ledger.py", "if spent + held + cents > cap:", "if spent + held + cents >= cap:", M + "test_the_cap_may_be_reached_exactly"),
    ("a charge can be written twice", "app/ledger.py", '    if _has(conn, key, "charge"):\n        return False\n', "", M + "test_ledger_rules"),
    ("no hold before a request leaves", "app/engine.py", 'ledger.hold(c, job["project_id"], job["id"], send_key(job), job["price_cents"], now)', "pass", M + "test_money_is_on_hold_before_the_request_leaves"),
    ("a finished picture is not charged", "app/engine.py", 'ledger.charge(c, project, job["id"], key, status.cost_cents, now)', "pass", M + "test_four_pictures_four_charges"),
    ("half of a failed step is saved", "app/db.py", 'self.conn.execute("ROLLBACK")', 'self.conn.execute("COMMIT")', M + "test_a_step_that_fails_saves_nothing"),
    ("a new key after silence", "app/engine.py", '"sending", reason, maybe_sent=1)', '"sending", reason, maybe_sent=1, key_no=job["key_no"] + 1)', F + "test_lost_reply_is_sent_again_with_the_same_key"),
    ("the service forgets request keys", "picture_service/store.py", "        if not self.use_keys:\n", "        if True:\n", F + "test_lost_reply_is_sent_again_with_the_same_key"),
    ("silence is taken for 'never sent'", "app/providers/http_service.py", "raise Unsure(type(e).__name__) from e", "raise NotSent(type(e).__name__) from e", F + "test_gives_up_and_asks_when_it_cannot_know"),
    ("an unexpected error leaves the picture in 'sending'", "app/engine.py", "except Exception as e:  # Unsure,", "except Unsure as e:  # Unsure,", F + "test_an_unexpected_error_while_sending_is_taken_for_silence"),
    ("a reply that cannot be read is taken for a refusal", "app/providers/http_service.py", 'raise Unsure("the reply could not be read")', 'raise Refused("the reply could not be read")', F + "test_a_broken_reply_is_sent_again_with_the_same_key"),
    ("a date in Retry-After is ignored", "app/providers/base.py", "timestamp() - time.time()", "timestamp() * 0", F + "test_a_rate_limit_may_name_a_date"),
    ("Retry-After is ignored", "app/engine.py", "max(e.retry_after_s, self._wait_s(self.busy_in_a_row))", "self._wait_s(self.busy_in_a_row)", F + "test_rate_limit_waits_and_costs_nothing"),
    ("a rate limit holds back one job only", "app/engine.py", "self.no_sends_before = self.clock() + wait", "pass", F + "test_rate_limit_holds_back_the_whole_queue"),
    ("the waits do not grow", "app/engine.py", "s.backoff_first_s * 2 ** max(0, tries - 1)", "s.backoff_first_s", F + "test_waits_grow_and_have_a_limit"),
    ("a failed drawing keeps its hold", "app/engine.py", 'ledger.release(c, project, job["id"], key, now, "the drawing failed")', "pass", F + "test_failed_drawing_gets_a_new_key_and_no_charge"),
    ("sends again to a service without keys", "app/engine.py", '        if self.provider.accepts_keys:\n            self._try_again(c, job, "sending"', '        if True:\n            self._try_again(c, job, "sending"', F + "test_without_keys_it_asks_and_does_not_send_again"),
    ("an unknown picture is not counted as bought", "app/projects.py", '    ledger.charge(conn, j["project_id"], j["id"], send_key(j), j["price_cents"], now, "counted', '    ledger.release(conn, j["project_id"], j["id"], send_key(j), now, "counted', F + "test_without_keys_sending_again_counts_the_unknown_one_as_bought"),
    ("a blank picture passes as good", "app/engine.py", ".stddev) < 2.0", ".stddev) < -1", F + "test_blank_picture_is_not_passed_off_as_good"),
    ("stop forgets a request without an answer", "app/projects.py", '        elif j["maybe_sent"]:\n', "        elif False:\n", F + "test_stop_finds_out_about_a_request_without_an_answer"),
    ("a double click orders twice", "app/projects.py", "    if row:\n        if row[\"body_hash\"]", "    if False:\n        if row[\"body_hash\"]", "tests/test_api.py::test_double_click_orders_once"),
    ("a restart forgets requests on their way", "app/engine.py", "WHERE state='sending'\").fetchall():", "WHERE state='nothing'\").fetchall():", R + "test_kill_the_server_at[before_send-sending-0]"),
    ("a restart sends with a new key", "app/engine.py", "state=state, maybe_sent=1, provider_id=provider_id,", "state=state, maybe_sent=1, key_no=j[\"key_no\"] + 1, provider_id=provider_id,", R + "test_kill_the_server_at[after_send-sending-1]"),
    ("a restart guesses what the service can do", "app/engine.py", 'if not j["keys_ok"]:', "if not self.provider.accepts_keys:", F + "test_without_keys_a_restart_does_not_guess"),
    ("two servers may share one folder", "app/main.py", 'raise SystemExit("another server', 'print("another server', R + "test_two_servers_cannot_share_one_folder"),
    ("the language model stays in memory", "app/writer.py", '"keep_alive": 0,', '"keep_alive": 300,', "tests/test_writer.py::test_it_leaves_memory_after_every_call"),
]


def run_tests(folder, nodes):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *nodes], cwd=folder,
                          capture_output=True, text=True, encoding="utf8", errors="replace", env=env, timeout=280)


def copy_to(folder):
    for name in ("app", "picture_service", "tests", "tools", "data"):
        shutil.copytree(ROOT / name, folder / name, ignore=shutil.ignore_patterns("__pycache__"))


def check(entry):
    title, file, old, new, node = entry
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        copy_to(folder)
        text = (folder / file).read_text(encoding="utf8")
        if text.count(old) != 1:
            raise SystemExit(f"{title}: the text to break was found {text.count(old)} times")
        (folder / file).write_text(text.replace(old, new), encoding="utf8", newline="\n")
        done = run_tests(folder, [node])
    # 1 means "tests ran and failed". Any other number would be a broken check, not a caught break.
    return {"break": title, "file": file, "test": node.split("::")[1], "caught": done.returncode == 1, "exit": done.returncode}


def main():
    if "--fresh" in sys.argv:
        KEEP.unlink(missing_ok=True)
    KEEP.parent.mkdir(parents=True, exist_ok=True)
    done = json.loads(KEEP.read_text()) if KEEP.exists() else {}
    nodes = sorted({b[4] for b in BREAKS})
    if "healthy" not in done:
        done["healthy"] = run_tests(ROOT, nodes).returncode == 0
        if not done["healthy"]:
            raise SystemExit("the tests already fail without a break")
        KEEP.write_text(json.dumps(done))
    todo = [b for b in BREAKS if b[0] not in done]
    with ThreadPoolExecutor(2) as pool:
        for entry, result in zip(todo, pool.map(check, todo)):
            done[entry[0]] = result
            KEEP.write_text(json.dumps(done))
            print("caught " if result["caught"] else "MISSED ", result["break"], flush=True)
    rows = [done[b[0]] for b in BREAKS]
    out = {"what": "The code was broken on purpose in one place at a time. 'caught' means a test turned red.",
           "breaks": len(rows), "caught": sum(r["caught"] for r in rows), "same_tests_pass_without_a_break": done["healthy"], "rows": rows}
    (ROOT / "results" / "mutation_check.json").write_text(json.dumps(out, indent=1), encoding="utf8", newline="\n")
    print(out["caught"], "of", out["breaks"], "caught")
    return out["caught"] != out["breaks"]


if __name__ == "__main__":
    sys.exit(main())
