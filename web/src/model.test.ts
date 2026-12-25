import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { apply, applyAll, empty, frameText, lastAt, playTimes } from "./model.ts";

const job = (seq: number, state: string, more = {}) => ({
  seq, at: 100 + seq, type: "job", job: "a", kind: "picture", shot: 1, revision: 1, state, tries: 0, wait_s: 0,
  progress: 0, reason: "", file: "", draw_s: null, note: "", ...more });

test("events build the project", () => {
  const p = applyAll([
    { seq: 1, at: 100, type: "created", idea: "a kite", price: 4, cap: 20, backend: "stand-in", faults: "" },
    { seq: 2, at: 101, type: "money", spent: 4, held: 4, cap: 20 },
    job(3, "sending"), job(4, "queued", { reason: "no answer", wait_s: 3, tries: 1 }), job(5, "sending", { tries: 1 })]);
  assert.equal(p.idea, "a kite");
  assert.deepEqual(p.money, { spent: 4, held: 4, cap: 20 });
  assert.deepEqual(p.log.map((l) => l.text), ["The idea came in.", "Picture 1: sent.", "Picture 1: no answer. Next try in 3 s.", "Picture 1: sent again."]);
});

test("a newer picture replaces the clip, an older one is ignored", () => {
  let p = applyAll([job(1, "done"), { seq: 2, at: 102, type: "clip", file: "c.mp4", seconds: 11.6 }]);
  assert.ok(p.clip);
  p = apply(p, job(3, "queued", { revision: 2 }));
  assert.equal(p.clip, null);
  assert.equal(apply(p, job(4, "done")).pictures[1].revision, 2);
});

test("the waiting time counts down", () => {
  const p = applyAll([job(1, "queued", { reason: "the picture service is busy", wait_s: 6 })]);
  assert.equal(frameText(p.pictures[1], 103), "The picture service is busy. Next try in 4 s");
  assert.equal(frameText(p.pictures[1], 200), "The picture service is busy. Trying again");
});

test("play times cut long gaps and keep the order", () => {
  const times = playTimes([1, 2, 400, 401].map((at, seq) => ({ seq, at, type: "x" })), 5);
  assert.deepEqual(times, [0, 1, 6, 7]);
  assert.deepEqual([-1, 0, 0.9, 1, 6.5, 99].map((t) => lastAt(times, t)), [-1, 0, 0, 1, 2, 3]);
});

test("every recorded run ends as the results say", () => {
  const folder = new URL("../../site/replay/", import.meta.url);
  const index = JSON.parse(readFileSync(new URL("index.json", folder), "utf8"));
  assert.equal(readdirSync(folder).filter((f) => f.endsWith(".events.json")).length, index.runs.length);
  for (const run of index.runs) {
    const p = applyAll(JSON.parse(readFileSync(new URL(run.events, folder), "utf8")));
    assert.equal(p.state, run.state, run.id);
    assert.ok(p.money.spent + p.money.held <= p.money.cap, run.id);
  }
});
