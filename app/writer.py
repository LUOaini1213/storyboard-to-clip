"""Turns one idea into one or two questions, and then into a storyboard of four pictures.

Two writers do the same job. ModelWriter asks a small language model on this computer through
Ollama. TemplateWriter fills in fixed sentences; it is the plain fallback, and the page always
says which one was used.
"""
from __future__ import annotations

import json
import re
import time

import httpx

from .projects import MOVES, SHOTS

QUESTIONS = ["Who is this clip for?", "What time of day is it, and what is the mood?"]

RULES = (
    "You plan very short clips made of four still pictures. A small image model draws the pictures from plain English. "
    "It cannot write words and it does not know names. Keep every scene harmless and everyday. "
    "Never use real people, brands, famous characters, or the names of artists."
)

QUESTIONS_FORMAT = {
    "type": "object", "required": ["questions"],
    "properties": {"questions": {"type": "array", "minItems": 1, "maxItems": 2, "items": {"type": "string"}}},
}
BOARD_FORMAT = {
    "type": "object", "required": ["title", "subject", "look", "shots"],
    "properties": {
        "title": {"type": "string"}, "subject": {"type": "string"}, "look": {"type": "string"},
        "shots": {"type": "array", "minItems": SHOTS, "maxItems": SHOTS, "items": {
            "type": "object", "required": ["scene", "caption", "move"],
            "properties": {"scene": {"type": "string"}, "caption": {"type": "string"},
                           "move": {"type": "string", "enum": list(MOVES)}}}},
    },
}

# A plain word list, not a safety system. It catches the obvious cases before any picture is ordered.
NOT_ALLOWED = re.compile(
    r"\b(in the style of|style of|gun|rifle|blood|corpse|nude|naked|sexy|weapon|logo|celebrity|president|"
    r"disney|pixar|ghibli|marvel|pokemon|lego|nike|coca-cola|iphone)\b", re.I)


class BadText(ValueError):
    pass


def tidy(text, words):
    text = re.sub(r"\s+", " ", str(text)).strip(" .,;:\"'")
    return " ".join(text.split(" ")[:words]).strip(" .,;:")


def check_text(text):
    hit = NOT_ALLOWED.search(text)
    if hit:
        raise BadText(f'please leave out "{hit.group(0)}"')


def build_board(raw):
    """Check what the writer gave us and put together the four picture descriptions."""
    if len(raw.get("shots", [])) != SHOTS:
        raise BadText(f"a storyboard needs exactly {SHOTS} pictures")
    subject, look = tidy(raw["subject"], 14), tidy(raw["look"], 8)
    shots = []
    for i, s in enumerate(raw["shots"]):
        scene, caption = tidy(s["scene"], 22), tidy(s["caption"], 10)
        if len(scene) < 5 or len(caption) < 2:
            raise BadText(f"picture {i + 1} has no text")
        shots.append({"n": i + 1, "caption": caption, "prompt": f"{subject}, {scene}, {look}",
                      "move": s["move"] if s["move"] in MOVES else MOVES[i]})
    board = {"title": tidy(raw["title"], 8) or "Untitled", "subject": subject, "look": look, "shots": shots}
    check_text(json.dumps(board, ensure_ascii=False))
    if len({s["prompt"] for s in shots}) < SHOTS:
        raise BadText("two pictures have the same description")
    return board


class TemplateWriter:
    heavy = False

    def questions(self, idea):
        return list(QUESTIONS), "template"

    def storyboard(self, idea, answers):
        idea = tidy(idea, 14)
        mood = tidy(" ".join(a["answer"] for a in answers if a["answer"]), 8) or "warm and calm"
        return build_board({
            "title": tidy(idea, 6), "subject": idea, "look": f"{mood}, soft illustration",
            "shots": [
                {"scene": "wide view of the whole place", "caption": "Where it begins", "move": "zoom in"},
                {"scene": "view from the side, in the middle of the action", "caption": "Getting started", "move": "pan right"},
                {"scene": "close view of the most important detail", "caption": "A closer look", "move": "zoom in"},
                {"scene": "calm wide view at the end", "caption": "The end", "move": "zoom out"}],
        }), "template"


