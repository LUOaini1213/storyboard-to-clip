import type { ReactNode } from "react";
import { HEADLINES, cents, frameText, type Job, type Project, type Shot } from "./model.ts";

const ARROWS: Record<string, string> = {
  "zoom in": "M18 14l10 8M82 14l-10 8M18 46l10-8M82 46l-10-8",
  "zoom out": "M28 22l-10-8M72 22l10-8M28 38l-10 8M72 38l10 8",
  "pan left": "M74 30H26M34 22l-8 8 8 8",
  "pan right": "M26 30h48M66 22l8 8-8 8",
};

/** The pencil drawing that stands in a frame until its picture arrives. */
function Pencil({ move }: { move: string }) {
  return (
    <svg className="pencil" viewBox="0 0 100 60" aria-hidden="true">
      <rect x="10" y="6" width="80" height="48" />
      <path d={ARROWS[move] ?? ""} />
    </svg>
  );
}

const TROUBLE = new Set(["needs_budget", "needs_person", "failed"]);

export function Frame({ shot, job, now, files, children }: { shot: Shot; job?: Job; now: number; files: (name: string) => string; children?: ReactNode }) {
  const state = job?.state ?? "sketch";
  const waiting = state === "queued" && !!job?.reason;
  const tone = TROUBLE.has(state) ? "trouble" : waiting ? "waiting" : state === "done" ? "done" : "plain";
  const progress = state === "drawing" ? (job?.progress ?? 0) : 0;
  return (
    <li className={`frame ${tone}`}>
      <div className="picture">
        {state === "done" && job?.file ? (
          <img src={files(job.file)} alt={shot.prompt} width={640} height={384} />
        ) : (
          <Pencil move={shot.move} />
        )}
        {state === "drawing" && <span className="wash" style={{ transform: `scaleX(${progress})` }} />}
      </div>
      <p className="status" data-shot={shot.n}>{frameText(job, now)}</p>
      <h3><span className="number">{shot.n}</span> {shot.caption}</h3>
      <details>
        <summary>Description and camera</summary>
        <p>{shot.prompt}.</p>
        <p>Camera: {shot.move}.</p>
      </details>
      {children}
    </li>
  );
}

export function MoneyBar({ p }: { p: Project }) {
  const { spent, held, cap } = p.money;
  const part = (n: number) => `${cap ? Math.min(100, (100 * n) / cap) : 0}%`;
  return (
    <section className="money" aria-label="Spending, simulated money">
      <p>
        <strong>{cents(spent)}</strong> spent{held > 0 && <>, <strong>{cents(held)}</strong> on hold</>} of a <strong>{cents(cap)}</strong> cap
        <span className="simulated">Simulated money</span>
      </p>
      <div className="bar" aria-hidden="true">
        <span className="spent" style={{ width: part(spent) }} />
        <span className="held" style={{ width: part(held) }} />
      </div>
    </section>
  );
}

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export function Log({ p }: { p: Project }) {
  const lines = p.log.slice(-60).reverse();
  return (
    <section className="log">
      <h2>What happened</h2>
      <ol tabIndex={0} aria-label="List of what happened, newest first">
        {lines.map((l) => (
          <li key={l.seq} className={l.tone}><time>{clock(l.at - p.startedAt)}</time> {l.text}</li>
        ))}
      </ol>
    </section>
  );
}

export const Licences = () => (
  <p className="hint">This page contains React (MIT, Meta Platforms). <a href="assets/THIRD_PARTY_LICENSES.txt">Licence texts</a></p>
);

type Props = { p: Project; files: (name: string) => string; actions?: ReactNode; frameActions?: (shot: Shot, job?: Job) => ReactNode };

export function Board({ p, files, actions, frameActions }: Props) {
  return (
    <div className="board">
      <div className="headline">
        <h2 aria-live="polite">{HEADLINES[p.state] ?? "Ready"}</h2>
        <p className="idea">{p.idea}</p>
      </div>
      {actions}
      {p.answers.length > 0 && (
        <dl className="answers">
          {p.answers.map((a) => (
            <div key={a.question}><dt>{a.question}</dt><dd>{a.answer || "No answer given"}</dd></div>
          ))}
        </dl>
      )}
      {p.shots.length > 0 && (
        <>
          <MoneyBar p={p} />
          <ol className="frames">
            {p.shots.map((s) => (
              <Frame key={s.n} shot={s} job={p.pictures[s.n]} now={p.now} files={files}>{frameActions?.(s, p.pictures[s.n])}</Frame>
            ))}
          </ol>
        </>
      )}
      {p.clip && p.state === "done" && (
        <section className="clip">
          <h2>The clip</h2>
          <video key={p.clip.file} src={files(p.clip.file)} controls playsInline muted loop preload="metadata" aria-label={`Clip: ${p.title}. Four pictures with captions, no sound.`} />
          <p>{p.clip.seconds} seconds, no sound.</p>
        </section>
      )}
      <Log p={p} />
    </div>
  );
}
