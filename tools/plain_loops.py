"""The simple way to do it: one loop that orders picture after picture. Used as the comparison.

    python tools/plain_loops.py ORDERS.json URL FOLDER [--random-key | --fixed-key]

It waits when the service is busy, tries again after a time limit, keeps its own count of the money,
and after a restart it skips every picture whose file is already there.

    --random-key   sends a random request key per picture. It lives in memory, so a restart makes a new one.
    --fixed-key    builds the key from the project, the picture and the number of failed drawings. Nothing
                   has to be saved: after a restart the loop comes to the same keys again.
"""
import json
import random
import sys
import time
import uuid
from pathlib import Path

import httpx

PRICE = 4
ANSWER_LIMIT_S = 1.0  # the queue gets the same limit, see fault_trial.py


def main():
    orders, url, folder = json.loads(Path(sys.argv[1]).read_text()), sys.argv[2], Path(sys.argv[3])
    rng = random.Random(3)
    http = httpx.Client(base_url=url, trust_env=False, timeout=httpx.Timeout(ANSWER_LIMIT_S, connect=2))

    def key_header(project, n, failed):
        if "--random-key" in sys.argv:
            return {"X-Request-Key": uuid.uuid4().hex}
        return {"X-Request-Key": f"{project}-{n}-{failed}"} if "--fixed-key" in sys.argv else {}

    for project in orders:
        spent = 0
        for n, prompt in enumerate(project["prompts"]):
            out = folder / f"{project['id']}_{n}.png"
            if out.exists():
                spent += PRICE
                continue
            if spent + PRICE > project["cap"]:
                break
            failed = tries = 0
            headers = key_header(project["id"], n, failed)
            body = {"prompt": prompt, "width": 640, "height": 384, "steps": 4, "seed": 1}
            while tries < 6:
                try:
                    reply = http.post("/v1/pictures", json=body, headers=headers)
                    if reply.status_code == 429:
                        time.sleep(float(reply.headers["Retry-After"]))
                        continue
                    reply.raise_for_status()
                    status = {"state": "waiting", "id": reply.json()["id"]}
                    while status["state"] in ("waiting", "drawing"):
                        time.sleep(0.05)
                        status = http.get(f"/v1/pictures/{status['id']}").json()
                    if status["state"] == "failed":
                        failed, tries = failed + 1, tries + 1
                        headers = key_header(project["id"], n, failed)
                        continue
                    part = out.with_suffix(".part")
                    part.write_bytes(http.get(f"/v1/pictures/{status['id']}/file").content)
                    part.replace(out)
                    spent += PRICE
                    break
                except httpx.HTTPError:
                    tries += 1
                    time.sleep(min(1, 0.1 * 2**tries) * rng.uniform(0.5, 1))
    (folder / "finished").write_text("yes")


if __name__ == "__main__":
    main()