class ModelWriter:
    heavy = True  # needs several GB, so it must not run beside the picture model

    def __init__(self, settings):
        self.s = settings
        self.client = httpx.Client(base_url=settings.ollama_url, trust_env=False, timeout=httpx.Timeout(300, connect=3))
        self.fallback = TemplateWriter()

    def available(self):
        try:
            names = [m["name"] for m in self.client.get("/api/tags", timeout=5).json()["models"]]
        except (httpx.HTTPError, ValueError, KeyError):
            return False
        return self.s.llm_model in names

    def _ask(self, prompt, format_, seed, max_tokens):
        options = {"temperature": 0.6, "seed": seed, "num_ctx": 2048, "num_predict": max_tokens}
        if self.s.llm_num_gpu != "":
            options["num_gpu"] = int(self.s.llm_num_gpu)
        reply = self.client.post("/api/chat", json={
            "model": self.s.llm_model, "stream": False, "think": False, "format": format_, "options": options,
            "keep_alive": 0,  # leave memory straight away: the picture model needs the room
            "messages": [{"role": "system", "content": RULES}, {"role": "user", "content": prompt}]})
        reply.raise_for_status()
        self._wait_until_gone()
        return json.loads(reply.json()["message"]["content"])

    def _wait_until_gone(self):
        """keep_alive 0 asks the model to leave. Give it up to ten seconds to really be gone."""
        for _ in range(50):
            loaded = self.client.get("/api/ps", timeout=5).json().get("models", [])
            if self.s.llm_model not in [m["name"] for m in loaded]:
                return
            time.sleep(0.2)

    def _with_retries(self, kind, prompt, format_, max_tokens, check, fallback):
        problems, start = [], time.perf_counter()
        for seed in (1, 2, 3):
            try:
                hint = f"\nYour last answer was not usable: {problems[-1]}." if problems else ""
                result, source = check(self._ask(prompt + hint, format_, seed, max_tokens)), "local language model"
                break
            except (BadText, KeyError, TypeError, ValueError) as e:
                problems.append(str(e)[:120])
            except httpx.HTTPError as e:
                problems.append(f"no answer from the language model ({type(e).__name__})")
                result, source = fallback()
                break
        else:
            result, source = fallback()
        self._log(kind, source, problems, time.perf_counter() - start)
        return result, source

    def _log(self, kind, source, problems, seconds):
        self.s.work_dir.mkdir(parents=True, exist_ok=True)
        with open(self.s.work_dir / "writer_log.jsonl", "a", encoding="utf8") as f:
            f.write(json.dumps({"kind": kind, "source": source, "tries": len(problems) + 1, "problems": problems,
                                "seconds": round(seconds, 1), "model": self.s.llm_model}) + "\n")

    def questions(self, idea):
        def check(raw):
            items = [tidy(q, 30) + "?" for q in (q.rstrip("? ") for q in raw["questions"]) if q.strip()][:2]
            if not items:
                raise BadText("there was no question")
            check_text(" ".join(items))
            return items

        prompt = (f"Idea: {idea}\n\nBefore you plan the four pictures, ask the person one or two short questions. Ask only for "
                  "facts that are missing from the idea and that would change what the pictures show.")
        return self._with_retries("questions", prompt, QUESTIONS_FORMAT, 160, check, lambda: self.fallback.questions(idea))

    def storyboard(self, idea, answers):
        said = "\n".join(f"- {a['question']} {a['answer']}" for a in answers if a["answer"]) or "- (no answers given)"
        prompt = (
            f"Idea: {idea}\nAnswers:\n{said}\n\nPlan exactly four pictures that tell this as a small story with a beginning, "
            "a middle and an end.\n"
            "title: at most 6 words.\n"
            "subject: who or what the story follows, with its colours (for a person: the colours of the clothes), at most 12 words, for example 'a small brown dog with a "
            "green scarf'. It is a person, an animal or a thing, never an action and never only a part of a body. It is added to "
            "every picture.\n"
            "look: the drawing style and light, at most 8 words, the same for all four.\n"
            "shots: for each picture\n"
            "  scene: what happens, where, and how near the camera is, at most 20 words. Do not repeat the subject's looks. "
            "Each scene must be clearly different.\n"
            "  caption: at most 8 words for the viewer.\n"
            "  move: how the camera moves.")
        return self._with_retries("storyboard", prompt, BOARD_FORMAT, 700, build_board,
                                  lambda: self.fallback.storyboard(idea, answers))


def make_writer(settings):
    if settings.writer == "template":
        return TemplateWriter()
    model = ModelWriter(settings)
    if settings.writer == "model" or model.available():
        return model
    return TemplateWriter()
