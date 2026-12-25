import { useEffect, useMemo, useRef, useState } from "react";
import { Board, Licences } from "./Board.tsx";
import { applyAll, lastAt, playTimes, type Event } from "./model.ts";

type Run = { id: string; idea: string; state: string; events: string; happened: string };
type Index = { film: { file: string; poster: string; seconds: number; text: string }; about: string[]; runs: Run[]; repo: string };

const LONGEST_GAP = 8; // recorded waits longer than this are shortened, and the page says so
const SPEEDS = [1, 4, 12];
const file = (name: string) => `replay/${name}`;

function usePlayer(events: Event[] | null) {
  const times = useMemo(() => playTimes(events ?? [], LONGEST_GAP), [events]);
  const end = times.at(-1) ?? 0;
  const [t, setT] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(4);
  const last = useRef(0);
  useEffect(() => { setT(0); setPlaying(false); }, [events]);
  useEffect(() => {
    if (!playing) return;
    last.current = performance.now();
    const timer = setInterval(() => {
      const now = performance.now();
      const step = ((now - last.current) / 1000) * speed;
      last.current = now;
      setT((t) => Math.min(end, t + step));
    }, 100);
    return () => clearInterval(timer);
  }, [playing, speed, end]);
  useEffect(() => { if (playing && t >= end) setPlaying(false); }, [t, end, playing]);
  const project = useMemo(() => {
    const i = lastAt(times, t);
    const p = applyAll((events ?? []).slice(0, i + 1));
    return { ...p, now: p.now + (i >= 0 ? t - times[i] : 0) };
  }, [events, times, t]);
  // The browser may round the position of the slider a little. The last moment has to be reachable all the same.
  const seek = (to: number) => setT(to > end - 0.1 ? end : to);
  return { project, t, setT, seek, end, playing, setPlaying, speed, setSpeed };
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export function Replay() {
  const [index, setIndex] = useState<Index | null>(null);
  const [runId, setRunId] = useState("");
  const [events, setEvents] = useState<Event[] | null>(null);
  const [error, setError] = useState("");
  const player = usePlayer(events);

  useEffect(() => {
    fetch(file("index.json")).then((r) => r.json()).then((d: Index) => { setIndex(d); setRunId(d.runs[0].id); })
      .catch(() => setError("The recorded runs could not be loaded. Reload the page to try again."));
  }, []);
  useEffect(() => {
    const run = index?.runs.find((r) => r.id === runId);
    if (!run) return;
    let current = true;
    fetch(file(run.events)).then((r) => r.json()).then((e) => { if (current) setEvents(e); })
      .catch(() => setError("This run could not be loaded. Reload the page to try again."));
    return () => { current = false; };
  }, [index, runId]);

  const atEnd = player.end > 0 && player.t >= player.end;
  return (
    <>
      <header className="top">
        <h1>Storyboard to clip</h1>
        <p className="mode">Recorded runs</p>
      </header>
      <main>
        <p className="lead">
          One sentence becomes a storyboard, four pictures and a short clip. The hard part is the queue behind it. It carries on after a stop of
          the server and tries again after faults. In these tests it never paid twice for a picture. The money is simulated.
        </p>
        {error && <p className="notice trouble" role="alert">{error}</p>}
        {index && (
          <section className="film">
            <video src={file(index.film.file)} poster={file(index.film.poster)} controls playsInline preload="none" aria-label="Film of the finished ideas, with captions and no sound" />
            <p>{index.film.text}</p>
          </section>
        )}
        {index && (
          <section aria-labelledby="replay-title">
            <h2 id="replay-title" className="section-title">Watch a recorded run</h2>
            <p>Faults were switched on for these runs on purpose. This page only plays back what was saved. It draws nothing and buys nothing.
              The answers to the questions were written before the questions were known, so many do not fit. Titles, captions and
              descriptions are the unedited words of a small language model.</p>
            <div className="player">
              <label htmlFor="run">Idea</label>
              <select id="run" value={runId} onChange={(e) => setRunId(e.target.value)}>
                {index.runs.map((r) => <option key={r.id} value={r.id}>{r.idea}</option>)}
              </select>
              <p className="hint">{index.runs.find((r) => r.id === runId)?.happened}</p>
              <div className="controls">
                <button className="primary" disabled={!events} onClick={() => { if (atEnd) player.setT(0); player.setPlaying(!player.playing); }}>
                  {player.playing ? "Pause" : atEnd ? "Play again" : "Play"}
                </button>
                <label className="sr" htmlFor="time">Position in the run</label>
                <input id="time" type="range" min={0} max={Math.max(1, player.end)} step="any" value={player.t}
                  aria-valuetext={`${clock(player.t)} of ${clock(player.end)}`}
                  onChange={(e) => { player.setPlaying(false); player.seek(Number(e.target.value)); }} />
                <span className="time">{clock(player.t)} / {clock(player.end)}</span>
                <fieldset className="speeds">
                  <legend className="sr">Speed</legend>
                  {SPEEDS.map((s) => (
                    <label key={s}><input type="radio" name="speed" checked={player.speed === s} onChange={() => player.setSpeed(s)} /><span>{s}×</span></label>
                  ))}
                </fieldset>
                <button disabled={!events} onClick={() => { player.setPlaying(false); player.setT(player.end); }}>Go to the end</button>
              </div>
              <p className="hint">Waits longer than {LONGEST_GAP} seconds are shortened here. The times in the list are the real ones.</p>
            </div>
            {events && <Board p={player.project} files={file} />}
          </section>
        )}
        {index && (
          <section className="facts">
            <h2>What was measured</h2>
            <ul>{index.about.map((a) => <li key={a}>{a}</li>)}</ul>
          </section>
        )}
        <Licences />
      </main>
    </>
  );
}
