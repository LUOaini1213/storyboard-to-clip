"""The cloud adapter against a pretend cloud service. No real one was ever called."""
import base64
import io

import httpx
import pytest
from PIL import Image

from app.providers.base import Busy, NotSent, PictureRequest, Refused, Unsure
from app.providers.cloud import CloudPictures

REQUEST = PictureRequest("a red kite", 640, 384, 4, 7)


def png():
    out = io.BytesIO()
    Image.radial_gradient("L").resize((640, 384)).save(out, "PNG")
    return out.getvalue()


def cloud(tmp_path, answer):
    c = CloudPictures("https://pictures.invalid/v1/images", "pretend-model", "test-key", 7, tmp_path / "spool")
    c.client = httpx.Client(transport=httpx.MockTransport(answer), headers=c.client.headers)
    return c


def test_submit_query_fetch(tmp_path):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png()).decode()}]})

    c = cloud(tmp_path, answer)
    job = c.submit(REQUEST, "k1")
    assert c.query(job).state == "finished" and c.query(job).cost_cents == 7
    assert Image.open(io.BytesIO(c.fetch(job))).size == (640, 384)
    assert seen[0].headers["Authorization"] == "Bearer test-key" and c.lookup("k1") == "k1" and c.lookup("k2") is None


@pytest.mark.parametrize("reply, error", [
    (httpx.Response(429, headers={"Retry-After": "3"}), Busy), (httpx.Response(400), Refused), (httpx.Response(502), Unsure),
    (httpx.Response(200, json={"data": []}), Unsure), (httpx.ReadTimeout("slow"), Unsure), (httpx.ConnectError("off"), NotSent)])
def test_errors_are_sorted_by_who_may_have_charged(tmp_path, reply, error):
    def answer(request):
        if isinstance(reply, Exception):
            raise reply
        return reply

    with pytest.raises(error):
        cloud(tmp_path, answer).submit(REQUEST, "k1")


def test_the_engine_runs_on_it_and_asks_after_silence(make_rig, tmp_path):
    rig = make_rig()
    calls = []

    def answer(request):
        calls.append(1)
        if len(calls) == 2:
            raise httpx.ReadTimeout("no answer")
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png()).decode()}]})

    rig.engine.provider = cloud(tmp_path, answer)
    rig.engine.recover()
    pid = rig.project(cap=40)
    assert rig.run_to(pid, "needs_person", "done") == "needs_person"
    assert len(calls) == 4 and rig.money(pid) == (21, 4)


def test_a_key_is_needed(tmp_path):
    with pytest.raises(ValueError):
        CloudPictures("https://pictures.invalid", "m", "", 7, tmp_path)
