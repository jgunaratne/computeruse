import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { Approval, Controls } from "../components/Controls";
import { ScreenPane } from "../components/ScreenPane";
import { TimelineView } from "../components/Timeline";
import { Spinner, VerdictPill, useNow, useToast } from "../components/ui";
import { Link } from "../hooks/useRoute";
import { useSessionStream } from "../hooks/useSessionStream";
import { classNames, errorText, fmtDuration, plural } from "../lib/format";
import { buildTimeline } from "../lib/timeline";

/** One session inside the Sessions workspace: the screen, and beside it what happened. */
export function SessionPage({ id, computers }: { id: string; computers: Map<string, string> }) {
  const stream = useSessionStream(id);
  const toast = useToast();
  const timeline = useMemo(() => buildTimeline(stream.events), [stream.events]);
  const [selected, setSelectedState] = useState<number | null>(() => {
    const v = new URLSearchParams(location.search).get("step");
    return v != null && v !== "" && !Number.isNaN(Number(v)) ? Number(v) - 1 : null;
  });
  const setSelected = useCallback((v: number | null | ((cur: number | null) => number | null)) => {
    setSelectedState((cur) => {
      const next = typeof v === "function" ? v(cur) : v;
      const url = new URL(location.href);
      if (next == null) url.searchParams.delete("step");
      else url.searchParams.set("step", String(next + 1));
      history.replaceState(null, "", url);
      return next;
    });
  }, []);
  const [showAfter, setShowAfter] = useState(false);
  const session = stream.session;
  const active = !!session && !session.terminal;
  const now = useNow(active);
  const steps = timeline.steps;
  const selectedStep = selected == null ? null : steps.find((s) => s.step === selected) ?? null;

  // Operator control is server-side state (session metadata), so every viewer agrees on it.
  const paused = session?.status === "paused" || session?.status === "awaiting_approval";
  const controlHeld = active && !!session?.metadata.operator_control?.active;

  // Keyboard scrubbing: ← → move through steps, Esc returns to live/latest (off while the operator types into the computer).
  useEffect(() => {
    if (controlHeld) return;
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "Escape") setSelected(null);
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        setSelected((cur) => {
          if (!steps.length) return null;
          const idx = cur == null ? steps.length : steps.findIndex((s) => s.step === cur);
          const next = e.key === "ArrowLeft" ? Math.max(0, idx - 1) : idx + 1;
          return next >= steps.length ? null : steps[next].step;
        });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [steps, controlHeld, setSelected]);

  // Taking control always shows the live screen.
  useEffect(() => {
    if (controlHeld) setSelected(null);
  }, [controlHeld, setSelected]);

  // `?control=1` (sign-in sessions): take control as soon as the agent is parked.
  const autoControl = useRef(new URLSearchParams(location.search).get("control") === "1");
  useEffect(() => {
    if (!autoControl.current || !session || session.terminal || controlHeld || !paused) return;
    autoControl.current = false;
    const url = new URL(location.href);
    url.searchParams.delete("control");
    history.replaceState(null, "", url);
    api.control(id, "take_control").catch((e) => toast(errorText(e), "bad"));
  }, [session, paused, controlHeld, id, toast]);

  if (!session) {
    return <div className="ws-start">{stream.error ? <div className="notice bad">This session no longer exists.</div> : <Spinner />}</div>;
  }

  const seq = selectedStep && (showAfter ? selectedStep.executed?.frame_seq ?? selectedStep.frameBefore : selectedStep.frameBefore);
  const latest = timeline.frames[timeline.frames.length - 1]?.url ?? null;
  const moment = selectedStep ? { src: (seq != null && timeline.frameBySeq.get(seq)?.url) || latest, step: selectedStep, before: !showAfter } : null;
  const elapsedMs = session.duration_ms ?? (session.started_at ? now - session.started_at * 1000 : null);
  const profile = session.metadata.computer?.profile ?? null;
  const thread = session.metadata.thread_id as string | undefined;

  return (
    <>
      <ScreenPane
        session={session}
        stream={stream}
        timeline={timeline}
        computer={computers.get(session.backend) ?? session.backend}
        model={session.model === "external" ? "an outside agent" : session.model}
        moment={moment}
        tools={
          selectedStep && (
            <>
              <span className="dim nowrap">
                Step {selectedStep.step + 1} of {steps.length}
              </span>
              <div className="craft-tab-strip btn-group" role="tablist" aria-label="Which screen to show">
                {[false, true].map((after) => (
                  <button
                    key={String(after)}
                    type="button"
                    role="tab"
                    aria-selected={showAfter === after}
                    className={classNames("craft-tab", showAfter === after && "is-active toggled")}
                    onClick={() => setShowAfter(after)}
                    title={after ? "The screen after this step" : "What the agent saw when it chose this step"}
                  >
                    {after ? "After" : "Before"}
                  </button>
                ))}
              </div>
            </>
          )
        }
      >
        {steps.length > 0 && (
          <div className="scrubber">
            <input
              type="range"
              min={0}
              max={steps.length}
              value={selected == null ? steps.length : steps.findIndex((s) => s.step === selected)}
              onChange={(e) => {
                const v = Number(e.target.value);
                setSelected(v >= steps.length ? null : steps[v].step);
              }}
              aria-label="Move through the steps"
              title="Move through the steps. The arrow keys work too"
              disabled={controlHeld}
            />
            <button type="button" className="craft-btn-compact btn sm" onClick={() => setSelected(null)} disabled={selected == null} id="btn-live">
              {active ? "Back to live" : "Last screen"}
            </button>
          </div>
        )}
      </ScreenPane>

      <section className="ws-side" aria-label="What happened">
        <header className="ws-bar">
          <Link to="/sessions" className="craft-btn-compact btn ghost sm ws-back">
            ← Sessions
          </Link>
          <span className="ws-heading">Activity</span>
          <VerdictPill s={session} />
          {thread && (
            <Link to={`/chats/${thread}`} className="craft-btn-compact btn sm">
              Open chat
            </Link>
          )}
        </header>
        <div className="session-about">
          <div className="task">{session.task}</div>
          <div className="meta">
            <span>{fmtDuration(elapsedMs)}</span>
            <span>{plural(session.turns, "model turn")}</span>
            {profile && <span title={profile.note + (profile.source ? ` (copy of ${profile.source})` : "")}>{profile.persistent ? "Persistent profile" : "Ephemeral profile"}</span>}
            {session.live_view_url && (
              <a href={session.live_view_url} target="_blank" rel="noreferrer">
                Open live view ↗
              </a>
            )}
            {session.tags.map((t) => (
              <span key={t} className="tag">
                {t}
              </span>
            ))}
            <span className="mono dim" title="Session id">
              {session.id}
            </span>
          </div>
        </div>
        <TimelineView timeline={timeline} selected={selected} onSelect={setSelected} follow={selected == null && active} />
        {active && timeline.pendingApproval && <Approval sessionId={session.id} approval={timeline.pendingApproval} />}
        <Controls session={session} timeline={timeline} control={controlHeld} controlPending={controlHeld && !paused} sendInput={stream.sendInput} />
      </section>
    </>
  );
}
