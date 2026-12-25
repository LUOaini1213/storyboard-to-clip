// The page is a picture of the event list and nothing else. The live page and the recorded runs feed
// the same events through the same code.

export type Shot = { n: number; caption: string; prompt: string; move: string };
export type Money = { spent: number; held: number; cap: number };
export type Job = {
  job: string; kind: string; shot: number; revision: number; state: string; tries: number;
  wait_s: number; progress: number; reason: string; file: string; draw_s: number | null; note: string; at: number;
};
export type Event = { seq: number; at: number; type: string; [key: string]: any };
export type LogLine = { seq: number; at: number; text: string; tone: "plain" | "trouble" | "good" };

export type Project = {
  idea: string; state: string; note: string; price: number; backend: string; faults: string;
  questions: string[]; answers: { question: string; answer: string }[]; writer: string;
  title: string; shots: Shot[]; pictures: Record<number, Job>; money: Money;
  clip: { file: string; seconds: number } | null; log: LogLine[]; startedAt: number; now: number;
};

export const empty: Project = {
  idea: "", state: "", note: "", price: 0, backend: "", faults: "", questions: [], answers: [], writer: "", title: "",
  shots: [], pictures: {}, money: { spent: 0, held: 0, cap: 0 }, clip: null, log: [], startedAt: 0, now: 0,
};

export const cents = (n: number) => `${n}¢`;

export function describe(e: Event, before: Project): { text: string; tone: LogLine["tone"] } | null {
  const say = (text: string, tone: LogLine["tone"] = "plain") => ({ text, tone });
  switch (e.type) {
    case "created": return say("The idea came in.");
    case "questions": return say(`The writer asks ${e.items.length === 1 ? "one question" : "two questions"}.`);
    case "answers": return say("The questions are answered.");
    case "storyboard": return say(e.source === "edited by hand" ? "The storyboard was changed by hand." : `The storyboard is ready (${e.source}).`);
    case "restart": return say("The server was stopped and started again. The queue carries on.", "trouble");
    case "cap": return say(`The spending cap is now ${cents(e.new)} (simulated).`);
    case "clip": return say(`The clip is ready: ${e.seconds} seconds.`, "good");
    case "project":
      if (e.state === "needs_budget") return say("The spending cap is reached. The queue waits for an answer.", "trouble");
      if (e.state === "drawing" && before.state === "storyboard") return say("Four pictures are ordered.");
      if (e.state === "stopping") return say("Stopping. Pictures that were already sent are followed to the end.");
      if (e.state === "stopped") return say("Stopped.");
      if (e.state === "failed") return say(`Something went wrong: ${e.note}`, "trouble");
      return null;
    case "job": {
      if (e.kind !== "picture") return null;
      const name = `Picture ${e.shot}`;
      const old = before.pictures[e.shot];
      if (e.state === "queued" && e.reason) return say(`${name}: ${e.reason}. Next try in ${Math.round(e.wait_s)} s.`, "trouble");
      if (e.state === "sending") return e.tries || old?.reason ? say(`${name}: sent again.`) : say(`${name}: sent.`);
      if (e.state === "done") return say(`${name}: finished${e.draw_s ? ` in ${Math.round(e.draw_s)} s` : ""}.`, "good");
      if (e.state === "failed") return say(`${name}: ${e.reason}.`, "trouble");
      if (e.state === "needs_person") return say(`${name}: ${e.reason}. A person must decide.`, "trouble");
      if (e.state === "checking") return say(`${name}: asking the service if it accepted the request.`);
      if (e.note) return say(`${name}: ${e.note}`);
      return null;
    }
  }
  return null;
}

export function apply(p: Project, e: Event): Project {
  const line = describe(e, p);
  const next: Project = {
    ...p, now: e.at, startedAt: p.startedAt || e.at,
    log: line ? [...p.log, { seq: e.seq, at: e.at, ...line }] : p.log,
  };
  switch (e.type) {
    case "created":
      return { ...next, idea: e.idea, price: e.price, backend: e.backend, faults: e.faults, money: { spent: 0, held: 0, cap: e.cap } };
    case "project": return { ...next, state: e.state, note: e.note };
    case "questions": return { ...next, questions: e.items, writer: e.source };
    case "answers": return { ...next, answers: e.items };
    case "storyboard":
      return { ...next, title: e.title, shots: e.shots, writer: e.source === "edited by hand" ? p.writer : e.source };
    case "money": return { ...next, money: { spent: e.spent, held: e.held, cap: e.cap } };
    case "clip": return { ...next, clip: { file: e.file, seconds: e.seconds } };
    case "job": {
      if (e.kind !== "picture") return next;
      const old = p.pictures[e.shot];
      if (old && old.revision > e.revision) return next;
      return { ...next, clip: e.revision > (old?.revision ?? 1) ? null : next.clip, pictures: { ...p.pictures, [e.shot]: e as any } };
    }
  }
  return next;
}

export const applyAll = (events: Event[], from: Project = empty) => events.reduce(apply, from);

/** What one frame of the storyboard says about itself, in plain words. */
export function frameText(j: Job | undefined, now: number): string {
  if (!j) return "Pencil sketch";
  const wait = Math.max(0, Math.round(j.at + j.wait_s - now));
  switch (j.state) {
    case "queued":
      if (!j.reason) return "Waiting in the queue";
      return `${j.reason[0].toUpperCase()}${j.reason.slice(1)}. ${wait > 0 ? `Next try in ${wait} s` : "Trying again"}`;
    case "sending": return j.tries ? `Sending again (try ${j.tries + 1})` : "Sending";
    case "drawing": return j.progress > 0 ? `Drawing, ${Math.round(j.progress * 100)}%` : "Waiting at the picture service";
    case "saving": return "Finished, saving the file";
    case "done": return j.draw_s ? `Done in ${Math.round(j.draw_s)} s` : "Done";
    case "needs_budget": return "Waiting for your answer about the cap";
    case "needs_person": return "Needs a decision";
    case "checking": return "Asking if it was accepted";
    case "stopped": return "Stopped, not drawn";
    case "failed": return `Not usable: ${j.reason}`;
  }
  return j.state;
}

export const HEADLINES: Record<string, string> = {
  asking: "Reading the idea", questions: "Two quick questions first", writing: "Writing the storyboard",
  storyboard: "Check the storyboard", drawing: "Drawing the pictures", needs_budget: "The spending cap is reached",
  needs_person: "One picture needs you", joining: "Joining the clip", done: "The clip is ready",
  stopping: "Stopping", stopped: "Stopped", failed: "Something went wrong",
};

/** Turn recorded times into play times. Gaps longer than `most` seconds are cut to `most`. */
export function playTimes(events: Event[], most: number): number[] {
  const out: number[] = [];
  let t = 0;
  events.forEach((e, i) => {
    if (i) t += Math.min(most, Math.max(0, e.at - events[i - 1].at));
    out.push(t);
  });
  return out;
}

/** Index of the last event that has happened at play time t, or -1. */
export function lastAt(times: number[], t: number): number {
  let lo = 0, hi = times.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (times[mid] <= t) lo = mid + 1; else hi = mid;
  }
  return lo - 1;
}
