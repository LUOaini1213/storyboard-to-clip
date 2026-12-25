import { useCallback, useEffect, useReducer, useRef, useState, type FormEvent } from "react";
import { Board, Licences } from "./Board.tsx";
import { apply, cents, empty, type Event, type Job, type Project, type Shot } from "./model.ts";

const MOVES = ["zoom in", "zoom out", "pan left", "pan right"];
type Health = { picture_service: { backend: string; price_cents: number; faults: string } | null; writer: string; default_cap_cents: number; highest_cap_cents: number };

async function call(path: string, body: unknown, key?: string, method = "POST") {
  const reply = await fetch(path, {
    method, headers: { "Content-Type": "application/json", ...(key ? { "Idempotency-Key": key } : {}) }, body: JSON.stringify(body),
  });
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That did not work. Check the text and try again.");
  return data;
}

type Action = { type: "reset" } | { type: "event"; event: Event } | { type: "clock" };

function useProject(pid: string) {
  const [p, dispatch] = useReducer((p: Project, a: Action): Project => {
    if (a.type === "reset") return empty;
    if (a.type === "clock") return { ...p, now: Date.now() / 1000 };
    return apply(p, a.event);
  }, empty);
  const [connected, setConnected] = useState(true);
  useEffect(() => {
    dispatch({ type: "reset" });
    if (!pid) return;
    // The browser reconnects by itself and tells the server which event it saw last.
    const source = new EventSource(`api/projects/${pid}/events`);
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    source.onmessage = (m) => dispatch({ type: "event", event: JSON.parse(m.data) });
    const timer = setInterval(() => dispatch({ type: "clock" }), 1000);
    return () => { source.close(); clearInterval(timer); };
  }, [pid]);
  return { p, connected };
}

export function Live() {
  const [pid, setPid] = useState(() => location.hash.slice(1));
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState("");
  const { p, connected } = useProject(pid);

  useEffect(() => {
    const onHash = () => setPid(location.hash.slice(1));
    addEventListener("hashchange", onHash);
    fetch("api/health").then((r) => r.json()).then(setHealth).catch(() => setError("The server does not answer. Start it with: python run.py"));
    return () => removeEventListener("hashchange", onHash);
  }, []);

  const run = useCallback(async (work: () => Promise<unknown>) => {
    setError("");
    try { await work(); } catch (e) { setError((e as Error).message); }
  }, []);
  const service = health?.picture_service;

  return (
    <>
      <header className="top">
        <h1>Storyboard to clip</h1>
        <p className="mode">{service ? (service.backend === "stand-in" ? "Live, plain cards in place of pictures" : "Live, local image model") : "Live"}</p>
      </header>
      <main>
        {service?.faults && <p className="notice">{service.faults}. This is on purpose.</p>}
        {health && !service && <p className="notice trouble">The picture service is not running. Start both programs with: python run.py</p>}
        {!connected && pid && <p className="notice trouble" role="status">The connection is gone. Trying to reconnect. Nothing is lost.</p>}
        {error && <p className="notice trouble" role="alert">{error}</p>}
        {!pid ? (
          <NewIdea health={health} run={run} />
        ) : (
          <Board p={p} files={(f) => `files/${f}`}
            actions={<Actions key={`${p.state}-${p.shots.length}`} pid={pid} p={p} highest={health?.highest_cap_cents ?? 500} run={run} />}
            frameActions={(s, j) => <FrameActions pid={pid} p={p} shot={s} job={j} run={run} />} />
        )}
        {pid && <p><a href="#">Start with a new idea</a></p>}
        <Licences />
      </main>
    </>
  );
}

type Run = (work: () => Promise<unknown>) => Promise<void>;

function NewIdea({ health, run }: { health: Health | null; run: Run }) {
  const key = useRef(crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const price = 4 * (health?.picture_service?.price_cents ?? 4);
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    setBusy(true);
    run(async () => {
      const made = await call("api/projects", { idea: form.get("idea"), cap_cents: Number(form.get("cap")) }, key.current);
      location.hash = made.id;
    }).finally(() => { key.current = crypto.randomUUID(); setBusy(false); });
  };
  return (
    <form className="idea-form" onSubmit={submit}>
      <label htmlFor="idea">Your idea, in one sentence</label>
      <textarea id="idea" name="idea" required minLength={3} maxLength={300} rows={3} placeholder="A little garden robot looks after a tomato plant on a balcony" />
      <p className="hint">Everyday scenes work best. No real people, brands or artists' styles.</p>
      <label htmlFor="cap">Spending cap, in simulated cents</label>
      <input id="cap" name="cap" type="number" min={0} max={health?.highest_cap_cents ?? 500} defaultValue={health?.default_cap_cents ?? 20} required />
      <p className="hint">Four pictures cost {cents(price)}. No real money is used anywhere.</p>
      <button className="primary" disabled={busy}>Plan the clip</button>
    </form>
  );
}

