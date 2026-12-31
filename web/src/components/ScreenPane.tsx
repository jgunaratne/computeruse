import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { navigate } from "../hooks/useRoute";
import type { SessionStream } from "../hooks/useSessionStream";
import { classNames, errorText, fmtCost, plural } from "../lib/format";
import type { Step, Timeline } from "../lib/timeline";
import type { InputAction, Session } from "../types";
import { ScreenView } from "./ScreenView";
import { DockToggle } from "./Workspace";
import { Pill, StatusPill, useToast } from "./ui";

/** Shown instead of the live screen: a moment from the recording. */
export interface Moment {
  src: string | null;
  step: Step;
  /** The picture is from before the step, so its target can be marked on it. */
  before: boolean;
}

export interface ScreenPaneProps {
  session: Session | null;
  stream: SessionStream;
  timeline: Timeline;
  computer: string;
  model: string;
  moment?: Moment | null;
  /** After the computer's name in the toolbar. */
  tools?: ReactNode;
  /** Between the screen and the status bar. */
  children?: ReactNode;
}

/** What the agent is told about a session that was taken over after it had ended. */
const AFTER_TAKE_OVER =
  "The operator uses the computer first, for example to sign in. Once control is handed back, take a screenshot and carry on with the task from there.";

type Command = "pause" | "resume" | "step" | "cancel" | "take_control" | "release_control";

