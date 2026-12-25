import json

import httpx
import pytest

from app.config import Settings
from app.writer import BadText, ModelWriter, TemplateWriter, build_board, check_text, make_writer

GOOD = {"title": "The Small Boat", "subject": "a white paper boat", "look": "soft watercolour, spring light", "shots": [
    {"scene": f"scene number {i} on a stream", "caption": f"Part {i}", "move": "zoom in"} for i in range(4)]}


def model(tmp_path, answers):
    """A ModelWriter that talks to a pretend Ollama."""
    writer = ModelWriter(Settings(work_dir=tmp_path))
    writer.seen, writer.still_loaded = [], 3

    def reply(request):
        if request.url.path == "/api/ps":
            writer.still_loaded = max(0, writer.still_loaded - 1)
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}] if writer.still_loaded else []})
        body = json.loads(request.content)
        writer.seen.append(body)
        a = answers[min(len(writer.seen), len(answers)) - 1]
        if isinstance(a, int):
            return httpx.Response(a)
        return httpx.Response(200, json={"message": {"content": a if isinstance(a, str) else json.dumps(a)}})

    writer.client = httpx.Client(transport=httpx.MockTransport(reply), base_url="http://ollama")
    return writer


def test_a_good_answer_is_used(tmp_path):
    w = model(tmp_path, [GOOD])
    board, source = w.storyboard("a paper boat", [{"question": "When?", "answer": "In spring"}])
    assert source == "local language model" and len(board["shots"]) == 4
    assert board["shots"][0]["prompt"] == "a white paper boat, scene number 0 on a stream, soft watercolour, spring light"
    assert "In spring" in w.seen[0]["messages"][1]["content"]


def test_it_leaves_memory_after_every_call(tmp_path):
    w = model(tmp_path, [{"questions": ["Who is it for"]}])
    assert w.questions("a boat") == (["Who is it for?"], "local language model")
    assert all(body["keep_alive"] == 0 for body in w.seen)
    assert w.still_loaded == 0, "it did not wait until the model was gone"


def test_bad_answers_are_asked_again_then_replaced(tmp_path):
    same = dict(GOOD, shots=[GOOD["shots"][0]] * 4)
    w = model(tmp_path, ["not json", same, GOOD])
    assert w.storyboard("a paper boat", [])[1] == "local language model"
    assert len(w.seen) == 3 and "same description" in w.seen[2]["messages"][1]["content"]
    w = model(tmp_path, ["not json"])
    assert w.storyboard("a paper boat", [])[1] == "template" and len(w.seen) == 3
    w = model(tmp_path, [500])
    assert w.questions("a paper boat")[1] == "template" and len(w.seen) == 1


def test_the_board_is_checked():
    with pytest.raises(BadText):
        build_board(dict(GOOD, shots=GOOD["shots"][:3]))
    with pytest.raises(BadText):
        build_board(dict(GOOD, look="in the style of a master"))
    long = build_board(dict(GOOD, subject="word " * 90))
    assert all(len(s["prompt"].split()) <= 46 for s in long["shots"]), "the picture model reads only about 77 word pieces"


def test_template_writer_and_word_list(tmp_path):
    board, source = TemplateWriter().storyboard("a fox in the snow", [{"question": "?", "answer": "calm evening"}])
    assert source == "template" and len({s["prompt"] for s in board["shots"]}) == 4
    check_text("a gunmetal bridge at dawn")
    with pytest.raises(BadText):
        check_text("a man with a Gun")
    assert isinstance(make_writer(Settings(work_dir=tmp_path, writer="auto", ollama_url="http://127.0.0.1:9")), TemplateWriter)