/** When a new step begins, its first line gets the focus, so that the next Tab goes on from there. It is never the button that spends. */
const focusOnce = (e: HTMLElement | null) => e?.focus();

function Actions({ pid, p, highest, run }: { pid: string; p: Project; highest: number; run: Run }) {
  const [asked, setAsked] = useState(false);
  const stop = <button type="button" onClick={() => run(() => call(`api/projects/${pid}/stop`, {}))}>Stop</button>;
  if (p.state === "questions") {
    return (
      <form className="panel" onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        run(() => call(`api/projects/${pid}/answers`, { answers: p.questions.map((_, i) => String(form.get(`q${i}`) ?? "")) }));
      }}>
        {p.questions.map((q, i) => (
          <div key={q}><label htmlFor={`q${i}`}>{q}</label><input id={`q${i}`} name={`q${i}`} maxLength={200} autoFocus={i === 0} /></div>
        ))}
        <p className="hint">You can leave an answer empty.</p>
        <button className="primary">Write the storyboard</button>
      </form>
    );
  }
  if (p.state === "storyboard") {
    return (
      <form className="panel" onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        setAsked(true);
        run(async () => {
          const shots = p.shots.map((s) => ({ n: s.n, caption: form.get(`c${s.n}`), prompt: form.get(`p${s.n}`), move: form.get(`m${s.n}`) }));
          if (JSON.stringify(shots) !== JSON.stringify(p.shots.map(({ n, caption, prompt, move }) => ({ n, caption, prompt, move }))))
            await call(`api/projects/${pid}/storyboard`, { shots }, undefined, "PUT");
          // One fixed key per project: however often this is pressed, the pictures are ordered once.
          await call(`api/projects/${pid}/draw`, {}, `draw-${pid}`);
        }).finally(() => setAsked(false));
      }}>
        <p tabIndex={-1} ref={focusOnce}>Check the storyboard. Change anything you like. The pictures are only ordered when you press the button.</p>
        {p.shots.map((s) => (
          <fieldset key={s.n}>
            <legend>Picture {s.n}</legend>
            <label htmlFor={`p${s.n}`}>What the picture shows</label>
            <textarea id={`p${s.n}`} name={`p${s.n}`} rows={3} maxLength={400} required defaultValue={s.prompt} />
            <label htmlFor={`c${s.n}`}>Caption</label>
            <input id={`c${s.n}`} name={`c${s.n}`} maxLength={80} required defaultValue={s.caption} />
            <label htmlFor={`m${s.n}`}>Camera</label>
            <select id={`m${s.n}`} name={`m${s.n}`} defaultValue={s.move}>{MOVES.map((m) => <option key={m}>{m}</option>)}</select>
          </fieldset>
        ))}
        <button className="primary" disabled={asked}>Draw four pictures for {cents(4 * p.price)} (simulated)</button> {stop}
      </form>
    );
  }
  if (p.state === "needs_budget") {
    const needed = Math.max(Number(p.note) || 0, p.money.spent + p.money.held + p.price);
    return (
      <div className="panel ask" role="group" aria-labelledby="ask-title">
        <h3 id="ask-title" tabIndex={-1} ref={focusOnce}>The rest of this clip needs {cents(needed)} in all. Your cap is {cents(p.money.cap)}.</h3>
        <p>Nothing more is ordered until you decide. The money is simulated.</p>
        {needed <= highest && (
          <button className="primary" onClick={() => run(() => call(`api/projects/${pid}/cap`, { cap_cents: needed }))}>Raise the cap to {cents(needed)} (simulated)</button>
        )} {stop}
      </div>
    );
  }
  if (p.state === "failed") return <div className="panel ask"><p>{p.note}</p><button onClick={() => run(() => call(`api/projects/${pid}/join`, {}))}>Join the clip again</button></div>;
  if (["asking", "writing", "drawing"].includes(p.state)) return <div className="panel slim">{stop}</div>;
  return null;
}

function FrameActions({ pid, p, shot, job, run }: { pid: string; p: Project; shot: Shot; job?: Job; run: Run }) {
  if (!job) return null;
  const decide = (action: string) => run(() => call(`api/jobs/${job.job}/decide`, { action }));
  if (job.state === "needs_person") {
    return (
      <div className="ask">
        <p>Nobody can tell if this picture was bought. Both answers count it as bought.</p>
        <button onClick={() => decide("send_again")}>Order it again ({cents(p.price)}, simulated)</button> <button onClick={() => decide("give_up")}>Leave it out</button>
      </div>
    );
  }
  if ((job.state === "done" || job.state === "failed") && ["done", "needs_person", "drawing"].includes(p.state)) {
    const next = job.revision + 1;
    return (
      <button className="small" onClick={() => run(() => call(`api/projects/${pid}/shots/${shot.n}/redo`, {}, `redo-${pid}-${shot.n}-${next}`))}>
        Draw picture {shot.n} again ({cents(p.price)}, simulated)
      </button>
    );
  }
  return null;
}