/** The computer in the middle of a workspace: its tools above, its screen as the canvas, its facts below. */
export function ScreenPane({ session, stream, timeline, computer, model, moment, tools, children }: ScreenPaneProps) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const fps = useFrameRate(stream.previewAt);
  const active = !!session && !session.terminal;
  const status = session?.status;
  const paused = status === "paused" || status === "awaiting_approval";
  const held = active && !!session.metadata.operator_control?.active;
  const control = held && paused;
  const id = session?.id;
  const run = useCallback(
    (command: Command, resume?: boolean) => {
      if (!id) return;
      setBusy(true);
      api
        .control(id, command, resume == null ? {} : { resume })
        .catch((e) => toast(errorText(e), "bad"))
        .finally(() => setBusy(false));
    },
    [id, toast],
  );
  // A finished task has let go of its computer. Taking over starts the task again, paused and in the operator's hands.
  const canTakeOver = !!session?.terminal && !moment && session.backend !== "simulated" && !/^(scripted|external|replay:)/.test(session.model);
  const takeOver = async () => {
    if (!session || busy) return;
    setBusy(true);
    try {
      const next = await api.createSession({
        task: session.task,
        continue_from: session.id,
        overrides: { system_prompt_extra: AFTER_TAKE_OVER },
        start_paused: true,
        tags: session.tags.filter((t) => t === "manual"),
        ...(session.backend === "browser" ? { backend_options: { profile: "persistent" } } : {}),
      });
      navigate(`/sessions/${next.id}?control=1`);
    } catch (e) {
      toast(errorText(e), "bad");
    } finally {
      setBusy(false);
    }
  };
  const { sendInput, inputError } = stream;
  const terminal = !!session?.backend.startsWith("terminal:");
  const onInput = useCallback(
    (action: InputAction, inputId?: number) => {
      if (terminal && /mouse|click/.test(String(action.action))) return; // no pointer there: a click only brings the keyboard
      if (!sendInput(action, inputId)) toast("Not connected to the computer", "bad");
    },
    [sendInput, terminal, toast],
  );
  // One message per burst of failed inputs, not one per dropped mouse move.
  const failedAt = useRef(0);
  useEffect(() => {
    if (!inputError || inputError.at - failedAt.current < 2000) return;
    failedAt.current = inputError.at;
    toast(inputError.error ?? "That input didn't go through", "bad");
  }, [inputError, toast]);

  const src = moment ? moment.src : (active && stream.preview) || timeline.frames[timeline.frames.length - 1]?.url || null;
  const display = session?.display_width && session.display_height ? { width: session.display_width, height: session.display_height } : timeline.display;
  const ready = status !== "starting" && status !== "created";
  const button = (label: string, command: Command, opts: { tone?: "go" | "stop"; resume?: boolean; disabled?: boolean; title?: string } = {}) => (
    <button
      type="button"
      className={classNames("craft-btn-compact btn sm", opts.tone && `ws-${opts.tone}`)}
      onClick={() => run(command, opts.resume)}
      disabled={busy || opts.disabled}
      title={opts.title}
      id={`btn-${command.replace("_", "-")}${opts.resume === false ? "-paused" : ""}`}
    >
      {label}
    </button>
  );
  return (
    <section className="ws-main" aria-label={`Screen of ${computer}`}>
      <div className="ws-bar">
        <DockToggle dock="list" />
        <b className="ws-computer">{computer}</b>
        {active && !stream.connected ? (
          <Pill tone="warn">Reconnecting…</Pill>
        ) : active && !paused ? (
          <span className="ws-live">Live</span>
        ) : (
          status && status !== "completed" && !control && <StatusPill status={status} />
        )}
        {tools}
        <span className="grow" />
        {held && (
          <>
            {button("Stay paused", "release_control", { resume: false, title: "Hand the computer back, but don't let the agent continue yet" })}
            {button("Hand back to the agent", "release_control", { resume: true, tone: "go", disabled: status === "awaiting_approval" })}
          </>
        )}
        {active && !held && (
          <>
            {status === "paused" && button("Step", "step", { title: "Let the agent do one step, then pause again" })}
            {status === "paused" && button("Resume", "resume", { tone: "go" })}
            {button("Take control", "take_control", { disabled: !ready, title: "Pause the agent and drive the computer with your own mouse and keyboard" })}
            {status === "running" && button("Pause", "pause")}
          </>
        )}
        {canTakeOver && (
          <button
            type="button"
            className="craft-btn-compact btn sm"
            id="btn-take-over"
            onClick={() => void takeOver()}
            disabled={busy}
            title="Use this computer yourself. When you hand it back, the agent does this task again"
          >
            {busy ? "Starting…" : "Take control"}
          </button>
        )}
        {active && button("Stop", "cancel", { tone: "stop", title: "End this task. It can't be continued" })}
        <DockToggle dock="side" />
      </div>
      {control && session.backend.startsWith("android:") && (
        <div className="ws-phone-keys">
          {["Back", "Home", "Recents"].map((key) => (
            <button key={key} type="button" className="craft-btn-compact btn sm" onClick={() => onInput({ action: "key", text: key })}>
              {key}
            </button>
          ))}
        </div>
      )}
      <div className="ws-canvas">
        <ScreenView
          display={display}
          src={src}
          live={active && !moment}
          step={moment?.step ?? null}
          showOverlay={!!moment?.before}
          control={control}
          controlPending={held && !paused}
          onInput={onInput}
          onTakeOver={canTakeOver ? () => void takeOver() : undefined}
          onReleaseControl={() => run("release_control", status === "paused")}
          placeholder={active ? "Connecting to the computer…" : session ? "This task ended before the screen appeared." : "The computer's screen appears here when the agent starts."}
        />
      </div>
      {children}
      <footer className="craft-status-bar ws-status">
        <span>{display ? `${display.width} × ${display.height}` : "No screen yet"}</span>
        <span title="Frames are sent only when the picture changes">{active && !paused ? `${fps} fps` : ""}</span>
        <span className="grow" />
        {session && <span>{plural(session.steps, "step")}</span>}
        {session?.cost_usd != null && <span title="Cost of this task">{fmtCost(session.cost_usd)}</span>}
        <span>{model}</span>
      </footer>
    </section>
  );
}

/** Frames received in the last second, while the picture is moving. */
function useFrameRate(previewAt: number): number {
  const times = useRef<number[]>([]);
  const [fps, setFps] = useState(0);
  useEffect(() => {
    if (previewAt) times.current.push(performance.now());
  }, [previewAt]);
  useEffect(() => {
    const id = window.setInterval(() => {
      const since = performance.now() - 1000;
      times.current = times.current.filter((t) => t > since);
      setFps(times.current.length);
    }, 500);
    return () => window.clearInterval(id);
  }, []);
  return fps;
}
